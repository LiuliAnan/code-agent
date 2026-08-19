"""购物车模块：含一个类（Cart）与一个跨文件结算函数。

类方法 add 原地修改（None 返回），total 只读聚合；compute_checkout
跨文件调用 discount.py 的函数（验证文件粒度依赖 + 集成链接）。
"""

from discount import apply_discount, free_shipping_threshold


class Cart:
    def __init__(self):
        self.items = []  # 每项 [name, price, qty]

    def add(self, name, price, qty):
        self.items.append([name, price, qty])

    def total(self):
        return sum(p * q for _, p, q in self.items)


def compute_checkout(cart):
    """结算：满 100 打 9 折，再判断是否免运费。返回 (总价, 是否免运费)。"""
    total = cart.total()
    if total > 100:
        total = apply_discount(total, 10)
    free = free_shipping_threshold(total)
    return total, free
