"""新夹具（kying18/sudoku 回溯数独）端到端流水线驱动。

用法：
    python 测试/驱动脚本/run_sudoku_pipeline.py free       # 只跑免费阶段：解析/插桩/黄金运行
    python 测试/驱动脚本/run_sudoku_pipeline.py llm        # 跑 LLM 阶段：分类 + 转换
    python 测试/驱动脚本/run_sudoku_pipeline.py integrate  # 集成：构建 + 运行 + 输出比对
    python 测试/驱动脚本/run_sudoku_pipeline.py report [--llm]  # 中文转换报告（--llm 追加 LLM 深度分析）
    python 测试/驱动脚本/run_sudoku_pipeline.py all        # 全流程（默认）

产物落 测试/转换产物/数独_cpp（已被 *_cpp/ gitignore 忽略）。
"""
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from dotenv import load_dotenv

load_dotenv()

from code_agent.agent import tokens as token_usage
from code_agent.pipeline.classifier import classify_functions
from code_agent.pipeline.converter import Converter
from code_agent.pipeline.golden_run import run_golden
from code_agent.pipeline.instrumenter import instrument_project
from code_agent.pipeline.integrator import Integrator
from code_agent.pipeline.parser import dump_graph_json, parse_project

FIXTURE = os.path.join("测试", "夹具", "数独")
OUT = os.path.join("测试", "转换产物", "数独_cpp")
ENTRY = "main"


def stage_free():
    print("== 1/4 解析项目 ==")
    graph = parse_project(FIXTURE, ENTRY)
    print(f"  {len(graph.functions)} 个函数")
    for name, func in graph.functions.items():
        print(f"    {name}({', '.join(func.params)})  line {func.line}")
    dump_graph_json(graph, os.path.join(OUT, "project_graph.json"))

    print("== 2/4 插桩 + 黄金运行 ==")
    # instrument_project 的映射键随入参的绝对/相对形态变化，统一用绝对路径
    # （ConvertProjectTool 也是先 abspath，见 tools/convert_project.py）
    fixture_abs = os.path.abspath(FIXTURE)
    instrumented = instrument_project(fixture_abs, os.path.join(OUT, "instrumented"))
    if not instrumented:
        raise SystemExit("插桩失败：未找到 Python 文件")
    inst_root = os.path.commonpath(list(instrumented.values()))
    entry_src = os.path.join(fixture_abs, "main.py")
    entry_inst = instrumented[entry_src]
    entry_file = os.path.relpath(entry_inst, inst_root)
    trace_log = run_golden(inst_root, entry_file)
    print(f"  追踪 {len(trace_log.traces)} 个函数")
    for name, calls in trace_log.traces.items():
        c0 = calls[0]
        itypes = ", ".join(f"{k}:{v.type}" for k, v in c0.inputs.items())
        otype = c0.output.type if c0.output else "-"
        print(f"    {name}: ({itypes}) -> {otype}  [{len(calls)} 次调用]")
    with open(os.path.join(OUT, "traces_summary.txt"), "w", encoding="utf-8") as f:
        for name, calls in trace_log.traces.items():
            c0 = calls[0]
            itypes = ", ".join(f"{k}:{v.type}" for k, v in c0.inputs.items())
            otype = c0.output.type if c0.output else "-"
            f.write(f"{name}: ({itypes}) -> {otype}  [{len(calls)} 次]\n")
    return graph, trace_log


def stage_llm(graph, trace_log):
    print("== 3/4 分类（LLM，吃 golden trace）==")
    report = classify_functions(graph, trace_log)
    with open(os.path.join(OUT, "classification.json"), "w", encoding="utf-8") as f:
        json.dump(report.model_dump(), f, indent=2, ensure_ascii=False)
    print(report.summary())

    print("== 4/4 转换 ==")
    converter = Converter()
    conv = converter.convert_project(graph, report, trace_log, OUT)
    with open(os.path.join(OUT, "conversion_report.json"), "w", encoding="utf-8") as f:
        json.dump(conv.model_dump(), f, indent=2, ensure_ascii=False)
    print(conv.summary())
    return conv


def stage_integrate():
    print("== 集成：构建 + 运行 + 输出比对 ==")
    integrator = Integrator()
    result = integrator.integrate(OUT, FIXTURE, ENTRY)
    print(f"  构建: {result.build_success} ({result.build_method})")
    print(f"  运行: {result.run_success}")
    print(f"  输出匹配: {result.output_matches}")
    print(f"  编译文件: {result.source_files}")
    print(f"  跳过文件: {result.skipped_files}")
    if result.build_output:
        print(f"  构建输出(截断): {result.build_output[:400]}")
    if result.run_output:
        print(f"  实际输出(截断): {result.run_output[:400]}")
    if result.expected_output:
        print(f"  期望输出(截断): {result.expected_output[:400]}")
    with open(os.path.join(OUT, "integration_result.json"), "w", encoding="utf-8") as f:
        json.dump(result.model_dump(), f, indent=2, ensure_ascii=False)


def stage_report() -> None:
    """生成中文转换报告（report_cn.md；加 --llm 生成 LLM 深度分析 report_cn_llm.md）。

    只读取已持久化的流水线产物（不重跑任何阶段）。
    """
    from code_agent.pipeline.cn_reporter import CnReportLlm, CnReporter

    project_name = os.path.basename(os.path.abspath(FIXTURE))
    reporter = CnReporter()
    content = reporter.generate(
        project_name=project_name, fixture_dir=FIXTURE, cpp_dir=OUT
    )
    report_path = os.path.join(OUT, "report_cn.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"中文报告已生成: {report_path}")

    if "--llm" in sys.argv:
        try:
            analyzer = CnReportLlm()
            llm_content = analyzer.analyze(
                project_name=project_name, fixture_dir=FIXTURE, cpp_dir=OUT
            )
            llm_path = os.path.join(OUT, "report_cn_llm.md")
            with open(llm_path, "w", encoding="utf-8") as f:
                f.write(llm_content)
            print(f"LLM 深度分析已生成: {llm_path}")
        except Exception as exc:
            # 可选阶段：任何失败（如未配置 API Key）都不应中断脚本
            print(f"LLM 深度分析失败（已跳过）: {exc}")


def main() -> None:
    os.chdir(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    os.makedirs(OUT, exist_ok=True)
    stage = sys.argv[1] if len(sys.argv) > 1 else "all"

    if stage == "report":
        # --llm 只在 report 阶段有意义
        if "--llm" not in sys.argv and len(sys.argv) > 2:
            print("注意: 未知参数 %r，忽略（--llm 仅在 report 阶段有意义）" % sys.argv[2:])
        token_usage.reset()
        stage_report()
        print(f"\n{token_usage.summary()}")
        return

    if "--llm" in sys.argv:
        print("注意: --llm 只在 report 阶段有意义，此处忽略。")

    if stage in ("free", "all", "llm"):
        # 免费阶段确定性、无 API，llm/all 也先跑一遍拿 graph + trace
        graph, trace_log = stage_free()
        token_usage.reset()
        if stage == "free":
            print(f"\n{token_usage.summary()}")
            return

    if stage in ("llm", "all"):
        stage_llm(graph, trace_log)
        if stage == "llm":
            print(f"\n{token_usage.summary()}")
            return

    if stage in ("integrate", "all"):
        stage_integrate()

    print(f"\n{token_usage.summary()}")


if __name__ == "__main__":
    main()
