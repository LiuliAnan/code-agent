"""阶段 3：黄金运行（确定性，无 LLM）。

运行插桩后的 Python 项目，收集所有函数的输入输出类型和值，
生成 TraceLog 用于后续的 C++ 类型声明和单元测试。

流程：
    插桩项目 ──运行──► runtime_logger 捕获 ──dump──► traces.json ──解析──► TraceLog
"""

import json
import os
import subprocess
import sys
import tempfile
import time

from code_agent.models.trace import ArgTrace, FuncCallTrace, TraceLog
from code_agent.pipeline.timeouts import GOLDEN_RUN_TIMEOUT, log

# wrapper 脚本模板
_WRAPPER_TEMPLATE = """\
import sys
import os

# 添加路径：插桩项目 + 项目根目录（让 runtime_logger 可导入）
sys.path.insert(0, {instrumented_folder!r})
sys.path.insert(0, {project_root!r})

from code_agent.pipeline.runtime_logger import dump, reset
reset()

# 以 __main__ 方式运行入口文件，触发 if __name__ == "__main__" 守卫
import runpy
runpy.run_path({entry_point!r}, run_name="__main__")

# 导出捕获的数据
dump({output_file!r})
"""


def run_golden(
    instrumented_folder: str, entry_point: str = "main.py"
) -> TraceLog:
    """运行插桩项目，返回捕获的 TraceLog。

    参数:
        instrumented_folder: 插桩后的项目目录
        entry_point: 入口文件名（如 "main.py"）

    返回:
        TraceLog 包含所有函数调用的类型和值

    异常:
        RuntimeError: 如果运行失败或无法读取 traces
    """
    instrumented_folder = os.path.abspath(instrumented_folder)
    entry_path = os.path.join(instrumented_folder, entry_point)

    if not os.path.exists(entry_path):
        raise RuntimeError(f"入口文件不存在: {entry_path}")

    # 项目根目录（code_agent 所在的位置）
    project_root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))

    # 临时文件唯一化：固定文件名在并发/残留场景下会互相踩掉，
    # 且解析失败时清理代码不执行会残留垃圾。mkstemp 保证唯一，
    # finally 保证任何路径都清理。
    out_fd, output_file = tempfile.mkstemp(prefix="golden_run_traces_", suffix=".json")
    os.close(out_fd)  # 释放句柄；wrapper 运行时会重建该文件
    wrap_fd, wrapper_path = tempfile.mkstemp(prefix="golden_run_wrapper_", suffix=".py")
    os.close(wrap_fd)

    try:
        # 生成 wrapper 脚本
        wrapper_code = _WRAPPER_TEMPLATE.format(
            instrumented_folder=instrumented_folder,
            project_root=project_root,
            entry_point=entry_path,
            output_file=output_file,
        )

        with open(wrapper_path, "w", encoding="utf-8") as f:
            f.write(wrapper_code)

        # 运行 wrapper
        start = time.monotonic()
        try:
            result = subprocess.run(
                [sys.executable, wrapper_path],
                capture_output=True,
                text=True,
                timeout=GOLDEN_RUN_TIMEOUT,
            )
        except subprocess.TimeoutExpired:
            log("golden_run", start, f"超时（{GOLDEN_RUN_TIMEOUT}s）")
            raise RuntimeError(f"黄金运行超时（{GOLDEN_RUN_TIMEOUT}秒）")
        except OSError as exc:
            log("golden_run", start, f"失败: {exc}")
            raise RuntimeError(f"运行失败: {exc}")
        log("golden_run", start)

        if result.returncode != 0:
            error_msg = result.stderr[:500] if result.stderr else "未知错误"
            raise RuntimeError(f"插桩代码运行失败:\n{error_msg}")

        # 读取 traces
        if not os.path.exists(output_file):
            raise RuntimeError("运行完成但未生成 traces 文件")

        with open(output_file, encoding="utf-8") as f:
            raw_traces = json.load(f)

        # 解析成 TraceLog
        return _parse_traces(raw_traces)
    finally:
        for path in (output_file, wrapper_path):
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass  # 清理失败不掩盖主流程结果


def _parse_traces(raw: dict) -> TraceLog:
    """将原始 JSON 字典解析成 TraceLog 对象。"""
    traces: dict[str, list[FuncCallTrace]] = {}

    for func_name, calls in raw.items():
        trace_list = []
        for call in calls:
            # 解析输入
            inputs = {}
            for arg_name, arg_data in call.get("inputs", {}).items():
                inputs[arg_name] = ArgTrace(
                    type=arg_data.get("type", "unknown"),
                    value=arg_data.get("value"),
                )

            # 解析输出
            output = None
            output_data = call.get("output")
            if output_data:
                output = ArgTrace(
                    type=output_data.get("type", "unknown"),
                    value=output_data.get("value"),
                )

            trace_list.append(FuncCallTrace(
                inputs=inputs,
                output=output,
                error=call.get("error"),
            ))

        traces[func_name] = trace_list

    return TraceLog(traces=traces)