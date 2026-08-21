# Code Agent

一个轻量级代码智能体，自动规划并执行任务；内置一套 **Python → C++17 自动转换流水线**，
用 LLM 逐函数翻译 + 运行时追踪作为唯一事实来源，边转换边验证，最终产出可直接
`g++`/`cmake` 构建并跑出与 Python 相同输出的 C++ 项目。

当前 LLM 后端：**DeepSeek 官方 API**（`https://api.deepseek.com`，模型 `deepseek-v4-flash`）。

---

## 一、架构总览

四层结构，数据单向流动：

```
┌─────────────────────────────────────────────────────────────┐
│  Agent 层（交互式循环）                                        │
│    main.py → Runtime 循环 → Planner(LLM 决策) → Executor(工具)  │
│    上下文超长时由 Compressor 压缩，Token 用量实时统计             │
└──────────────────────────┬──────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  Pipeline 层（Python → C++ 转换，7 个阶段）                    │
│    解析 → 插桩 → 黄金运行 → 分类 → 转换 → 集成 → 报告            │
│    （前 3 阶段 + 集成 + 报告确定性无 LLM；分类/转换阶段吃 LLM）    │
└──────────────────────────┬──────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  Models 层（pydantic 数据模型，阶段间持久化 JSON）              │
│    ProjectGraph / TraceLog / ClassificationReport /           │
│    ConversionReport / IntegrationResult                       │
└──────────────────────────┬──────────────────────────────────┘
                           ▼
┌─────────────────────────────────────────────────────────────┐
│  Tools 层（15 个工具，Executor 可调用）                        │
│    文件/系统操作 + 流水线各阶段的薄封装 + 控制                   │
└─────────────────────────────────────────────────────────────┘
```

交互式 Agent 循环：

```
用户输入 → Planner(调 DeepSeek) → Action → Executor(调工具) → Observation
                ↑                                              │
                └──────────────── 循环直到完成 ──────────────────┘
```

「转换 Python 项目」只是其中一个工具（`convert_project`）触发的子任务——整个流水线
也可被独立驱动（见 `测试/驱动脚本/run_*_pipeline.py`），不依赖 Agent 循环。

---

## 二、Python → C++ 转换流水线（7 阶段）

| 阶段 | pipeline 模块 | 工具封装 | 确定性 | 说明 |
|------|---------------|----------|--------|------|
| 1. 解析 | `parser.py` | `parse_project` | ✅ 无 LLM | AST 提取函数签名 + 调用图（`ProjectGraph`） |
| 2. 插桩 | `instrumenter.py` | `instrument_project` | ✅ 无 LLM | 用 AST 给函数注入 `@_instrument` 装饰器，不改函数体 |
| 3. 黄金运行 | `golden_run.py` | `golden_run` | ✅ 无 LLM | 运行插桩项目，`runtime_logger` 捕获每次调用的输入输出**类型和值**（`TraceLog`） |
| 4. 分类 | `classifier.py` | `classify_functions` | 🔸 LLM | 每个函数分到 4 类转换策略之一 |
| 5. 转换 | `converter.py` 等 | `convert_project` | 🔸 LLM | 逐函数 生成→编译→数值测试→审查→修复（见下） |
| 6. 集成 | `integrator.py` | `integrate_project` | ✅ 无 LLM | 收集 `.cpp` → CMake（或回退 g++）→ 构建 → 运行 → stdout 比对 |
| 7. 报告 | `reporter.py` | `generate_report` | ✅ 无 LLM | 读各阶段 JSON，生成 Markdown 转换报告 |

### 函数分类策略（阶段 4）

- `cpp_library` — 映射 C++ 开源库（如 OpenCV、Eigen）
- `cpp_builtin` — 映射 C++ 标准库（如 `std::max`、`std::sort`）
- `llm_generated` — LLM 逐行翻译（默认路径）
- `stub` — 生成占位函数（不可翻译或不需要）

### 逐函数转换循环（阶段 5）

```
生成(LLM, 注入依赖函数真实返回类型)
  → 编译(g++/clang++)
  → 数值测试(用 golden-run 采样出的断言，测试期望值钉死不可改写)
  → 审查(LLM reviewer)
  → 失败则修复(LLM repair，最多 N 次)，编译/测试错误是真实代码问题、服务波动单独重试
  → 状态: reviewed / failed
```

