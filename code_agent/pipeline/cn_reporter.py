"""中文转换报告生成（阶段 7 的可选中文版）。

确定性部分（CnReporter）完全复用流水线产物：
    - conversion_report.json（ConversionReport）
    - integration_result.json（IntegrationResult）
    - classification.json（ClassificationReport，可能在 fixture 目录或 cpp 目录）
    - traces_summary.txt（黄金运行追踪摘要）

LLM 深度分析部分（CnReportLlm）从上述 JSON 抽取紧凑数据，调用 DeepSeek
生成中文 Markdown 分析报告（不编造数据，只基于给定数据）。

与 reporter.py 的关系：reporter.py 是英文/数字标题的既有报告（勿改），
本模块是其中文版，独立实现、数据模型与风格对齐。
"""

import json
import os
from datetime import datetime

from dotenv import load_dotenv
from openai import OpenAI

from code_agent.agent.tokens import record as record_usage
from code_agent.models.classification import ClassificationReport
from code_agent.models.conversion import ConversionReport
from code_agent.models.integration import IntegrationResult
from code_agent.pipeline.timeouts import call_with_timeout

# 状态图标映射（与 reporter.py 保持一致）
_STATUS_ICON = {
    "reviewed": "✅ reviewed",
    "tested": "✅ tested",
    "compiled": "⚠️ compiled",
    "generated": "⚠️ generated",
    "failed": "❌ failed",
    "pending": "⬜ pending",
}

# 类别说明映射
_CAT_DESC = {
    "cpp_library": "C++ 开源库映射",
    "cpp_builtin": "C++ 标准库映射",
    "llm_generated": "LLM 生成",
    "stub": "占位函数",
}


