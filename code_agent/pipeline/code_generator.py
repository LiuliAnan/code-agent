"""阶段 5：C++ 代码生成器（基于 LLM）。

负责转换循环中所有需要 LLM 的步骤：
    - generate()  : 根据 Python 函数 + 分类策略 + 追踪数据生成 C++（头文件 + 实现 + 测试）
    - repair()    : 根据编译/测试错误修复 C++ 代码
    - review()    : 审查生成的 C++ 代码质量

不使用 LangChain -- 仅调用 OpenAI SDK（与 Planner/Classifier 一致）。
"""

import json
import os
import time

from openai import OpenAI

from code_agent.agent.tokens import record as record_usage
from code_agent.models.classification import FuncCategory
from code_agent.models.function import FuncSymbol
from code_agent.models.trace import TraceLog
from code_agent.pipeline.test_builder import sample_test_cases
from code_agent.pipeline.timeouts import (
    LLM_CALL_TIMEOUT,
    LLM_GENERATE_TIMEOUT,
    LLM_REPAIR_TIMEOUT,
    call_with_timeout,
    log,
)

# 服务波动异常：网络/超时/空响应/JSON 解析错误 —— 重试，不计入代码质量问题。
# 编译/测试失败是真实代码问题，不在此重试（走 converter 的 repair 循环）。
_SERVICE_ERRORS = (TimeoutError, RuntimeError, json.JSONDecodeError)

# 每个 LLM 代码调用最多尝试次数（2 = 首次 + 1 次重试，有界，防波动时直接 FAILED）
_SERVICE_ATTEMPTS = 2

# ----------------------------------------------------------------------
# System prompts（英文，LLM 输出更稳定）
# ----------------------------------------------------------------------

_GENERATE_PROMPT = """\
You are a Python-to-C++17 translator in an automated conversion pipeline.

Convert the given Python function to C++17. Use the runtime type information \
from the golden run to determine exact C++ types (int, double, std::string, \
std::vector, etc.).

Based on the conversion strategy:
- "llm_generated": Translate the Python logic to idiomatic C++17.
- "cpp_builtin":   Generate a thin wrapper delegating to the cpp_target \
(e.g., std::max). Keep the same signature.
- "cpp_library":   Generate a function that calls the cpp_target C++ library \
function (e.g., cv::imread). Include the appropriate #include.
- "stub":          Generate a stub that throws std::runtime_error("not \
implemented: <name>"). Keep the same signature so it compiles.

IMPORTANT - Dependencies:
If "dependencies" are listed, those functions are defined in SEPARATE files \
(dep.h / dep.cpp). You MUST #include their headers (e.g., #include "add.h") \
and call them. Do NOT redefine dependency functions in your source file -- \
that would cause "multiple definition" linker errors. Only define the \
function you are converting.

The runtime test_cases (if provided) are golden-run inputs/outputs — use them \
to determine exact C++ types, but do NOT generate any test code.

Output a JSON object:
{
  "header": "<.h file content with #pragma once>",
  "source": "<.cpp file content with #include of the header>"
}

The header must declare ONLY the function being converted. The source must \
define ONLY the function being converted. Use #pragma once in the header. \
Function name in C++ must match the Python function name.
"""


_REPAIR_PROMPT = """\
You are fixing C++ code that failed to compile or failed its tests.

Given the current code and the error message, fix ALL issues in the \
implementation. Keep the same function signature and behavior. The test is an \
immutable oracle — its expected values are ground truth from the golden run. \
Never modify or return it.

Output a JSON object:
{
  "header": "<corrected .h content>",
  "source": "<corrected .cpp content>"
}
"""


_REVIEW_PROMPT = """\
You are a C++ code reviewer. Review the given C++ header and implementation \
for correctness, memory safety, undefined behavior, and style.

Be strict but practical. Only flag real issues that would cause incorrect \
behavior or crashes.

Output a JSON object:
{
  "approved": true or false,
  "notes": "<short review notes, or "OK" if approved>"
}
"""


_GENERATE_CLASS_PROMPT = """\
You are a Python-to-C++17 translator in an automated conversion pipeline.

Convert the given Python class (ALL its methods) into a single C++17 class.

Use the runtime type information from the golden run to determine exact C++ \
types (int, double, std::string, std::vector, etc.).

Requirements:
- The header must declare the class (e.g., `class Foo { public: ... };`) \
with ALL listed methods, using #pragma once.
- The source must #include the header and define ALL methods as \
ClassName::method(...).
- If dependencies are listed, those functions are defined in separate files: \
#include their headers, do NOT redefine them.
- Member fields must MIRROR the Python attributes: Python class/dataclass \
attributes are PUBLIC (external code accesses them directly, e.g. `r.height`), \
so keep fields PUBLIC and name them the same as the Python attributes. Only add \
a trailing underscore if the plain name collides with a method name. Do NOT put \
data fields in a private section.
- Do NOT generate any test code.

Output a JSON object:
{
  "header": "<.h file content with #pragma once>",
  "source": "<.cpp file content with #include of the header>"
}
"""