**核心转换单元**：函数（`_convert_function`）、类（`_convert_class`，整类聚合翻译，
方法间通过 `this->` 互调）、内置映射（`cpp_builtin`）。转换期间从 AST 调用图落盘
每个函数调用了项目内哪些函数（`CppFunction.calls`），供集成阶段做依赖检查。

### 阶段间数据流

```
ProjectGraph ──► 插桩 ──► TraceLog ──► 分类报告 ──► ConversionReport
      ▲              │                                      │
      └── 转换阶段从 trace 采样测试断言，从调用图落盘依赖 ─────┘
                                                    ▼
                                          IntegrationResult（构建/运行/输出匹配）
```

---

## 三、关键设计

### 1. 测试预言 = golden-run 追踪（消除 test oracle paradox）

LLM 生成的单元测试不可信——让同一个 LLM 写实现又写测试，修复时它会**把期望值改成
和错误实现自洽**，形成"循环验证"。学术上称 **test oracle paradox**（实测 `fib` 被
转成状态机生成器，测试却被重写为匹配生成器序列而"通过"）。

`test_builder.py` 的解法：

- 测试断言**期望值全部来自黄金运行的运行时追踪**，由确定性代码生成，不经过 LLM；
- repair 循环**无权改写测试**（`test_source` 一旦生成即钉死）；
- 支持类型之外的用例**保守跳过数值测试**——宁可少测，不造假通过
  （对应 VIBEPASS 结论：坏测试比没测试更糟）。

### 2. 类型守卫三层防护（main 入口依赖类型缺失）

入口驱动函数（返回 `None`、无输出追踪）生成时没有自身类型信息，LLM 只能靠函数名猜，
而误导性函数名（如 `implicit_keys` 实际返回 `bool`）会让 LLM 把它当容器 `range-for`
迭代，编译直接失败。修复分三层：

1. **依赖函数真实返回类型注入**（决定性修复）：生成入口函数时，把 golden-run trace
   里依赖函数的返回类型附给 LLM，不再靠猜；
2. **确定性类型守卫**（`converter._apply_type_guard`）：generate 后 + convert 末尾各
   应用一次，把 LLM 对返回标量的两种错误迭代形式（`print_container(dep())` /
   `for(auto& k : dep())`）改写为直接输出，bool 用 `? "True" : "False"` 对齐 Python；
3. **集成输出归一化兜底**：list 归一化（C++ 空格分隔 `[a, b, c]`） + bool 归一化
   （`True/False → 1/0`），无论 LLM 换什么打印形式都能正确比对。

### 3. 类方法整类聚合转换

类方法逐条隔离转换会丢失类上下文（`this->baz()` 无法解析），且调用点 `f.bar()` 解析
成 `bar` 而非 `Foo.bar`，依赖列表为空 → LLM 只能自造实现。当前做法：

- 整个类作为一个单元转换（对齐 py2many），方法间 `this->` 互调；
- 调用解析到 `Foo.bar` 全名（方法归属类）；
- 类方法单元测试支持**带构造实参的实例化**（从 trace 的 `repr` 解析，见难点 5-B）。

### 4. 入口约定

`ENTRY`（入口函数名）必须是 `main`，转换产物才有 C++ `main()` 入口；否则 g++ 链接报
`undefined reference to WinMain`，集成必然失败（多文件夹具实测踩过：入口函数名
`run_demo` → 链接失败；改名 `main` → 全绿）。

### 5. 服务波动与确定性分离

- **确定性阶段永不调用 LLM**（解析/插桩/黄金运行/测试生成/集成/报告）；
- **服务波动**（超时 / 空响应 / JSONDecodeError）在 `code_generator` 内部有界重试
  2 次，`converter` 用宽 `except` 兜底转 `FAILED`，**任何单点波动不崩溃整条流水线**；
- **编译/测试失败是真实代码问题**，不混入服务重试，走正常 repair 循环。

---

## 四、难点解决（踩过的坑 → 方案 → 验证）

> 详细过程见 [文档/](文档/) 三份文档：`pipeline-defects.md`、`main-entry-generation.md`、
> `test-fixture-results.md`。

### 难点 1：test oracle paradox —— 测试被 LLM 重写自洽，假通过

