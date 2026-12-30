# Day 5.5 · 从复数响应到波特图

## 1. 运行实验

在仓库根目录、已安装项目的虚拟环境内运行。缺少绘图库时先执行 `python -m pip install -e ".[plot]"`。Windows 上按实际安装位置设置控制台版 ngspice。

```powershell
$env:AUTOENG_NGSPICE = 'E:\Tools\ngspice-47\Spice64\bin\ngspice_con.exe'
.\.venv\Scripts\python.exe examples/spice/bode_rc.py
.\.venv\Scripts\python.exe -m pytest tests/test_bode.py -v
```

[示例](bode_rc.py) 每次覆盖当前目录下 .autoeng-cache/day55 中的 rc.csv 和 bode.png。默认 1 kΩ、1 μF、无额外负载。0.1 Hz 到 100 kHz 共六个十倍频程，每程 100 个间隔，共 601 行数据，另有一行表头。

## 2. 查看原始数据流

在 [rc.py](../../src/autoeng_agent/rc.py) 找到 build_rc_netlist。export_ac 默认关闭，保留 Day 5.4 的调用方式。开启后，同一次 AC 分析同时执行 meas 和 wrdata。

```spice
let h = v(out)/v(in)
let gain = mag(h)
let target = 1 / sqrt(2)
meas ac fc when gain=$&target fall=1
set wr_singlescale
set numdgt=15
wrdata ac.dat h
```

wr_singlescale 让多个向量共享一列频率轴。numdgt 在测量命令后设置，用于导出精度。h 是复数向量，因此每行有频率、实部和虚部。[bode.py](../../src/autoeng_agent/bode.py) 的 sweep_rc 在临时目录清理前读入 ac.dat。CSV 持久保存这三列和三项派生值。

## 3. 在 Python 中从 CSV 复算

```python
import numpy as np
from autoeng_agent.bode import interpolate_cutoff

data = np.loadtxt(".autoeng-cache/day55/rc.csv", delimiter=",", skiprows=1)
f, real, imag, gain, db, phase = data.T
h = real + 1j * imag
np.testing.assert_allclose(np.abs(h), gain)
np.testing.assert_allclose(20 * np.log10(np.abs(h)), db)
np.testing.assert_allclose(np.angle(h, deg=True), phase)
print(data[320:322])
print(interpolate_cutoff(f, np.abs(h)))
```

实部和虚部确定复平面中的向量。长度表示输出与输入的幅值比，方向角表示相位差。Python 用 1j 表示虚数单位。功率比用 10 log₁₀，固定相同阻抗时功率与电压平方成正比，所以电压比用 20 log₁₀。负 dB 表示幅值衰减，负相位在本例中表示输出滞后。

对一阶空载低通，H = 1/(1 + j f/fc)。当 f = fc，H = 0.5 − 0.5j，幅值为 1/√2，即 −3.0103 dB，相位 −45°。当 f 远大于 fc，幅值近似 fc/f，频率增加十倍时增益下降约 20 dB。相位趋近 −90°。

## 4. 找到下降交点

g[:-1] 和 g[1:] 将相邻采样点两两配对。用布尔条件找到左端不低于阈值、右端不高于阈值且严格下降的第一对，避免水平段除零。默认网表的第 320 和 321 号样本从零编号。

| 频率 Hz | 幅值 | 增益 dB | 相位 ° |
| ---: | ---: | ---: | ---: |
| 158.489319 | 0.708586968 | −2.992137 | −44.879937 |
| 162.181010 | 0.700416799 | −3.092869 | −45.539547 |

令 t = (1/√2 − g₁)/(g₂ − g₁)，交点为 f₁ + t(f₂ − f₁)。绘图使用对数频率轴，插值使用原始 Hz 和线性幅值。Python 函数只接收两个数组，不读取理论值或 meas 结果。两种提取方式都依赖同一次仿真的采样数据。

## 5. 核对误差与采样密度

本机理论值 159.154943092 Hz。下表按 ngspice 47 的实际显示精度记录。显示位数不能直接当成测量精度。

| 每十倍频程间隔数 | meas (Hz) | Python (Hz) |
| ---: | ---: | ---: |
| 10 | 159.204 | 159.203885 |
| 100 | 159.158 | 159.158142 |
| 1000 | 159.155 | 159.154974 |

用下面的实验改变采样密度。比较绝对误差随步长变化的趋势。

```python
from autoeng_agent.bode import sweep_rc

for n in (10, 100, 1000):
    s = sweep_rc(1000, 1e-6, points_per_decade=n)
    print(n, s.ngspice_hz, s.interpolated_hz, abs(s.interpolated_hz - s.theoretical_hz))
```

## 6. 读图与测试

plot_bode 使用两个共享横轴的 semilogx 子图。深蓝线表示理论响应，绿色空心点抽样展示仿真结果，橙色竖线标出 Python 交点。所有样本都参与分析并写入 CSV。−45° 参考线只适用于当前一阶模型。

[测试](../../tests/test_bode.py) 覆盖阈值恰好命中、无下降交点、异常数组、文件损坏、导出行数、临时目录、复数转换、CSV 和无桌面绘图。设置 AUTOENG_NGSPICE 后另运行两组实机扫频，逐点核对解析传递函数。
