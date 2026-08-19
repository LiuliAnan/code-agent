"""确定性 C++ 测试生成器（修复缺陷 1：测试预言钉死为 golden-run oracle）。

测试断言期望值固定来自黄金运行的运行时追踪，不经过 LLM，
repair 循环无法改写 —— 消除 test oracle paradox（循环验证：测试与实现
共享同一错误假设，双双错了还能通过）。

仅支持标量与一维向量等简单类型；不支持的用例类型 → 跳过数值测试（保守，
宁可少测也不造假通过，符合 VIBEPASS"坏测试比没测试更糟"的结论）。
"""

import ast
import json
import math
import re

from code_agent.models.trace import TraceLog

# 去重 + 采样上限（与 code_generator 的提示词保持一致）
_MAX_TEST_CASES = 8


def sample_test_cases(trace_log: TraceLog | None, func_name: str) -> list[dict]:
    """从黄金运行追踪采样测试用例：按 (输入, 输出) 去重 + 上限。

    同时检测非确定性：同一输入组合产生多个不同输出（随机函数 / 状态依赖），
    C++ 重跑无法稳定断言 -> 返回空列表，调用方保守跳过数值测试。

    局限：只能覆盖多次调用且输入重复的函数；只调一次的随机函数（如
    create_population）在此层检测不到，由编译/运行结果兜底。

    返回 ``[{inputs: {参数名: {"type": str, "value": any}},
            output: {"type": str, "value": any} | None}, ...]``
    """
    test_cases: list[dict] = []
    seen: set[str] = set()
    # 非确定性检测：输入键（排除 self/cls）-> 首个输出签名
    seen_inputs: dict[str, str] = {}
    if trace_log and func_name in trace_log.traces:
        for call in trace_log.traces[func_name]:
            case = {"inputs": {}, "output": None}
            in_parts: list[tuple[str, str]] = []
            for arg_name, arg in call.inputs.items():
                # case 始终保留全部参数（含 self/cls），build_test_source 组装
                # 实参时跳过 self/cls，且 _parse_self_args 需从 case 读 self。
                serialized = {"type": arg.type, "value": arg.value}
                case["inputs"][arg_name] = serialized
                # 输入键基于与 case 一致的序列化 dict（对 ArgTrace 对象本身
                # json.dumps 会落到 default=str 的内存地址，每次不同 -> 误判）
                if arg_name in ("self", "cls"):
                    # self 只在 repr 稳定（含构造参数，匹配 "ClsName(...)"）
                    # 时参与区分实例状态；内存地址形态（"<Foo object at 0x...>"）
                    # 忽略，否则每次调用的输入键都不同，检测失效。
                    if not (
                        isinstance(arg.value, str)
                        and re.match(
                            rf"^{re.escape(arg.type)}\((.*)\)$", arg.value, re.DOTALL
                        )
                    ):
                        continue
                in_parts.append(
                    (
                        arg_name,
                        json.dumps(
                            serialized,
                            sort_keys=True,
                            ensure_ascii=False,
                            default=str,
                        ),
                    )
                )
            if call.output:
                case["output"] = {"type": call.output.type, "value": call.output.value}
                # 判定放在全键去重之前，保证每个有输出的调用都被检查
                # （防 _MAX_TEST_CASES 提前 break 漏检）
                in_key = json.dumps(in_parts, ensure_ascii=False)
                out_sig = json.dumps(
                    case["output"],
                    sort_keys=True,
                    ensure_ascii=False,
                    default=str,
                )
                prev = seen_inputs.get(in_key)
                if prev is not None and prev != out_sig:
                    return []
                seen_inputs.setdefault(in_key, out_sig)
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
    if isinstance(value, tuple):
        # tuple 的 C++ 表示不唯一（std::pair / std::tuple / struct 都合理），
        # LLM 可能选任一种，test_builder 无法预知 -> 不支持确定性断言，
        # 跳过数值测试（保守，宁可少测也不造假通过）。
        return None
    if isinstance(value, list):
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
# 类方法对象构造（缺陷：无默认构造类，如 dataclass）
# ----------------------------------------------------------------------

