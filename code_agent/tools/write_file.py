import os

from code_agent.agent.models import Observation
from code_agent.tools.base import Tool


class WriteFileTool(Tool):
    """将内容写入文件。如果文件已存在则覆盖，自动创建父目录。"""

    name = "write_file"

    def execute(self, arguments: dict) -> Observation:
        path = arguments.get("path", "")
        content = arguments.get("content", "")

        if not path:
            return Observation(
                success=False,
                content="缺少必需参数: 'path'",
            )

        # 展开 ~
        path = os.path.expanduser(path)

        # 自动创建父目录
        parent = os.path.dirname(path)
        if parent:
            try:
                os.makedirs(parent, exist_ok=True)
            except OSError as exc:
                return Observation(
                    success=False,
                    content=f"创建目录失败 {parent}: {exc}",
                )

        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
        except PermissionError:
            return Observation(
                success=False,
                content=f"权限不足，无法写入: {path}",
            )
        except IsADirectoryError:
            return Observation(
                success=False,
                content=f"路径是一个目录，无法写入: {path}",
            )
        except OSError as exc:
            return Observation(
                success=False,
                content=f"写入文件出错 {path}: {exc}",
            )

        return Observation(
            success=True,
            content=f"文件已写入: {path}",
            metadata={"path": path, "size": len(content)},
        )