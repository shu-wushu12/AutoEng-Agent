# Day 7.2 · 用一条运行记录练习 Python SQLite CRUD

目标是独立解释三个结果：为什么能读到尚未提交的修改，为什么重复更新影响 0 行，为什么删除一条运行需要两条 DELETE。

## 先做实验

从源码根目录运行。只需要 Python 3.12 和已安装的项目，测试另需 pytest。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m examples.sqlite_crud
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_sqlite_crud.py
```

[实验代码](sqlite_crud.py) 复用 [Day 7.1 的连接和表结构](../src/autoeng_agent/database.py)。main 用 RunTrace 模拟宿主识别到不支持的工况。每次使用 TemporaryDirectory 创建独立目录，连接全部关闭后清理目录。不会打开 Day 7.1 的练习库，也不会执行仿真。

实测输出如下。先遮住“回滚后”这一行，预测它会保留几条事件。

```text
创建后 running [(1, 'started')]
提交前 unsupported [(1, 'started'), (2, 'unsupported')]
回滚后 running [(1, 'started')]
重新更新行数 1
重复更新行数 0
重连后 unsupported [(1, 'started'), (2, 'unsupported')]
直接删除运行被外键拒绝 SQLITE_CONSTRAINT_FOREIGNKEY
依次删除的事件数、运行数 (2, 1)
删除后 None []
```

## 1. Create 写入运行与首条事件

从 main 里的 `create_run(db, started)` 开始读。db 是连接，started 是 RunTrace 生成的事件字典。一次运行先写 runs，再写 run_events，外键要求被引用的运行已经存在。

```python
db.execute(
    "INSERT INTO runs (run_id, started_utc, status) VALUES (?, ?, 'running')",
    (started["run_id"], started["utc"]),
)
```

两个问号按顺序接收元组中的两个值。固定的 running 是 SQL 字符串常量。参数绑定把值交给驱动处理，即使值中有单引号也无需手动转义。占位符用于数据值，表名和列名由代码固定。

再看 insert_event。这里用 `:run_id`、`:seq` 等名字直接匹配字典键，省去手动排列五个值的步骤。只有 SQL 明确列出的字段会写入表。

## 2. Read 查询单行与多行

```python
cursor = db.cursor()
cursor.execute("SELECT status FROM runs WHERE run_id = ?", (run_id,))
row = cursor.fetchone()
return None if row is None else row[0]
```

1. 连接管理数据库会话和事务。游标负责执行语句、逐步读取结果。
2. `(run_id,)` 是单元素元组。没有逗号时括号只改变表达式分组，传入的仍是字符串。
3. fetchone 取下一行。默认每行是元组，例如 `('running',)`，没有剩余行时返回 None。
4. 最后一行是条件表达式。查不到就返回 None，查到就取第 0 列。status 有 NOT NULL 约束，所以这里能用 None 表示记录不存在。

read_events 使用快捷写法 `cursor = db.execute(...)`，同样得到游标。fetchall 取**剩余**行，没有剩余行就返回空列表。ORDER BY seq 给出明确顺序。大量历史数据适合逐行迭代或分页。

## 3. Update 同时记录状态和事件

```sql
UPDATE runs SET status = 'unsupported'
WHERE run_id = ? AND status = 'running'
```

run_id 锁定目标，第二个条件要求旧状态为 running。第一次更新的 cursor.rowcount 为 1，随后插入终态事件。再次执行时旧状态已改变，影响 0 行，跳过插入。记录不存在也会返回 0，因此仅靠这个数字无法区分两种原因。SELECT 的结果数量不能用 rowcount 判断。

## 4. 事务边界由谁决定

在 [open_database](../src/autoeng_agent/database.py) 中，connect 打开文件，启用外键后将 autocommit 设为 False。CRUD 函数只执行 SQL，由调用方决定哪些步骤应一起提交。

| main 的操作 | 当前连接看到的状态 | 已提交的状态 |
|---|---|---|
| create_run 后 commit | running | running |
| 第一次 mark_unsupported | unsupported | running |
| rollback | running | running |
| 再次更新并正常退出 with | unsupported | unsupported |

同一连接可以读到自己的修改。commit 固定当前事务的结果，rollback 撤销上一次提交之后尚未提交的写入。这里显式 commit 是为了划分两次实验。正常离开 open_database 时，内部的 with db 也会提交，异常传出时则回滚，最后由 closing 关闭连接。

对照 [test_event_conflict_rolls_back_status](../tests/test_sqlite_crud.py)。把第二条事件的 seq 改成 1，UPDATE 成功后 INSERT 违反复合主键。让异常传出 with，再检查状态仍为 running。若在 with 内捕获异常并忽略，前面的 UPDATE 可能被正常提交。

## 5. Delete 先删事件再删运行

直接删除 runs 中的父记录会触发 sqlite3.IntegrityError。示例在 with 外捕获它，检查具体的外键错误码，再处理预期失败。其他约束错误继续抛出。

delete_run 用相同的 run_id 先删子事件，再删父记录。两个 DELETE 放在同一事务，返回值 (2, 1) 表示删除两条事件和一条运行。两条语句都要有 WHERE。这里只操作临时库，数据库事务无法恢复外部报告文件。

## 动手验证游标

下面的命令只在内存中查询两行练习数据。先猜第二次 fetchall 的返回值。

```powershell
@'
import sqlite3
from contextlib import closing

with closing(sqlite3.connect(":memory:")) as db:
    cur = db.execute("SELECT 1 AS seq, 'started' UNION ALL SELECT 2, 'unsupported' ORDER BY seq")
    print(cur.fetchone())
    print(cur.fetchall())
    print(cur.fetchall())
    print(cur.fetchone())
'@ | .\.venv\Scripts\python.exe -X utf8 -
```

预期依次得到 `(1, 'started')`、`[(2, 'unsupported')]`、`[]`、`None`。游标会向前移动。想从头再读，可以重新执行查询。

**面试练习**：如果 insert_event 自己调用 commit，它会提交同一连接上哪些更早的写入？如果后续操作失败，还能否整体回滚？结合上面的冲突测试说明你的理由。

本节只覆盖模拟的 unsupported 分支。条件更新防止本例重复写入终态事件，尚未处理外部仿真的请求去重。Day 7.3 再讨论 Session、Task、Message 与运行记录的关系。
