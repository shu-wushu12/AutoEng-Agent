# Day 6.1 · 从本地函数到 MCP 消息

在仓库根目录，用已经安装项目的虚拟环境执行。无需 Ollama、ngspice 或 MCP SDK。

```powershell
.\.venv\Scripts\python.exe -m examples.mcp.protocol_demo
.\.venv\Scripts\python.exe -m pytest tests/test_mcp_protocol_demo.py -q
```

## 按运行顺序读代码

1. [main](protocol_demo.py) 扮演 Host。它先获取工具清单，再固定选用唯一的电流工具。后续接入模型时，Host 还要决定哪些工具可以交给模型选择。
2. exchange 扮演 Client。它把请求编码为 JSON，收到响应后检查 id。这个 id 关联一次协议往返。将来接入 Agent Loop 时，模型的 tool_call_id 还需要单独保存。
3. server_reply 扮演 Server。tools/list 读取 [注册表](../../src/autoeng_agent/tools/registry.py) 中的 Schema，将 parameters 映射为 inputSchema。函数对象留在 Server 一侧。
4. tools/call 携带参数对象。为了兼容原有 dispatch，示例将该对象编码为字符串。dispatch 解析参数、绑定签名并调用 [current_amps](../../src/autoeng_agent/tools/current.py)。
5. 返回的 structuredContent 使用安培，Host 显示毫安。12 V / 2200 Ω ≈ 5.4545 mA。0 Ω 会得到 result.isError。请求不存在的工具会得到顶层 error，详见 [测试](../../tests/test_mcp_protocol_demo.py)。

## 动手验证

在 Python 交互环境导入 exchange，自己发送第四次请求，观察响应 id 和电流单位。

```python
from examples.mcp.protocol_demo import exchange

reply = exchange(4, "tools/call", {
    "name": "current_amps",
    "arguments": {"voltage_v": 5, "resistance_ohm": 1000},
})
assert reply["id"] == 4
assert reply["result"]["structuredContent"]["current_a"] == 0.005
```

本例按 [MCP 2025-11-25 工具规范](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) 演示工具消息，假定已完成[初始化](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)。只处理教学样例，所有函数在同一进程中执行，没有完整协议校验、SDK 或传输层。下一课使用官方 Python SDK 和 stdio 启动独立服务。

## Day 6.2 · 真正的 stdio 服务

在仓库根目录执行。官方 SDK 1.30.0 提供本课使用的 FastMCP，2.x 已改名为 MCPServer。此处固定 1.x 接口，协议版本由双方协商。安装开发依赖 .[dev] 也会带上 mcp 扩展。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pip install -e ".[mcp]"
.\.venv\Scripts\python.exe -X utf8 -m pip check
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.stdio_demo
```

只需启动演示客户端。它用 sys.executable 启动相同虚拟环境的服务子进程，无需监听端口、启动 Ollama 或打开第二个终端。直接执行 python -m autoeng_agent.mcp_server 时，服务会等候 stdin 上的 JSON-RPC 消息。可以按 Ctrl+C 停止手动启动的服务。

### 1. 读服务端

打开 [mcp_server.py](../../src/autoeng_agent/mcp_server.py)，先读 measure_current，再读 EngineeringServer。

- Python 加载模块时执行装饰器。@server.tool(name="current_amps") 把 measure_current 注册为名叫 current_amps 的工具。注册阶段不运行欧姆定律计算。
- Annotated 将数值类型和 Field 限制放在一起。FastMCP 根据签名生成 inputSchema，函数文档字符串成为工具说明。无默认值的参数是必填项，gt=0 生成 exclusiveMinimum。strict=True 在运行时拒绝字符串和布尔值，allow_inf_nan=False 排除非有限数。
- CurrentResult 声明返回字典的形状。SDK 据此生成 outputSchema 并输出 structuredContent。实际计算仍由原有 current_amps 完成。
- EngineeringServer 继承 FastMCP。list_tools 补充 additionalProperties=false，call_tool 拒绝额外字段，再用 super() 交给 SDK 验证和执行。声明约束和执行检查需要同时落实。
- server.run(transport="stdio") 启动消息循环。stdout 只允许发送协议消息，调试日志写 stderr。

### 2. 读客户端

打开 [stdio_demo.py](stdio_demo.py)。async def 定义协程，asyncio.run 运行它。await 等待消息时允许事件循环处理其他工作。两层 async with 在退出时先关闭会话，再清理进程和管道。

| 客户端操作 | 线路上的消息 | 检查内容 |
|---|---|---|
| initialize() | initialize 请求、响应及 notifications/initialized 通知 | 协议版本 2025-11-25、服务名称和工具能力 |
| list_tools() | tools/list | current_amps、输入与输出 Schema |
| call_tool() | tools/call | 读取 isError，再取 structuredContent 或错误文本 |

通知不带请求 ID，无需响应。客户端写入服务 stdin，服务通过 stdout 回传。客户端可以正常 print。对照 [生命周期](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle) 和 [传输规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)。

### 3. 检查结果

12 V / 2200 Ω 应得到 5.4545 mA。12 V / 0 Ω 应得到 isError=true。接着同一会话内 5 V / 1000 Ω 应得到 5.0000 mA。第三组输入由演示程序预设，本课尚未接入模型自动纠错。

已安装 dev 依赖时，运行以下命令检查 [子进程集成测试](../../tests/test_mcp_stdio.py)。测试从仓库外启动服务，检查初始化、工具发现、正常结果、六种无效输入及出错后的继续调用。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_mcp_stdio.py -q
```

