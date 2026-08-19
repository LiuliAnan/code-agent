"""阶段 4：函数分类（基于 LLM）。

输入：ProjectGraph（+ 可选 TraceLog）
输出：ClassificationReport

将每个 Python 函数分类到 4 种 C++ 转换策略之一：
    1. cpp_library   - 映射到 C++ 开源库（如 OpenCV、Eigen）
    2. cpp_builtin   - 映射到 C++ 标准库函数（如 std::min、std::sort）
    3. llm_generated - 由 LLM 从源码生成 C++ 代码
    4. stub          - 占位函数（太复杂或目标不需要）

单次 API 调用分类所有函数，JSON 模式输出。
不使用 LangChain -- 仅调用 OpenAI SDK（与 Planner 一致）。
"""

import json
import os
import time

from openai import OpenAI

from code_agent.models.classification import (
    ClassificationReport,
    ClassificationResult,
    FuncCategory,
)
from code_agent.models.project import ProjectGraph
from code_agent.models.trace import TraceLog
from code_agent.agent.tokens import record as record_usage
from code_agent.pipeline.timeouts import LLM_CALL_TIMEOUT, call_with_timeout, log

# 分类专用 system prompt（英文，LLM 输出更稳定）
_SYSTEM_PROMPT = """\
You are a function classifier for a Python-to-C++ conversion pipeline.

For each Python function, decide which C++ conversion strategy to use:

1. "cpp_library"   - The function maps to an existing C++ open-source library \
function (e.g., image processing -> OpenCV cv::imread, linear algebra -> Eigen). \
Set cpp_target to the library function (e.g., "cv::imread").
2. "cpp_builtin"   - The function maps to a C++ standard library function \
(e.g., min, max, abs, sort, sum). Set cpp_target to the std:: function \
(e.g., "std::min").
3. "llm_generated" - The function has no direct C++ equivalent and must be \
translated by an LLM from the Python source. Leave cpp_target empty.
4. "stub"          - The function is too complex, uses Python-specific features \
that cannot be translated, or is not needed for the target. Leave cpp_target \
empty.

Output a JSON object with a "classifications" array. Each element MUST have:
- "function_name": the function name (exactly as given in the input)
- "category": one of "cpp_library", "cpp_builtin", "llm_generated", "stub"
- "reason": a short explanation
- "cpp_target": the C++ target (empty string if not applicable)

Output format (strict):
{"classifications": [{"function_name": "...", "category": "...", "reason": "...", "cpp_target": "..."}]}
"""


def classify_functions(
    graph: ProjectGraph,
    trace_log: TraceLog | None = None,
    api_key: str | None = None,
    model: str = "deepseek-v4-flash",
    base_url: str | None = None,
) -> ClassificationReport:
    """用 LLM 分类项目中的所有函数。

    参数:
        graph: 项目结构图（包含函数源码和调用关系）
        trace_log: 可选的运行时追踪（提供类型信息，提升分类质量）
        api_key: LLM API Key（默认从环境变量读取）
        model: 模型名
        base_url: API 地址（默认火山方舟，可用 DEEPSEEK_BASE_URL 覆盖）

    返回:
        ClassificationReport 包含所有函数的分类结果
    """
    if not graph.functions:
        return ClassificationReport()

    api_key = api_key or os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        raise ValueError(
            "未找到 DEEPSEEK_API_KEY -- 请在 .env 中设置或传入 api_key=..."
        )
    base_url = (
        base_url
        or os.environ.get("DEEPSEEK_BASE_URL")
        or "https://ark.cn-beijing.volces.com/api/coding/v3"
    )

    client = OpenAI(api_key=api_key, base_url=base_url, timeout=LLM_CALL_TIMEOUT)

    # 构建用户消息：列出所有函数的源码和上下文
    user_msg = _build_user_message(graph, trace_log)

    messages = [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": user_msg},
    ]

    def invoke():
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            response_format={"type": "json_object"},
        )
        record_usage(response.usage)
        content = response.choices[0].message.content
        if content is None:
            raise RuntimeError(
                "DeepSeek 返回了空响应，请检查 API Key 或网络连接"
            )
        return content

    content = call_with_timeout(invoke, LLM_CALL_TIMEOUT, "classifier.classify")
    return _parse_response(content, graph)


# ----------------------------------------------------------------------
# 内部辅助
# ----------------------------------------------------------------------

def _build_user_message(graph: ProjectGraph, trace_log: TraceLog | None) -> str:
    """构建发送给 LLM 的用户消息，包含所有函数信息。"""
    lines = ["请分类以下 Python 函数：", ""]

    for name, func in graph.functions.items():
        lines.append(f"### 函数: {name}({', '.join(func.params)})")
        lines.append(f"文件: {func.file}:{func.line}")

        # 调用关系（区分项目内 / 外部库）
        if func.calls:
            internal = [c for c in func.calls if c in graph.functions]
            external = [c for c in func.calls if c not in graph.functions]
            if internal:
                lines.append(f"调用项目内函数: {', '.join(internal)}")
            if external:
                lines.append(f"调用外部函数: {', '.join(external)}")

        if func.called_by:
            lines.append(f"被调用: {', '.join(func.called_by)}")

        # 运行时类型（黄金运行捕获的，如果有）
        if trace_log and name in trace_log.traces:
            first = trace_log.traces[name][0]
            if first.inputs:
                type_str = ", ".join(
                    f"{k}: {v.type}" for k, v in first.inputs.items()
                )
                lines.append(f"运行时参数类型: {type_str}")
            if first.output:
                lines.append(f"运行时返回类型: {first.output.type}")

        lines.append("")
        lines.append("源码:")
        lines.append(func.source)
        lines.append("")

    return "\n".join(lines)


def _parse_response(content: str, graph: ProjectGraph) -> ClassificationReport:
    """将 LLM 的 JSON 响应解析为 ClassificationReport。

    会校验函数名是否合法，并为未分类的函数补默认值。
    """
    data = json.loads(content)
    classifications = data.get("classifications", [])

    results: dict[str, ClassificationResult] = {}
    valid_names = set(graph.functions.keys())

    for item in classifications:
        func_name = item.get("function_name", "")
        if not func_name or func_name not in valid_names:
            continue

        # 校验类别合法性，非法值回退到 llm_generated
        try:
            category = FuncCategory(item.get("category", "llm_generated"))
        except ValueError:
            category = FuncCategory.LLM_GENERATED

        results[func_name] = ClassificationResult(
            function_name=func_name,
            category=category,
            reason=item.get("reason", ""),
            cpp_target=item.get("cpp_target", ""),
        )

    # 补全未分类的函数（LLM 漏掉的，默认 LLM 生成）
    for name in valid_names:
        if name not in results:
            results[name] = ClassificationResult(
                function_name=name,
                category=FuncCategory.LLM_GENERATED,
                reason="未分类，默认 LLM 生成",
            )

    return ClassificationReport(results=results)
