import json
import os

from code_agent.agent.models import Observation
from code_agent.models.classification import ClassificationReport
from code_agent.models.conversion import ConversionReport
from code_agent.models.integration import IntegrationResult
from code_agent.pipeline.reporter import Reporter
from code_agent.tools.base import Tool


class GenerateReportTool(Tool):
    """生成最终转换报告（Markdown）。

    汇总分类、转换、集成各阶段的结果，生成一份完整的转换报告。
    读取各阶段持久化的 JSON 文件，不重新执行任何阶段。
    """

    name = "generate_report"

    def execute(self, arguments: dict) -> Observation:
        project_path = arguments.get("project_path", "")
        cpp_dir = arguments.get("cpp_dir", "")

        if not project_path:
            return Observation(
                success=False,
                content="缺少必需参数: 'project_path'（原始 Python 项目目录）",
            )
        if not cpp_dir:
            return Observation(
                success=False,
                content="缺少必需参数: 'cpp_dir'（转换输出目录）",
            )

        project_name = os.path.basename(os.path.abspath(project_path))

        # 读取各阶段结果
        classification = self._load_json(
            os.path.join(project_path, "classification.json"),
            ClassificationReport,
        )
        conversion = self._load_json(
            os.path.join(cpp_dir, "conversion_report.json"),
            ConversionReport,
        )
        integration = self._load_json(
            os.path.join(cpp_dir, "integration_result.json"),
            IntegrationResult,
        )

        if not classification and not conversion:
            return Observation(
                success=False,
                content="未找到分类或转换报告，请先运行 classify_functions 和 convert_project",
            )

        # 生成报告
        reporter = Reporter()
        report_content = reporter.generate(
            project_name=project_name,
            classification=classification,
            conversion=conversion,
            integration=integration,
            cpp_dir=cpp_dir,
        )

        # 写入文件
        report_path = os.path.join(cpp_dir, "conversion_report.md")
        try:
            with open(report_path, "w", encoding="utf-8") as f:
                f.write(report_content)
        except OSError as exc:
            return Observation(
                success=False,
                content=f"报告写入失败: {exc}",
            )

        # 摘要（前几行）
        summary_lines = report_content.split("\n")[:10]
        return Observation(
            success=True,
            content=f"报告已生成: {report_path}\n\n" + "\n".join(summary_lines) + "\n...",
            metadata={
                "report_path": report_path,
                "report_size": len(report_content),
            },
        )

    @staticmethod
    def _load_json(path: str, model_cls):
        """从 JSON 文件加载 Pydantic 模型，失败返回 None。"""
        if not os.path.exists(path):
            return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return model_cls.model_validate(data)
        except (OSError, json.JSONDecodeError, ValueError):
            return None
