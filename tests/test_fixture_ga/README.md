# test_fixture_ga

外部真实项目测试夹具：**遗传算法求解目标字符串（`Hello World!`）**。

来源：[2black0/Simple-Genetic-Algorithm-in-Python](https://github.com/2black0/Simple-Genetic-Algorithm-in-Python)
- `genetic_algorithm.py` 为原仓库源码（基于 **numpy** 随机数，无其他第三方依赖）
- `main.py` 是本工具补的**确定性**测试驱动——原仓库主程序是
  `while 1` 无限循环 + `datetime.datetime.now()` 时间戳，输出不确定，
  无法做 golden-run 比对。驱动固定 `np.random.seed(42)` + 20 代演化，
  打印每代 best gene + fitness，复用原仓库全部纯函数
- **夹具改动**：原仓库的主程序是无守卫的顶层代码，import 即执行
  （含无限循环 + 时间戳，golden-run 不确定），已包进
  `if __name__ == "__main__":` 使 import 无副作用（同 sudoku 夹具
  移除 sudoku_empty.py 的处理方式）。纯函数部分未改动。

## 为什么选它（相对 sudoku 夹具的新覆盖）

| 维度 | sudoku 夹具 | 本夹具 |
|---|---|---|
| 随机性 | 无 | **numpy 随机数（create_gen / mutation 内部）** |
| 容器 | 二维 list of list | **dict（基因字符串 → fitness 分数）** |
| 键类型 | int 索引 | **字符串键的 dict** |
| 字符串处理 | 极少 | **逐字符拼接/切片/比较** |
| 关键逻辑 | 递归回溯 | **max/min by key 选择、dict 原地增删** |

## 预期行为（确定性，实测输出）

`main.py` 固定 `np.random.seed(33)` 跑 200 代（无改进轮次自动跳过，
每代严格改进才保留），输出形如（seed 33 实测 6 行改进到 50%）：

```
Target Word : Hello World!
Max Population : 10
Mutation Rate : 0.2
----------------------------------------------
The Best	Fitness
----------------------------------------------
```
后接每代 best gene + fitness（百分数，`round(..., 2)`）。

## 端到端测试结论（2026-08-18，火山方舟 coding plan）

**结果：11 个函数 6 reviewed / 5 failed，集成失败（main 转换失败 → 无入口，
链接报 `undefined reference to 'WinMain'`）。**

Reviewed（6）：calculate_fitness、crossover、regeneration、bestgen、
bestfitness、display —— 全部纯函数，编译通过（多数跳过数值测试因 dict
返回类型不受 test_builder 支持）。

Failed（5）分三类原因：

1. **非确定性缺陷（本夹具核心发现，工具缺陷）**：`create_gen` 冻结
   golden-run 的随机串断言，`assert(create_gen(12) == "4'xb2iYc]s.J")`
   每次 C++ 重跑必然不同 → 测试必败，repair 超时救不回。
   **根因**：golden-run oracle 假定函数确定性。随机函数（同输入→不同输出）
   没有被检测，具体随机值被钉死做断言。这与 tuple / 空 list 的"保守跳过"
   处理形成对照——工具应对非确定性函数也保守跳过数值测试。
   **修复方向**：`sample_test_cases` 检测"同一输入组合映射多个不同输出"→
   判为非确定 → 跳过数值测试（只覆盖被多次调用的随机函数；
   `create_population` 只调用一次，检测不到，属固有局限）。
2. **服务波动（鲁棒性）**：`mutation` 两次生成空响应
   （`Expecting value: line 1 column 1 (char 0)`）→ FAILED；多个
   review >60s / repair >120s 硬超时直接判 FAILED（`create_population`、
   `selection` 的审查意见本身合理，但 repair 超时导致失败）。生成已有
   2 次重试，review/repair 超时后无重试机制。
3. **级联失败**：mutation 失败 → main 缺 mutation.h 编译失败 → main 失败
   → 集成无入口。依赖失败的级联是合理行为，但入口的失败让整个集成不可用。

**LLM 对随机函数的翻译**：`np.random.randint(32,126,size=n)` 被降级为
`std::mt19937 + std::random_device + uniform_int_distribution`，思路正确
（Python 与 C++ RNG 序列不同，无法逐值复刻——这正是非确定检测要解决的问题）。

## 关键观察点（本夹具想验证的转换风险）

1. **随机函数**：`create_gen` / `mutation` 内部调 `np.random.*`。Python 与 C++
   RNG 序列必然不同——test_builder 冻结 golden-run 里的具体随机值做断言，
   转换后的 C++ 在随机函数上必败。**已确认是真实工具缺陷**（见上）。
2. **dict 类型**：`populasi` 是 `dict[str, float]`，C++ 侧映射为
   `std::map<std::string, double>`（create_population/regeneration/bestgen/
   bestfitness/display）或 `std::vector<std::pair<...>>`（selection）——
   LLM 对同一 dict 的容器选择不稳定，两处签名不一致
   （create_population 返回 map，selection 却接收 vector<pair>）。
3. **numpy 调用**：`np.random.randint(32,126,size=n)` 返回数组 →
   `''.join(chr(i) for i in ...)`。LLM 降级为纯 C++ 随机（std::mt19937）。
