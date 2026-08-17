"""阶段 2：代码插桩器（确定性，无 LLM）。

用 AST 给每个 Python 函数注入 @_instrument 装饰器，
捕获运行时的输入参数类型/值和返回值类型/值。

不修改函数体，只加装饰器，更简单更健壮。
"""

import ast
import os

# 插桩前缀代码，注入到每个文件顶部
_PREFIX_CODE = """\
from code_agent.pipeline.runtime_logger import _instrument
"""


class InstrumentTransformer(ast.NodeTransformer):
    """给每个 FunctionDef 添加 @_instrument 装饰器。"""

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        # 跳过已有 @_instrument 装饰器的函数
        for dec in node.decorator_list:
            if isinstance(dec, ast.Name) and dec.id == "_instrument":
                return node

        # 添加 @_instrument 装饰器
        node.decorator_list.insert(0, ast.Name(id="_instrument", ctx=ast.Load()))

        # 继续处理嵌套函数
        self.generic_visit(node)
        return node

    def visit_AsyncFunctionDef(self, node) -> ast.AsyncFunctionDef:
        # 异步函数也处理
        for dec in node.decorator_list:
            if isinstance(dec, ast.Name) and dec.id == "_instrument":
                return node

        node.decorator_list.insert(0, ast.Name(id="_instrument", ctx=ast.Load()))
        self.generic_visit(node)
        return node


def instrument_source(source: str) -> str:
    """给 Python 源代码插桩，返回插桩后的源代码。

    在文件顶部插入 import 和装饰器定义，
    给每个函数添加 @_instrument 装饰器。
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source

    # 转换 AST：给函数加装饰器
    transformer = InstrumentTransformer()
    tree = transformer.visit(tree)
    ast.fix_missing_locations(tree)

    # 在模块顶部插入前缀代码
    prefix_tree = ast.parse(_PREFIX_CODE)
    tree.body = prefix_tree.body + tree.body
    ast.fix_missing_locations(tree)

    return ast.unparse(tree)


def instrument_file(filepath: str, output_path: str | None = None) -> str:
    """插桩单个文件，返回输出路径。

    参数:
        filepath: 源文件路径
        output_path: 输出路径（默认在源文件同目录加 _instrumented 后缀）
    """
    if output_path is None:
        base, ext = os.path.splitext(filepath)
        output_path = f"{base}_instrumented{ext}"

    try:
        with open(filepath, encoding="utf-8") as f:
            source = f.read()
    except (OSError, UnicodeDecodeError):
        return ""

    instrumented = instrument_source(source)

    with open(output_path, "w", encoding="utf-8") as f:
        f.write(instrumented)

    return output_path


def instrument_project(
    folder: str, output_folder: str | None = None
) -> dict[str, str]:
    """插桩整个项目，返回 {源文件: 插桩文件} 映射。

    参数:
        folder: 项目根目录
        output_folder: 输出目录（默认在 folder 旁加 _instrumented 后缀）
    """
    folder = os.path.expanduser(folder)

    if output_folder is None:
        parent = os.path.dirname(folder)
        basename = os.path.basename(folder)
        output_folder = os.path.join(parent, f"{basename}_instrumented")

    os.makedirs(output_folder, exist_ok=True)

    result: dict[str, str] = {}

    for root, dirs, filenames in os.walk(folder):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]

        for filename in filenames:
            if not filename.endswith(".py"):
                continue

            src_path = os.path.join(root, filename)
            rel_path = os.path.relpath(src_path, folder)
            out_path = os.path.join(output_folder, rel_path)

            os.makedirs(os.path.dirname(out_path), exist_ok=True)

            instrumented_path = instrument_file(src_path, out_path)
            if instrumented_path:
                result[src_path] = instrumented_path

    return result