class CnReporter:
    """中文转换报告生成器（确定性，无 LLM）。

    只读取已持久化的 JSON / txt 产物，不重新执行任何阶段。
    """

    def generate(
        self,
        project_name: str,
        fixture_dir: str,
        cpp_dir: str,
    ) -> str:
        """生成中文 Markdown 报告全文（写入由调用方负责）。

        参数:
            project_name: 项目名称（用于标题）
            fixture_dir: 原始 Python 项目目录（分类结果可能在这里）
            cpp_dir: C++ 输出目录（转换/集成产物所在地）
        """
        conversion = self._load_json(
            os.path.join(cpp_dir, "conversion_report.json"), ConversionReport
        )
        integration = self._load_json(
            os.path.join(cpp_dir, "integration_result.json"), IntegrationResult
        )
        # 分类结果可能落在 fixture 目录或 cpp 目录，两处都试
        classification = self._load_json(
            os.path.join(fixture_dir, "classification.json"), ClassificationReport
        )
        if classification is None:
            classification = self._load_json(
                os.path.join(cpp_dir, "classification.json"), ClassificationReport
            )

        lines = [
            f"# {project_name} 转换报告（中文）",
            "",
            f"> 生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            "",
            "本文件由流水线产物自动生成，数据全部来自转换/集成阶段持久化的 JSON 与追踪摘要。",
            "",
            "---",
            "",
        ]

        lines.extend(self._section_overview(conversion, integration))
        lines.extend(self._section_classification(classification))
        lines.extend(self._section_conversion(conversion))
        lines.extend(self._section_test_details(conversion, cpp_dir))
        lines.extend(self._section_failures(conversion))
        lines.extend(self._section_integration(integration))
        lines.extend(self._section_files(cpp_dir))

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 各章节
    # ------------------------------------------------------------------

    @staticmethod
    def _section_overview(
        conversion: ConversionReport | None,
        integration: IntegrationResult | None,
    ) -> list[str]:
        """一、项目概览：函数总数、各状态统计、集成状态。"""
        total = len(conversion.functions) if conversion else 0
        by_status: dict[str, int] = {}
        if conversion:
            for func in conversion.functions.values():
                by_status[func.status.value] = by_status.get(func.status.value, 0) + 1
        status_text = ", ".join(f"{k}: {v}" for k, v in by_status.items()) or "无"

        lines = ["## 一、项目概览", ""]

        if integration:
            build_ok = "✅" if integration.build_success else "❌"
            run_ok = "✅" if integration.run_success else "❌"
            match_ok = "✅" if integration.output_matches else "❌"
            lines += [
                "| 指标 | 值 |",
                "|------|------|",
                f"| 函数总数 | {total} |",
                f"| 状态统计 | {status_text} |",
                f"| 构建方式 | `{integration.build_method}` |",
                f"| 构建成功 | {build_ok} |",
                f"| 运行成功 | {run_ok} |",
                f"| 输出匹配 | {match_ok} |",
                "",
            ]
        else:
            lines += [
                "| 指标 | 值 |",
                "|------|------|",
                f"| 函数总数 | {total} |",
                f"| 状态统计 | {status_text} |",
                f"| 集成结果 | 未集成（无 integration_result.json） |",
                "",
            ]

        lines += ["---", ""]
        return lines

    @staticmethod
    def _section_classification(
        classification: ClassificationReport | None,
    ) -> list[str]:
        """二、函数分类：函数名 | 分类 | 类别说明 | C++ 目标 | 理由。"""
        lines = ["## 二、函数分类", ""]

        if not classification or not classification.results:
            lines.append("（无分类结果）")
            lines += ["", "---", ""]
            return lines

        lines.append("| 函数 | 分类 | 类别说明 | C++ 目标 | 理由 |")
        lines.append("|------|------|----------|----------|------|")
        for name, result in classification.results.items():
            target = result.cpp_target or "-"
            reason = result.reason[:60].replace("|", "/")
            cat_name = result.category.value
            cat_desc = _CAT_DESC.get(cat_name, cat_name)
            lines.append(
                f"| `{name}` | {cat_name} | {cat_desc} | `{target}` | {reason} |"
            )

        lines += ["", "---", ""]
        return lines

    @staticmethod
    def _section_conversion(conversion: ConversionReport | None) -> list[str]:
        """三、转换结果：函数名 | 状态 | 数值测试 | 审查 | 修复次数 + 状态统计。"""
        lines = ["## 三、转换结果", ""]

        if not conversion or not conversion.functions:
            lines.append("（无转换记录）")
            lines += ["", "---", ""]
            return lines

        by_status: dict[str, int] = {}
        lines.append("| 函数 | 状态 | 数值测试 | 审查 | 修复次数 |")
        lines.append("|------|------|----------|------|----------|")
        for name, func in conversion.functions.items():
            by_status[func.status.value] = by_status.get(func.status.value, 0) + 1
            if func.test_result:
                test = "✅ 通过" if func.test_result.passed else "❌ 失败"
            elif func.skipped_test:
                test = "⏭️ 跳过"
            else:
                test = "-"
            review = "✅" if func.review_approved else "❌"
            status = _STATUS_ICON.get(func.status.value, func.status.value)
            lines.append(
                f"| `{name}` | {status} | {test} | {review} | {func.attempts} |"
            )

        status_text = ", ".join(f"{k}: {v}" for k, v in by_status.items())
        lines += [
            "",
            f"**状态统计**: {status_text}",
            "",
            "---",
            "",
        ]
        return lines

    @staticmethod
    def _section_test_details(
        conversion: ConversionReport | None, cpp_dir: str
    ) -> list[str]:
        """四、测试详情：逐函数数值测试信息 + 黄金运行追踪摘要。"""
        lines = ["## 四、测试详情", ""]

        if not conversion or not conversion.functions:
            lines.append("（无转换记录）")
        else:
            lines.append("### 数值测试")
            lines.append("")
            for name, func in conversion.functions.items():
                lines.append(f"**{name}**")
                if func.skipped_test:
                    lines.append("- 数值测试: ⏭️ 跳过（跳过数值测试）")
                elif func.test_result:
                    tr = func.test_result
                    passed = "✅ 通过" if tr.passed else "❌ 失败"
                    lines.append(f"- 数值测试: {passed}")
                    if tr.expected:
                        lines.append(f"- 期望输出: `{tr.expected[:200]}`")
                    if tr.actual:
                        lines.append(f"- 实际输出: `{tr.actual[:200]}`")
                    if tr.error:
                        lines.append("- 测试错误:")
                        lines.append("```")
                        lines.append(tr.error[:500])
                        lines.append("```")
                else:
                    lines.append("- 数值测试: 无（未运行）")
                lines.append("")

        # 黄金运行追踪摘要（原样引用）
        lines.append("### 黄金运行追踪摘要（traces_summary.txt）")
        lines.append("")
        trace_path = os.path.join(cpp_dir, "traces_summary.txt")
        if os.path.isfile(trace_path):
            try:
                with open(trace_path, encoding="utf-8") as f:
                    trace_text = f.read().strip()
            except OSError:
                trace_text = ""
            if trace_text:
                lines.append("```")
                lines.append(trace_text)
                lines.append("```")
            else:
                lines.append("（追踪摘要为空）")
        else:
            lines.append("（无 traces_summary.txt）")

        lines += ["", "---", ""]
        return lines

    @staticmethod
    def _section_failures(conversion: ConversionReport | None) -> list[str]:
        """五、失败原因分析：只列 status==failed 的函数。"""
        lines = ["## 五、失败原因分析", ""]

        if not conversion or not conversion.functions:
            lines.append("（无转换记录）")
            lines += ["", "---", ""]
            return lines

        failures = [f for f in conversion.functions.values() if f.status.value == "failed"]
        if not failures:
            lines.append("无失败函数。")
            lines += ["", "---", ""]
            return lines

        for func in failures:
            lines.append(f"**{func.function_name}**")
            lines.append(f"- 修复次数: {func.attempts}")
            if func.compile_errors:
                lines.append("- 编译/运行错误:")
                lines.append("```")
                lines.append(func.compile_errors[:500])
                lines.append("```")
            if func.test_result and func.test_result.error:
                lines.append("- 测试错误:")
                lines.append("```")
                lines.append(func.test_result.error[:500])
                lines.append("```")
            if func.review_notes:
                lines.append(f"- 审查意见: {func.review_notes[:300]}")
            lines.append("")

        lines += ["---", ""]
        return lines

    @staticmethod
    def _section_integration(integration: IntegrationResult | None) -> list[str]:
        """六、集成结果：构建/运行/输出匹配 + 文件列表 + 输出对比。"""
        lines = ["## 六、集成结果", ""]

        if not integration:
            lines.append("（未集成，无 integration_result.json）")
            lines += ["", "---", ""]
            return lines

        build_ok = "✅" if integration.build_success else "❌"
        run_ok = "✅" if integration.run_success else "❌"
        match_ok = "✅" if integration.output_matches else "❌"
        lines.append(f"- 构建方式: `{integration.build_method}`")
        lines.append(f"- 构建成功: {build_ok}")
        lines.append(f"- 运行成功: {run_ok}")
        lines.append(f"- 输出匹配: {match_ok}")
        if integration.executable_path:
            lines.append(f"- 可执行文件: `{integration.executable_path}`")
        if integration.source_files:
            lines.append(
                f"- 编译文件: {', '.join(f'`{f}`' for f in integration.source_files)}"
            )
        if integration.skipped_files:
            lines.append(
                f"- 跳过文件: {', '.join(f'`{f}`' for f in integration.skipped_files)}"
            )

        if not integration.build_success and integration.build_output:
            lines += ["", "### 构建错误", ""]
            lines.append("```")
            lines.append(integration.build_output[:800])
            lines.append("```")

        if integration.run_output or integration.expected_output:
            lines += ["", "### 输出对比", ""]
            lines.append("**C++ 实际输出:**")
            lines.append("```")
            lines.append(integration.run_output or "（无实际输出）")
            lines.append("```")
            lines.append("**Python 期望输出:**")
            lines.append("```")
            lines.append(integration.expected_output or "（无期望输出）")
            lines.append("```")

        lines += ["", "---", ""]
        return lines

    @staticmethod
    def _section_files(cpp_dir: str) -> list[str]:
        """七、生成的文件清单：文件名 | 类型（类型判断同 reporter.py）。"""
        lines = ["## 七、生成的文件清单", ""]

        if not os.path.isdir(cpp_dir):
            lines.append("（输出目录不存在）")
            lines += ["", "---", ""]
            return lines

        files = sorted(os.listdir(cpp_dir))
        lines.append("| 文件 | 类型 |")
        lines.append("|------|------|")
        for f in files:
            full = os.path.join(cpp_dir, f)
            if os.path.isdir(full) and f == "tests":
                test_files = sorted(os.listdir(full))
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
            elif os.path.isdir(full):
                ftype = "目录"
            else:
                ftype = "其他"
            lines.append(f"| `{f}` | {ftype} |")

        lines += ["", "---", ""]
        return lines

    # ------------------------------------------------------------------
    # 工具方法
    # ------------------------------------------------------------------

    @staticmethod
    def _load_json(path: str, model_cls):
        """从 JSON 文件加载 Pydantic 模型，失败返回 None（不抛异常）。"""
        if not os.path.exists(path):
            return None
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return model_cls.model_validate(data)
        except (OSError, json.JSONDecodeError, ValueError):
            return None


