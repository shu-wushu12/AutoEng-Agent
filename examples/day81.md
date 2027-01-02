# Day 8.1 · Workflow 工作流与任务规划基础

本节使用开发源码。已发布的 v0.5.0 没有 workflow 入口。目标是先预测某项工程任务需要哪些步骤，再用执行记录验证预测。

## 1. 先在纸上列出输入和输出

假设用户要求验证 LM358B 同相增益 10 的闭环带宽。先写下三个问题。

1. 只有型号和增益时，能否直接给出理论带宽？
2. 已拿到带有出处的典型 GBW，哪一步可以在本地完成？
3. 已有理论带宽，哪项数据还必须通过仿真才能获得？

这里的目标是一个可核验的报告。工作流规定如何从输入走到目标。计划列出针对这次工况的步骤。运行时，模型提出工具请求，Python 宿主检查条件，工具结果通过核验后才形成下一步可以使用的产物。轨迹记录本次实际发生的事件。

## 2. 离线预览两份计划

在仓库根目录运行。沿用开发环境的可编辑安装，无需启动 Ollama、MCP 和 ngspice。若只有发布版，在源码根目录先用开发环境执行 `python -m pip install -e .`。

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -X utf8 -m autoeng_agent.workflow
& $py -X utf8 -m autoeng_agent.workflow "仿真 RC 低通，R=1kΩ，C=1uF"
& $py -X utf8 -m autoeng_agent.workflow "仿真 LM358B 同相增益 20 的带宽"
$LASTEXITCODE
```

前两个命令显示计划，第三个命令应拒绝并返回 2。增益 20 超出当前仿真模板。预览只检查问题与计划，无法确认本机模型、资料、服务或仿真器是否可用。成功预览也不会生成报告、轨迹或检查点。

| 工具 | 执行方 | 输入 | 成功产物 |
| --- | --- | --- | --- |
| mcp_lookup_datasheet | datasheet 服务 | 固定工况对应的手册问题 | evidence，带出处的典型 GBW |
| estimate_bandwidth | Python 宿主 | 工况与 evidence | estimate，理论带宽 |
| mcp_simulate_lm358b_amplifier | SPICE 服务 | 工况、evidence、estimate | report，通过核验的仿真报告 |

对于 1.2 MHz 的典型 GBW，单主极点近似给出 1.2 MHz ÷ 10 = 120 kHz。仿真测量值需要实际工具回包。最后一步依然需要查表证据，宿主会把来源摘要、页码和行号随估算交给 SPICE 服务。

RC 低通只暴露一个 MCP 工具，内部仍有计算、扫频、绘图和核验。步骤数量取决于当前层级如何划分工作。

## 3. 用 Python 手动推进一次

打开 [workflow.py](../src/autoeng_agent/workflow.py)。Step 是不可变的数据类，描述一个工具的执行方、所需输入和输出。AMPLIFIER 是三个步骤组成的元组。LOW_PASS 只有一个元素，结尾的逗号让 Python 把它识别为元组。

```powershell
@'
from autoeng_agent.workflow import AMPLIFIER, next_step

available = {"goal"}
for result in ("evidence", "estimate", "report"):
    step = next_step(AMPLIFIER, available)
    print(sorted(available), "->", step.tool)
    assert result == step.output
    available.add(result)
print("done", next_step(AMPLIFIER, available))
'@ | & $py -X utf8 -
```

集合只用于表达有哪些产物。上面的 add 是纸上推演，无法生成真实证据。执行时 [Task.needed](../src/autoeng_agent/core/mcp_loop.py) 从 self.evidence、self.estimate 和 journal.report_verified 推导集合。进度不依赖模型声称的完成情况，也不另存一个可能与检查点冲突的计数器。

Day 8.1 最初按声明顺序扫描步骤。当前源码的 next_step 已委托给 [Day 8.2 的 WorkflowDAG](day82.md)，Step 的定义也已移到 [dag.py](../src/autoeng_agent/dag.py)。上面的调用方式仍然有效。理解最初的线性版本时，可以按下面三步推演。

1. all 逐项检查输入名，缺失输入时拒绝错误的状态。
2. continue 跳过已有产物的步骤。遇到未完成的步骤时，any 检查后面是否出现了越序产物。
3. 返回第一个待执行步骤，所有产物齐全时返回 None。部分完成或失败由 Agent Loop 单独处理。

将集合改成 `{"goal", "estimate"}`，单独运行 `next_step(AMPLIFIER, available)`。此时缺少 evidence，预期抛出 ValueError。比较模型提前请求仿真的情况，后者会在 Task.step 收到工具参数错误反馈，提前请求不会被分发。

## 4. 用真实轨迹验证计划

以下命令需要 [MCP 实验环境](mcp/README.md) 和本地工程资料，会执行一次新的真实仿真并生成报告。若已在 PATH 中配置 ngspice，可省略路径设置。

```powershell
$env:AUTOENG_NGSPICE = (Get-Content .venv/ngspice.txt -Raw).Trim()
& $py -X utf8 -m autoeng_agent.mcp_agent --trace --sqlite
$runId = Read-Host '输入这次输出的 SQLite 运行 ID'
$record = & $py -X utf8 -m autoeng_agent.history --run-id $runId | ConvertFrom-Json
$record.events | Where-Object { $_.event -in 'requested','dispatch','feedback','received','completed' } | Format-Table seq,event,service,tool
```

对照 [agent_loop](../src/autoeng_agent/core/mcp_loop.py) 与 [Router.dispatch](../src/autoeng_agent/mcp_router.py)。requested 记录模型提出的动作，dispatch 记录路由器准备向服务分发的尝试，received 表示收到了回包。业务核验在回包后进行。检查最终状态和报告时不能只数事件。

本机正常增益 10 案例为三次请求、两次外部分发。估算在宿主完成。若模型第一轮直接请求仿真，纠错后可以出现四次请求、两次分发。若查表暂时失败，重试可能增加分发次数。从 Day 7 的检查点恢复时，还可能复核本地证据、由宿主直接继续，跳过模型请求。

下面是 [MCP 评测脚本](../evals/mcp_release.py) 复测时的三条记录。故障由脚本在工具边界注入，表中每一项分发表示一次尝试。

| 同一份 LM358B 计划 | 模型请求数 | MCP 分发顺序 | 终态 |
| --- | ---: | --- | --- |
| gain10 正常 | 3 | 查表 → 仿真 | completed |
| read_retry 首次查表暂时失败 | 3 | 查表 → 查表 → 仿真 | completed |
| no_spice 仿真服务离线 | 2 | 查表 | partial |

建议先遮住终态一列，解释为什么后两行仍然符合工作流。只读工具重试由路由器负责，模型没有多发一次请求。离线时宿主可以完成理论估算，但不能声称获得测量值。

## 5. 离线测试和复盘

```powershell
& $py -X utf8 -m pytest tests/test_workflow.py tests/test_mcp_loop.py -q
```

在 [预览测试](../tests/test_workflow.py) 中看空目录子进程，在 [执行测试](../tests/test_mcp_loop.py) 中搜索 test_workflow。一个用例让模型先越序，再按正确顺序执行。另一个在报告已核验后再次调用同一 Task，检查 SPICE 服务只收到一次请求。

本阶段只实现两种线性仿真计划。直流会话的 plan_dc、单独查表和项目修订继续使用原路径。新任务的重复请求保护仍由 [Day 7.8](day78.md) 提供。复盘时画出 evidence → estimate、evidence → report、estimate → report 三条关系，想一想只记录“上一步是谁”会丢掉哪条依赖。这是 Day 8.2 学习有向无环图的起点。
