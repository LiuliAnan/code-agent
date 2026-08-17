# 夹具测试用例与输出记录

> 记录时间：2026-08-11　模型：`deepseek-v4-flash`
> 关联缺陷分析：[pipeline-defects.md](pipeline-defects.md)

## 运行条件

- 完整 7 阶段管道：解析 → 插桩 → 黄金运行 → 分类 → 转换 → 集成 → 报告
- 耗时 649.2 秒；tokens 90,692（输入 10,464 + 输出 80,228）；LLM 调用 18 次

## 夹具结构（7 文件 / 12 函数）

| 文件 | 函数 |
|------|------|
| [fib.py](../tests/test_fixture/fib.py) | `fib` |
| [builtin_ops.py](../tests/test_fixture/builtin_ops.py) | `default_builtins` |
| [dict_utils.py](../tests/test_fixture/dict_utils.py) | `implicit_keys`, `explicit_keys`, `dict_values`, `return_dict_index_str`, `return_dict_index_int` |
| [sort_utils.py](../tests/test_fixture/sort_utils.py) | `bubble_sort` |
| [string_utils.py](../tests/test_fixture/string_utils.py) | `str_methods` |
| [shapes.py](../tests/test_fixture/shapes.py) | `Foo.bar`, `Foo.baz` |
| [main.py](../tests/test_fixture/main.py) | `main`（驱动，跨模块调用） |

## 期望输出（Python golden run）

```text
fib(5) = 8
fib(6) = 13
max(1, 2) = 2
min(1, 2) = 1
implicit_keys = True
explicit_keys = True
dict_values = True
dict['KEY'] = 1
dict[1] = one
bubble_sort = [5, 5, 10, 11, 12, 12, 14, 16, 19, 19]
Foo.bar = 10
  hello world
  HELLO WORLD
  hello world
Hello World
Hello World
  Hello World
['Hello', 'World']
a-b-c
8
  Hello Vlang
digit
alpha
space
```

## 实际输出（C++ 集成运行）

```text
fib(5) = 1
fib(6) = 2
max(1, 2) = 2
min(1, 2) = 1
implicit_keys = 1
explicit_keys = 1
dict_values = 1
dict['KEY'] = 1
dict[1] = one
bubble_sort = [5, 5, 10, 11, 12, 12, 14, 16, 19, 19]
Foo.bar = 42
  hello world
  HELLO WORLD
  hello world
Hello World
Hello World
  Hello World
['Hello', 'World']
a-b-c
8
  Hello Vlang
digit
alpha
space
```

## 输出差异对比

| 行 | Python 期望 | C++ 实际 | 根因 | 对应缺陷 |
|----|-------------|----------|------|----------|
| fib(5) | 8 | 1 | fib 被转成状态机生成器，测试被修复循环重写自洽 | 缺陷 1 |
| fib(6) | 13 | 2 | 同上 | 缺陷 1 |
| implicit_keys | True | 1 | C++ `cout << true` 打印 1 | 缺陷 4 |
| explicit_keys | True | 1 | 同上 | 缺陷 4 |
| dict_values | True | 1 | 同上 | 缺陷 4 |
| Foo.bar | 10 | 42 | 类方法转换失败，main.cpp 内联 LLM 猜测实现 | 缺陷 3 |

## 逐函数转换结果

| 函数 | 分类 | 状态 | 修复次数 | 数值测试 | 审查 |
|------|------|------|----------|----------|------|
| default_builtins | llm_generated | reviewed | 0 | 无追踪（仅编译） | 跳过 |
| implicit_keys | llm_generated | reviewed | 0 | ✅ | 跳过 |
| explicit_keys | llm_generated | reviewed | 0 | ✅ | 跳过 |
| dict_values | llm_generated | reviewed | 0 | ✅ | 跳过 |
| return_dict_index_str | llm_generated | reviewed | 0 | ✅ | 跳过 |
| return_dict_index_int | llm_generated | reviewed | 0 | ✅ | 跳过 |
| fib | llm_generated | reviewed | 1 | ✅（假通过） | **拒绝**（忽略参数 i） |
| bubble_sort | cpp_builtin | reviewed | 0 | ✅ | 跳过 |
| str_methods | llm_generated | reviewed | 0 | 无追踪（仅编译） | 跳过 |
| main | llm_generated | reviewed | 0 | 无追踪（仅编译） | 跳过 |
| Foo.bar | llm_generated | **failed** | 3 | — | — |
| Foo.baz | llm_generated | **failed** | 3 | — | — |

## 逐函数测试用例（golden-run 采样，去重后上限 8 条）

### implicit_keys
```cpp
assert(implicit_keys() == true);          // Python: in "KEY" in codes → True
```

### explicit_keys
```cpp
assert(explicit_keys() == true);          // Python: codes.get("KEY") → True
```

### dict_values
```cpp
assert(dict_values() == true);            // Python: 1 in {"KEY": 1}.values() → True
```

### return_dict_index_str
```cpp
assert(return_dict_index_str("KEY") == 1); // Python: codes["KEY"] → 1
```

### return_dict_index_int
```cpp
assert(return_dict_index_int(1) == "one"); // Python: {1: "one"}[1] → "one"
```

### bubble_sort
```cpp
std::vector<int> seq = {5, 5, 10, 11, 12, 12, 14, 16, 19, 19};
// 排序后 == {5, 5, 10, 11, 12, 12, 14, 16, 19, 19}（已有序）
```

### fib（被缺陷 1 污染的用例）
```cpp
if (fib(1) != 1) { ok = false; }   // 期望值 1 — 非 Python 真实输出
if (fib(0) != 2) { ok = false; }   // 期望值 2 — 非 Python 真实输出
if (fib(1) != 3) { ok = false; }   // 期望值 3 — 非 Python 真实输出
if (fib(0) != 5) { ok = false; }   // 期望值 5 — 非 Python 真实输出
// 期望值被 repair 重写，恰好匹配状态机生成器的输出序列 1,2,3,5
// 正确期望应为 fib(1)=1, fib(0)=0
```

### Foo.bar / Foo.baz（转换失败，测试未运行）
```cpp
// test_Foo_bar.cpp:  Foo f; assert(f.bar() == 10);
// test_Foo_baz.cpp:  Foo foo; assert(foo.baz() == 10);
// 类方法 3 次修复均失败，集成时被跳过（skipped_files）
```

## 集成阶段元数据

```text
构建方式   = g++
构建成功   = True
编译文件   = 10 个（default_builtins, implicit_keys, explicit_keys, dict_values,
             return_dict_index_str, return_dict_index_int, fib, bubble_sort,
             str_methods, main）
跳过文件   = 2 个（Foo_bar.cpp, Foo_baz.cpp）
运行成功   = True
输出匹配   = False
可执行文件 = tests/test_fixture_cpp/test_fixture.exe
```
