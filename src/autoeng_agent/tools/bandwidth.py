"""同相放大器的小信号带宽估算。每次 run_agent 都创建独立任务。"""

import math
import re
from copy import deepcopy
from dataclasses import dataclass

from autoeng_agent.exceptions import ToolArgumentError
from autoeng_agent.tools.datasheet import PARTS, TOOL_NAME, datasheet_registry, render


CALC = "estimate_bandwidth"
SCHEMA = {
    "type": "function",
    "function": {
        "name": CALC,
        "description": "用已核验的典型 GBW 和用户原题增益估算同相闭环带宽。需要先取得查表结果。参数为空对象。",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
}
PROMPT = (
    "你是电子工程任务规划助手。根据目标和已有工具结果选择下一步，每轮只请求一个工具。"
    "同相放大器小信号带宽估算依赖该型号典型增益带宽积 GBW。"
    "必须通过工具完成任务，不能编造数据或自行口算。若已取得证据，调用 estimate_bandwidth({})。"
    "若收到 error，按反馈调整下一步。"
)


@dataclass(frozen=True)
class Goal:
    part: str
    gain: float


def parse_goal(question):
    """保守识别单级同相、线性电压增益、默认 25°C 典型带宽。"""
    text = question.replace("℃", "°C")
    parts = re.findall(r"LM\d+[a-zA-Z0-9_-]*", text, re.I | re.ASCII)
    if len(parts) != 1 or parts[0].upper() not in PARTS:
        return "请指定一个已收录的 LM358 系列型号。"
    if "同相" not in text or "带宽" not in text:
        return "目前只估算同相放大器的闭环小信号带宽。"
    rest = text.replace(parts[0], "", 1)
    gain_pattern = r"增益\s*(?:为|是|=|取)?\s*(\d+(?:\.\d+)?)\s*(?:倍|V/V)?"
    gains = re.findall(gain_pattern, rest)
    if len(gains) != 1:
        return "请给出一个明确的线性闭环增益，例如增益为 10 倍。"
    gain = float(gains[0])
    if not math.isfinite(gain) or gain < 1:
        return "同相放大器的线性闭环增益必须是大于或等于 1 的有限数。"
    rest = re.sub(gain_pattern, "", rest)
    rest = re.sub(
        r"同相|放大器|放大电路|小信号|闭环|带宽|典型|估算|估计|计算|查询|查阅|数据手册|"
        r"使用|采用|设计|一个|要求|给出|过程|数据来源|来源|依据|结果|多少|多大|"
        r"25\s*°C|[请用的在下时为是并和及其，,、。？?：:\s]",
        "", rest,
    )
    if rest:
        return "仅支持 25°C 典型值、同相电阻反馈和线性增益。请核对附加条件或单位。"
    return Goal(parts[0].upper(), gain)


def to_hz(value, unit):
    factors = {"Hz": 1, "kHz": 1_000, "MHz": 1_000_000}
    if unit not in factors or not isinstance(value, str) or not re.fullmatch(r"\d+(?:\.\d+)?", value):
        raise ValueError("需要明确的正频率及其单位")
    hz = float(value) * factors[unit]
    if not math.isfinite(hz) or hz <= 0:
        raise ValueError("频率必须是有限正数")
    return hz


def estimate_hz(gbw_hz, noise_gain):
    return gbw_hz / noise_gain


def checked_estimate(goal, evidence):
    """独立用原单位回代，检查数量级和计算结果。"""
    if (evidence["status"] != "verified" or evidence["part"] != goal.part
            or evidence["symbol"] != "GBW" or evidence["limit"] != "typ"
            or evidence["temperature"] != "TA = 25°C" or evidence["unit"] != "MHz"
            or not evidence["citation"]["source"] or not evidence["citation"]["page"]):
        raise ValueError("缺少适用的典型 GBW 证据")
    if not math.isfinite(goal.gain) or goal.gain < 1:
        raise ValueError("噪声增益无效")
    gbw = to_hz(evidence["value"], evidence["unit"])
    bw = estimate_hz(gbw, goal.gain)
    if (not 0 < bw <= gbw
            or not math.isclose(bw * goal.gain / 1e6, float(evidence["value"]), rel_tol=1e-10)):
        raise ValueError("带宽回代核验失败")
    return {"gbw_hz": gbw, "noise_gain": goal.gain, "bandwidth_hz": bw}


class BandwidthTask:
    def __init__(self, goal, index):
        self.goal = goal
        self.evidence = None
        question = f"{goal.part} 在 25°C 的典型 GBW 是多少 MHz？"
        registry = datasheet_registry(question, index)
        schema, self._lookup, key = registry[TOOL_NAME]
        self.registry = {
            TOOL_NAME: (schema, self.lookup, key),
            CALC: (SCHEMA, self.estimate, "bandwidth"),
        }

    def lookup(self, part, symbol, limit):
        if self.evidence is not None:
            raise ToolArgumentError("已保存 GBW，请调用 estimate_bandwidth，参数为 {}")
        result = self._lookup(part, symbol, limit)
        if result["status"] == "verified":
            self.evidence = deepcopy(result)
            return {"status": "verified", "part": part, "symbol": symbol, "limit": limit,
                    "next": "证据已保存在本任务。请调用 estimate_bandwidth，参数为 {}。"}
        return result

    def estimate(self):
        if self.evidence is None:
            raise ToolArgumentError("缺少 GBW，请先调用 lookup_datasheet 查该型号 GBW 的 typ 列")
        return checked_estimate(self.goal, self.evidence)

    def answer(self, result):
        hz = result["bandwidth_hz"]
        return (
            f"{self.goal.part} 典型小信号闭环带宽约 {hz / 1000:.8g} kHz。\n"
            f"同相电阻反馈，噪声增益等于闭环增益 {self.goal.gain:.12g} V/V。\n"
            f"GBW = {self.evidence['value']} MHz = {result['gbw_hz']:.12g} Hz。\n"
            f"f₋₃dB ≈ GBW / 噪声增益 = {result['gbw_hz']:.12g} / {self.goal.gain:.12g} ≈ {hz:.8g} Hz。\n"
            "已回代核对。采用单主极点近似，非保证值，未评估大信号压摆率及负载影响。\n"
            + render(self.evidence)
        )
