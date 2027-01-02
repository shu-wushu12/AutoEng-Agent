# Day 8.7 · Asyncio 并发任务调度与资源管理

## 1. 从一个调度问题开始

Day 8.6 每次只取一个就绪步骤。设想 slow 和 fast 都能立即开始，child 只依赖 fast。若 fast 先完成，child 是否要等 slow？先运行[离线实验](concurrency_demo.py)，它用 sleep 模拟等待，无需 MCP、Ollama 或 ngspice。

```powershell
.\.venv\Scripts\python.exe -X utf8 examples/concurrency_demo.py
```

| 调度上限 | 设备名额 | 本机观察 |
| --- | --- | --- |
| 1 | 2 | slow 结束后才启动 fast |
| 2 | 2 | fast 先完成，child 在 slow 结束前完成 |
| 2 | 1 | 两个任务都已创建，同一时间只有一个占用设备 |

第二组说明完成一个就可以补位。第三组说明资源容量也会约束吞吐量。例子里的 async with equipment 在进入时获取信号量许可，离开时归还，包括抛出异常或收到取消时。信号量只约束共用该对象的协程，不能自动协调多个独立进程。

## 2. 沿着调度器读一轮

打开 [scheduler.py](../src/autoeng_agent/core/scheduler.py)，与 [StepRun](../src/autoeng_agent/core/step_run.py) 对照。

```python
ready = run.ready_steps()
slots = max_concurrency - len(active)
selected = ready[:slots]
```

- ready 只包含依赖成功且仍处于 pending 的步骤。
- active 是以 asyncio.Task 为键、step_id 为值的字典，跟踪已启动但尚未回收的任务。若上限为 2，且还有一个慢任务，就只剩一个名额。
- 切片在创建 Task 之前限制数量。大量步骤同时就绪时，暂未选中的节点继续保持 pending。真实双 RC 入口用这个上限控制服务数量。教学示例额外使用 Semaphore 演示设备共享。

```python
inputs = run.plan.resolve_inputs(key, run.results())
run.start(key)
task = asyncio.create_task(execute(step, inputs), name=key)
active[task] = key
```

调用 async def 定义的 execute 会产生协程对象。create_task 将协程交给事件循环调度，返回一个可以跟踪、等待和取消的 Task。name 便于调试。这里用字典维护归属关系，结果始终写回原步骤 ID。实际代码还处理了创建任务失败的情况。

```python
done, _ = await asyncio.wait(active, return_when=asyncio.FIRST_COMPLETED)
for task in done:
    finish(task)
```

迭代字典会得到键，因此 wait 收到的是 Task 集合。FIRST_COMPLETED 意味着至少一个任务完成就可以返回，同一轮可能返回多个。finish 从 active 移除任务，调用 task.result() 取回返回值或重新抛出异常。只有调度器修改步骤记录。其余任务保持运行，下一轮重新查询就绪步骤。

若这里直接 await gather 等待整组结束，child 会被无关的 slow 拖住。当前双 RC 的 compare 同时需要 A 和 B，因此仍须等待两者都成功。它按 left/right 引用取值，B 先完成也不会算成 B/A。

## 3. 取消和错误怎样处理

- 工程错误、超时与 I/O 错误写入 failed，StepRun 将依赖步骤标为 skipped。独立任务可以继续。
- 程序错误或取消向上抛出。finally 先对剩余任务调用 cancel()，随后 await gather(*active, return_exceptions=True)，等待各任务退出。星号把字典中的任务键展开成多个参数。最后逐个核对已完成和已取消任务，保留最初触发停止的异常。
- cancel 是请求协程在下一个取消点退出。调用方需要等待清理完成。每个 RC 子任务都在自己的 async with connect_mcp 中进入和退出会话，共享调度器不会代替它关闭 SDK 上下文。
- 取消不会回滚外部操作。工具已发出后可能已经写入文件，不能据此自动重放。本次分别在连接后、工具请求发出后取消真实双 RC 批次，均观察到两个 MCP 进程以 0 退出，事件循环没有其他未结束任务。该实验没有证明任意故障下所有后代进程都必定退出。

## 4. 真实双 RC 对照

在仓库根目录执行，沿用已有的 ngspice 配置。省略 --run 只预览。每次实际运行会创建两份独立报告。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.rc_batch --run --jobs 1 --trace
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.rc_batch --run --jobs 2 --trace
```

本机按 1、2、2、1、1、2 交错执行。perf_counter 统计整个批次，包括服务启动和关闭，不包括 Python 启动及最后的输出格式化。

| 上限 | 三次批次耗时（秒） | 中位数 |
| --- | --- | --- |
| 1 | 2.666、2.794、2.643 | 2.666 |
| 2 | 1.378、1.391、1.417 | 1.391 |

中位数之比约 1.92，耗时下降约 47.8%。六次比值均为 2.00002。这里同时等待两个独立的 MCP 子进程，计算和绘图在子进程中进行。并发收益随设备、启动开销和机器负载变化，不能推广到所有 Python 计算任务。

CLI 默认保持 1，只允许 1 或 2。调度器 API 接受正整数 max_concurrency。上限只在单次批次内生效。原有每步 60 秒外层超时继续适用，批次状态仍在内存中。未开放外部 JSON 自动执行。

## 5. 测试与练习

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_concurrency.py tests/test_scheduler.py -q
```

[并发测试](../tests/test_concurrency.py) 使用 Event 控制顺序，不要求固定加速比。test_newly_ready_child_does_not_wait_for_unrelated_slow_root 让 slow 等 child 发信号，若调度器等待整层完成就会超时。[真实双 RC 测试](../tests/test_scheduler.py) 在设置 AUTOENG_NGSPICE 时分别验证 1 和 2 两种模式。

动手练习：在示例副本中把 child 的依赖由 fast 改为 slow，预测第二组的执行顺序。面试时可以结合这个例子解释为什么 DAG 决定哪些任务能执行，调度器决定何时启动，信号量决定谁能占用稀缺设备。

下一步建议研究批次总时间预算与任务取消后的结果核对。