| | |
|---|---|
| **现象** | `fib` 被转成"状态机生成器"（忽略参数，`static` 返回递增序列），但测试全部通过；集成时 `fib(5)` 得 1（应为 8） |
| **根因** | 测试和实现由同一 LLM 生成，repair 时把期望值改写成了与错误实现自洽的值 |
| **方案** | 测试期望值钉死为 golden-run oracle，repair 无权改写（见关键设计 1） |
| **验证** | 后续所有夹具测试的数值断言均与 Python 真实输出一致，无假通过 |

### 难点 2：main 入口函数靠函数名猜类型，生成错误语义

| | |
|---|---|
| **现象** | `main.cpp` 用 `print_vector(implicit_keys())` 迭代一个实际返回 `bool` 的函数，编译失败 |
| **根因** | 入口函数无输出追踪 → 无类型信息 → 函数名 `implicit_keys` 有误导性 |
| **方案** | 三层防护：依赖返回类型注入 + 确定性类型守卫 + 集成归一化（见关键设计 2） |
| **验证** | test_fixture 完整管道 **12/12 reviewed，集成构建/运行/输出匹配全 True** |

### 难点 3：类方法转换失败

| | |
|---|---|
| **现象** | `Foo.bar`/`Foo.baz` 各修 3 次仍失败，main.cpp 内联了 LLM 猜的 `struct Foo { int bar(){return 42;} }`（真实值 10） |
| **根因** | 方法按"方法"隔离转换丢类上下文；调用点解析不到 `Foo.bar` 全名 |
| **方案** | 类整类聚合翻译 + 方法调用解析到全名（见关键设计 3） |
| **验证** | py2many 夹具 `Rectangle.is_square`、购物车 `Cart` 类均一次通过 |

### 难点 4：bool / 容器输出格式差异

| | |
|---|---|
| **现象** | C++ `cout << true` 打印 `1`，Python `print(True)` 打印 `True`，输出比对判不匹配 |
| **方案** | 集成 `_compare_output` 归一化：bool `True/False → 1/0`；list 空格序列 → `[a, b, c]` |
| **验证** | 逻辑正确的函数不再因格式误判失败 |

### 难点 5：真实项目夹具暴露的 4 个流水线缺陷（2026-08-18 修复）

| # | 缺陷 | 暴露来源 | 方案 |
|---|------|----------|------|
| A | 非确定性函数被冻结成固定断言（同输入多输出 → 互斥断言必败） | GA 随机数项目 | `sample_test_cases` 检测同输入→多输出 → 保守跳过数值测试 |
| B | 无默认构造类（dataclass 必填字段）的类方法测试桩预置 `Foo obj;` 必败 | py2many `Rectangle` | `_parse_self_args` 从 trace 的 `self` repr 解析构造实参，每 case 独立实例化 `obj{idx}(args)` |
| C | LLM 服务波动直接 FAILED / 空响应崩溃整条流水线 | GA + py2many | `_call_code_with_retry`（超时/空响应/JSONDecodeError 有界重试 2 次）；converter 宽 except 兜底转 FAILED |
| D | 集成收集不做依赖检查 → 引用失败文件的 `show.cpp` 造成 undefined reference | py2many | `CppFunction.calls` 落盘 + `_collect_source_files` 文件粒度闭包依赖检查，调用被跳过文件 → 移入 skipped 并记录原因 |

验证：3 个定向单测（`test_nondet.py` / `test_class_prelude.py` / `test_integrator_deps.py`）
全部通过；py2many 夹具端到端重跑，缺陷 B/C/D 均实证修复。

### 难点 6：LLM 服务波动（180s 硬超时）

`main` 生成 prompt 重（依赖多）时，服务端响应偶发 >180s。已通过重试 + 兜底保证不崩溃
（见难点 5-C），并实测切换 DeepSeek 官方 API 后 `main` 51~57s 一次生成成功，超时未复现。

### 难点 7：依赖信息缺失导致 LLM 猜错（2026-08-21 重跑全量测试暴露）

端到端重跑 sudoku / py2many 时发现三个「依赖信息缺失 → LLM 靠猜」缺陷：

