# Code Agent

一个轻量级的代码智能体，自动规划并执行任务。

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

## 示例

```
Code Agent — 输入 exit 退出

>>> 创建一个 hello.py 打印 hello world
  ✅ 完成 (3 步)
  任务完成。

>>> 运行 python hello.py
  ✅ 完成 (2 步)
  任务完成。

>>> exit
```

## 结构

```
code_agent/
├── agent/              # 核心
│   ├── models.py       # 数据模型
│   ├── planner.py      # 规划器（调 DeepSeek）
│   ├── executor.py     # 执行器（分发任务）
│   ├── runtime.py      # 自动循环
│   └── compressor.py   # 上下文压缩（LangChain）
├── tools/              # 工具
│   ├── base.py         # 抽象基类
│   ├── read_file.py
│   ├── write_file.py
│   ├── run_shell.py
│   └── finish.py
├── main.py             # 入口
└── requirements.txt
```

## 依赖

- `openai` — 调用 DeepSeek API
- `pydantic` — 数据校验
- `python-dotenv` — 加载 `.env`
- `langchain-openai` — 上下文压缩（仅压缩步骤使用）