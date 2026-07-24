import os

from openai import OpenAI

from code_agent.agent.models import Action, AgentState
from code_agent.agent.prompt import SYSTEM_PROMPT


class Planner:
    """根据当前 AgentState 生成下一步 Action。

    职责（每个方法只做一件事）：
        build_prompt() → 消息列表
        call_llm()     → 原始 JSON 字符串
        parse_action() → Action 对象
        plan()         → 编排以上三步，返回 Action
    """

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "deepseek-chat",
        base_url: str = "https://api.deepseek.com",
    ) -> None:
        self._api_key = api_key or os.environ.get("DEEPSEEK_API_KEY")
        if not self._api_key:
            raise ValueError(
                "未找到 DEEPSEEK_API_KEY —— 请在 .env 中设置或传入 api_key=..."
            )
        self._model = model
        self._client = OpenAI(api_key=self._api_key, base_url=base_url)

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    def plan(self, state: AgentState) -> Action:
        """运行完整的规划流水线，返回下一步 Action。"""
        messages = self.build_prompt(state)
        raw = self.call_llm(messages)
        return self.parse_action(raw)

    # ------------------------------------------------------------------
    # 流水线步骤（公开，便于子类重写或测试）
    # ------------------------------------------------------------------

    def build_prompt(self, state: AgentState) -> list[dict]:
        """构建发送给 LLM 的消息列表。

        总是先把 system prompt 放在最前面，然后追加上 ``state.messages``
        中的对话历史。
        """
        return [{"role": "system", "content": SYSTEM_PROMPT}, *state.messages]

    def call_llm(self, messages: list[dict]) -> str:
        """调用 DeepSeek 并返回原始响应文本。

        使用 ``response_format={"type": "json_object"}`` 强制模型输出合法 JSON。
        """
        response = self._client.chat.completions.create(
            model=self._model,
            messages=messages,
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content
        if content is None:
            raise RuntimeError("DeepSeek 返回了空响应，请检查 API Key 或网络连接")
        return content

    def parse_action(self, raw: str) -> Action:
        """将原始 JSON 字符串转换为已验证的 Action。

        使用 Pydantic 的 ``model_validate_json`` —— 绝不使用裸 ``json.loads``。
        """
        return Action.model_validate_json(raw)
