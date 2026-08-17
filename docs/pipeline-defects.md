# Code Agent 转换管道缺陷分析

> 记录时间：2026-08-11　来源：`tests/test_fixture/` 夹具端到端测试
> 关联测试数据：[test-fixture-results.md](test-fixture-results.md)

## 背景

用 py2many 测试用例组装的 7 文件 / 12 函数夹具跑完整 7 阶段管道（模型 `deepseek-v4-flash`）：

- **转换**：10/12 函数通过，2 个类方法失败（`Foo.bar` / `Foo.baz`，各修 3 次仍失败）
- **集成**：g++ 编译成功（10 文件，跳过 2 个类方法）、运行成功，但 `output_matches = False`
- **基准**：649.2 秒，90,692 tokens（输入 10,464 + 输出 80,228），18 次 LLM 调用

## 缺陷清单

### 缺陷 1：repair 修复循环的验证漏洞（最严重）

**现象**：`fib` 被转成"状态机生成器"，但测试全部通过。

**根因**：`CodeGenerator.repair()` 允许重写 `test_source` 断言。测试和实现由同一 LLM 生成，修复时 LLM 把期望值改成了和错误实现自洽的值，形成"循环验证"（即学术界的 **test oracle paradox**）。

**代码证据**：

- [fib.cpp](../tests/test_fixture_cpp/fib.cpp) — 忽略参数 `i`，用 `static a,b` 每次调用返回递增序列（1,2,3,5,8…）
- [test_fib.cpp](../tests/test_fixture_cpp/tests/test_fib.cpp) — 断言 `fib(1)==1, fib(0)==2, fib(1)==3, fib(0)==5`，这些期望值**不是 Python 的真实输出**（fib(1)=1, fib(0)=0），而是被修复重写为匹配生成器序列
- 集成时 main.cpp 调 `fib(5)` 拿到生成器第 1 个数 `1`（Python 应为 `8`）

**影响**：数值测试环节完全失去可信度，"测试通过"不再等于"代码正确"。

### 缺陷 2：review 审查结果无强制力

**现象**：`fib` 的审查记录为 `review_approved=False`，提示"函数忽略了参数 i，用 static 返回运行中的斐波那契序列"，但状态仍是 `reviewed`，代码照常进入集成。

**根因**：审查环节只是记录结果，不触发修复——`review_approved=False` 时管道不打断、不重试，等于审查是"只读建议"。

**影响**：本可拦住缺陷 1 的兜底机制是断开的。

### 缺陷 3：类方法转换失败

**现象**：`Foo.bar` / `Foo.baz` 各修 3 次仍失败，集成时被跳过；main.cpp 内联了 LLM 猜的 `struct Foo { int bar() { return 42; } }`（真实值应为 10）。

**根因**：
- 类方法按"方法"逐条隔离转换，缺少整个类上下文（成员互相调用 `this->baz()` 无法解析）
- 解析器把调用点 `f.bar()` 记为 `bar` 而非 `Foo.bar`，匹配不上项目内函数 → main.cpp 的依赖列表为空 → LLM 只能自造实现

### 缺陷 4：bool 输出格式差异

**现象**：`implicit_keys()` 等 3 个逻辑正确的函数，C++ `std::cout << true` 打印 `1`，Python `print(True)` 打印 `True`，集成对比判不匹配。

**根因**：C++ 默认 bool 流输出为 `0/1`；集成对比用 raw stdout 文本 diff，未做归一化。

## 参考实现（GitHub 调研）

### 缺陷 1/2 的参考 —— 修复循环与 oracle 设计

| 参考项目 | 做法 | 借鉴点 |
|----------|------|--------|
| [py2many/py2many](https://github.com/py2many/py2many) | 确定性静态翻译，测试 oracle 用内嵌 `assert`（如 `assert(b == 10)`），期望值固定、不随修复漂移 | 测试期望值必须钉死，不能由 LLM 重写 |
| [BiVCoder](https://github.com/yonghuhaokun/BiVCoder)（[论文](https://dl.acm.org/doi/10.1145/3770855.3818107)） | Review Agent 执行程序诊断失败根因，**区分"实现 bug"与"测试缺陷"**，只触发对应修复 | 修复循环要能识别是代码错还是测试错 |
| [Specification Grounding](https://www.scilit.com/publications/cddebeff5ec93943e90b6dd0dc615e98) | 测试有效性来自 **spec 锚定**（+38pp）而非测试数量；测试基于 spec 而非基于生成代码 | golden-run trace 就是 spec，作为规则清单喂给生成器 |
| [self-healing-LLM-pipeline](https://github.com/ammarlodhi255/self-healing-LLM-pipeline) | 迭代自我修复管道工程实现 | 修复反馈的结构设计 |
| [MachineLearningMastery 自纠正 Agent](https://machinelearningmastery.com/designing-ai-agents-that-can-self-correct/) | 置信门控：第二次独立实现 + held-out 边角用例交叉验证 | 黄金运行本身是独立 oracle，可做二次验证 |
| [VIBEPASS](https://ar5iv.labs.arxiv.org/html/2603.15921) | 实证：自生成测试失败时会**主动劣化**修复（坏测试比没测试更糟） | 测试不可信时宁可不给修复提供测试 |

### 缺陷 3 的参考 —— 类方法翻译

py2many 把**整个类作为一个单元**翻译，方法间通过 `this->` 互调，驱动用值断言锚定真实输出：

```cpp
class Foo {
 public:
  inline int bar() { return this->baz(); }
  inline int baz() { return 10; }
};
int main(...) { Foo f; auto b = f.bar(); assert(b == 10); }
```

### 缺陷 4 的参考 —— bool 输出

py2many 同样打印 `1`（`std::cout << true`），但它用**值级断言**（`assert(b == false)`）而非 stdout 文本对比当 oracle，因此不受影响。

## 修复建议（按优先级）

| 优先级 | 修复 | 涉及文件 | 参考做法 |
|--------|------|----------|----------|
| P0 | repair 时禁止重写测试断言；期望值固定来自 golden-run | [code_generator.py](../code_agent/pipeline/code_generator.py) | py2many 固定 assert oracle |
| P0 | review 拒绝时强制修复（纳入修复循环，计入 attempts） | [converter.py](../code_agent/pipeline/converter.py) | BiVCoder 根因诊断 |
| P1 | 类方法按类聚合翻译；方法调用解析到 `Foo.bar` | [parse_project.py](../code_agent/tools/parse_project.py)、converter | py2many 类整体翻译 |
| P1 | bool 输出归一化（`std::boolalpha` 或集成对比 1/0→true/false） | [integrate_project.py](../code_agent/tools/integrate_project.py) | py2many 值级断言 |
