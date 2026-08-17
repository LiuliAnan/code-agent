from enum import Enum

from pydantic import BaseModel, Field


class ActionType(str, Enum):
    """Agent 可以发出的有效动作类型。"""

    READ_FILE = "read_file"
    WRITE_FILE = "write_file"
    EDIT_FILE = "edit_file"
    RUN_SHELL = "run_shell"
    COMPILE = "compile"
    LIST_DIR = "list_dir"
    GREP = "grep"
    PARSE_PROJECT = "parse_project"
    INSTRUMENT_PROJECT = "instrument_project"
    GOLDEN_RUN = "golden_run"
    CLASSIFY_FUNCTIONS = "classify_functions"
    CONVERT_PROJECT = "convert_project"
    INTEGRATE_PROJECT = "integrate_project"
    GENERATE_REPORT = "generate_report"
    FINISH = "finish"


class Action(BaseModel):
    """由 Planner 生成的单个结构化动作。"""

    action: ActionType
    arguments: dict = Field(default_factory=dict)


class Observation(BaseModel):
    """Executor 执行 Action 后返回的结果。"""

    success: bool
    content: str
    metadata: dict = Field(default_factory=dict)


class AgentState(BaseModel):
    """Agent 当前状态的快照（不可变风格）。

    预留字段（暂不实现）：
        workspace: str
        memory: list
        plan: list
        history: list[Observation]
        token_usage: dict
        context: dict
    """

    messages: list = Field(default_factory=list)
    step: int = 0
    max_steps: int = 10
    finished: bool = False      # 是否以 FINISH 正常结束（false 说明撞到 max_steps）
