"""确定性 C++ 测试生成器（修复缺陷 1：测试预言钉死为 golden-run oracle）。

测试断言期望值固定来自黄金运行的运行时追踪，不经过 LLM，
repair 循环无法改写 —— 消除 test oracle paradox（循环验证：测试与实现
共享同一错误假设，双双错了还能通过）。

仅支持标量与一维向量等简单类型；不支持的用例类型 → 跳过数值测试（保守，
宁可少测也不造假通过，符合 VIBEPASS"坏测试比没测试更糟"的结论）。
"""

import json
import math

from code_agent.models.trace import TraceLog

# 去重 + 采样上限（与 code_generator 的提示词保持一致）
_MAX_TEST_CASES = 8


def sample_test_cases(trace_log: TraceLog | None, func_name: str) -> list[dict]:
    """从黄金运行追踪采样测试用例：按 (输入, 输出) 去重 + 上限。

    返回 ``[{inputs: {参数名: {"type": str, "value": any}},
            output: {"type": str, "value": any} | None}, ...]``
    """
    test_cases: list[dict] = []
    seen: set[str] = set()
    if trace_log and func_name in trace_log.traces:
        for call in trace_log.traces[func_name]:
            case = {"inputs": {}, "output": None}
            for arg_name, arg in call.inputs.items():
                case["inputs"][arg_name] = {"type": arg.type, "value": arg.value}
            if call.output:
                case["output"] = {"type": call.output.type, "value": call.output.value}
            key = json.dumps(case, sort_keys=True, ensure_ascii=False, default=str)
            if key in seen:
                continue
            seen.add(key)
            test_cases.append(case)
            if len(test_cases) >= _MAX_TEST_CASES:
                break
    return test_cases


# ----------------------------------------------------------------------
# C++ 字面量
# ----------------------------------------------------------------------

def _cpp_string(s: str) -> str:
    """Python 字符串 -> C++ 字符串字面量（转义反斜杠、引号、控制字符）。"""
    esc = (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{esc}"'


def _cpp_literal(value) -> tuple[str, str] | None:
    """Python 值 -> (C++ 类型名, 字面量)。不支持返回 None。

    类型名用于向量元素推断；bool 必须先于 int 判断（bool 是 int 子类）。
    """
    if isinstance(value, bool):
        return "bool", ("true" if value else "false")
    if isinstance(value, int):
        return "int", str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return "double", repr(value)
    if isinstance(value, str):
        return "std::string", _cpp_string(value)
    if isinstance(value, (list, tuple)):
        items = list(value)
        if not items:
            return None  # 空列表无法推断元素类型
        elem_type: str | None = None
        elem_lits: list[str] = []
        for item in items:
            r = _cpp_literal(item)
            if r is None:
                return None
            t, lit = r
            if elem_type is None:
                elem_type = t
            elif elem_type != t:
                return None  # 混合类型不支持
            elem_lits.append(lit)
        if elem_type is None:
            return None
        vec = f"std::vector<{elem_type}>"
        return vec, f"{vec}{{{', '.join(elem_lits)}}}"
    return None


# ----------------------------------------------------------------------
# 测试源码构造
# ----------------------------------------------------------------------

def build_test_source(
    func_name: str,
    header_name: str,
    func_params: list[str],
    test_cases: list[dict],
) -> str | None:
    """确定性构造 C++ 测试源码。

    参数:
        func_name: 函数名。类方法用 "ClassName.method" 格式（如 "Foo.bar"），
            将自动生成对象实例化 + 成员调用；普通函数直接调用。
        header_name: 要 #include 的头文件名（如 "fib.h"、"Foo.h"）
        func_params: 参数名列表（按此顺序生成调用实参，跳过 self/cls）
        test_cases: ``sample_test_cases()`` 的返回值

    返回:
        测试源码字符串；若用例包含不支持类型或无可用断言则返回 None
        （该函数退回仅编译检查，保守跳过数值测试）。
    """
    if not test_cases:
        return None

    # 类方法 Foo.bar -> (Foo, bar)，普通函数 -> (None, func_name)
    if "." in func_name:
        cls_name, method_name = func_name.split(".", 1)
        call_target = method_name
    else:
        cls_name, call_target = None, func_name

    includes: set[str] = {"<cassert>", "<iostream>"}
    assert_lines: list[str] = []
    predecls: list[str] = []  # 期望值预声明（含逗号的 vector 不能直接进 assert 宏）
    usable = 0

    for case in test_cases:
        inputs = case.get("inputs", {})
        output = case.get("output")

        # 组装调用实参（按参数名顺序）
        args: list[str] = []
        ok = True
        for p in func_params:
            if p in ("self", "cls"):
                continue
            arg = inputs.get(p)
            if arg is None:
                ok = False
                break
            r = _cpp_literal(arg["value"])
            if r is None:
                return None  # 参数类型不支持 -> 整个函数跳过数值测试
            t, lit = r
            if "vector" in t:
                includes.add("<vector>")
            if "string" in t:
                includes.add("<string>")
            args.append(lit)

        if not ok:
            continue

        # 期望返回值
        if output is None:
            continue  # 无返回值（None），无法断言
        r = _cpp_literal(output["value"])
        if r is None:
            return None
        t, exp_lit = r
        if "vector" in t:
            includes.add("<vector>")
        if "string" in t:
            includes.add("<string>")

        # vector 字面量含逗号（{1, 2, 3}），放进 assert 宏会被预处理器
        # 当参数分隔符 -> 提为前置变量声明，断言里引用变量名
        if "vector" in t:
            var = f"expected_{usable}"
            predecls.append(f"    {t} {var} = {exp_lit};")
            exp_ref = var
        else:
            exp_ref = exp_lit

        # 组装调用（类方法需要对象实例）
        if cls_name:
            call = f"obj.{call_target}({', '.join(args)})" if args else f"obj.{call_target}()"
        else:
            call = f"{call_target}({', '.join(args)})" if args else f"{call_target}()"
        assert_lines.append(f"    assert({call} == {exp_ref});")
        usable += 1

    if usable == 0:
        return None

    # includes 里已是 "<cassert>" 形式（带尖括号），直接拼成 #include <cassert>
    include_lines = [f'#include "{header_name}"'] + [
        f"#include {inc}" for inc in sorted(includes)
    ]
    # 类方法需要先实例化对象，再调用成员；vector 期望值需预声明
    prelude = f"    {cls_name} obj;\n" if cls_name else ""
    prelude += "\n".join(predecls)
    if prelude:
        prelude += "\n"
    body = "\n".join(assert_lines)
    return "\n".join(include_lines) + (
        "\n\nint main() {\n"
        + prelude
        + body
        + '\n    std::cout << "ALL_TESTS_PASSED" << std::endl;\n'
        + "    return 0;\n}\n"
    )
