import re
import subprocess
import time

from code_agent.agent.models import Observation
from code_agent.pipeline.timeouts import RUN_SHELL_TIMEOUT, log
from code_agent.tools.base import Tool

# 危险命令黑名单：拦截不可逆的系统级破坏。
# 定位是"防 LLM 失误的护栏"，不是安全边界（用户在自己机器上跑自己的 agent，
# 恶意者不会走这个入口）——只拦 rm 根目录/格式化/关机/fork bomb 这类灾难性
# 误操作，不拦单文件删除等日常清理。
_DANGEROUS_PATTERNS = [
    r"(^|[;&|]\s*)\b(format|mkfs|mkfs\.\w+|fdisk|cfdisk)\b",   # 磁盘格式化/分区
    r"\bdd\s+.*\sof=/dev/",                                   # 写裸设备
    r"(^|[;&|]\s*)\b(shutdown|reboot|halt|poweroff)\b",        # 电源控制
    r"rmdir\s+/[^ ]*s",                                        # rmdir /s 递归删目录
    r"\brd\s+/[^ ]*s",                                         # rd /s 递归删目录
    r"del\s+/[^ ]*s",                                          # del /s 递归删文件
    r":\(\)\s*\{",                                             # fork bomb
    r"cipher\s+/w",                                            # 磁盘剩余空间擦除
    r"\brm\b[^\n]*\s/+\s*$",                                   # rm -rf / 删根
    r"\brm\b[^\n]*\s/+\*",                                     # rm -rf /*
    r"\brm\b[^\n]*\s~\s*$",                                    # rm -rf ~ 删家目录
    r"\brm\b[^\n]*\s\./?\s*$",                                 # rm -rf . 删当前目录
]


class RunShellTool(Tool):
    """执行 Shell 命令并返回输出。"""

    name = "run_shell"

    @staticmethod
    def _is_dangerous(command: str) -> bool:
        """是否命中危险黑名单（大小写不敏感）。"""
        return any(
            re.search(pat, command, re.IGNORECASE) for pat in _DANGEROUS_PATTERNS
        )

    def execute(self, arguments: dict) -> Observation:
        command = arguments.get("command", "")

        if not command:
            return Observation(
                success=False,
                content="缺少必需参数: 'command'",
            )

        start = time.monotonic()
        if self._is_dangerous(command):
            log("run_shell", start, f"拦截危险命令: {command[:80]}")
            return Observation(
                success=False,
                content=(
                    "命令已拦截：疑似不可逆破坏性/系统级操作"
                    "（rm 根目录/磁盘格式化/关机/fork bomb 等）。\n"
                    "如确属必要，请人工在终端执行，或把命令拆成更小的安全操作。"
                ),
            )

        try:
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=RUN_SHELL_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            log("run_shell", start, f"超时（{RUN_SHELL_TIMEOUT}s）: {command[:80]}")
            return Observation(
                success=False,
                content=f"命令执行超时（{RUN_SHELL_TIMEOUT}秒）: {command}",
            )
        except OSError as exc:
            log("run_shell", start, f"失败: {exc}")
            return Observation(
                success=False,
                content=f"执行命令失败: {exc}",
            )
        log("run_shell", start)

        # 合并 stdout 和 stderr
        output = result.stdout
        if result.stderr:
            if output:
                output += "\n--- stderr ---\n"
            output += result.stderr

        return Observation(
            success=result.returncode == 0,
            content=output if output else "(无输出)",
            metadata={
                "returncode": result.returncode,
                "command": command,
            },
        )