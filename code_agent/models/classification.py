from enum import Enum

from pydantic import BaseModel, Field


class FuncCategory(str, Enum):
    """函数的 C++ 转换分类策略。

    决定每个 Python 函数用哪种方式转成 C++：
        cpp_library   - 映射到 C++ 开源库（如 OpenCV、Eigen）
        cpp_builtin   - 映射到 C++ 标准库函数（如 std::min、std::sort）
        llm_generated - 由 LLM 从源码逐行生成 C++ 代码
        stub          - 占位函数（太复杂或目标不需要）
    """

    CPP_LIBRARY = "cpp_library"
    CPP_BUILTIN = "cpp_builtin"
    LLM_GENERATED = "llm_generated"
    STUB = "stub"


class ClassificationResult(BaseModel):
    """单个函数的分类结果。"""

    function_name: str
    category: FuncCategory
    reason: str = ""                   # 分类理由（LLM 给出）
    cpp_target: str = ""               # 目标 C++ 库/函数（如 "std::min"、"cv::imread"）


class ClassificationReport(BaseModel):
    """整个项目的分类报告。

    results: 函数名 -> 分类结果
    """

    results: dict[str, ClassificationResult] = Field(default_factory=dict)

    def summary(self) -> str:
        """生成可读摘要，用于 Agent 上下文。"""
        if not self.results:
            return "分类报告: 空"

        # 按类别分组统计
        by_category: dict[str, list[str]] = {}
        for name, result in self.results.items():
            by_category.setdefault(result.category.value, []).append(name)

        lines = [f"分类报告: {len(self.results)} 个函数"]
        for category, names in by_category.items():
            lines.append(f"  [{category}] {len(names)} 个: {', '.join(names)}")

        lines.append("")
        lines.append("详情:")
        for name, result in self.results.items():
            target = f" -> {result.cpp_target}" if result.cpp_target else ""
            lines.append(f"  {name}: {result.category.value}{target}")

        return "\n".join(lines)
