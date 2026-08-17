# 多文件转换测试夹具

用于测试 Python → C++ 转换流水线（parse → instrument → golden run → classify → convert → integrate）。

## 来源

各模块函数取自 [py2many](https://github.com/py2many/py2many)（Python → 多语言转译器）的
`tests/cases/` 特性用例，由本夹具的 `main.py` 驱动聚合，构成一个多文件项目。

| 夹具文件 | py2many 来源 | 覆盖情况 |
|----------|--------------|----------|
| `fib.py` | `tests/cases/fib.py` | 递归 + 数学 |
| `builtin_ops.py` | `tests/cases/built_ins.py` | 内建 `max`/`min`（→ `cpp_builtin`） |
| `string_utils.py` | `tests/cases/stdlib_str.py` | 字符串方法（→ `std::string`） |
| `dict_utils.py` | `tests/cases/dict.py` | 字典操作（→ `std::map`） |
| `sort_utils.py` | `tests/cases/bubble_sort.py` | 列表排序（→ `std::vector`） |
| `shapes.py` | `tests/cases/classes.py` | 类方法（`Foo.bar` / `Foo.baz`） |
| `main.py` | 本夹具 | 驱动入口，确定性输出 |

## 用途

- 多文件（7 个模块）+ 跨模块 import
- `main()` 确定性输出，适合 golden run 与集成输出比对
- 函数覆盖多种转换情况：纯逻辑 / 递归 / 内建映射 / 字符串 / 字典 / 列表 / 类方法

## 运行

```bash
python main.py
```

## 转换

```bash
python -c "
from code_agent.tools.convert_project import ConvertProjectTool
r = ConvertProjectTool().execute({'path': 'test_fixture', 'entry_point': 'main'})
print(r.content)
"
```
