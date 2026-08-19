# test_fixture_sudoku

外部真实项目测试夹具：**回溯法数独求解器**。

来源：[kying18/sudoku](https://github.com/kying18/sudoku)（Tech With Tim 的教学项目）
- `sudoku.py` 为原仓库源码（未改动）
- `main.py` 是本工具补的确定性测试驱动（原仓库没有 main.py；
  原仓库 `__main__` 用 `pprint` 打印棋盘，pprint 的换行/缩进格式 C++ 侧无法复刻，
  故测试驱动改用空格分隔输出，聚焦转换逻辑）
- 注意：原仓库的 `sudoku_empty.py`（学生模板，函数体全 `pass`）未包含——
  它与 `sudoku.py` 定义同名函数，触发 parser 的同名冲突检测（Fix 2），
  必须移除才能解析。

## 为什么选它（相对原 12/12 夹具的新覆盖）

| 维度 | 原夹具 | 本夹具 |
|---|---|---|
| 嵌套容器 | 一维 list / dict | **二维 list of list** |
| 返回类型 | list / dict / int | **tuple（find_next_empty 返回 (row, col)/(None, None)）** |
| 控制流 | 简单循环/切片 | **递归回溯 + 原地修改（puzzle[row][col] = guess）** |
| 库依赖 | 无 | 无（纯 stdlib，仅 `pprint`） |

## 预期行为（确定性，实测输出）

Python（golden run）与转换后的 C++（集成运行）实测一致：

```
True
3 9 1 8 5 6 4 2 7
8 6 7 2 3 4 9 1 5
4 2 5 7 1 9 6 8 3
7 5 4 9 6 8 1 3 2
2 1 6 4 7 3 5 9 8
9 3 8 5 2 1 7 6 4
5 4 3 6 9 2 8 7 1
6 7 2 1 8 5 3 4 9
1 8 9 3 4 7 2 5 6
```

（集成比对对第一行做 bool 归一化：C++ `std::boolalpha` 打印小写 `true`，
Python 打印大写 `True`，两侧统一为 1/0 后匹配。）

## 端到端测试结论（2026-08-17，火山方舟 coding plan）

4/4 函数全部转换成功（`reviewed`），集成构建/运行/输出匹配全 True，0 文件跳过。
本次测试暴露并修复了 4 个真实工具缺陷：

1. **runtime_logger 按引用存储可变参数** —— 函数内原地修改容器会污染 trace，
   导致 golden-run 断言与调用时刻状态不一致（is_valid 断言必败）。
2. **test_builder 容器实参内联字面量** —— 非 const 引用参数无法绑定 rvalue，
   编译报 `cannot bind non-const lvalue reference`（solve_sudoku）。
3. **夹具 main.py 是顶层脚本而非 def main()** —— parser 找不到入口，
   集成时无 main.cpp。
4. **依赖签名不一致** —— 调用方生成时看不到依赖的真实 C++ 签名，
   凭 trace 类型猜（find_next_empty 生成 `std::vector<int>`，solve_sudoku 却猜
   `std::optional<std::pair>`），集成编译失败；已在调用方 prompt 注入
   已转换依赖的真实声明。

另有 2 个防御性修复：test_builder 把 tuple 当 vector（tuple 的 C++ 表示不唯一，
跳过数值测试）；集成 bool 归一化补上 C++ 小写 `true/false`（`std::boolalpha`）。