## Day 6.3 · 可复用客户端与工具自动发现

在仓库根目录用开发环境运行。第一条使用固定的参数，第二条用本地 Ollama 生成一次真实的 Function Calling 请求。两条都经由独立的 FastMCP 子进程执行计算。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.discovery_demo
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.discovery_demo --model
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_mcp_client.py -q
```

预期看到 mcp_current_amps、current_a 约 0.005454545 和 5.4545 mA。模型模式还需要正在运行的 Ollama 和聊天模型，实际工具选择有波动。示例只处理一次模型请求。不要让模型提供进程启动命令。

### 1. 跟踪协程执行顺序

打开 [discovery_demo.py](discovery_demo.py) 和 [mcp_client.py](../../src/autoeng_agent/mcp_client.py)。

- 调用 async def 定义的 main 会创建协程。命令行入口 asyncio.run 驱动事件循环。已有事件循环的交互环境直接使用 await。
- async with connect_mcp() 进入时运行到 yield client。此时两个异步上下文已打开，初始化、能力检查和工具发现已完成。业务代码得到的是可直接调用的客户端。
- await 暂停当前协程等待结果，事件循环可以处理管道读写。依次 await 仍有先后关系。原有 chat 使用同步 HTTP，模型模式通过 asyncio.to_thread 把它放到工作线程，避免阻塞消息处理。
- 离开代码块时执行 finally。先让客户端失效，再由 AsyncExitStack 按相反顺序关闭会话和进程。初始化失败也会关闭已成功进入的资源。不要跨任务手动拆分进入和退出操作。

### 2. 工具发现和注册

一个客户端管理一个可信 stdio 服务。首次连接自动 refresh，工具清单变化后可以手动 await client.refresh()。逐页读取 nextCursor，直到服务没有下一页。先构造临时字典，全部检查通过后整体替换。重复游标、重名、与本地 REGISTRY 冲突等会使本次刷新失败。旧快照仍在，实际服务是否可用需要重新确认。没有订阅列表变化通知。

| MCP 工具字段 | Chat Completions 工具字段 | 处理方法 |
|---|---|---|
| name | function.name | 默认加 mcp_ 前缀，原名保存在会话的注册表中 |
| description | function.description | 缺失时用空字符串 |
| inputSchema | function.parameters | 深复制，保留 required、字段限制和嵌套结构 |
| outputSchema | 无对应输入字段 | SDK 根据发现时缓存的输出说明校验结果 |

本例直接保留对象类型的 JSON Schema，不保证所有模型都能理解每种高级约束。客户端限制模型工具名为 1 至 64 个 ASCII 字母、数字、下划线或短横线。模板面向项目现有的 Chat Completions 接口。

### 3. 亲手验证一次失败，再在同一会话重试

```python
import asyncio
import json
from autoeng_agent.exceptions import ToolExecutionError
from autoeng_agent.mcp_client import connect_mcp

