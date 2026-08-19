"""确定性测试驱动：统一调度 py2many 的 5 个示例文件。

每个示例文件本身带 `if __name__ == "__main__":` 守卫（import 无副作用），
本驱动 import 全部示例的函数/类并按固定顺序打印确定性的综合输出，
供 golden-run 与 C++ 集成比对。
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bubble_sort import bubble_sort
from classes import Foo
from comparison import compare_with_integer_variable, use_zero_for_comparison
from dict import (
    dict_values,
    explicit_keys,
    implicit_keys,
    return_dict_index_int,
    return_dict_index_str,
)
from rect import Rectangle, show as rect_show


def main() -> None:
    # --- classes.py: Foo.bar() -> Foo.baz() = 10 ---
    f = Foo()
    print(f.bar())

    # --- bubble_sort.py: 原地冒泡排序 ---
    unsorted = [14, 11, 19, 5, 16, 10, 19, 12, 5, 12]
    print(bubble_sort(unsorted))

    # --- dict.py: 成员/键/值检查 + 索引取值 ---
    print(implicit_keys())
    print(explicit_keys())
    print(dict_values())
    print(return_dict_index_str("KEY"))
    print(return_dict_index_int(1))

    # --- comparison.py: 整数真值判断（无返回值）---
    compare_with_integer_variable()
    use_zero_for_comparison()
    print("comparison-ok")

    # --- rect.py: dataclass 矩形 + is_square ---
    rect_show()
    r = Rectangle(height=3, length=4)
    print(r.is_square())
    r2 = Rectangle(height=5, length=5)
    print(r2.is_square())


if __name__ == "__main__":
    main()
