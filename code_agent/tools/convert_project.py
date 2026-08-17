import json
import os

from code_agent.agent.models import Observation
from code_agent.models.classification import ClassificationReport
from code_agent.pipeline.classifier import classify_functions
from code_agent.pipeline.converter import Converter
from code_agent.pipeline.golden_run import run_golden
from code_agent.pipeline.instrumenter import instrument_project
from code_agent.pipeline.parser import dump_graph_json, parse_project
from code_agent.pipeline.reporter import Reporter
from code_agent.tools.base import Tool


class ConvertProjectTool(Tool):
    """把整个 Python 项目转换成 C++。

    整合流水线前几个阶段：
        解析项目 -> 插桩 -> 黄金运行(获取追踪) -> 读取分类 -> 逐函数转换

    每个函数运行 generate->compile->test->review->repair 循环，
    生成 .h / .cpp / 测试文件到输出目录。
    """

    name = "convert_project"

    def execute(self, arguments: dict) -> Observation:
        raw_path = arguments.get("path", "")
        entry_point = arguments.get("entry_point", "main")
        output = arguments.get("output", "")

        if not raw_path:
            return Observation(
                success=False,
                content="缺少必需参数: 'path'",
            )

        # 统一绝对路径：instrument_project / parse_project / 入口定位 /
        # classification 读写都依赖一致的形式，相对路径会导致
        # instrumented 映射 key 与 abspath 入口源路径匹配不上。
        path = os.path.abspath(raw_path)

        if not output:
            parent = os.path.dirname(path)
            basename = os.path.basename(path)
            output = os.path.join(parent, f"{basename}_cpp")

        try:
            # 1. 解析项目（解析结果落盘 project_graph.json，可复用/可检查）
            graph = parse_project(path, entry_point)
            if not graph.functions:
                return Observation(
                    success=False,
                    content=f"未找到任何函数: {path}",
                )
            # 所有中间产物（graph / classification / 插桩树）一律落输出目录，
            # 不写进源项目（源目录只读契约，避免污染用户源码树）。
            dump_graph_json(graph, os.path.join(output, "project_graph.json"))

            # 2. 插桩 + 黄金运行，获取运行时追踪。
            #    分类放在 golden 之后：trace 的运行时类型能提升分类质量
            #    （classifier 支持 trace_log 参数，见 pipeline/classifier.py）。
            print("  插桩 + 黄金运行获取追踪数据...")
            # 插桩树放输出目录下（output 默认 {项目}_cpp，已 gitignore），
            # 不再生成 {项目}_instrumented 兄弟目录污染源项目。
            instrumented = instrument_project(path, os.path.join(output, "instrumented"))
            if not instrumented:
                return Observation(
                    success=False,
                    content="插桩失败：未找到 Python 文件",
                )
            # 入口文件：在插桩结果里定位入口源码对应的插桩版本。
            # 不能用"取第一个插桩文件的目录"——多目录项目入口 main.py 可能
            # 不在第一个遍历到的文件目录（修复 R2：平铺夹具掩盖的隐藏假设）。
            entry_rel = entry_point if entry_point.endswith(".py") else f"{entry_point}.py"
            entry_src = os.path.abspath(os.path.join(path, entry_rel))
            entry_inst = instrumented.get(entry_src)
            if entry_inst is None:
                return Observation(
                    success=False,
                    content=f"入口文件未插桩: {entry_src}",
                )
            # 插桩输出根 = 所有插桩文件的公共目录（instrument_project 保持相对结构）
            inst_root = os.path.commonpath(list(instrumented.values()))
            entry_file = os.path.relpath(entry_inst, inst_root)

            trace_log = run_golden(inst_root, entry_file)

            # 3. 读取分类结果；缺失则用 golden trace 现场分类并写回。
            #    保留独立 ClassifyFunctionsTool（只分类的场景），但这里自给自足：
            #    分类吃到 trace，且不再强制要求先跑 classify 才能 convert。
            #    分类结果读写都走输出目录（源目录只读契约）；向后兼容旧流程
            #    （独立 classify 工具曾写到源目录）所以读时回退 path。
            classification = self._load_classification(path, output)
            if classification is None:
                print("  未找到分类结果 classification.json，用 golden trace 现场分类...")
                classification = classify_functions(graph, trace_log)
                self._save_classification(output, classification)

            # 4. 逐函数转换
            print(f"  开始转换 {len(graph.functions)} 个函数 -> {output}")
            converter = Converter()
            report = converter.convert_project(
                graph, classification, trace_log, output
            )

            # 5. 生成转换过程详细说明（自动附带在输出目录，方便查看检查）
            reporter = Reporter()
            notes = reporter.generate_process(
                project_name=os.path.basename(os.path.abspath(path)),
                classification=classification,
                conversion=report,
            )
            notes_path = os.path.join(output, "CONVERSION_NOTES.md")
            try:
                with open(notes_path, "w", encoding="utf-8") as f:
                    f.write(notes)
            except OSError:
                notes_path = ""

        except Exception as exc:
            return Observation(
                success=False,
                content=f"转换失败: {exc}",
            )

        # 持久化转换报告
        report_path = os.path.join(output, "conversion_report.json")
        try:
            with open(report_path, "w", encoding="utf-8") as f:
                json.dump(
                    report.model_dump(),
                    f,
                    indent=2,
                    ensure_ascii=False,
                )
        except OSError:
            pass

        return Observation(
            success=True,
            content=report.summary(),
            metadata={
                "function_count": len(report.functions),
                "output_dir": output,
                "report_path": report_path,
                "notes_path": notes_path,
            },
        )

    @staticmethod
    def _load_classification(
        source: str, output: str
    ) -> ClassificationReport | None:
        """读取 classification.json：优先输出目录，回退源目录（旧流程）。

        参数:
            source: 源项目目录（独立 classify 工具旧流程可能写在这里）
            output: 转换输出目录（本工具的产物落盘位置）
        """
        for folder in (output, source):
            classification_path = os.path.join(folder, "classification.json")
            if not os.path.exists(classification_path):
                continue
            try:
                with open(classification_path, encoding="utf-8") as f:
                    data = json.load(f)
                return ClassificationReport.model_validate(data)
            except (OSError, json.JSONDecodeError, ValueError):
                continue
        return None

    @staticmethod
    def _save_classification(
        output: str, report: ClassificationReport
    ) -> str:
        """把分类结果写回输出目录 classification.json，返回路径。

        与 ClassifyFunctionsTool 的落盘格式一致，供后续 convert 复用。
        写入失败不影响转换（返回空路径）。
        """
        os.makedirs(output, exist_ok=True)
        output_path = os.path.join(output, "classification.json")
        try:
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(
                    report.model_dump(),
                    f,
                    indent=2,
                    ensure_ascii=False,
                )
            return output_path
        except OSError:
            return ""

    @staticmethod
    def _find_entry_file(folder: str, entry_point: str) -> str:
        """根据入口函数名找到入口文件名。

        entry_point 可能是 "main"（函数名）或 "main.py"（文件名）。
        """
        if entry_point.endswith(".py"):
            return entry_point

        # 尝试找 {entry_point}.py 文件
        candidate = f"{entry_point}.py"
        if os.path.exists(os.path.join(folder, candidate)):
            return candidate

        # 默认 main.py
        return "main.py"
