"""Code Agent 交互式入口 —— 可连续执行多个任务，记忆保留。"""

import json

from dotenv import load_dotenv

from code_agent.agent import Compressor, Executor, Planner, Runtime
from code_agent.agent import tokens as token_usage
from code_agent.tools import (
    ClassifyFunctionsTool,
    CompileTool,
    ConvertProjectTool,
    EditFileTool,
    FinishTool,
    GenerateReportTool,
    GoldenRunTool,
    GrepTool,
    InstrumentProjectTool,
    IntegrateProjectTool,
    ListDirTool,
    ParseProjectTool,
    ReadFileTool,
    RunShellTool,
    WriteFileTool,
)

load_dotenv()


def print_result(state):
    """打印执行结果摘要 + Token 消耗汇总。"""
    if state.finished:
        print(f"  ✅ 完成 ({state.step} 步)")
    else:
        print(f"  ⚠️ 未完成（已达最大步数 {state.max_steps}，未收到 finish）")
    # 提取最终答案
    for msg in reversed(state.messages):
        try:
            data = json.loads(msg["content"])
            if isinstance(data, dict) and data.get("success"):
                print(f"  {data['content']}")
                break
        except Exception:
            continue
    print(f"  {token_usage.summary()}")


def main() -> None:
    planner = Planner()
    executor = Executor()
    executor.register(ReadFileTool())
    executor.register(WriteFileTool())
    executor.register(EditFileTool())
    executor.register(RunShellTool())
    executor.register(CompileTool())
    executor.register(ListDirTool())
    executor.register(GrepTool())
    executor.register(ParseProjectTool())
    executor.register(InstrumentProjectTool())
    executor.register(GoldenRunTool())
    executor.register(ClassifyFunctionsTool())
    executor.register(ConvertProjectTool())
    executor.register(IntegrateProjectTool())
    executor.register(GenerateReportTool())
    executor.register(FinishTool())

    compressor = Compressor(api_key=planner._api_key)
    runtime = Runtime(planner=planner, executor=executor, compressor=compressor)

    print("Code Agent — 输入 exit 退出")

    while True:
        try:
            task = input("\n>>> ").strip()
        except (EOFError, KeyboardInterrupt):
            break

        if not task:
            continue
        if task.lower() in ("exit", "quit", "q"):
            break

        try:
            token_usage.reset()  # 新任务，清空上次的 token 统计
            runtime.run(task)
            print_result(runtime.state)
        except Exception as e:
            print(f"  出错: {e}")


if __name__ == "__main__":
    main()