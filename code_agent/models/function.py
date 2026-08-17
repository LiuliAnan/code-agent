from pydantic import BaseModel, Field


class FuncSymbol(BaseModel):
    """一个 Python 函数的符号信息。

    由 AST 解析器提取，后续阶段用于分类、转换、测试。
    """

    name: str                           # 函数名（方法用 ClassName.method 格式）
    file: str                           # 所在文件路径
    line: int                           # 行号
    params: list[str] = Field(default_factory=list)   # 参数名列表
    source: str = ""                    # 函数源代码
    calls: list[str] = Field(default_factory=list)    # 该函数调用了哪些函数
    called_by: list[str] = Field(default_factory=list)  # 哪些函数调用了它