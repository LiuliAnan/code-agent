"""定向验证：非确定性函数检测（缺陷 A，GA 夹具暴露）。

GA 的 random.choice/np.random 函数同输入多次调用返回不同输出，sample_test_cases
按 (输入,输出) 整体去重会生成互斥断言 -> 修复后检测"同一输入组合产生多个不同
输出"即返回空列表，调用方保守跳过数值测试。

跑法：python 测试/单元测试/test_nondet.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from code_agent.models.trace import ArgTrace, FuncCallTrace, TraceLog
from code_agent.pipeline.test_builder import sample_test_cases


def call(inputs: dict, output=None) -> FuncCallTrace:
    return FuncCallTrace(
        inputs={k: ArgTrace(type=t, value=v) for k, (t, v) in inputs.items()},
        output=ArgTrace(type=output[0], value=output[1]) if output else None,
    )


def trace(func_calls: list[FuncCallTrace]) -> TraceLog:
    return TraceLog(traces={"f": func_calls})


# 1. 同输入 -> 不同输出 = 非确定性 -> 返回空列表（保守跳过）
cases = sample_test_cases(
    trace([call({"x": ("int", 5)}, ("int", 10)),
           call({"x": ("int", 5)}, ("int", 20))]),
    "f",
)
assert cases == [], f"T1 fail: {cases}"
print("T1 同输入不同输出 -> 空列表 OK")

# 2. 同输入 -> 同输出 = 正常去重（不误杀）
cases = sample_test_cases(
    trace([call({"x": ("int", 5)}, ("int", 10)),
           call({"x": ("int", 5)}, ("int", 10)),
           call({"x": ("int", 7)}, ("int", 14))]),
    "f",
)
assert len(cases) == 2, f"T2 fail: {cases}"
print("T2 确定性去重不误杀 OK")

# 3. 类方法：self 构造参数不同（Rectangle(3,4) vs Rectangle(5,5)）-> 不同输入，
#    输出不同属正常，不判非确定性；且 case 里保留 self（缺陷 B 依赖）
cases = sample_test_cases(
    trace([call({"self": ("Rectangle", "Rectangle(height=3, length=4)")}, ("bool", False)),
           call({"self": ("Rectangle", "Rectangle(height=5, length=5)")}, ("bool", True))]),
    "f",
)
assert len(cases) == 2, f"T3 fail: {cases}"
assert cases[0]["inputs"]["self"]["value"] == "Rectangle(height=3, length=4)", "T3 self kept"
print("T3 类方法稳定 self 参与区分不误杀 OK")

# 4. 同 self + 同其他参数 -> 不同输出 = 非确定性
cases = sample_test_cases(
    trace([call({"self": ("Rectangle", "Rectangle(height=3, length=4)")}, ("bool", False)),
           call({"self": ("Rectangle", "Rectangle(height=3, length=4)")}, ("bool", True))]),
    "f",
)
assert cases == [], f"T4 fail: {cases}"
print("T4 稳定 self 参与检测非确定性 OK")

# 5. 无构造参数 self（内存地址）-> 忽略进输入键，不误判非确定性（保留去重）
cases = sample_test_cases(
    trace([call({"self": ("Foo", "<Foo object at 0x7f8a>")}, ("int", 1)),
           call({"self": ("Foo", "<Foo object at 0x7f8b>")}, ("int", 1))]),
    "f",
)
assert len(cases) == 2, f"T5 fail: {cases}"
print("T5 内存地址 self 忽略不误判 OK")

# 6. 无输出（None 返回值）不参与判定（有输出 call 混排仍正常）
cases = sample_test_cases(
    trace([call({"x": ("int", 1)}, None),
           call({"x": ("int", 1)}, ("int", 3)),
           call({"x": ("int", 1)}, ("int", 3))]),
    "f",
)
assert len(cases) == 2, f"T6 fail: {cases}"
print("T6 无输出调用不参与判定 OK")

# 7. 混合类型输入（list 参数）的确定性检测
cases = sample_test_cases(
    trace([call({"lst": ("list", [1, 2])}, ("int", 3)),
           call({"lst": ("list", [1, 2])}, ("int", 5))]),
    "f",
)
assert cases == [], f"T7 fail: {cases}"
print("T7 容器参数非确定性检测 OK")

print("=== test_nondet 全部通过 ===")
