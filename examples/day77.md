# Day 7.7 · Checkpoint 与任务恢复

把 Day 7.6 的增益 10 项目分成两个 Python 进程来完成。先想一个问题。假如 ngspice 已经生成文件，Agent 在收到回包前退出，再次启动时能直接重发请求吗？

## 1. 先看两列数据

`runs.status` 记录一次运行如何结束。进程被强制终止时，可能来不及写入终态。`checkpoints.stage` 记录最近一次提交到 SQLite 的执行阶段。两条运行即使都显示 running，恢复决定也可能不同。

| stage | 已提交的事实 | 接续行为 |
| --- | --- | --- |
| ready | 已绑定项目修订 | 从模型规划开始，可能重新查表 |
| lookup_done | 查表结果与修订一致 | 重验本地手册，执行估算，再仿真 |
| estimate_done | 已核验理论值 | 重验来源，重算核对理论值，再仿真 |
| spice_unknown | 已进入发送窗口 | 可能尚未发送，也可能已经完成，禁止自动重放 |
| verified | 测量和报告信息已随终态提交 | 查看原报告 |

先确认没有后继运行。若 resumed_by 有值，沿这个 ID 查看最新进度。旧版 SQLite 轨迹和 JSONL 缺少发送前的提交保证，不能据此恢复。

## 2. 在估算完成后主动暂停

在仓库根目录，沿用 [Day 7.6](day76.md) 的本地 PDF、参数表、Ollama、MCP、TI 模型与 ngspice 环境。新建默认项目，避免改变已有的增益 20 设计。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.projects create "检查点练习"
$projectId = Read-Host '输入新项目 ID'
$env:AUTOENG_NGSPICE = (Get-Content .venv/ngspice.txt -Raw).Trim()
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent "验证项目" --project $projectId --pause-after estimate --trace --jsonl
$LASTEXITCODE
```

看到「已按要求暂停」和恢复 ID 后，预期退出码为 2，表示 partial。记录这个 run_id。这里已经完成 1.2 MHz ÷ 10 = 120 kHz 的理论估算，还没有发出仿真。只想正常运行并保留恢复能力时，把 `--pause-after estimate` 换成 `--checkpoint`。也可以在新实验中试 `--pause-after lookup`。

## 3. 在另一个 PowerShell 窗口只读检查

进入同一仓库根目录，使用相同缓存目录。默认数据库为 `.autoeng-cache/history.sqlite3`。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.checkpoints
$runId = Read-Host '输入刚才暂停的运行 ID'
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.checkpoints --run-id $runId
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.history --run-id $runId
```

核对项目 ID、修订号、partial、estimate_done 和空的 resumed_by。观察 lookup_done → estimate_done → partial。查表也有 dispatch，判断是否已发送仿真时要看服务名。若看到 spice_unknown，请停在这一步，核对原运行轨迹、服务日志与 reports 下对应运行目录。仅凭文件存在或缺失都无法确认这次请求的结果。

## 4. 从安全阶段接续

确认原进程已停止。下面的命令会真正调用仿真器。恢复使用原项目与修订，不再传问题、项目或会话参数。修订变化、证据丢失或不一致都会阻止使用原进度继续仿真。

```powershell
$env:AUTOENG_NGSPICE = (Get-Content .venv/ngspice.txt -Raw).Trim()
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent --resume $runId --trace --jsonl
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.checkpoints --run-id $runId
$childId = Read-Host '输入 resumed_by 显示的新运行 ID'
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.history --run-id $childId
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.checkpoints --run-id $childId
```

本机实测子运行的关键事件为 restored → spice_unknown → dispatch → received → completed。子运行没有 model 事件，没有再次分发查表请求。宿主重新解析本地资料并核算，沿用原有工具调用和结果校验。ngspice 得到 142.248 kHz，较理论值高约 18.54%。报告属于子运行，父运行仍为 partial。

## 5. 顺着代码读一次事务

1. 在 [Task.advance](../src/autoeng_agent/core/mcp_loop.py) 找到 `await self.advance("spice_unknown")`。它位于仿真调用之前。若改成回包后才记录，断电可能让数据库仍停在 estimate_done。
2. 在 [record_trace](../src/autoeng_agent/trace_store.py) 看 `flush`。emit 先把事件放进队列。flush 再排入一个 Future。消费者逐条等待写事务完成，走到 Future 才通知调用方。写入方提前退出时，等待方会报错，阻止发送。
3. 在 [commit_stage](../src/autoeng_agent/checkpoints.py) 看条件 UPDATE。只有阶段符合预期且没有子运行时，更新才能影响一行。恢复时还会在写事务内再次检查父记录。[表结构](../src/autoeng_agent/database.py) 对 parent_id 加唯一约束，两个接续者无法都成功。已被接续的旧进程也无法越过下一道检查点。
4. 在 [测试](../tests/test_checkpoints.py) 中搜索 `os._exit`。测试使用真实 SQLite 和独立进程，模拟工具传输。对比在 estimate_done 和 spice_unknown 提交后强制退出时的恢复结果。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_checkpoints.py -q
```

这套机制只保护显式开启检查点的 LM358B 固定工况验证链。它保留项目修订与进度，不保存 Python 调用栈，也不会恢复聊天上下文。即使在提交 spice_unknown 后、真正发送前退出，程序也会保守拒绝重发。另起一次全新的验证仍可能重复计算，跨请求去重留到 Day 7.8。
