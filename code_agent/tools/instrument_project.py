from code_agent.agent.models import Observation
from code_agent.pipeline.instrumenter import instrument_project
from code_agent.tools.base import Tool


class InstrumentProjectTool(Tool):
    """给 Python 项目插桩，注入函数输入输出捕获代码。

    确定性工具，使用 AST 转换，不依赖 LLM。
    """

    name = "instrument_project"

    def execute(self, arguments: dict) -> Observation:
        path = arguments.get("path", "")
        output_folder = arguments.get("output", None)

        if not path:
            return Observation(
                success=False,
                content="缺少必需参数: 'path'",
            )

        try:
            result = instrument_project(path, output_folder)
        except Exception as exc:
            return Observation(
                success=False,
                content=f"插桩失败: {exc}",
            )

        if not result:
            return Observation(
                success=False,
                content=f"未找到 Python 文件: {path}",
            )

        lines = [f"插桩完成: {len(result)} 个文件"]
        for src, out in result.items():
            lines.append(f"  {src} -> {out}")

        return Observation(
            success=True,
            content="\n".join(lines),
            metadata={
                "file_count": len(result),
                "output_folder": output_folder or f"{path}_instrumented",
            },
        )