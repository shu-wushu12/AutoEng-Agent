"""按任务注册受控的仿真工具。路径、网表和已核验的数值由 Python 保管。"""

import math
import re
from uuid import uuid4
from zipfile import BadZipFile

from autoeng_agent.exceptions import ToolArgumentError
from autoeng_agent.spice import MeasurementError, SimulationError
from .bandwidth import BandwidthTask, Goal, parse_goal

AMP = "simulate_lm358b_amplifier"
RC = "simulate_rc_lowpass"
PROMPT = (
    "你是工程仿真助手。每轮只调用一个工具，禁止直接回答和自行编造测量值。"
    "LM358B 任务先查 lookup_datasheet(part=LM358B,symbol=GBW,limit=typ)，"
    "再调用 estimate_bandwidth({})，最后调用 simulate_lm358b_amplifier({})。"
    "收到 error 时根据反馈修正参数或调用顺序。"
)


def schema(name, description, properties):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties,
                       "required": list(properties), "additionalProperties": False},
    }}


def parse_experiment(question):
    """从原题锁定支持的工况，拒绝未识别的额外条件。"""
    text = re.sub(r"ngspice|spice|仿真|验证|核验|对比|理论|实际|生成|工程报告|报告|波特图|绘制|"
                  r"给出|输出|分析|并|进行|使用|用|通过|请|和|与|做|帮我|根据|官方|两者之间的偏差|"
                  r"[，,。！？\s]", " ", question, flags=re.I)
    # 删除连接词时保留数字边界，避免把“1 和 2”拼成 12。
    def compact(value):
        if re.search(r"[\d.]\s+[\d.]", value):
            return ""  # 无法判断是多个数值还是分组符
        return "".join(value.split())

    if "RC" in text.upper():
        text = re.sub(r"RC|低通|滤波器|电路|截止频率|计算|估算|的", " ", text, flags=re.I)
        text = compact(text)
        match = re.fullmatch(
            r"(?:R|电阻)[=为]?(\d+(?:\.\d+)?)(k|K|M|Meg)?(?:Ω|欧姆|ohm)?"
            r"(?:C|电容)[=为]?(\d+(?:\.\d+)?)([pnuµμm]?)F", text)
        if not match:
            return "请按顺序指定电阻、电容和单位，例如「仿真 RC 低通，R=1kΩ，C=1uF」。"
        r, ru, c, cu = match.groups()
        resistance = float(r + {None: "", "k": "e3", "K": "e3", "M": "e6", "Meg": "e6"}[ru])
        capacitance = float(c + {"": "", "p": "e-12", "n": "e-9", "u": "e-6",
                                 "µ": "e-6", "μ": "e-6", "m": "e-3"}[cu])
        if not (0 < resistance < math.inf and 0 < capacitance < math.inf):
            return "电阻和电容必须为有限正数。"
        return resistance, capacitance
    goal = parse_goal(compact(text))
    if goal != Goal("LM358B", 10):
        return "当前运放仿真仅支持 LM358B 同相增益 10 的固定工况。请明确型号、同相增益和带宽。"
    return goal


def save_report(cache, title, body, sweep, figure):
    directory = cache / "reports" / uuid4().hex
    directory.mkdir(parents=True)
    sweep.save_csv(directory / "sweep.csv", unwrap=True)
    figure.savefig(directory / "bode.png", dpi=150)
    path = directory / "report.md"
    path.write_text(f"# {title}\n\n{body}\n\n![波特图](bode.png)\n\n[扫频数据](sweep.csv)\n",
                    encoding="utf-8")
    return {"status": "measured", "answer": f"{title}\n{body}\n报告文件 {path.resolve()}"}


def failure(exc, estimate=None):
    if isinstance(exc, MeasurementError):
        reason = "工作点或扫频测量未通过检查，请检查收敛、输入和扫频范围。"
    elif isinstance(exc, SimulationError):
        reason = f"仿真器执行失败。{str(exc).splitlines()[0]}"
    elif isinstance(exc, ImportError):
        reason = '缺少绘图依赖，请安装项目的 plot 或 dev 依赖。'
    elif isinstance(exc, OSError):
        reason = "请检查 TI 模型缓存、临时目录和报告目录权限。"
    else:
        reason = "请检查模型版本、压缩包内容或参数范围。"
    prefix = f"理论估算 {estimate / 1000:g} kHz。\n" if estimate is not None else ""
    return {"status": "failed", "answer": prefix + "未取得完整仿真报告。" + reason}


EXPECTED_ERRORS = (SimulationError, OSError, ValueError, BadZipFile, KeyError, ImportError)


