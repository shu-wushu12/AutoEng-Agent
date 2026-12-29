"""同一批查询，对比候选排序与核验后的证据。python -m evals.hybrid"""

import json

from autoeng_agent.hybrid import fuse, verify
from autoeng_agent.rag import retrieve
from autoeng_agent.semantic import SemanticIndex
from autoeng_agent.vector_search import passages, search
from evals.retrieval import MISSING, PARAPHRASES, ROOT


BOUNDARIES = [
    ("LM358B 最大压摆率是多少？", None),
    ("LM358 典型输入失调电压是多少？", None),
    ("LMV358 在 85°C 下最大输入失调电压是多少？", None),
    ("TLV9002 在 25°C 下典型压摆率是多少？", None),
    ("LM358B 的压摆率和静态功耗是多少？", None),
    ("LM358B 的压摆率是多少 MHz？", None),
    ("LM358B 和 LM358X 的压摆率是多少？", None),
    ("LM358 在 25℃ 下最大 Vos 是多少 mV？", "输入失调电压"),
    ("TLV9002 的典型 SR 是多少 V/μs？", "压摆率"),
]


def compare(question, index):
    card = retrieve(question, index.cards)
    manual = search(question, index.cards)
    semantic = index.search(question)
    combined = fuse(manual, semantic)
    raw = [{"text": t, "source": card["source"], "part": card["part"]}
           for t in passages(card)] if card else []
    return {
        "人工": next(iter(manual), None),
        "语义": next(iter(semantic), None),
        "融合": next(iter(combined), None),
        "直接核验": verify(question, card, raw).evidence,
        "融合+核验": verify(question, card, combined).evidence,
    }


def outcome(hit, expected):
    if not hit:
        return "正确留空" if expected is None else "漏答"
    if expected is None:
        return "误返回"
    if expected in hit.get("clause", hit["text"]):
        return "命中"
    return "错选"


def main():
    from collections import Counter

    cards = json.loads((ROOT / "knowledge/opamps.json").read_text(encoding="utf-8"))
    original = json.loads((ROOT / "evals/opamps.json").read_text(encoding="utf-8"))
    names = ("增益带宽积", "压摆率", "输入失调电压")
    direct = [(c["question"], next(n for n in names if n in c["question"])) for c in original]
    index = SemanticIndex(cards)
    for group, cases in [("原题", direct), ("改写", PARAPHRASES),
                         ("缺失", MISSING), ("边界", BOUNDARIES)]:
        totals = {}
        for question, expected in cases:
            for label, hit in compare(question, index).items():
                result = outcome(hit, expected)
                totals.setdefault(label, Counter())[result] += 1
                if label == "融合+核验" and result not in ("命中", "正确留空"):
                    print(result, question)
        for label, counts in totals.items():
            print(group, label, dict(counts))


if __name__ == "__main__":
    main()
