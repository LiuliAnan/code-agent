from enum import Enum

from pydantic import BaseModel, Field


class ConversionStatus(str, Enum):
    """单个函数的 C++ 转换状态。"""

    PENDING = "pending"          # 未开始
    GENERATED = "generated"      # C++ 已生成
    COMPILED = "compiled"        # 编译通过
    TESTED = "tested"            # 数值测试通过
    REVIEWED = "reviewed"        # 审查通过（最终成功）
    FAILED = "failed"            # 最终失败（超过修复次数）


class TestResult(BaseModel):
    """数值单元测试的运行结果。"""

    passed: bool = False
    expected: str = ""           # 期望输出
    actual: str = ""             # 实际输出
    error: str = ""              # 错误/异常信息


class CppFunction(BaseModel):
    """单个函数的 C++ 转换结果。

    记录整个 generate -> compile -> test -> review -> repair 循环的产物。
    """

    function_name: str
    category: str = ""                       # 来自分类（FuncCategory 值）
    cpp_target: str = ""                     # 来自分类（如 "std::max"）
    header: str = ""                         # 生成的 .h 内容
    source: str = ""                         # 生成的 .cpp 内容
    test_source: str = ""                    # 测试代码内容（无测试则为空）
    status: ConversionStatus = ConversionStatus.PENDING
    compile_errors: str = ""                 # 最后一次编译错误
    test_result: TestResult | None = None    # 测试结果（无测试则为 None）
    review_notes: str = ""                   # 审查意见
    review_approved: bool = False            # 审查是否通过
    attempts: int = 0                        # 修复尝试总次数
    skipped_test: bool = False               # 是否跳过数值测试
    calls: list[str] = Field(default_factory=list)  # 项目内被调用的函数名（集成文件粒度
                                                   # 依赖检查用；转换时从 AST 调用图填充，
                                                   # 旧报告缺省空列表 -> 检查为 no-op，向后兼容）


class ConversionReport(BaseModel):
    """整个项目的 C++ 转换报告。"""

    functions: dict[str, CppFunction] = Field(default_factory=dict)
    output_dir: str = ""

    def summary(self) -> str:
        """生成可读摘要，用于 Agent 上下文。"""
        if not self.functions:
            return "转换报告: 空"

        # 按状态分组统计
        by_status: dict[str, list[str]] = {}
        for name, func in self.functions.items():
            by_status.setdefault(func.status.value, []).append(name)

        lines = [f"转换报告: {len(self.functions)} 个函数"]
        for status, names in by_status.items():
            lines.append(f"  [{status}] {len(names)} 个: {', '.join(names)}")

        lines.append("")
        lines.append("详情:")
        for name, func in self.functions.items():
            test_info = ""
            if func.test_result:
                test_info = " 测试通过" if func.test_result.passed else " 测试失败"
            elif func.skipped_test:
                test_info = " 跳过测试"
            review_info = " 审查通过" if func.review_approved else ""
            lines.append(
                f"  {name}: {func.status.value}{test_info}{review_info}"
                f" ({func.attempts} 次修复)"
            )

        return "\n".join(lines)
