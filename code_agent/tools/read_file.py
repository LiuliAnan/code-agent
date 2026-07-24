import os

from code_agent.agent.models import Observation
from code_agent.tools.base import Tool


class ReadFileTool(Tool):
    """从磁盘读取文件并返回其内容。"""

    name = "read_file"

    def execute(self, arguments: dict) -> Observation:
        path = arguments.get("path", "")

        if not path:
            return Observation(
                success=False,
                content="缺少必需参数: 'path'",
            )

        # 展开 ~ 并解析相对路径
        path = os.path.expanduser(path)

        try:
            with open(path, encoding="utf-8") as f:
                content = f.read()
        except FileNotFoundError:
            return Observation(
                success=False,
                content=f"文件未找到: {path}",
            )
        except IsADirectoryError:
            return Observation(
                success=False,
                content=f"路径是一个目录，不是文件: {path}",
            )
        except PermissionError:
            return Observation(
                success=False,
                content=f"权限不足: {path}",
            )
        except OSError as exc:
            return Observation(
                success=False,
                content=f"读取文件出错 {path}: {exc}",
            )

        return Observation(
            success=True,
            content=content,
            metadata={"path": path, "size": len(content)},
        )