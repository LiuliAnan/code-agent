import subprocess
import shutil
import time

from code_agent.agent.models import Observation
from code_agent.pipeline.timeouts import COMPILE_TIMEOUT, log
from code_agent.tools.base import Tool


class CompileTool(Tool):
    """编译 C++ 文件，返回编译结果或错误信息。"""

    name = "compile"

    def execute(self, arguments: dict) -> Observation:
        files = arguments.get("files", [])
        path = arguments.get("path", "")
        output = arguments.get("output", "")

        # 支持单文件 path 或多文件 files
        if path and not files:
            files = [path]

        if not files:
            return Observation(
                success=False,
                content="缺少参数: 提供 'path'（单文件）或 'files'（多文件）",
            )

        # 检查编译器
        compiler = shutil.which("g++") or shutil.which("clang++")
        if not compiler:
            return Observation(
                success=False,
                content="未找到 g++ 或 clang++，请先安装 C++ 编译器",
            )

        # 默认输出名
        if not output:
            output = "a.out"

        cmd = [compiler, "-std=c++17", "-Wall", *files, "-o", output]

        start = time.monotonic()
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=COMPILE_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            log("compile", start, f"超时（{COMPILE_TIMEOUT}s）")
            return Observation(
                success=False,
                content=f"编译超时（{COMPILE_TIMEOUT}秒）",
            )
        except OSError as exc:
            log("compile", start, f"失败: {exc}")
            return Observation(
                success=False,
                content=f"编译执行失败: {exc}",
            )
        log("compile", start)

        # 合并输出
        output_text = result.stdout
        if result.stderr:
            if output_text:
                output_text += "\n"
            output_text += result.stderr

        if result.returncode == 0:
            return Observation(
                success=True,
                content=f"编译成功: {output}",
                metadata={"output": output, "compiler": compiler},
            )

        return Observation(
            success=False,
            content=output_text if output_text else "编译失败（无错误信息）",
            metadata={
                "returncode": result.returncode,
                "output": output,
            },
        )