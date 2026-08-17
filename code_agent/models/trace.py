from typing import Any

from pydantic import BaseModel, Field


class ArgTrace(BaseModel):
    """单个参数或返回值的类型和值。"""

    type: str           # 类型名: "int", "str", "list" 等
    value: Any = None   # 实际值


class FuncCallTrace(BaseModel):
    """一次函数调用的完整记录。"""

    inputs: dict[str, ArgTrace] = Field(default_factory=dict)  # 参数名 -> 类型+值
    output: ArgTrace | None = None                             # 返回值
    error: str | None = None                                   # 异常信息


class TraceLog(BaseModel):
    """整个黄金运行的追踪日志。

    traces: 函数名 -> 多次调用记录列表
    """

    traces: dict[str, list[FuncCallTrace]] = Field(default_factory=dict)

    def summary(self) -> str:
        """生成可读摘要。"""
        lines = [f"追踪日志: {len(self.traces)} 个函数被调用"]
        for func_name, calls in self.traces.items():
            lines.append(f"  {func_name}: {len(calls)} 次调用")
            if calls:
                first = calls[0]
                if first.inputs:
                    param_str = ", ".join(
                        f"{k}: {v.type}" for k, v in first.inputs.items()
                    )
                    lines.append(f"    参数类型: {param_str}")
                if first.output:
                    lines.append(f"    返回类型: {first.output.type}")
        return "\n".join(lines)