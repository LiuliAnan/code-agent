"""阶段 6：集成（确定性，无 LLM）。

把转换阶段生成的所有 .cpp 文件集成为一个可执行文件：

    1. 读取转换报告，收集成功转换的 .cpp 文件
    2. 生成 CMakeLists.txt（作为项目交付物）
    3. 构建：优先 cmake，不可用则回退 g++ 直接编译
    4. 运行可执行文件，捕获输出
    5. 运行原始 Python 程序，捕获期望输出
    6. 比对两者输出，验证端到端正确性

不使用 LangChain。纯 subprocess + 文件操作。
"""

import json
import os
import re
import subprocess
import sys
import time

from code_agent.models.conversion import ConversionReport, ConversionStatus
from code_agent.models.integration import IntegrationResult
from code_agent.pipeline.cpp_tester import compile_cpp
from code_agent.pipeline.timeouts import (
    CMAKE_BUILD_TIMEOUT,
    CMAKE_CONFIG_TIMEOUT,
    RUN_EXECUTABLE_TIMEOUT,
    RUN_PYTHON_TIMEOUT,
    log,
)

# CMakeLists.txt 模板
_CMAKE_TEMPLATE = """\
cmake_minimum_required(VERSION 3.10)
project({project_name})

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_executable({project_name}
{source_files}
)
"""


