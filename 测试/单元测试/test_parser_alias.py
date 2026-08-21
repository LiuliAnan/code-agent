"""缺陷 8：import 别名解析 —— rect_show() 需解析到 show。

from rect import show as rect_show 后调用 rect_show()，依赖边必须连到 show，
否则 LLM 会因"不是列出的依赖"跳过调用（py2many 实测 main.cpp 注释
`// rect_show() omitted (not a listed dependency)`）。
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from code_agent.pipeline.parser import parse_project


def _write_fixture(files: dict[str, str]) -> str:
    d = tempfile.mkdtemp(prefix="alias_fix_")
    for name, content in files.items():
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write(content)
    return d


def t1_alias_import_resolves_call():
    d = _write_fixture({
        "rect.py": (
            "def show():\n"
            "    print('hi')\n"
        ),
        "main.py": (
            "from rect import show as rect_show\n"
            "\n"
            "def main():\n"
            "    rect_show()\n"
        ),
    })
    try:
        g = parse_project(d, "main")
        assert "show" in g.functions["main"].calls, g.functions["main"].calls
        assert "rect_show" not in g.functions["main"].calls
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)
    print("T1 别名调用解析到真实名 OK")


def t2_no_alias_unchanged():
    d = _write_fixture({
        "discount.py": (
            "def apply_discount(price, percent):\n"
            "    return price * (100 - percent) / 100\n"
        ),
        "main.py": (
            "from discount import apply_discount\n"
            "\n"
            "def main():\n"
            "    return apply_discount(100, 10)\n"
        ),
    })
    try:
        g = parse_project(d, "main")
        assert "apply_discount" in g.functions["main"].calls
        # 非别名导入不应产生额外映射
        assert "rect_show" not in g.functions["main"].calls
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)
    print("T2 无别名导入行为不变 OK")


def t3_module_alias_keeps_bare_call():
    # import 模块别名：m.fn() 走 Attribute 分支，保持裸名 fn 即可匹配
    d = _write_fixture({
        "util.py": (
            "def helper():\n"
            "    return 42\n"
        ),
        "main.py": (
            "import util as u\n"
            "\n"
            "def main():\n"
            "    return u.helper()\n"
        ),
    })
    try:
        g = parse_project(d, "main")
        assert "helper" in g.functions["main"].calls, g.functions["main"].calls
    finally:
        import shutil
        shutil.rmtree(d, ignore_errors=True)
    print("T3 模块别名属性调用保持裸名 OK")


if __name__ == "__main__":
    t1_alias_import_resolves_call()
    t2_no_alias_unchanged()
    t3_module_alias_keeps_bare_call()
    print("=== test_parser_alias 全部通过 ===")
