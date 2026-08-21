"""购物车演示入口：跨文件调用 cart.py。"""

from cart import Cart, compute_checkout


def main():
    # 第一辆：apple 30*2 + milk 25*2 = 110 > 100 -> 9 折 = 99（不满 200，不包邮）
    cart = Cart()
    cart.add("apple", 30, 2)
    cart.add("milk", 25, 2)
    total, free = compute_checkout(cart)
    print(f"total={total}")
    print(f"free_shipping={free}")

    # 第二辆：laptop 1500 -> 9 折 = 1350（满 200，包邮）
    cart2 = Cart()
    cart2.add("laptop", 1500, 1)
    total2, free2 = compute_checkout(cart2)
    print(f"total2={total2}")
    print(f"free2={free2}")


if __name__ == "__main__":
    main()
