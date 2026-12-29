"""证据检索对照实验。python -m evals.retrieval"""

import json
from pathlib import Path

from autoeng_agent.semantic import SemanticIndex
from autoeng_agent.vector_search import search


ROOT = Path(__file__).resolve().parents[1]
# 标注预期原文包含的参数名，None 表示资料没有答案。
PARAPHRASES = [
    ("LM358B 输出爬升有多快？", "压摆率"),
    ("LMV358 输出每微秒能变化多少伏，典型值是多少？", "压摆率"),
    ("TLV9002 的 slew rate 是多少？", "压摆率"),
    ("LM358 的 gain bandwidth product 是多少？", "增益带宽积"),
    ("LM358B 的放大倍数与通频带宽的乘积是多少？", "增益带宽积"),
    ("LM358 在室温下输入端的直流失调最坏有多少毫伏？", "输入失调电压"),
    ("LMV358 的 input offset voltage 上限是多少？", "输入失调电压"),
    ("TLV9002 在 25°C 时输入端的最大零点偏差是多少 mV？", "输入失调电压"),
]
MISSING = [
    ("LM358B 的供电电压范围是多少？", None),
    ("LM358 的输入偏置电流有多大？", None),
    ("LMV358 的静态功耗是多少？", None),
    ("TLV9002 采用什么封装？", None),
]


def evaluate(cases, lookup):
    count = 0
    for question, expected in cases:
        hits = lookup(question)
        if expected is None:
            count += not hits
        elif hits and expected in hits[0]["text"]:
            count += 1
        else:
            print("未命中", question, hits[0]["text"] if hits else "无结果")
    return count


def main():
    cards = json.loads((ROOT / "knowledge/opamps.json").read_text(encoding="utf-8"))
    original = json.loads((ROOT / "evals/opamps.json").read_text(encoding="utf-8"))
    names = ("增益带宽积", "压摆率", "输入失调电压")
    direct = [(q, next(n for n in names if n in q))
              for q in (case["question"] for case in original)]
    index = SemanticIndex(cards)
    print(index.settings.embedding_model, index.matrix.shape)
    for group, cases in [("原题 Top-1", direct), ("改写 Top-1", PARAPHRASES),
                         ("缺失题正确留空", MISSING)]:
        print(group, len(cases), "题")
        print("人工", evaluate(cases, lambda q: search(q, cards, k=1)))
        print("语义", evaluate(cases, lambda q: index.search(q, k=1)))


if __name__ == "__main__":
    main()
