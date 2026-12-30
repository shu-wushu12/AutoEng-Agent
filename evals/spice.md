# Day 5.9 · 怎样判断 Agent 完成了仿真

先读 [评测代码](spice_release.py) 的 CASES，再对照 [本次逐题记录](spice-baseline.json)。基线使用 Windows、Python 3.12、ngspice 47、qwen3.5:4b 和 qwen3-embedding:0.6b。七题中有两道 LM358B 常规题复用同一电路，仅改变问法。结果只描述这次小样本运行。

## 1. 先定义分母

| 指标 | 通过条件 | 结果 |
|---|---|---|
| 工具调用正确率 | 实际模型工具请求中，单轮只请求一个，且名称、顺序和参数符合预先写好的步骤 | 14/14 |
| 多轮任务完成率 | 两道普通 LM358B 题均按序查表、估算、仿真，并通过报告核验 | 2/2 |
| 异常恢复率 | 观察到指定错误反馈，之后按预期完成并通过核验 | 3/3 |
| 工程核验通过率 | 所有任务中，报告、PNG 文件头、CSV 交点和数值通过检查 | 7/7 |

一次模型回复可能没有请求工具。比如 100 Ω、1 nF 题共三轮，产生两次工具请求。首轮扫频上限为 100 kHz，截止点约 1.59 MHz。保持 R、C 不变扩大频段是正确动作。两次请求均计入调用分母。另两题人为插入错误阻值和跳过前置步骤，注入请求不计入模型调用。注入后的模型、工具和仿真均真实执行。实际越界恢复 1/1，注入恢复 2/2。

## 2. 核对测量依据

从 CSV 读取实部和虚部，计算幅值，再在首个下降交点两侧线性插值。RC 的阈值为 1/√2，结果应在 1/(2πRC) 的 0.1% 内。运放使用首点幅值除以 √2，并检查手册页码、GBW、估算值和带符号的偏差。两种电路的报告中，ngspice 与 Python 测量值各自相对 CSV 交点允许误差 0.01%。

LM358B 与同负载 Day 5.7 基线 142248 Hz 对照，允许 1% 回归波动。这个阈值用于发现软件或模型变化。理论 120 kHz 属于单主极点近似，+18.54% 反映它与这次仿真的差异。交点复算共享同一份扫频数据，不能验证硬件精度。

## 3. 在源码根目录复现

先安装开发依赖，按 [仿真指南](../examples/spice/agent.md) 准备两个模型、手册、TI 压缩包与 ngspice。在已配置 .venv/ngspice.txt 的 Windows 环境执行以下命令，其他环境直接设置 AUTOENG_NGSPICE 为本机程序路径。

```powershell
$py = '.\.venv\Scripts\python.exe'
$env:AUTOENG_NGSPICE = (Get-Content .venv/ngspice.txt -Raw).Trim()
& $py -m pytest -q
& $py -m evals.release
& $py -m evals.spice_release
```

逐题查看 .autoeng-cache/spice-release.json 中的 calls、feedback、engineering 和 passed。评测未通过时进程返回非零。报告保存在 .autoeng-cache/reports。模型输出可能变化，保留失败记录再定位问题。离线 CI 使用 Mock，未配置实机时跳过七项集成测试。

## 4. 发布顺序

先在本地执行 python -m build，检查源码包与 Wheel，确保包含 lm358b_gain.cir 且排除厂商数据和缓存。提交并推送 main 后，核对 Actions 的提交 SHA，等待 Windows、Ubuntu 两项都通过。给同一提交打版本标签，发布 Wheel、源码包和 SHA256SUMS。安装时可以用 Get-FileHash 核对附件。
