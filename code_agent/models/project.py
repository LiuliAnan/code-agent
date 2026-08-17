from pydantic import BaseModel, Field

from code_agent.models.function import FuncSymbol


class ProjectGraph(BaseModel):
    """整个 Python 项目的结构图。

    由 AST 解析器生成，包含所有函数和调用关系。
    """

    functions: dict[str, FuncSymbol] = Field(default_factory=dict)  # 函数名 -> 符号
    entry_point: str = ""                          # 入口函数名
    call_graph: dict[str, list[str]] = Field(default_factory=dict)  # 调用关系图
    files: list[str] = Field(default_factory=list)  # 所有 .py 文件

    def summary(self) -> str:
        """生成可读的项目摘要，用于 Agent 上下文。"""
        lines = [
            f"项目摘要: {len(self.functions)} 个函数, {len(self.files)} 个文件",
            f"入口: {self.entry_point}",
            "",
            "函数列表:",
        ]
        for name, func in self.functions.items():
            calls_str = ", ".join(func.calls) if func.calls else "无"
            lines.append(f"  {name}({', '.join(func.params)}) -> 调用: {calls_str}")

        lines.append("")
        lines.append("调用关系:")
        for caller, callees in self.call_graph.items():
            if callees:
                lines.append(f"  {caller} -> {', '.join(callees)}")

        return "\n".join(lines)