class Integrator:
    """项目集成器：CMake 生成 + 构建 + 运行 + 比对。"""

    def integrate(
        self,
        cpp_dir: str,
        original_project: str,
        entry_point: str = "main",
    ) -> IntegrationResult:
        """集成 C++ 项目，返回集成结果。

        参数:
            cpp_dir: 转换输出目录（含 .cpp/.h 文件和 conversion_report.json）
            original_project: 原始 Python 项目目录（用于获取期望输出）
            entry_point: 入口函数名（如 "main"）

        返回:
            IntegrationResult
        """
        result = IntegrationResult()

        # 1. 读取转换报告，收集源文件
        report = self._load_conversion_report(cpp_dir)
        if report is None:
            result.build_output = "未找到 conversion_report.json"
            return result

        source_files, skipped_files, skip_reasons = self._collect_source_files(
            cpp_dir, report
        )
        result.source_files = source_files
        result.skipped_files = skipped_files

        if not source_files:
            result.build_output = "没有可编译的源文件（所有函数转换失败）"
            return result

        # 2. 生成 CMakeLists.txt（目标名用 CMake 安全形式，目录名含空格会
        #    破坏 project()/add_executable() 语法）
        project_name = self._cmake_name(os.path.basename(os.path.abspath(original_project)))
        cmake_path = self._generate_cmake(cpp_dir, project_name, source_files)
        result.cmake_path = cmake_path

        # 3. 构建：优先 cmake，回退 g++
        executable_path = os.path.join(cpp_dir, project_name)
        if os.name == "nt":
            executable_path += ".exe"

        if self._has_cmake():
            ok, output = self._build_cmake(cpp_dir, executable_path)
            result.build_method = "cmake"
            if ok:
                # cmake 的产物落在 build/ 下（Makefiles/Ninja 直出 build/，
                # MSVC 多配置 build/<Config>/），与 cpp_dir 顶层不一致。
                # 定位真实 exe，避免 _run_executable 报"可执行文件不存在"。
                found = self._find_executable(cpp_dir, project_name)
                if found:
                    executable_path = found
        else:
            ok, output = self._build_gpp(cpp_dir, source_files, executable_path)
            result.build_method = "g++"

        result.build_success = ok
        result.build_output = output
        if skip_reasons:
            # 依赖检查跳过（undefined reference 防护）信息前置，便于定位
            result.build_output = (
                "依赖检查跳过（undefined reference 防护）:\n"
                + "\n".join(f"  - {r}" for r in skip_reasons)
                + "\n\n"
                + output
            )
        result.executable_path = executable_path

        if not ok:
            return result

        # 4. 运行 C++ 可执行文件
        ok, cpp_output = self._run_executable(executable_path)
        result.run_success = ok
        result.run_output = cpp_output

        if not ok:
            return result

        # 5. 运行原始 Python 程序，获取期望输出
        expected = self._run_python(original_project, entry_point)
        result.expected_output = expected

        # 6. 比对输出
        result.output_matches = self._compare_output(cpp_output, expected)

        return result

    # ------------------------------------------------------------------
    # 文件收集
    # ------------------------------------------------------------------

    @staticmethod
    def _load_conversion_report(cpp_dir: str) -> ConversionReport | None:
        """从输出目录读取 conversion_report.json。"""
        path = os.path.join(cpp_dir, "conversion_report.json")
        if not os.path.exists(path):
            return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return ConversionReport.model_validate(data)
        except (OSError, json.JSONDecodeError, ValueError):
            return None

    @staticmethod
    def _collect_source_files(
        cpp_dir: str, report: ConversionReport
    ) -> tuple[list[str], list[str], list[str]]:
        """收集成功转换的 .cpp 文件，跳过失败的；再做文件粒度依赖检查。

        返回 (source_files, skipped_files, reasons)。reasons 为依赖检查移除的
        文件及原因（调用被跳过文件 -> 链接必 undefined reference）。
        """
        source_files: list[str] = []
        skipped_files: list[str] = []
        reasons: list[str] = []
        seen: set[str] = set()

        # 成功状态：编译通过及以上
        success_statuses = {
            ConversionStatus.COMPILED,
            ConversionStatus.TESTED,
            ConversionStatus.REVIEWED,
        }

        for name, func in report.functions.items():
            # 类方法 Foo.bar 的源码文件是类文件 Foo.cpp（类单元转换产物）
            file_base = name.split(".")[0] if "." in name else name
            cpp_path = os.path.join(cpp_dir, f"{file_base}.cpp")

            if func.status in success_statuses and os.path.exists(cpp_path):
                # 去重：同一类的多个方法共享同一个类文件
                if file_base not in seen:
                    seen.add(file_base)
                    source_files.append(f"{file_base}.cpp")
            elif file_base not in seen:
                # 去重：类的 N 个失败方法共享同一个类文件，只记一次
                seen.add(file_base)
                skipped_files.append(f"{file_base}.cpp")

        # 文件粒度依赖检查（闭包）：若某文件调用的目标文件（Foo.cpp）被跳过，
        # 链接时该符号未定义 -> 把"调用被跳过文件"的源文件移入 skipped。
        # 依赖数据来自 conversion_report 的 func.calls（转换时落盘）；旧报告
        # 无 calls 字段 -> 空列表 -> 本段为 no-op，向后兼容。
        def _base(name: str) -> str:
            return name.split(".")[0] if "." in name else name

        source_bases = {os.path.splitext(f)[0] for f in source_files}
        skipped_bases = {os.path.splitext(f)[0] for f in skipped_files}
        changed = True
        while changed:  # 闭包：被跳过文件的调用者可能又被另一文件调用
            changed = False
            for name, func in report.functions.items():
                base = _base(name)
                if base not in source_bases:
                    continue  # 本文件已不在编译集（跳过或已被移走）
                bad = {_base(c) for c in func.calls} & skipped_bases
                if not bad:
                    continue
                source_files.remove(f"{base}.cpp")
                skipped_files.append(f"{base}.cpp")
                source_bases.discard(base)
                skipped_bases.add(base)
                changed = True
                reasons.append(
                    f"{base}.cpp 调用被跳过的 {sorted(bad)}，"
                    "从源文件列表移除（避免 undefined reference）"
                )
        return source_files, skipped_files, reasons

    # ------------------------------------------------------------------
    # CMake 生成
    # ------------------------------------------------------------------

    @staticmethod
    def _generate_cmake(
        cpp_dir: str, project_name: str, source_files: list[str]
    ) -> str:
        """生成 CMakeLists.txt，返回路径。"""
        files_text = "\n".join(f"    {f}" for f in source_files)
        content = _CMAKE_TEMPLATE.format(
            project_name=project_name,
            source_files=files_text,
        )
        path = os.path.join(cpp_dir, "CMakeLists.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        return path

    # ------------------------------------------------------------------
    # 构建
    # ------------------------------------------------------------------

    @staticmethod
    def _has_cmake() -> bool:
        """检查 cmake 是否可用。"""
        import shutil
        return shutil.which("cmake") is not None

    @staticmethod
    def _cmake_name(raw: str) -> str:
        """把目录名转为 CMake 安全的目标名（非 [A-Za-z0-9_.-] 字符 -> 下划线）。

        目录名含空格时，CMake 的 project(<名>) / add_executable(<名> ...) 会
        被当作多个 token 解析而失败，这里统一净化。
        """
        import re
        return re.sub(r"[^A-Za-z0-9_.-]", "_", raw) or "app"

    @staticmethod
    def _find_executable(cpp_dir: str, project_name: str) -> str | None:
        """在 cmake 构建产物目录中定位可执行文件。

        兼容多种生成器的产物布局：Makefiles/Ninja 直出 build/<名>，
        Visual Studio 多配置 build/<Config>/<名>.exe。找不到返回 None
        （调用方保持原路径，由 _run_executable 给出明确错误）。
        """
        build_dir = os.path.join(cpp_dir, "build")
        targets = {project_name, project_name + ".exe"}
        for root, _dirs, files in os.walk(build_dir):
            for f in files:
                if f in targets:
                    return os.path.join(root, f)
        return None

    @staticmethod
    def _build_cmake(cpp_dir: str, executable_path: str) -> tuple[bool, str]:
        """用 cmake 构建。"""
        build_dir = os.path.join(cpp_dir, "build")
        os.makedirs(build_dir, exist_ok=True)

        try:
            # cmake 配置
            start = time.monotonic()
            config = subprocess.run(
                ["cmake", ".."],
                cwd=build_dir,
                capture_output=True,
                text=True,
                timeout=CMAKE_CONFIG_TIMEOUT,
            )
            log("cmake.config", start)
            if config.returncode != 0:
                return False, config.stderr or config.stdout

            # cmake 构建
            start = time.monotonic()
            build = subprocess.run(
                ["cmake", "--build", "."],
                cwd=build_dir,
                capture_output=True,
                text=True,
                timeout=CMAKE_BUILD_TIMEOUT,
            )
            log("cmake.build", start)
            if build.returncode != 0:
                return False, build.stderr or build.stdout

            return True, "cmake 构建成功"
        except subprocess.TimeoutExpired:
            log("cmake", time.monotonic(), "超时")
            return False, "cmake 构建超时"
        except OSError as exc:
            return False, f"cmake 执行失败: {exc}"

    @staticmethod
    def _build_gpp(
        cpp_dir: str, source_files: list[str], output: str
    ) -> tuple[bool, str]:
        """用 g++ 直接编译所有源文件（cmake 不可用时的回退方案）。"""
        full_paths = [os.path.join(cpp_dir, f) for f in source_files]
        return compile_cpp(full_paths, output, include_dirs=[cpp_dir])

    # ------------------------------------------------------------------
    # 运行 + 比对
    # ------------------------------------------------------------------

    @staticmethod
    def _run_executable(path: str) -> tuple[bool, str]:
        """运行可执行文件，返回 (是否成功, stdout)。"""
        if not os.path.exists(path):
            return False, "可执行文件不存在"
        start = time.monotonic()
        try:
            result = subprocess.run(
                [path],
                capture_output=True,
                text=True,
                timeout=RUN_EXECUTABLE_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            log("run_executable", start, f"超时（{RUN_EXECUTABLE_TIMEOUT}s）")
            return False, "运行超时"
        except OSError as exc:
            log("run_executable", start, f"失败: {exc}")
            return False, f"运行失败: {exc}"
        log("run_executable", start)

        output = result.stdout.strip()
        if result.returncode != 0:
            output += f"\n[退出码 {result.returncode}]"
            if result.stderr:
                output += f"\n{result.stderr.strip()}"
            return False, output
        return True, output

    @staticmethod
    def _run_python(project_dir: str, entry_point: str) -> str:
        """运行原始 Python 程序，返回 stdout（期望输出）。"""
        project_dir = os.path.abspath(project_dir)

        # 找入口文件
        entry_file = entry_point
        if not entry_file.endswith(".py"):
            candidate = f"{entry_file}.py"
            if os.path.exists(os.path.join(project_dir, candidate)):
                entry_file = candidate
            else:
                entry_file = "main.py"

        entry_path = os.path.join(project_dir, entry_file)
        if not os.path.exists(entry_path):
            return ""

        start = time.monotonic()
        try:
            result = subprocess.run(
                [sys.executable, entry_path],
                capture_output=True,
                text=True,
                timeout=RUN_PYTHON_TIMEOUT,
                cwd=project_dir,
            )
        except subprocess.TimeoutExpired:
            log("run_python", start, f"超时（{RUN_PYTHON_TIMEOUT}s）: {entry_path}")
            return ""
        except OSError as exc:
            log("run_python", start, f"失败: {exc}")
            return ""
        log("run_python", start)

        return result.stdout.strip()

    @staticmethod
    def _compare_output(actual: str, expected: str) -> bool:
        """比对 C++ 和 Python 的输出。

        逐行比较，去除首尾空白。空期望输出视为无法比对（返回 False）。
        bool 归一化：C++ `cout << true` 打印 1、`std::boolalpha` 打印 true，
        Python 打印 True —— 把两侧的 True/False 与 true/false 统一为 1/0
        后再比较（只影响 bool 的文本表示，不会误伤真实整数 1，因为整数 1
        两侧本来就都打印 "1"）。
        list 归一化：LLM 对容器依赖的打印格式不保证（实测 print_container /
        range-for 空格 / 索引 for 空格多种），Python `print(list)` 是
        `[a, b, c]`。把右侧是"无括号/逗号/引号的 2+ token 空格序列"
        （如 `5 5 10`、`a b c`）的行归一化为 `[a, b, c]`。只作用于带 `=`
        前缀的行，`Hello World` 等纯文本行不触发，不受影响。
        浮点归一化：Python `print(1.0)` 打印 `1.0`，C++ `cout << 1.0` 打印
        `1` —— 整值浮点只差一个 `.0` 后缀。把两侧的数字尾巴 `.0+` 去掉
        （`1.0`→`1`，`10.00`→`10`；`1.5` 不动，因 `\b` 要求 .0 之后是词边界），
        两侧对称变换，不会把原本相等的行改得不相等，只是放宽"数值相等但
        格式不同"的误判。
        """
        if not expected:
            return False

        def norm(s: str) -> str:
            # 两侧对称归一化：Python 打印 True/False，C++ 打印 true/false
            # （std::boolalpha）或 1/0（默认），统一为 1/0
            s = (
                s.replace("True", "1")
                .replace("False", "0")
                .replace("true", "1")
                .replace("false", "0")
            )
            s = re.sub(r"\.0+\b", "", s)
            m = re.match(
                r'^(.*?=\s*)([^\s\[\],"\']+(?:\s+[^\s\[\],"\']+)+)$', s
            )
            if m:
                return m.group(1) + "[" + ", ".join(m.group(2).split()) + "]"
            return s

        actual_lines = [
            norm(line.strip()) for line in actual.splitlines() if line.strip()
        ]
        expected_lines = [
            norm(line.strip()) for line in expected.splitlines() if line.strip()
        ]

        return actual_lines == expected_lines
