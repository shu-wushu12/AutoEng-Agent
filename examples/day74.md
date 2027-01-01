# Day 7.4 · 从一次真实 MCP 运行追到 SQLite

目标是能回答三个问题。模型请求了哪些工具？宿主实际发出了几次 MCP 请求？最后的状态与报告路径是否来自同一次经过核验的运行？

## 1. 先查历史

从项目根目录执行。查询入口以只读模式打开已有的 `.autoeng-cache/history.sqlite3`，无需启动模型、MCP 或仿真器。首次使用尚未建库时，先执行下节的记录命令。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.history --limit 5
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.history --status completed
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.history --stats
$recent = .\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.history --limit 1 | ConvertFrom-Json
$runId = ($recent | Select-Object -First 1).run_id
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.history --run-id $runId
```

如果使用自定义缓存路径，记录和查询都传入相同的 `--cache`。历史库以 run_id 标识单次运行。本节不会自动创建会话、业务任务或消息，所以 task_id 通常为空。

## 2. 记录一条新运行

第一条命令启用真实 ngspice。第二条使用默认 LM358B 任务，需要本地模型、TI 资料、索引和宏模型。每次执行会产生新运行和报告。

```powershell
$env:AUTOENG_NGSPICE = (Get-Content .venv/ngspice.txt -Raw).Trim()
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent --sqlite --jsonl --trace
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent "仿真 RC 低通，R=1kΩ，C=1uF" --sqlite --jsonl
```

Python 调用方也可以传 `await run_mcp_agent(question, sqlite=True, journal=journal)`。默认关闭 SQLite，原有 JSONL 独立可选。CLI 在写入成功后输出运行 ID。

本机 Qwen3.5:4B 的两次实测如下。耗时来自终态事件，包含服务启动和退出，不包括最后等待写入队列排空的时间。样本仅用于验证链路。

| 任务 | 事件数 | 耗时 | 结果 |
|---|---:|---:|---|
| LM358B 同相放大器增益 10 | 18 | 12140 ms | 理论 120 kHz，仿真 142.248 kHz |
| RC 低通 | 12 | 4172 ms | 插值 159.15814 Hz，passed |

## 3. 对照真实事件读代码

1. [mcp_agent.py](../src/autoeng_agent/mcp_agent.py) 解析开关。[run_mcp_agent](../src/autoeng_agent/core/mcp_loop.py) 选择 record_trace 或空上下文 nullcontext，二者共用同一个执行函数。
2. [RunTrace.emit](../src/autoeng_agent/core/reliability.py) 先给事件分配序号、UTC 与累计毫秒，再保存到内存。启用记录后，event_sink 把字典的浅拷贝和报告核验标记放入队列。JSONL 仍按原格式写入。
3. [record_trace](../src/autoeng_agent/trace_store.py) 用 asyncio.create_task 启动一个消费者。queue.put_nowait 由同一个事件循环调用。消费者按先进先出顺序获取事件，逐个 await asyncio.to_thread，SQLite 连接在单次工作线程调用内打开和关闭。线程之间不共享连接。
4. finally 在退出时放入 None 作为结束标志。排在它前面的事件先写完。shield 避免外层等待被取消时直接取消写入任务。外部取消仍向调用方传播，强制结束进程可能丢失尚未提交的事件。
5. [history.py](../src/autoeng_agent/history.py) 用 MAX(seq) 找到每次运行的最后一条事件。只有事件名与终态一致才统计 elapsed_ms。不要把所有事件的累计耗时相加。stats 按状态和最后一条事件的异常类别分组，measured 是具有完整耗时的样本数。中途恢复的 call_error 要在事件详情中查看。

观察 LM358B 的第 9、13、15 条 requested 事件。模型依次请求查表、估算带宽和仿真。只有查表和仿真出现 dispatch，因为 estimate_bandwidth 是宿主本地计算。retry 表示计划再尝试，真正发送次数要数 dispatch。turn 和 attempt 分别表示模型轮次和工具尝试次数，仅在原事件提供时填入。

## 4. 事务、故障和隐私

| 时机 | 一次事务提交的内容 |
|---|---|
| started | running 摘要和第一条事件 |
| 中间事件 | 当前这一条事件 |
| 终态 | 最后一条事件、运行状态、可选报告相对路径 |

版本 2 为 run_events 增加 turn、service、tool、attempt、error_type。版本 0 先建立会话结构，版本 1 直接增加字段。旧事件的新字段为空。事件名、服务、工具和异常类别均按允许列表筛选，未知标签映射为 unknown。SQLite 轨迹不保存原题、对话、原始参数、工具返回或异常正文。报告和数据库均为本地文件，仍应按工程资料管理。

报告路径只有在工程结果和三个文件归属通过宿主核验且本次运行完成后才保存。查询时不会重新验证磁盘文件。SQLite 锁等待上限为每次连接操作约 0.25 秒。写入失败会发出警告并停止本次数据库记录，内存和独立 JSONL 仍可使用。历史库中 running 只说明没有已提交的终态，可能仍在执行，也可能已经中断。不能据此自动重放仿真。

## 5. 动手实验与回归

把第一节查询出的运行 ID 用于下面的只读分析。统计时区分请求、实际发送和重试。

```powershell
$detail = .\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.history --run-id $runId | ConvertFrom-Json
$detail.events | Where-Object { $_.event -in 'requested','dispatch','retry' } | Format-Table seq,event,turn,service,tool,attempt
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_trace_store.py tests/test_database.py tests/test_mcp_loop.py
```

[故障测试](../tests/test_trace_store.py) 故意让终态 UPDATE 失败，重连后验证终态事件也被回滚。再看 [取消和降级测试](../tests/test_mcp_loop.py)，观察外部取消、总超时和部分完成的区别。

面试思考题：若工具已经生成文件，写库却在最后一步失败，为什么数据库回滚无法证明仿真没有发生？下一阶段再处理会话历史与模型上下文。
