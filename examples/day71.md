# Day 7.1 · 从一次 RunTrace 到两张 SQLite 表

学完这节，你应该能解释为什么一条运行记录会对应多条事件，能查出它们的顺序，还能预测一次写入失败后会留下哪些数据。

## 1. 先找出需要查询的数据

打开 [RunTrace](../src/autoeng_agent/core/reliability.py)，看 `emit()`。每调用一次，它就把一个字典追加进 `self.events`，可选地再向 JSONL 追加一行。序号从 1 开始。UTC 时间回答“什么时候发生”，单调时钟算出的 elapsed_ms 回答“从开始到这里过了多久”。相邻事件的耗时差才是这段间隔的长度。

再看 [run_mcp_agent()](../src/autoeng_agent/core/mcp_loop.py)。首条事件为 started，正常返回时记录 status，异常分支分别记录 failed、timed_out 或 cancelled。现在想找最近五次 partial 运行，再查其中一次有没有 retry，应该去哪里找？

| 存储方式 | 在本项目中适合做什么 | 查询多次历史运行的代价 |
|---|---|---|
| Python 列表 | 当前进程里快速追加和读取 events | 进程结束后列表消失 |
| JSON 文件 | 一份评测结果快照 | 通常读取整个文档，自行过滤与排序 |
| JSONL 文件 | 顺序追加事件，逐行回看一次运行 | 需要自行扫描多份文件、分组、判断终态 |
| SQLite | 在本地文件中维护多张表及其关系 | 用 SQL 声明查询条件，可以利用索引 |

数据库是有组织、可持续查询和更新的数据集合。SQLite 是嵌入 Python 进程的关系型数据库引擎，无需另启服务。SQL 是向引擎描述建表、读写等操作的语言，sqlite3 是 Python 自带的调用接口。JSON 和 JSONL 是格式，存到文件里同样可以持久化。

## 2. 先运行，再读表

