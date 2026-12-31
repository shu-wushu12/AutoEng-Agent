# Day 6.9 · 多服务评测与发布复核

## 先看分母

[固定任务](mcp_release.py) 通过真实异步循环调用 Ollama 和本机 stdio 服务。[逐题数据](mcp-baseline.json) 来自 Windows、Python 3.12、qwen3.5:4b、qwen3-embedding:0.6b、ngspice 47，使用已有本地缓存。每题重新连接服务，每题一次。故障由评测代码注入，未关闭系统进程。

| 指标 | 通过条件 | 本次 |
| --- | --- | --- |
| 工具调用正确率 | 按预期顺序匹配工具名和完整参数、步骤正常返回的次数 / 模型发起的工具请求数 | 16/16 |
| 正常任务完成率 | 直流功率、电阻、GBW、RC、增益 10 各自通过终态、步骤、分发顺序及答案检查 | 5/5 |
| 异常恢复率 | 工程计算服务离线、首次查表暂时失败后仍完成全链路 | 2/2 |
| 部分完成符合预期 | SPICE 离线，只提供带依据的估算，未声称有测量或报告 | 1/1 |
| 安全停止率 | 缺失查表服务或要求增益 20 时在模型推理前停止，没有下发任何工具 | 2/2 |

“正常完成”只统计正常组。安全停止、部分完成单独列示。工具请求包含宿主 estimate_bandwidth 和被拒绝的请求，传输层重试不会增加这个分母。固定答案用数值、单位与引用片段匹配，可能拒绝等价表达，也无法识别所有自相矛盾的自由文本。允许模型纠错后完成任务。若出现未预期的额外服务调用，则该题不通过。缺少证据以外的任意报错不能算作安全停止。

## 逐步复现

1. 按 [MCP 指南](../examples/mcp/README.md) 准备开发依赖、模型、ngspice、TI 手册、参数表及宏模型。只使用自己生成的可信索引。
2. 从仓库根目录运行下列命令。第一条只测试评分逻辑，第二条执行真实评测并写入缓存，任何场景不通过会返回非零退出码。

~~~powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest tests/test_mcp_release.py tests/test_mcp_loop.py -q
.\.venv\Scripts\python.exe -X utf8 -m evals.mcp_release
(Get-Content .autoeng-cache/mcp-results.json -Raw | ConvertFrom-Json).cases | Format-Table case,terminal,correct,requests,elapsed_ms
~~~

3. 比较 gain10 和 read_retry。两者都是三次模型请求，后者的 dispatches 多了一次查表。首次调用在客户端边界抛出暂时性错误，第二次真正访问服务。仿真应始终只执行一次。optional_down 模拟启动失败，验证可选依赖隔离能力，未测试中途断线重连。
4. 正常组端到端耗时排序为 3765、3875、4110、4375、5343 ms。P50 取中位数。P95 用向上取整的第 ceil(0.95 × 5) 项，即本次最大值。包含服务启动、模型、工具、报告及清理。五题各跑一次，不能推断线上尾延迟或泛化成功率。

## 发布检查

- 本机执行带 ngspice 的测试和上述真实评测。CI 仅验证离线测试。可用 python -m build 构建源码包，并从源码包构建 Wheel。
- 在全新虚拟环境安装 Wheel，先检查基础导入，再安装开发扩展，执行 pip check、MCP 入口及 stdio 测试。核对压缩包不含凭据、用户缓存、TI 文件和模型。
- 推送 main 后核对 Actions 的提交 SHA。Windows、Ubuntu 都通过后才在同一提交创建标签。将 Wheel、源码包、SHA256SUMS 上传到 GitHub Release。下载后可用 Get-FileHash -Algorithm SHA256 复核文件。