async def experiment():
    async with connect_mcp() as client:
        tool = next(t for t in client.tools if t["function"]["name"] == "mcp_current_amps")
        for resistance in [0, 1000]:
            function = {
                "name": tool["function"]["name"],
                "arguments": json.dumps({"voltage_v": 5, "resistance_ohm": resistance}),
            }
            try:
                print(await client.dispatch(function))
            except ToolExecutionError as exc:
                print("服务拒绝输入", exc)

asyncio.run(experiment())
```

先收到电阻限制错误，再得到 current_a 为 0.005。重试参数由实验给出。客户端不自动重放工具请求，超时无法证明服务尚未执行。成功时优先读取 structuredContent，只有文本时返回 text 字段。图片、音频等单独内容本课未接入。

### 4. 按层定位问题

| 异常 | 先检查哪里 |
|---|---|
| ToolNotFoundError | 工具是否存在于当前快照，是否用了带前缀的名字 |
| ToolArgumentError | arguments 是否为 JSON 对象字符串，数值是否有限 |
| ToolExecutionError | 服务的 isError、参数校验或返回内容 |
| MCPClientError | 进程启动、协议、工具发现、输出验证、会话关闭或超时 |

timeout 默认为 15 秒，分别应用于初始化、整次发现和单次调用，不含进程创建及清理。外层任务取消会原样传播。

[测试](../../tests/test_mcp_client.py) 中 AsyncMock 模拟分页和异常。真实服务测试确认原工具表没有被改变，并验证同会话出错后可以继续调用。练习时可将 connect_mcp() 改为 connect_mcp(prefix="")，观察客户端拒绝覆盖本地 current_amps。

参考 [Python 异步上下文管理器](https://docs.python.org/3.12/library/contextlib.html#contextlib.asynccontextmanager)、[MCP 工具发现](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) 和 [OpenAI Function Calling](https://developers.openai.com/api/docs/guides/function-calling?api-mode=chat)。

## Day 6.4 · 直流计算工具与模型选型实验

在项目根目录运行。第一条用固定请求检查通信，第二条让本地 Ollama 看到全部三个工具并独立选择，第三条运行离线测试。两种演示都使用真实 stdio 服务。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.engineering_demo
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.engineering_demo --model
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_mcp_engineering.py tests/test_mcp_stdio.py -q
```

### 1. 读服务端

[服务端](../../src/autoeng_agent/mcp_server.py) 用三个 @server.tool 装饰器注册适配函数。参数复用 Annotated 类型别名，函数返回值定义 outputSchema。原有 tools 目录中的函数继续负责计算和工程校验。

| 模型工具名 | 输入 | 输出 | 工程条件 |
|---|---|---|---|
| mcp_current_amps | voltage_v、resistance_ohm | current_a | 电阻大于零 |
| mcp_calculate_power | voltage_v、current_a | power_w | 带符号功率，可为零 |
| mcp_calculate_resistance | voltage_v、current_a | resistance_ohm | 按关联参考方向，电压和电流非零、同号 |

输入中的 not + const 0 描述非零要求，json_schema_extra 仅补充说明。实际拒绝零值、异号和非有限结果的逻辑保留在 calculate_resistance。实测 SDK 1.30.0 对 TypedDict 电阻输出没有保留字段的正数约束，改用 Pydantic BaseModel 后，真实 tools/list 返回 exclusiveMinimum=0。客户端收到的 structuredContent 仍是字典。

### 2. 让模型自己选工具

[实验](engineering_demo.py) 通过 client.tools 取得发现的工具。每道题从独立消息开始，choose 只接收问题和完整工具列表。模型模式下，预期工具名、参数和结果只在调用后评分。没有模型请求时不会回退到固定答案。

对照 12 V 和 0.25 A 这两道题。求功率时检查 power_w 等于 3，求阻值时检查 resistance_ohm 等于 48。再把电流改成 -0.25 A，预期功率为 -3 W，理想正电阻工具应拒绝该输入。负号表达参考方向，不能自行取绝对值。

### 3. 用测试检查两条调用路径

