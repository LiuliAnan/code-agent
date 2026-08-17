# main 入口函数转换缺陷 —— 依赖函数类型信息缺失导致 LLM 猜错

> 记录时间：2026-08-12　来源：`tests/test_fixture/` 夹具端到端测试（第 5 轮）
> 关联：[pipeline-defects.md](pipeline-defects.md)（既有缺陷）、[test-fixture-results.md](test-fixture-results.md)

## 背景

第 5 轮完整测试：**11/12 函数 reviewed**，唯一失败的是 `main`（入口驱动函数）。

此前各轮 main 的失败原因是 generate 硬超时（服务端响应 21~94s 波动，60s 必拦）。
已实施修复：generate 场景单独放宽到 `LLM_GENERATE_TIMEOUT = 120`（[timeouts.py](../code_agent/pipeline/timeouts.py)），
main 的 generate 得以通过（实测 52.7s）。但暴露了**更深的语义错误**——LLM 生成代码质量不对，
repair 又 60s 超时，main 仍 failed。

## 缺陷：LLM 被函数名误导，生成错误语义的调用

### 现象

生成的 `main.cpp` 用 `print_vector(implicit_keys())` 迭代 `implicit_keys()`，
但该函数实际返回 `bool`，编译报：

```
main.cpp: In instantiation of 'main()::<lambda(const auto:1&)> [with auto:1 = bool]':
    print_vector(implicit_keys());
error: 'begin' was not declared in this scope; did you mean 'std::begin'?
```

### 根因

**1. 生成 main 时 LLM 拿不到任何类型信息。**

`CodeGenerator._build_generate_message` 只在 `trace_log.traces[func.name]` 有记录时附上类型。
`main` 是入口驱动函数（返回 `None`，无输出追踪），提示词落入 `"No runtime type info available."`，
LLM 只能靠函数名猜类型。

**2. 函数名有误导性，恰好踩中猜测盲区。**

Python 源码（[dict_utils.py](../tests/test_fixture/dict_utils.py)）：

```python
def implicit_keys():
    CODES = {"KEY": 1}
    return "KEY" in CODES        # 返回 bool，不是 keys 列表
```

函数名 `implicit_keys` 听起来像"隐式键列表"，LLM 生成 main 时把
`implicit_keys()` 当可迭代容器（`std::vector`），用 range-for 打印——
而 `implicit_keys` 的 C++ 转换本身是**正确**的（`bool`，测试通过）。

**3. 依赖函数的真实类型明明在 golden-run trace 里，却没喂给 LLM。**

`implicit_keys` 的 trace 记录了返回类型 `bool`，converter 生成 main 时也传了
`dependencies`（函数名列表），但 `_build_generate_message` 只列函数名，不附返回类型。

**4. repair 超时掩盖真实错误。**

converter 把 repair 超时消息写入 `compile_errors`，覆盖了真正的编译错误——
`conversion_report.json` 里 main 的 `compile_errors` 只有
`codegen...超时（>60秒）`，看不到 `'begin' was not declared`，调试被误导。

### 输入 vs 输出对照

| 环节 | 内容 | 说明 |
|------|------|------|
| Python 输入 | `print(f"implicit_keys = {implicit_keys()}")` | Python 打印 `True`（bool） |
| Python 定义 | `return "KEY" in CODES` | `implicit_keys` 返回 bool |
| C++ 输出（LLM 猜） | `print_vector(implicit_keys())` | 把 bool 当 vector 迭代 |
| C++ 正确应输出 | `std::cout << implicit_keys()`（bool 打印）或按 main.py 原样 | 语义对齐 Python |

### 影响

- main 无法转换成功 → 集成阶段无 `main()` 入口 → g++ 链接报
  `undefined reference to WinMain`，`build_success = False`
- 即便 repair 有足够时间，也是"猜错→看错误→改"的碰运气流程，浪费 token 且不稳定

## 修复建议

| 优先级 | 修复 | 涉及文件 |
|--------|------|----------|
| P1 | `_build_generate_message` 对 dependencies 附上各自运行时返回类型（读 `trace_log.traces`），避免 LLM 猜错 | [code_generator.py](../code_agent/pipeline/code_generator.py) |
| P2 | repair 超时时**保留原始编译错误**（不覆盖），便于定位真实问题 | [converter.py](../code_agent/pipeline/converter.py) |
| P2 | repair 超时按需放宽（当前 60s；大函数 repair 响应慢） | [timeouts.py](../code_agent/pipeline/timeouts.py) |

## 状态

- [x] P1 依赖函数类型信息注入 —— 已实施且验证有效（见下）
- [x] P2 保留原始编译错误 —— 已修复（2026-08-12）：converter 的 7 处
  `except TimeoutError` 不再用 `str(exc)` 覆盖，改为
  `f"{原始错误}\n[repair 超时: {exc}]"`（含 _compile_loop / _test_loop /
  _compile_class_loop / _test_class_loop / _review_gate），mock 验证通过
- [x] P2 repair 超时放宽到 120s —— 已实施，但**验证证明救不了 main**（见下）
- [x] **类型守卫后处理（决定性修复）** —— `converter._apply_type_guard`（见下）
- [x] **最终验证：完整管道 12/12 reviewed，集成构建/运行/输出匹配全 True**
- 已验证：generate 120s 放宽生效（str_methods 80.9s 通过；main 52.7s 通过）
- 已验证：注入依赖类型信息后 main 一次生成正确（51.9s 直接通过，编译 OK，
  不再出现 `print_vector(bool)`）——**P1 是让 main 通过的决定性修复**
