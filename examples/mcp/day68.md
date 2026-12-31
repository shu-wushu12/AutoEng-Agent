# Day 6.8 · 当一个服务失效时，Agent 还能完成多少工作？

在项目根目录打开 PowerShell。前三个实验使用现有 Ollama、缓存及 ngspice。最后的 Pytest 实验可以独立运行，无需启动 Ollama。

## 1. 先建立正常对照

~~~powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent --trace --jsonl
~~~

从 [入口](../../src/autoeng_agent/mcp_agent.py) 进入 [run_mcp_agent](../../src/autoeng_agent/core/mcp_loop.py)。每次调用创建一份 Policy 和 RunTrace。正常情况模型依次请求查表、估算、仿真。估算由宿主执行，所以能看到三次 requested、两次 dispatch。最后要通过数值与文件核验才有 completed。

## 2. 按依赖决定降级

每行单独运行。脚本只替换指定服务的连接入口，没有关掉系统进程。可在每条命令后执行 `$LASTEXITCODE`。

~~~powershell
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.fault_demo engineering
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.fault_demo spice
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.fault_demo datasheet
~~~

| 注入位置 | 先预测模型轮数 | 验证终态与退出码 |
| --- | --- | --- |
| engineering | 正常路径 3 轮，估算函数在宿主 | completed，0，有测量与报告 |
| spice | 正常路径 2 轮，工具列表去掉仿真 | partial，2，只有证据与理论值 |
| datasheet | 0 轮，没有可核验的 GBW | failed，1，禁止继续猜测 |

阅读 [connect_services](../../src/autoeng_agent/mcp_router.py)。AsyncExitStack 只负责成功进入的上下文。Agent 开启 degrade 后，连接失败写入 offline，继续连接下一项。注册重名仍然抛错。Task 再根据题目决定是否可以缩减目标。RC 题只有仿真这一步，缺少 SPICE 会停止。下一道题重新建立连接，本题不自动重连。

## 3. 从一次超时区分三种动作

~~~powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent --task-timeout 0.5 --jsonl
~~~

[Policy](../../src/autoeng_agent/core/reliability.py) 默认给整题 300 秒，包括连接、推理、退避和工具调用。单服务启动 15 秒，单次 MCP 请求按工程计算、查表、仿真分别为 15 秒、Settings.timeout、45 秒。ngspice 进程另有 15 秒限制。模型单轮等待上限取 Settings.timeout 与剩余预算向上取整的较小值。外层截止时间仍然有效。

1. 模型参数不合规时，先反馈给模型重新规划，消耗 max_retries 和轮次。
2. [MCP 请求](../../src/autoeng_agent/mcp_client.py) 遇到 TimeoutError 或 ConnectionError 时归类为 MCPTransientError。仅对允许的服务与工具组合重试。默认多试一次，等待 0.2 秒。设置 `--read-retries 2` 时两次等待分别为 0.2、0.4 秒。重试复用同一会话，不保证断开的服务会恢复。协议错误和资料不足不会触发这种重试。
3. 相同查表请求重复执行不会生成新工程报告。SPICE 每执行一次却可能新增一套文件。回包丢失时无法区分“没有执行”和“完成后断线”。因此本题发出仿真请求后不自动重放。重新运行整题仍可能新增报告，跨任务去重需要持久化请求标识和服务端配合。

运行正常命令时按一次 Ctrl+C。取消会沿 await 传播，退出栈逆序清理，记录 cancelled 并重新抛出 CancelledError。总预算到期记录 timed_out。取消等待无法强制终止 asyncio.to_thread 已运行的同步 HTTP 请求，也无法撤销已写入的文件。资源清理和线程退出可能让实际退出晚于预算。

## 4. 读一份结构化日志

~~~powershell
$latest = Get-ChildItem .\.autoeng-cache\traces\*.jsonl | Sort-Object LastWriteTime -Descending | Select-Object -First 1
Get-Content -LiteralPath $latest.FullName -Encoding utf8 | ForEach-Object { $_ | ConvertFrom-Json } | Format-Table seq,elapsed_ms,event,turn,service,tool,attempt,error
~~~

同一 run_id 表示同一道题。seq 确定顺序，elapsed_ms 是从开始算起的毫秒数。相邻事件相减可估算耗时。received 只代表收到了回包，仍可能在核验阶段失败。默认只记录在内存，--jsonl 每题生成一个新文件，省略原题、参数、原始错误文本与返回内容。--trace 是单独的终端调试输出，可能包含题目内容。日志写入失败会警告并继续用内存。

## 5. 读故障注入测试

~~~powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_mcp_loop.py -v
~~~

打开 [测试文件](../../tests/test_mcp_loop.py)，先看 test_transient_read_recovery。AsyncMock.side_effect 列表依次抛两次异常、返回一次证据。read.await_count 应为 3，模型仍只调用 3 轮，仿真只调用 1 次。把 max_retries 设成 0 也能通过，由此验证两套预算相互独立。

再看 test_cancel_or_deadline。asyncio.Event 等到模拟仿真真正开始后才取消，断言异常向上传播且依次关闭 spice、datasheet、engineering。最后看 test_ambiguous_spice_timeout，检查超时后没有第二次写报告的请求。

**练习** 在 test_transient_read_recovery 的副本里把 read_retries 改成 1。预测第二次异常能否到达第三个返回值。用 pytest.raises(MCPTransientError)、await_count 和 assert_not_awaited() 分别验证异常、查表次数与仿真次数。
