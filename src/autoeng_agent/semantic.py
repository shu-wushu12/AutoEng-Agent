"""用本地 Qwen3 Embedding 做句子检索，索引只保存在内存中。"""

import numpy as np

from autoeng_agent.config import load_settings
from autoeng_agent.exceptions import ModelResponseError
from autoeng_agent.llm.ollama import post_json
from autoeng_agent.rag import retrieve
from autoeng_agent.vector_search import normalize, passages, rank


def embed_batch(texts, settings):
    """每段文本对应矩阵的一行，顺序与输入一致。"""
    # 短资料卡无需为 32K 上下文预留显存。超长输入报错，避免静默丢失参数。
    body = {"model": settings.embedding_model, "input": texts, "truncate": False,
            "options": {"num_ctx": 2048}}
    url = f"http://127.0.0.1:{settings.port}/api/embed"
    result = post_json(url, body, settings.timeout)
    try:
        vectors = np.asarray(result["embeddings"])
        if (vectors.ndim != 2 or vectors.shape[0] != len(texts)
                or vectors.dtype.kind not in "fiu" or not np.isfinite(vectors).all()
                or not np.all(np.linalg.norm(vectors, axis=1) > 0)):
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise ModelResponseError("Ollama 未返回与输入对应的有效向量矩阵") from exc
    return normalize(vectors)


class PassageIndex:
    """共享片段编号、型号过滤和查询编码，具体索引负责打分。"""

    def __init__(self, cards, *, settings=None):
        self.settings = settings or load_settings()
        self.cards = cards
        self.rows = {}
        texts = []
        for card in cards:
            if card["part"] in self.rows:
                raise ValueError("型号重复，无法唯一定位片段")
            start = len(texts)
            texts.extend(passages(card))
            self.rows[card["part"]] = slice(start, len(texts))
        if not texts:
            raise ValueError("知识库没有可检索的片段")
        self.texts = texts

    def search(self, question, k=2):
        if k < 1:
            raise ValueError("k 必须为正数")
        card = retrieve(question, self.cards)
        if card is None:
            return []
        return self.search_vector(card, self.encode_query(question), k)

    def encode_query(self, question):
        # Qwen3 的检索指令只加在查询侧，资料保持原文。
        prompt = ("Instruct: Retrieve the op-amp datasheet passage that answers "
                  f"the engineering question.\nQuery: {question}")
        query = embed_batch([prompt], self.settings)[0]
        if query.size != self.dimension:
            raise ModelResponseError("查询和知识库的向量维度不一致，请重建索引")
        return query


class SemanticIndex(PassageIndex):
    def __init__(self, cards, *, settings=None):
        super().__init__(cards, settings=settings)
        self.matrix = embed_batch(self.texts, self.settings)
        self.dimension = self.matrix.shape[1]

    def search_vector(self, card, query, k):
        rows = self.rows[card["part"]]
        return rank(card, self.texts[rows], self.matrix[rows], query, k)
