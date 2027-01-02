# Day 8.4 · Planner / Executor 架构

> 本文记录 Day 8.4 的实现。[Day 8.5](day85.md) 已将 plan_results 的产物推断和 sent 标记改为按步骤 ID 管理的 StepRun，当前版本通过 self.steps.ready_steps() 获取就绪步骤。

## 1. 先想一个具体问题

用户要求仿真 LM358B 同相增益 10 的带宽。如果模型第一轮就要求运行 SPICE，谁有权拒绝？如果完全跳过聊天模型，谁来选工具、传参和检查测量值？

Day 8.3 的 Plan 可以回答“哪一步已就绪”。当时 Task 还同时负责模型提示、工具调用、证据保存和报告检查。今天把仿真执行逻辑抽出来，让两种调用方式遵守同一套规则。读完后，你应该能沿着代码解释为什么三步任务只需要两次 MCP 分发。

```text
问题 → plan_question → PlannedSimulation(goal, plan)
                               │
             ┌─────────────────┴──────────────────┐
     默认 agent_loop → Task.step         --run-plan → run()
             └─────────────────┬──────────────────┘
                     SimulationExecutor.step
                               ↓
                检查依赖和参数 → 执行 → 核验产物
                               ↓
                   下一步 / 暂停 / 返回答复
```

## 2. 先跑 Planner，观察它交付什么

在项目根目录执行。第一条 Python 命令只生成计划，后面的执行实验会启动 MCP 服务并写报告。

```powershell
$q = '请查阅 LM358B 官方数据手册，估算增益为 10 的同相放大器闭环带宽，再使用 SPICE 验证，并分析理论与仿真的偏差。'
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.plan $q
```

打开 [plan.py](../src/autoeng_agent/plan.py)，从 plan_question 开始读。

1. is_simulation 识别仿真意图。parse_experiment 解析型号、增益或 RC 参数。有意图并不保证工况受支持。
2. 如果解析器给出错误字符串，Planner 抛出 ValueError。[入口](../src/autoeng_agent/core/mcp_loop.py) 在连接服务前将它转为 unsupported。
3. PlannedSimulation 把已解析的 goal 和它对应的 plan 交给执行器。这里选用规则式规划，适合工具、工况和先后关系都明确的任务。

```python
@dataclass(frozen=True)
class PlannedSimulation:
    goal: Goal | tuple[float, float]
    plan: Plan = field(init=False)

    def __post_init__(self):
        object.__setattr__(self, "plan", simulation_plan(self.goal))
```

- `|` 表示两种可能的类型。RC 用两个浮点数表示 Ω 和 F。类型注解方便阅读，运行时还要检查实际值。
- `field(init=False)` 让自动生成的构造函数只接收工况。调用者无法通过第二个构造参数塞入另一份计划。
- `__post_init__` 在工况赋值后运行。冻结的数据类禁止普通字段赋值，所以这里用 object.__setattr__ 写入派生字段。冻结只限制外层字段，不能替代输入验证。
- 外部 JSON 仍可用 `python -m autoeng_agent.plan --load examples/day83.json` 校验。执行入口只接受内置单工况。

## 3. 跟踪执行器的每一次状态变化

打开 [executor.py](../src/autoeng_agent/core/executor.py)。构造函数为每次运行创建独立状态，_select_tools 按计划核对服务归属。下面这两行决定下一步。

```python
ready = self.plan.ready_steps(self.plan_results())
return ready[0] if ready else None
```

plan_results 用步骤 ID 标记已核验的产物。把字典传给 ready_steps 时，迭代字典得到的是键。DAG 根据已完成的 ID 判断依赖。只有拿到就绪步骤，才取第一个。当前模板每次至多有一个就绪步骤。

| 已有产物 | 下一步 | 在哪里执行 | 成功后增加什么 |
| --- | --- | --- | --- |
| 只有用户工况 | lookup_01 | datasheet MCP | 经过来源和条件检查的 GBW 证据 |
| lookup_01 | estimate_01 | Python 宿主 | 1.2 MHz ÷ 10 = 120 kHz |
| lookup_01、estimate_01 | simulate_01 | spice MCP | 核验测量值和文件后确认报告 |
| 全部完成 | 无 | 宿主 | 结束本次运行 |

