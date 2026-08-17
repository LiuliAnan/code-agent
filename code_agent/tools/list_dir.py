import os

from code_agent.agent.models import Observation
from code_agent.tools.base import Tool


class ListDirTool(Tool):
    """列出目录内容，区分文件和文件夹。"""

    name = "list_dir"

    def execute(self, arguments: dict) -> Observation:
        path = arguments.get("path", ".")
        recursive = arguments.get("recursive", False)

        path = os.path.expanduser(path)

        if not os.path.exists(path):
            return Observation(
                success=False,
                content=f"路径不存在: {path}",
            )

        if not os.path.isdir(path):
            return Observation(
                success=False,
                content=f"不是目录: {path}",
            )

        try:
            entries = self._scan(path, recursive=recursive)
        except OSError as exc:
            return Observation(
                success=False,
                content=f"读取目录出错: {exc}",
            )

        if not entries:
            return Observation(
                success=True,
                content="(空目录)",
            )

        lines = []
        for entry in entries:
            tag = "[目录]" if entry["is_dir"] else "[文件]"
            lines.append(f"{tag} {entry['path']}")

        return Observation(
            success=True,
            content="\n".join(lines),
            metadata={"count": len(entries), "path": path},
        )

    def _scan(self, path: str, recursive: bool) -> list[dict]:
        """扫描目录，返回条目列表。"""
        entries = []
        for name in sorted(os.listdir(path)):
            full = os.path.join(path, name)
            is_dir = os.path.isdir(full)
            entries.append({"path": full, "is_dir": is_dir})
            if recursive and is_dir:
                entries.extend(self._scan(full, recursive=True))
        return entries