[参数化测试](../../tests/test_mcp_engineering.py) 将相同的 JSON 参数分别发给本地 dispatch 和异步 client.dispatch，核对字段名、本地值与手算值、远端与本地值。八组正常数据覆盖零功率、负功率、两个负输入及非整数比值。三组拒绝测试共十一种输入，另有一个 Mock 固定选功率工具，三题中必须只有一道通过。真实模型评测与离线回归分开执行。

[协议测试](../../tests/test_mcp_stdio.py) 直接检查服务返回的工具集合、输入和输出 Schema。测试按名称匹配，不依赖 tools/list 的排列顺序。

## Windows PowerShell 启动排错

在新终端中，之前设置的 $py 变量不会自动保留。若看到 BadExpression，表示调用运算符 & 后没有可执行命令。先进入仓库根目录，再直接执行下面的命令。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.engineering_demo --model
```

也可双击仓库根目录的 run_engineering.cmd。该脚本自动定位项目目录，使用项目虚拟环境，完成后按键退出。命令行执行 .\run_engineering.cmd --no-pause 可跳过暂停。

## Day 6.5 · 数据手册 RAG 服务

在源码根目录运行。需要 MCP、PDF、RAG 依赖和本地 Ollama Embedding。开发环境已包含这些 Python 依赖。初次安装可执行 .\.venv\Scripts\python.exe -m pip install -e ".[mcp,pdf,rag]"。将 TI SLOS068AB 放在 .autoeng-cache/lm358.pdf，索引限本机可信缓存。首次索引构建可能较慢。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.datasheet_demo "LM358B 在 25°C 的典型 GBW 是多少 MHz？"
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.datasheet_demo --compare
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.datasheet_demo --compare --model
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_mcp_datasheet.py -q
```

1. [客户端示例](datasheet_demo.py) 通过当前解释器启动 autoeng_agent.mcp_datasheet。与工程计算服务分开启动。--cache 由宿主指定。默认直接传原题，--model 让聊天模型生成工具请求，宿主逐字比对原题后才分发，连改动标点也会拒绝。
2. [服务端](../../src/autoeng_agent/mcp_datasheet.py) 的 create_server 在一个进程里创建一个 DatasheetStore。工具接收原题 question。parse_query 无法确定条件时直接澄清，不需要加载手册。通过 asyncio.to_thread 执行同步查表，锁保护首次加载，失败后允许重新初始化。
3. 第一次有效查表解析 PDF，建立卡片并加载或构建 FAISS 索引。后续问题复用该进程的内存索引，每道有效题仍需 Embedding。更换手册或配置后重启服务。--compare 会在客户端另建一份本地索引用于对照，常规查询无需此开销。
4. [原有查询模块](../../src/autoeng_agent/tools/datasheet.py) 保留型号过滤、温度、单位、数值列和来源核验。返回 datasheet.status。verified 才包含 value、unit、temperature 和 citation，保留 ± 等原始记号。insufficient 表示资料无法核实，clarify 表示还需明确条件。缺少 PDF 或模型无法连接通过工具错误反馈。
5. [六项测试](../../tests/test_mcp_datasheet.py) 覆盖 SDK 内存通信、同进程索引复用、证据必填、初始化重试、缺少手册的真实子进程和两种模型改写。默认四题对照覆盖 1.2 MHz、3 mV、60°C 资料不足和缺少数值列。

仍限定 TI SLOS068AB 第 6、10 页、四个型号和四类参数。独立查表服务未接入多轮 Agent Loop。

## Day 6.6 · 独立 SPICE MCP 服务

