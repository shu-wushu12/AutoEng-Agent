"""单型号、单参数查表实验。候选排序与证据判断分开。"""

import re
from dataclasses import dataclass

from autoeng_agent.rag import retrieve
from autoeng_agent.vector_search import CONCEPTS, passages, search


def fuse(manual, semantic, offset=60):
    """Reciprocal Rank Fusion。同一片段在每路最多贡献一次。"""
    merged = {}
    for channel, hits in (("manual", manual), ("semantic", semantic)):
        for position, hit in enumerate(hits, start=1):
            key = (hit["part"], hit["source"], hit["text"])
            row = merged.setdefault(key, {**hit, "score": 0.0})
            if channel not in row:
                row[channel] = position
                row["score"] += 1 / (offset + position)
    return sorted(merged.values(), key=lambda row: -row["score"])


# 复用人工向量的三个概念，补充检索评测中遇到的说法。
# 限定词、单位和温度必须与同一条参数记录绑定。
PARAMETERS = (
    ("增益带宽积", "MHz", r"gain bandwidth product|放大倍数与通频带宽的乘积"),
    ("压摆率", "V/µs", r"slew rate|输出爬升有多快|输出每微秒能变化多少伏"),
    ("输入失调电压", "mV", r"input offset voltage"),
)


@dataclass(frozen=True)
class Decision:
    reason: str
    evidence: dict | None = None


def verify(question, card, candidates):
    """仅放行可完整识别的查表问题，未识别的条件保留为拒答原因。"""
    if card is None:
        return Decision("请指定一个已收录的完整型号")
    flags = re.ASCII | re.IGNORECASE
    rest = re.sub(re.escape(card["part"]), "", question, count=1, flags=flags)
    found = []
    for pattern, (name, unit, aliases) in zip(CONCEPTS, PARAMETERS, strict=True):
        rest, count = re.subn(pattern + "|" + aliases, " ", rest, flags=flags)
        if count:
            found.append((name, unit))
    if len(found) != 1:
        return Decision("需要明确一个可核验的参数")
    name, unit = found[0]

    # 控制可接受的问法，避免把未识别的额外要求悄悄忽略。
    temp = re.search(r"[+-]?\d+(?:\.\d+)?\s*(?:°C|℃)", rest)
    condition = ""
    if temp:
        condition = temp.group().replace(" ", "").replace("℃", "°C")
        rest = rest[:temp.start()] + rest[temp.end():]
    limits = set(re.findall("最大|上限|典型|最小|下限", rest))
    if len(limits) > 1:
        return Decision("一次只能核验一种数值条件")
    limit = next(iter(limits), "")
    if limit == "上限":
        limit = "最大"
    rest = re.sub(r"最大|上限|典型|最小|下限|请问|多少|多大|TI|[的在时下为是值，,？?。\s]", "", rest)
    if rest and rest.replace("μ", "µ") != unit:
        return Decision("存在无法核验的单位、参数或其他条件")

    originals = passages(card)
    for hit in candidates:
        if hit["part"] != card["part"] or hit["source"] != card["source"]:
            continue
        if hit["text"] not in originals:
            continue
        for clause in re.split("[，。]", hit["text"]):
            match = re.fullmatch(
                rf"(?:(\d+°C)\s*下)?(典型|最大|最小){name}\s*(\d+(?:\.\d+)?)\s*{re.escape(unit)}",
                clause.strip(),
            )
            if not match:
                continue
            temperature, kind, value = match.groups()
            if condition and condition != temperature:
                continue
            if limit and limit != kind:
                continue
            return Decision("证据充分", {**hit, "parameter": name, "clause": clause.strip(),
                                      "value": value, "unit": unit})
    return Decision("候选原文缺少符合参数、单位和条件的数值")


def hybrid_search(question, index):
    card = retrieve(question, index.cards)
    if card is None:
        return Decision("请指定一个已收录的完整型号")
    manual = search(question, index.cards, k=2)
    semantic = index.search(question, k=2)
    return verify(question, card, fuse(manual, semantic))
