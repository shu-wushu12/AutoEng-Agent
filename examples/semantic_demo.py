"""输入多个问题，比较两种编码器的候选证据。"""

import json
from pathlib import Path

from autoeng_agent.exceptions import ModelError
from autoeng_agent.semantic import SemanticIndex
from autoeng_agent.vector_search import search


def main():
    path = Path(__file__).resolve().parents[1] / "knowledge/opamps.json"
    cards = json.loads(path.read_text(encoding="utf-8"))
    index = SemanticIndex(cards)
    print(index.settings.embedding_model, "知识矩阵", index.matrix.shape)
    print("分数只用于各自排序。候选可能缺少所问参数，请核对原文。")
    while question := input("输入一个型号和问题，回车退出 > ").strip():
        for label, hits in [
            ("人工", search(question, cards)), ("语义", index.search(question))
        ]:
            print(label, "未匹配" if not hits else hits[0]["source"])
            for hit in hits:
                print(f"  {hit['score']:.4f}  {hit['text']}")


if __name__ == "__main__":
    try:
        main()
    except ModelError as exc:
        raise SystemExit(f"{exc} 请用 ollama list 检查本地向量模型。") from exc
