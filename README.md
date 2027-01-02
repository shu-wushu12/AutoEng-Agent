# AutoEng-Agent

[![Test and build](https://github.com/shu-wushu12/AutoEng-Agent/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/shu-wushu12/AutoEng-Agent/actions/workflows/tests.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue)](pyproject.toml)
[![License MIT](https://img.shields.io/badge/License-MIT-green)](LICENSE)

面向电子工程与自动化的本地优先智能体，支持直流计算、LM358 系列手册查表、带宽估算和 ngspice 仿真。

**试问「仿真 LM358B 同相放大器增益为 10 的闭环带宽，生成工程报告。」** 模型依次请求查表、估算和仿真。程序从 TI 手册第 6 页取得典型 GBW 1.2 MHz，算出 120 kHz。指定负载下，宏模型给出约 142.25 kHz。报告同时保留偏差、引用、波特图和 CSV，方便复查。

[MCP 快速实验](examples/mcp/README.md) · [多服务评测](evals/mcp.md) · [仿真入门](examples/spice/agent.md) · [更新日志](CHANGELOG.md)

## v0.6.0 · 工作流与可靠执行

[综合评测与架构审查](examples/day89.md) · [评测脚本](evals/workflow_release.py) · [实机基线](evals/workflow-baseline.json)

基础包可离线检查 DAG 和计划。双 RC 执行需要 MCP、绘图扩展和本机 ngspice。默认预览不启动仿真，实际运行需加 --run。从 [v0.6.0 发布页](https://github.com/shu-wushu12/AutoEng-Agent/releases/tag/v0.6.0) 下载 Wheel，在下载目录执行以下命令。

```powershell
python -m pip install "./autoeng_agent-0.6.0-py3-none-any.whl[mcp,plot]"
python -m autoeng_agent.workflow --dag
python -m autoeng_agent.plan --json
python -m autoeng_agent.rc_batch --run --jobs 2 --checkpoint --trace
```

检查点仅覆盖内置双 RC 批次。保留批次 ID，在同一缓存目录使用 `python -m autoeng_agent.rc_batch --run --resume ID` 核对结果。若出现 spice_unknown，请先人工核对报告。外部 JSON 仅供离线检查。

## v0.5.0 · 本地记忆与任务恢复

通过 MCP Agent 显式启用 SQLite 持久化。默认单次问答不保存对话。项目验证支持在查表或估算后接续，重复提交同一请求可复核并复用原报告。[跨进程实验与评测](examples/day79.md) 提供可复现命令和适用范围。

| 目标 | 命令参数 | 保存内容 |
| --- | --- | --- |
| 记录执行过程 | `--sqlite` | 运行摘要、筛选后的工具事件 |
| 继续直流追问 | `--new-session` 或 `--session ID` | 任务、明文问答、轨迹 |
| 查看或验证设计 | `--project ID` | 运行关联的项目修订、核验后的测量与报告摘要 |
| 暂停和接续验证 | `--pause-after estimate`，然后 `--resume RUN_ID` | 父子运行、最后提交的阶段 |
| 同一请求去重 | `--request-id ID` | 请求与当前运行的映射，自动开启检查点 |

本地库默认为 `.autoeng-cache/history.sqlite3`，首次初始化时按需升级到结构版本 5。升级前可在所有进程关闭后备份整个缓存目录。请勿公开上传缓存。清除会话保留独立运行与报告。检查点和幂等键限同一库内的 LM358B 固定工况验证，仿真结果未知时需要人工核对。

### MCP 工具调用

每题启动三个本地 stdio 服务，自动发现六个工具。模型选择动作，宿主管理依赖、传递证据并核验报告。原同步入口仍可独立使用。

```text
autoeng_agent.mcp_agent → core/mcp_loop.py ↔ Ollama
                            ├─ estimate_bandwidth（宿主）
                            ├─ core/reliability.py → 预算与 JSONL 轨迹
                            └─ mcp_router.py → mcp_client.py → stdio
                                ├─ engineering   电流、功率、电阻
                                ├─ datasheet     PDF / FAISS 查表
                                └─ spice         RC、LM358B 仿真与报告
```

查表失败时停止依赖该证据的任务。SPICE 离线时 LM358B 任务仍给出有出处的理论值，退出码为 2。仅对指定只读工具的暂时故障自动重试。已发送的仿真请求不会自动重放。每题报告目录与执行轨迹共用任务 ID。仅使用受信任的本地服务、索引和模型。

[实机小样本](evals/mcp.md) 覆盖五道正常题、两项恢复、一项部分完成和两项安全停止。CI 在 Windows 与 Ubuntu 上验证离线行为，真实模型和 ngspice 单独在本地运行。

## 从问题到报告

```text
用户问题 → 条件解析 → 任务专属工具表 → Agent Loop ↔ Ollama
                                          ↓ 工具请求
                             JSON 参数校验与 Python 分发
                                ├─ RC → 理论计算 → 扫频
                                └─ LM358B → PDF / FAISS → GBW 核验 → 带宽估算 → 扫频
                                          ↓
                             ngspice 测量与 Python 插值 → 工程报告
```

- [循环](src/autoeng_agent/core/loop.py) 管理消息和重试预算。[仿真工具](src/autoeng_agent/tools/simulation.py) 保存本次任务的证据和计算结果，拒绝越序调用、额外参数和不支持的工况。
- [进程层](src/autoeng_agent/spice.py) 运行受信任的网表。[扫频分析](src/autoeng_agent/bode.py) 与 [运放模块](src/autoeng_agent/amplifier.py) 核验截止点和工作点。模型不能指定网表或可执行程序。
- 仿真限空载一阶 RC 低通和固定 LM358B 同相增益 10、±2.5 V、25°C、外接 10 kΩ。单电源尚未验证通过。仿真无法代替实物测试。

例如，给定 12 V 和 2200 Ω，模型可以先请求电流工具，再把电流交给功率工具。用欧姆定律可独立复核结果，电流约 5.45 mA，功率约 65.45 mW。工具基于理想直流电阻模型，输出需要人工核对。

## 安装 v0.6.0

先安装 Python 3.12 和 Ollama，从 [GitHub Releases](https://github.com/shu-wushu12/AutoEng-Agent/releases) 下载 Wheel。在下载目录中按系统选择命令。

**Windows（PowerShell）**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .\autoeng_agent-0.6.0-py3-none-any.whl
ollama pull qwen3.5:4b
.\.venv\Scripts\python.exe -m autoeng_agent
```

**Linux（Bash）**

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install ./autoeng_agent-0.6.0-py3-none-any.whl
ollama pull qwen3.5:4b
.venv/bin/python -m autoeng_agent
```

### 用发布版查表和估算带宽

在已下载 Wheel 的目录激活上述虚拟环境后，使用以下命令。PowerShell 下可用 curl.exe 代替 curl。仅在首次准备时下载手册。请核对 [TI 手册](https://www.ti.com/lit/ds/symlink/lm358.pdf) 的版本为 SLOS068AB。

```bash
python -m pip install "./autoeng_agent-0.6.0-py3-none-any.whl[pdf,rag]"
ollama pull qwen3-embedding:0.6b
python -c "from pathlib import Path; Path('.autoeng-cache').mkdir(exist_ok=True)"
curl -fSL https://www.ti.com/lit/ds/symlink/lm358.pdf -o .autoeng-cache/lm358.pdf
python -m autoeng_agent.datasheet_agent --trace
```

使用 `--cache` 可指定存放 lm358.pdf 和本机可信索引的目录。无需下载示例脚本。仅支持手册第 6、10 页中的四个型号和四种参数。源码版另含评测与教学脚本。

### 用发布版仿真

激活虚拟环境并按 [ngspice 指南](examples/spice/README.md) 设置 AUTOENG_NGSPICE。RC 只需 Wheel 的 plot 扩展。LM358B 还需上面的 PDF 与 Embedding 模型，以及 [TI 模型](examples/spice/lm358b.md) 存放在当前目录下的 .autoeng-cache/day56/slom472.zip。安装全部仿真依赖后启动普通 CLI。

```bash
python -m pip install "./autoeng_agent-0.6.0-py3-none-any.whl[plot,pdf,rag]"
python -m autoeng_agent
```

先输入「仿真 RC 低通，R=1kΩ，C=1uF」。预期截止频率约 159 Hz。报告位于 .autoeng-cache/reports 下。

### 用发布版运行多服务 Agent

激活上面的虚拟环境，在下载目录安装扩展并启动 Ollama。直流题只需 mcp 扩展和聊天模型，未安装其他可选依赖时相应服务可能离线。

```bash
python -m pip install "./autoeng_agent-0.6.0-py3-none-any.whl[mcp,plot,pdf,rag]"
python -X utf8 -m autoeng_agent.mcp_agent "12 V、48 Ω，求电流" --trace
```

完成前述手册、Embedding、ngspice 和宏模型准备后，在含 .autoeng-cache 的目录从 PDF 生成参数表，再运行默认 LM358B 任务。

```bash
python -X utf8 -c "import json,pathlib; from autoeng_agent.datasheet import parse_pdf; p=pathlib.Path('.autoeng-cache'); (p/'lm358.rows.json').write_text(json.dumps(parse_pdf(p/'lm358.pdf')), encoding='utf8')"
python -X utf8 -m autoeng_agent.mcp_agent --trace --jsonl
```

结构化事件保存在 .autoeng-cache/traces。查看[故障实验](examples/mcp/day68.md)了解 --task-timeout、--read-retries 和取消的边界。

## 本地持久化实验

[Day 7.1 · SQLite 离线实验](examples/day71.md) 使用独立练习库学习运行记录和事件查询。现有 Agent 入口仍按原方式记录轨迹。

[Day 7.2 · Python SQLite CRUD](examples/day72.md) 在临时库练习增删改查、游标、事务回滚和外键约束。

[Day 7.3 · 会话、任务与消息](examples/day73.md) 用临时库学习 Repository、运行归属和旧库升级。会话保存需显式开启。

[Day 7.4 · 运行轨迹持久化](examples/day74.md) 在源码版 MCP Agent 上添加 `--sqlite` 可记录本地运行历史，支持同时启用 `--jsonl`。运行 `python -m autoeng_agent.history --stats` 查询状态与耗时，使用 `--run-id ID` 查看单次事件。默认不开启数据库记录。

[Day 7.5 · 跨进程会话](examples/day75.md) 使用 `--new-session` 新建、`--session ID` 追问。会话模式在本机明文保存问答并记录 SQLite 轨迹。支持受约束的直流追问，查表和仿真仍需完整条件。使用 `python -m autoeng_agent.sessions` 列出 ID，清除范围见实验指南。

[Day 7.6 · LM358B 项目记忆](examples/day76.md) 使用 `python -m autoeng_agent.projects create "运放实验"` 创建设计。通过 `--project ID` 查看或验证指定修订的当前设计。项目可跨会话读取，旧报告仅归属原修订，仿真仍限固定增益 10 工况。

[Day 7.7 · Checkpoint 与任务恢复](examples/day77.md) 在固定工况的「验证项目」命令中加 `--checkpoint`，或用 `--pause-after estimate` 练习暂停。运行 `python -m autoeng_agent.checkpoints` 查看进度。确认原进程已停止后，可用 `python -m autoeng_agent.mcp_agent --resume RUN_ID` 接续安全阶段。仿真可能已发出时禁止重放。

[Day 7.8 · 持久化幂等性](examples/day78.md) 在独立的「验证项目」命令中加 `--request-id ID` 自动开启检查点。同一数据库内重试沿用原 ID，已完成时核验并复用原报告。确认需要重新测量才换新 ID。请勿在 ID 中填写敏感信息。

[Day 7.9 · 综合评测](examples/day79.md) 在临时库中测试写入、读取和跨进程恢复，给出打包与独立安装验证步骤。

## 从源码开发

[Day 8.1 · 工作流与任务规划](examples/day81.md) 运行 `python -m autoeng_agent.workflow`，离线查看 LM358B 三步计划。也可传入 `"仿真 RC 低通，R=1kΩ，C=1uF"`。预览与 MCP Agent 共用步骤定义，预览不启动服务、不创建运行记录。

[Day 8.2 · Python 图与 DAG](examples/day82.md) 用 `python -m autoeng_agent.workflow --dag` 查看邻接表、入度、出度和拓扑分层。用 `python -m examples.dag_demo` 离线推演分支和汇合。真实 Agent 仍逐步执行。

[Day 8.3 · 结构化任务计划](examples/day83.md) 用 `python -m autoeng_agent.plan --json` 输出内置计划，用 `python -m autoeng_agent.plan --load examples/day83.json` 离线校验两条分支的引用。外部 JSON 仅供预览，实际仿真只开放内置计划。

[Day 8.4 · Planner / Executor](examples/day84.md) 将仿真规划与执行分开。用 `python -m autoeng_agent.mcp_agent "仿真 RC 低通，R=1kΩ，C=1uF" --run-plan --trace` 跳过聊天模型并实际运行 ngspice、生成报告。省略 `--run-plan` 保留模型请求工具的流程。两种方式共用依赖检查和报告核验。

[Day 8.5 · 步骤状态与结果管理](examples/day85.md) 用 `python examples/step_demo.py` 离线观察两组 RC 的状态与理论值。真实仿真加 `--trace` 可查看各步骤的结束状态和恢复标记。步骤结果按 ID 隔离，当前保存在内存中。

[Day 8.6 · 顺序调度与依赖执行](examples/day86.md) 用 `python -m autoeng_agent.rc_batch` 预览内置双 RC 计划，加 `--run --trace` 顺序执行两次 ngspice 仿真、分别保存报告并比较截止频率。默认批次状态保存在内存中。

[Day 8.7 · Asyncio 并发调度](examples/day87.md) 用 `python examples/concurrency_demo.py` 离线观察任务补位与设备名额。用 `python -m autoeng_agent.rc_batch --run --jobs 2 --trace` 并发执行两组 RC 仿真，默认仍为串行。

[Day 8.8 · 工作流超时与恢复](examples/day88.md) 用 `python -m autoeng_agent.rc_batch --run --checkpoint --step-timeout 60 --workflow-timeout 300 --trace` 保存双 RC 进度。用 `python -m autoeng_agent.rc_batch --run --resume ID --trace` 复核报告，仅补跑未领取的步骤。结果不确定时拒绝自动重放。

需要修改代码或运行教学示例时，先克隆仓库。两个平台都需要 Python 3.12。离线测试无需 Ollama，实际问答前请启动 Ollama 服务并拉取模型。

**Windows（PowerShell）**

```powershell
git clone https://github.com/shu-wushu12/AutoEng-Agent.git
Set-Location AutoEng-Agent
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest -q
ollama pull qwen3.5:4b
ollama list
.\.venv\Scripts\python.exe -m autoeng_agent
```

**Linux（Bash）**

```bash
git clone https://github.com/shu-wushu12/AutoEng-Agent.git
cd AutoEng-Agent
python3.12 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
.venv/bin/python -m pytest -q
ollama pull qwen3.5:4b
.venv/bin/python -m autoeng_agent
```

下文示例使用 PowerShell。Linux 下将 `.\.venv\Scripts\python.exe` 换成 `.venv/bin/python` 即可运行相同的 Python 命令。当前源码的命令行入口使用 UTF-8 读写管道和重定向文件，请确保上游程序也输出 UTF-8。

从 Day 2 升级时请在原虚拟环境执行一次安装命令。之后运行最后一行即可。只需运行程序时可用 `pip install -e .` 省去测试依赖。旧的根目录脚本已迁移，示例保留在 [examples](examples)。

## 作为 Python 包使用

```python
from autoeng_agent import run_agent

print(run_agent("12 V、2 A，求直流功率。"))
```

包名为 `autoeng_agent`。从 [命令行入口](src/autoeng_agent/__main__.py) 跟到 [循环](src/autoeng_agent/core/loop.py)，再分别查看 [模型通信](src/autoeng_agent/llm/ollama.py) 和 [工具注册表](src/autoeng_agent/tools/registry.py)。修改普通 Python 源文件后，重新启动程序即可看到变化。修改安装配置时重新安装。

## 如何验证工具调用

依次运行普通对话和单次工具调用。前者打印回复及字段，后者展示以下三段输出。

```powershell
.\.venv\Scripts\python.exe examples/local_chat.py
.\.venv\Scripts\python.exe examples/tool_demo.py
```

[记忆对照实验](examples/memory_demo.py) 保留每轮重置消息列表的行为，用于观察历史丢失的效果。

| 阶段 | 预期结果 |
| --- | --- |
| 模型请求 | `current_amps`，电压 12 V，电阻 2200 Ω |
| Python 计算结果 | 约 0.00545455 A |
| 模型回答 | 约 5.45 mA，措辞和保留位数可能变化 |

模型只看到工具说明。程序检查函数名，把 JSON 参数交给本地函数，再用 `tool_call_id` 将计算结果与请求配对。第二次请求带上完整对话，模型据此组织答案。

当前示例只处理一次工具调用。模型可能提取错误参数或换算错误，请核对三段输出。练习时可把问题改为 3.3 V 和 330 Ω，先手算再运行。

## 从电流、功率和电阻工具中选择一个

运行 `.\.venv\Scripts\python.exe examples/multi_tool_demo.py`，每次输入一道题。试试“12 V 加在 2200 Ω 电阻上，电流是多少 mA？”和“电压 12 V，电流 2 A，直流功率是多少？”。检查模型分别选择了 `current_amps` 和 `calculate_power`，答案分别约为 5.45 mA 和 24 W。

示例只向模型发送工具说明。Python 根据注册表查找函数，每次运行最多执行一次工具调用。

## 让模型连续使用工具

启动 Ollama，在 PowerShell 中运行 `.\.venv\Scripts\python.exe -m autoeng_agent`。输入“一个 12 V 电源连接 2200 Ω 电阻，请先计算电流，再根据电流计算功率。”

观察 [Agent Loop](src/autoeng_agent/core/loop.py) 的终端输出。第一轮应由 `current_amps` 求出约 0.005455 A，第二轮应把未经舍入的电流交给 `calculate_power`，第三轮给出约 65.45 mW 的功率。实际调用顺序和参数由模型决定，可用 P = U²/R 独立复核。

每次运行处理一个问题，默认最多请求模型 5 次。每轮可处理多个独立工具请求。模型直接回答或追问时结束，最后一轮仍请求工具时停止并报错。

工具参数、工具名或数值错误会以带原调用 ID 的 `{"error": "..."}` 消息反馈给模型。失败后的下一批工具请求算一次重试，每个任务默认最多重试 2 批，成功后不重置。追问不消耗重试次数。模型负责提出修正，程序不会替用户猜测缺失的工程参数。网络故障不自动重试。

## 配置与日志

默认直接运行即可。需要个人配置时，在项目根目录首次复制 [示例文件](config.example.toml)，然后在当前 PowerShell 会话中指定路径。程序只读取 `AUTOENG_CONFIG` 指向的 TOML 文件，建议使用绝对路径。个人副本已加入 Git 忽略规则。

```powershell
if (!(Test-Path .\config.local.toml)) { Copy-Item .\config.example.toml .\config.local.toml }
$env:AUTOENG_CONFIG = (Resolve-Path .\config.local.toml).Path
$env:AUTOENG_LOG_LEVEL = "DEBUG"
.\.venv\Scripts\python.exe -m autoeng_agent
Remove-Item Env:AUTOENG_LOG_LEVEL, Env:AUTOENG_CONFIG
```

同一字段按调用参数、环境变量、TOML、内置默认值的顺序取值。文件不可读、TOML 语法错误或存在未知字段时会停止。每次任务加载一次，后续轮次复用同一份配置。

| 字段 | 环境变量 | 默认值 |
|---|---|---|
| model | AUTOENG_MODEL | qwen3.5:4b |
| embedding_model | AUTOENG_EMBEDDING_MODEL | qwen3-embedding:0.6b |
| port | AUTOENG_PORT | 11434，本机 127.0.0.1 |
| timeout | AUTOENG_TIMEOUT | 180 秒，单次网络操作 |
| max_rounds | AUTOENG_MAX_ROUNDS | 5 |
| max_retries | AUTOENG_MAX_RETRIES | 2，允许设为 0 |
| log_level | AUTOENG_LOG_LEVEL | INFO |

```python
from autoeng_agent import load_settings, run_agent

settings = load_settings(timeout=60)
answer = run_agent("12 V、2 A，求功率", settings=settings, max_retries=0)
print(answer)
```

直接构造 `Settings()` 只使用内置默认值。给 `run_agent` 传入现成的 settings 时跳过环境与文件读取，显式传入的轮数和重试次数仍优先。命令行配置标准错误流上的日志，标准输出展示问题提示和回答。作为库导入时由宿主程序配置 logging。

DEBUG 记录轮次和消息数，INFO 记录工具名与完成情况，WARNING 记录被拒绝的请求，ERROR 记录任务故障类别。核心日志不记录提问、回复、工具参数和结果。教学示例仍会打印部分原始数据，请勿将包含私人内容的终端输出公开。

## 如何处理异常

[异常定义](src/autoeng_agent/exceptions.py) 按来源分组。直接调用工具或分发器时，参数错误统一抛出 `ToolArgumentError`，未知工具抛出 `ToolNotFoundError`。这两类错误进入 Agent Loop 后会转成工具反馈。调用方原先捕获内置 ValueError、TypeError 或 JSONDecodeError 的代码需要相应更新。

如果函数执行时出现未预期的故障，分发器会抛出 `ToolExecutionError`，通过 `__cause__` 保留原异常。模型连接或响应错误属于 `ModelError`，轮数和重试超限属于 `AgentError`。这些错误会停止任务。Python 调用方可捕获公共基类 `AutoEngError`，命令行则显示简短错误并以非零状态退出。调用者传入非法的轮数配置仍会收到 `ValueError`。

## 离线运行自动化测试

在项目根目录执行。首次安装开发依赖通常需要联网，运行测试无需启动 Ollama。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -v tests/test_tools.py::test_current_amps
.\.venv\Scripts\python.exe -m pytest -v tests/test_dispatch.py
.\.venv\Scripts\python.exe -m pytest -v -s tests/test_agent_loop.py::test_current_then_power
.\.venv\Scripts\python.exe -m pytest -v -s tests/test_recovery.py::test_fix_resistance
.\.venv\Scripts\python.exe -m pytest -v tests/test_config.py tests/test_logging.py
.\.venv\Scripts\python.exe -m pytest --log-cli-level=DEBUG tests/test_recovery.py::test_fix_resistance
.\.venv\Scripts\python.exe -m pytest -q
```

[工程工具测试](tests/test_tools.py) 检查公式、单位和输入边界。[分发测试](tests/test_dispatch.py) 用固定请求验证工具选择、返回字段和异常，不评价模型能否读懂自然语言问题。

[循环测试](tests/test_agent_loop.py) 使用标准库 Mock 替换模型回复。连续调用用例保留真实工具，检查每轮消息、工具编号和计算结果。

## 实验 · 本地运放资料检索

从源码安装后，启动 Ollama 并在仓库根目录运行以下命令。以下教学实验用于单独比较不同的检索方式。

```powershell
.\.venv\Scripts\python.exe examples/rag_demo.py
.\.venv\Scripts\python.exe evals/benchmark.py baseline
.\.venv\Scripts\python.exe evals/benchmark.py cards
```

先试“LM358B 在 25°C 的最大输入失调电压是多少？”，再把型号改为 LM358。脚本显示命中的本地资料原文和 TI 产品页地址，便于核查。参见 [评测方法与限制](evals/README.md)。

### 用 NumPy 手写向量检索

在仓库根目录运行。仅本实验需要 NumPy，安装开发依赖也会包含它。无需启动 Ollama。

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[rag]"
.\.venv\Scripts\python.exe examples/vector_demo.py
.\.venv\Scripts\python.exe -m pytest -q tests/test_vector_search.py
```

回车使用默认问题。先用完整型号选卡，再把原文按句号拆分。[检索代码](src/autoeng_agent/vector_search.py) 用人工词表将问题和每句原文映射到同一个三维空间，依次表示增益带宽积、压摆率和输入失调电压。

| 输入 | 观察结果 |
| --- | --- |
| LM358B 的转换速率是多少？ | “转换速率”和“压摆率”共享第二维。问题 [0,1,0] 与首句 [1,1,0] 点积为 1，模长分别为 1 和 √2，余弦为 1/√2 ≈ 0.7071。 |
| LM358B 的转换速率和输入偏移电压 | 问题变成 [0,1,1]，第二句得 0.7071，首句得 0.5。只取第一名会漏掉一个参数。 |
| LM358B 输出爬升有多快 | 词表没有这种说法。问题映射成零向量，检索返回空列表。 |

尝试在 Python 中逐行运行，比较手算与矩阵运算。

```python
import numpy as np
from autoeng_agent.vector_search import normalize

q = np.array([0, 1, 0])
D = np.array([[1, 1, 0], [0, 0, 1]])
print(D @ q)                        # [1 0]
print(normalize(D) @ normalize(q))  # [0.70710678 0.]
```

分数仅表示概念方向相似度。人工词表无法学习新表达，也不判断数值条件是否满足。检索只展示候选原文，未接入 Agent Loop。

### 用本地 Qwen3 Embedding 对比人工向量

在项目根目录执行，需安装上面的 rag 依赖并启动 Ollama。首次下载显式指定 0.6b 标签，已有该模型可跳过第一行。

```powershell
ollama pull qwen3-embedding:0.6b
.\.venv\Scripts\python.exe examples/semantic_demo.py
.\.venv\Scripts\python.exe -m evals.retrieval
```

依次输入“LM358B 输出爬升有多快？”和“LM358B 的供电电压范围是多少？”，最后直接回车退出。观察两种方法的首条原文是否提供证据。余弦分数不能跨编码器直接比较。

[SemanticIndex](src/autoeng_agent/semantic.py) 通过本机 [Ollama /api/embed](https://docs.ollama.com/api/embed) 批量编码 8 个片段。每次启动重建内存索引，之后每个命中型号的问题只编码一次。查询按 [Qwen3 示例](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B) 添加检索指令。可通过 AUTOENG_EMBEDDING_MODEL 或 TOML 的 embedding_model 切换同类模型，其他模型可能需要调整指令。聊天配置保持独立。

仅作候选检索实验，未连接 Agent Loop。详见[评测与局限](evals/README.md)。

### 混合检索与证据核验

沿用上面的本地向量模型。第一条命令运行交互示例，第二条运行真实模型对比，最后一条只需 dev 依赖。

```powershell
.\.venv\Scripts\python.exe examples/hybrid_demo.py
.\.venv\Scripts\python.exe -m evals.hybrid
.\.venv\Scripts\python.exe -m pytest -q tests/test_hybrid.py
```

试问“LM358B 的典型压摆率是多少？”，再将“典型”换成“最大”。两次都能找到压摆率原文，只有第一次能提供对应条件的值。

[混合检索](src/autoeng_agent/hybrid.py) 先按型号筛选，每路取前两条，按排名倒数之和合并。核验器逐条检查本地原文中的参数、数值、单位、典型或极限条件及明确指定的温度。只支持现有卡片格式下的单型号单参数查表，不换算单位。未指定条件时保留原文限定词。未识别的问题、额外要求或证据缺失都会留空。验证范围限于本地卡片，未核对外部数据手册。详见[评测](evals/README.md)。

### FAISS 精确检索与持久化

从项目根目录运行，沿用已安装的 Ollama 及 qwen3-embedding:0.6b。旧环境先更新 rag 依赖。测试另需 dev 依赖。

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[rag]"
.\.venv\Scripts\python.exe examples/hybrid_demo.py --faiss
.\.venv\Scripts\python.exe examples/hybrid_demo.py --faiss
.\.venv\Scripts\python.exe -m evals.faiss_parity
```

每次输入问题后用空行退出。首次没有缓存时显示“重建缓存”，之后显示“加载缓存”。加 `--rebuild` 强制更新。省略两个选项沿用 NumPy。聊天模型与 Agent Loop 均不参与。

[FaissIndex](src/autoeng_agent/faiss_index.py) 将归一化向量转成连续 float32，使用 CPU 上的 IndexFlatIP 精确计算内积。先用 IDSelectorRange 限定型号对应的行，再按分数降序、行号升序取正分候选。GPU 仍可用于 Ollama 编码。这里未实现近似检索或增量更新。

缓存 `.autoeng-cache/opamps.idx` 是项目自定义的单文件格式，包含一行 JSON 和 FAISS 序列化数据。启动时重读本地卡片并请求 Ollama 模型摘要。卡片、切分结果、模型名或摘要、FAISS 版本发生变化，以及校验失败时，重新编码全部片段。编码策略变化时需更新缓存格式版本或强制重建。缓存命中仍需 Ollama 对问题编码。只读取本机生成的可信缓存，校验和仅用于检测意外损坏。

### 从 TI LM358 数据手册建立知识库

示例仅适配 [TI SLOS068AB](https://www.ti.com/lit/ds/symlink/lm358.pdf) 的第 6 页 §5.5 和第 10 页 §5.7。先准备本地文件。TI 若更新版本，请先核对版式。

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[pdf,rag]"
New-Item -ItemType Directory -Force .autoeng-cache
curl.exe -fSL https://www.ti.com/lit/ds/symlink/lm358.pdf -o .autoeng-cache/lm358.pdf
```

第一条只解析 PDF，生成 .autoeng-cache/lm358.rows.json。其余命令需要本地 Ollama 和 qwen3-embedding:0.6b。交互时用空行退出。

```powershell
.\.venv\Scripts\python.exe examples/pdf_demo.py
.\.venv\Scripts\python.exe examples/pdf_demo.py --search
.\.venv\Scripts\python.exe examples/pdf_demo.py --search --symbol VOS --limit max --at25
.\.venv\Scripts\python.exe -m evals.pdf_retrieval
```

试问“LM358B 在 25°C 下最大输入失调电压是多少？”。观察 25°C 和温度范围两行，再用第三条命令限定 25°C。--limit 只筛选该列有数值的行，仍展示全行。查询语句中的条件不会自动转换成筛选器。

[解析器](src/autoeng_agent/datasheet.py) 用 pdfplumber 提取文字和表格线。根据表头横坐标定位数字，以数值单元格的纵向范围区分子行。按模板展开型号和单位合并格，空白值写为 null，保留 ±。每条记录保存文档版本、文件摘要、来源、页码、章节、表格行号、数值区域 bbox、默认条件、行内条件、温度和脚注。bbox 顺序为左、上、右、下，单位为 PDF 点，纵坐标从页顶开始。行内条件优先。

四个型号分别生成两个温度条件的 VOS 及 GBW、SR、PSRR 各一条。每条记录单独编码，中文摘要由模板生成。每次启动重新解析 PDF，FAISS 单独缓存于 .autoeng-cache/lm358-pdf.idx。只展示候选及其来源，未套用旧知识卡核验规则，不支持扫描件或任意表格。PDF、解析结果和索引均不随仓库分发。

### 通过 Function Calling 核验 PDF 参数

完成上一节的本地 PDF 和模型准备后，运行交互示例。第二条命令跑固定问题，第三条使用 Mock，不需要启动模型。

```powershell
.\.venv\Scripts\python.exe examples/datasheet_agent.py
.\.venv\Scripts\python.exe -m evals.datasheet_agent
.\.venv\Scripts\python.exe -m pytest -q tests/test_datasheet_tool.py
```

试问“LM358B 在 25°C 下最大输入失调电压是多少 mV？”，再分别将温度换成“-40°C 到 +85°C”和“85°C”。程序只匹配表中明确给出的单点或整个温区。未提供温度时按 25°C 查找并标注。必须明确最小、典型或最大值。支持 LM358、LM358A、LM358B、LM358BA 的 VOS、GBW、SR、PSRR。仅接受手册原单位，不处理多型号比较、额外供电条件或负载约束。

[查表工具](src/autoeng_agent/tools/datasheet.py) 在传入 datasheet_index 的单次 run_agent 调用内注册。普通 CLI 保留三个计算工具。Python 从原题独立提取条件，模型只提交 part、symbol 和 limit。参数冲突触发受限重试。候选按原始知识卡、温度、单位、数值列核验，只有唯一匹配时返回数值、测试条件和出处。成功和证据不足均直接结束查表，不再让模型改写数值。当前检索覆盖该型号所有正分候选，不做单位换算或跨工具计算。

### 连续调用查表和带宽估算工具

沿用上一节的本地模型、PDF 和索引配置。示例入口支持两种任务，普通计算 CLI 不变。

```powershell
.\.venv\Scripts\python.exe examples/datasheet_agent.py --trace
.\.venv\Scripts\python.exe -m pytest -q tests/test_bandwidth.py
.\.venv\Scripts\python.exe -m evals.bandwidth
```

输入“LM358B 同相放大器增益为 10，估算闭环带宽。”，空行退出。两次成功调用依次是 lookup_datasheet 和 estimate_bandwidth。模型每轮选择一个工具，程序检查依赖，参数错误或跳步受重试与总轮数限制。两步同时提交时整批不执行。

[带宽任务](src/autoeng_agent/tools/bandwidth.py) 将线性增益和核验后的 GBW 副本保存在单次任务内，只把查表回执交给模型。计算工具只接受空对象。默认 25°C，限同相电阻反馈、单主极点小信号近似，噪声增益等于同相闭环增益。LM358B 典型 GBW 1.2 MHz 除以 10，估算约 120 kHz。按原单位回代以检查换算和算术。该检查不验证电路稳定性、负载、压摆率或实际频响，典型值不能作为保证指标。

本阶段只处理限定问法的带宽估算，不生成电阻选型或完整电路。反相结构、dB 增益和附加工况需另行处理。见[评测记录](evals/README.md)。

## 实验 · SPICE 仿真环境

跟随 [Day 5.1 实验指南](examples/spice/README.md) 安装 ngspice，运行直流分压器和 RC 低通两个独立网表。此实验无需模型，ngspice 也是可选的外部程序。

[Day 5.2 网表实验](examples/spice/netlist.md) 从参数化分压器开始，用 AC 对数扫频独立测量 RC 低通截止频率，再与理论值比较。

[Day 5.3 Python 仿真调用](examples/spice/python.md) 用标准库启动 ngspice，读取截止频率，并区分进程失败与测量失败。只运行已审阅的本地网表。

[Day 5.4 RC 自动核验](examples/spice/verify_rc.md) 通过 Python 生成临时网表，用 ngspice 测量六组电路的截止频率，按相对误差判定是否通过。

[Day 5.5 波特图与截止频率插值](examples/spice/bode.md) 使用 NumPy 和 Matplotlib 导出 601 个复数响应样本、CSV 和双面板波特图。源码安装可选 `python -m pip install -e ".[plot]"`，开发依赖已包含绘图依赖。

[Day 5.6 LM358B 直流工作点](examples/spice/lm358b.md) 使用 TI 官方 PSpice 宏模型和 ngspice 47，验证 ±2.5 V 供电的单通道电压跟随器。TI 模型需单独下载，未随项目分发。单电源对照未通过。

[Day 5.7 LM358B 同相放大器](examples/spice/lm358b_gain.md) 从本地手册读取 GBW，运行增益 10 的工作点与 AC 扫频，输出波特图和三组 CSV。指定负载下模型带宽约 142.25 kHz，单主极点估算为 120 kHz。

### Day 5.8 · Agent 调用 SPICE

使用开发版环境和本地 Ollama，从仓库根目录执行 `.\.venv\Scripts\python.exe -m autoeng_agent`。输入「仿真 RC 低通，R=1kΩ，C=1uF」或「请仿真验证 LM358B 同相放大器增益为 10 的闭环带宽，生成工程报告。」。后者还需要 Day 4 的 PDF、Embedding 及 Day 5.6 的 TI 模型。每次成功调用都会在 .autoeng-cache/reports 下新建一个包含报告、波特图和 CSV 的目录。

见 [Day 5.8 实验指南](examples/spice/agent.md) 了解环境配置、工具注册、参数验证、故障恢复和适用范围。

## 持续集成

[GitHub Actions 工作流](.github/workflows/tests.yml) 在 main 分支收到推送、创建或更新拉取请求时运行，也支持手动触发。Windows 和 Ubuntu 各自构建源码包与 Wheel，安装带开发依赖的 Wheel，执行依赖检查和 Pytest。模型交互由 Mock 模拟，测试不需要 GPU、Ollama 或 API 密钥。

[更新日志](CHANGELOG.md) · [开发记录](PROGRESS.md) · [MIT 许可证](LICENSE)
