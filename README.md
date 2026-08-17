# Code Agent

一个轻量级的代码智能体，自动规划并执行任务，内置 **Python → C++ 转换流水线**。

## 原理

```
用户输入 → Planner(调DeepSeek) → Action → Executor(调工具) → Observation
                ↑                                              │
                └────────────────── 循环直到完成 ────────────────┘
```

## 快速开始

```bash
pip install -r requirements.txt
```

在 `.env` 中配置 DeepSeek API Key：

```
DEEPSEEK_API_KEY=sk-xxx
```

启动：

```bash
python main.py
```

示例：

```
Code Agent — 输入 exit 退出

>>> 创建一个 hello.py 打印 hello world
  ✅ 完成 (3 步)
  ⚡ Token: 1,234 (输入 1,000 + 输出 234) 共 5 次调用

>>> 把 my_project 转成 C++
  ✅ 完成 (12 步)
  ⚡ Token: 45,678 (输入 38,000 + 输出 7,678) 共 28 次调用
```

## Python → C++ 转换流水线

将 Python 项目自动转换为 C++17，共 7 个阶段：

| 阶段 | 工具 | 说明 |
|------|------|------|
| 1. 解析 | `parse_project` | AST 提取函数和调用图 |
| 2. 插桩 | `instrument_project` | 注入运行时追踪代码 |
| 3. 黄金运行 | `golden_run` | 捕获输入输出类型和值 |
| 4. 分类 | `classify_functions` | LLM 分 4 类转换策略 |
| 5. 转换 | `convert_project` | 逐函数 生成→编译→测试→修复 |
| 6. 集成 | `integrate_project` | CMake + 构建 + 输出比对 |
| 7. 报告 | `generate_report` | 生成 Markdown 转换报告 |

函数分类策略：
- `cpp_library` — 映射 C++ 开源库（如 OpenCV）
- `cpp_builtin` — 映射 C++ 标准库（如 `std::max`）
- `llm_generated` — LLM 逐行翻译
- `stub` — 生成占位函数（不可翻译或不需要）

## 工具列表（15 个）

```
文件操作:  read_file, write_file, edit_file
系统操作:  run_shell, compile, list_dir, grep
流水线:    parse_project, instrument_project, golden_run,
           classify_functions, convert_project, integrate_project,
           generate_report
控制:      finish
```

## 结构

```
code_agent/
├── agent/              # Agent 核心
│   ├── models.py       # 数据模型 + ActionType
│   ├── planner.py      # 规划器（调 DeepSeek）
│   ├── executor.py     # 执行器（Registry 分发）
│   ├── runtime.py      # 自动循环（多任务记忆保留）
│   ├── compressor.py   # 上下文压缩（LangChain）
│   ├── prompt.py       # Planner 系统提示词
│   └── tokens.py       # Token 用量统计（每次任务后打印）
├── tools/              # 15 个工具实现
├── pipeline/           # 转换流水线（7 阶段）
│   ├── parser.py       # 阶段1: AST 解析
│   ├── instrumenter.py # 阶段2: 代码插桩
│   ├── golden_run.py   # 阶段3: 黄金运行
│   ├── classifier.py   # 阶段4: 函数分类（LLM）
│   ├── code_generator.py  # 阶段5: LLM 代码生成
│   ├── cpp_tester.py   # 阶段5: 编译测试
│   ├── converter.py    # 阶段5: 转换编排
│   ├── integrator.py   # 阶段6: 集成
│   └── reporter.py     # 阶段7: 报告
├── models/             # 数据模型
│   ├── function.py     # FuncSymbol
│   ├── project.py      # ProjectGraph
│   ├── trace.py        # TraceLog
│   ├── classification.py  # 分类模型
│   ├── conversion.py   # 转换模型
│   └── integration.py  # 集成模型
└── main.py             # 交互式入口
```

## 依赖

- `openai` — 调用 DeepSeek API
- `pydantic` — 数据校验
- `python-dotenv` — 加载 `.env`
- `langchain-openai` — 上下文压缩（仅压缩步骤使用）

## 注意

- 需要 `g++`（或 `clang++`）编译 C++ 代码
- 阶段 5-6 需要安装相应的 C++ 库（如 OpenCV），否则映射到库的函数会转换失败
