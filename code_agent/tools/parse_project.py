from code_agent.agent.models import Observation
from code_agent.pipeline.parser import parse_project
from code_agent.tools.base import Tool


class ParseProjectTool(Tool):
    """解析 Python 项目，提取函数列表和调用关系。

    确定性工具，使用 AST 解析，不依赖 LLM。
    """

    name = "parse_project"

    def execute(self, arguments: dict) -> Observation:
        path = arguments.get("path", "")
        entry_point = arguments.get("entry_point", "main")

        if not path:
            return Observation(
                success=False,
                content="缺少必需参数: 'path'",
            )

        try:
            graph = parse_project(path, entry_point)
        except Exception as exc:
            return Observation(
                success=False,
                content=f"解析失败: {exc}",
            )

        if not graph.functions:
            return Observation(
                success=False,
                content=f"未找到任何函数: {path}",
            )

        # 返回可读摘要 + 完整 JSON
        summary = graph.summary()
        return Observation(
            success=True,
            content=summary,
            metadata={
                "function_count": len(graph.functions),
                "file_count": len(graph.files),
                "entry_point": entry_point,
                "functions": list(graph.functions.keys()),
            },
        )