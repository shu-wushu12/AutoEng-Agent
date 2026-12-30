# Day 5.1 · 用已知答案检查 ngspice

完成单点验证后，继续 [Day 5.2 参数化网表与扫频测量](netlist.md)。

## 1. 准备命令行

Windows x64 可从[官方发行目录](https://sourceforge.net/projects/ngspice/files/ng-spice-rework/47/)下载 `ngspice-47_64.7z`。用 7-Zip 完整解压到例如 `E:\Tools\ngspice-47`，保留 Spice64 下的配置、库和程序。无需管理员权限或修改 PATH。在项目根目录打开 PowerShell，按实际位置设置变量。

```powershell
$spice = 'E:\Tools\ngspice-47\Spice64\bin\ngspice_con.exe'
& $spice -v
& $spice -b .\examples\spice\divider.cir
$LASTEXITCODE
& $spice -b .\examples\spice\rc.cir
$LASTEXITCODE
```

`&` 执行路径对应的程序，`-v` 显示版本，`-b` 以批处理模式读取网表。每次运行后先看退出码是否为 0，再检查数值和警告。新终端需重新设置变量。Linux 上若已安装命令行版，在仓库根目录运行 `ngspice -b examples/spice/divider.cir` 和 `ngspice -b examples/spice/rc.cir`。网表可包含控制命令，只运行自己审阅过的文件。

## 2. 从电路连接写出方程

[divider.cir](divider.cir) 第一行是标题。后续元件行按名称、两端节点、参数排列。首字母 V、R、C 分别代表独立电压源、电阻、电容。相同节点名表示导线相连，0 是参考地。1k 表示 1000，1u 表示 10⁻⁶。

```text
in (5 V) ── R1 ── out ── R2 ── 0
```

电源固定 in 相对地的电压。在 out 节点应用基尔霍夫电流定律，流出电流代数和为零。

```text
(Vout - 5)/1000 + Vout/1000 = 0
Vout = 2.5 V
I(V1) = -(5 - 2.5)/1000 = -0.0025 A
```

SPICE 的改进节点分析把节点电压和部分支路电流一起作为未知量。设 g1、g2 为两个电阻的倒数，按 in、out、电源约束三行排列，得到下面的矩阵。

```text
[ g1  -g1     1 ] [ Vin  ]   [ 0 ]
[-g1   g1+g2  0 ] [ Vout ] = [ 0 ]
[ 1    0      0 ] [ I(V1)]   [ 5 ]
```

第一行的电源电流以流入正端为正。电源对外供电，因此得到负值。线性电阻网络可以直接求解。加入二极管等非线性器件后，通常要在当前猜测点线性化并重复求解，直到满足收敛条件。

`.control` 和 `.endc` 包住命令。这里用 `op` 求直流工作点，`print` 输出电压和电流，`quit` 退出程序。`.end` 结束网表。练习时复制一份，把 R2 改为 2k，先预测输出是否升高，再核对约 3.333 V 和 −1.667 mA。

## 3. 验证交流小信号

[rc.cir](rc.cir) 将 R1 从 in 接到 out，C1 从 out 接地，输出没有额外负载。直流稳态时理想电容开路。交流分析先求工作点，再用该点附近的小信号模型求解各频率的复数电压。电容电流为 jωC 乘以电容电压，因此有

```text
(Vout - Vin)/R + jωC Vout = 0
H = Vout/Vin = 1/(1 + jωRC)
fc = 1/(2πRC) ≈ 159.154943 Hz
```

`DC 0 AC 1` 设置零直流偏置、单位交流幅值和默认零相位，因此输出数值直接对应传递函数。`.ac lin 1` 在给定起止频率只计算一个点。此处 ωRC = 1，故 H = (1 − j)/2。

| 输出 | 计算方法 | 预期 |
| --- | --- | --- |
| vm(out) | 复数模 | 0.707107 V |
| vdb(out) | 20 log₁₀(0.707107) | −3.01030 dB |
| vp(out) | 默认弧度 | −0.785398 rad，即 −45° |

终端可能将相位另列一张表。这里验证预先指定的频点。若要独立测量截止频率，需要扫频并寻找相对通带下降约 3.01 dB 的交点。若要观察上电充电过程，使用瞬态分析 `.tran`，让仿真器沿时间推进并对电容方程做数值积分。更多例子见 [ngspice 入门教程](https://ngspice.sourceforge.io/ngspice-tutorial.html)。
