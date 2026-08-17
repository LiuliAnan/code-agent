"""阶段 7：最终报告生成（确定性，无 LLM）。

汇总整个流水线的数据，生成 Markdown 格式的转换报告：

    项目概要 -> 函数分类 -> 转换结果 -> 集成结果 -> 失败分析 -> 文件清单

读取前几个阶段持久化的 JSON 文件，不重新执行任何阶段。
"""

import json
import os
from datetime import datetime

from code_agent.models.classification import ClassificationReport
from code_agent.models.conversion import ConversionReport
from code_agent.models.integration import IntegrationResult


class Reporter:
    """最终报告生成器。"""

    def generate(
        self,
        project_name: str,
        classification: ClassificationReport | None,
        conversion: ConversionReport | None,
        integration: IntegrationResult | None,
        cpp_dir: str = "",
    ) -> str:
        """生成 Markdown 报告，返回报告内容字符串。

        参数:
            project_name: 项目名称
            classification: 分类报告
            conversion: 转换报告
            integration: 集成结果
            cpp_dir: C++ 输出目录（用于列出生成的文件）
        """
        lines = [
            f"# Python -> C++ 转换报告: {project_name}",
            "",
            f"> 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            "",
            "---",
            "",
        ]

        # 1. 概要
        lines.extend(self._section_overview(classification, conversion, integration))

        # 2. 函数分类
        if classification:
            lines.extend(self._section_classification(classification))

        # 3. 转换结果
        if conversion:
            lines.extend(self._section_conversion(conversion))

        # 4. 集成结果
        if integration:
            lines.extend(self._section_integration(integration))

        # 5. 文件清单
        if cpp_dir:
            lines.extend(self._section_files(cpp_dir))

        return "\n".join(lines)

    def generate_process(
        self,
        project_name: str,
        classification: ClassificationReport | None,
        conversion: ConversionReport | None,
    ) -> str:
        """生成转换过程详细说明（转换完成后自动附带在输出目录）。

        与 generate() 的区别：只基于转换阶段的数据，逐函数记录
        generate -> compile -> test -> review 的完整过程（状态、修复次数、
        编译/测试/审查细节），并附上最终生成的 .h / .cpp / 测试代码，
        方便直接打开查看检查。
        """
        lines = [
            f"# 转换过程说明: {project_name}",
            "",
            f"> 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            "",
            "本文件由转换阶段自动生成，逐函数记录生成过程并附上最终 C++ 代码。",
            "",
            "---",
            "",
        ]

        # 概要
        total = len(conversion.functions) if conversion else 0
        by_status: dict[str, int] = {}
        if conversion:
            for func in conversion.functions.values():
                by_status[func.status.value] = by_status.get(func.status.value, 0) + 1
        status_text = ", ".join(f"{k}: {v}" for k, v in by_status.items()) or "无"
        lines += [
            "## 概要",
            "",
            f"- 函数总数: {total}",
            f"- 状态统计: {status_text}",
            "",
            "---",
            "",
        ]

        if not conversion or not conversion.functions:
            lines.append("（没有转换记录）")
            return "\n".join(lines)

        cat_desc = {
            "cpp_library": "C++ 开源库映射",
            "cpp_builtin": "C++ 标准库映射",
            "llm_generated": "LLM 生成",
            "stub": "占位函数",
        }
        status_icon = {
            "reviewed": "✅ reviewed",
            "tested": "✅ tested",
            "compiled": "⚠️ compiled",
            "generated": "⚠️ generated",
            "failed": "❌ failed",
            "pending": "⬜ pending",
        }

        for name, func in conversion.functions.items():
            cat = cat_desc.get(func.category, func.category or "未知")
            lines.append(f"## {name}（{cat}）")
            lines.append("")
            lines.append(f"- 状态: {status_icon.get(func.status.value, func.status.value)}")
            if func.cpp_target:
                lines.append(f"- C++ 目标: `{func.cpp_target}`")
            lines.append(f"- 修复次数: {func.attempts}")
            if func.skipped_test:
                lines.append("- 数值测试: ⏭️ 跳过")
            elif func.test_result:
                tr = func.test_result
                passed = "✅ 通过" if tr.passed else "❌ 失败"
                lines.append(f"- 数值测试: {passed}")
                if tr.expected:
                    lines.append(f"- 期望输出: `{tr.expected[:100]}`")
                if tr.actual:
                    lines.append(f"- 实际输出: `{tr.actual[:100]}`")
                if tr.error:
                    lines.append("- 测试错误:")
                    lines.append("```")
                    lines.append(tr.error[:300])
                    lines.append("```")
            else:
                lines.append("- 数值测试: 未运行")
            if func.review_notes:
                approved = "✅" if func.review_approved else "❌"
                lines.append(f"- 审查: {approved} {func.review_notes[:100]}")
            if func.compile_errors:
                lines.append("- 编译错误:")
                lines.append("```")
                lines.append(func.compile_errors[:300])
                lines.append("```")
            lines.append("")

            # 最终代码（自包含，便于检查）
            safe_name = name.replace(".", "_")
            if func.header:
                lines.append(f"### {safe_name}.h")
                lines.append("")
                lines.append("```cpp")
                lines.append(func.header.rstrip())
                lines.append("```")
                lines.append("")
            if func.source:
                lines.append(f"### {safe_name}.cpp")
                lines.append("")
                lines.append("```cpp")
                lines.append(func.source.rstrip())
                lines.append("```")
                lines.append("")
            if func.test_source:
                lines.append(f"### tests/test_{safe_name}.cpp")
                lines.append("")
                lines.append("```cpp")
                lines.append(func.test_source.rstrip())
                lines.append("```")
                lines.append("")

            lines.append("---")
            lines.append("")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 报告各部分
    # ------------------------------------------------------------------

    @staticmethod
    def _section_overview(
        classification: ClassificationReport | None,
        conversion: ConversionReport | None,
        integration: IntegrationResult | None,
    ) -> list[str]:
        """概要：函数数、成功数、集成状态。"""
        total = len(classification.results) if classification else 0
        converted = 0
        failed = 0
        if conversion:
            for func in conversion.functions.values():
                if func.status.value == "reviewed":
                    converted += 1
                elif func.status.value == "failed":
                    failed += 1

        integ_status = "未集成"
        if integration:
            if integration.build_success and integration.run_success:
                integ_status = "✅ 构建运行成功" + (
                    "，输出匹配" if integration.output_matches else "，输出有差异"
                )
            elif integration.build_success:
                integ_status = "⚠️ 构建成功，运行失败"
            else:
                integ_status = "❌ 构建失败"

        return [
            "## 概要",
            "",
            f"| 指标 | 值 |",
            f"|------|------|",
            f"| 函数总数 | {total} |",
            f"| 转换成功 | {converted} |",
            f"| 转换失败 | {failed} |",
            f"| 集成状态 | {integ_status} |",
            "",
            "---",
            "",
        ]

    @staticmethod
    def _section_classification(report: ClassificationReport) -> list[str]:
        """函数分类详情。"""
        lines = ["## 函数分类", ""]

        # 按类别分组
        by_category: dict[str, list[str]] = {}
        for name, result in report.results.items():
            by_category.setdefault(result.category.value, []).append(name)

        cat_desc = {
            "cpp_library": "C++ 开源库映射",
            "cpp_builtin": "C++ 标准库映射",
            "llm_generated": "LLM 生成",
            "stub": "占位函数",
        }

        lines.append("| 函数 | 分类 | C++ 目标 | 理由 |")
        lines.append("|------|------|----------|------|")
        for name, result in report.results.items():
            target = result.cpp_target or "-"
            reason = result.reason[:60].replace("|", "/")
            lines.append(
                f"| `{name}` | {cat_desc.get(result.category.value, result.category.value)} | "
                f"`{target}` | {reason} |"
            )

        lines.extend(["", "---", ""])
        return lines

    @staticmethod
    def _section_conversion(report: ConversionReport) -> list[str]:
        """转换结果详情。"""
        lines = ["## 转换结果", ""]

        lines.append("| 函数 | 状态 | 数值测试 | 审查 | 修复次数 |")
        lines.append("|------|------|----------|------|----------|")
        for name, func in report.functions.items():
            if func.test_result:
                test = "✅ 通过" if func.test_result.passed else "❌ 失败"
            elif func.skipped_test:
                test = "⏭️ 跳过"
            else:
                test = "-"
            review = "✅" if func.review_approved else "❌"
            status_icon = {"reviewed": "✅", "failed": "❌"}.get(
                func.status.value, func.status.value
            )
            lines.append(
                f"| `{name}` | {status_icon} {func.status.value} | "
                f"{test} | {review} | {func.attempts} |"
            )

        # 失败详情
        failures = [f for f in report.functions.values() if f.status.value == "failed"]
        if failures:
            lines.extend(["", "### 失败详情", ""])
            for func in failures:
                lines.append(f"**{func.function_name}**:")
                if func.compile_errors:
                    lines.append(f"```\n{func.compile_errors[:300]}\n```")
                lines.append("")

        lines.extend(["---", ""])
        return lines

    @staticmethod
    def _section_integration(result: IntegrationResult) -> list[str]:
        """集成结果详情。"""
        lines = ["## 集成结果", ""]

        lines.append(f"- 构建方式: `{result.build_method}`")
        lines.append(f"- 构建成功: {'✅' if result.build_success else '❌'}")
        if result.executable_path:
            lines.append(f"- 可执行文件: `{result.executable_path}`")
        if result.source_files:
            lines.append(f"- 编译文件: {', '.join(f'`{f}`' for f in result.source_files)}")
        if result.skipped_files:
            lines.append(f"- 跳过文件: {', '.join(f'`{f}`' for f in result.skipped_files)}")

        if result.run_success:
            lines.append(f"- 运行成功: ✅")
            lines.append(f"- 输出匹配: {'✅ 是' if result.output_matches else '⚠️ 否'}")
            lines.extend(["", "### 输出对比", ""])
            lines.append("**C++ 输出:**")
            lines.append(f"```\n{result.run_output}\n```")
            lines.append("**Python 期望输出:**")
            lines.append(f"```\n{result.expected_output}\n```")
        elif result.build_success:
            lines.append(f"- 运行成功: ❌")
            if result.run_output:
                lines.append(f"```\n{result.run_output[:300]}\n```")
        elif result.build_output:
            lines.extend(["", "### 构建错误", ""])
            lines.append(f"```\n{result.build_output[:300]}\n```")

        lines.extend(["", "---", ""])
        return lines

    @staticmethod
    def _section_files(cpp_dir: str) -> list[str]:
        """生成的文件清单。"""
        lines = ["## 生成的文件", ""]

        if not os.path.isdir(cpp_dir):
            lines.append("（输出目录不存在）")
            return lines + ["", "---", ""]

        files = sorted(os.listdir(cpp_dir))
        lines.append("| 文件 | 类型 |")
        lines.append("|------|------|")
        for f in files:
            # tests/ 子目录：单独展开列出里面的测试文件
            if os.path.isdir(os.path.join(cpp_dir, f)) and f == "tests":
                test_files = sorted(os.listdir(os.path.join(cpp_dir, f)))
                lines.append(f"| `{f}/` | 测试目录（{len(test_files)} 个文件） |")
                for tf in test_files:
                    lines.append(f"| `{f}/{tf}` | 测试 |")
                continue

            if f.endswith(".h"):
                ftype = "头文件"
            elif f == "CMakeLists.txt":
                ftype = "构建配置"
            elif f.endswith(".json"):
                ftype = "报告"
            elif f.endswith(".cpp"):
                ftype = "源文件"
            elif f.endswith(".exe"):
                ftype = "可执行文件"
            elif f.endswith(".md"):
                ftype = "说明文档"
            elif os.path.isdir(os.path.join(cpp_dir, f)):
                ftype = "目录"
            else:
                ftype = "其他"
            lines.append(f"| `{f}` | {ftype} |")

        lines.extend(["", "---", ""])
        return lines
