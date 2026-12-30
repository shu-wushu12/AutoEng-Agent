# Day 5.8 · 用本地 Agent 调用 SPICE

## 1. 先独立检查仿真环境

Windows 用户可双击根目录下的 run_experiments.cmd。它用项目 .venv 运行 Day 5.7，不需要 Ollama。在仓库根目录运行以下命令也能分别复现实验一和二。

```powershell
.\.venv\Scripts\python.exe -c "from examples.spice.lm358b_gain import measure; a=measure(); print(a.dc_gain, a.sweep.interpolated_hz)"
.\.venv\Scripts\python.exe -c "from examples.spice.lm358b_gain import measure; a=measure(); b=measure(external_load=False); print(a.sweep.interpolated_hz, b.sweep.interpolated_hz)"
```

原先直接输入 python 可能启动系统解释器，提示找不到 autoeng_agent。用 `.\.venv\Scripts\python.exe -c "import sys; print(sys.executable)"` 检查。开发环境需安装 `python -m pip install -e ".[dev]"`。重建虚拟环境后，将下方路径换成实际安装位置，重新保存本机配置。

```powershell
Set-Content .venv/ngspice.txt -Encoding utf8 -Value 'E:\Tools\ngspice-47\Spice64\bin\ngspice_con.exe'
```

程序路径按显式 executable、AUTOENG_NGSPICE、当前虚拟环境根目录的 ngspice.txt、PATH 依次查找。系统 PATH 不需要修改。只使用自己信任的虚拟环境。需要本地 [TI 模型](lm358b.md) 和 [Day 4 数据表](lm358b_gain.md)。

## 2. 启动真实模型

先启动 Ollama，确认聊天模型 qwen3.5:4b、向量模型 qwen3-embedding:0.6b 已安装。LM358B Agent 每次从 .autoeng-cache/lm358.pdf 构建知识卡，复用本机 FAISS 缓存。运放实验需 .autoeng-cache/day56/slom472.zip。RC 无需 PDF 和 TI 模型。

```powershell
$env:AUTOENG_LOG_LEVEL = 'INFO'
.\.venv\Scripts\python.exe -m autoeng_agent
```

每次启动输入一个问题。FAISS 可能先尝试优化版本再回退到基础版本，检查日志有无成功加载。

- 请仿真验证 LM358B 同相放大器增益为 10 的闭环带宽，生成工程报告。
- 仿真 RC 低通，R=1kΩ，C=1uF
- 仿真 RC 低通，R=100Ω，C=1nF

每次成功生成 report.md、bode.png 和 sweep.csv，终端打印报告路径。实验只覆盖已验证的双电源增益 10 电路和理想空载 RC。RC 按 R、C 顺序输入，支持 1kΩ、100Ω、1uF、100nF 等工程写法。遇到其他工况请先检查提示，不能将固定电路结果外推。

## 3. 顺着一轮 Function Calling 阅读

1. [loop.py](../../src/autoeng_agent/core/loop.py) 根据原题选择本任务的注册表。普通带宽估算仍走原有两步。仿真任务单独启用工具，在新任务中重新创建状态。
2. [simulation.py](../../src/autoeng_agent/tools/simulation.py) 的 schema 描述函数名、用途和 JSON 参数。模型只能看到说明。Python 端还持有实际函数和结果字段名。
3. 模型返回的 tool_calls 包含 ID、函数名和 JSON 字符串 arguments。[registry.py](../../src/autoeng_agent/tools/registry.py) 查白名单、解析 JSON、用 signature.bind 核对缺参和多参，再调用 handler(**args)。参数类型、物理范围、原题一致性和依赖顺序仍由处理函数验证。
4. 循环把中间结果作为 role=tool 消息返回，tool_call_id 对应原请求。失败可修正时同样返回反馈。最后一步由 Python 直接从证据和测量结果生成报告，不允许模型改写结果。

## 4. 三轮运放实验

| 轮次 | 工具与参数 | 保存在 Python 端的内容 |
| --- | --- | --- |
| 1 | lookup_datasheet，LM358B / GBW / typ | 25°C 的唯一证据行、来源和页码 |
| 2 | estimate_bandwidth，空对象 | 核对过的 1.2 MHz、增益 10 和 120 kHz 估算 |
| 3 | simulate_lm358b_amplifier，空对象 | 直流工作点、通带、交点、偏差、图和 CSV |

模型不能提交可执行文件、网表、库文件或自报的 GBW。Python 从包中读取固定网表，校验本地 TI 模型并在临时目录中仿真。禁止将任意网表传给模型执行。±2.5 V、25°C、9 kΩ / 1 kΩ 反馈、外接 10 kΩ 的主实验结果约 142.248 kHz。相对单主极点理论值偏高约 18.54%，单独报告。没有用户设计容差时不下实物验收结论。

## 5. 观察错误恢复

RC 原题的电阻、电容先换算到 Ω、F。工具参数必须与这两个值完全一致。100 Ω 和 1 nF 对应约 1.592 MHz，超过初始 0.1 Hz 至 100 kHz 范围。遇到 out of interval 时仅在任务内标记允许扩大范围，模型收到反馈后须重新提交原参数。第二次使用 0.0001 Hz 至 1 GHz。程序不再扩展，也不会用理论值冒充测量值。默认总轮数 5、重试预算 2。

跳步、伪造参数和同轮批量请求都能触发纠正。缺少证据时停止；缺失模型、工作点失败或仿真器故障时明确报告失败并保留能核验的理论值。无有效测量就没有完整成功报告。

## 6. 分别验证控制流与真实仿真

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_simulation_agent.py -v
$env:AUTOENG_NGSPICE = (Get-Content .venv/ngspice.txt -Raw).Trim()
.\.venv\Scripts\python.exe -m pytest -q
```

新测试用 Mock 模拟模型调用顺序、知识库命中和仿真结果，检查真实分发、回执、参数验证及报告文件。原来的可选实机用例以 AUTOENG_NGSPICE 显式启用，安装位置文件不会自动启用这些测试。第 2 步用于单独观察真实 Ollama 和 ngspice 的协作。
