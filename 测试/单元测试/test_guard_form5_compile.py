"""守卫端到端编译验证：真实磁盘 main.cpp + 真实依赖，编译运行对比 Python golden。

用上次失败回归的磁盘产物（测试/转换产物/内置基线_cpp/main.cpp，含第 5 种形态
auto&& ik + *ik 解引用 bool）跑守卫，验证改写后能编译、输出与 Python 一致。

跑法：python 测试/单元测试/test_guard_form5_compile.py
"""
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from code_agent.models.function import FuncSymbol
from code_agent.models.trace import ArgTrace, FuncCallTrace, TraceLog
from code_agent.pipeline.converter import Converter

OUT = os.path.join("测试", "转换产物", "内置基线_cpp")
FIXTURE = os.path.join("测试", "夹具", "内置基线")


def main() -> None:
    os.chdir(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    if not os.path.exists(os.path.join(OUT, "main.cpp")):
        print("缺少磁盘 main.cpp，跳过编译验证（重跑回归后会重新生成）")
        return

    # 真实 trace 类型（golden 实证：implicit_keys/explicit_keys/dict_values
    # 三个都是 bool —— dict_utils.py 里 "KEY" in CODES / in .keys() / in .values()）
    trace = TraceLog(
        traces={
            "implicit_keys": [FuncCallTrace(output=ArgTrace(type="bool"))],
            "explicit_keys": [FuncCallTrace(output=ArgTrace(type="bool"))],
            "dict_values": [FuncCallTrace(output=ArgTrace(type="bool"))],
        }
    )
    func = FuncSymbol(
        name="main", file="main.py", line=1, params=[],
        calls=["implicit_keys", "explicit_keys", "dict_values"],
    )

    with open(os.path.join(OUT, "main.cpp"), encoding="utf-8") as f:
        src = f.read()
    guarded = Converter._apply_type_guard(src, func, trace)

    # 守卫后不应再出现 *ik / *ek / *dv 解引用
    for bad in ("*ik", "*ek", "*dv", ": *"):
        assert bad not in guarded, f"守卫未清除解引用: {bad}"
    print("  守卫已清除所有 *var 解引用")
    if "implicit_keys() ? \"True\" : \"False\"" not in guarded:
        print("  WARN: implicit_keys 未改写为 bool 三元（可能形态不匹配）")
        print(guarded)
        sys.exit(1)
    print("  implicit_keys/explicit_keys 已改写为 bool 直接输出")

    tmp = tempfile.mkdtemp(prefix="guard_compile_")
    try:
        for f in os.listdir(OUT):
            if f.endswith(".h"):
                shutil.copy(os.path.join(OUT, f), tmp)
            elif f.endswith(".cpp") and not f.startswith("test_"):
                shutil.copy(os.path.join(OUT, f), tmp)
        cpp_files = [os.path.join(tmp, f) for f in os.listdir(tmp) if f.endswith(".cpp")]
        exe = os.path.join(tmp, "main_test.exe")
        # 守卫后的 main.cpp 覆盖临时目录里的版本
        with open(os.path.join(tmp, "main.cpp"), "w", encoding="utf-8") as f:
            f.write(guarded)
        proc = subprocess.run(
            ["g++", "-std=c++17", "-I", tmp, "-o", exe] + cpp_files,
            capture_output=True, text=True, timeout=60,
        )
        if proc.returncode != 0:
            print("  编译失败：")
            print(proc.stderr[-3000:])
            sys.exit(1)
        print("  编译成功")

        run = subprocess.run([exe], capture_output=True, text=True, timeout=15)
        cpp_out = run.stdout
        py = subprocess.run(
            [sys.executable, os.path.join(FIXTURE, "main.py")],
            capture_output=True, text=True, timeout=30,
        )
        py_out = py.stdout
        if cpp_out == py_out:
            print("  输出与 Python golden 完全一致")
        else:
            print("  输出不一致！")
            print("  ---- C++ ----")
            print(cpp_out)
            print("  ---- Python ----")
            print(py_out)
            sys.exit(1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
