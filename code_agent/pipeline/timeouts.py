"""流水线各步骤的集中超时配置。

所有可能卡住的调用点（LLM 调用、subprocess 编译/运行、转换循环内的修复
循环）都从这里读取超时值，方便按步骤单独调整。数值刻意偏短 —— 超时
宁可误伤慢调用，也不让管道无限挂起。

调试输出（DEBUG_LOG）默认开启：每个步骤打印开始/结束/耗时，用于定位
"卡住"的环节；关闭时不影响功能。
"""

import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

# ----------------------------------------------------------------------
# 超时值（秒）—— 每个小步骤单独一个
# ----------------------------------------------------------------------

# LLM 调用（生成/修复/审查/分类/规划），网络请求，最易挂起
LLM_CALL_TIMEOUT = 60      # 之前 120s

# 首次生成的单独放宽：大函数（如 main 入口）服务端响应波动大（实测
# 21~105s），60s 必拦。generate 场景单独用更长阈值，repair/review 仍用 60s。
# 2026-08-14 放宽到 180s：main 生成实测 105.3s 贴 120s 上限只剩 15s 余量，
# 服务端波动（52s→105s 翻倍）真实存在，余量不足会硬超时导致 main failed。
# 快的函数不受影响（快的还是快），只有慢的受益；真正的兜底是 converter 里
# 生成失败自动重试一次（见 converter.convert_function）。
LLM_GENERATE_TIMEOUT = 180

# repair 同样放宽：编译失败时 LLM 需要看完整错误 + 大段源码再改，实测
# main 这类大函数的 repair 响应 >60s（60s 必拦，无法靠编译错误自愈）。
# 参考 self-healing-LLM-pipeline：编译反馈必须喂够时间让 LLM 自愈。
LLM_REPAIR_TIMEOUT = 120

# subprocess 调用
COMPILE_TIMEOUT = 30       # C++ 编译（g++/clang++）
RUN_TEST_TIMEOUT = 15      # 运行测试可执行文件
GOLDEN_RUN_TIMEOUT = 30    # 黄金运行（运行插桩后的 Python 项目）
RUN_SHELL_TIMEOUT = 20     # shell 命令执行
CMAKE_CONFIG_TIMEOUT = 30  # cmake 配置
CMAKE_BUILD_TIMEOUT = 60   # cmake 构建
RUN_EXECUTABLE_TIMEOUT = 15  # 运行集成后的可执行文件
RUN_PYTHON_TIMEOUT = 15    # 运行 Python 基准输出

# 转换循环里单次"编译+运行"的总预算（防多次修复累计过久）
STEP_BUDGET = 120          # 单函数转换整体预算（秒）


DEBUG_LOG = True

# 硬超时用的线程池（复用，避免每次新建）
_POOL = ThreadPoolExecutor(max_workers=4)


def call_with_timeout(fn, timeout: int, label: str, *args, **kwargs):
    """在独立线程里执行 ``fn``，强制总时长不超过 ``timeout`` 秒。

    OpenAI SDK 的 timeout 只是"无响应超时"（idle），服务端慢速持续输出时
    一次调用可拖到 100s+。这里用线程 + Future 做真正的总时长硬超时：
    超时即抛 TimeoutError，调用方按失败处理，不再无限等待。

    注意：超时后后台线程仍在运行（Python 无法强杀线程），但其结果被丢弃，
    不影响主流程。
    """
    start = time.monotonic()
    future = _POOL.submit(fn, *args, **kwargs)
    try:
        result = future.result(timeout=timeout)
        elapsed = time.monotonic() - start
        if DEBUG_LOG:
            print(f"[time] {label}: {elapsed:.1f}s", flush=True)
        return result
    except FutureTimeout:
        if DEBUG_LOG:
            print(
                f"[time] {label}: 硬超时（>{timeout}s），放弃等待",
                flush=True,
            )
        raise TimeoutError(f"{label} 超时（>{timeout}秒）")


def log(step: str, start: float, note: str = "") -> None:
    """打印一步的耗时（调试用）。``start`` 是 time.monotonic() 起点。"""
    if not DEBUG_LOG:
        return
    elapsed = time.monotonic() - start
    msg = f"[time] {step}: {elapsed:.1f}s"
    if note:
        msg += f" ({note})"
    print(msg, flush=True)