class AmplifierTask(BandwidthTask):
    prompt = PROMPT

    def __init__(self, goal, index, cache):
        super().__init__(goal, index)
        self.cache = cache
        self.calculation = None
        self.registry[AMP] = (schema(AMP, "核验已估算的 LM358B 增益 10 电路并生成报告。", {}),
                              self.simulate, "simulation")

    @property
    def needed(self):
        if self.evidence is None:
            return "lookup_datasheet"
        return "estimate_bandwidth" if self.calculation is None else AMP

    def estimate(self):
        if self.calculation is not None:
            raise ToolArgumentError(f"已估算过带宽，请调用 {AMP}，参数为 {{}}")
        self.calculation = super().estimate()
        return {**self.calculation, "next": f"请调用 {AMP}，参数为 {{}}"}

    def simulate(self):
        if self.calculation is None:
            raise ToolArgumentError(f"尚未完成前置步骤，请先调用 {self.needed}")
        estimate = self.calculation["bandwidth_hz"]
        archive = self.cache / "day56/slom472.zip"
        if not archive.is_file():
            return {"status": "failed", "answer": self.answer(self.calculation) +
                    "\n未执行仿真。缺少 TI SLOM472 模型，请按 Day 5.6 准备 day56/slom472.zip。"}
        try:
            from autoeng_agent.amplifier import measure_gain10, plot_amplifier

            result = measure_gain10(archive, estimate)
            s = result.sweep
            body = (
                f"## 数据手册与理论计算\n\n{self.answer(self.calculation)}\n\n"
                "## TI 宏模型仿真\n\n"
                "SLOM472C，LIB Rev. B，±2.5 V，25°C。Rf 9 kΩ，Rg 1 kΩ，"
                "外接 10 kΩ，含反馈支路的等效负载约 5 kΩ。\n\n"
                f"直流增益 {result.dc_gain:.6f} V/V，零输入输出 {result.outputs[-1]*1000:+.3f} mV。"
                f"通带 {s.passband_gain:.6f} V/V，阈值 {s.passband_gain/math.sqrt(2):.6f} V/V。\n\n"
                f"ngspice 测量 {s.ngspice_hz/1000:.3f} kHz，Python 插值 "
                f"{s.interpolated_hz/1000:.6f} kHz，较理论估算偏差 {result.deviation_percent:+.2f}%。"
                "两种提取共享一次扫频。偏差可能与单极点近似和负载有关，不能据此判定实物合格。"
            )
            return save_report(self.cache, "LM358B 同相放大器带宽核验", body, s, plot_amplifier(result))
        except EXPECTED_ERRORS as exc:
            return failure(exc, estimate)


class RCTask:
    needed = RC
    prompt = "请调用 simulate_rc_lowpass，电阻换算为 Ω，电容换算为 F。遇到 error 按反馈修正。"

    def __init__(self, components, cache):
        self.components = components
        self.cache = cache
        self.expanded = False
        fields = {key: {"type": "number", "exclusiveMinimum": 0, "enum": [value]}
                  for key, value in zip(("resistance_ohm", "capacitance_farad"), components)}
        self.registry = {RC: (schema(RC, "使用题目给出的 R、C 仿真一阶空载低通并输出报告。", fields),
                              self.simulate, "simulation")}

    def simulate(self, resistance_ohm, capacitance_farad):
        for supplied, expected in zip((resistance_ohm, capacitance_farad), self.components):
            if type(supplied) not in (int, float) or supplied != expected:
                raise ToolArgumentError(f"请按原题传 resistance_ohm={self.components[0]}，"
                                        f"capacitance_farad={self.components[1]}")
        r, c = self.components
        try:
            from autoeng_agent.bode import plot_bode, sweep_rc
            from autoeng_agent.rc import rc_cutoff_hz

            theory = rc_cutoff_hz(r, c)
            start, stop = (1e-4, 1e9) if self.expanded else (0.1, 100_000)
            try:
                s = sweep_rc(r, c, start_hz=start, stop_hz=stop)
            except MeasurementError as exc:
                if not self.expanded and "out of interval" in str(exc).lower() and 1e-4 < theory < 1e9:
                    self.expanded = True
                    raise ToolArgumentError(
                        "原扫频范围内没有交点。请保持原 R、C 不变，再次调用 simulate_rc_lowpass，"
                        "程序将扩大扫频范围。"
                    ) from exc
                raise
            error = abs(s.interpolated_hz / theory - 1) * 100
            if not math.isclose(s.interpolated_hz, s.ngspice_hz, rel_tol=1e-4):
                raise MeasurementError("交点不一致")
            body = (f"R = {r:g} Ω，C = {c:g} F，理想电压源、输出空载。"
                    f"扫频 {start:g} 至 {stop:g} Hz，{len(s.frequency_hz)} 个点。\n\n"
                    f"理论值 1/(2πRC) = {theory:.6g} Hz，ngspice {s.ngspice_hz:.6g} Hz，"
                    f"Python 插值 {s.interpolated_hz:.8g} Hz。相对误差 {error:.6g}%，"
                    f"按 0.1% 数值容差{'通过' if error <= 0.1 else '超差'}。")
            return save_report(self.cache, "RC 低通截止频率核验", body, s, plot_bode(s))
        except EXPECTED_ERRORS as exc:
            return failure(exc)
