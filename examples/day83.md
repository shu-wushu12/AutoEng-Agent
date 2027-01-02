# Day 8.3 · 结构化任务计划与依赖关系

今天解决 [Day 8.2](day82.md) 留下的问题。两次调用同一个仿真工具，都会产生 report。如何让下游准确地选择属于自己的结果？

## 1. 在本地生成计划

使用开发源码和已做可编辑安装的 Python 3.12 环境。以下命令只在内存里生成或校验计划，不需要模型、MCP 或 ngspice，不会向 SQLite 登记运行。v0.5.0 的发布包还没有这个入口。

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -X utf8 -m autoeng_agent.plan
& $py -X utf8 -m autoeng_agent.plan --json
& $py -X utf8 -m autoeng_agent.plan "仿真 RC 低通，R=1kΩ，C=1uF" --json
```

对照 [plan.py](../src/autoeng_agent/plan.py) 中的 simulation_plan 和 [workflow.py](../src/autoeng_agent/workflow.py) 中的 AMPLIFIER。前者把已有模板中的 evidence、estimate、report 分别对应到 lookup_01、estimate_01、simulate_01。RC 的 R、C 转换为 Ω 和 F 后写进 arguments。LM358B 沿用同相增益 10 的固定模板。

## 2. 拆开一个步骤

```json
{
  "step_id": "simulate_b",
  "tool": "mcp_simulate_lm358b_amplifier",
  "arguments": {},
  "inputs": {
    "evidence": {"from_step": "lookup_b"},
    "estimate": {"from_step": "estimate_b"}
  },
  "depends_on": ["simulate_a"]
}
```

| 字段 | 含义 | 校验 |
| --- | --- | --- |
| step_id | 计划内唯一的步骤名 | 1 至 64 位，英文字母开头，后续可含数字和下划线，goal 保留 |
| tool | 使用哪种已有能力 | 由 SPECS 限定，执行方和输出种类从工具定义推导 |
| arguments | 工具调用的显式参数 | RC 需要两个正数，查表问题固定，估算和运放仿真必须为空对象 |
| inputs | 由宿主解析的数据依赖 | 输入名决定所需产物种类，from_step 指向本计划内的步骤 ID |
| depends_on | 额外的先后约束 | 仅等待完成，不注入参数 |

计划顶层的 version 为整数 1，表示 JSON 格式版本，与数据库 user_version、项目修订、发布版本相互独立。arguments、inputs、depends_on 省略时分别取空对象、空对象、空列表。具体工具需要的字段仍要满足。步骤 ID 只在本计划中定位，跨进程重复提交仍依赖 Day 7 的 request_id。

## 3. 看两条分支如何汇合

```powershell
& $py -X utf8 -m autoeng_agent.plan --load examples/day83.json
```

[示例 JSON](day83.json) 用同一固定工况演示两次独立验证。虚线代表只要求先完成，不传递数据。

```mermaid
flowchart LR
    LA[lookup_a] --> EA[estimate_a]
    EA --> SA[simulate_a]
    LA --> SA
    LB[lookup_b] --> EB[estimate_b]
    EB --> SB[simulate_b]
    LB --> SB
    SA -.->|只等待| SB
```

把 simulate_b 的三条前置边写在纸上。lookup_b 提供 evidence，estimate_b 提供 estimate，simulate_a 只控制顺序。输入引用会自动添加 DAG 边，同一来源又出现在 depends_on 时只算一次。

读 PlanStep.graph_node 时注意 `dict.fromkeys`。它按首次出现顺序去重，外部工况 goal 保留给 Day 8.2 的图算法。旧图节点的 output 字段现在装的是步骤 ID。真实产物种类仍由 PlanStep.output 返回。所以两个步骤可以都产生 report，邻接表里的两个键却分别为 simulate_a 和 simulate_b。

## 4. 在内存里手推一次

预测下面代码里第一次和第二次打印的就绪节点，再检查最后一次打印有没有 A 的报告。

```powershell
@'
from pathlib import Path
from autoeng_agent.plan import Plan

plan = Plan.from_json(Path("examples/day83.json").read_text(encoding="utf8"))
results = {"lookup_a": "A source", "lookup_b": "B source",
           "estimate_a": "A estimate", "estimate_b": "B estimate"}
print([s.step_id for s in plan.ready_steps(results)])
results["simulate_a"] = "A report"
print([s.step_id for s in plan.ready_steps(results)])
print(plan.resolve_inputs("simulate_b", results))
assert Plan.from_json(plan.to_json()).steps == plan.steps
'@ | & $py -X utf8 -
```

预期先得到 `['simulate_a']`，再得到 `['simulate_b']`，最后是 `{'evidence': 'B source', 'estimate': 'B estimate'}`。字符串只是推演用的占位值。resolve_inputs 负责按 ID 取值，工程证据和测量真实性仍由宿主核验。

读 Plan.resolve_inputs 中的字典推导式时，可以先展开为下面的循环。

```python
inputs = {}
for name, source in step.sources.items():
    inputs[name] = results[source]
```

其中 step.sources 是 JSON 中 inputs 的简化表示，例如 `{"evidence": "lookup_b", "estimate": "estimate_b"}`。遍历这里就不会误传控制依赖的返回值。

## 5. 主动制造错误

故意把 B 仿真的来源改成 A。整个修改只发生在内存里。

```powershell
@'
import json
from pathlib import Path
from autoeng_agent.plan import Plan

doc = json.loads(Path("examples/day83.json").read_text(encoding="utf8"))
step = next(s for s in doc["steps"] if s["step_id"] == "simulate_b")
step["inputs"]["evidence"]["from_step"] = "lookup_a"
try:
    Plan.from_json(json.dumps(doc))
except ValueError as exc:
    print(exc)
'@ | & $py -X utf8 -
```

这张图没有环，两个来源也都是 evidence。错误在于 estimate_b 用的是 lookup_b，仿真却改用了 lookup_a。Plan 会拒绝这份混合来源的计划。再试着给 simulate_a 增加 `"depends_on": ["simulate_b"]`，比较循环依赖与来源不一致的区别。

## 6. 对照真实 Agent 与自动化测试

Day 8.4 起，规划器从已解析工况创建内置单工况计划。[执行器](../src/autoeng_agent/core/executor.py) 的 plan_results 从已核验状态重建步骤结果，planned_step 选择第一个就绪步骤。估算和仿真通过 resolve_inputs 引用上游数据。模型仍需遵守空参数合同，不能注入自行填写的 GBW 或报告路径。原有检查点、幂等性和报告核验继续生效。

```
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_plan.py tests/test_dag.py tests/test_workflow.py tests/test_mcp_loop.py tests/test_checkpoints.py -q
```

[计划测试](../tests/test_plan.py) 覆盖重复工具、参数隔离、JSON 往返、错误引用和控制依赖。[Agent 测试](../tests/test_mcp_loop.py) 中搜索 test_runtime_resolves_the_declared_step_ids，检查真实调用路径传入了解析器哪些 ID。

导入计划只做结构和依赖检查。当前执行入口仍针对内置单工况，一次运行对应一套核验状态和一个报告目录。若要执行两条仿真分支，下一步必须明确每个步骤的状态、结果隔离、报告归属和失败处理，不能直接循环调用当前 Task.step。

复盘题：如果删除 simulate_b 的 depends_on，哪些输入依然需要等待？若两个分支都同时就绪，哪一层代码应该决定先执行哪个步骤？
