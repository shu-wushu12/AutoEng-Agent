# Day 7.9 · v0.5.0 综合评测与发布

本节验证三个问题。退出 Python 后对话能否正确接续？仿真中断后是否会重复发送？离开开发目录后，用户安装的包能否使用持久化功能？

## 1. 先跑离线测试

从源码根目录执行。使用 Python 3.12，先按 [README](../README.md) 安装 dev 依赖。有本地 ngspice 时设置 AUTOENG_NGSPICE 为可执行文件的完整路径。

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -m pip check
& $py -X utf8 -m pytest tests/test_sessions.py tests/test_projects.py tests/test_checkpoints.py -q
& $py -X utf8 -m pytest -q
```

从 [检查点测试](../tests/test_checkpoints.py) 选择四个场景读断言。

| 故障位置 | 预期可观察结果 |
| --- | --- |
| 两个调用都未查到请求 | 唯一约束只让一个 started 事务提交，失败方不留下运行 |
| 相同运行状态下强退 | estimate_done 可接续，spice_unknown 禁止重发 |
| 工具回包丢失或最终提交失败 | 同一个请求仍不能再次分发 SPICE |
| 数据库的测量字段被单独改坏 | 项目摘要和幂等复用均拒绝采纳，不能自动重测 |

最后一种故障能通过 SQLite 的结构和外键检查。文件摘要也可能完全一致。读 [verified_measurement](../src/autoeng_agent/projects.py) 时留意数值类型、有限性、正值和两个交点的相对误差。它能发现明显不一致，无法证明数据库没有遭到有意篡改。

## 2. 分开测量 SQLite 读写

```powershell
& $py -X utf8 -m evals.persistence --samples 200
```

[benchmark](../evals/persistence.py) 使用临时目录中的磁盘数据库。先创建合成任务和完成记录，再用 perf_counter_ns 只计时 save_pair，包含新建连接、写入两条消息、提交和关闭。读取使用同一已打开的连接，查询最近八对消息并检查顺序。两个指标覆盖的步骤不同，不能用它们直接推算读写吞吐量。

本机单独运行，Windows、Python 3.12.2、SQLite 3.43.1，各 200 次，单位为毫秒。

| 操作 | P50 | P95 |
| --- | ---: | ---: |
| 保存一对问答 | 3.0790 | 3.6288 |
| 读取最近八对问答 | 0.0703 | 0.0760 |

P50 取中位数。P95 先排序，取第 ceil(0.95 × 200) 个值，即从小到大第 190 个。磁盘、杀毒软件、负载都会影响延迟。测试只验证数据与统计逻辑，不对 CI 设置这台机器的耗时上限。

## 3. 实机验证

先准备 Ollama、Qwen3.5:4B、qwen3-embedding:0.6b、MCP、可信 PDF 和索引、TI 模型与 ngspice。[Day 7.6](day76.md) 介绍固定工况。以下实验会调用本地模型和工具，MCP 综合评测会在缓存中产生新报告。

```powershell
ollama list
& $py -X utf8 -m evals.session_memory
& $py -X utf8 -m evals.mcp_release --output .autoeng-cache/day79-mcp.json
& $py -X utf8 -m evals.persistence --live-cache .autoeng-cache
```

| 评测 | 本机结果 |
| --- | --- |
| 跨进程会话 | 4/4。0.25 A、另一会话要求补参、3 W、改为 24 Ω 得 6 W。两次功率题各纠错一次 |
| MCP | 正常 5/5、恢复 2/2、部分完成 1/1、安全停止 2/2，工具请求 16/16。正常五题 P50 为 4500 ms，P95 为 5640 ms |
| 项目恢复与复用 | 三次 CLI 调用，两个运行，一次查表分发、一次仿真分发，测量 142248 Hz，重复提交命中原报告 |

在 [live](../evals/persistence.py) 中，TemporaryDirectory 只接收 lm358.pdf、lm358.rows.json、lm358-pdf.idx、day56/slom472.zip 的副本。原数据库与原报告不参与此实验。退出临时目录时自动清理实验数据。要保留可手动检查的报告，按 [Day 7.8](day78.md) 另建项目。

三次调用按以下顺序执行。

1. 用固定请求 ID 在估算后暂停。检查退出码 2 和数据库中的 partial/estimate_done。
2. 新进程用父运行 ID 恢复。再次核验本地证据，提交发送前检查点，执行仿真并保存报告摘要。
3. 再次提交原请求。检查父子关系、请求归属、运行数量、分发顺序、测量范围和报告摘要。若只判断最终回答中有 142.248，就可能漏掉重复仿真。

这是一轮本机小样本。真实模型输出可能变化，不能从这些数字推断任意任务的成功率。

## 4. 从源码包构建 Wheel，再独立安装

在仓库根目录执行。使用全新的临时目录，避免安装旧版 Wheel。

```powershell
& $py -m pip install build
$work = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N'))
& $py -m build --outdir $work
& $py -m venv "$work\clean"
$clean = "$work\clean\Scripts\python.exe"
$wheel = (Get-ChildItem "$work\*.whl").FullName
& $clean -m pip install $wheel
& $clean -I -c "from importlib.metadata import version; print(version('autoeng-agent'))"
& $clean -I -X utf8 -m autoeng_agent.projects --help
& $clean -I -X utf8 -m autoeng_agent.history --help
& $clean -m pip check
& $clean -m pip install "${wheel}[dev]"
& $clean -I -X utf8 -m autoeng_agent.mcp_agent --help
& $clean -m pytest -q
```

默认 build 先制作源码包，再从源码包构建 Wheel。全新虚拟环境可以发现开发环境中已经安装的隐式依赖。-I 排除当前目录和用户环境对模块查找的影响。-I 也会忽略 PYTHONUTF8，显式加 -X utf8 可在 Windows 的重定向输出中打印中文帮助。基础包只依赖标准库，MCP 和 PDF 等需要对应扩展。

## 5. 发布检查

只提交源码、测试、教学材料与工作流。不要提交个人数据库、模型、PDF、报告或凭据。核对 [GitHub Actions](https://github.com/shu-wushu12/AutoEng-Agent/actions/workflows/tests.yml) 的提交 SHA，等待 Windows 和 Ubuntu 两个任务通过。发布标签应指向同一提交，附件包含 Wheel、源码包与 SHA256SUMS。

复盘题：如果三次调用都返回正确带宽，如何独立证明只发送过一次仿真？如果同一个键换到另一份数据库，还能沿用上述结论吗？
