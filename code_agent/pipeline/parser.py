"""阶段 1：Python AST 解析器（确定性，无 LLM）。

输入：项目文件夹路径 + 入口函数名
输出：ProjectGraph（函数列表 + 调用关系图）

使用 Python 内置 ast 模块，100% 确定性。
"""

import ast
import json
import os

from code_agent.models.function import FuncSymbol
from code_agent.models.project import ProjectGraph


class _FunctionExtractor(ast.NodeVisitor):
    """遍历 AST，提取函数定义和调用关系。"""

    def __init__(
        self, filepath: str, source: str, class_names: set[str] | None = None
    ) -> None:
        self._filepath = filepath
        self._source = source
        self._class_names = class_names or set()
        self._current_class: str | None = None
        self._functions: dict[str, FuncSymbol] = {}
        self._aliases: dict[str, str] = {}  # import 别名: 调用名 -> 真实名

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        """记录 import 别名：from rect import show as rect_show -> rect_show -> show。

        修复缺陷 8：别名调用（rect_show()）与函数定义名（show）对不上时
        依赖边丢失，LLM 会因"不是列出的依赖"而跳过调用（py2many 实测
        main.cpp 注释 `// rect_show() omitted (not a listed dependency)`）。
        """
        for alias in node.names:
            name = alias.name
            if name == "*":
                continue
            asname = alias.asname or name
            if asname != name:
                self._aliases[asname] = name
        # 不深入：ImportFrom 无嵌套子节点

    def visit_Import(self, node: ast.Import) -> None:
        """记录模块别名：import numpy as np -> np -> numpy（供 m.fn() 解析）。"""
        for alias in node.names:
            if alias.asname:
                self._aliases[alias.asname] = alias.name
        # 不深入

    @property
    def functions(self) -> dict[str, FuncSymbol]:
        return self._functions

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        """进入类定义，记录类名用于方法命名。"""
        old_class = self._current_class
        self._current_class = node.name
        self.generic_visit(node)
        self._current_class = old_class

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        """提取函数定义。"""
        # 方法用 ClassName.method 格式，避免命名冲突
        if self._current_class:
            qualname = f"{self._current_class}.{node.name}"
        else:
            qualname = node.name

        params = [arg.arg for arg in node.args.args]
        calls = self._extract_calls(node)
        source = ast.get_source_segment(self._source, node) or ""

        self._functions[qualname] = FuncSymbol(
            name=qualname,
            file=self._filepath,
            line=node.lineno,
            params=params,
            source=source,
            calls=calls,
            called_by=[],
        )

        # 继续遍历嵌套函数
        self.generic_visit(node)

    def _extract_calls(self, node: ast.AST) -> list[str]:
        """从函数体中提取所有函数调用。

        方法调用解析到 `类名.方法名`（f.bar() -> Foo.bar、self.x() -> Foo.x、
        Foo.static() -> Foo.static），以便与项目内类方法函数名匹配，建立正确的
        依赖边（修复缺陷 3：f.bar() 被记为裸 bar，丢失接收者）。
        无法解析的对象调用回退到裸方法名（保持兼容）。嵌套函数/类的调用
        不归入外层（它们各自独立提取）。
        """
        calls: set[str] = set()
        var_types: dict[str, str] = {}  # 局部变量名 -> 类名（x = Foo(...)）
        class_names = self._class_names
        current_class = self._current_class
        aliases = self._aliases

        class _CallWalker(ast.NodeVisitor):
            """按语句顺序遍历，维护变量类型信息，收集函数调用。"""

            def visit_Assign(self, n: ast.Assign) -> None:
                # x = Foo(...) / x = Foo -> 记录 x 的类类型
                if len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                    cls = self._value_class(n.value)
                    if cls:
                        var_types[n.targets[0].id] = cls
                self.generic_visit(n)

            def visit_AnnAssign(self, n: ast.AnnAssign) -> None:
                # x: Foo = ... -> 类型注解给出类名
                if isinstance(n.target, ast.Name):
                    ann = n.annotation
                    if isinstance(ann, ast.Name) and ann.id in class_names:
                        var_types[n.target.id] = ann.id
                self.generic_visit(n)

            def visit_Call(self, n: ast.Call) -> None:
                self._record_call(n)
                self.generic_visit(n)

            def visit_FunctionDef(self, n: ast.FunctionDef) -> None:
                pass  # 嵌套函数独立提取，不归入外层

            def visit_AsyncFunctionDef(self, n) -> None:
                pass

            def visit_Lambda(self, n) -> None:
                pass

            def visit_ClassDef(self, n: ast.ClassDef) -> None:
                pass  # 嵌套类不处理

            def _value_class(self, value: ast.AST) -> str | None:
                """解析赋值右侧是否为已知类：Foo(...) / Foo / a.Foo(...)？"""
                if isinstance(value, ast.Call):
                    return self._value_class(value.func)
                if isinstance(value, ast.Name):
                    return value.id if value.id in class_names else None
                if isinstance(value, ast.Attribute):
                    # a.Foo(...)：attr 是类名
                    return value.attr if value.attr in class_names else None
                return None

            def _record_call(self, n: ast.Call) -> None:
                func = n.func
                if isinstance(func, ast.Name):
                    # 直接调用: foo() —— 先解析 import 别名（from x import foo as bar）
                    calls.add(aliases.get(func.id, func.id))
                elif isinstance(func, ast.Attribute):
                    attr = func.attr
                    value = func.value
                    if isinstance(value, ast.Name):
                        v = value.id
                        if v in ("self", "cls"):
                            # 当前类方法 -> Foo.bar
                            calls.add(
                                f"{current_class}.{attr}" if current_class else attr
                            )
                        elif v in var_types:
                            calls.add(f"{var_types[v]}.{attr}")
                        elif v in class_names:
                            # 类名直接调用（静态/类方法）-> Foo.bar
                            calls.add(f"{v}.{attr}")
                        else:
                            # 模块函数 / 未知对象：保留裸名（与旧行为一致）
                            calls.add(attr)
                    else:
                        # 复杂链 obj.sub.func()：取最后一段属性名
                        calls.add(attr)

        walker = _CallWalker()
        # 直接遍历函数体语句（不能 visit FunctionDef 本身，
        # 否则 visit_FunctionDef 的"跳过嵌套"会吞掉整个遍历）
        for stmt in node.body:
            walker.visit(stmt)
        return sorted(calls)