| # | 现象 | 根因 | 方案 | 验证 |
|---|------|------|------|------|
| 7 | py2many `show` 引用 `r2.height`，类字段实际是 `height_`（且被 LLM 放进 `private:`） | 类方法声明从未注册进 `converted_decls`（`_extract_declaration` 用 `name in line` 匹配，带点名 `Rectangle.is_square` 匹配不上裸声明 `is_square`）；依赖方只拿到函数签名、不知道类字段 | `_build_dep_signatures`：方法依赖先注入父类整类声明再注入方法声明；类生成/修复 prompt 强制字段公有、命名对齐 Python 属性 | 单测 `test_class_decl_injection.py`；py2many 13/13 + 集成全 True |
| 8 | sudoku main.cpp 把 `solve_sudoku` 又完整实现一遍（已 include 头文件）→ `multiple definition` 链接错误 | LLM 忽略"依赖已定义在别处"的提示，自行重定义（转换阶段单测全过，集成才暴露） | 生成 prompt 显式禁止重定义列出的依赖（否则 multiple definition） | 重跑 sudoku 4/4 + 集成全 True |
| 9 | py2many main.cpp 注释 `// rect_show() omitted (not a listed dependency)` 漏调 show → 集成输出缺 `1\n2` | `from rect import show as rect_show` 的别名未解析：AST 记裸名 `rect_show`，与函数定义名 `show` 对不上，依赖边丢失 | parser 收集 `import`/`from ... import` 别名映射，`ast.Name` 调用先解析别名 | 单测 `test_parser_alias.py`；py2many main 已调用 show() |

---

## 五、测试与验证

### 单元测试（无 LLM，秒级）

```bash
python 测试/单元测试/test_nondet.py            # 缺陷 A：非确定性检测
python 测试/单元测试/test_class_prelude.py     # 缺陷 B：无默认构造类实例化
python 测试/单元测试/test_integrator_deps.py   # 缺陷 D：集成依赖闭包检查
```

### 端到端夹具（调 LLM，分钟级）

| 夹具 | 规模 | 结果 | 覆盖点 |
|------|------|------|--------|
| `内置基线`（内置 7 文件/12 函数） | 12 函数 | **12/12 reviewed + 集成全 True** | 基础基线、类型守卫、入口 |
| `数独`（真实项目，2 文件） | 4 函数 | **4/4 reviewed + 集成全 True** | 真实项目、回溯数独 |
| `py2many示例`（py2many 示例，6 文件） | 13 函数 | **13/13 reviewed + 集成全 True** | 多文件、类、dict、import 别名 |
| `遗传算法`（真实 GA 项目，2 文件） | 11 函数 | 6/11（暴露缺陷 A） | 随机数、非确定性 |
| `购物车`（购物车，3 文件） | 7 函数 | **7/7 reviewed + 集成全 True** | 多文件跨文件调用链、类单元、tuple+float |

> GA 的 6/11 是**预期失败**：该夹具是真实随机数项目（`np.random`），非确定性函数
> 无法用固定断言验证（缺陷 A 检测后保守跳过），用于暴露而非回归。

驱动脚本统一五阶段（`free`/`llm`/`integrate`/`report`/`all`），产物落
`测试/转换产物/*_cpp/`（已被 `*_cpp/` gitignore 忽略）：

```bash
python 测试/驱动脚本/run_pipeline_verify.py all   # 内置夹具（12/12 基线）
python 测试/驱动脚本/run_cart_pipeline.py all     # 多文件夹具（购物车）
python 测试/驱动脚本/run_sudoku_pipeline.py all   # sudoku
python 测试/驱动脚本/run_py2many_pipeline.py all  # py2many
python 测试/驱动脚本/run_ga_pipeline.py all       # GA
```

`report` 阶段只读已持久化的流水线产物（不重跑任何阶段），生成中文转换报告
（`report_cn.md`；加 `--llm` 追加 DeepSeek 深度分析 `report_cn_llm.md`，吃 ~4k token）：

```bash
python 测试/驱动脚本/run_xx_pipeline.py report         # 静态中文报告（确定性，秒级）
python 测试/驱动脚本/run_xx_pipeline.py report --llm   # 追加 LLM 深度分析（失败原因/改进建议）
```

> 端到端依赖真实 LLM 调用（每轮约 3 万 token），结果受服务波动影响，个别函数可能
> reviewed/failed 波动，重跑即可。

---

## 六、快速开始

```bash
pip install -r requirements.txt
```

在 `.env` 配置 LLM API（已 gitignore，不提交）：