从源码根目录执行。无需启动 Ollama、MCP 或仿真器。每次运行会追加一组模拟数据，保留之前的记录。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m examples.sqlite_demo
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_database.py
```

[示例](sqlite_demo.py) 手动触发两个事件，模拟宿主解析到不支持的工况后提前结束。只有示例会写入 `.autoeng-cache/day71.sqlite3`。下面是一次实测的查询部分。

```text
序号  事件  运行最终状态  报告
1 started unsupported None
2 unsupported unsupported None
```

为什么第一行已经是 unsupported？先把查询前的两张表分开看。为方便阅读，用 A 代指同一个 run_id，省略时间列。

| runs.run_id | status | report_relpath |
|---|---|---|
| A | unsupported | NULL |

| run_events.run_id | seq | event |
|---|---:|---|
| A | 1 | started |
| A | 2 | unsupported |

一张表中，每行表示一条记录，每列表示一个属性。一次运行只有一行摘要，可以有多行事件。这就是一对多关系。`JOIN` 用相同的 run_id 配对，把摘要的**当前状态**放到每条事件旁边。第一条事件发生时的状态不能直接从摘要反推。`NULL` 表示没有记录报告路径，Python 读出来是 `None`。

## 3. 对照建表代码

打开 [database.py](../src/autoeng_agent/database.py) 的 initialize_database。

- `CREATE TABLE IF NOT EXISTS` 在缺表时创建表。重复调用不会清空数据，也不会升级旧表结构。
- `TEXT` 保存标识、状态和 UTC 字符串。时间沿用 RunTrace 统一的 UTC ISO 格式，便于排序。`INTEGER` 保存序号与毫秒。SQLite 普通表允许灵活存储类型，所以还用 typeof 和 CHECK 检查实际存储类型和范围。
- 主键唯一标识一行。runs 直接复用 uuid4().hex 生成的 run_id。run_events 用 `PRIMARY KEY (run_id, seq)`，允许 A 和 B 都有第 1 条事件，拒绝 A 再写第 1 条。它不保证序号连续。
- 外键 `REFERENCES runs(run_id)` 要求先有运行记录，才能插入属于它的事件。当前未设置级联删除。
- `NOT NULL` 要求给值，`CHECK` 限制可接受的值。running 是练习库新增的进行中状态，started 是事件名。其余七个状态沿用异步入口。示例在同一事务里更新终态，其他连接看不到中间的 running。
- 报告只留可空相对路径 `reports/<run_id>/report.md`，不复制文件。约束只比较字符串。将来接入时仍需用宿主生成的可信 ID，调用 report_path 核验目录和三个文件。数据库里有路径不保证文件仍存在。

## 4. 跟着 Python 走一遍事务

1. `path.parent.mkdir(parents=True, exist_ok=True)` 创建缺少的上级目录。connect 打开数据库，文件不存在时创建。
2. Python 3.12 下先用 `autocommit=True` 在事务外执行外键开关。这个开关只对当前连接有效。在已开始的事务内切换它不会生效。
3. `db.autocommit = False` 开始由 Python 管理事务。`@contextmanager` 让函数能用于 with，执行到 `yield db` 时把连接交给调用方。调用方离开 with 后，控制权回到这里。
4. 内层 `with db` 在正常退出时提交，异常传出时回滚。外层 `closing` 负责关闭连接。若在事务内部捕获异常并继续正常退出，之前成功的写入仍可能提交。
5. 在示例中，INSERT 创建运行，executemany 逐条绑定字典中的命名参数，UPDATE 用 WHERE 指定要更新的运行。问号绑定位置参数，避免拼接 SQL。`(trace.run_id,)` 末尾逗号把单个值放进元组。
6. 关闭后重新连接。execute 返回游标，可以用 for 逐行取结果。ORDER BY seq 显式按发生顺序排列。

事务把这几次写入作为一个整体提交。看 [回滚测试](../tests/test_database.py) 中的 test_duplicate_run_rolls_back_whole_transaction，最后一次重复插入引发异常，重新打开后两张表都没有留下本次数据。事务只能回滚库内修改，已经运行的 ngspice 和生成的文件仍然存在。

## 5. 自己验证索引

索引额外保存有序的键，能减少查找时需要读取的行，也需要占用空间并增加写入成本。复合主键已经支持按 run_id 找事件并按 seq 排序。另一种常见需求是按状态查最近几次运行，所以另建了 `(status, started_utc DESC)` 索引。先按状态定位，再按时间从新到旧取数。

在项目根目录运行下面的只读查询。先执行一次示例确保文件存在。

```powershell
@'
import sqlite3
from contextlib import closing

with closing(sqlite3.connect("file:.autoeng-cache/day71.sqlite3?mode=ro", uri=True)) as db:
    print(db.execute("SELECT status, count(*) FROM runs GROUP BY status").fetchall())
    sql = "SELECT run_id FROM runs WHERE status=? ORDER BY started_utc DESC LIMIT 5"
    print(db.execute(sql, ("unsupported",)).fetchall())
    print(db.execute("EXPLAIN QUERY PLAN " + sql, ("unsupported",)).fetchall())
'@ | .\.venv\Scripts\python.exe -X utf8 -
```

本机首次运行后统计为 `[('unsupported', 1)]`，查询计划含 `SEARCH runs USING INDEX runs_status_started (status=?)`。查询计划由 SQLite 选择，可能随数据分布改变。再运行一次示例，看计数和 ID 如何变化。

**面试思考题**：同一用户主动发起两次相同仿真，和一次仿真超时后的重试，能只靠 run_id 唯一约束区分吗？提示：run_id 标识一次运行，业务请求的身份与外部工具是否已经产生副作用需要另外判断。

Day 7.2 将在临时库中练习增删改查、游标和异常处理。真实轨迹接入、消息、恢复和跨任务去重留给后续阶段。
