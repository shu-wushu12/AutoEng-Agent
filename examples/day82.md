# Day 8.2 · Python 图数据结构与 DAG

本节从 Day 8.1 的 Step 出发，练习画依赖图、手算拓扑顺序、识别可执行步骤和定位环。使用开发源码的可编辑安装，在仓库根目录执行。v0.5.0 发布包尚未包含工作流预览。下面的图实验无需启动 Ollama、MCP 或 ngspice。

## 1. 三个步骤有几条边？

打开 [workflow.py](../src/autoeng_agent/workflow.py) 的 AMPLIFIER。每步只产生一个输出，输出名在一份计划里唯一，所以用它标识该步骤。goal 是外部给定的工况，不计入步骤节点。

| 节点 | 操作 | 输入 |
| --- | --- | --- |
| evidence | 查询手册 | goal |
| estimate | 估算带宽 | goal、evidence |
| report | 仿真与报告核验 | goal、evidence、estimate |

```mermaid
flowchart LR
    E["evidence · 查表"] -->|典型 GBW| T["estimate · 估算"]
    T -->|理论带宽| R["report · 仿真与报告"]
    E -->|来源摘要、页码、行号| R
```

箭头从生产者指向使用者。查表和仿真之间有一条直接边，也有经由估算的路径。在 [Task.step](../src/autoeng_agent/core/mcp_loop.py) 中搜索 handoff，仿真器会收到估算值和原始来源，所以保留两条不同的输入关系。

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -X utf8 -m autoeng_agent.workflow --dag
& $py -X utf8 -m autoeng_agent.workflow --dag "仿真 RC 低通，R=1kΩ，C=1uF"
```

入度是指向节点的边数，出度是从节点出发的边数。LM358B 的入度和与出度和都为 3，等于边数。当前 RC 工具将计算、扫频和绘图封装在内部，图上只有 report，入度和出度都是 0。它仍需外部提供 R 和 C。

## 2. 用字典表示邻接表

读 [dag.py](../src/autoeng_agent/dag.py)。WorkflowDAG 先用 `nodes[output] = step` 收集全部生产者，再遍历每步的输入。这样允许使用者声明在生产者前面。

```python
self.successors = {name: [] for name in nodes}
self.indegree = {name: 0 for name in nodes}
```

第一行字典推导式给每个节点创建独立列表，包括没有后继的 report。不要用 `dict.fromkeys(nodes, [])`，那会让多个键共享同一个列表。第二行把入度初始化为 0。

对当前步骤 name 的每个内部输入 source，执行两次更新。

```python
self.successors[source].append(name)
self.indegree[name] += 1
```

例如 report 读取 evidence，就把 report 放进 evidence 的后继列表，再给 report 的入度加一。goal 不增加内部入度。其他输入都必须由图中的某一步提供。

## 3. 手算 Kahn 拓扑排序

有向无环图的英文是 Directed Acyclic Graph，简称 DAG。拓扑排序要求每条边的起点排在终点之前。若存在有向环，就没有任何顺序能满足全部约束。

写下三个节点的入度。每轮取当前入度为 0 的节点，划掉它们的出边，把每个后继的剩余入度减一。新变为 0 的节点进入下一轮。

| 刚处理的节点 | 还未处理的节点及剩余入度 | 下一轮 |
| --- | --- | --- |
| 无 | evidence 0、estimate 1、report 2 | evidence |
| evidence | estimate 0、report 1 | estimate |
| estimate | report 0 | report |
| report | 无 | 结束 |

读 `_topological_layers()` 时注意 `remaining = self.indegree.copy()`。减法只改副本，所以预览仍能显示原始入度。following 收集下一层。每个节点和每条边各处理一次，拓扑分层的时间与存储规模均为 O(V + E)，V 为节点数，E 为内部边数。

下面故意倒置声明顺序。先预测，再运行。

```powershell
@'
from autoeng_agent.dag import WorkflowDAG
from autoeng_agent.workflow import AMPLIFIER

graph = WorkflowDAG(AMPLIFIER[::-1])
print("declared", [s.output for s in AMPLIFIER[::-1]])
print("ordered ", [s.output for s in graph.order])
print("layers  ", graph.layers)
print("ready   ", [s.output for s in graph.ready_steps({"goal", "evidence"})])
'@ | & $py -X utf8 -
```

即使先声明 report，排序仍得到 evidence、estimate、report。若只完成查表，当前只有 estimate 就绪。

## 4. 为什么同层节点不用互等？

运行 [分支示例](dag_demo.py)。它采用实际的查表与估算步骤，并使用 [Design.rf_ohm](../src/autoeng_agent/projects.py) 的电阻公式。设计摘要只供推演，没有注册新工具。

```powershell
& $py -X utf8 -m examples.dag_demo
```

```mermaid
flowchart LR
    E["evidence · 查表"] --> T["estimate · 估算"]
    T --> S["summary · 设计摘要"]
    F["rf · 计算反馈电阻"] --> S
```

默认增益为 10，Rg 为 1000 Ω，因此 Rf = (10 − 1) × 1000 Ω = 9000 Ω。反馈电阻计算只需要工况。

| 已有产物（省略始终存在的 goal） | 就绪节点 |
| --- | --- |
| 无 | evidence、rf |
| evidence | rf、estimate |
| evidence、estimate | rf |
| evidence、estimate、rf | summary |
| 全部 | 无 |

静态层次由整张图决定。运行时每个节点看自己的输入，即使 rf 没完成，estimate 也能在 evidence 就绪后开始。把示例中的推演顺序改成 rf、evidence、estimate、summary，同样合法。

真实 Task.needed 复用已建好的图。ready_steps 每次扫描图并检查已完成节点的输入，耗时 O(V + E)。next_step 只取就绪列表的第一项，多个就绪步骤不会自动并行执行。

## 5. 亲手制造循环依赖

```powershell
@'
from autoeng_agent.dag import Step, WorkflowDAG

try:
    WorkflowDAG((
        Step("lookup", "demo", ("estimate",), "evidence"),
        Step("calc", "demo", ("evidence",), "estimate"),
        Step("simulate", "demo", ("estimate",), "report"),
    ))
except ValueError as exc:
    print(exc)
'@ | & $py -X utf8 -
```

evidence 和 estimate 相互等待。report 也无法排序，但它只在环的下游。错误消息列出所有受阻节点。把第一步输入改成 `("goal",)` 可以解除这个环。再拼错某个输入名，比较“没有生产者”和“有生产者却相互依赖”的区别。

## 6. 验证真实执行边界

```powershell
& $py -X utf8 -m pytest tests/test_dag.py tests/test_workflow.py tests/test_mcp_loop.py -q
```

[图测试](../tests/test_dag.py) 使用 Python 标准库 graphlib 交叉验证。TopologicalSorter 接收每个节点的前驱集合，本项目的 successors 保存后继。LM358B 的六种声明顺序有同一个拓扑结果，存在独立分支的图则可能有多个合法结果。

集合只用于推演，实际产物由宿主复核。就算图上所有输入齐全，Day 7 检查点仍会阻止对 spice_unknown 的重放。拓扑排序只判断数据依赖。

复盘题：若删除 evidence → report 这条直接边，拓扑顺序是否改变？还能从图里看出仿真要独立携带原始来源吗？若两个步骤都要输出 report，应该怎样命名才能引用正确的那一份？
