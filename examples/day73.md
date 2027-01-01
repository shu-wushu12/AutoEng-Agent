# Day 7.3 · Session、Task、Message 与 Repository

学完这节，尝试画出一个会话含两次提问、第一次提问执行两次的关系图，并指出消息、状态和报告分别存在哪里。

## 1. 从现有 Agent 看边界

[agent_loop](../src/autoeng_agent/core/mcp_loop.py) 在一次调用中构造 messages。它包含系统指令、用户问题、模型的工具请求、工具回执和纠错提示。有的分支直接 return 最终答案，内部列表甚至没有这条答复。直接保存整个列表会引入内部提示和原始工具数据，也不能保证得到完整的用户可见对话。

本节约定一个本地用户可以有多个独立会话。示例把每次新提问拆成一个任务，显式重做同一目标可以关联新的运行。任务划分由调用者决定。暂不做账号表、意图识别或自动重试。

| 实体 | 标识 | 负责回答的问题 |
|---|---|---|
| Session | session_id | 哪些任务属于这段对话？ |
| TaskRecord | task_id | 用户希望完成哪个目标？ |
| Message | message_id | 用户与助手说过什么，顺序如何？ |
| Run | run_id | 哪一次执行超时，哪一次完成，报告在哪里？ |
| Run event | run_id 和 seq | 某次执行依次发生了什么？ |

同一次运行可以有多个 model 轮次。requested 表示模型提出请求，dispatch 表示路由器实际发送请求。校验失败的请求可能没有 dispatch，只读工具重试可能产生多次 dispatch。当前事件表只保留基础字段，尚未将轮次、工具名和尝试次数写入 SQLite。

```text
sessions
  └─ tasks
      ├─ messages
      └─ runs
          └─ run_events
```

每条连线都是一对多。新建任务可以暂时没有运行，旧运行也允许没有任务。消息通过 task_id 找到会话，省去重复的 session_id。运行和消息是同一层的两个分支；当前消息没有指向特定运行，不能由一句答复推断哪次运行提供了证据。报告继续归属 run_id。tasks 没有重复保存状态，避免把某一次失败误当成整个目标的结论。

## 2. 先运行，再读代码

在源码根目录执行。示例使用临时库、模拟状态和 Python 算术，不连接模型或 MCP。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m examples.session_demo
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_database.py tests/test_sqlite_crud.py tests/test_repository.py
```

本机示例输出如下。

```text
模拟会话的任务数 2
首个任务的运行数 2
1 user 12 V、48 Ω，求电流。
2 assistant 电流为 0.25 A。
3 user 同一工况下功率是多少？
4 assistant 功率为 3 W。
```

打开 [session_demo.py](session_demo.py)。第一个 with 块创建一个会话和两个任务。第一题手动构造 timed_out 与 completed 两个运行摘要，第二题只保存消息。模拟运行没有执行工具，也没有写入轨迹。第二个 with 块使用新连接重读数据，说明第一段已经提交。示例结束后临时目录自动清理。

## 3. 从一条消息理解数据模型

打开 [repository.py](../src/autoeng_agent/repository.py)。三个 dataclass 各自描述一行数据。TaskRecord 与 core.mcp_loop.Task 分开，后者持有路由器、工具和临时证据，不能直接当作一行历史记录。

```python
@dataclass(frozen=True)
class Message:
    message_id: int
    task_id: str
    role: Role
    content: str
    created_utc: str
