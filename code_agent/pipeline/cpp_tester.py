"""阶段 5：C++ 编译与测试执行器（确定性，无 LLM）。

负责：
    - 编译 C++ 文件（g++/clang++）
    - 运行编译后的测试可执行文件
    - 解析测试输出判断通过/失败

不使用 LangChain。纯 subprocess 调用。
"""

import os
import shutil
import subprocess
import tempfile
import time

from code_agent.pipeline.timeouts import COMPILE_TIMEOUT, RUN_TEST_TIMEOUT, log


def find_compiler() -> str | None:
    """查找可用的 C++ 编译器。"""
    return shutil.which("g++") or shutil.which("clang++")


def compile_cpp(
    files: list[str],
    output: str,
    extra_flags: list[str] | None = None,
    include_dirs: list[str] | None = None,
    timeout: int = COMPILE_TIMEOUT,
) -> tuple[bool, str]:
    """编译 C++ 文件，返回 (是否成功, 错误信息)。

    参数:
        files: 要编译的 .cpp 文件列表
        output: 输出可执行文件路径
        extra_flags: 额外编译选项
        include_dirs: 头文件搜索目录
        timeout: 超时秒数
    """
    compiler = find_compiler()
    if not compiler:
        return False, "未找到 g++ 或 clang++，请先安装 C++ 编译器"

    flags = ["-std=c++17", "-Wall"]
    if extra_flags:
        flags.extend(extra_flags)
    if include_dirs:
        for d in include_dirs:
            flags.append(f"-I{d}")

    cmd = [compiler, *flags, *files, "-o", output]

    start = time.monotonic()
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        log("compile_cpp", start, f"超时（{timeout}s）: {os.path.basename(output)}")
        return False, f"编译超时（{timeout}秒）"
    except OSError as exc:
        log("compile_cpp", start, f"失败: {exc}")
        return False, f"编译执行失败: {exc}"
    log("compile_cpp", start)

    if result.returncode == 0:
        return True, ""

    # 合并 stderr 作为错误信息
    errors = result.stderr.strip()
    return False, errors or "编译失败（无错误信息）"


def run_test(executable: str, timeout: int = RUN_TEST_TIMEOUT) -> tuple[bool, str, str]:
    """运行测试可执行文件，返回 (是否成功, stdout, stderr)。

    成功 = 退出码 0 且 stdout 包含 ALL_TESTS_PASSED。

    注意: Windows 上 CreateProcess 对无路径分隔符的程序名只搜索 PATH，
    不搜当前目录 —— 因此相对路径统一转为绝对路径再执行。
    """
    exe = os.path.abspath(executable)
    if not os.path.exists(exe):
        return False, "", "可执行文件不存在"

    start = time.monotonic()
    try:
        result = subprocess.run(
            [exe],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        log("run_test", start, f"超时（{timeout}s）: {os.path.basename(executable)}")
        return False, "", f"测试运行超时（{timeout}秒）"
    except OSError as exc:
        log("run_test", start, f"失败: {exc}")
        return False, "", f"测试运行失败: {exc}"
    log("run_test", start)

    stdout = result.stdout.strip()
    stderr = result.stderr.strip()

    passed = result.returncode == 0 and "ALL_TESTS_PASSED" in stdout
    return passed, stdout, stderr


def make_temp_dir(prefix: str = "cpp_convert_") -> str:
    """创建临时目录，返回路径。"""
    return tempfile.mkdtemp(prefix=prefix)