_REPAIR_CLASS_PROMPT = """\
You are fixing C++ class code that failed to compile or failed its tests.

Given the current class code and the error message, fix ALL issues in the \
implementation. Keep the same class name, method signatures, and behavior. \
The test is an immutable oracle — never modify or return it.

Output a JSON object:
{
  "header": "<corrected .h content, class declaration>",
  "source": "<corrected .cpp content, member definitions>"
}
"""


class CodeGenerator:
    """LLM 驱动的 C++ 代码生成/修复/审查。"""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "deepseek-v4-flash",
        base_url: str | None = None,
    ) -> None:
        self._api_key = api_key or os.environ.get("DEEPSEEK_API_KEY")
        if not self._api_key:
            raise ValueError(
                "未找到 DEEPSEEK_API_KEY -- 请在 .env 中设置或传入 api_key=..."
            )
        self._model = model
        # 默认火山方舟 Coding Plan 接入点，可用 DEEPSEEK_BASE_URL 覆盖
        base_url = (
            base_url
            or os.environ.get("DEEPSEEK_BASE_URL")
            or "https://ark.cn-beijing.volces.com/api/coding/v3"
        )
        self._client = OpenAI(
            api_key=self._api_key,
            base_url=base_url,
            timeout=LLM_CALL_TIMEOUT,
        )

    # ------------------------------------------------------------------
    # 公开 API
    # ------------------------------------------------------------------

    def generate(
        self,
        func: FuncSymbol,
        category: FuncCategory,
        cpp_target: str,
        trace_log: TraceLog | None = None,
        dependencies: list[str] | None = None,
        dep_signatures: dict[str, str] | None = None,
    ) -> dict:
        """生成 C++ 头文件、实现和测试代码。

        参数:
            func: 函数符号信息
            category: 转换分类
            cpp_target: C++ 目标（如 "std::max"）
            trace_log: 运行时追踪（用于生成测试用例）
            dependencies: 该函数调用的项目内其他函数名（用于 #include）
            dep_signatures: 已转换依赖函数名 -> 其 .h 中的真实 C++ 声明行。
                防止调用方凭 trace 类型猜依赖签名导致不一致
                （实测：find_next_empty 生成 std::vector<int>，调用方却猜
                std::optional<std::pair<int,int>>，集成时编译失败）。

        返回: {"header": ..., "source": ..., "test_source": ...}
        """
        user_msg = self._build_generate_message(
            func, category, cpp_target, trace_log, dependencies, dep_signatures
        )
        raw = self._call_llm(_GENERATE_PROMPT, user_msg, LLM_GENERATE_TIMEOUT)
        return self._parse_code_response(raw)

    def repair(
        self,
        func: FuncSymbol,
        header: str,
        source: str,
        error: str,
        category: FuncCategory,
        dependencies: list[str] | None = None,
    ) -> dict:
        """根据错误信息修复 C++ 代码（只修复实现，测试断言冻结不变）。

        返回: {"header": ..., "source": ...}
        """
        user_msg = (
            f"Function: {func.name}({', '.join(func.params)})\n"
            f"Category: {category.value}\n\n"
        )
        if dependencies:
            user_msg += (
                f"Dependencies (in separate files, #include their headers, "
                f"do NOT redefine): {', '.join(self._dep_header(d) for d in dependencies)}\n\n"
            )
        user_msg += (
            f"Error:\n{error}\n\n"
            f"Current header:\n{header}\n\n"
            f"Current source:\n{source}\n\n"
            "Fix the code. Only define the function being converted."
        )

        return self._call_code_with_retry(_REPAIR_PROMPT, user_msg, LLM_REPAIR_TIMEOUT)

    def review(self, header: str, source: str) -> dict:
        """审查 C++ 代码质量。

        返回: {"approved": bool, "notes": str}
        """
        user_msg = (
            f"Header:\n{header}\n\n"
            f"Source:\n{source}\n\n"
            f"Review this code."
        )
        raw = self._call_llm(_REVIEW_PROMPT, user_msg)
        return self._parse_review_response(raw)

    def generate_class(
        self,
        methods: list[FuncSymbol],
        class_name: str,
        trace_log: TraceLog | None = None,
        dependencies: list[str] | None = None,
        hints: dict[str, tuple[str, str]] | None = None,
    ) -> dict:
        """生成整个 C++ 类（类单元式：头文件声明 + 源文件定义所有方法）。

        参数:
            methods: 该类的所有方法 FuncSymbol 列表
            class_name: 类名（如 "Foo"）
            trace_log: 运行时追踪（用于类型参考）
            dependencies: 组内方法调用的项目内其他函数名
            hints: {方法名: (category, cpp_target)}，对非 LLM 生成的方法
                （stub / cpp_builtin / cpp_library）给出处理提示；llm_generated
                方法不注入，提示内容保持原样（零回归）。

        返回: {"header": ..., "source": ...}
        """
        lines = [f"Class: {class_name}"]
        if dependencies:
            lines.append(
                f"Dependencies (defined in separate files, #include their headers): "
                f"{', '.join(f'{d} ({self._dep_header(d)})' for d in dependencies)}"
            )
        lines.append("")

        for m in methods:
            lines.append(f"### Method: {m.name}({', '.join(m.params)})")
            # 分类提示：避免整类生成时把 stub / builtin / 库方法当普通函数猜实现。
            # 只在分类不是 llm_generated 时注入，fixture（全 llm_generated）零回归。
            if hints and m.name in hints:
                cat, target = hints[m.name]
                if cat == "stub":
                    lines.append(
                        "Category: stub — 占位方法，抛 std::runtime_error(\"not implemented\")，保持签名"
                    )
                elif cat == "cpp_builtin":
                    lines.append(
                        f"Category: cpp_builtin -> {target} — 薄包装，委托给 C++ 标准库 {target}"
                    )
                elif cat == "cpp_library":
                    lines.append(
                        f"Category: cpp_library -> {target} — 调用该库函数 {target} 的实现"
                    )
            # 运行时类型（黄金运行捕获的）
            if trace_log and m.name in trace_log.traces:
                first = trace_log.traces[m.name][0]
                if first.inputs:
                    types = ", ".join(
                        f"{k}: {v.type}" for k, v in first.inputs.items()
                    )
                    lines.append(f"Runtime param types: {types}")
                if first.output:
                    lines.append(f"Runtime return type: {first.output.type}")
            lines.append("Source:")
            lines.append(m.source)
            lines.append("")

        return self._call_code_with_retry(
            _GENERATE_CLASS_PROMPT, "\n".join(lines), LLM_GENERATE_TIMEOUT
        )

    def repair_class(
        self,
        methods: list[FuncSymbol],
        class_name: str,
        header: str,
        source: str,
        error: str,
        dependencies: list[str] | None = None,
    ) -> dict:
        """修复整个 C++ 类（测试断言冻结不变）。

        返回: {"header": ..., "source": ...}
        """
        lines = [f"Class: {class_name}"]
        for m in methods:
            lines.append(f"- {m.name}({', '.join(m.params)})")
        if dependencies:
            lines.append(
                f"Dependencies: {', '.join(self._dep_header(d) for d in dependencies)}"
            )
        lines.append("")
        lines.append(
            f"Error:\n{error}\n\n"
            f"Current header:\n{header}\n\n"
            f"Current source:\n{source}\n\n"
            "Fix the code. Only define the class. Keep member fields PUBLIC and "
            "named after the Python attributes (external code accesses them "
            "directly); do not move fields into a private section."
        )

        return self._call_code_with_retry(
            _REPAIR_CLASS_PROMPT, "\n".join(lines), LLM_REPAIR_TIMEOUT
        )

    @staticmethod
    def _dep_header(dep: str) -> str:
        """依赖函数名 -> 头文件名（类方法 Foo.bar -> Foo.h，普通函数 fib -> fib.h）。"""
        return f"{dep.split('.')[0]}.h" if "." in dep else f"{dep}.h"

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    def _build_generate_message(
        self,
        func: FuncSymbol,
        category: FuncCategory,
        cpp_target: str,
        trace_log: TraceLog | None,
        dependencies: list[str] | None = None,
        dep_signatures: dict[str, str] | None = None,
    ) -> str:
        """构建生成 C++ 的用户消息。"""
        lines = [
            f"Function: {func.name}({', '.join(func.params)})",
            f"Category: {category.value}",
        ]
        if cpp_target:
            lines.append(f"C++ target: {cpp_target}")

        # 依赖信息：告诉 LLM 这些函数在单独文件中，需要 #include 对应头文件
        if dependencies:
            lines.append(
                f"Dependencies (defined in separate files, #include their headers): "
                f"{', '.join(f'{d} ({self._dep_header(d)})' for d in dependencies)}"
            )
            # 附上每个依赖的运行时返回类型 —— 无自身 trace 的入口函数（如 main）
            # 靠这份信息避免凭函数名猜错类型（例：implicit_keys 返回 bool 被当 vector）
            dep_types = []
            for d in dependencies:
                if trace_log and d in trace_log.traces:
                    first = trace_log.traces[d][0]
                    rt = first.output.type if first.output else "void"
                    dep_types.append(f"{d} returns {rt}")
            if dep_types:
                lines.append(
                    "Runtime return types of dependencies: "
                    + ", ".join(dep_types)
                )
            # 已转换依赖的真实 C++ 签名（ground truth）：调用时 MUST 按此签名，
            # 不要凭返回类型猜（trace 只有类型名，同一类型 LLM 可能选不同表示，
            # 实测 find_next_empty 用 std::vector<int> 而调用方猜 std::optional<pair>
            # 导致集成编译失败）。
            if dep_signatures:
                lines.append(
                    "EXACT declared signatures of already-converted dependencies "
                    "(call these EXACTLY):"
                )
                for d in dependencies:
                    if d in dep_signatures:
                        lines.append(f"  {dep_signatures[d]}")
                lines.append(
                    "IMPORTANT: the dependency functions above are ALREADY DEFINED "
                    "in their own .cpp files. Do NOT redefine them in this file - "
                    "#include their headers and only CALL them. Redefining a listed "
                    "dependency causes 'multiple definition' link errors."
                )

        lines.append("")

        # 运行时追踪（作为类型参考；测试由 test_builder 确定性构造，不再让 LLM 生成）
        test_cases = sample_test_cases(trace_log, func.name)
        if test_cases:
            total_calls = (
                len(trace_log.traces[func.name])
                if trace_log and func.name in trace_log.traces
                else 0
            )
            if len(test_cases) < total_calls:
                lines.append(
                    f"Golden-run cases ({len(test_cases)} sampled from "
                    f"{total_calls} calls, for type inference):"
                )
            else:
                lines.append(f"Golden-run cases ({len(test_cases)}):")
            lines.append(json.dumps(test_cases, ensure_ascii=False, default=str))
        else:
            lines.append("No runtime type info available.")

        lines.append("")
        lines.append("Python source:")
        lines.append(func.source)

        return "\n".join(lines)

    def _call_llm(
        self, system_prompt: str, user_msg: str, timeout: int = LLM_CALL_TIMEOUT
    ) -> str:
        """调用 DeepSeek，返回原始 JSON 字符串。带硬超时。

        timeout 默认 LLM_CALL_TIMEOUT（60s）；generate 首次生成传
        LLM_GENERATE_TIMEOUT（120s，大函数响应慢）。
        """
        # 用 system prompt 首行推断调用场景（generate/repair/review...），便于定位卡点
        scene = system_prompt.splitlines()[0][:40]

        def invoke():
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_msg},
            ]
            response = self._client.chat.completions.create(
                model=self._model,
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

        return call_with_timeout(invoke, timeout, f"codegen.{scene}")

    def _call_code_with_retry(
        self, system_prompt: str, user_msg: str, timeout: int
    ) -> dict:
        """调用 LLM 生成/修复代码 JSON，服务波动自动重试（有界）。

        服务波动（超时/空响应/JSON 解析失败）是服务端波动而非 prompt/代码
        问题，重试大概率成功；重试耗尽抛最后一次异常，由调用方捕获判 FAILED
        （保守，不造假通过）。review 不走此路径（宽 except 放行是既定行为）。

        返回 {"header": ..., "source": ...}。
        """
        last_exc: Exception | None = None
        for attempt in range(_SERVICE_ATTEMPTS):
            try:
                raw = self._call_llm(system_prompt, user_msg, timeout)
                return self._parse_code_response(raw)
            except _SERVICE_ERRORS as exc:
                last_exc = exc
                print(
                    f"  LLM 服务波动（第 {attempt + 1}/{_SERVICE_ATTEMPTS} 次）: "
                    f"{exc}，重试...",
                    flush=True,
                )
        assert last_exc is not None
        raise last_exc

    @staticmethod
    def _parse_code_response(raw: str) -> dict:
        """解析生成/修复的 JSON 响应（header + source；测试冻结不返回）。

        容错：缺失字段补空字符串。
        """
        data = json.loads(raw)
        return {
            "header": data.get("header", ""),
            "source": data.get("source", ""),
        }

    @staticmethod
    def _parse_review_response(raw: str) -> dict:
        """解析审查的 JSON 响应。"""
        data = json.loads(raw)
        return {
            "approved": bool(data.get("approved", False)),
            "notes": data.get("notes", ""),
        }
