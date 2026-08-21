"""缺陷 7：依赖类声明注入 —— show 引用 Rectangle.height_ 而非猜 height。

覆盖：
- _extract_declaration 用短方法名（is_square）从类 header 提取声明
- _class_base 拆分带点名称
- _build_dep_signatures：方法依赖先注入父类声明（真实字段名）再注入方法声明；
  未转换依赖不进表；无依赖返回空表
"""

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from code_agent.pipeline.converter import Converter

RECT_H = """\
#pragma once

class Rectangle {
public:
    Rectangle(int length, int height);
    bool is_square() const;

private:
    int length_;
    int height_;
};
"""


def _graph(func_names):
    return types.SimpleNamespace(functions={n: object() for n in func_names})


def t1_extract_short_method_name():
    decl = Converter._extract_declaration(RECT_H, "is_square")
    assert decl == "bool is_square() const", decl
    print("T1 短方法名提取声明 OK")


def t2_class_base_split():
    assert Converter._class_base("Rectangle.is_square") == "Rectangle"
    assert Converter._class_base("fib") == "fib"
    print("T2 _class_base 拆分 OK")


def t3_dotted_dep_injects_class_and_method():
    graph = _graph(["Rectangle.is_square"])
    converted = {
        "Rectangle": RECT_H,
        "Rectangle.is_square": "bool is_square() const",
    }
    sigs = Converter._build_dep_signatures(
        ["Rectangle.is_square"], graph, converted
    )
    assert sigs["Rectangle.is_square"] == (
        RECT_H + "\n" + "bool is_square() const"
    ), sigs
    print("T3 方法依赖注入类声明+方法声明 OK")


def t4_plain_dep_injects_decl():
    graph = _graph(["fib"])
    converted = {"fib": "int fib(int n)"}
    sigs = Converter._build_dep_signatures(["fib"], graph, converted)
    assert sigs["fib"] == "int fib(int n)", sigs
    print("T4 普通依赖注入声明 OK")


def t5_unconverted_dep_excluded():
    graph = _graph(["Rectangle.is_square", "show"])
    converted = {"Rectangle": RECT_H}
    # Rectangle.is_square 未转换（converted_decls 无其声明）-> 仍注入类声明
    sigs = Converter._build_dep_signatures(
        ["Rectangle.is_square"], graph, converted
    )
    assert sigs["Rectangle.is_square"] == RECT_H, sigs
    # 完全未转换的依赖不进表
    sigs2 = Converter._build_dep_signatures(["show"], graph, {})
    assert sigs2 == {}, sigs2
    print("T5 未转换依赖不进表 / 类声明仍注入 OK")


def t6_no_deps_empty():
    graph = _graph(["main"])
    sigs = Converter._build_dep_signatures([], graph, {"fib": "int fib(int n)"})
    assert sigs == {}, sigs
    print("T6 无依赖返回空表 OK")


if __name__ == "__main__":
    t1_extract_short_method_name()
    t2_class_base_split()
    t3_dotted_dep_injects_class_and_method()
    t4_plain_dep_injects_decl()
    t5_unconverted_dep_excluded()
    t6_no_deps_empty()
    print("=== test_class_decl_injection 全部通过 ===")
