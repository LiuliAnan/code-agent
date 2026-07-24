from __future__ import annotations

from typing import TYPE_CHECKING

from code_agent.agent.models import Action, Observation

if TYPE_CHECKING:
    from code_agent.tools.base import Tool


class Executor:
    """通过分发到已注册的 Tool 来执行 Action。

    使用 Registry 模式 —— 启动时按名称注册工具，
    ``execute()`` 根据 Action 的 ``action`` 值查找对应工具。

    未知工具或工具执行失败均不抛出异常，一律返回 ``Observation``。
    """

    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    # ------------------------------------------------------------------
    # 注册
    # ------------------------------------------------------------------

    def register(self, tool: Tool) -> None:
        """注册一个 Tool，使其可以被分发执行。

        使用工具的 ``name`` 属性作为查找键。
        """
        self._tools[tool.name] = tool

    # ------------------------------------------------------------------
    # 执行
    # ------------------------------------------------------------------

    def execute(self, action: Action) -> Observation:
        """根据 ``action.action`` 查找对应的 Tool 并执行。

        无论成功、失败还是未知工具，都返回 ``Observation``。
        """
        tool = self._tools.get(action.action.value)

        if tool is None:
            return Observation(
                success=False,
                content=f"未知工具: {action.action.value}",
                metadata={"available_tools": list(self._tools)},
            )

        return tool.execute(action.arguments)