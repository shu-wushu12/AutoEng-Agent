"""单型号、单参数查表。模型只申请查哪一列，约束和来源由本地程序控制。"""

import re
from dataclasses import dataclass

from autoeng_agent.exceptions import ToolArgumentError


PARTS = ("LM358", "LM358A", "LM358B", "LM358BA")
SYMBOLS = {
    "VOS": r"输入失调电压|输入偏移电压|input offset voltage|\bVOS\b",
    "GBW": r"增益带宽积|增益带宽乘积|gain bandwidth product|\bGBW\b",
    "SR": r"压摆率|转换速率|slew rate|\bSR\b",
    "PSRR": r"电源抑制比|电源纹波抑制比|\bPSRR\b",
}
LIMITS = {"min": "最小", "typ": "典型", "max": "最大"}
TOOL_NAME = "lookup_datasheet"
SCHEMA = {
    "type": "function",
    "function": {
        "name": TOOL_NAME,
        "description": "查 TI LM358 系列参数。按原题填写型号、参数和 min 最小、typ 典型或 max 最大。温度和单位由程序核对。",
        "parameters": {
            "type": "object",
            "properties": {
                "part": {"type": "string", "enum": list(PARTS)},
                "symbol": {"type": "string", "enum": list(SYMBOLS)},
                "limit": {"type": "string", "enum": list(LIMITS)},
            },
            "required": ["part", "symbol", "limit"],
            "additionalProperties": False,
        },
    },
}


@dataclass(frozen=True)
class Query:
    part: str
    symbol: str
    limit: str
    temperature: str
    unit: str | None
    default_temperature: bool


def parse_query(question):
    """仅接受能完整解释的问法，返回 Query 或要求澄清的原因。"""
    flags = re.I | re.ASCII
    rest = question.replace("℃", "°C").replace("–", "-").replace("μ", "µ")
    parts = re.findall(r"(?<![a-z0-9_-])LM\d+[a-z0-9_-]*", rest, flags)
    if len(parts) != 1 or parts[0].upper() not in PARTS:
        return "请指定一个已收录型号（LM358、LM358A、LM358B 或 LM358BA）"
    rest = rest.replace(parts[0], " ", 1)
    symbols = []
    for symbol, pattern in SYMBOLS.items():
        rest, count = re.subn(pattern, " ", rest, flags=flags)
        if count:
            symbols.append(symbol)
    if len(symbols) != 1:
        return "请指定一个可查参数（VOS、GBW、SR 或 PSRR）"
    rest = rest.replace("上限", "最大").replace("下限", "最小")
    limits = [key for key, label in LIMITS.items() if label in rest]
    if len(limits) != 1:
        return "请明确要查最小值、典型值还是最大值"
    rest = rest.replace(LIMITS[limits[0]], " ")
    temp = re.search(r"([+-]?\d+)\s*°C(?:\s*(?:到|至|~|～|to)\s*([+-]?\d+)\s*°C)?", rest)
    temperature = "TA = 25°C"
    if temp:
        start, end = temp.groups()
        temperature = f"TA = {start.lstrip('+')}°C"
        if end:
            temperature += f" to {end.lstrip('+')}°C"
        rest = rest[:temp.start()] + " " + rest[temp.end():]
    # 不删除未知条件。额外型号、负载、供电条件、第二个温度等都不能被静默忽略。
    rest = rest.replace("毫伏", "mV").replace("兆赫", "MHz")
    rest = re.sub(r"请问|请查询|查询|请查|查一下|数据手册|多少|多大|TI|[的在下时为是值，,？?。\s]", "", rest)
    if rest not in ("", "mV", "MHz", "V/µs", "dB", "µV/V"):
        return "含有暂不支持的条件或单位，请一次只查询一个参数，使用手册原单位"
    return Query(parts[0].upper(), symbols[0], limits[0], temperature, rest or None, temp is None)


def lookup(question, query, index):
    """只从原始卡片中取值。检索器只提供候选顺序。"""
    card = next((c for c in index.cards if c["part"] == query.part), None)
    if not card:
        return {"status": "insufficient", "reason": "本地知识库没有该型号"}
    chunks = card["chunks"]
    hits = index.search(question, k=len(chunks))
    units = {"VOS": "mV", "GBW": "MHz", "SR": "V/µs",
             "PSRR": "µV/V" if query.part in ("LM358B", "LM358BA") else "dB"}
    verified = []
    for hit in hits:
        if hit["part"] != query.part or hit["source"] != card["source"]:
            continue
        if {"text": hit["text"], "metadata": hit.get("metadata")} not in chunks:
            continue
        row = hit["metadata"]
        if (row["part"] != query.part or row["source"] != card["source"]
                or row["symbol"] != query.symbol):
            continue
        temperature = row["temperature"].replace("–", "-").replace("+", "")
        if temperature != query.temperature or row["unit"] != units[query.symbol]:
            continue
        if query.unit and query.unit != row["unit"]:
            continue
        value = row[query.limit]
        if value is None or not re.fullmatch(r"[±+–-]?\d+(?:\.\d+)?", value):
            continue
        verified.append(row)
    if len(verified) != 1:
        return {"status": "insufficient", "reason": (
            f"资料不足。无法唯一核实 {query.part} {query.symbol} 的{LIMITS[query.limit]}值"
            f"（{query.temperature}，{query.unit or '手册原单位'}）。"
        )}
    row = verified[0]
    return verified_result(row, query)


def verified_result(row, query):
    """格式化已经按型号、列、温度和来源核验过的参数行。"""
    return {
        "status": "verified", "part": row["part"], "symbol": row["symbol"],
        "parameter": row["parameter"], "limit": query.limit, "value": row[query.limit],
        "unit": row["unit"], "temperature": row["temperature"],
        "default_temperature": query.default_temperature, "condition": row["condition"],
        "defaults": row["defaults"], "notes": row["notes"],
        "citation": {key: row[key] for key in ("document", "source", "sha256", "page",
                                               "section", "row", "bbox")},
    }


def datasheet_registry(question, index):
    """闭包绑定真实原题和本任务的索引，模型无法传入这些对象。"""
    query = parse_query(question)

    def lookup_datasheet(part, symbol, limit):
        if isinstance(query, str):
            return {"status": "clarify", "reason": query}
        if (part, symbol, limit) != (query.part, query.symbol, query.limit):
            raise ToolArgumentError(
                f"请按原题修正为 part={query.part}, symbol={query.symbol}, limit={query.limit}"
            )
        return lookup(question, query, index)

    return {TOOL_NAME: (SCHEMA, lookup_datasheet, "datasheet")}


def render(result):
    if result["status"] != "verified":
        return result["reason"]
    ref = result["citation"]
    suffix = "（按表头默认温度）" if result["default_temperature"] else ""
    lines = [
        f"{result['part']} {result['parameter']} {LIMITS[result['limit']]}值 "
        f"{result['value']} {result['unit']}",
        f"{result['temperature']}{suffix}  {result['condition']}".strip(),
        f"表头默认条件（行内条件优先） {result['defaults']}",
        result["notes"],
        f"{ref['document']} §{ref['section']} 第 {ref['page']} 页，表格行 {ref['row']}",
        f"{ref['source']}#page={ref['page']}",
    ]
    return "\n".join(line for line in lines if line)
