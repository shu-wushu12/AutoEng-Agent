# AutoEng-Agent 开发记录

## Day 1 · v0.0.0 开发中

目标是让本机模型完成一次可核对的工程计算。项目尚未发布版本。

- [x] 检查 Python 3.12.2、pip 24.0、Git 2.56.0，创建隔离的虚拟环境。
- [x] 启动已有的 Ollama 0.40.17。
- [x] 拉取并运行 `qwen3:4b`。
- [x] 创建 GitHub 公开仓库，采用 MIT 许可证。
- [x] 通过 Python 调用本机 OpenAI 兼容接口。
- [x] 验证一次完整的工具调用。
- [x] 首次提交并推送到 main。

### 技术决策

- 优先本地推理。先用 4B 模型验证流程，观察 `ollama ps` 的实际资源分配后再考虑 8B。
- 直接用 Python 标准库发送 HTTP 请求，便于学习消息格式。暂不引入框架、数据库、检索或前端。
- 只允许执行 `current_amps`。工具参数由模型生成，执行前由 Python 检查类型、有限性和电阻范围。
- 先固定一次工具调用，保留模型请求、程序计算、模型回答三段输出，便于定位错误。

### 实测记录

- Ollama 加载 qwen3:4b，显示 100% GPU、上下文 4096。普通对话返回了电阻的中文解释。
- 第一次模型回答只有数字 5。增加要求标注单位的系统消息后，实测 5 V、1000 Ω 得到 0.005 A = 5 mA，3.3 V、330 Ω 得到 0.01 A = 10 mA。
- 临时检查通过 8 个函数用例，并模拟验证调用编号匹配及拒绝未知工具。尚未建立自动化测试文件。提示词不能保证每次回答正确。

### Day 2 目标

1. 先独立解释 `messages`、`tools`、`tool_calls` 和 `tool_call_id` 的作用。
2. 用 Pytest 固化正常计算、零电阻、错误类型等用例，离线运行。
3. 将固定的两次请求改成最小 Agent Loop。模型直接回答时退出，请求工具时执行并回传，达到最大轮数时停止。
4. 用模拟回复验证直接回答、调用后回答、重复请求触发轮数限制三种路径。

### Day 1 补充 · 工作区迁移与模型评估

- 已迁移仓库并重建虚拟环境，通过 Git 完整性检查及欧姆定律函数验证。旧入口通过 Windows 目录联接访问同一项目。
- 本机仅保留 qwen3.5:4b，已同步切换默认模型及运行说明。工具调用实测通过，5 V、1000 Ω 得到 5 mA。
- [ ] 由开发者自行决定是否安装 qwen3:8b。安装后用相同两组题比较工具参数、单位、响应时间及 ollama ps 的 CPU/GPU 分配。当前尚未实测 8B。

## Day 2 · 多工具注册与动态分发

- [x] 保留 Day 1 示例。新增 power_demo.py 和 multi_tool_demo.py，使用同一张注册表生成工具说明列表并查找本地函数。
- [x] 用 qwen3.5:4b 实测。12 V、2200 Ω 得到约 5.45 mA，12 V、2 A 得到 24 W。只给 12 V 时模型追问电流，此行为仍依赖模型。
- [x] 临时离线检查覆盖功率计算、工具参数名称、未知工具、错误类型和缺失参数。
- [x] 用 Pytest 固化工具和分发的离线测试。

## Day 2 · Pytest 自动化测试

- [x] 在项目虚拟环境中安装 pytest 9.2.0，作为开发依赖单独记录。
- [x] 工程工具 26 例、分发 8 例全部通过。包含新增的正阻值电阻工具。固定请求让测试可重复，无需模型参与。
- [x] 练习补充后，工具与分发共 50 例通过。

## Day 2 · Agent Loop

- [x] 新增 agent_loop.py，保留单次调用示例。每轮复用 REGISTRY、dispatch 和同一任务的消息历史，默认最多调用模型 5 次。最后一轮可正常作答，但不再执行新的工具请求。
- [x] 新增 9 个离线用例，覆盖直接回答、连续工具、同轮多个工具、空回复、轮数上限和参数检查。
- [x] 本地 qwen3.5:4b 实测。12 V、2200 Ω 先求电流 0.005454545454545455 A，再按原值求功率 0.06545454545454546 W，第三轮作答。
- [x] 继续实现工具异常反馈与有限重试。

## Day 2 · 工具错误恢复

- [x] 保持 dispatch 的异常接口，在 agent_loop 中生成带调用 ID 的错误消息。按任务累计纠错轮数，默认两次，受五轮推理总上限约束。
- [x] 原有 59 例加 18 个恢复测试。覆盖纠错、追问、同批部分失败、次数限制和非法 JSON 历史消息。
- [x] 模拟首轮错误，后续接本地 Qwen。原题 2200 Ω 时修正并算出约 5.45 mA，原题 0 Ω 时追问。Ollama 拒绝历史中的损坏 JSON，仅在历史副本替换为 {} 后复测通过。
- [ ] 下一步验证修正值是否与用户输入一致。追问仍结束本次任务，尚未保存跨任务历史。

## Day 3 · 从根目录脚本迁移到 Python 包

