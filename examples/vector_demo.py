"""在终端观察从文本到向量、分数、原文的过程。"""

import json
from pathlib import Path

import numpy as np

from autoeng_agent.rag import retrieve
from autoeng_agent.vector_search import embed, normalize, passages, search


def main():
    path = Path(__file__).resolve().parents[1] / "knowledge/opamps.json"
    cards = json.loads(path.read_text(encoding="utf-8"))
    question = input("请输入型号和问题（回车使用示例）").strip() or "LM358B 的转换速率是多少？"
    card = retrieve(question, cards)
    if card is None:
        print("请指定一个已收录的完整型号。")
        return

    print(question)
    print("坐标顺序 [增益带宽积, 压摆率, 输入失调电压]")
    query = embed(question)
    print("查询向量", query, "单位化后", normalize(query))
    for text in passages(card):
        vector = embed(text)
        print(text, vector, "单位化后", np.round(normalize(vector), 4))

    hits = search(question, cards)
    if not hits:
        print("没有匹配的参数。请检查资料范围和同义词表。")
        return
    for hit in hits:
        print(f"{hit['score']:.4f}  {hit['part']}  {hit['text']}")
    print("资料来源", card["source"])


if __name__ == "__main__":
    main()
