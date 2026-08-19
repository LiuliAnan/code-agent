# test_fixture_py2many

外部真实项目测试夹具：**py2many 自带的测试示例**（另一个 Python→C++ 转换项目）。

来源：[py2many/py2many](https://github.com/py2many/py2many)（把 Python 子集转成
C++/Rust/Go/Kotlin 等，基于 AST 规则转换，与我们的 LLM 转换工具目标一致）。
取自其 `tests/cases/` 目录（py2many 自己的精选回归用例），**原样未改动**。

## 为什么选它（相对前几个夹具的新覆盖）

| 维度 | sudoku/GA 夹具 | 本夹具 |
|---|---|---|
| **类方法** | 无 | **Foo 类（bar→baz this 互调）、Rectangle dataclass（is_square）** |
| **dataclass** | 无 | **@dataclass 字段（height/length）解析** |
| 类型注解 | 少量 | **`List[int]`、`-> int`、`-> bool` 类型注解** |
| dict 操作 | dict[str,float] 值遍历 | **`in`/`.keys()`/`.values()`/`[key]` 索引（含 bool 返回）** |
| 元组交换 | 无 | **`seq[n-1], seq[n] = seq[n], seq[n-1]` 原地交换** |
| 真值判断 | 无 | **`if i:` 对 int 的 truthiness（C++ 需显式 `!= 0`）** |

## 选样清单（5 个文件，12 个函数/方法）

| 文件 | 函数 | 覆盖点 |
|---|---|---|
| classes.py | `Foo.bar`、`Foo.baz` | 类单元转换（this 互调） |
| bubble_sort.py | `bubble_sort` | 原地排序 + tuple swap + `List[int]` |
| dict.py | `implicit_keys`/`explicit_keys`/`dict_values`/`return_dict_index_str`/`return_dict_index_int` | dict 操作 + **bool 返回**（类型守卫覆盖模式） |
| comparison.py | `compare_with_integer_variable`/`use_zero_for_comparison` | int 真值判断 |
| rect.py | `Rectangle.is_square`、`show` | dataclass 类 + 方法 |

**弃用候选**：`lambda.py` 与 `rect.py` 都有同名 `show()` 函数，会触发 parser 的
同名冲突检测（Fix 2），弃用；`math_func.py` 太简单；`datatypes.py` 依赖第三方
`adt` 库。

## 预期行为（确定性，实测输出）

`main.py` 固定顺序打印综合输出（golden run 实测）：

```
10
[5, 5, 10, 11, 12, 12, 14, 16, 19, 19]
True
True
True
1
one
comparison-ok
1
2
False
True
```

（`show()` 里 Rectangle(1,2) 打印 height=1、length=2 两行；随后
Rectangle(3,4).is_square()=False、Rectangle(5,5).is_square()=True。
bool 行由集成比对归一化 True/False → 1/0。）

## 端到端测试结论（2026-08-18，火山方舟 coding plan）

**结果：13 函数/方法 10 reviewed / 3 failed，集成失败**（双级联：main 失败
无入口 + show 依赖失败的 Rectangle 类单元链接不上）。总耗时约 13 分钟，
token 41k，25 次 LLM 调用。

### Reviewed（10）

| 函数 | 测试 | 说明 |
|---|---|---|
| Foo.bar / Foo.baz | **测试通过** | **类单元首次真实转换成功**：`class Foo { int bar(); int baz(); }`，this 互调正确 |
| bubble_sort | 测试通过 | cpp_builtin → `std::sort` 包装（值传返回排序副本，语义匹配） |
| implicit_keys / explicit_keys / dict_values | 测试通过 | `std::map` + `find()!=end()` 表达 `in`，bool 返回 |
| return_dict_index_str | 测试通过 | `CODES.at(key)` 索引 |
| compare_with_integer_variable / use_zero_for_comparison | 跳过测试 | 无返回值，编译 + 审查通过 |
| show | 跳过测试 | 1 次修复后通过审查 |

### Failed（3）

1. **return_dict_index_int**：两次生成空响应（`Expecting value: line 1
   column 1 (char 0)`）——服务波动，非逻辑问题。
2. **Rectangle.is_square**：**新缺陷（test_builder）**。类方法测试预置
   `Rectangle obj;` 默认构造——Rectangle 是 dataclass（必填 height/length），
   生成的测试读**未初始化字段**，且 4 个断言 `true/false/false/true` 对
   常量未初始化值必然失败。类本身转换正确（`class Rectangle {
   int height; int length; bool is_square() const; }`），是**测试桩构造不了
   带参对象**。3 次 repair 耗尽 + 超时 → FAILED。
3. **main**：`#include "return_dict_index_int.h"` 不存在（级联）→ repair
   超时 → FAILED。

### 集成

构建 False：show.cpp 引用 `Rectangle::is_square()` 但 Rectangle 类单元失败
被跳过 → undefined reference。main 失败无入口 → WinMain 链接错误。

### 相对前几个夹具的新验证点

- **类单元路径（Foo.bar/Foo.baz）首次真实端到端通过**——之前 sudoku/GA
  都是纯函数，类方法只在代码里存在、从未实测。
- **dataclass 解析正常**（@dataclass 字段不破坏 parser）。
- **LLM 对 dict 容器选择本次稳定**：全部映射 `std::map<std::string,int>`
  （GA 里出现过 map/vector<pair> 漂移）。
- **暴露 test_builder 新缺陷**：类方法测试桩不支持无默认构造类。
- 服务波动 + 级联失败模式与 GA 一致（单函数失败 → 调用方缺头文件）。
