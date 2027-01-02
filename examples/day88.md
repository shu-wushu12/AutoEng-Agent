# Day 8.8 · Workflow 超时控制、异常恢复与执行可靠性

## 1. 一个容易出错的判断

双 RC 实验中，A 已完成，B 等待 2 秒还没有返回。此时宿主能确定的只有“还没收到可用结果”。B 可能还没连接服务，也可能已经写完报告。前者可以继续执行，后者需要先核对分发记录。

本阶段把问题分成两层。[调度器](../src/autoeng_agent/core/scheduler.py) 判断何时停止等待，[RC 批次检查点](../src/autoeng_agent/rc_checkpoint.py) 判断下次能否重新发出请求。原有 LM358B 项目检查点仍由 Day 7 的模块管理。

## 2. 跟踪两个时钟

[rc_batch.py](../src/autoeng_agent/rc_batch.py) 默认每步 60 秒，调度循环总预算 300 秒。每次调用 schedule 时只计算一次截止时间。

```python
loop = asyncio.get_running_loop()
deadline = None if workflow_timeout is None else loop.time() + workflow_timeout
```

loop.time() 使用事件循环的单调时钟，适合计算经过时间。假设批次起点为 100，总预算为 5 秒，截止时间就是 105。如果 A 完成时读数为 103，B 只剩 2 秒。并发时两个分支共享同一条时间轴。

```python
remaining = None if deadline is None else max(0, deadline - loop.time())
done, _ = await asyncio.wait(active, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
```

- wait 超时返回空的 done，不会替调用者取消任务。调度器停止补位，在 finally 中取消、等待并核对剩余任务，保留已经完成的结果。总超时导致的取消记为 workflow_timeout，未启动的节点跳过。
- 每个步骤在 invoke 内使用 `async with asyncio.timeout(step_timeout)`。本步骤预算耗尽时，内部取消在上下文外转成 TimeoutError，记录 step_timeout。若总预算仍有剩余，独立分支可以继续。
- 外部取消仍向调用方抛出 CancelledError，CLI 对 Ctrl+C 使用退出码 130。工程错误可以隔离，意外程序异常继续抛出。
- 两种超时都是协作式的。批次预算从进入调度循环开始，不包含之前的检查点装载与复核。任务退出、进程关闭和等待数据库写入结束可能使实际耗时超过设置值。内部 MCP 请求和 ngspice 也有各自的限制，增大外层预算不会覆盖它们。

## 3. 读懂重试边界

在 _measure 中，只有进入 MCP 会话前遇到 MCPTransientError 才等待 0.2 秒并额外尝试一次。两次连接共享该步的时间预算。连接成功后即使回执丢失，也不会重新发送仿真。程序错误、错误参数和不完整报告都不能靠重复执行掩盖。

真实短超时实验发现，取消 MCP 初始化时，读取协程可能在管道关闭后才收到消息，SDK 会抛出 ExceptionGroup。代码只在整组均为已知管道资源异常、且任务正被取消时恢复取消语义。若错误组中还有其他异常，继续抛出，方便定位程序错误。

## 4. SQLite 如何避免重复分发

显式加 --checkpoint 后，程序在缓存目录中创建 rc_batches.sqlite3。表 rc_steps 以批次 ID 和步骤 ID 为联合主键。只有两个产生报告的步骤需要持久化，compare 每次从复核后的测量重新计算。

| 持久化阶段 | 表示什么 | --resume 行为 |
| --- | --- | --- |
| ready | 尚未领取，未分发 | 可以领取并执行 |
| spice_unknown | 已领取，可能已经产生副作用 | 拒绝整批自动恢复，提示对应报告 ID |
| verified | 已保存核验后的回包及摘要 | 复核工况、数值、路径和文件摘要，恢复为 succeeded |

阅读 claim 中的条件更新。只有处于 ready 且报告 ID 为空的行能被领取，事务提交后才允许 dispatch。两个恢复进程同时读取旧状态时，只有一个能成功更新同一行。该防护按步骤生效，不提供全批次排他锁。

```text
ready → 领取并提交 spice_unknown → 请求 SPICE → 核验回包与文件 → 提交 verified
```

若进程在领取后、真正发出请求前退出，仍然会留下 spice_unknown。这种保守取舍能避免因重试产生重复副作用，也可能需要人工核对一次实际没有发出的请求。

_write 使用 to_thread 将 SQLite 写入和文件摘要计算移出事件循环。取消等待不能强行终止已经运行的线程。shield 保护写入任务，外层收到取消后先等待该任务结束，再继续传播取消。恢复时按数据库实际提交的状态判断。

## 5. PowerShell 实验

在仓库根目录执行，使用已有 ngspice 配置。--run 会产生真实文件。第一条命令生成新的批次 ID，请保留输出首行。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.rc_batch --run --checkpoint --jobs 1 --workflow-timeout 2 --trace
$LASTEXITCODE
```

本机一次实际运行中，A 测得 159.15814 Hz，B 在启动期间超时，退出清理后总耗时 2.370 秒。机器负载会影响超时发生的位置，2 秒不保证每次都停在同一阶段。

```powershell
$batch = Read-Host '输入上一步的 RC 批次 ID'
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.rc_batch --run --resume $batch --trace
```

同一缓存目录下，本次恢复只执行 rc_b 和 compare，A 沿用原报告，B 测得 79.578258 Hz，A/B 为 2.00002。再次恢复只执行 compare。若看到 spice_unknown，先检查报告 ID 对应的目录及运行记录。不要手动改回 ready。新建批次会触发新测量，不能用于证明原请求没有执行。

对照单步超时实验：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.rc_batch --run --jobs 1 --step-timeout 0.4 --trace
```

本机 A 与 B 各自超时，compare 因依赖失败跳过。退出码 0 表示 completed，2 表示 partial 或命令参数错误，1 表示 failed 或恢复被拒绝。根据输出区分具体原因。

## 6. 复现实验与代码审查

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_workflow_recovery.py tests/test_concurrency.py tests/test_scheduler.py -q
```

[恢复测试](../tests/test_workflow_recovery.py) 使用受控等待覆盖两级超时、外部取消、抢占、缺行、回执丢失及完整性检查。设置 AUTOENG_NGSPICE 后还会测试真实报告复用，并破坏临时测试目录中的 CSV 和数据库回包验证拒绝恢复。另一次本机实验在真实 B 报告生成后注入回执丢失，恢复被拒绝，分发总次数保持 2。

摘要用于发现意外损坏，不能防止有权限同时篡改本地数据库和报告的人重新计算摘要。当前只支持内置双 RC 工作流，未实现通用工作流迁移、对未知结果的自动认领或跨主机调度。

## 7. 面试与练习

- 若两个任务并发各执行 3 秒，总预算 4 秒，为什么不应把它们累加成 6 秒？
- 如果先调用工具再记录 spice_unknown，中间突然断电会有什么后果？
- 假设 B 的报告文件已经存在，为什么还需要原工况、运行 ID、可验证回包和文件摘要？
- 下一步建议建立固定的工作流回归评测，分别统计正常完成、部分完成、拒绝重放、耗时和恢复后新增的分发次数。
