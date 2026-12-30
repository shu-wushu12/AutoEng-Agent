# Day 5.7 · LM358B 同相放大器的闭环带宽

## 1. 准备与复现

本机可双击仓库根目录的 run_experiments.cmd，同时运行实验一、二和加密扫频。脚本自动切换到仓库目录并使用 .venv 中的解释器。若重新创建了虚拟环境，请按 [Day 5.8](agent.md) 恢复 ngspice 路径。交互实验使用 `.\.venv\Scripts\python.exe`，避免系统解释器找不到 autoeng_agent。

沿用 [Day 5.6 官方模型](lm358b.md) 和 [Day 5.5 绘图环境](bode.md)。在仓库根目录执行。Day 4 已有 .autoeng-cache/lm358.rows.json 时不用重新生成。若只有 SLOS068AB 的 lm358.pdf，可用开发环境运行 `python examples/pdf_demo.py` 生成表格。无需启动 Ollama。

```powershell
$env:AUTOENG_NGSPICE = 'E:\Tools\ngspice-47\Spice64\bin\ngspice_con.exe'
.\.venv\Scripts\python.exe -m examples.spice.lm358b_gain
Invoke-Item .autoeng-cache/day57/lm358b.png
.\.venv\Scripts\python.exe -m pytest tests/test_lm358b_gain.py -v
```

运行 [Python 示例](lm358b_gain.py) 时用 -m 以便复用同目录的模型加载器。每次覆盖 .autoeng-cache/day57 下的 lm358b.png、gain10.csv、dense.csv 和 feedback_only.csv。最后一列为展开相位，单位为度。

## 2. 读网表和负反馈

打开 [lm358b_gain.cir](lm358b_gain.cir)。TI 单通道模型的端口顺序为 IN+、IN−、VCC、VEE、OUT。输入 inp 接同相端，反相端改为 inv。Rf 从 out 接回 inv，Rg 从 inv 接到 0 V 中点。输出上升会提高反相端电压，使差分输入减小。

忽略输入电流，反馈系数 β = Rg/(Rf+Rg) = 0.1。由 Vout = A(Vin − βVout) 得到闭环增益 A/(1+Aβ)。在稳定线性区且环路增益幅值很大时，闭环增益接近 1/β = 10。此处信号增益和噪声增益相同。

反馈支路本身约为 10 kΩ。主实验再接 RL = 10 kΩ，输出等效电阻负载约为 5 kΩ。对照组只移除 RL，反馈网络仍存在。两组都无额外并联负载电容，供电 ±2.5 V，温度 25°C。

## 3. 先看 DC，再读 AC

foreach 让输入按 −10 mV、+10 mV、0 V 顺序取值，最后回到中点偏置。每个偏置执行 op。两点斜率 (102.587168 − (−97.379209))/20 ≈ 9.998319 V/V，单位统一为 mV。零输入时 inv 约 0.269 mV，输出 2.604 mV。失调电压按噪声增益放大，偏置电流在电阻网络产生额外压降，不能把输出偏移直接当作输入失调规格。

AC 1 用于归一化小信号响应。ngspice 在零输入直流工作点附近线性化，模拟的增益 10 不意味着在此供电下能够输出 10 V 峰值正弦波。工作点异常、供电错误或收敛警告都会导致结果被拒绝。

## 4. 比较两个频率

gbw_row 选取 [SLOS068AB 第 6 页 §5.5](https://www.ti.com/lit/ds/symlink/lm358.pdf#page=6) 的 LM358B、25°C、典型 GBW 记录，调用 Day 4 的单位转换和带宽估计。若开环响应近似单主极点且低频环路增益足够大，闭环带宽近似 GBW / 噪声增益，得到 1.2 MHz / 10 = 120 kHz。

主实验以每十倍频程 200 个间隔从 1 Hz 扫到 10 MHz。先检查 1～100 Hz 是否平坦，再取 1 Hz 的增益 9.9983184 V/V 为参考。ngspice 使用 meas 查找首次下降至 7.0698787 V/V 的交点。Python 从 wrdata 读取复数，除以通带增益后复用 Day 5.5 的线性插值。两个算法共享同一次扫频。

| 工况 | 频点 | ngspice (kHz) | Python (kHz) | 相对 120 kHz |
| --- | ---: | ---: | ---: | ---: |
| 外接 10 kΩ | 1401 | 142.248 | 142.248084 | +18.540% |
| 外接 10 kΩ，加密 | 7001 | 142.247 | 142.246884 | +18.539% |
| 仅反馈支路 | 1401 | 151.920 | 151.920170 | +26.600% |

低频约 19.99854 dB，半功率阈值约 16.98824 dB。下面用 CSV 检查 120 kHz 处相对于低频的变化。

```python
import numpy as np

data = np.loadtxt(".autoeng-cache/day57/gain10.csv", delimiter=",", skiprows=1)
f, real, imag, gain, db, phase = data.T
print(np.interp(120000, f, db) - db[0])  # 约 −2.343 dB
print(data[1030:1032])                  # 交点两侧的采样值
```

图中虚线为单极点估算，实线为 TI 模型。np.unwrap 在弧度域消除 ±π 分支跳变，再换算为角度。交点附近相位约 −46.41°，这是闭环信号相位，不能当作环路相位裕度。

加密实验只改变约 1.2 Hz，负载实验则改变约 9.67 kHz。结果支持模型对负载敏感，不能把全部偏差归因于负载。典型 GBW 及单极点近似都不保证实物闭环带宽。模型、供电、反馈及测量条件要随结果一起记录。

## 5. 看测试如何区分三种判断

[Pytest](../../tests/test_lm358b_gain.py) 分别检查数据手册型号筛选、工作点、相对增益、相位展开和交点。离线用例人为设置 150 kHz 响应，验证程序会保留与 120 kHz 的差异。实机测试记录已核对版本的回归范围，缺少模型、数据表或环境变量时跳过。测量可用、两种算法一致、满足用户带宽指标是三个不同结论。
