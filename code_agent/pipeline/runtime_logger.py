"""运行时日志器 -- 插桩代码运行时调用，捕获函数输入输出的类型和值。

用法（由插桩器自动注入）：
    from code_agent.pipeline.runtime_logger import log_input, log_output, dump

    @_instrument
    def add(a, b):
        return a + b

运行后调用 dump() 将捕获的数据写入 JSON 文件。
"""

import json
from typing import Any

# 全局存储：func_name -> [调用记录, ...]
_traces: dict[str, list[dict]] = {}


def log_input(func_name: str, args: dict) -> dict:
    """记录函数入口的参数类型和值，返回本次调用的记录对象。

    记录对象由 log_output 直接配对写入 —— 递归函数每层调用持有独立的
    记录，不会像旧的 ``[-1]`` 方案那样把多层调用的输入输出错位。
    """
    serialized_inputs = {}
    for name, value in args.items():
        serialized_inputs[name] = _serialize(value)

    call: dict = {"inputs": serialized_inputs}
    if func_name not in _traces:
        _traces[func_name] = []
    _traces[func_name].append(call)
    return call


def log_output(call: dict, result: Any, error: str | None = None) -> None:
    """把返回值写入对应调用记录（由 log_input 返回）。"""
    call["output"] = _serialize(result) if result is not None else None
    call["error"] = error


def dump(filepath: str) -> None:
    """把捕获的数据写入 JSON 文件。"""
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(_traces, f, indent=2, ensure_ascii=False)


def reset() -> None:
    """清空所有捕获的数据。"""
    _traces.clear()


def get_traces() -> dict[str, list[dict]]:
    """返回当前捕获的数据（用于内存中检查）。"""
    return _traces


def _serialize(value: Any) -> dict:
    """将值序列化为 {type, value} 格式，处理不可 JSON 序列化的值。

    注意：成功 JSON 序列化后存的是**深拷贝快照**，而非原对象引用。
    否则函数体内原地修改容器（如 board[row][col] = 1）会在 dump()
    之前污染 trace —— 记录到的是修改后的状态，而非调用时刻的状态。
    """
    type_name = type(value).__name__
    try:
        # 先验证可序列化，再取一份快照（json round-trip 与 dump 时形态一致）
        snapshot = json.loads(json.dumps(value))
        return {"type": type_name, "value": snapshot}
    except (TypeError, ValueError):
        # 不可序列化的值用 repr 代替
        return {"type": type_name, "value": repr(value)}


# 装饰器：插桩器注入到每个函数上
def _instrument(func):
    """装饰器，捕获函数的输入输出类型和值。"""
    import functools
    import inspect

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        func_name = func.__qualname__
        try:
            sig = inspect.signature(func)
            bound = sig.bind(*args, **kwargs)
            bound.apply_defaults()
            call = log_input(func_name, dict(bound.arguments))
        except (ValueError, TypeError):
            call = log_input(func_name, {"args": list(args)})

        try:
            result = func(*args, **kwargs)
            log_output(call, result)
            return result
        except Exception as exc:
            log_output(call, None, error=str(exc))
            raise

    return wrapper