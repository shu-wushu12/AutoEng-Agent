"""会话直流题只从带单位的用户输入重建工况，逐步核对本轮 MCP 调用。"""

import math
import re
from dataclasses import dataclass

from ..exceptions import AgentError, ToolArgumentError
from .current import current_amps
from .power import calculate_power
from .resistance import calculate_resistance

CURRENT = "mcp_current_amps"
POWER = "mcp_calculate_power"
RESISTANCE = "mcp_calculate_resistance"
EXAMPLE = "请明确给出直流工况和所求量，例如「12 V、48 Ω，求电流」或「12 V、0.25 A，求功率」。"

# 只接受已知的单位、连接词和单个求解目标。不要忽略多余数字、未知单位或限定条件。
VALUE = re.compile(
    r"(?:(电压|电流|电阻)\s*(?:改为|改成|换成|变为|为|是|=)?\s*)?"
    r"([+-]?\d+(?:\.\d+)?)\s*(kΩ|mA|Ω|V|A|欧姆|伏特|伏|安培)"
)
UNITS = {"V": ("V", 1), "伏": ("V", 1), "伏特": ("V", 1), "Ω": ("R", 1),
         "欧姆": ("R", 1), "kΩ": ("R", 1000), "A": ("I", 1), "安培": ("I", 1), "mA": ("I", .001)}
WORDS = re.compile(
    r"刚才|之前|上面|上一轮|上次|这个|那个|该|同一|相同|条件|工况|电路|直流|理想|电阻上|"
    r"电源|改成|改为|换成|变为|保持|不变|加在|已知|帮我|请问|请|再|计算|求|算一下|"
    r"是多少|多少|多大|呢|那么|那|为|是|的|下|和|与|[=，,、。？?：:\s]"
)


@dataclass(frozen=True)
class Step:
    name: str
    args: dict
    field: str
    expected: float
    label: str
    unit: str

    def check_args(self, args):
        if (not isinstance(args, dict) or args != self.args
                or any(type(value) not in (float, int) for value in args.values())):
            raise ToolArgumentError(f"请按本轮工况调用 {self.name}，参数为 {self.args}")

    def verify(self, result):
        actual = result.get(self.field) if isinstance(result, dict) else None
        if (type(actual) not in (int, float) or not math.isfinite(actual)
                or not math.isclose(actual, self.expected, rel_tol=1e-12)):
            raise AgentError("直流工具返回值与宿主复算不一致")
        return f"{self.label}为 {self.expected:.12g} {self.unit}。"


def _parse(text):
    values = {}
    for match in VALUE.finditer(text):
        label, number, unit = match.groups()
        key, scale = UNITS[unit]
        if label and {"电压": "V", "电阻": "R", "电流": "I"}[label] != key:
            return None
        value = float(number) * scale
        if key in values or not math.isfinite(value) or (key == "R" and value <= 0):
            return None
        values[key] = value
    rest = VALUE.sub(" ", text)
    target = WORDS.sub("", rest)
    if target not in ("电流", "功率", "电阻"):
        return None
    if len(values) == 1 and not re.search("改为|改成|换成|变为|不变|刚才|同一|上次", text):
        return None
    return target, values


def plan_dc(question, pairs):
    """完整新题重置工况。只沿连续可解释的用户追问继承参数。"""
    state = {}
    context = []
    for text, reply in [*pairs, (question, None)]:
        parsed = _parse(text)
        if parsed is None:
            if reply is None:
                return None, []
            state, context = {}, []
            continue
        target, values = parsed
        if len(values) >= 2:
            state, context = values, []
        elif not state or not values.keys() <= state.keys():
            if reply is None:
                return None, []
            state, context = {}, []
            continue
        else:
            state.update(values)
        if reply is not None:
            context.extend([{"role": "user", "content": text}, {"role": "assistant", "content": reply}])

    steps = []
    if state.keys() == {"V", "R"} and target in ("电流", "功率"):
        v, r = state["V"], state["R"]
        i = current_amps(v, r)
        steps.append(Step(CURRENT, dict(voltage_v=v, resistance_ohm=r), "current_a", i, "电流", "A"))
        if target == "电流":
            return steps, context
    elif state.keys() == {"V", "I"} and target in ("电阻", "功率"):
        v, i = state["V"], state["I"]
        if target == "电阻":
            r = calculate_resistance(v, i)
            return [Step(RESISTANCE, dict(voltage_v=v, current_a=i), "resistance_ohm", r, "电阻", "Ω")], context
    else:
        return None, []
    steps.append(Step(POWER, dict(voltage_v=v, current_a=i), "power_w", calculate_power(v, i), "功率", "W"))
    return steps, context
