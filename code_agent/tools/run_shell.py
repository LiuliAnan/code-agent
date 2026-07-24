import subprocess

from code_agent.agent.models import Observation
from code_agent.tools.base import Tool


class RunShellTool(Tool):
    """执行 Shell 命令并返回输出。"""

    name = "run_shell"

    def execute(self, arguments: dict) -> Observation:
        command = arguments.get("command", "")

        if not command:
            return Observation(
                success=False,
                content="缺少必需参数: 'command'",
            )

        try:
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            return Observation(
                success=False,
                content=f"命令执行超时（30秒）: {command}",
            )
        except OSError as exc:
            return Observation(
                success=False,
                content=f"执行命令失败: {exc}",
            )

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