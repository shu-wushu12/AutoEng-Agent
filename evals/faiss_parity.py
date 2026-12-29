"""向量固定后单独比较两个检索后端。python -m evals.faiss_parity"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from autoeng_agent.faiss_index import FaissIndex
from autoeng_agent.rag import retrieve
from autoeng_agent.vector_search import rank
from evals.hybrid import BOUNDARIES
from evals.retrieval import MISSING, PARAPHRASES, ROOT


def main():
    cards = json.loads((ROOT / "knowledge/opamps.json").read_text(encoding="utf-8"))
    original = json.loads((ROOT / "evals/opamps.json").read_text(encoding="utf-8"))
    questions = [case["question"] for case in original]
    questions.extend(q for q, _ in PARAPHRASES + MISSING + BOUNDARIES)
    # 未参与上阶段规则开发的问法与无数值干扰句，不写回真实知识库。
    questions.extend(["LM358B 的带宽增益乘积有多高？", "LMV358 正向大信号斜率呢？",
                      "TLV9002 输入端的 offset 标了多少？", "LM358 的供电范围有记录吗？"])
    for card in cards:
        card["text"] += "输出电压波形测试方法。输入端偏置与温度曲线。电源电压说明。"
    with TemporaryDirectory() as folder:
        path = Path(folder) / "comparison.idx"
        FaissIndex(cards, path)
        index = FaissIndex(cards, path)
        if not index.cache_hit:
            raise AssertionError("未读到持久化索引")
        # Flat 索引可无损读回存储的 float32 向量，用同一批向量计算 NumPy 基线。
        matrix = index.index.reconstruct_n(0, index.index.ntotal).astype(float)
        errors = []
        for question in questions:
            card = retrieve(question, cards)
            vector = index.encode_query(question)
            rows = index.rows[card["part"]]
            a = rank(card, index.texts[rows], matrix[rows], vector, 2)
            b = index.search_vector(card, vector, 2)
            if [h["text"] for h in a] != [h["text"] for h in b]:
                raise AssertionError(question)
            errors.extend(abs(x["score"] - y["score"]) for x, y in zip(a, b, strict=True))
        np.testing.assert_allclose(errors, 0, atol=1e-5)
        print(len(questions), "题 Top-2 一致，片段数", index.index.ntotal,
              "最大绝对误差", max(errors))


if __name__ == "__main__":
    main()
