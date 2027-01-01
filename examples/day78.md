# Day 7.8 · 持久化幂等性

学习目标是让同一条验证请求重复到达时，最多分发一次 SPICE，同时允许用户明确要求新的测量。先预测连续按两次回车、重新启动 Python、主动做第二组测量各该产生几份报告。

## 1. 分清三个 ID

| 标识 | 谁提供 | 什么时候改变 |
| --- | --- | --- |
| project_id | 项目模块 | 创建另一个项目时改变，同一项目可有多个修订 |
| request_id | 调用者 | 用户决定发起一次新的测量时改变，重试保持不变 |
| run_id | Agent | 每次实际启动或接续执行时改变，命中原结果不会新增数据库运行 |

同一个设计可以测两次。仅凭参数相同无法推断用户是否希望重测。首次提交前生成并保留请求 ID，网络失败时沿用它。ID 在同一 history.sqlite3 内区分大小写，长度 1 到 64，首字符为英文字母或数字，其余还可使用点、下划线和短横线。它会明文入库，不能用于保存凭据。

## 2. 第一次测量和重复提交

在仓库根目录沿用 [Day 7.7](day77.md) 的本地资料和仿真环境。先检查 Ollama 已启动且能列出 qwen3.5:4b。若服务使用了错误的模型目录，需在启动服务的终端设置正确的 OLLAMA_MODELS。无需重新下载已有模型。

```powershell
ollama list
$py = '.\.venv\Scripts\python.exe'
$env:AUTOENG_NGSPICE = (Get-Content .venv/ngspice.txt -Raw).Trim()
& $py -X utf8 -m autoeng_agent.projects create "幂等性练习"
$projectId = Read-Host '输入新项目 ID'
$requestId = [guid]::NewGuid().ToString('N')
Write-Output $requestId
$verify = @('-X','utf8','-m','autoeng_agent.mcp_agent','验证项目','--project',$projectId,'--trace')
& $py @verify --request-id $requestId
& $py @verify --request-id $requestId
```

记录项目和请求 ID。首次运行成功后，第二次应显示「复用已核验运行」，没有新模型轮次或仿真。两次分别启动了独立的 Python 进程。若首次失败，先按第 4 节判断，避免直接换键。

## 3. 主动重测，然后回头查询第一份报告

下面会发起一次新的真实仿真。保留第一组 ID。

```powershell
$secondId = [guid]::NewGuid().ToString('N')
& $py @verify --request-id $secondId
& $py @verify --request-id $requestId
```

对照两个报告目录。最后一次应返回第一份报告。可以用下面的只读 SQL 对照每条请求的当前运行、修订和报告。查询只统计当前运行的分发次数，若要审计整条恢复链，还需沿 parent_id 查看父运行。

```powershell
@'
import sqlite3
import sys
from contextlib import closing
with closing(sqlite3.connect("file:.autoeng-cache/history.sqlite3?mode=ro", uri=True)) as db:
    for row in db.execute("""
        SELECT q.request_id, q.run_id, p.revision, c.stage, r.report_relpath,
               (SELECT count(*) FROM run_events e WHERE e.run_id=q.run_id
                AND e.event='dispatch' AND e.service='spice') AS dispatches
        FROM verification_requests q JOIN checkpoints c USING(run_id)
        JOIN project_runs p USING(run_id) JOIN runs r USING(run_id)
        WHERE p.project_id=?
    """, (sys.argv[1],)):
        print(row)
'@ | & $py -X utf8 - $projectId
```

## 4. 重复请求如何处理

| 情况 | 程序动作 | 你可以做什么 |
| --- | --- | --- |
| 首次提交 | 在 started 事务登记并执行 | 保留原 ID |
| 另一进程正在执行 | 拒绝并行执行 | 等原进程结束，再沿用原 ID |
| ready、lookup_done、estimate_done 中断 | 提示对应的运行 ID | 确认进程已停止，再单独执行 --resume |
| spice_unknown | 拒绝重发 | 核对服务日志、原轨迹和报告，不要通过换键自动重试 |
| verified 且 completed | 核验手册、报告路径、Markdown、CSV 和 PNG 摘要 | 读取原测量 |
| 项目或修订不同 | 拒绝复用 | 检查传参，确实是新意图才换键 |
| 证据失效或报告损坏 | 拒绝复用和自动重发 | 查找原始资料或备份 |

可选练习，加 `--pause-after estimate` 创建一个可安全暂停的新请求，看到 partial 和退出码 2 后继续。

```powershell
$pauseId = [guid]::NewGuid().ToString('N')
& $py @verify --request-id $pauseId --pause-after estimate
$parentId = Read-Host '输入暂停的运行 ID'
& $py -X utf8 -m autoeng_agent.mcp_agent --resume $parentId
& $py @verify --request-id $pauseId
```

最后一条命令应返回接续运行的报告。--resume 从父运行继承请求归属，不接受额外的 --request-id。当前独立请求模式不与会话混用。

## 5. 带着问题读代码

1. [数据库](../src/autoeng_agent/database.py) 的 verification_requests 只存两个标识。request_id 是主键，run_id 唯一且引用检查点。通过 project_runs 获得不可变修订，避免再复制一份运行状态。升级不会给历史运行猜测请求 ID。
2. [previous_result](../src/autoeng_agent/idempotency.py) 先查询。仅查不到时返回 None。已完成时根据请求指向的运行复核指定报告。核验失败会停止，不能将其视作查无此键。
3. [commit_stage](../src/autoeng_agent/checkpoints.py) 在写事务中执行 INSERT ... ON CONFLICT(request_id) DO NOTHING。两个进程可能都读到空记录。只有一个能插入，另一个看到 rowcount 为 0，抛错并回滚本次 started、运行和检查点。接续用 UPDATE 把原请求指向子运行。
4. [异步写入](../src/autoeng_agent/trace_store.py) 通过 flush 等待事务提交。SQLite 无法把外部仿真包含在同一笔事务里，所以先提交 spice_unknown，收到可信回包并保存测量后才转为 verified。提交后、真正发送前崩溃可能导致零次执行，这就是“至多一次”的代价。
5. [测试](../tests/test_checkpoints.py) 中搜索 Barrier。它让两个调用都完成空查询后再竞争写入。对照回包丢失、结果写入回滚和强退测试，观察哪些失败发生在发送之前，哪些发生在发送之后。

```powershell
& $py -X utf8 -m pytest tests/test_checkpoints.py -q
```

本机实测第一请求遇到模型服务和目录问题，三次失败均在 ready，接续成功后仅一次 SPICE 分发。另一请求由两个真实进程同时提交，一个看到 running/ready 后退出，另一个测得 142.248 kHz。再查第一请求仍引用第一份报告。

## 6. 复盘

保护范围为同一份完整数据库、同一请求 ID 和固定工况验证入口。省略 ID、切换缓存、删除或回滚数据库都可能绕开这层保护。复用代表历史测量，无法证明更换工具或模型后仍会得到同一数值。

面试练习：若进程在提交 spice_unknown 之后、发送之前被终止，如何解释为什么程序不能承诺恰好执行一次？如果未来 EDA 服务能按请求 ID 查询操作状态，哪些情况可以由服务端确认？
