# Day 5.3 · 用 Python 运行已审阅的网表

## 1. 复现上一次的测量

在已安装开发版项目的仓库根目录打开 PowerShell。下面的环境变量仅在当前终端及其子进程中有效。其他机器按实际安装路径修改，Linux 可使用 PATH 中的 ngspice。

```powershell
$env:AUTOENG_NGSPICE = 'E:\Tools\ngspice-47\Spice64\bin\ngspice_con.exe'
.\.venv\Scripts\python.exe examples/spice/run_sweep.py
```

检查 601 个采样点和最后一行的 159.158 Hz。程序路径按函数的 executable 参数、环境变量、PATH 查找。Windows 默认查 ngspice_con.exe。使用绝对路径可避免不同终端找到不同版本。

## 2. 跟着数据读代码

先打开 [run_sweep.py](run_sweep.py)。`Path(__file__).with_name("rc_sweep.cir")` 以脚本所在目录定位同级文件，即使从其他目录启动也能找到网表。然后读 [spice.py](../../src/autoeng_agent/spice.py)。

1. `run_batch` 将网表和程序路径解析为绝对路径。Python 是父进程，ngspice 是子进程。参数列表让带空格的路径保持为一个参数。默认不经过 shell。-n 跳过用户启动配置，-b 启用批处理，cwd 设为网表目录以便读取相对路径。
2. `subprocess.run` 等待子进程结束，返回 CompletedProcess。capture_output 捕获标准输出与错误流，text 让 Python 将字节解码成字符串。默认等待上限为 15 秒。超时异常用 raise ... from 保留原始原因。
3. `returncode` 非零时抛出 SimulationError。即使退出码为零，仍需检查诊断和测量值。普通 Warning 会保留在返回结果中。
4. `parse_cutoff` 按行找唯一的 fc 赋值，再对整段数值进行匹配。正则中的 ^ 锚定行首，[ \\t] 匹配水平空白，[eE] 匹配指数标记。float 将 1.59158e+02 转为 159.158。重复值、缺失值、带额外文本的结果、非有限值及非正值都会失败。
5. `run_ngspice` 要求网表遵守输出单一 fc、单位为 Hz 的约定。成功返回冻结的数据类 SimulationResult，其中包含截止频率和原始输出。MeasurementError 是 SimulationError 的子类，调用者可以分别处理，也可以统一捕获。

分压器只输出电压与电流，直接调用底层接口即可。下面代码可在项目虚拟环境的 Python 交互窗口中执行。

```python
from autoeng_agent.spice import parse_cutoff, run_batch, run_ngspice

print(parse_cutoff("fc = 1.59158e+02"))
dc = run_batch("examples/spice/divider_param.cir")
print(dc.returncode, dc.stdout, dc.stderr)
ac = run_ngspice("examples/spice/rc_sweep.cir")
print(ac.cutoff_frequency_hz)
```

## 3. 重现一个退出码为零的失败

复制 [rc_sweep.cir](rc_sweep.cir) 到本地实验目录，仅把扫频行改为 `.ac dec 100 1 10`。先用 run_batch 查看 returncode 和 stderr，再用 run_ngspice 调用同一份副本。本机 ngspice 47 返回 0，错误流含 out of interval。只扫到 10 Hz 时没有经过约 159 Hz 的交点，程序应报告 MeasurementError。检查扫频覆盖范围，不能用理论值填补缺失测量。

## 4. 脱离仿真器做单元测试

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_spice.py -q
.\.venv\Scripts\python.exe -m pytest -q
```

从 [test_spice.py](../../tests/test_spice.py) 的 test_run_sweep 读起。tmp_path 提供临时文件，monkeypatch 临时设置环境变量。patch 替换模块使用的程序查找和进程调用。return_value 模拟正常返回，side_effect 模拟启动或超时异常。测试不依赖本机安装 ngspice，真实仿真由第一步单独验证。

只运行自己审阅过的网表及其引用文件。网表控制块可以执行命令，参数列表和超时均不提供隔离。当前示例固定读取仓库内的 RC 网表，未向模型开放文件执行权限。
