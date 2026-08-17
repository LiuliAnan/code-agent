import os

from code_agent.agent.models import Observation
from code_agent.tools.base import Tool


class EditFileTool(Tool):
    """精确修改文件：用 new_string 替换 old_string。

    比 write_file 更精细，只改匹配的部分，不动其他内容。
    old_string 必须唯一匹配，否则报错。
    """

    name = "edit_file"

    def execute(self, arguments: dict) -> Observation:
        path = arguments.get("path", "")
        old_string = arguments.get("old_string", "")
        new_string = arguments.get("new_string", "")
        replace_all = arguments.get("replace_all", False)

        if not path:
            return Observation(
                success=False,
                content="缺少必需参数: 'path'",
            )
        if not old_string:
            return Observation(
                success=False,
                content="缺少必需参数: 'old_string'",
            )

        path = os.path.expanduser(path)

        try:
            with open(path, encoding="utf-8") as f:
                content = f.read()
        except FileNotFoundError:
            return Observation(
                success=False,
                content=f"文件未找到: {path}",
            )
        except OSError as exc:
            return Observation(
                success=False,
                content=f"读取文件出错: {exc}",
            )

        count = content.count(old_string)

        if count == 0:
            return Observation(
                success=False,
                content=f"未找到匹配内容: {old_string[:50]}...",
            )

        if count > 1 and not replace_all:
            return Observation(
                success=False,
                content=f"找到 {count} 处匹配，请提供更具体的 old_string 或设置 replace_all=true",
            )

        if replace_all:
            new_content = content.replace(old_string, new_string)
            replaced = count
        else:
            new_content = content.replace(old_string, new_string, 1)
            replaced = 1

        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(new_content)
        except OSError as exc:
            return Observation(
                success=False,
                content=f"写入文件出错: {exc}",
            )

        return Observation(
            success=True,
            content=f"已替换 {replaced} 处: {path}",
            metadata={"path": path, "replacements": replaced},
        )