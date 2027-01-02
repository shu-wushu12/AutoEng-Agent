# Day 8.9 · Workflow 综合评测、架构审查与 v0.6.0 发布准备

本页记录本地候选版本的验证方法。包版本为 0.6.0，发布仍需核对最终提交和远端 CI。以下命令从仓库或解压后的源码包根目录执行，使用 Python 3.12。

## 1. 先写下验收标准

| 风险 | 观察什么 | 失败条件 |
| --- | --- | --- |
| 计划依赖错误 | LM358B 三层与双 RC 两层 | 依赖层次与预期不同 |
| 调度器无效等待 | 快分支完成后解锁子节点 | 子节点必须等待无关慢任务 |
| 单步与整批超时混淆 | 成功结果集合与失败原因 | 单步错误误伤独立分支，或总超时继续派发 |
| 数值或文件串用 | 两个截止频率、比值、容差、报告路径 | 工况或比值不符，或共享同一路径 |
| 恢复时重复仿真 | MCPClient.dispatch 累计调用数 | 暂停、恢复、再次恢复偏离 1、2、2 |
| 未确认结果重放 | 真实测量后注入回执丢失 | 未阻断恢复，或累计调用数不等于 2 |

计数点放在 MCP 客户端的工具请求边界。它测量宿主发出的请求次数，不能单独证明外部进程实际执行了多少次。已生成报告还要经过工程核验。对错误路径，符合预期的 partial 或 failed 也算评测通过。

## 2. 复现综合评测

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -X utf8 -m evals.workflow_release
& $py -X utf8 -m evals.workflow_release --live --repeats 3 --output .autoeng-cache/workflow-results.json
$LASTEXITCODE
```

从源码运行评测需要 dev 依赖。默认 7 项用例使用内存、受控异步回调和临时 SQLite。--live 需要配置本机 ngspice，默认增加 6 个双 RC 运行样本和 2 个故障实验，总计 15 项。报告放在临时目录，运行结束自动清理。--output 保存不含本机路径的 JSON。程序有失败用例时返回非零退出码。

打开 [workflow_release.py](../evals/workflow_release.py)，依次阅读 offline、valid、live。offline 的 slow 分支等待 child 发信号，确保调度器能及时释放下游任务。live 用 patch 临时统计真实工具调用，离开 with 后恢复原函数。对照 [JSON 基线](../evals/workflow-baseline.json) 中的 cumulative_dispatches。第一次在 B 领取前注入超时，第二次复核 A 再补 B，第三次只复核并比较。

本机 Windows 上的最终样本中，串行与并发各运行三次，中位数分别为 2657 ms 和 1400 ms，约 1.90 倍。两种模式均检查测量值与比值。耗时包含服务启动、仿真和关闭。样本很少，性能只用于同机观察，不作为 CI 通过阈值。

另运行以下两项既有评测，需已配置 Ollama、手册、TI 模型及 ngspice。

```powershell
& $py -X utf8 -m evals.mcp_release
& $py -X utf8 -m evals.persistence --live-cache .autoeng-cache
```

本机 qwen3.5:4b 与 qwen3-embedding:0.6b 的 MCP 场景通过 10/10，工具请求正确 16/16。项目验证跨进程共两次运行，查表与 SPICE 各分发一次，测量 142.248 kHz，重复请求复用。该跨进程评测使用 Day 7 工程项目。双 RC 的自动评测在同一进程中新建运行对象，通过 SQLite 接续。

## 3. 沿执行链审查架构

- [Plan](../src/autoeng_agent/plan.py) 负责结构和输入引用校验，外部 JSON 仅供离线预览。单工况 [SimulationExecutor](../src/autoeng_agent/core/executor.py) 负责模型请求和宿主直跑的共同检查。
- [Scheduler](../src/autoeng_agent/core/scheduler.py) 按空位启动任务，统一写回步骤状态。[双 RC 回调](../src/autoeng_agent/rc_batch.py) 在自己的异步任务内管理 MCP 会话与报告目录。
- [BatchCheckpoint](../src/autoeng_agent/rc_checkpoint.py) 在分发前提交条件领取。verified 恢复时复核参数、结果和文件，spice_unknown 拒绝自动重放。领取粒度为步骤。不能承诺网络、数据库和外部工具之间的全局恰好一次执行。

### 一个真实回归

[回归测试](../tests/test_workflow_release.py) 中的 bad_callback 捕获 CancelledError 后返回一个字典。修复前，单步和整批两种超时都误报 completed。修复后，调度器在交付结果前检查取消请求。

```python
result = await execute(step, inputs)
if asyncio.current_task().cancelling():
    raise asyncio.CancelledError
return result
```

检查放在 asyncio.timeout 上下文内，方便区分该上下文触发的超时与外部取消。取消依然是协作式的，不能强制终止永不让出控制权的同步代码。清理已经启动的进程和等待数据库事务可能超过预算。

```powershell
& $py -X utf8 -m pytest tests/test_workflow_release.py -q
& $py -X utf8 -m pytest -q
```

### 独立安装为什么能找到开发机遗漏的问题

首次在独立 Wheel 环境中 770 项通过，3 项真实 RC 用例失败。同一环境直接运行双 RC 命令成功。测试自动清除 AUTOENG_ 前缀的配置，导致子进程找不到 ngspice。开发环境中的 .venv/ngspice.txt 恰好提供了备用路径。[configured_ngspice](../tests/conftest.py) 仅为明确请求实机测试的用例恢复已指定的可执行文件路径，离线用例仍隔离个人配置。

## 4. 复核候选安装包

建议在新的输出目录执行构建，避免混入旧包。build 先构建 sdist，再从 sdist 构建 Wheel。基础安装验证能发现误引入 MCP 等可选依赖的问题。

```powershell
$work = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N'))
& $py -m build --outdir $work
& $py -m venv "$work\clean"
$clean = "$work\clean\Scripts\python.exe"
$wheel = (Get-ChildItem "$work\*.whl").FullName
& $clean -m pip install $wheel
& $clean -I -X utf8 -m autoeng_agent.workflow --dag
& $clean -I -X utf8 -m autoeng_agent.plan --load examples/day83.json
& $clean -m pip check
& $clean -m pip install "${wheel}[dev]"
& $clean -m pip check
& $clean -I -X utf8 -m autoeng_agent.rc_batch
& $clean -I -X utf8 -m pytest -q
```

Wheel 提供 autoeng_agent 包。源码包另含 examples、evals、tests。工作流评测命令从源码目录执行。候选资产应包含 .whl、.tar.gz 和 SHA256SUMS，不含本地数据库、密钥、手册、生成报告或模型。版本号和构建成功都不能代替 GitHub Actions 对最终提交的验证。

## 5. 面试与复盘

如何证明恢复没有重放？请解释为什么仅比较两次输出的频率还不够。为什么模拟故障要放在真实回复之后？尝试把 --repeats 改为 1，预测总用例数并观察基线如何变化。

正式发布前核对工作区、候选文件与目标提交，等待 Windows 和 Ubuntu CI 在同一提交通过，再按授权创建标签和发布附件。若源码变化，重新构建并更新校验和。
