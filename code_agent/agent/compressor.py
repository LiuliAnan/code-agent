"""上下文压缩模块 —— 使用 LangChain 对历史消息进行摘要压缩。

当消息数量超过阈值时，将最早的一批消息用 LLM 总结成摘要，
替代原始内容，避免上下文窗口溢出。
"""

import time

from langchain_core.messages import HumanMessage
from langchain_openai import ChatOpenAI

from code_agent.agent.tokens import record as record_usage
from code_agent.pipeline.timeouts import LLM_CALL_TIMEOUT, call_with_timeout, log

SUMMARY_PROMPT = (
    "你是一个对话摘要工具。请将以下 Agent 执行历史压缩成一段简洁的中文摘要，"
    "保留已执行的动作和关键结果，便于后续继续执行任务。\n\n"
    "{history}"
)


class Compressor:
    """使用 LangChain 包装的 LLM 对对话历史进行摘要压缩。

    用法：
        compressor = Compressor(api_key=...)
        compressed = compressor.compress(messages)
    """

    def __init__(
        self,
        api_key: str,
        base_url: str | None = None,
        model: str = "deepseek-v4-flash",
        keep_last: int = 4,
    ) -> None:
        """
        参数:
            api_key: LLM API Key
            base_url: API 地址（默认火山方舟，可用 DEEPSEEK_BASE_URL 覆盖）
            model: 模型名称
            keep_last: 每次压缩时保留最近几条消息
        """
        base_url = (
            base_url
            or os.environ.get("DEEPSEEK_BASE_URL")
            or "https://ark.cn-beijing.volces.com/api/coding/v3"
        )
        self._llm = ChatOpenAI(
            model=model,
            api_key=api_key,
            base_url=base_url,
            timeout=LLM_CALL_TIMEOUT,
        )
        self._keep_last = keep_last

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    def compress(self, messages: list[dict]) -> list[dict]:
        """压缩 ``messages``，保留最近的消息，合并历史为摘要。

        ``messages`` 格式同 ``AgentState.messages``：
        ``[{"role": str, "content": str}, ...]``

        当消息数 <= keep_last + 1 条时不压缩。
        """
        threshold = self._keep_last + 2  # 至少多出 2 条才压缩
        if len(messages) <= threshold:
            return messages

        # 保留最近 keep_last 条，其余合并
        to_compress = messages[:-self._keep_last]
        to_keep = messages[-self._keep_last:]

        # 将历史消息拼成文本
        history_lines = []
        for m in to_compress:
            role = m["role"]
            content = m["content"]
            if len(content) > 300:
                content = content[:300] + "..."
            history_lines.append(f"[{role}]: {content}")

        summary = self._summarize("\n".join(history_lines))

        return [
            {"role": "user", "content": f"[历史摘要] {summary}"}
        ] + to_keep

    # ------------------------------------------------------------------
    # 内部方法
    # ------------------------------------------------------------------

    def _summarize(self, history: str) -> str:
        """调用 LangChain 封装的 LLM 生成摘要。带硬超时。"""
        prompt = SUMMARY_PROMPT.format(history=history)

        def invoke():
            response = self._llm.invoke([HumanMessage(content=prompt)])
            # LangChain 的 usage 在 usage_metadata（dict），缺失时忽略
            record_usage(getattr(response, "usage_metadata", None))
            return response.content.strip()

        return call_with_timeout(invoke, LLM_CALL_TIMEOUT, "compressor.summarize")