```

- dataclass 根据字段生成构造函数、比较方法等。frozen=True 禁止给实例字段重新赋值，数据库仍然可以通过 SQL 更新。
- Role 是 Literal["user", "assistant"] 的别名，为编辑器和类型检查器提供提示。运行时由 add_message 检查角色和非空文本，数据库还有 CHECK 约束。
- Session 和 TaskRecord 使用 uuid4().hex。Message 使用 SQLite 的 INTEGER PRIMARY KEY 和插入游标的 lastrowid。它在当前数据库中标识消息，不是会话内从 1 开始的轮次编号，也不保证连续。
- created_utc 沿用带时区的 UTC 字符串。会话消息按 message_id 读取，即使两条消息时间相同也有确定顺序。

## 4. Repository 如何隔离 SQL

在示例中找到下面三行。

```python
repo = ConversationRepository(db)
session = repo.create_session()
first = repo.create_task(session.session_id)
```

第一行把已打开的连接交给 Repository，这叫依赖注入。第二行生成 ID、执行 INSERT 并返回 Session。第三行用外键建立归属。方法内部都不 commit，调用方可以让会话、任务和消息作为一个事务提交。不要把耗时的模型请求或仿真包进写事务。

| 方法 | 返回结果 |
|---|---|
| create_session / get_session | 新会话、指定会话，查不到返回 None |
| create_task / list_tasks | 新任务、指定会话的任务列表 |
| add_message / list_messages | 新消息、指定会话按写入顺序排列的消息 |
| link_run / list_run_ids | 绑定已有运行、按开始时间列出任务的运行 ID |

list_messages 中的核心查询如下。

```sql
SELECT m.message_id, m.task_id, m.role, m.content, m.created_utc
FROM messages AS m JOIN tasks AS t ON m.task_id = t.task_id
WHERE t.session_id = ? ORDER BY m.message_id
```

JOIN 先匹配消息和任务，WHERE 再限定会话。用参数绑定传入 session_id。Python 的 `[Message(*row) for row in rows]` 对每一行解包，依次传给构造函数。因此 SELECT 列顺序需要和字段顺序一致。SQL 不使用 SELECT *，防止以后加列改变参数数量。

link_run 使用 `WHERE run_id = ? AND task_id IS NULL`，再检查 rowcount。通过该接口重复绑定或改绑会抛出 ValueError。不存在的任务会触发外键错误。调用者应在 with 外处理需要整批回滚的异常。

## 5. 如何升级旧数据库

看 [initialize_database](../src/autoeng_agent/database.py)。旧版没有显式设置 PRAGMA user_version，所以值是 0。这里的 1 是数据库结构版本，该实验开发时最新发布版本为 v0.4.0。

1. 新文件先建 runs 和 run_events。对已有版本 0 的库，先核对表名和列名。此检查只针对本项目的已知旧库，不验证任意 SQLite 文件的完整结构。
2. 建立 sessions、tasks、messages 和查询索引。用 ALTER TABLE 给 runs 添加允许 NULL 的 task_id 外键。仅执行 CREATE TABLE IF NOT EXISTS 无法给已有表补列。
3. 执行 foreign_key_check，通过后才写入版本 1。任何一步抛出异常都会回滚本事务内的建表、加列和版本修改。
4. 版本 1 重复初始化直接返回。其他未知版本拒绝升级。将来新增结构时需要编写下一步迁移。

运行 Day 7.1 旧示例会对其练习库调用新版初始化。只想观察迁移时，请运行以下两个临时库测试，不必改动原库。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_database.py -k "upgrade or migration"
```

[升级测试](../tests/test_database.py) 比较原运行、报告路径与事件，并检查新增的 task_id 为 NULL。故障测试提前占用新索引名，使最后的建索引步骤失败，再检查旧表、旧行和版本号。另见 [会话测试](../tests/test_repository.py)，覆盖两个会话交错写入、重复绑定和外键失败后的整批回滚。

## 6. 动手与思考

在示例第二个 with 块中给 for 循环增加一行 `print(message.task_id)`，观察四条消息对应几个任务。再思考：如果先把 tasks 同时 JOIN messages 和 runs，一个有两条消息和两次运行的任务会产生几行？如何避免统计消息数时重复计数？

面试时可以解释为什么持久化记录和运行时对象分离，以及为什么事务由调用者控制。当前文本显式写入后以明文保存在 SQLite 中。真实 Agent 尚未自动保存或重放任何对话。后续在 Day 7.4 接入运行轨迹，在 Day 7.5 讨论消息留存、截断和清除策略。
