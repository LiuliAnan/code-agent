#!/usr/bin/env python3
# 来源: py2many tests/cases/bubble_sort.py
# 情况: 列表排序（原地修改 + 返回新列表）

from typing import List


def bubble_sort(seq: List[int]) -> List[int]:
    L = len(seq)
    for _ in range(L):
        for n in range(1, L):
            if seq[n] < seq[n - 1]:
                seq[n - 1], seq[n] = seq[n], seq[n - 1]
    return seq