def _collect_class_names(filepath: str) -> set[str]:
    """收集文件内所有类名（供跨文件解析方法调用 Foo.bar 用）。"""
    try:
        with open(filepath, encoding="utf-8") as f:
            source = f.read()
        tree = ast.parse(source, filename=filepath)
    except (OSError, UnicodeDecodeError, SyntaxError):
        return set()
    names: set[str] = set()
    for child in ast.walk(tree):
        if isinstance(child, ast.ClassDef):
            names.add(child.name)
    return names


def parse_file(
    filepath: str, class_names: set[str] | None = None
) -> dict[str, FuncSymbol]:
    """解析单个 Python 文件，返回函数字典。

    参数:
        class_names: 全项目类名集合（跨文件解析方法调用需要）
    """
    try:
        with open(filepath, encoding="utf-8") as f:
            source = f.read()
    except (OSError, UnicodeDecodeError):
        return {}

    try:
        tree = ast.parse(source, filename=filepath)
    except SyntaxError:
        return {}

    extractor = _FunctionExtractor(filepath, source, class_names)
    extractor.visit(tree)
    return extractor.functions


def parse_project(folder: str, entry_point: str = "main") -> ProjectGraph:
    """解析整个 Python 项目，生成 ProjectGraph。

    参数:
        folder: 项目根目录
        entry_point: 入口函数名（如 "main"）

    返回:
        ProjectGraph 包含所有函数和调用关系
    """
    folder = os.path.expanduser(folder)
    all_functions: dict[str, FuncSymbol] = {}
    files: list[str] = []

    # 第一遍：收集所有 .py 文件 + 全局类名集合
    # （方法调用 Foo.bar 需要跨文件知道 Foo 是类，才能解析成 Foo.bar）
    py_files: list[str] = []
    class_names: set[str] = set()
    for root, dirs, filenames in os.walk(folder):
        # 跳过 __pycache__ 和隐藏目录
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
        for filename in filenames:
            if filename.endswith(".py"):
                filepath = os.path.join(root, filename)
                py_files.append(filepath)
                files.append(filepath)
                class_names.update(_collect_class_names(filepath))

    # 第二遍：用全局类名集合解析每个文件。
    # 按排序遍历保证确定性（os.walk 顺序不确定）；并检测跨文件同名函数：
    # 两个模块定义同名函数会被裸函数名 dict 静默覆盖（后解析的顶掉先解析的），
    # 属于正确性级缺陷，这里直接抛错让用户重命名，而不是悄悄丢函数。
    collisions: list[str] = []
    name_sources: dict[str, str] = {}  # 裸函数名 -> 首次出现的文件
    for filepath in sorted(py_files):
        functions = parse_file(filepath, class_names)
        for name, func in functions.items():
            if "." in name:
                continue  # 类方法已按 类名.方法 限定，不参与冲突检测
            prev = name_sources.get(name)
            if prev is not None and prev != filepath:
                collisions.append(
                    f"'{name}' 同时定义于 {prev}:{all_functions[name].line} "
                    f"与 {filepath}:{func.line}"
                )
                continue  # 保留第一个，冲突统一在最后一次性报出
            name_sources[name] = filepath
        all_functions.update(functions)

    if collisions:
        raise ValueError(
            "解析失败：不同模块定义了同名函数，无法确定转换目标。\n  - "
            + "\n  - ".join(collisions)
            + "\n请重命名冲突的函数后再试。"
        )

    # 构建调用图：填充 called_by 字段
    call_graph: dict[str, list[str]] = {}
    for name, func in all_functions.items():
        call_graph[name] = []
        for called in func.calls:
            # 只记录项目内部的调用（忽略内置函数和外部库）
            if called in all_functions:
                call_graph[name].append(called)
                all_functions[called].called_by.append(name)

    # 去重 called_by
    for func in all_functions.values():
        func.called_by = sorted(set(func.called_by))

    return ProjectGraph(
        functions=all_functions,
        entry_point=entry_point,
        call_graph=call_graph,
        files=files,
    )


def dump_graph_json(graph: ProjectGraph, path: str) -> str:
    """把 ProjectGraph 持久化为 JSON（兑现计划"json function dependency"）。

    结构：
        - functions: 函数列表（含 params / calls / called_by / source / 文件行号）
        - call_graph: 调用流（caller -> callees）
        - entry_point / files: 项目元信息

    解析结果是确定性的，落盘后可复用、可检查，无需重跑 AST。
    写入失败返回空路径（不影响调用方主流程）。
    """
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(graph.model_dump(), f, indent=2, ensure_ascii=False)
        return path
    except OSError:
        return ""