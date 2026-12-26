# AutoEng-Agent

面向电子工程与自动化的本地优先智能体实验项目。当前原型用一个可手算的例子演示模型如何调用 Python 工具。

## 在 Windows 上运行

准备 Python 3.12 和 Ollama，启动 Ollama 后在项目根目录打开 PowerShell。首次拉取模型需要联网，运行示例无需云端 API 密钥。

```powershell
python -m venv .venv
ollama pull qwen3.5:4b
ollama list
.\.venv\Scripts\python.exe local_chat.py
.\.venv\Scripts\python.exe tool_demo.py
```

如果已创建虚拟环境并下载模型，只需运行最后两行。代码只依赖 Python 标准库。

## 如何验证工具调用

先读 [local_chat.py](local_chat.py)。它把消息列表发往本机的 `/v1/chat/completions`，返回一条助手消息。再读 [tool_demo.py](tool_demo.py)，观察终端的三段输出。

| 阶段 | 预期结果 |
| --- | --- |
| 模型请求 | `current_amps`，电压 12 V，电阻 2200 Ω |
| Python 计算结果 | 约 0.00545455 A |
| 模型回答 | 约 5.45 mA，措辞和保留位数可能变化 |

模型只看到工具说明。程序检查函数名，把 JSON 参数交给本地函数，再用 `tool_call_id` 将计算结果与请求配对。第二次请求带上完整对话，模型据此组织答案。

当前示例只处理一次工具调用。模型可能提取错误参数或换算错误，请核对三段输出。练习时可把问题改为 3.3 V 和 330 Ω，先手算再运行。

## 从电流、功率和电阻工具中选择一个

运行 `.\.venv\Scripts\python.exe multi_tool_demo.py`，每次输入一道题。试试“12 V 加在 2200 Ω 电阻上，电流是多少 mA？”和“电压 12 V，电流 2 A，直流功率是多少？”。检查模型分别选择了 `current_amps` 和 `calculate_power`，答案分别约为 5.45 mA 和 24 W。

示例只向模型发送工具说明。Python 根据注册表查找函数，每次运行最多执行一次工具调用。

## 让模型连续使用工具

启动 Ollama，在 PowerShell 中运行 `.\.venv\Scripts\python.exe agent_loop.py`。输入“一个 12 V 电源连接 2200 Ω 电阻，请先计算电流，再根据电流计算功率。”

观察 [Agent Loop](agent_loop.py) 的终端输出。第一轮应由 `current_amps` 求出约 0.005455 A，第二轮应把未经舍入的电流交给 `calculate_power`，第三轮给出约 65.45 mW 的功率。实际调用顺序和参数由模型决定，可用 P = U²/R 独立复核。

每次运行处理一个问题，默认最多请求模型 5 次。每轮可处理多个独立工具请求。模型直接回答或追问时结束，最后一轮仍请求工具时停止并报错。

工具参数、工具名或数值错误会以带原调用 ID 的 `{"error": "..."}` 消息反馈给模型。失败后的下一批工具请求算一次重试，每个任务默认最多重试 2 批，成功后不重置。追问不消耗重试次数。模型负责提出修正，程序不会替用户猜测缺失的工程参数。网络故障不自动重试。

## 离线运行自动化测试

在项目根目录执行。首次安装开发依赖通常需要联网，运行测试无需启动 Ollama。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -v tests/test_tools.py::test_current_amps
.\.venv\Scripts\python.exe -m pytest -v tests/test_dispatch.py
.\.venv\Scripts\python.exe -m pytest -v -s tests/test_agent_loop.py::test_current_then_power
.\.venv\Scripts\python.exe -m pytest -v -s tests/test_recovery.py::test_fix_resistance
.\.venv\Scripts\python.exe -m pytest -q
```

[工程工具测试](tests/test_tools.py) 检查公式、单位和输入边界。[分发测试](tests/test_dispatch.py) 用固定请求验证工具选择、返回字段和异常，不评价模型能否读懂自然语言问题。

[循环测试](tests/test_agent_loop.py) 使用标准库 Mock 替换模型回复。连续调用用例保留真实工具，检查每轮消息、工具编号和计算结果。

[开发记录](PROGRESS.md) · [MIT 许可证](LICENSE)
