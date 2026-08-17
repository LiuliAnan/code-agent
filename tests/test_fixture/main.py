#!/usr/bin/env python3
"""多文件转换测试夹具 —— 驱动入口。

调用各模块的函数并打印确定性输出，供 golden run / 集成比对使用。
所有模块函数来自 py2many 的测试用例（来源见 README.md）。
"""

from fib import fib
from builtin_ops import default_builtins
from string_utils import str_methods
from dict_utils import (
    implicit_keys,
    explicit_keys,
    dict_values,
    return_dict_index_str,
    return_dict_index_int,
)
from sort_utils import bubble_sort
from shapes import Foo


def main() -> None:
    # 递归 + 数学
    print(f"fib(5) = {fib(5)}")
    print(f"fib(6) = {fib(6)}")

    # 内建函数（cpp_builtin 分类候选）
    default_builtins()
    print(f"max(1, 2) = {max(1, 2)}")
    print(f"min(1, 2) = {min(1, 2)}")

    # 字典操作
    print(f"implicit_keys = {implicit_keys()}")
    print(f"explicit_keys = {explicit_keys()}")
    print(f"dict_values = {dict_values()}")
    print(f"dict['KEY'] = {return_dict_index_str('KEY')}")
    print(f"dict[1] = {return_dict_index_int(1)}")

    # 列表排序
    unsorted = [14, 11, 19, 5, 16, 10, 19, 12, 5, 12]
    print(f"bubble_sort = {bubble_sort(unsorted)}")

    # 类方法
    f = Foo()
    print(f"Foo.bar = {f.bar()}")

    # 字符串方法
    str_methods()


if __name__ == "__main__":
    main()
