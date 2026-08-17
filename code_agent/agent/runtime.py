"""Runtime 模块 —— 将 Planner 和 Executor 串成自动循环。

职责：
    - 接收用户任务
    - 循环调用 planner.plan() → executor.execute()
    - 更新 AgentState
    - 在 FINISH 或超出 max_steps 时停止
    - 返回最终 AgentState

设计原则：
    - 依赖注入：通过构造函数接收 planner 和 executor
    - 不感知 LLM：只调 planner.plan()，不知道 LLM 的存在
    - 不感知 Tool：只调 executor.execute()，不知道具体工具
    - 状态更新：每轮把 Action 和 Observation 追加到 state.messages
"""

from code_agent.agent.compressor import Compressor
from code_agent.agent.executor import Executor
from code_agent.agent.models import Action, ActionType, AgentState, Observation
from code_agent.agent.planner import Planner


class Runtime:
    """Agent 自动循环的核心编排器。"""

    def __init__(
        self,
        planner: Planner,
        executor: Executor,
        compressor: Compressor | None = None,
        max_steps: int = 10,
    ) -> None:
        self._planner = planner
        self._executor = executor
        self._compressor = compressor
        self.state = AgentState(max_steps=max_steps)

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    def run(self, task: str) -> AgentState:
        """执行完整的任务循环，返回最终 AgentState。

        参数:
            task: 用户输入的任务描述

        返回:
            AgentState 包含完整的执行历史

        异常:
            ValueError: 如果 task 为空或仅包含空白字符
        """
        self._validate_input(task)
        self._add_user_message(task)
        self.state.step = 0  # 重置步数，支持多轮任务
        self.state.finished = False  # 新任务重置完成态

        while self.state.step < self.state.max_steps:
            # 可选：压缩历史消息，避免上下文溢出
            if self._compressor:
                self.state.messages = self._compressor.compress(self.state.messages)

            action = self._plan()
            observation = self._execute(action)
            self._update_state(action, observation)

            if action.action == ActionType.FINISH:
                self.state.finished = True
                break

        return self.state

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    def _validate_input(self, task: str) -> None:
        """验证输入任务不为空。"""
        if not task or not task.strip():
            raise ValueError("任务描述不能为空")

    def _add_user_message(self, task: str) -> None:
        """将用户消息添加到 state.messages。"""
        self.state.messages.append({
            "role": "user",
            "content": task.strip(),
        })

    def _plan(self) -> Action:
        """调用 planner 生成下一步 Action。"""
        return self._planner.plan(self.state)

    def _execute(self, action: Action) -> Observation:
        """调用 executor 执行 Action，返回 Observation。"""
        return self._executor.execute(action)

    def _update_state(self, action: Action, observation: Observation) -> None:
        """更新 state：追加 Action 和 Observation 到 messages，递增 step。

        使用 model_dump_json() 保持结构化信息完整，
        这样 LLM 在下一次规划时可以看到 success/content/metadata 的全部。
        """
        self.state.messages.append({
            "role": "assistant",
            "content": action.model_dump_json(),
        })
        self.state.messages.append({
            "role": "user",
            "content": observation.model_dump_json(),
        })
        self.state.step += 1