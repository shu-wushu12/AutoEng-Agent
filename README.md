# AutoEng-Agent

[![Test and build](https://github.com/shu-wushu12/AutoEng-Agent/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/shu-wushu12/AutoEng-Agent/actions/workflows/tests.yml)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue)](pyproject.toml)
[![License MIT](https://img.shields.io/badge/License-MIT-green)](LICENSE)

面向电子工程与自动化的本地优先智能体。通过 Ollama 调用模型，在单次任务中选择电流、功率和电阻工具，支持多轮计算和有限重试。

例如，给定 12 V 和 2200 Ω，模型可以先请求电流工具，再把电流交给功率工具。用欧姆定律可独立复核结果，电流约 5.45 mA，功率约 65.45 mW。工具基于理想直流电阻模型，输出需要人工核对。

## 安装发布版

先安装 Python 3.12 和 Ollama，从 [GitHub Releases](https://github.com/shu-wushu12/AutoEng-Agent/releases) 下载 Wheel。在下载目录中按系统选择命令。

**Windows（PowerShell）**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install .\autoeng_agent-0.1.0-py3-none-any.whl
ollama pull qwen3.5:4b
.\.venv\Scripts\python.exe -m autoeng_agent
```

**Linux（Bash）**

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install ./autoeng_agent-0.1.0-py3-none-any.whl
ollama pull qwen3.5:4b
.venv/bin/python -m autoeng_agent
```

## 从源码开发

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

## 持续集成

[GitHub Actions 工作流](.github/workflows/tests.yml) 在 main 分支收到推送、创建或更新拉取请求时运行，也支持手动触发。Windows 和 Ubuntu 各自构建源码包与 Wheel，安装带开发依赖的 Wheel，执行依赖检查和 Pytest。模型交互由 Mock 模拟，测试不需要 GPU、Ollama 或 API 密钥。

[更新日志](CHANGELOG.md) · [开发记录](PROGRESS.md) · [MIT 许可证](LICENSE)