- [x] Day 2 已推送至 [f42b3f4](https://github.com/shu-wushu12/AutoEng-Agent/commit/f42b3f4)。该提交是重构前的 77 例基线。
- [x] 核心代码迁入 `src/autoeng_agent`，按 core、llm、tools 分工。examples 只调用包，包不依赖示例。记忆对照实验仍保留每轮清空历史的行为。
- [x] 使用 setuptools 和 pyproject.toml。运行时只用标准库，pytest 放在 dev 可选依赖。版本仍为 0.0.0，尚未发布。
- [x] 保留原 77 个测试 ID 和结果，清理被同名参数化函数覆盖的旧定义。新增 3 项包入口测试，共 80 例通过。新测试覆盖公开 API、命令行参数转交和仓库外运行。
- [x] 独立构建并安装 wheel，验证功率工具返回 24 W。用本地 Qwen 验证新入口连续执行电流和功率计算，结果约为 5.45 mA、65.5 mW。
- [x] 区分工具输入错误与内部实现错误，并用测试检查重试边界。

## Day 3 · 自定义异常与恢复策略

- [x] 先用 inspect.signature().bind() 检查参数，再执行工具。仅将 ToolArgumentError 和 ToolNotFoundError 反馈给模型。其余工具故障保留异常链并停止。
- [x] 区分模型连接、响应格式、轮数上限和重试上限。直接调用工具的异常类型有变化，迁移说明见 README。
- [x] 原 80 项测试更新异常断言后通过。新增参数绑定、内部故障、数值边界和模型响应等 14 项离线测试，总计 94 项通过。
- [x] 集中管理模型和循环配置，添加分级日志。

## Day 3 · 配置管理与日志

- [x] 使用标准库 dataclass 和 tomllib。每次任务加载一个冻结的 Settings 实例，优先级从高到低为显式参数、环境变量、指定 TOML 文件、默认值。保留本地回环地址和原有默认值。
- [x] CLI 设置日志级别，库不接管宿主日志。日志只记录执行元数据。教学脚本仍保留演示输出。
- [x] monkeypatch 隔离开发机环境，caplog 检查重试、日志过滤和敏感内容。基线 94 项加新增 18 项，112 项通过。
- [x] 本机示例 TOML 配合 DEBUG 环境变量，Qwen3.5-4B 三轮完成电流与功率计算，日志显示 2、4、6 条消息，重试 0 次。
- [x] 增加环境变量超时转换测试，基线为 113 项。

## Day 3 · 持续集成与 v0.1.0

- [x] 统一版本号为 0.1.0，增加发布说明、安装说明、源码包清单和 GitHub Actions 工作流。
- [x] 工作流在 Windows 与 Ubuntu 上使用 Python 3.12，从源码构建 Wheel，安装后运行 pip check 与 Pytest。CI 无需本地模型。
- 发布前核查 [Actions](https://github.com/shu-wushu12/AutoEng-Agent/actions/workflows/tests.yml) 中目标提交的两个任务，均成功才发布对应版本。发行文件见 [GitHub Releases](https://github.com/shu-wushu12/AutoEng-Agent/releases)。
- [x] 建立小型工程问答评测集，并与无检索基线对比。

## Day 4 · 工程知识库与检索基线

- [x] 4 张 TI 运放资料卡、12 道参数题。qwen3.5:4b 单次严格数值评测为无检索 1/12，完整型号检索 12/12。详见 [评测说明](evals/README.md)。
- [x] 单独示例显示原文、回答和来源。评测和示例显式关闭思考，普通 Agent 调用维持原设置。
- [x] 新增 16 个离线测试，覆盖型号边界、提示构造、数值判分与请求选项。

## Day 4.2 · Embedding 与 NumPy 向量检索

- [x] 保留完整型号过滤，按句号切分资料。四张卡都覆盖相同的三个参数，整卡的三维概念向量无法区分型号。
- [x] 手写三维概念编码、逐行 L2 归一化、余弦打分、稳定排序和 Top-K。NumPy 为 rag 和 dev 可选依赖。复现步骤见 README。
- [x] 12 道已有题均检索到对应型号和参数所在的原文。另测同义词、多参数排序、未知表达、零向量等。新增 21 项，合计 150 项离线测试通过。此次没有评测生成回答。
- [x] 在相同切分和型号过滤下对比人工向量与本地 Embedding 模型。

## Day 4.3 · 本地语义检索

- [x] 保留 qwen3.5:4b，另装 qwen3-embedding:0.6b。短片段请求设 num_ctx=2048，禁止静默截断。RTX 5060 Laptop 上 ollama ps 显示 100% GPU，SIZE 从 32K 的 4.6 GB 降到 985 MB，两次评测计数相同。
- [x] 8 条原文一次编码为 (8, 1024) 内存矩阵。一次查询只编码问题，保留型号过滤与来源。新增 9 项离线测试，总计 159 项通过。
- [x] 24 题对比见 [评测记录](evals/README.md)。语义检索提升词表外改写召回，但四道缺失题都返回了候选。
- [x] 验证候选证据并增加工程条件反例。

## Day 4.4 · 混合检索与证据充分性

- [x] 两路 Top-2 使用 RRF 合并，保留各路排名。仅支持当前卡片的单型号单参数核验，输出原文分句和来源，不用分数阈值判断可答性。
- [x] 33 题开发集对比见 [评测记录](evals/README.md)。融合后核验命中 20/22，误返回 0/11。直接扫描同型号原文核验结果相同。新增 34 项离线测试，合计 193 项通过。
- [x] 增加新问法与干扰片段，用于索引一致性实验。词表漏识别与资料缺失仍需独立标注。

## Day 4.5 · FAISS 与持久化

- [x] 共享查询编码和型号行范围，保留 NumPy 基线。新增 CPU IndexFlatIP、同分顺序处理、缓存校验和原子替换。混合检索演示通过 --faiss 启用。
- [x] 两次独立进程验证建库与加载，8 条 1024 维向量。临时 20 片段、37 题 Top-2 与 NumPy 一致。新增 10 项离线测试，共 203 项通过。
- [x] 从真实 PDF 提取表格并按型号组织结构化片段。

## Day 4.6 · TI 数据手册解析

- [x] pdfplumber 0.11.11 提取 SLOS068AB 第 6、10 页。人工对照页面确认合并格、TYP/MAX 和符号。4 个型号各 5 条记录，共 20 条，JSON 和专用 FAISS 索引只保存在本地。
- [x] 向量结果携带行级元数据。16 个直接参数问题 Top-1 命中 16/16。新增 8 项测试，本机 211 项通过。无本地 PDF 时跳过 1 项真实文件测试。
- [x] 新增独立的结构化查表工具，保留 PDF 候选演示。

## Day 4.7 · 结构化核验与工具注册

- [x] 单次任务注册 lookup_datasheet，复用 Agent Loop、动态分发和错误重试。原题约束与模型参数分开检查，按原单位和明确温度核验。未写温度时标注默认 25°C。缺少数值类型时先追问。
- [x] 查表成功由 Python 输出原始数值、条件和页码。工具结果含文件摘要、行号及坐标。未开放查表后连续计算。普通 CLI 和原有工具表保持独立。
- [x] 本机 237 项 Pytest 通过，其中 26 项新增。真实查表评测 10/10，包括 4 道取值、4 道证据不足、2 道追问。
- [x] 实现查 GBW 后估算闭环带宽，保留证据和原单位。

## Day 4.8 · 有依赖的连续工具调用

- [x] 在带宽任务中让模型每轮选择工具。Python 保存原题增益和典型 GBW 证据，拒绝先算、重复查表、同轮并发和外部覆盖。查表成功只返回回执，跳过计算工具的自然语言回答不采纳。
- [x] 统一换算到 Hz，回代核对原始 MHz。仅支持同相电阻反馈和 25°C 小信号典型估算，保留数据手册引用。增加 --trace 观察工具执行。
- [x] 新增 26 项测试，本机共 263 项通过。真实任务评测 6/6。原单参数查表独立保留。
- [x] 整合发布评测与打包检查。

## Day 4.9 · v0.2.0

- [x] 新增 12 道发布回归题，本机全部通过。提前计算的受控错误恢复另计 3/3。详细口径见 [评测说明](evals/README.md)。
- [x] 拦截同一轮重复工具 ID，补充判分器反例。带本地 PDF 的测试 268 项通过。无 PDF 时真实文件测试跳过。
- [x] 查表入口移入可安装包，保留示例入口。CI 分别检查基础安装和开发依赖安装。PDF、模型、向量缓存和个人配置不分发。
- 发行核对入口为 [Actions](https://github.com/shu-wushu12/AutoEng-Agent/actions/workflows/tests.yml) 和 [v0.2.0](https://github.com/shu-wushu12/AutoEng-Agent/releases/tag/v0.2.0)。先核对同一提交的两个平台，再发布 Wheel 和源码包。
- [ ] Day 5 先建立独立的 SPICE 小信号交流分析基线，明确模型、负载和测量条件，再比较理论带宽与仿真结果。

## Day 5.1 · 本地 SPICE 环境

- [x] 选择开源 ngspice 47 x64 控制台版。批处理可独立复现，后续便于 Python 调用。保留为可选外部程序，无需 GPU 或修改 Python 依赖。
- [x] [实验指南与网表](examples/spice/README.md) 已在 Windows 本机验证。分压输出 2.5 V，电源电流 −2.5 mA。空载 RC 在指定 159.155 Hz 处为 −3.0103 dB、−45°。原有 268 项 Pytest 通过，仿真单独实测。

## Day 5.2 · 网表与交流扫频

- [x] [参数化分压器与 RC 扫频实验](examples/spice/netlist.md) 保留 Day 5.1 基线。用输出与输入的幅值比、低频通带参考及第一次下降交点测量，理论值仅用于事后核验。
- [x] ngspice 47 实测 601 点，1k / 1u 得到 159.158 Hz，理论 159.154943 Hz，相对误差约 0.00192%。另验证改变 R、C 和每十倍频程点数的影响。

## Day 5.3 · Python 调用 ngspice

- [x] [实验与代码阅读指南](examples/spice/python.md) 覆盖 run_batch、parse_cutoff、run_ngspice。显式路径优先于 AUTOENG_NGSPICE，最后查 PATH。标准库实现，默认超时 15 秒，尚未注册为 Agent 工具。
- [x] 本机 ngspice 47 验证参数化分压、RC 扫频 159.158 Hz、无交点但退出码为 0、错误网表退出码为 1。22 项新增离线测试，完整套件 290 项通过。

## Day 5.4 · RC 自动核验

- [x] [实验指南](examples/spice/verify_rc.md) 和 verify_rc_lowpass 接口。固定理想空载拓扑、SI 数值、临时目录。用已知直流增益 1 定义半功率点，网表不含理论截止频率。默认按相对误差 ≤ 0.1% 判断。
- [x] ngspice 47 六组电路均通过。验证超差返回 False、扫频无交点抛出 MeasurementError、异常后清理文件。新增 31 项离线和 3 项可选实机测试。全量实测 324 项通过，未配置仿真器时 321 项通过、3 项跳过。

## Day 5.5 · 波特图和截止频率插值

- [x] [实验指南](examples/spice/bode.md) 说明 wrdata 三列复数输出、NumPy 幅相转换、CSV 导出及 Matplotlib 绘图。绘图依赖放在 plot 和 dev，保留基础安装。生成文件位于 .autoeng-cache/day55。
- [x] ngspice 47 实测 1 kΩ / 1 μF，601 点。理论 159.154943 Hz，meas 159.158 Hz，Python 线性插值 159.158142 Hz。两种提取方法共享一次扫频。
- [x] 新增 25 项 Pytest。设置 AUTOENG_NGSPICE 时 349 项通过，未设置时 344 项通过、5 项跳过。

## Day 5.6 · TI LM358B 工作点

- [x] [实验记录与复现步骤](examples/spice/lm358b.md)。TI SLOM472C，内部 LIB Rev. B。原文件仅留在忽略的缓存，运行时校验模型摘要和端口顺序。run_batch 可选开启 ngbehavior=ps。
- [x] 跟随器在 ngspice 47、±2.5 V、25°C、10 kΩ 接中点时三组工作点通过。零输入误差 +0.268996 mV。对照 Day 4 的 SLOS068AB §5.5。全量 360 项通过，未设置仿真器时 354 项通过、6 项跳过。
- [ ] 0～5 V、2.5 V 偏置的直接接法出现收敛警告及越轨结果，仍未验证。

## Day 5.7 · 同相增益 10 的小信号带宽

- [x] [实验指南](examples/spice/lm358b_gain.md) 记录 ±2.5 V、25°C、9 kΩ / 1 kΩ 反馈和外接 10 kΩ。三点 DC 斜率 9.998319，零输入输出 +2.604 mV。
- [x] SLOS068AB §5.5 的典型 GBW 得到 120 kHz 估算。TI 模型相对通带下降 3.0103 dB 时为 142.248 kHz（+18.54%）。加密后 142.247 kHz，去掉外接负载后 151.920 kHz。仅代表所列模型和工况，未验证实物。
- [x] 新增 12 项测试。本机全部 372 项通过，未设置仿真器时 365 项通过、7 项跳过。波特图及 CSV 位于 .autoeng-cache/day57。

## Day 5.8 · SPICE 工具与自主仿真

- [x] 修复实验一、二的环境问题。run_experiments.cmd 选用项目解释器，.venv/ngspice.txt 保存本机路径。无临时环境变量、从其他目录启动均已验证。
- [x] [实验指南](examples/spice/agent.md) 记录按任务注册、Schema 校验、重试和报告。LM358B 模型加载、仿真和固定网表移入安装包。源码包和 Wheel 已检查，TI 资源留在本地。安装构建出的 Wheel 后复现 142.248 kHz。
- [x] 本地 Qwen3.5:4b 三轮调用完成查表、估算及 LM358B 仿真。RC 低通支持原题参数核对、未找到交点后扩大频段一次。真实 100 Ω / 1 nF 任务第二轮成功。报告写入 .autoeng-cache/reports 下的独立目录。
- [x] 新增 21 项测试。配置实机时总计 393 项通过，未显式设置仿真器环境变量时 386 项通过、7 项跳过。

## Day 5.9 · v0.3.0

- [x] 修复数值拼接，新增三例解析回归及六例评测器测试。实机 Pytest 402 项通过，Day 4.9 回归 15/15。
- [x] [SPICE 综合评测](evals/spice.md) 实际调用 14/14，常规三步任务 2/2，异常恢复 3/3，工程报告 7/7。真实越界和故障注入分开记录。
- [x] 整理架构、安装说明和变更日志。发布核对以 [双平台 CI](https://github.com/shu-wushu12/AutoEng-Agent/actions/workflows/tests.yml) 和 [发行附件](https://github.com/shu-wushu12/AutoEng-Agent/releases/tag/v0.3.0) 为准。
- [ ] 下一阶段优先增加独立题集与重复运行，记录成功率波动。单电源工作点异常仍需单独定位。

## Day 6.1 · MCP 角色与工具消息

- [x] [离线实验](examples/mcp/README.md) 使用 MCP 2025-11-25 工具消息，演示 Host、Client、Server、工具发现、参数转换、结果及错误分类。
- [x] 复用 current_amps 与 dispatch，仅展示电流工具。12 V / 2200 Ω 得到 5.4545 mA，零电阻被拒绝。新增 4 项测试，本机完整测试 406 项通过。
- 技术决策：教学示例与运行时代码隔离，当前不引入 SDK、不修改 Agent Loop，不变更 v0.3.0 发布版本。
- [ ] Day 6.2 用官方 Python SDK 和 stdio 启动首个独立 MCP Server，复用电流工具并核验真实消息往返。

## Day 6.2 · FastMCP 与 stdio 子进程

- [x] 安装官方 mcp==1.30.0，使用可选 mcp 扩展，开发依赖含该扩展。沿用 FastMCP 1.x 教学接口。基础安装和 Agent Loop 保持不变。
- [x] [实验记录](examples/mcp/README.md) 说明自动 Schema、额外参数检查和输入输出管道。真实客户端与独立服务协商 2025-11-25，发现 current_amps。实测 5.4545 mA、零电阻拒绝、同会话再次成功得到 5 mA。
- [x] 原始 JSON-RPC 往返复核成功，关闭 stdin 后正常退出。新增真实子进程测试，本机 407 项通过，pip check 通过。
- [ ] Day 6.3 将示例客户端封装成可复用组件，自动发现工具并将 inputSchema 转为模型可用的 parameters。后续再接入 Agent Loop。

## Day 6.3 · MCP 客户端工程化

- [x] [客户端](src/autoeng_agent/mcp_client.py) 封装 stdio、会话、初始化、分页发现、刷新及资源清理。按会话隔离动态注册表，用 mcp_ 前缀避免与本地同名工具冲突。转换为 Chat Completions 工具格式，保留输入约束。
- [x] [实验](examples/mcp/README.md) 固定请求和真实 Ollama 请求都成功触发 FastMCP 工具，12 V / 2200 Ω 得 5.4545 mA。另验证子进程立即退出及初始化超时。
- [x] 新增 21 项 Pytest 测试，覆盖 AsyncMock 分页、参数、冲突、取消、清理和真实子进程。本机全套 428 项通过，pip check 通过。
- 当前仅连接一个可信服务，首次发现后手动刷新。未接入多轮 Agent Loop，未自动重试。基础包仍不强制安装 MCP。
- [ ] Day 6.4 迁移功率和电阻计算工具，验证多工具发现、参数与数值一致性。同步更新 Day 6.2 的单工具测试和演示。

## Day 6.4 · 三个直流工程工具接入 MCP

- [x] 新增功率与正电阻适配器，原有计算函数和客户端发现逻辑保持不变。更新 Day 6.2、6.3 示例及测试以适应多工具服务。
- [x] 用 BaseModel 保留电阻输出正数约束，协议测试覆盖实际 outputSchema。功率允许负值和零值。电阻非零、同号检查由原工程函数负责。
- [x] [实验](examples/mcp/engineering_demo.py) 固定请求 3/3，真实 Qwen3.5:4B 选择 3/3，分别得到 0.25 A、3 W、48 Ω。三道独立单轮题，尚未接入多轮 Agent Loop。
- [x] 新增 12 项测试。完整实机 Pytest 440 项通过，pip check 通过。[学习记录](examples/mcp/README.md)
- [ ] Day 6.5 设计数据手册检索 MCP 服务，保留型号、参数、工况、证据页码及资料不足状态。

## Day 6.5 · 数据手册 RAG MCP 服务

- [x] 复现 PowerShell 新会话缺少 $py 导致的 BadExpression。MCP 教程改为直接调用虚拟环境，新增 run_engineering.cmd。直接命令和从子目录启动脚本均通过 3/3。
- [x] [独立查表服务](src/autoeng_agent/mcp_datasheet.py) 复用原题解析、PDF、FAISS 和证据核验。首次有效查询延迟加载并按进程复用。使用嵌套 Pydantic 模型区分 verified、insufficient、clarify，运行故障单独返回工具错误。
- [x] [实验](examples/mcp/README.md) 直接查表和真实 Qwen3.5:4B 生成请求均完成四题全字段对照。新增 6 项离线测试，完整实机 Pytest 446 项通过，pip check 通过。
- [ ] Day 6.6 独立封装 SPICE 仿真服务，继续限制网表来源、工况及文件路径，并验证失败恢复和报告数据。Day 6.7 再统一接入 Agent Loop。

## Day 6.6 · 独立 SPICE MCP 服务

- [x] [服务](src/autoeng_agent/mcp_spice.py) 只暴露 RC 正数参数与 LM358B 固定增益 10 空参数工具。复用 Day 5 的 ngspice、TI 模型校验、工作点、扫频与数据手册表格。RC 预选频段，运放仅测量和报告偏差。
- [x] [示例](examples/mcp/spice_demo.py) 在工作线程执行仿真，服务每进程限制一个任务。进程默认 15 秒，客户端多留 30 秒。验证超时与取消等待后并发保护。报告先暂存再发布，返回 Markdown、CSV、PNG 的本机路径。
- [x] [测试](tests/test_mcp_spice.py) 五项离线加三项实机。两组 RC 截止频率约 159.158 Hz、1.59158 MHz，LM358B 约 142.248 kHz，较 120 kHz 偏差 +18.54%。逐点核对频率与复数响应。本机全套 454 项通过，pip check 通过。
- [ ] Day 6.7 将三个服务接入 Agent Loop，设计多服务路由、已核验数据传递和错误恢复。当前仍由宿主直接请求仿真，尚未串联 RAG 服务。详见 [实验指南](examples/mcp/README.md)。

## Day 6.7 · 异步 Agent Loop 与多服务集成

- [x] [统一入口](src/autoeng_agent/mcp_agent.py) 使用 AsyncExitStack 管理三个 stdio 服务及六个 MCP 工具，按任务筛选。保留原同步入口。带宽估算复用宿主 checked_estimate。
- [x] 通过 MCP 请求元数据传递原始证据位置、PDF 指纹和估算值，SPICE 复核本地表格，宿主再核验测量及报告。真实模型三轮得到 1.2 MHz、120 kHz、142.248 kHz 和 +18.54%。直流、独立查表、RC 也已实测。
- [x] [恢复实验](examples/mcp/recovery_demo.py) 首轮注入越序调用，后续由真实模型恢复，实测第 5 轮完成。新增 26 项测试，完整实机 480 项通过，pip check 通过。[阅读与复现](examples/mcp/README.md)
- [ ] Day 6.8 优先验证单服务不可用时的降级策略、取消和超时边界、执行轨迹及更多独立问题。当前每题建立三个连接，仿真不自动重放。

## Day 6.8 · Agent 可靠性与异常恢复

- [x] [按任务依赖降级](src/autoeng_agent/mcp_router.py)，底层默认严格启动。单服务启动故障注入搭配真实本地模型和其余服务，工程计算离线仍测得 142.248 kHz，SPICE 离线保留理论 120 kHz，查表离线在模型调用前停止。
- [x] [每题策略与轨迹](src/autoeng_agent/core/reliability.py) 区分总预算、单次超时、模型纠错和只读重试。仿真不自动重放，保留证据核验。实测总超时和真实会话外部取消。同步 HTTP 线程可能延后退出。
- [x] [分步实验](examples/mcp/day68.md) 与 [Mock 故障注入](tests/test_mcp_loop.py)。新增 21 项，启用 ngspice 全量 501 项通过，pip check 通过。
- [ ] Day 6.9 建议固定多任务评测集，分别统计完整完成、部分完成、错误放行、只读恢复、重复仿真次数与延迟，再做发布前检查。暂无跨任务去重、会话内重连。

## Day 6.9 · v0.4.0 多服务评测与发布

- [x] [十题实机评测](evals/mcp.md) 覆盖三个服务与六个 MCP 工具。最终一轮工具 16/16、正常 5/5、恢复 2/2、部分 1/1、安全停止 2/2。P50 4110 ms，P95 5343 ms，仅作小样本基线。
- [x] 复核报告归属、RC 工况和容差，修正被拒绝的批量工具请求漏计。任务 ID 绑定报告目录，单独使用 SPICE 服务时仍可生成独立报告。启用 ngspice 后 506 项通过。
- [x] 更新 README、变更日志、版本号和复现实验。发布依据为 [同一提交的双平台 CI](https://github.com/shu-wushu12/AutoEng-Agent/actions/workflows/tests.yml) 和 [v0.4.0 发行附件](https://github.com/shu-wushu12/AutoEng-Agent/releases/tag/v0.4.0)。
- [x] Day 7.1 先设计 SQLite 运行与轨迹存储。持久化请求 ID 与仿真去重留到 Day 7.8。

## Day 7.1 · SQLite 基础与运行记录设计

- [x] [标准库建表](src/autoeng_agent/database.py) 复用 RunTrace 的 run_id 和 seq，建立 runs、run_events、外键、状态与时间索引。报告只留可空相对路径。
- [x] [离线实验](examples/day71.md) 在独立练习库模拟 started → unsupported，关闭后重新连接并联表查询。实测使用 runs_status_started 索引，完整性检查通过，无外键违规。
- [x] [新增 9 项测试](tests/test_database.py)，启用 ngspice 后全量 515 项通过，pip check 通过。未改 Agent、MCP、JSONL 或版本号。当前无自动入库、历史导入、会话记忆和断点恢复。
- [x] Day 7.2 练习参数化 CRUD、游标、提交与回滚，重点观察有子事件时删除运行的行为。

## Day 7.2 · Python SQLite CRUD

- [x] [实验指南](examples/day72.md) 与 [临时库示例](examples/sqlite_crud.py) 复用两张表和 RunTrace，模拟 running → unsupported，演示参数绑定、游标、条件更新、提交和回滚。
- [x] 验证父记录受外键保护，按 run_id 先删事件再删运行。模拟事件主键冲突，确认状态更新一并回滚。未接入真实 Agent，未改变已有库结构。
- [x] [新增 8 项测试](tests/test_sqlite_crud.py)，启用 ngspice 后全量 523 项通过。
- [x] Day 7.3 区分 Session、Task、Message 与一次运行，设计数据模型、Repository 和结构升级策略。

## Day 7.3 · 会话、任务、消息与 Repository

- [x] [数据模型及 Repository](src/autoeng_agent/repository.py) 使用 Session、TaskRecord、Message。会话按消息 ID 回读可见文本，任务关联多次运行，事务由调用方管理。未改 Agent Loop，未自动存储消息。
- [x] [结构升级](src/autoeng_agent/database.py) 使用 PRAGMA user_version 0 → 1。实测 Day 7.1 原库副本的 1 条运行和 2 条事件保持一致，原库哈希未变。索引冲突测试验证 DDL 回滚。
- [x] [实验指南](examples/day73.md) 和 [两轮模拟会话](examples/session_demo.py)。新增 13 项测试，SQLite 相关 30 项通过，启用 ngspice 后全量 536 项通过，pip check 通过。
- [x] Day 7.4 接入 RunTrace，保留 JSONL，区分运行状态和执行事件，设计工具元数据白名单、报告关联与历史查询。

## Day 7.4 · Agent 执行轨迹持久化

- [x] [可选 SQLite 记录](src/autoeng_agent/trace_store.py) 使用队列和工作线程按序写入，结构版本 2。终态与最后事件一起提交，数据库失败停止本次记录，不重放工具。未自动存储对话。
- [x] [只读查询](src/autoeng_agent/history.py) 支持最近运行、状态筛选、单次轨迹和按终态、异常类型统计耗时。[复现实验](examples/day74.md)
- [x] Qwen3.5:4B 与 ngspice 实测 LM358B 142.248 kHz、RC 159.15814 Hz。两次运行共 30 条事件，SQLite 保留字段与 JSONL 逐条一致，报告路径均存在。
- [x] 新增 7 项测试，扩展降级与取消断言。启用 ngspice 全量 543 项通过，pip check 通过。写入中断可能遗留 running，不能推断外部操作是否完成。
- [x] Day 7.5 设计用户显式启用的会话消息留存、上下文预算、历史恢复、隔离与清除，继续区分历史消息与可信工程证据。

## Day 7.5 · 多轮对话与会话记忆

- [x] [会话入口与实验](examples/day75.md) 显式 --new-session / --session ID，按任务绑定轨迹，原题与可见答复明文成对提交。最多 8 对，默认历史预算 1024，按 UTF-8 字节加余量估算。可列出、查看和清除指定会话，保留运行与报告。
- [x] [直流追问](src/autoeng_agent/tools/session_dc.py) 从用户历次输入重建受支持的工况，每步限制工具、检查参数、复算结果。查表与仿真不继承历史证据。不提供通用对话摘要或任意电路推理。
- [x] [跨进程实机评测](evals/session_memory.py) qwen3.5:4b 四场景通过，0.25 A、空会话要求补参、3 W、改为 24 Ω 后 6 W。初版出现越序调用，改为每轮只提示当前步骤，两次功率追问各纠错一次。新增 13 项离线测试，启用 ngspice 全量 556 项通过，pip check 通过。
- [x] Day 7.6 设计工程项目记忆，区分用户约束、工具计算、可核验证据和历史消息，明确版本及失效条件。

## Day 7.6 · LM358B 工程项目记忆

- [x] [实验步骤](examples/day76.md) 与 [项目模块](src/autoeng_agent/projects.py)。设计采用追加修订，项目独立于会话，计算值从参数推导。运行绑定启动时修订，读取时复核本地手册、参数行及报告文件摘要。
- [x] 数据库结构 2 → 3，升级前后原有 5 表逐行一致。实机 Qwen3.5:4B 与 ngspice 验证 v1 增益 10 得 142.248 kHz，另一会话读取同一报告。v2 增益 20 推导 Rf 19 kΩ、估算 60 kHz，验证请求只产生 started 和 unsupported。
- [x] 新增 19 项项目测试，启用 ngspice 全量 575 项通过，pip check 通过。当前只有 LM358B 同相 25°C 设计模板，SPICE 仅支持原固定工况，未实现自动恢复或重放。
- [x] Day 7.7 设计 Checkpoint，区分已完成步骤、可重新验证的步骤和外部执行结果未知的步骤，保护工程副作用。

## Day 7.7 · Checkpoint 与任务恢复

- [x] [跨进程实验](examples/day77.md) 与 [检查点模块](src/autoeng_agent/checkpoints.py)。数据库结构 3 → 4。显式开启固定工况项目验证检查点，按修订和本地证据复核，接续生成独立运行。有后继的父运行不能再次接续。
- [x] Qwen3.5:4B 实机在估算 120 kHz 后暂停，新进程复核后仅发送一次 SPICE 请求，ngspice 得到 142.248 kHz。发送前必须提交 spice_unknown，结果未知时禁止自动重放。
- [x] [14 项专项测试](tests/test_checkpoints.py) 覆盖跨进程强制退出、回包丢失、写入失败、重复接续和 CLI 等。启用 ngspice 全量 589 项通过，pip check、SQLite 完整性与外键检查通过。
- [x] Day 7.8 设计持久化幂等性，区分跨运行的请求 ID 与单次执行的 run_id，处理重复请求及未确认结果。

## Day 7.8 · 持久化幂等性

- [x] [实验指南](examples/day78.md) 与 [结果复核](src/autoeng_agent/idempotency.py)。SQLite 4 → 5。显式请求 ID 限同一库内的 LM358B 固定工况验证。首次登记和 started 同事务，接续时更新映射，项目或修订冲突、证据异常、仿真结果未知均拒绝重发。
- [x] Qwen3.5:4B 与 ngspice 实机。第一请求在模型服务和模型目录故障后接续成功，4 次运行共 1 次 SPICE 分发。第二请求双进程并发共 1 次分发，均测得 142.248 kHz。重查第一请求仍命中原报告。
- [x] 新增 16 项测试，并扩展独立进程强退测试。检查点与幂等性共 30 项通过，全量 605 项通过。pip check、SQLite 完整性及外键检查通过。
- [x] Day 7.9 综合评测与 v0.5.0 准备，覆盖故障注入、数据一致性、性能、代码审查、打包及独立安装验证。

## Day 7.9 · 综合评测与 v0.5.0

- [x] [实验与发布步骤](examples/day79.md) 和 [隔离评测](evals/persistence.py)。本机 200 次保存问答 P50/P95 为 3.0790/3.6288 ms，热连接读取最近八对为 0.0703/0.0760 ms。
- [x] 本地会话 4/4，MCP 10/10，工具 16/16。临时工程三次命令只产生两个运行，一次查表和一次 SPICE 分发，测量 142.248 kHz，重复请求返回原报告。
- [x] 修复历史测量异常时的采纳风险。项目摘要与复用入口共用数值和文件复核。新增五项损坏测试与两项评测脚本测试，本地全量 612 项通过。
- [x] 独立环境首次验证发现三项 MCP 仿真测试依赖开发环境的 ngspice.txt。仅在这三项显式选择的实机用例中恢复 AUTOENG_NGSPICE，保持其他测试的配置隔离。
- [x] 首轮 CI 的 Ubuntu 通过，Windows 在隔离模式下使用 CP1252 打印中文帮助失败。在工作流的隔离命令显式指定 UTF-8。
- 发布流程见 [Test and build](https://github.com/shu-wushu12/AutoEng-Agent/actions/workflows/tests.yml) 和 [v0.5.0](https://github.com/shu-wushu12/AutoEng-Agent/releases/tag/v0.5.0)。正式发布时间以 GitHub 为准。

## Day 8.1 · Workflow 工作流与任务规划基础

- [x] 基于已发布的 v0.5.0（348499c），新增 [离线预览](src/autoeng_agent/workflow.py) 和 [动手实验](examples/day81.md)。固定 LM358B 工况三步、RC 低通一步。预览不启动模型、MCP 或仿真器，不写缓存。
- [x] MCP 的 Task.needed 根据当前工况、查表证据、理论估算及报告核验状态推进，和预览共用步骤定义。沿用原有工具参数检查、故障处理和 Day 7 检查点，不新增数据库表。
- [x] 新增 15 项测试。工作流和 MCP Loop 合计 65 项通过，启用 ngspice 的全量测试 627 项通过。模型提前请求仿真的模拟实验产生四次请求、两次外部分发，只有一次 SPICE 调用。
- [x] 默认 Ollama 在第六个案例遇到嵌入请求超时，中止该轮。独立端口使用同一本地模型复测 MCP 10/10，工具请求 16/16。正常、只读重试、SPICE 离线分别分发 2、3、1 次。跨进程恢复实验通过，测量 142.248 kHz，重复提交复用原报告。
- [x] Day 8.2 学习有向图与 DAG，从最后一步同时需要手册证据和估算结果开始绘制依赖关系。

## Day 8.2 · Python 图数据结构与 DAG

- [x] [依赖图](src/autoeng_agent/dag.py)、[离线分支示例](examples/dag_demo.py) 与 [手算实验](examples/day82.md)。按输出名建图，goal 为外部输入，Kahn 算法检测环并给出拓扑分层。预览和 Task.needed 使用同一套图逻辑，实际工具仍串行调用。
- [x] 新增 17 项测试，专项 82 项、启用 ngspice 全量 644 项通过。覆盖全部六种 LM358B 声明顺序、分支、错误输入、环和 1500 节点长链。独立 Ollama 服务实测 RC、LM358B 均通过，跨进程恢复只分发一次 SPICE，测得 142.248 kHz，重复请求复用报告。
- [x] Day 8.3 结构化任务计划与依赖关系，讨论步骤标识、输入引用与计划校验。

## Day 8.3 · 结构化任务计划与依赖关系

- [x] [计划模块](src/autoeng_agent/plan.py)、[双分支示例](examples/day83.json) 和 [实验教程](examples/day83.md)。JSON 格式 v1 用 step_id 定位步骤，from_step 引用产物，depends_on 只增加顺序约束。检查字段、参数、引用类型、手册来源和 DAG。
- [x] 内置单工况验证按计划选择工具和解析上游结果。导入的 JSON 仅支持离线检查和预览。未增加数据库表，未开启多分支仿真。
- [x] 新增 39 项测试，计划、图、工作流、MCP Loop 与恢复专项共 156 项通过，启用 ngspice 的全量 683 项通过。独立 Ollama 端口实测 RC 与 LM358B 成功，跨进程恢复只分发一次 SPICE，测量 142.248 kHz，重复提交复用原报告。
- [x] Day 8.4 Planner / Executor 架构，明确计划生成、校验、执行和结果归属的边界。

## Day 8.4 · Planner / Executor 架构

- [x] [规则式规划器](src/autoeng_agent/plan.py) 绑定目标和内置计划。[执行器](src/autoeng_agent/core/executor.py) 负责服务归属、就绪步骤、参数和证据检查、分发、报告核验与恢复。[实验教程](examples/day84.md) 对照模型请求和 `--run-plan`。外部 JSON 仍仅预览，无数据库迁移。
- [x] 新增 9 项测试，启用 ngspice 全量 692 项通过。独立 Ollama 端口实测默认模式与直接执行均成功，RC 为 159.15814 Hz，LM358B 理论 120 kHz、仿真 142.248 kHz。跨进程恢复两次运行合计查表、仿真各一次，重复提交复用原报告。
- [x] Day 8.5 学习按步骤 ID 管理执行状态和结果，解决多分支下同类产物的隔离问题。

## Day 8.5 · Step 执行状态与结果管理

- [x] [StepRun](src/autoeng_agent/core/step_run.py) 按步骤 ID 管理 pending、running、succeeded、failed、skipped 与独立结果快照。执行器只向下游传递已成功的产物，取消或核验失败时阻止重放，失败只沿依赖关系传播。
- [x] [实验教程](examples/day85.md) 和[双 RC 演示](examples/step_demo.py)。模型与自动执行路径均支持 --trace 结束摘要。暂停留下 pending，恢复时重新核验并标记 restored。状态保存在内存中，沿用现有数据库和单工况报告机制。
- [x] 新增 19 项测试，专项 117 项、启用 ngspice 全量 711 项通过。默认模型和直接执行均通过，LM358B 测得 142.248 kHz，RC 测得 159.15814 Hz。跨进程评测中查表、仿真各分发一次，重复提交复用结果。
- [x] Day 8.6 实现多就绪步骤调度、分支失败策略与报告目录隔离。

## Day 8.6 · 多步骤任务调度与依赖执行

- [x] [顺序调度器](src/autoeng_agent/core/scheduler.py) 按 DAG 拓扑顺序逐步选择就绪节点，按 ID 注入数据依赖，区分工作流终态。已识别的工具失败只阻断依赖分支，取消和意外异常停止调度。
- [x] [双 RC 入口](src/autoeng_agent/rc_batch.py) 和[实验教程](examples/day86.md)。内置计划默认预览，--run --trace 实际执行。每个 RC 步骤单独启动 SPICE 服务并绑定独立报告目录。未接入批次持久化或外部计划执行。
- [x] 新增 15 项测试。启用 ngspice 全量 726 项通过。真实截止频率 159.15814 Hz 和 79.578258 Hz，A/B = 2.00002。注入 A 分支错误后 B 仍实测成功，比较跳过，partial 退出码 2。
- [x] Day 8.7 实现有界异步并发调度、取消与资源回收。

## Day 8.7 · Asyncio 并发任务调度与资源管理

- [x] [调度器](src/autoeng_agent/core/scheduler.py) 用 max_concurrency 限制活动任务，FIRST_COMPLETED 后重新查询就绪节点。业务失败隔离，取消和程序异常时取消并等待剩余任务。[双 RC 入口](src/autoeng_agent/rc_batch.py) 默认串行，可选 --jobs 2。
- [x] [教程](examples/day87.md) 与[离线信号量实验](examples/concurrency_demo.py)。串行、并发各三次，批次耗时中位数分别为 2.666、1.391 秒，频率比均为 2.00002。连接后和发出工具请求后分别取消，两次均观察到两个 MCP 进程正常退出，无残留异步任务。
- [x] 新增 19 项测试，启用 ngspice 全量 745 项通过。步骤仍使用独立服务和报告目录，上限仅在批次内生效。
- [x] Day 8.8 实现批次总时间预算与取消后的结果核对。

## Day 8.8 · Workflow 超时控制、异常恢复与执行可靠性

- [x] [调度器](src/autoeng_agent/core/scheduler.py) 支持单步超时与共享截止时间，双 RC 默认 60/300 秒。区分外部取消、步骤超时、批次耗尽，修复 MCP 初始化时管道异常掩盖取消的问题。
- [x] [双 RC 检查点](src/autoeng_agent/rc_checkpoint.py) 和[教程](examples/day88.md)。--checkpoint 启用独立 rc_batches.sqlite3，分发前提交 spice_unknown，核验后保存回包与文件摘要。--resume 只恢复同一计划并复核成功结果，不重放未知步骤。原工程项目数据库未改动。
- [x] [新增 24 项测试](tests/test_workflow_recovery.py)，启用 ngspice 全量 769 项通过。实测串行总超时后恢复只补跑 B，再次恢复仅比较，A/B = 2.00002。真实报告写出后注入回执丢失，拒绝重放，累计分发 2 次。
- [x] Day 8.9 建立工作流综合评测，覆盖可靠性、异常隔离、恢复和性能。

## Day 8.9 · Workflow 综合评测、架构审查与 v0.6.0 发布准备

- [x] [综合评测](evals/workflow_release.py)、[实机基线](evals/workflow-baseline.json)、[架构审查和发布检查](examples/day89.md)。离线 7/7，含真实 ngspice 15/15。恢复累计分发 1、2、2，回执丢失后拒绝重放。串行、并发耗时中位数 2657、1400 ms。
- [x] 修复异步回调吞掉取消后误报成功，新增 4 项回归测试。启用 ngspice 全量 773 项通过。Ollama MCP 10/10，工具请求 16/16，跨进程工程验证查表和 SPICE 各一次。
- [x] 包版本调整为 0.6.0，接入 CI 离线工作流检查，准备本地候选包。正式发布前须按最终源码重新核对产物。
- [x] 获得 v0.6.0 发布授权。独立安装环境修正 ngspice 测试路径后 773 项通过。发布流程要求同一提交的 Windows、Ubuntu 检查均通过，附件包含 Wheel、源码包与 SHA256SUMS。详见 [v0.6.0 发布记录](https://github.com/shu-wushu12/AutoEng-Agent/releases/tag/v0.6.0)。
