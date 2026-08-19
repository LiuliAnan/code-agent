"""折扣模块：被 cart.py 跨文件调用（验证多文件项目转换）。

确定性纯函数，无 I/O、无随机。
"""


def apply_discount(price, percent):
    """按整数百分比打折，percent 取值 0-100。"""
    return price * (100 - percent) / 100


def free_shipping_threshold(total):
    """满 200 免运费。"""
    return total >= 200
