# Day 7.6 · 让项目跨会话保留设计、证据和测量

目标是解释一个具体问题。LM358B 同相放大器的增益由 10 改为 20，原来的 1.2 MHz、120 kHz 和 142.248 kHz 哪些还可以用？先预测，再对照两版记录。

## 1. 先查已有项目

在源码根目录执行。list 和 log 不启动模型或仿真器。项目名与参数会以明文保存在本地 history.sqlite3。项目 ID 用来定位记录，不能提供访问控制。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.projects list
$projectId = Read-Host '输入项目 ID'
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.projects log $projectId
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.projects show $projectId
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.projects show $projectId --revision 1
```

log 统计每版已存的测量数量。show 会重新核对手册和最近一次成功报告的文件内容。历史记录的数量不会因文件丢失而改变。要查看某一轮工具事件，可从报告目录名取出 run_id，再执行 `python -m autoeng_agent.history --run-id ID`。

## 2. 从头复现实验

以下步骤会创建新项目。请使用新项目输出的 ID。默认模板为 LM358B 同相放大器、25°C，电源为对称双电源。--rail-v 表示单侧幅值，电阻单位统一为 Ω。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.projects create "我的运放实验" --gain 10 --rail-v 2.5 --load-ohm 10000 --rg-ohm 1000
$projectId = Read-Host '输入新项目 ID'
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.projects show $projectId
```

没有 PDF、参数表或解析依赖时可以保存设计。要复核理论值，需备好 Day 4 的可信 lm358.pdf 和 lm358.rows.json。两者补齐后，执行 `projects revise` 对应的模块命令并指定 --base 当前版本号，即可在证据发生改变时生成新修订。设计与证据都没变时会拒绝空提交。

下面第一条 Agent 命令会执行真实查表和仿真，需要 Ollama、MCP、ngspice 与 TI 模型。第二条命令在另一个独立会话中只读项目摘要，不启动模型和仿真器。--new-session 会额外明文保存问答，可以省略。项目命令仍会记录运行轨迹。

```powershell
$env:AUTOENG_NGSPICE = (Get-Content .venv/ngspice.txt -Raw).Trim()
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent "验证项目" --project $projectId --new-session --trace
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent "查看项目" --project $projectId --new-session
```

再改变增益。--base 1 表示基于刚查看过的第 1 版修改。若项目已更新，先查看最新版本，再判断这次改动是否还合适。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.projects revise $projectId --base 1 --gain 20
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent "验证项目" --project $projectId --trace
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.projects log $projectId
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.projects show $projectId --revision 1
```

如果使用自定义缓存，管理入口的 --cache 跟在模块名之后、子命令之前。MCP Agent 使用同一缓存路径。只有明确的“查看项目”和“验证项目”是当前支持的项目操作。修改通过 projects revise 完成，模型没有写入设计的权限。

## 3. 用公式分析变化

| 记录 | 第 1 版 | 第 2 版 | 来源或适用范围 |
|---|---:|---:|---|
| 闭环目标增益 | 10 | 20 | 用户设定 |
| Rg | 1 kΩ | 1 kΩ | 未修改的设计约束 |
| Rf | 9 kΩ | 19 kΩ | Rf = (增益 − 1) × Rg |
| 典型 GBW | 1.2 MHz | 1.2 MHz | 核对 TI SLOS068AB §5.5 第 6 页，LM358B，25°C |
| 近似带宽 | 120 kHz | 60 kHz | 单主极点近似，GBW 除以噪声增益 |
| 仿真 | 142.248 kHz | 无 | 固定网表只覆盖第 1 版工况 |

表中数据来自本机一次实验。增益 20 的 60 kHz 是估算。更改供电或负载后，程序仍可显示基于同一手册典型值的粗估，它没有验证新的实际工作点、稳定性、摆幅、负载影响或器件额定范围。选择 Rf 时也尚未考虑标准阻值和容差。

## 4. 依次读这四段代码

### 设计与证据

[projects.py](../src/autoeng_agent/projects.py) 中 Design 保存 gain、rail_v、load_ohm 和 rg_ohm。@property 使 design.rf_ohm 看起来像字段，读取时才根据增益计算。Revision 把设计和 Evidence 绑定到一个明确的修订号。没有证据时用 None，绝不靠聊天历史凑出 GBW。

read_evidence 延迟导入 PDF 解析器，重新提取本地 PDF 并和结构化表格行比对。保存 PDF 指纹、行号和标准化的 Hz 数值。显示时复核三者。该机制用于发现资料变化，来源可信性仍取决于用户提供的本地资料。

### 追加修订

```python
design = replace(old.design, **changes)
item = Revision(project_id, base + 1, old.name, design, evidence)
save_revision(db, item)
```

replace 来自 dataclasses。假如 changes 是 {"gain": 20}，双星号展开成 gain=20，其余三个字段沿用旧值。新实例会重新执行 __post_init__。旧行保持原样。版本不符会拒绝修改，复合主键还能防止同一项目重复写入同一版本。极端并发下 SQLite 也可能报告锁竞争。

### 数据库关系

[database.py](../src/autoeng_agent/database.py) 将结构升级到 3。这个数字与项目修订号、软件发布版本独立。

```text
projects → project_revisions (project_id, revision)
                         ↑
                    project_runs → runs → run_events
                                     ↓
                               tasks → sessions
```

project_runs 同时引用运行和指定修订。会话清除时 runs.task_id 可以置空，项目报告仍能通过 run_id 找到。查看操作和拒绝执行的请求也有记录，但不算成功测量。项目只保存结构化字段和文件摘要，报告文件仍在 reports/<run_id>/ 下。

### 宿主验证

[mcp_loop.py](../src/autoeng_agent/core/mcp_loop.py) 在运行前读取一次项目快照。查看直接返回本地信息。验证时先检查工况是否等于固定网表参数，再检查手册证据。通过后复用原有查表、估算、仿真流程。MCP 的证据与项目快照不一致时在仿真前停止。

[trace_store.py](../src/autoeng_agent/trace_store.py) 在 started 事务中记录修订号，终态事务中保存已核验测量和三份文件的组合摘要。因此 v1 仿真还在运行时有人提交 v2，迟到的结果也只会写到 v1。报告摘要用于检查文件变化，无法防止同时篡改数据库和报告。数据库写入失败也不能证明仿真没有执行。

## 5. 验证和练习

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q tests/test_projects.py tests/test_mcp_loop.py -k project
```

[项目测试](../tests/test_projects.py) 在临时目录里更改 CSV、修改证据、模拟运行期间改版并清除会话，还验证了数据库升级失败能回滚。不要修改真实报告来做故障实验。

**练习**：在自己的练习项目中把 Rg 从 1 kΩ 改成 2 kΩ，保持目标增益 10。先推导 Rf，再判断理论估算是否变化、为何原仿真不能直接复用。面试时尝试用这个例子解释同一个计算值与同一个电路工况之间的区别。
