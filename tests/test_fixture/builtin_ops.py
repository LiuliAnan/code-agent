#!/usr/bin/env python3
# 来源: py2many tests/cases/built_ins.py
# 情况: 内建函数 max / min（应映射到 C++ std::max / std::min）


def default_builtins():
    a = str()
    b = bool()
    c = int()
    d = float()
    assert a == ""
    assert b == False
    assert c == 0
    assert d == 0.0
