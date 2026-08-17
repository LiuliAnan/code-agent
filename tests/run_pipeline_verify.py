"""验证脚本：直接驱动解析->分类->黄金运行->转换->集成（绕开 LLM Planner）。

对应修复验证步骤（docs/pipeline-defects.md）：
    期望 fib FAILED（非假通过）；Foo.bar/Foo.baz 成功；其余函数无回归；
    集成 output_matches = True。
"""

import json
import os
import shutil
import sys

# 项目根加入 sys.path：允许从任意目录运行（否则依赖"在项目根运行"
# 的隐式假设，从 tests/ 等子目录会 ModuleNotFoundError: code_agent）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv

load_dotenv()

from code_agent.agent import tokens as token_usage
from code_agent.pipeline.classifier import classify_functions
from code_agent.pipeline.converter import Converter
from code_agent.pipeline.golden_run import run_golden
from code_agent.pipeline.instrumenter import instrument_project
from code_agent.pipeline.integrator import Integrator
from code_agent.pipeline.parser import parse_project

FIXTURE = os.path.join("tests", "test_fixture")
OUT = os.path.join("tests", "test_fixture_cpp")
ENTRY = "main"


def main() -> None:
    # 无论从哪个目录运行，先切到项目根。Windows 上 rmtree 要求目标目录
    # 不被任何进程的 cwd 占用，若从 tests/test_fixture_cpp/ 下运行会被
    # 当作占用而 WinError 32（"另一个程序正在使用此文件"）。
    os.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    print("== 1/5 解析项目 ==")
    graph = parse_project(FIXTURE, ENTRY)
    print(f"  {len(graph.functions)} 个函数")

    print("== 2/5 插桩 + 黄金运行 ==")
    instrumented = instrument_project(FIXTURE)
    if not instrumented:
        raise SystemExit("插桩失败：未找到 Python 文件")
    inst_folder = os.path.dirname(next(iter(instrumented.values())))
    trace_log = run_golden(inst_folder, "main.py")
    print(f"  追踪 {len(trace_log.traces)} 个函数")

    print("== 3/5 分类（LLM，吃 golden trace）==")
    # 对齐 ConvertProjectTool：分类在 golden 之后，trace 类型信息提升分类质量
    report = classify_functions(graph, trace_log)
    with open(os.path.join(FIXTURE, "classification.json"), "w", encoding="utf-8") as f:
        json.dump(report.model_dump(), f, indent=2, ensure_ascii=False)
    print(report.summary())

    print("== 4/5 转换 ==")
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    converter = Converter()
    conv = converter.convert_project(graph, report, trace_log, OUT)
    with open(os.path.join(OUT, "conversion_report.json"), "w", encoding="utf-8") as f:
        json.dump(conv.model_dump(), f, indent=2, ensure_ascii=False)
    print(conv.summary())

    print("== 5/5 集成 ==")
    integrator = Integrator()
    result = integrator.integrate(OUT, FIXTURE, ENTRY)
    print(f"  构建: {result.build_success} ({result.build_method})")
    print(f"  运行: {result.run_success}")
    print(f"  输出匹配: {result.output_matches}")
    print(f"  编译文件: {result.source_files}")
    print(f"  跳过文件: {result.skipped_files}")
    with open(os.path.join(OUT, "integration_result.json"), "w", encoding="utf-8") as f:
        json.dump(result.model_dump(), f, indent=2, ensure_ascii=False)

    print(f"\n{token_usage.summary()}")


if __name__ == "__main__":
    main()
