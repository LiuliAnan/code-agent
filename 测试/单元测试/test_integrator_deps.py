"""定向验证：集成文件粒度依赖检查（缺陷 D，py2many 夹具暴露）。

show.cpp 引用 Rectangle::is_square，但 Rectangle 类单元失败被跳过 -> 直接收集
show.cpp 会 undefined reference。修复后 _collect_source_files 依据
conversion_report 里落盘的 calls 做文件粒度闭包依赖检查，把"调用被跳过文件"
的源文件移入 skipped，并记录原因。

跑法：python 测试/单元测试/test_integrator_deps.py
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from code_agent.models.conversion import (
    ConversionReport,
    ConversionStatus,
    CppFunction,
)
from code_agent.pipeline.integrator import Integrator


def report_with(*items) -> ConversionReport:
    return ConversionReport(functions={name: func for name, func in items})


def write_cpps(tmp: str, names: list[str]) -> None:
    for n in names:
        with open(os.path.join(tmp, n), "w", encoding="utf-8") as f:
            f.write("")


tmp = tempfile.mkdtemp()
try:
    # 1. show 调用失败的 Rectangle.is_square -> show.cpp 移入 skipped，reason 记录
    write_cpps(tmp, ["show.cpp", "Rectangle.cpp"])
    rep = report_with(
        ("show", CppFunction(function_name="show", status=ConversionStatus.REVIEWED,
                             calls=["Rectangle.is_square"])),
        ("Rectangle.is_square", CppFunction(function_name="Rectangle.is_square",
                                            status=ConversionStatus.FAILED)),
    )
    src, skip, reasons = Integrator._collect_source_files(tmp, rep)
    assert "show.cpp" not in src and "show.cpp" in skip, f"T1 fail: {src} {skip}"
    assert "Rectangle.cpp" in skip, f"T1 Rectangle.cpp not skipped: {skip}"
    assert any("Rectangle" in r for r in reasons), f"T1 no reason: {reasons}"
    print("T1 级联跳过（文件粒度 reason） OK")

    # 2. 全 REVIEWED -> 集合与改动前一致（零回归）
    write_cpps(tmp, ["fib.cpp", "add.cpp"])
    rep2 = report_with(
        ("fib", CppFunction(function_name="fib", status=ConversionStatus.REVIEWED)),
        ("add", CppFunction(function_name="add", status=ConversionStatus.REVIEWED)),
    )
    src2, skip2, reasons2 = Integrator._collect_source_files(tmp, rep2)
    assert set(src2) == {"fib.cpp", "add.cpp"} and not skip2 and not reasons2, f"T2: {src2} {skip2}"
    print("T2 全成功零回归 OK")

    # 3. 链式 A -> B -> C（C 失败）-> 闭包把 A、B 都移出
    write_cpps(tmp, ["a.cpp", "b.cpp"])
    rep3 = report_with(
        ("a", CppFunction(function_name="a", status=ConversionStatus.REVIEWED, calls=["b"])),
        ("b", CppFunction(function_name="b", status=ConversionStatus.REVIEWED, calls=["c"])),
        ("c", CppFunction(function_name="c", status=ConversionStatus.FAILED)),
    )
    src3, skip3, reasons3 = Integrator._collect_source_files(tmp, rep3)
    assert set(src3) == set(), f"T3 fail: {src3}"
    assert {"a.cpp", "b.cpp", "c.cpp"} <= set(skip3), f"T3 fail: {skip3}"
    assert len(reasons3) >= 2, f"T3 reasons: {reasons3}"
    print("T3 链式闭包 OK")

    # 4. 无 calls 字段的旧报告 -> no-op（向后兼容）
    write_cpps(tmp, ["show.cpp", "Rectangle.cpp"])
    rep4 = report_with(
        ("show", CppFunction(function_name="show", status=ConversionStatus.REVIEWED)),
        ("Rectangle.is_square", CppFunction(function_name="Rectangle.is_square",
                                            status=ConversionStatus.FAILED)),
    )
    src4, skip4, reasons4 = Integrator._collect_source_files(tmp, rep4)
    assert "show.cpp" in src4 and not reasons4, f"T4 fail: {src4} {reasons4}"
    print("T4 无 calls 旧报告 no-op OK")

    # 5. 同单元互调（Foo.bar -> Foo.baz）不影响（文件粒度下同文件）
    write_cpps(tmp, ["Foo.cpp"])
    rep5 = report_with(
        ("Foo.bar", CppFunction(function_name="Foo.bar", status=ConversionStatus.REVIEWED,
                                calls=["Foo.baz"])),
        ("Foo.baz", CppFunction(function_name="Foo.baz", status=ConversionStatus.REVIEWED,
                                calls=["Foo.bar"])),
    )
    src5, skip5, reasons5 = Integrator._collect_source_files(tmp, rep5)
    assert src5 == ["Foo.cpp"] and not skip5 and not reasons5, f"T5 fail: {src5} {skip5}"
    print("T5 同单元互调不受影响 OK")
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print("=== test_integrator_deps 全部通过 ===")