在 step 中，resolve_inputs 只取当前步骤实际引用的产物。模型给估算和仿真传入的参数均须为 `{}`。宿主从证据中取页码、行号和文件指纹，连同估算值传给 SPICE。这样模型即使猜到正确的 120 kHz，也不能据此跳过查表。

## 4. 对照两种执行方式

使用项目已有的 ngspice、手册缓存和 Ollama 环境。直接执行跳过聊天模型，查表仍可能需要嵌入服务。两次独立运行会分别生成报告。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent $q --run-plan --trace --sqlite
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent $q --trace --sqlite
```

直接执行时先看这三行。前面列出的所有服务工具只是可用清单。

```text
计划步骤 lookup_01 → mcp_lookup_datasheet
计划步骤 estimate_01 → estimate_bandwidth
计划步骤 simulate_01 → mcp_simulate_lm358b_amplifier
```

在 run 中找到以下代码。

```python
arguments = json.dumps(dict(current.arguments), ensure_ascii=False)
_, answer = await self.step({"name": current.tool, "arguments": arguments})
if answer is not None:
    return answer
```

1. 把只读参数映射转换成普通字典，再序列化成工具协议使用的 JSON 字符串。
2. await 等待这一步完成。step 返回两个值，默认模型路径需要工具回执，直接执行只需要最终答复，用下划线接收未使用的回执。
3. answer 有值就停止，包括请求暂停、证据不足和部分完成。否则重新查询就绪步骤。循环次数由计划长度限制，避免没有进展时一直运行。

本机实测 LM358B 约 142.248 kHz，比单主极点估算高 18.54%。这是特定模型和负载条件下的测量，不能据此判断实物合格。默认模型路径这次请求了三次动作，路由器只分发查表和仿真两次。直接执行没有聊天请求，仍需要两次 MCP 调用。只读操作发生重试时分发次数可能增加。

## 5. 动手验证与代码审查

先预测 RC 会有几步，再运行。第二个实验将增益改为 20，只运行规划器，观察工况拒绝信息。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent '仿真 RC 低通，R=1kΩ，C=1uF' --run-plan --trace
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.plan ($q.Replace('10','20'))
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_mcp_loop.py tests/test_checkpoints.py -k 'run_plan or planner or executor' -q
```

RC 的原题已经给出两个必要参数，直接进入 simulate_01。本机测得 159.15814 Hz。可以用 1/(2πRC) 估算并比较。第 2 条命令预期以错误码退出。

- [调用边界测试](../tests/test_mcp_loop.py) 检查越序请求、直接执行跳过 chat、SPICE 离线和回执丢失。对照 test_executor_cannot_retry_lost_reply，思考为何在 await dispatch 之前设置 sent。如果工具已经写完文件但回复超时，等待返回再标记就太晚了。
- [检查点测试](../tests/test_checkpoints.py) 从 lookup_done 或 estimate_done 恢复。先复核本地手册，必要时重新计算估算，再由 run 选择剩余步骤。spice_unknown 表示分发结果不确定，禁止自动重放。进程内 sent 无法代替数据库里的检查点和请求 ID。
- 直接执行支持显式仿真问题、验证项目及恢复。直流、单独查表和查看项目保留原入口。普通重复运行命令仍会创建新任务，项目验证需使用相同的请求 ID 才能复用已核验结果。

## 6. 面试练习与下一步

用一分钟讲清楚“谁提议、谁授权、谁确认完成”。默认模式由模型提议工具，直接模式由宿主读取计划。两者经过同一执行器检查依赖和参数。只有工具回执和报告通过核验，宿主才确认成功。

思考题：如果增加第二个 RC 分支，两个分支都产出 report，为什么当前 plan_results 可能把两步都标成完成？沿着 report_verified 追踪一次。下一阶段建议学习按步骤 ID 隔离状态和结果，再讨论多分支执行。
