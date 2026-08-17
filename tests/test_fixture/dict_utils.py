# 来源: py2many tests/cases/dict.py
# 情况: 字典操作（in / keys / values / 下标访问）


def implicit_keys():
    CODES = {"KEY": 1}
    return "KEY" in CODES


def explicit_keys():
    CODES = {"KEY": 1}
    return "KEY" in CODES.keys()


def dict_values():
    CODES = {"KEY": 1}
    return 1 in CODES.values()


def return_dict_index_str(key: str):
    CODES = {"KEY": 1}
    return CODES[key]


def return_dict_index_int(key: int):
    CODES = {1: "one"}
    return CODES[key]
