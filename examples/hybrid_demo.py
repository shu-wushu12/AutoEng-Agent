"""交互式单参数证据核验。"""

import argparse
import json
from pathlib import Path

from autoeng_agent.exceptions import ModelError
from autoeng_agent.hybrid import hybrid_search
from autoeng_agent.semantic import SemanticIndex


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--faiss", action="store_true", help="使用本地持久化 FAISS 索引")
    parser.add_argument("--rebuild", action="store_true", help="强制重建 FAISS 缓存")
    args = parser.parse_args()
    path = Path(__file__).resolve().parents[1] / "knowledge/opamps.json"
    cards = json.loads(path.read_text(encoding="utf-8"))
    if args.faiss or args.rebuild:
        from autoeng_agent.faiss_index import FaissIndex

        cache = path.parents[1] / ".autoeng-cache/opamps.idx"
        index = FaissIndex(cards, cache, rebuild=args.rebuild)
        print("加载缓存" if index.cache_hit else "重建缓存",
              index.index.ntotal, "条", index.dimension, "维", cache)
    else:
        index = SemanticIndex(cards)
    while question := input("输入一个型号和一个参数，回车退出 > ").strip():
        decision = hybrid_search(question, index)
        hit = decision.evidence
        if hit is None:
            print("资料不足或问题超出范围。", decision.reason)
            continue
        print(hit["part"], hit["clause"])
        print("人工排名", hit.get("manual", "未命中"), "语义排名", hit.get("semantic", "未命中"))
        print("原文", hit["text"])
        print("来源", hit["source"])


if __name__ == "__main__":
    try:
        main()
    except ModelError as exc:
        raise SystemExit(f"检索服务失败。{exc}") from exc
