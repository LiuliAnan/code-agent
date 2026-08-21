"""定向验证：类型守卫第 5 种形态（赋值后迭代 auto 变量）。

实证来源（2026-08-14 最终回归 failed）：LLM 对 main 生成新形态：
    auto ik = implicit_keys();                  // 或 auto&& ik = ...
    std::cout << "implicit_keys = {";
    bool first = true;
    for (const auto& kv : ik) { ... }           // 或 : *ik（repair 误加解引用）
    std::cout << "}" << std::endl;
标量（bool）被当容器迭代 -> 整段改写为直接输出；
容器（list）被误加 * 解引用 -> 去星号。

跑法：python 测试/单元测试/test_guard_form5.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from code_agent.models.function import FuncSymbol
from code_agent.models.trace import ArgTrace, FuncCallTrace, TraceLog
from code_agent.pipeline.converter import Converter


def make_trace(types: dict[str, str]) -> TraceLog:
    return TraceLog(
        traces={
            dep: [FuncCallTrace(output=ArgTrace(type=t, value=None))]
            for dep, t in types.items()
        }
    )


def make_func(calls: list[str]) -> FuncSymbol:
    return FuncSymbol(name="main", file="x.py", line=1, params=[], calls=calls)


BOOL_SRC = """    auto ik = implicit_keys();
    std::cout << "implicit_keys = {";
    bool first = true;
    for (const auto& kv : ik) {
        if (!first) std::cout << ", ";
        first = false;
        std::cout << kv;
    }
    std::cout << "}" << std::endl;
"""

BOOL_SRC_REF = """    auto&& ik = implicit_keys();
    std::cout << "implicit_keys = {";
    bool first = true;
    for (const auto& kv : *ik) {
        if (!first) std::cout << ", ";
        first = false;
        std::cout << kv;
    }
    std::cout << "}" << std::endl;
"""

# 真实磁盘形态：explicit_keys 块复用 first（无 bool 声明，first 已在前面声明）
BOOL_SRC_REUSE = """    auto&& ek = explicit_keys();
    std::cout << "explicit_keys = {";
    first = true;
    for (const auto& kv : *ek) {
        if (!first) std::cout << ", ";
        std::cout << kv.first << ": " << kv.second;
        first = false;
    }
    std::cout << "}" << std::endl;
"""

# 声明形式（bool first）改写后保留声明（对齐前导缩进 4 空格）：
# 后续复用 first 的块才能编译
BOOL_EXPECT = (
    '    bool first = true;\n'
    '    std::cout << "implicit_keys = " << '
    '(implicit_keys() ? "True" : "False") << std::endl;\n'
)
BOOL_EXPECT_REUSE = (
    '    std::cout << "explicit_keys = " << '
    '(explicit_keys() ? "True" : "False") << std::endl;\n'
)

# 真实磁盘 dict_values 形态：复用 first（无 bool）+ "]" 闭合（不是 "}"）
DICT_BOOL_SRC = """    auto&& dv = dict_values();
    std::cout << "dict_values = [";
    first = true;
    for (const auto& v : *dv) {
        if (!first) std::cout << ", ";
        first = false;
        std::cout << v;
    }
    std::cout << "]" << std::endl;
"""

DICT_BOOL_EXPECT = (
    '    std::cout << "dict_values = " << '
    '(dict_values() ? "True" : "False") << std::endl;\n'
)

# 容器去星号机制测试（独立验证：若未来 LLM 对真 list 依赖误加 *var，
# 容器分支应去掉 * 而非整段改写——注意真实 fixture 的 dict_values 是 bool，
# 不走这条分支）
LIST_SRC = """    auto&& dv = dict_values();
    std::cout << "dict_values = [";
    bool first = true;
    for (const auto& v : *dv) {
        if (!first) std::cout << ", ";
        first = false;
        std::cout << v;
    }
    std::cout << "]" << std::endl;
"""

LIST_EXPECT = """    auto&& dv = dict_values();
    std::cout << "dict_values = [";
    bool first = true;
    for (const auto& v : dv) {
        if (!first) std::cout << ", ";
        first = false;
        std::cout << v;
    }
    std::cout << "]" << std::endl;
"""

# 已正确处理（直接输出）不应被误改：幂等
CORRECT_SRC = (
    '    std::cout << "implicit_keys = " << '
    '(implicit_keys() ? "True" : "False") << std::endl;\n'
)


def main() -> None:
    failures = []
    # 真实类型：implicit_keys/explicit_keys/dict_values 三个都是 bool
    trace = make_trace({"implicit_keys": "bool", "explicit_keys": "bool",
                        "dict_values": "bool"})
    # 容器去星号机制用独立 trace（dict_values=list）
    trace_list = make_trace({"dict_values": "list"})

    def check(name: str, src: str, expected: str, calls: list[str],
              tr: TraceLog | None = None) -> None:
        func = make_func(calls)
        out = Converter._apply_type_guard(src, func, tr or trace)
        if out == expected:
            print(f"  PASS {name}")
        else:
            print(f"  FAIL {name}")
            print("    ---- 实际 ----")
            print(out)
            print("    ---- 期望 ----")
            print(expected)
            failures.append(name)

    # 1. bool 标量：auto + 无星号（声明 first）
    check("bool auto+ik", BOOL_SRC, BOOL_EXPECT, ["implicit_keys"])
    # 2. bool 标量：auto&& + *ik（实证磁盘形态）
    check("bool auto&&+*ik", BOOL_SRC_REF, BOOL_EXPECT, ["implicit_keys"])
    # 2b. bool 标量：复用 first 变量（无 bool 声明，实证磁盘 explicit_keys 形态）
    check("bool reuse-first", BOOL_SRC_REUSE, BOOL_EXPECT_REUSE, ["explicit_keys"])
    # 2c. bool 标量：复用 first + "]" 闭合（实证磁盘 dict_values 形态）
    check("bool dict_values-]", DICT_BOOL_SRC, DICT_BOOL_EXPECT, ["dict_values"])
    # 3. 容器去星号机制（独立验证，真实 dict_values 是 bool 不走这条）
    check("list auto&&+*dv", LIST_SRC, LIST_EXPECT, ["dict_values"], trace_list)
    # 4. 幂等：已正确输出不被误改
    check("idempotent", CORRECT_SRC, CORRECT_SRC, ["implicit_keys"])
    # 5. 混合：真实磁盘三块（声明 + 复用 + 复用]）模拟 main 真实情况
    mixed = BOOL_SRC_REF + "\n" + BOOL_SRC_REUSE + "\n" + DICT_BOOL_SRC
    mixed_expect = BOOL_EXPECT + "\n" + BOOL_EXPECT_REUSE + "\n" + DICT_BOOL_EXPECT
    check("mixed 3deps", mixed, mixed_expect, ["implicit_keys", "explicit_keys", "dict_values"])

    if failures:
        print(f"\nFAILED: {failures}")
        sys.exit(1)
    print("\n全部通过")


if __name__ == "__main__":
    main()
