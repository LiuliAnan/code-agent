from code_agent.agent.models import Observation
from code_agent.tools.base import Tool


class FinishTool(Tool):
    """标记任务已完成。

    将 ``answer`` 参数包装成 Observation，Runtime 后续可以
    检查 ActionType.FINISH 并停止循环。
    """

    name = "finish"

    def execute(self, arguments: dict) -> Observation:
        answer = arguments.get("answer", "任务完成。")
        return Observation(
            success=True,
            content=answer,
            metadata={"action": "finish"},
        )