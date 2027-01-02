# Day 8.6 · 多步骤任务调度与依赖执行

## 1. 先预测执行顺序

我们要验证一个工程问题。保持电容 1 µF 不变，电阻从 1 kΩ 增加到 2 kΩ，截止频率如何变化？由 fc = 1/(2πRC) 可知，理论比值 fc(A)/fc(B) = 2。用两次真实仿真的插值交点验证预测。

```text
rc_a  1 kΩ ── left  ─┐
                      ├─ compare  比较 A/B
rc_b  2 kΩ ── right ─┘
```

在仓库根目录打开 PowerShell。第一条命令只预览计划，第二条会启动两次 SPICE MCP 服务并写入两份报告。需要已有的 ngspice 配置，无需聊天模型或手册检索。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.rc_batch
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.rc_batch --run --trace
```

本机实际执行顺序如下。

```text
就绪 ['rc_a', 'rc_b'] → 执行 rc_a
就绪 ['rc_b'] → 执行 rc_b
就绪 ['compare'] → 执行 compare
```

A 为 159.15814 Hz，B 为 79.578258 Hz，使用未格式化的插值交点相除得 2.00002。测量来自离散扫频和插值，显示值经过舍入。两组均通过原有的 0.1% 容差检查。compare 只报告比值，未引入新的合格阈值。

## 2. 读代码，区分四种职责

| 文件 | 重点函数 | 要回答的问题 |
| --- | --- | --- |
| [rc_batch.py](../src/autoeng_agent/rc_batch.py) | comparison_plan | 要做哪些测量，比较时谁是分子？ |
| [plan.py](../src/autoeng_agent/plan.py) | resolve_inputs | 哪些前置步骤真正提供输入？ |
| [step_run.py](../src/autoeng_agent/core/step_run.py) | ready_steps、outcome | 现在能做什么，整个计划结束了吗？ |
| [scheduler.py](../src/autoeng_agent/core/scheduler.py) | schedule | 多个步骤都可运行时，先执行哪一个？ |

先看 comparison_plan。比较步骤用 `sources={"left": "rc_a", "right": "rc_b"}` 引用两个不同的 RC 步骤。它既要求两个步骤成功，又指定了数据的含义。若只写 depends_on，调度器会等待前置成功，但不会把报告传进 inputs。只用执行先后顺序判断分子和分母会导致结果随调度顺序改变。

## 3. 手动跟踪一次调度

[调度器](../src/autoeng_agent/core/scheduler.py) 的核心路径如下，省略了异常和日志分支。

```python
while run.outcome == "incomplete":
    ready = run.ready_steps()
    step = ready[0]
    key = step.step_id
    inputs = run.plan.resolve_inputs(key, run.results())
    run.start(key)
    result = await execute(step, inputs)
    run.succeed(key, result)
```

1. 每次循环先看全局状态。还有 pending 或 running 就是 incomplete。实际代码还会拦截重复调度和无法推进的状态。
2. 取 DAG 拓扑顺序中第一个就绪节点。这里采用稳定的串行策略。两个根节点同时就绪时，按它们在计划中的声明顺序选择。
3. resolve_inputs 从成功结果快照中按 ID 取值。第一次和第二次传入空字典，第三次传入 left 和 right 两份报告数据。
4. start 在等待工具前占用该步骤。execute 是作为参数传进来的异步函数。调度器控制先后顺序，回调决定执行仿真还是计算比值。
5. await 等待当前步骤返回，完成核验并写入结果后重新查询就绪节点。这里一次只运行一个步骤。
6. 所有步骤成功为 completed。全部进入终态但仅部分成功为 partial，没有成功步骤为 failed。对应 CLI 退出码分别为 0、2、1。查看退出码请在命令后运行 `$LASTEXITCODE`。

## 4. 为什么要分开报告目录

[SPICE 服务](../src/autoeng_agent/mcp_spice.py) 在启动时绑定 --report-id。两次测量都会写 report.md、sweep.csv 和 bode.png。_measure 每次创建独立 Router，用新的运行 ID 启动一个 SPICE 服务，写入各自的 reports/<运行 ID>/ 目录。服务退出后才启动下一组。代价是多一次进程启动。

单工况和批量入口共用 [execute_rc](../src/autoeng_agent/core/executor.py)，核验工况、测量、文件归属和完整性。验证失败的回包不能参与比较。批量入口固定为内置双 RC 计划，外部 JSON 仍只供校验和预览。批次的 StepRun 在内存中，没有接入跨进程检查点或请求去重。重复 --run 会发起新测量。

## 5. 失败实验与代码审查

本机注入 rc_a 工具错误，保留 rc_b 真实仿真，得到以下结果。

```text
rc_a failed ToolExecutionError
rc_b succeeded
compare skipped blocked_by:rc_a
工作流 partial
```

B 测得 79.578258 Hz，退出码 2。比较步骤没有输出比值。调度器对已识别的工程错误、超时和 I/O 错误调用 fail，StepRun 沿 DAG 跳过依赖分支。取消或意外程序错误则记录失败并重新抛出，停止调度。任何步骤都不会自动重放。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_scheduler.py tests/test_step_run.py tests/test_plan.py -q
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_scheduler.py -k continue_independent_branch -v
```

[测试](../tests/test_scheduler.py) 包含逆序声明、控制依赖、重复调度、取消和真实报告隔离。真实双 RC 用例需要 AUTOENG_NGSPICE 环境变量，未设置时会跳过。

## 6. 动手练习

- 对照 test_reversed_declaration_and_named_inputs，预测把 compare 声明在第一位、rc_b 放在 rc_a 前面时的执行顺序。为什么比值仍是 A/B？
- 给 rc_b 增加 `depends_on=("rc_a",)` 后，若 A 失败，B 和 compare 会怎样变化？尝试在独立测试中验证。
- 面试练习：用“两个步骤正在运行但就绪队列为空”解释为什么调度器需要单独判断工作流是否结束。

下一步可以研究限制并发数量、等待首个任务完成、取消时清理所有子进程，以及如何保持比较结果与完成顺序无关。
