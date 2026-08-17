"""Token 用量统计 —— 所有 LLM 调用点上报 usage，汇总打印。

纯统计模块，不改变任何调用逻辑。使用模块级状态（CLI 单进程场景足够），
每个任务开始时 reset()，结束时由 main 打印 summary()。

兼容两种 usage 形态：
    - OpenAI SDK 的 CompletionUsage（属性访问）
    - LangChain 的 usage_metadata（dict，键可能是 prompt_tokens/input_tokens）
"""

# 每次调用的记录（含调用序号，便于排查）
_calls: list[dict] = []

# 累加器
_prompt_tokens = 0
_completion_tokens = 0
_total_tokens = 0


def record(usage) -> None:
    """记录一次 LLM 调用的 token 用量。usage 为空时忽略。"""
    global _prompt_tokens, _completion_tokens, _total_tokens
    if not usage:
        return

    if isinstance(usage, dict):
        prompt = usage.get("prompt_tokens") or usage.get("input_tokens") or 0
        completion = usage.get("completion_tokens") or usage.get("output_tokens") or 0
        total = usage.get("total_tokens") or (prompt + completion)
    else:
        prompt = getattr(usage, "prompt_tokens", None) or 0
        completion = getattr(usage, "completion_tokens", None) or 0
        total = getattr(usage, "total_tokens", None) or (prompt + completion)

    _calls.append({
        "prompt": prompt,
        "completion": completion,
        "total": total,
    })
    _prompt_tokens += prompt
    _completion_tokens += completion
    _total_tokens += total


def reset() -> None:
    """清空统计（每个新任务开始前调用）。"""
    global _calls, _prompt_tokens, _completion_tokens, _total_tokens
    _calls = []
    _prompt_tokens = 0
    _completion_tokens = 0
    _total_tokens = 0


def count() -> int:
    """返回本次任务的 LLM 调用次数。"""
    return len(_calls)


def summary() -> str:
    """返回一行汇总文本。"""
    if not _calls:
        return "⚡ Token: 无 LLM 调用"
    return (
        f"⚡ Token: {_total_tokens:,} "
        f"(输入 {_prompt_tokens:,} + 输出 {_completion_tokens:,}) "
        f"共 {len(_calls)} 次调用"
    )