在仓库根目录用 PowerShell 执行以下独立命令。默认启动客户端、服务子进程和 ngspice，无需 Ollama。只运行已审阅的本地代码和模型。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.spice_demo rc
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.spice_demo rc --r 100 --c 1e-9
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.spice_demo amp
```

### 1. 确认环境

- 源码开发环境 .[dev] 已含 Python 依赖。最小安装可用 .[mcp,plot]。按 [ngspice 指南](../spice/README.md) 配置 AUTOENG_NGSPICE，或把本机程序的完整路径单独写入 .venv/ngspice.txt。
- 运放还要有 [TI 模型](../spice/lm358b.md) .autoeng-cache/day56/slom472.zip 和 Day 4 的 .autoeng-cache/lm358.rows.json。已有 SLOS068AB PDF 时可安装 pdf 扩展并运行 .\.venv\Scripts\python.exe examples/pdf_demo.py 生成参数表。表格及目录应来自可信本地来源。更新手册后重新生成。
- [客户端](spice_demo.py) 从自身位置找到仓库缓存。只启动服务可执行 .\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_spice，进程会等待 stdin 消息。客户端示例会自行启动服务，无需手动启动。

### 2. 从工具接口追到进程

[服务端](../../src/autoeng_agent/mcp_spice.py) 的 create_server 注册两个工具。rc 使用 SI 制正数，拒绝字符串、布尔值及额外字段。amp 只接受空对象，固定同相增益 10、±2.5 V、25°C、外接 10 kΩ。程序路径、控制语句、网表、输出目录及超时均不属于模型参数。服务端检查已知 TI 库成员的版本指纹与引脚声明。

[进程层](../../src/autoeng_agent/spice.py) 用参数列表调用 subprocess.run，-n 禁用启动文件，-b 表示批处理，运放另启 PSpice 兼容模式。ngspice 控制块能执行命令，底层 run_batch 只适用于可信网表，临时目录不提供沙箱隔离。

### 3. 理解时间和文件的边界

- 工具用 asyncio.to_thread 在工作线程中完成仿真和绘图。每个服务进程一次只接受一项计算，忙时返回 busy。锁在工作线程 finally 中释放。
- ngspice 默认进程时限 15 秒，客户端给每次协议操作额外预留 30 秒。客户端停止等待并不能保证工作线程停止。不要自动重放耗时请求。可用 rc --timeout 0.0001 实验进程超时，预期返回 timeout 错误。
- 仿真层在 TemporaryDirectory 内生成网表和 ac.dat，完成读取或发生异常时清理。[报告模块](../../src/autoeng_agent/spice_reports.py) 在 reports 下的临时目录写入 Markdown、PNG、CSV，全部写完才重命名为 UUID 目录，避免把半份报告作为成功结果。files 返回本地绝对路径，适用于宿主与服务共享磁盘的情况。

### 4. 读结果

RC 以理论值选择 0.1 Hz 至 100 kHz 或 0.0001 Hz 至 1 GHz 的扫频范围，每次只启动一次仿真。带符号偏差为 100 × (插值 / 理论 − 1)，绝对值不超过 0.1% 时返回 passed，否则为 out_of_tolerance。交点提取不一致返回 measurement 错误。LM358B 使用本地表格的典型 GBW 除以 10，状态 measured 表示完成测量。仿真与理论的偏差不是硬件合格判据。simulation 表示进程失败，storage 表示文件读写异常。

### 5. 复现测试

[测试文件](../../tests/test_mcp_spice.py) 默认运行五项离线检查。以下两行一起执行，显式开启三项真实对照。若未使用 ngspice.txt，就直接设置 AUTOENG_NGSPICE 为程序完整路径。

```powershell
$env:AUTOENG_NGSPICE = (Get-Content .venv/ngspice.txt -Raw).Trim()
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_mcp_spice.py -v
```

三个实机用例分别独立运行本地函数和 MCP 服务，再比较理论值、两种交点、扫频点数、逐点复数响应、报告文件和运放工作点。两条路径共用物理模型，验证范围限于软件一致性。

## Day 6.7 · 一个异步循环连接三个 MCP 服务

在仓库根目录运行。需要开发依赖 .[dev]、本地 Ollama 的聊天及 Embedding 模型、ngspice、lm358.pdf、lm358.rows.json 和 day56/slom472.zip。资源准备见 Day 6.5 和 6.6。以下每条 PowerShell 命令均可独立使用。

```powershell
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent --trace
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent --trace "一个 48 Ω 电阻接在 12 V 电源上，求消耗的功率。"
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent --trace "LM358A 的最大输入失调电压是多少 mV？"
.\.venv\Scripts\python.exe -X utf8 -m autoeng_agent.mcp_agent --trace "仿真 RC 低通，R=1kΩ，C=1uF"
.\.venv\Scripts\python.exe -X utf8 -m examples.mcp.recovery_demo
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_mcp_loop.py -v
```

### 1. 跟踪连接与清理

从 [CLI](../../src/autoeng_agent/mcp_agent.py) 进入 [run_mcp_agent](../../src/autoeng_agent/core/mcp_loop.py)。原有 python -m autoeng_agent 保留同步本地执行路径。MCP 入口每题启动三个服务，任一服务启动失败将停止并清理。当前实现没有长期连接池。

[connect_services](../../src/autoeng_agent/mcp_router.py) 在同一异步任务内逐个 await stack.enter_async_context(connect_mcp(...))。每次成功进入后，栈会记住退出操作。打开顺序为工程、查表、仿真，退出顺序相反。每个连接内部又先关闭 ClientSession，再关闭 stdio。不要用 gather 将这些上下文的进入和退出分散到不同任务。

### 2. 工具发现与权限

Router.register 从每个客户端的 tools 快照建立两张表。schemas 保存模型可读的说明，routes 保存别名对应的服务和客户端。跨服务别名冲突会阻止启动。Task 按任务筛选工具，并检查关键工具属于预期服务。--trace 首先显示发现的全部六个 MCP 工具，后面的行才是每轮模型实际请求。被拒绝的请求不会执行。

### 3. 跟踪默认问题的三轮消息

| 轮次 | 模型请求 | 程序完成的操作 |
|---|---|---|
| 1 | mcp_lookup_datasheet | 宿主限定 LM358B 25°C 典型 GBW 子问题，查表服务返回 SLOS068AB 第 6 页第 31 行。宿主保存证据 |
| 2 | estimate_bandwidth({}) | 宿主复用 checked_estimate 核对单位、换算并回代，1.2 MHz / 10 = 120 kHz |
| 3 | mcp_simulate_lm358b_amplifier({}) | 宿主附带证据和估算值，SPICE 服务与本地表格比对后启动仿真，返回三个报告文件 |

模型根据提示和工具反馈生成请求。宿主检查调用先后关系，前两轮以 tool_call_id 关联助手请求和工具回执，最后直接渲染经过核验的结果。同步聊天函数通过 asyncio.to_thread 调用，依赖前序结果的步骤按顺序 await。

六个 MCP 工具没有带宽估算，estimate_bandwidth 是本地函数。该题只需要查表及仿真两个远端服务。工程计算服务在直流题中负责电流、功率、电阻。普通直流题的最终文字由模型生成，未做通用数值证明。

### 4. 查看模型看不到的传递数据

[客户端](../../src/autoeng_agent/mcp_client.py) 只接收宿主传入的 meta。LM358B 工具面向模型的参数保持空对象。内部约定 autoeng/estimate 携带 PDF 指纹、页码、表格行、GBW、噪声增益和理论带宽。它用于一致性检查，不提供身份认证。服务端从 [Context](../../src/autoeng_agent/mcp_spice.py) 读取后，与本机可信表格逐项比对。证据不一致在启动 ngspice 前终止。Day 6.6 独立调用仍可使用本地表格，集成任务则必须收到 evidence_checked=true。

宿主核对 GBW、理论值、两个截止频率、带符号偏差和三个文件位置及非空性。日常循环不会重算整份 CSV。报告位于 .autoeng-cache/reports 下。本次闭环带宽约 142.248 kHz，较单主极点近似偏高 18.54%，仅适用于本课固定模型和工况。

### 5. 验证恢复边界

[恢复实验](recovery_demo.py) 只替换第一轮模型输出，强制越序仿真。后续使用真实模型，实际轮数可能变化。本机先纠正顺序，第 4 轮提前回答，第 5 轮成功仿真。默认最多 5 轮、2 次纠错。一次错误批次只计一次，整批都不执行。证据不足或版本冲突直接停止。超时后不能断言工具未执行，不自动重放仿真。

[单元测试](../../tests/test_mcp_loop.py) 用 AsyncMock 模拟服务，patch 替换循环模块引用的 chat。先读 test_handoff_and_messages，再看 test_recovery、test_no_replay、test_stack_cleanup。最后一个元数据测试用真实 SDK 内存通信检查不一致时 ngspice 未被调用。

## Day 6.8 · 可靠性与故障注入

[分步实验及日志读法](day68.md) 覆盖单服务离线、只读重试、仿真防重放、任务超时与外部取消。通过 `--jsonl` 保存每题轨迹。
