# Day 7.5 · 跨进程会话与直流追问

这一节用三个进程完成一次对话。观察谁保存历史、谁解析“刚才”、谁检查工具参数和结果。实验需要本地 Ollama 与聊天模型。直流例题无需下载 TI 文件或运行仿真。

## 1. 先复现三轮对话

从源码根目录启动。会话模式在本机 history.sqlite3 中**明文保存用户问题和最终可见答复**，同时记录 Day 7.4 的轨迹。只使用 --sqlite 仍然只记录轨迹。默认入口不自动创建会话。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent "12 V、48 Ω，求电流。" --new-session --trace
```

从输出复制 32 位会话 ID。每轮运行的 SQLite 运行 ID 都不同。关闭终端后可重新进入项目，运行下面的命令查看会话 ID 和创建时间。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.sessions
$sid = Read-Host '请输入会话 ID'
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent "刚才那个电路的功率是多少？" --session $sid --trace
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent "电阻改为 24 Ω，功率呢？" --session $sid --trace
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.sessions --show $sid
```

本机 qwen3.5:4b 实测结果如下。第三轮电压仍为 12 V，电流变为 0.5 A。

| 问题 | 引用完整问答 | 实际 MCP 分发 | 结果 |
|---|---:|---|---|
| 12 V、48 Ω，求电流 | 0 对 | current_amps | 0.25 A |
| 刚才那个电路的功率是多少 | 1 对 | current_amps → calculate_power | 3 W |
| 电阻改为 24 Ω，功率呢 | 2 对 | current_amps → calculate_power | 6 W |

完整输入的新题会重置本轮引用。支持 V 与 Ω、kΩ 求电流或功率，V 与 A、mA 求电阻或功率。单参数更改需要明确说明改为哪个带单位的值。不能识别、存在歧义或找不到基础工况时请重新给出完整参数。查表与仿真仍要求本轮独立给出型号和工况，历史内容不充当数据手册证据或仿真授权。

## 2. 追踪一次调用

1. [mcp_agent.py](../src/autoeng_agent/mcp_agent.py) 处理互斥的 --new-session 与 --session。新会话只创建一次。Python 调用方可以使用 `new_session(cache / "history.sqlite3")`，随后 `await run_mcp_agent(question, cache=cache, session_id=sid)`。
2. [sessions.begin_turn](../src/autoeng_agent/sessions.py) 先验证 ID，按会话读取历史，再新建本轮任务。函数返回时连接关闭，模型等待期间不会一直占用写事务。调用方通过 asyncio.to_thread 执行同步数据库操作。
3. [trace_store.py](../src/autoeng_agent/trace_store.py) 在写入 started 时把 task_id 与 run_id 关联。一个会话包含多个任务，每个新提问各有一次运行。沿用结构版本 2。
4. [plan_dc](../src/autoeng_agent/tools/session_dc.py) 按时间顺序读取用户问题，重建单位统一后的电路参数。完整新题丢弃旧工况，追问只覆盖明确变更的量。历史助手答复可以提供对话上下文，不能作为计算输入。
5. [agent_loop](../src/autoeng_agent/core/mcp_loop.py) 将选中的历史插入 system 与当前 user 之间。每步只暴露当前工具。模型提出调用，宿主依次检查工具名、参数、回包与本地复算结果，再生成带单位的最终答案。
6. [save_pair](../src/autoeng_agent/sessions.py) 在轨迹写完后，将本轮原题与最终答复放进同一事务。异常退出不保存半段问答。终态为 insufficient、unsupported、partial 的可见答复可供查看，但不会作为下轮工况。保存失败时保留本次回答并告警，不重放工具。

### 两段值得自己写一遍的 Python

```python
messages = [
    {"role": "system", "content": task.prompt},
    *context,
    {"role": "user", "content": question},
]
```

这里的星号把列表元素逐条展开。假设 context 里有一问一答，最后的角色序列是 system、user、assistant、user。直接写 context 会多嵌套一层列表。历史工具回执、内部 system 消息和纠错提示不写入对话表。

```python
for question, answer in pairs:
    cost = len(question.encode()) + len(answer.encode()) + 24
    if cost > budget:
        break
    budget -= cost
    selected.append((question, answer))
return selected[::-1]
```

[recent_pairs](../src/autoeng_agent/repository.py) 从最新任务往前取最多 8 对，每个任务须有唯一已完成运行和完整的一问一答。遇到缺失、失败或多次运行就停止，避免跳过最近一次变更去套用更早条件。切片 [::-1] 把选中的问答恢复到时间正序。

--history-tokens 默认 1024。用 UTF-8 字节数加每条消息 12 的格式余量估算历史成本。它不等同于 Qwen 分词器的精确计数，也不覆盖系统提示、工具定义、当前问题和本轮后续回执。只按完整问答截断，不生成自由文本摘要。原始条件退出窗口时需要重新说明。预算设为 0 只禁止读取历史，当前轮仍会保存。

## 3. 为什么不能直接读取上一轮的 0.25 A

先前的助手文本可能有舍入、旧工况或错误。第一版提示同时列出两个工具，实机 Qwen 反复跳过复算，耗尽纠错次数。最终版每步只给当前工具及已解析的参数，模型若越序请求仍由宿主拦截。参数取自用户给出的 12 V 与 48 Ω，检查本轮电流后再计算功率。此处工具顺序和参数由宿主明确约束，这个实验验证的是受约束的多轮执行能力。

在 [测试](../tests/test_sessions.py) 中，历史答复被改成 99 A。检查第二轮依旧用 12 / 48 求出 0.25 A，再调用功率工具得到 3 W。另一个测试故意返回错误电流，宿主拒绝采纳，也没有把失败结果写成一对消息。

## 4. 清除与验证

如需移除指定会话，先核对 --show 的内容。以下命令删除该会话、任务和消息，并将相关 runs.task_id 置空。不会删除历史运行、JSONL、工程报告或备份，也不提供磁盘安全擦除。请在该会话没有运行时再清除。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.sessions --clear $sid
```

下面两条命令使用临时库。第一条为离线测试，第二条启动四个独立的 Python 进程进行实机验证，不改动个人历史库。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_sessions.py
.\.venv\Scripts\python.exe -X utf8 -m evals.session_memory
```

[实机评测](../evals/session_memory.py) 覆盖初次计算、空会话追问、原会话恢复和改值。检查运行状态、实际分发顺序和持久化消息。本机四个固定场景均通过，两次功率追问各有一次纠错。空会话在模型调用前返回资料不足。结果仅代表该小样本。

**动手题**：用临时实验库创建两次提问，把第二轮预算设为 0，观察是否会继续推断工况。再思考模型生成的摘要如果把 48 Ω 写成 48 kΩ，应该由哪一层阻止这项参数用于新仿真？
