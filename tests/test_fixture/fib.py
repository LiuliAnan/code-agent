#!/usr/bin/env python3
# 来源: py2many tests/cases/fib.py
# 情况: 递归 + 数学


def fib(i: int) -> int:
    if i == 0 or i == 1:
        return 1
    return fib(i - 1) + fib(i - 2)


if __name__ == "__main__":
    print(fib(5))
