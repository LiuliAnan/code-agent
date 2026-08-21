"""定向验证：类方法测试桩的带参构造（缺陷 B，py2many 夹具暴露）。

test_builder 原预置 `{cls} obj;` 默认构造，Rectangle 是 dataclass（必填
height/length）-> 读未初始化字段 + 交替断言必败。修复后从 trace 的 self repr
（"Rectangle(height=3, length=4)"）解析构造实参，每 case 独立实例化；
解析不出 -> 默认构造回退（零回归）；确认带参但解析失败 -> 保守跳过。

跑法：python 测试/单元测试/test_class_prelude.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from code_agent.pipeline.test_builder import build_test_source, _parse_self_args


def rect_case(height: int, length: int, is_square: bool) -> dict:
    return {
        "inputs": {
            "self": {
                "type": "Rectangle",
                "value": f"Rectangle(height={height}, length={length})",
            }
        },
        "output": {"type": "bool", "value": is_square},
    }


# 1. 带参 dataclass self -> 生成 Rectangle obj0(3, 4); + obj0.is_square()
src = build_test_source(
    "Rectangle.is_square", "Rectangle.h", ["self"],
    [rect_case(3, 4, False)],
)
assert src is not None, "T1 no source"
assert "Rectangle obj0(3, 4);" in src, f"T1 no ctor: {src}"
assert "assert(obj0.is_square() == false);" in src, f"T1 no call: {src}"
print("T1 带参构造 OK")

# 2. 多 case 不同 self -> 各自实例化，互斥断言不冲突
src = build_test_source(
    "Rectangle.is_square", "Rectangle.h", ["self"],
    [rect_case(3, 4, False), rect_case(5, 5, True)],
)
assert "Rectangle obj0(3, 4);" in src and "Rectangle obj1(5, 5);" in src, f"T2: {src}"
assert "assert(obj0.is_square() == false);" in src, f"T2: {src}"
assert "assert(obj1.is_square() == true);" in src, f"T2: {src}"
print("T2 每 case 独立实例化 OK")

# 3. 无构造参数 self（内存地址）-> 默认构造回退（零回归）
src = build_test_source(
    "Rectangle.is_square", "Rectangle.h", ["self"],
    [{"inputs": {"self": {"type": "Rectangle", "value": "<Rectangle object at 0x7f8a>"}},
      "output": {"type": "bool", "value": False}}],
)
assert src is not None and "Rectangle obj0;" in src, f"T3: {src}"
print("T3 默认构造回退 OK")

# 4. 构造参数含不支持类型（嵌套对象 literal_eval 失败）-> 保守跳过
cases = [rect_case(3, 4, False)]
cases[0]["inputs"]["self"]["value"] = "Rectangle(height=Rect(3), length=4)"
assert build_test_source("Rectangle.is_square", "Rectangle.h", ["self"], cases) is None, "T4 fail"
print("T4 解析失败保守跳过 OK")

# 5. 普通函数（无 cls_name）-> prelude 与改动前一致（零回归）
src = build_test_source(
    "fib", "fib.h", ["n"],
    [{"inputs": {"n": {"type": "int", "value": 5}}, "output": {"type": "int", "value": 5}}],
)
assert src is not None and "assert(fib(5) == 5);" in src, f"T5: {src}"
body = src.split("int main()", 1)[1]
assert "obj" not in body.split("assert")[0], f"T5 unexpected obj: {src}"
print("T5 普通函数零回归 OK")

# 6. _parse_self_args 三态：带参 / 未知 / 带参解析失败
st, args = _parse_self_args("Foo", {"inputs": {"self": {"type": "Foo", "value": "Foo(1, 2)"}}})
assert st is True and args == ["1", "2"], f"T6a {st} {args}"
st, args = _parse_self_args("Foo", {"inputs": {"self": {"type": "Foo", "value": "<Foo object at 0x1>"}}})
assert st is False and args == [], f"T6b {st} {args}"
assert _parse_self_args("Foo", {"inputs": {"self": {"type": "Foo", "value": "Foo(a=Rect(1))"}}}) is None, "T6c fail"
print("T6 _parse_self_args 三态 OK")

# 7. 位置形式构造参数 + 字符串字段
st, args = _parse_self_args("Point", {"inputs": {"self": {"type": "Point", "value": "Point(1, 'x')"}}})
assert st is True and args == ["1", '"x"'], f"T7 {st} {args}"
print("T7 位置参数 + 字符串 OK")

print("=== test_class_prelude 全部通过 ===")