class CnReportLlm:
    """中文转换报告的 LLM 深度分析（可选，吃 token）。

    从各 JSON 抽取紧凑数据（不塞全部源码），调用 DeepSeek 生成中文
    Markdown 分析报告。任何失败都返回错误说明字符串，不抛异常。
    """

    _SYSTEM_PROMPT = (
        "你是 C++ 代码转换质量分析专家。只基于给定数据输出中文 Markdown "
        "分析报告，不得编造任何数据。包括：整体评价、失败原因逐个分析"
        "（结合给定错误）、成功函数模式总结、改进建议。"
    )

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "deepseek-v4-flash",
        base_url: str | None = None,
    ) -> None:
        load_dotenv()
        self._api_key = api_key or os.environ.get("DEEPSEEK_API_KEY")
        if not self._api_key:
            raise ValueError(
                "未找到 DEEPSEEK_API_KEY -- 请在 .env 中设置或传入 api_key=..."
            )
        self._model = model
        base_url = (
            base_url
            or os.environ.get("DEEPSEEK_BASE_URL")
            or "https://ark.cn-beijing.volces.com/api/coding/v3"
        )
        self._client = OpenAI(api_key=self._api_key, base_url=base_url, timeout=120)

    def analyze(
        self,
        project_name: str,
        fixture_dir: str,
        cpp_dir: str,
        timeout: int = 120,
    ) -> str:
        """生成 LLM 深度分析报告（中文 Markdown）。

        参数:
            project_name: 项目名称
            fixture_dir: 原始 Python 项目目录
            cpp_dir: C++ 输出目录
            timeout: LLM 调用硬超时（秒）

        返回 LLM 输出的 Markdown 字符串；调用失败返回包含错误说明的字符串。
        """
        try:
            data = self._extract_data(project_name, fixture_dir, cpp_dir)
            if data is None:
                return "LLM 分析失败：未找到任何流水线产物（conversion_report.json / integration_result.json）"

            user_msg = self._build_user_message(data)

            def invoke() -> str:
                response = self._client.chat.completions.create(
                    model=self._model,
                    messages=[
                        {"role": "system", "content": self._SYSTEM_PROMPT},
                        {"role": "user", "content": user_msg},
                    ],
                )
                record_usage(response.usage)
                content = response.choices[0].message.content
                if content is None:
                    raise RuntimeError("DeepSeek 返回了空响应，请检查 API Key 或网络连接")
                return content

            return call_with_timeout(invoke, timeout, f"cn_report.{project_name}")
        except TimeoutError as exc:
            return f"LLM 分析失败：调用超时（>{timeout}秒）。{exc}"
        except Exception as exc:  # 任何失败都不抛给调用方
            return f"LLM 分析失败：{exc}"

    # ------------------------------------------------------------------
    # 数据抽取（紧凑，不含源码）
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_data(
        project_name: str, fixture_dir: str, cpp_dir: str
    ) -> dict | None:
        """从各 JSON 抽取紧凑数据，返回 dict；无任何产物返回 None。"""
        conversion = CnReporter._load_json(
            os.path.join(cpp_dir, "conversion_report.json"), ConversionReport
        )
        integration = CnReporter._load_json(
            os.path.join(cpp_dir, "integration_result.json"), IntegrationResult
        )
        classification = CnReporter._load_json(
            os.path.join(fixture_dir, "classification.json"), ClassificationReport
        )
        if classification is None:
            classification = CnReporter._load_json(
                os.path.join(cpp_dir, "classification.json"), ClassificationReport
            )

        if conversion is None and integration is None:
            return None

        data: dict = {
            "project_name": project_name,
            "conversion": None,
            "classification": None,
            "integration": None,
        }

        if conversion is not None:
            by_status: dict[str, int] = {}
            funcs: list[dict] = []
            failures: list[dict] = []
            for name, func in conversion.functions.items():
                by_status[func.status.value] = by_status.get(func.status.value, 0) + 1
                test_ok = None
                if func.test_result:
                    test_ok = func.test_result.passed
                funcs.append({
                    "name": name,
                    "status": func.status.value,
                    "attempts": func.attempts,
                    "test_passed": test_ok,
                    "skipped_test": func.skipped_test,
                    "review_approved": func.review_approved,
                })
                if func.status.value == "failed":
                    failures.append({
                        "name": name,
                        "attempts": func.attempts,
                        "compile_errors": (func.compile_errors or "")[:500],
                        "test_error": (
                            (func.test_result.error if func.test_result else "") or ""
                        )[:500],
                        "review_notes": (func.review_notes or "")[:300],
                    })
            data["conversion"] = {
                "total": len(conversion.functions),
                "by_status": by_status,
                "functions": funcs,
                "failures": failures,
            }

        if classification is not None:
            cats = [
                {
                    "name": name,
                    "category": r.category.value,
                    "cpp_target": r.cpp_target or "",
                    "reason": (r.reason or "")[:60],
                }
                for name, r in classification.results.items()
            ]
            data["classification"] = {"total": len(cats), "categories": cats}

        if integration is not None:
            data["integration"] = {
                "build_method": integration.build_method,
                "build_success": integration.build_success,
                "run_success": integration.run_success,
                "output_matches": integration.output_matches,
                "build_error": (integration.build_output or "")[:500]
                if not integration.build_success
                else "",
                "source_files": integration.source_files,
                "skipped_files": integration.skipped_files,
                "run_output": (integration.run_output or "")[:400],
                "expected_output": (integration.expected_output or "")[:400],
            }

        return data

    @staticmethod
    def _build_user_message(data: dict) -> str:
        """把抽取的数据拼成 user 消息（Markdown，紧凑）。"""
        lines = [f"# 项目: {data['project_name']}", ""]

        conv = data.get("conversion")
        if conv:
            lines.append("## 转换概览")
            lines.append(f"- 函数总数: {conv['total']}")
            lines.append(f"- 状态统计: {conv['by_status']}")
            lines.append("")
            lines.append("### 转换状态表（函数名 | 状态 | 修复次数 | 数值测试 | 审查）")
            lines.append("| 函数 | 状态 | 修复次数 | 数值测试 | 审查 |")
            lines.append("|------|------|----------|----------|------|")
            for f in conv["functions"]:
                test = "通过" if f["test_passed"] is True else (
                    "失败" if f["test_passed"] is False else (
                        "跳过" if f["skipped_test"] else "-"
                    )
                )
                review = "通过" if f["review_approved"] else "未过"
                lines.append(
                    f"| {f['name']} | {f['status']} | {f['attempts']} | {test} | {review} |"
                )
            if conv["failures"]:
                lines.append("")
                lines.append("### 失败函数（含错误信息）")
                for fail in conv["failures"]:
                    lines.append(f"#### {fail['name']}（修复次数: {fail['attempts']}）")
                    if fail["compile_errors"]:
                        lines.append("编译/运行错误:")
                        lines.append(f"```\n{fail['compile_errors']}\n```")
                    if fail["test_error"]:
                        lines.append("测试错误:")
                        lines.append(f"```\n{fail['test_error']}\n```")
                    if fail["review_notes"]:
                        lines.append(f"审查意见: {fail['review_notes']}")
                    lines.append("")

        cls = data.get("classification")
        if cls:
            lines.append("## 分类列表（函数名 | 类别 | 理由）")
            for c in cls["categories"]:
                target = f" -> {c['cpp_target']}" if c["cpp_target"] else ""
                lines.append(f"- {c['name']} | {c['category']}{target} | {c['reason']}")
            lines.append("")

        integ = data.get("integration")
        if integ:
            lines.append("## 集成结果")
            lines.append(
                f"- 构建: {integ['build_method']} 成功={integ['build_success']}"
            )
            lines.append(f"- 运行成功: {integ['run_success']}")
            lines.append(f"- 输出匹配: {integ['output_matches']}")
            if integ["skipped_files"]:
                lines.append(f"- 跳过文件: {', '.join(integ['skipped_files'])}")
            if integ["build_error"]:
                lines.append("构建错误:")
                lines.append(f"```\n{integ['build_error']}\n```")
            lines.append("")

        return "\n".join(lines)
