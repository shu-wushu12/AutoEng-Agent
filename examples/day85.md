# Day 8.5 · Step 执行状态与结果管理

## 1. 先复现问题

设想一个计划有两个 RC 步骤，都使用同一个工具、都产出 report。Day 8.4 的 plan_results 先取任务级 report_verified，再把同一种产物映射给所有相关步骤。这个设计适合只有一个报告的模板。扩展到两个报告时，只要第一个成功，第二个就可能被误判为完成。

今天把三件事分开。Plan 保存“要做哪些事”，StepRun 保存“这一轮每一步做到了哪里”，SimulationExecutor 负责“检查工具回执是否可信”。同一份 Plan 可以创建多份相互独立的 StepRun。

在项目根目录执行 [双 RC 实验](step_demo.py)。只使用理论公式，不启动 MCP 或写报告。

```powershell
.\.venv\Scripts\python.exe -X utf8 examples/step_demo.py
```

本机输出如下。两组电容都是 1 µF，电阻分别为 1 kΩ 和 2 kΩ。

```text
rc_a=pending rc_b=pending 就绪 ['rc_a', 'rc_b'] 结果 {}
rc_a=running rc_b=pending 就绪 ['rc_b'] 结果 {}
rc_a=succeeded rc_b=pending 就绪 ['rc_b'] 结果 {'rc_a': {'theory_hz': 159.155}}
rc_a=succeeded rc_b=running 就绪 [] 结果 {'rc_a': {'theory_hz': 159.155}}
rc_a=succeeded rc_b=succeeded 就绪 [] 结果 {'rc_a': {'theory_hz': 159.155}, 'rc_b': {'theory_hz': 79.577}}
```

请先看第三行。两个步骤调用同一个工具，但只有 rc_a 进入结果字典。再看第四行。就绪列表为空时，rc_b 仍在运行，所以不能仅凭“没有就绪步骤”判定任务成功。

## 2. 读懂五种状态

打开 [core/step_run.py](../src/autoeng_agent/core/step_run.py)。StepStatus 继承 StrEnum，用有名字的枚举成员限制代码中的状态取值，打印时可以直接读到字符串值。

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> running: 依赖与参数通过检查
    running --> succeeded: 结果核验通过
    running --> failed: 失败或等待被取消
    pending --> skipped: 服务离线或前置步骤失败
    pending --> succeeded: 恢复时重新核验已有产物
```

- pending 包括尚未满足依赖和已经就绪的步骤。就绪性由 DAG 动态计算。
- running 在等待工具返回之前写入，避免同一步被再次分发。
- succeeded 是唯一能向下游提供结果的状态。恢复的记录附带 restored。
- failed 表示这次执行没能交付已核验结果。若原因是 spice_unknown，外部仿真可能已经发生，不能据此自动重试。
- skipped 表示该步骤未执行。主动暂停后，剩余步骤仍是 pending，留给后续恢复。

后三种为本轮终态。一次任务可以部分完成，例如估算成功、SPICE 离线跳过。步骤成功也不代表元件符合设计要求。RC 工况测得超出容差时，只要测量与判定被正确核验，执行本身仍可成功。

## 3. 按步骤 ID 保存结果

```python
self._records = {s.step_id: StepRecord(StepStatus.PENDING) for s in plan.steps}
```

这是字典推导式。冒号左边是唯一的步骤 ID，右边是为该步骤创建的记录。记录包含 status、result 和 reason。若使用工具名做键，第二个 RC 步骤会覆盖第一个。

```python
def results(self):
    return {key: deepcopy(row.result) for key, row in self._records.items()
            if row.status == StepStatus.SUCCEEDED}