- 验证失败：单独拿坏版本 main.cpp 喂 repair，120s 硬超时仍不够
  （deepseek-v4-flash 对"长错误 + 完整源码 + 输出长修复"响应 >120s）
- 验证通过（2026-08-12 末轮）：LLM 生成本次为直接 `cout << bool` 形式，守卫未触发
  （幂等），配合集成层 bool 归一化天然匹配——12/12 达成

## 类型守卫后处理（2026-08-12 决定性修复）

软性类型提示对 deepseek-v4-flash **不可靠**（两次实证：第 7 轮 + 完整管道重跑，
LLM 都忽略 `Runtime return types` 提示，把返回 bool 的 `implicit_keys`/
`explicit_keys`/`dict_values` 统一用 `print_container()` range-for 迭代）。

关键洞察：这三个函数（`return "KEY" in CODES` 等）**本来就都返回 bool**，
函数名误导 + 三个相似的 keys/values 打印语句让 LLM 模式化套用容器打印。

**决定性修复**（`converter.py` 新增 `_apply_type_guard`）：generate 后、编译前，
用 golden-run trace 的依赖返回类型做确定性改写。已实证 LLM 对返回标量的依赖
有两种错误迭代形式，统一处理：

```
print_container(implicit_keys());                  ->  std::cout << (implicit_keys() ? "True" : "False")
for (const auto& k : implicit_keys()) cout << k;   ->  std::cout << (implicit_keys() ? "True" : "False")
```

bool 用 `? "True" : "False"` 同时对齐 Python 的 `True`/`False` 输出（顺带解决
缺陷 4 在 main 里的部分）。

**二次发现（2026-08-12）**：LLM 输出形式多样，第二次完整管道用 range-for
（`for (const auto& k : implicit_keys()) std::cout << k << " ";`）而非
print_container，且 main 首次走到集成比对暴露**容器打印格式**不匹配
（range-for 空格打印 `5 5 10 ...` vs Python `[5, 5, 10, ...]`）。守卫扩展为
两类确定性改写：

| 场景 | 改写 |
|------|------|
| 标量依赖（bool/int/str）被 `print_xxx(dep())` 包裹 | `std::cout << dep()`（bool 用 `? "True" : "False"`） |
| 标量依赖被 `for(...) : dep()` 迭代 | 同上直接输出 |
| 容器依赖被 `for(...) : dep(args)) cout << x << " "` 空格打印 | 规范为 `[a, b, c]` |
| 容器依赖**赋值后索引 for 空格打印**（`auto v = dep(args); for(i...v.size()) cout << v[i] << ' '`） | 规范为 `[a, b, c]` |

规则只匹配上述错误模式；LLM 生成正确代码（直接 `std::cout << (dep() ? ...)` 或
`[a, b, c]` 打印）不会被误改。已验证（干净 LLM 输出）：改写后编译 OK、括号平衡、
输出与 Python `main.py` 逐行一致。

## 三层防护（2026-08-14 新增）

LLM 每次输出形式不同（实测 print_container / range-for 空格 / 赋值+索引 for 空格 /
直接 cout 四种），纯文本模式匹配有打地鼠风险。最终用三层防护保证 main 输出对齐：

1. **类型守卫**（generate 后 + convert_function 末尾各一次）：守卫原本只在
   generate 后应用，**repair/review 返回的版本绕过守卫**（实测 repair 版引入新的
   空格打印）。现在 convert_function 末尾对最终产物再过守卫并写盘，覆盖 repair/
   review 输出。规则覆盖标量迭代（print_/range-for）和容器空格打印（range-for/
   赋值+索引 for）两种实证形式。
2. **集成 `_compare_output` list 归一化**（兜底）：C++ 空格分隔列表 vs Python
   `[a, b, c]` 的格式差异，无论 LLM 换成什么形式都能正确比对内容。只作用于带
   `=` 前缀且右侧是"无括号/逗号/引号的 2+ token 空格序列"的行（`Hello World` 等
   纯文本行不受影响）。
3. **集成 bool 归一化**（既有）：True/False → 1/0。

**2026-08-14 回归**：完整管道 12/12 reviewed，main 0 修复（LLM 本次生成正确版本，
守卫幂等未触发），集成构建/运行/输出匹配全 True。

## 实验结论（2026-08-12 补充）

对坏版本 main.cpp（`print_vector(bool)`，编译 FAIL）单独跑 repair 验证：

```
[0] 错误版本编译: FAIL（确认是坏版本）
[time] codegen.repair: 硬超时（>120s），放弃等待
```

**结论：repair 放宽到 120s 救不了 main。** deepseek-v4-flash 在 repair 场景
（读完整编译错误 + 大段 header/source + 输出整体修复）响应超过 120s，
即使无限放宽也只是无限拖延。

**因此正确策略不是靠 repair 自愈，而是让 generate 一次正确**——
P1（依赖函数返回类型注入）已达成该目标。后续若 LLM 概率性再次猜错
（deepseek-v4-flash 有前科：第 7 轮忽略类型提示再次生成 print_list(bool)），
对入口函数应优先考虑"重试 generate（带更强调的类型证据）"而非 repair，
或针对性缩短 repair 输入。P2 保留原始编译错误仍应做，否则超时消息
掩盖真实错误（见根因 4）。