def _parse_self_args(cls_name: str, case: dict) -> tuple[bool, list[str]] | None:
    """从单条 case 的 self 追踪值解析构造函数实参（C++ 字面量列表）。

    self 序列化值来自 runtime_logger：不可 JSON 序列化时存 repr 字符串
    （dataclass 形如 "Rectangle(height=3, length=4)"，含构造参数）。返回三态：

        (True, args)    括号内带参且全部解析成功 -> args 为 C++ 构造实参
        (False, [])     无 self / value 非字符串 / 括号内空 / 不匹配
                        （"<Foo object at 0x...>"）-> 未知，调用方回退默认构造
        None            确认带参但任一字段 _cpp_literal 不支持 -> 保守跳过
    """
    self_arg = (case.get("inputs") or {}).get("self")
    if not self_arg:
        return False, []
    value = self_arg.get("value")
    if not isinstance(value, str):
        return False, []  # 非 repr 形态，无可循构造参数
    m = re.match(rf"^{re.escape(cls_name)}\((.*)\)$", value, re.DOTALL)
    if not m:
        return False, []  # 无构造参数可循（内存地址等）-> 默认构造回退
    inner = m.group(1).strip()
    if not inner:
        return False, []  # 无参构造（ClsName()）-> 默认构造

    # 深度 0 顶层逗号切分（兼容嵌套 list/dict 内部的逗号）
    parts: list[str] = []
    depth = 0
    start = 0
    for i, ch in enumerate(inner):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(inner[start:i].strip())
            start = i + 1
    parts.append(inner[start:].strip())

    # 每段 "字段=值"（dataclass repr）-> ast.literal_eval 还原字面量
    # （只解析字面量，不执行任意代码）-> 逐个 _cpp_literal 校验
    args: list[str] = []
    for part in parts:
        seg = part.split("=", 1)[1].strip() if "=" in part else part.strip()
        try:
            pyval = ast.literal_eval(seg)
        except (ValueError, SyntaxError):
            return None
        r = _cpp_literal(pyval)
        if r is None:
            return None  # 字段类型不支持（嵌套对象等）-> 保守跳过
        args.append(r[1])
    return True, args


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
    obj_predecls: list[str] = []  # 类方法每 case 独立实例化的对象声明
    usable = 0

    for case_idx, case in enumerate(test_cases):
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
                # 容器实参提为具名局部变量：非 const 引用参数不能绑定临时量
                # （rvalue -> "cannot bind non-const lvalue reference"），局部变量
                # 是左值，对 const-ref / 拷贝 / 非 const-ref 三种签名都安全。
                var = f"arg{case_idx}_{p}"
                predecls.append(f"    {t} {var} = {lit};")
                args.append(var)
            else:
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

        # 类方法：每个 case 用自身 trace 的 self 构造实参独立实例化对象。
        # sample_test_cases 按含 self 的全键去重，不同 self（如 Rectangle(3,4)
        # 与 Rectangle(5,5)）是不同 case、输出互斥，单一 obj 会生成冲突断言。
        # self 解析不出（"<Foo object at 0x...>"）-> 默认构造回退，零回归。
        obj_name = None
        if cls_name:
            parsed = _parse_self_args(cls_name, case)
            if parsed is None:
                return None  # 确认带参但构造不了 -> 保守跳过该类方法数值测试
            _, self_args = parsed
            obj_name = f"obj{case_idx}"
            if self_args:
                obj_predecls.append(
                    f"    {cls_name} {obj_name}({', '.join(self_args)});"
                )
            else:
                obj_predecls.append(f"    {cls_name} {obj_name};")

        # 组装调用
        if cls_name:
            call = (
                f"{obj_name}.{call_target}({', '.join(args)})"
                if args
                else f"{obj_name}.{call_target}()"
            )
        else:
            call = (
                f"{call_target}({', '.join(args)})" if args else f"{call_target}()"
            )
        assert_lines.append(f"    assert({call} == {exp_ref});")
        usable += 1

    if usable == 0:
        return None

    # includes 里已是 "<cassert>" 形式（带尖括号），直接拼成 #include <cassert>
    include_lines = [f'#include "{header_name}"'] + [
        f"#include {inc}" for inc in sorted(includes)
    ]
    # 类方法每个 case 已独立实例化对象（obj0/obj1...）；vector 期望值需预声明
    prelude = "\n".join(obj_predecls) + ("\n" if obj_predecls else "")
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
