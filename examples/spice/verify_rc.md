# Day 5.4 · 自动生成 RC 网表并核验截止频率

## 1. 运行六组真实仿真

在项目根目录打开 PowerShell。先完成 [Day 5.3 环境配置](python.md)。示例使用本机控制台版，其他机器可按实际位置设置。

```powershell
$env:AUTOENG_NGSPICE = 'E:\Tools\ngspice-47\Spice64\bin\ngspice_con.exe'
.\.venv\Scripts\python.exe examples/spice/verify_rc.py
```

[示例](verify_rc.py) 的每行对应一次独立仿真，PASS 指本次仿真与同一组标称 R、C 的理想公式吻合。超差会标为 FAIL，其他电路继续运行。仿真或测量异常会中止示例并显示原因。

## 2. 查看 Python 生成的文本

在项目虚拟环境的 Python 交互窗口中运行以下代码。构建文本无需安装 ngspice。

```python
from autoeng_agent.rc import build_rc_netlist, verify_rc_lowpass

print(build_rc_netlist(1000, 1e-6))
```

对照 [rc.py](../../src/autoeng_agent/rc.py) 阅读。电阻按 Ω、电容按 F、频率按 Hz 传入，1 μF 写成 1e-6。模板固定了连接关系和控制命令。输入只接受有限原生数字，字符串和布尔值都会被拒绝。正值约束避免无物理意义的 R、C。扫频起点要小于终点，本示例把每十倍频程的间隔数限定为 1 至 1000。

在 Python 的 f-string 中，单花括号用于求值，双花括号输出字面花括号。例如 `.param r_lp={r}` 生成 `.param r_lp=1000.0`，而 `R1 in out {{r_lp}}` 生成 `R1 in out {r_lp}`，留给 ngspice 解析。

Day 5.2 用 gain[0] 估计通带。这里理想电压源驱动串联 R，输出只有对地的 C。直流时电容开路，电阻没有压降，所以直流增益恰为 1。网表搜索增益第一次下降至 1/√2 的频率，避免起始频点已衰减造成的偏差。若将来加入负载或放大器，必须重新确定通带参考。

## 3. 跟踪临时文件的生命周期

在 verify_rc_lowpass 内的 run_ngspice 调用处设置断点。观察 path 和 path.exists()。TemporaryDirectory 每次分配独立目录，两个任务即使都写 lowpass.cir 也不会共用同一文件。write_text 写完会关闭文件，Windows 上的仿真器可以重新打开。run_ngspice 同步等待并把结果读入内存。单步走出 with 后再次观察 path.exists()，应为 False。正常返回和 Python 异常退出 with 时都会执行清理。需要复查网表时，可用相同参数调用 build_rc_netlist。

## 4. 分开判断测量和误差

```python
result = verify_rc_lowpass(1000, 1e-6, tolerance_percent=0.1)
print(result.theoretical_fc_hz, result.simulated_fc_hz)
print(result.relative_error_percent, result.verified)
```

时间常数 τ = RC。传递函数的模为 1/√(1 + (2πfτ)²)。在半功率点，2πfτ = 1，因此理论值为 1/(2πRC)。Python 计算此值，仿真器只得到元件参数、扫频设置和增益阈值。

相对误差百分数 = |测量值 − 理论值| / 理论值 × 100。使用未显示舍入的 Python 数值比较，等于容差时通过。0.1 表示 0.1%。这是教学实验的数值一致性标准，实际元件公差及设计目标偏差需要另算。

| 操作 | ngspice 47 本机结果 |
| --- | --- |
| 默认 1 kΩ、1 μF | 理论 159.154943 Hz，仿真 159.158 Hz，误差 0.001921%，通过 |
| 仅改 tolerance_percent=0.001 | 读到相同频率，verified 为 False |
| 仅改 points_per_decade=10 | 仿真 159.204 Hz，误差约 0.03082% |
| 仅改 start_hz=1, stop_hz=10 | 无交点，抛出 MeasurementError |

参数不合法抛出 ValueError。进程执行失败抛出 SimulationError。MeasurementError 是其子类，分别处理时先捕获子类。无测量结果时不填充理论值。

## 5. 阅读参数化测试

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_rc.py -v
.\.venv\Scripts\python.exe -m pytest -q
```

[test_rc.py](../../tests/test_rc.py) 用 parametrize 把数据表中的每一行展开成独立用例。Mock 替换 rc 模块实际引用的 run_ngspice。side_effect 在临时目录存活时读取网表并返回模拟结果，函数返回后再断言目录消失。测试还覆盖误差正负方向、容差边界、异常清理和输入校验。设置 AUTOENG_NGSPICE 会启用三项真实集成测试，未设置时自动跳过这三项。

练习：固定 1 kΩ 和 1 μF，容差改为 0.01%，对比每十倍频程 10 和 100 个间隔的结果。先预测哪个通过，再运行验证。