```

逐行看，items() 提供每个键和对应记录，if 只保留成功项，deepcopy 复制嵌套结果。保存时也会复制。这样即使调用方修改了回包中的 files 字典，已保存的报告路径仍保持不变。冻结的数据类本身无法阻止内部字典被修改。这里复制的是小型结构化数据和文件路径，磁盘上的报告文件仍由原有机制核验。

## 4. 从模型请求追到工具分发

在 [executor.py](../src/autoeng_agent/core/executor.py) 搜索 async def step，按顺序读。

1. planned_step 查询 StepRun.ready_steps。先把成功 ID 交给 Plan 检查依赖，再只取 pending 的候选步骤。
2. 检查工具名、JSON 和固定工况。用户或模型提供的参数有误时，还没调用 start，步骤保持 pending，可以纠正。
3. resolve_inputs 根据 from_step 读取指定上游结果。调用 start 再次检查状态和依赖，随后才 await 真正的执行逻辑。
4. _execute_step 在查表来源、估算或报告通过各自检查后调用 succeed。报告结果包含实际测量和文件信息。journal.report_verified 继续服务于任务级记录，不再用于猜测哪个步骤成功。
5. 异常或取消会将仍在 running 的步骤标记为 failed，随后继续抛出异常。若产物已经核验，后续检查点写入失败会使任务出错，已完成的内存步骤仍保留成功状态。
6. _skip_dependents 用列表作为栈，沿 DAG 后继传播跳过状态。数据引用与 depends_on 都会生效，独立分支不受影响。

## 5. 真实执行与恢复

以下命令使用已配置的 ngspice 和项目手册环境。直接执行跳过聊天请求，查表可能仍需要本地嵌入服务。去掉 --run-plan 可以观察默认模型路径。

```powershell
$q = '请查阅 LM358B 官方数据手册，估算增益为 10 的同相放大器闭环带宽，再使用 SPICE 验证，并分析理论与仿真的偏差。'
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent $q --run-plan --trace --sqlite
```

本次真实执行的 --trace 结束摘要如下。

```text
步骤状态 lookup_01 → succeeded
步骤状态 estimate_01 → succeeded
步骤状态 simulate_01 → succeeded
```

LM358B 理论带宽 120 kHz，ngspice 测得 142.248 kHz。跨进程恢复评测中，两次运行合计只分发了一次 datasheet 和一次 spice，重复提交复用原报告。恢复时，执行器重新核验原始手册，并根据检查点阶段重建已完成的步骤。它不会假装再次发出工具请求。

本阶段的 StepRun 仅保存在内存中。--trace 显示结束时的状态快照，--sqlite 沿用已有的事件轨迹和检查点机制。未新增逐步骤数据库表。示例中的两个 RC 分支只演示状态隔离，真实执行仍限内置单工况，导入 JSON 仅供离线检查。

## 6. 自测、代码审查与面试练习

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_step_run.py tests/test_mcp_loop.py tests/test_checkpoints.py -q
```

- [状态测试](../tests/test_step_run.py) 检查非法转换、重复工具、嵌套结果隔离、失败传播和恢复顺序。
- [执行器测试](../tests/test_mcp_loop.py) 搜索 test_step_running_then_cancelled，观察一个工具仍在等待时，第二次调用如何被拦截。再读 test_step_unverified_report_is_not_a_result，比较回执丢失、数值不符与文件缺失。
- [恢复测试](../tests/test_checkpoints.py) 搜索 test_run_plan_resume_and_reuse，比较 pending 和 succeeded (restored)。

动手练习：在 step_demo.py 的 rc_b 构造参数中加入 `depends_on=("rc_a",)`，预测第 1、2 行的就绪列表，然后重新运行。若把 rc_a 的成功改为失败，先检查 rc_b 的状态，再决定是否还能调用 start。

面试练习：说明为什么需要同时保存任务状态、步骤状态和检查点。尝试用“SPICE 离线”和“SPICE 回执丢失”两个案例解释为什么二者都可能返回部分完成，但步骤分别是 skipped 和 failed。

下一阶段建议研究如何调度多个就绪步骤，以及怎样为每个分支分配独立的报告目录和失败处理策略。
