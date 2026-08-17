import json
import os

from code_agent.agent.models import Observation
from code_agent.pipeline.classifier import classify_functions
from code_agent.pipeline.parser import parse_project
from code_agent.tools.base import Tool


class ClassifyFunctionsTool(Tool):
    """用 LLM 分类项目中的所有函数，决定 C++ 转换策略。

    基于代理的工具：解析项目获取函数源码，调用 DeepSeek 分类到 4 个类别
    （C++ 开源库 / 内置函数 / LLM 生成 / 占位函数），并把结果持久化到
    classification.json 供后续转换阶段使用。
    """

    name = "classify_functions"

    def execute(self, arguments: dict) -> Observation:
        path = arguments.get("path", "")
        entry_point = arguments.get("entry_point", "main")

        if not path:
            return Observation(
                success=False,
                content="缺少必需参数: 'path'",
            )

        try:
            # 解析项目获取函数源码和调用关系
            graph = parse_project(path, entry_point)
            if not graph.functions:
                return Observation(
                    success=False,
                    content=f"未找到任何函数: {path}",
                )

            # 调用 LLM 分类
            report = classify_functions(graph)
        except Exception as exc:
            return Observation(
                success=False,
                content=f"分类失败: {exc}",
            )

        # 持久化分类结果到 JSON 文件，供阶段 5（转换）使用
        output_path = os.path.join(path, "classification.json")
        try:
            with open(output_path, "w", encoding="utf-8") as f:
                json.dump(
                    report.model_dump(),
                    f,
                    indent=2,
                    ensure_ascii=False,
                )
        except OSError:
            output_path = ""  # 写入失败不影响返回摘要

        return Observation(
            success=True,
            content=report.summary(),
            metadata={
                "function_count": len(report.results),
                "output_path": output_path,
            },
        )