```
DEEPSEEK_API_KEY=sk-xxx
DEEPSEEK_BASE_URL=https://api.deepseek.com
```

> 代码中 4 处 `base_url` 默认值会优先读 `DEEPSEEK_BASE_URL` 环境变量，换供应商/接入点
> 只需改 `.env` 这两个变量，模型名默认 `deepseek-v4-flash`。

启动交互式 Agent：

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

---

## 七、工具列表（15 个）

```
文件操作:  read_file, write_file, edit_file
系统操作:  run_shell, compile, list_dir, grep
流水线:    parse_project, instrument_project, golden_run,
           classify_functions, convert_project, integrate_project,
           generate_report
控制:      finish
```

## 八、项目结构

```
code_agent/
├── agent/              # Agent 核心
│   ├── models.py       # 数据模型 + ActionType
│   ├── planner.py      # 规划器（调 DeepSeek）
│   ├── executor.py     # 执行器（Registry 分发）
│   ├── runtime.py      # 自动循环（多任务记忆保留）
│   ├── compressor.py   # 上下文压缩（LangChain）
│   ├── prompt.py       # Planner 系统提示词
│   └── tokens.py       # Token 用量统计
├── tools/              # 15 个工具实现（流水线薄封装）
├── pipeline/           # 转换流水线（7 阶段）
│   ├── parser.py       # 阶段1: AST 解析（确定性）
│   ├── instrumenter.py # 阶段2: 代码插桩（确定性）
│   ├── golden_run.py   # 阶段3: 黄金运行（确定性）
│   ├── runtime_logger.py  # 插桩代码运行时捕获（深拷贝快照，防容器污染 trace）
│   ├── classifier.py   # 阶段4: 函数分类（LLM）
│   ├── code_generator.py  # 阶段5: LLM 生成/修复/审查 + 服务波动重试
│   ├── test_builder.py # 阶段5: 确定性测试生成（golden-run oracle + 非确定性检测）
│   ├── cpp_tester.py   # 阶段5: 编译与测试执行（确定性）
│   ├── converter.py    # 阶段5: 转换编排 + 类型守卫
│   ├── integrator.py   # 阶段6: 集成（依赖检查 + 构建 + 输出比对）
│   ├── reporter.py     # 阶段7: 英文/数字标题 Markdown 报告
│   ├── cn_reporter.py  # 阶段7: 中文报告（静态 + 可选 LLM 深度分析）
│   └── timeouts.py     # 各步骤集中超时配置
├── models/             # pydantic 数据模型
│   ├── function.py     # FuncSymbol
│   ├── project.py      # ProjectGraph
│   ├── trace.py        # TraceLog
│   ├── classification.py  # 分类模型
│   ├── conversion.py   # 转换模型（CppFunction.calls 依赖字段）
│   └── integration.py  # 集成模型
├── main.py             # 交互式入口
├── 测试/
│   ├── 驱动脚本/       # run_*.py 端到端驱动（5 个）
│   ├── 单元测试/       # test_*.py 定向单测（7 个）
│   ├── 夹具/
│   │   ├── 内置基线/   # 基础基线（12 函数）
│   │   ├── 购物车/     # 多文件跨文件调用链
│   │   ├── 数独/       # 真实回溯数独项目
│   │   ├── 遗传算法/   # 真实 GA 随机数项目（暴露缺陷 A）
│   │   └── py2many示例/ # py2many 官方示例（类/dict/别名）
│   ├── 转换产物/       # *_cpp + *_instrumented（gitignored 生成物）
│   └── 验证日志/       # *.log 端到端验证日志（gitignored）
└── 文档/               # 难点分析与测试记录（3 份 md）
```

## 九、依赖

- `openai` — 调用 DeepSeek / OpenAI 兼容 API
- `pydantic` — 数据校验
- `python-dotenv` — 加载 `.env`
- `langchain-openai` / `langchain-core` — 上下文压缩（仅压缩步骤使用）

## 注意

- 需要 `g++`（或 `clang++`）编译 C++ 代码（Windows 推荐 MinGW-w64，集成优先 `cmake`，不可用回退 `g++`）
- 阶段 5-6 需要安装相应的 C++ 库（如 OpenCV），否则映射到库的函数会转换失败
- LLM 端到端测试会产生 token 消耗（约 3 万 token/夹具/轮）
