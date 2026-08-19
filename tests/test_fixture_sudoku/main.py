"""测试驱动：对示例棋盘跑 solve_sudoku，打印结果与解出的棋盘。

设计为确定性输出（供 Python/C++ 集成比对）：
    第 1 行：solve_sudoku 返回值（True/False，集成层做布尔归一化 1/0）
    之后 9 行：每行是空格分隔的一行解（9 个数字）

入口必须定义为 def main() 函数（而非顶层脚本）：
parse_project(folder, "main") 要求入口是可解析的函数符号，
顶层脚本没有函数定义 -> graph 无入口 -> 集成时无 main.cpp。

不使用 pprint：pprint 的换行/缩进是 Python 特定格式化，C++ 侧无法复刻，
集成比对会因格式而非逻辑误判——测试目标是转换逻辑而非复刻 pprint。
"""
from sudoku import solve_sudoku


def main() -> None:
    board = [
        [3, 9, -1, -1, 5, -1, -1, -1, -1],
        [-1, -1, -1, 2, -1, -1, -1, -1, 5],
        [-1, -1, -1, 7, 1, 9, -1, 8, -1],
        [-1, 5, -1, -1, 6, 8, -1, -1, -1],
        [2, -1, 6, -1, -1, 3, -1, -1, -1],
        [-1, -1, -1, -1, -1, -1, -1, -1, 4],
        [5, -1, -1, -1, -1, -1, -1, -1, -1],
        [6, 7, -1, 1, -1, 5, -1, 4, -1],
        [1, -1, 9, -1, -1, -1, 2, -1, -1],
    ]

    print(solve_sudoku(board))
    for row in board:
        print(" ".join(str(x) for x in row))


if __name__ == "__main__":
    main()
