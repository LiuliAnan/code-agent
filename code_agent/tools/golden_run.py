from code_agent.agent.models import Observation
from code_agent.pipeline.golden_run import run_golden
from code_agent.tools.base import Tool


class GoldenRunTool(Tool):
    """运行插桩后的 Python 项目，捕获函数输入输出的类型和值。

    确定性工具，运行插桩代码并收集追踪数据。
    """

    name = "golden_run"

    def execute(self, arguments: dict) -> Observation:
        path = arguments.get("path", "")
        entry_point = arguments.get("entry_point", "main.py")

        if not path:
            return Observation(
                success=False,
                content="缺少必需参数: 'path'",
            )

        try:
            trace_log = run_golden(path, entry_point)
        except Exception as exc:
            return Observation(
                success=False,
                content=f"黄金运行失败: {exc}",
            )

        if not trace_log.traces:
            return Observation(
                success=False,
                content="运行完成但未捕获到任何函数调用",
            )

        summary = trace_log.summary()
        return Observation(
            success=True,
            content=summary,
            metadata={
                "function_count": len(trace_log.traces),
                "total_calls": sum(len(c) for c in trace_log.traces.values()),
            },
        )