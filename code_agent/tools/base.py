from abc import ABC, abstractmethod

from code_agent.agent.models import Observation


class Tool(ABC):
    """所有可执行工具的抽象基类。

    每个工具必须定义：
        name         — 简短唯一标识符，与 ActionType 的值对应
        execute()    — 使用给定参数执行工具，返回 Observation

    工具永不抛出业务异常。所有结果 —— 成功或失败 ——
    都通过返回的 Observation 报告。
    """

    name: str

    @abstractmethod
    def execute(self, arguments: dict) -> Observation:
        """使用 ``arguments`` 执行工具并返回 Observation。"""
        ...