import os
import re

from code_agent.agent.models import Observation
from code_agent.tools.base import Tool


class GrepTool(Tool):
    """在文件中搜索文本模式，返回匹配的行。"""

    name = "grep"

    def execute(self, arguments: dict) -> Observation:
        pattern = arguments.get("pattern", "")
        path = arguments.get("path", ".")
        file_glob = arguments.get("glob", "*.py")

        if not pattern:
            return Observation(
                success=False,
                content="缺少必需参数: 'pattern'",
            )

        path = os.path.expanduser(path)

        try:
            regex = re.compile(pattern)
        except re.error as exc:
            return Observation(
                success=False,
                content=f"正则表达式无效: {exc}",
            )

        try:
            matches = self._search(path, regex, file_glob)
        except OSError as exc:
            return Observation(
                success=False,
                content=f"搜索出错: {exc}",
            )

        if not matches:
            return Observation(
                success=True,
                content="无匹配结果",
                metadata={"count": 0},
            )

        lines = []
        for m in matches:
            lines.append(f"{m['file']}:{m['line']}: {m['content']}")

        return Observation(
            success=True,
            content="\n".join(lines),
            metadata={"count": len(matches)},
        )

    def _search(
        self, path: str, regex: re.Pattern, file_glob: str
    ) -> list[dict]:
        """递归搜索文件，返回匹配结果。"""
        from fnmatch import fnmatch

        results = []

        if os.path.isfile(path):
            files = [path]
        else:
            files = []
            for root, dirs, names in os.walk(path):
                for name in names:
                    if fnmatch(name, file_glob):
                        files.append(os.path.join(root, name))

        for filepath in files:
            try:
                with open(filepath, encoding="utf-8") as f:
                    for lineno, line in enumerate(f, 1):
                        if regex.search(line):
                            results.append({
                                "file": filepath,
                                "line": lineno,
                                "content": line.rstrip(),
                            })
            except (OSError, UnicodeDecodeError):
                continue

        return results