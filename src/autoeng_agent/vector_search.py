"""教学用三维概念向量与余弦检索。只依赖 NumPy。"""

import re

import numpy as np

from autoeng_agent.rag import retrieve


# 顺序就是坐标轴的顺序。独立英文缩写避免匹配型号内部的字符。
CONCEPTS = (
    r"增益带宽积|增益带宽乘积|\bGBW\b",
    r"压摆率|转换速率|输出电压变化速度|\bSR\b",
    r"输入失调电压|输入偏移电压|\bVOS\b",
)


def embed(text):
    """命中某一概念的任一表达就记 1，重复出现也只记一次。"""
    return np.array([
        re.search(pattern, text, re.IGNORECASE | re.ASCII) is not None
        for pattern in CONCEPTS
    ], dtype=float)


def normalize(vectors):
    """沿最后一维归一化。没有识别出概念的零向量保持为零。"""
    vectors = np.asarray(vectors, dtype=float)
    lengths = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return np.divide(vectors, lengths, out=np.zeros_like(vectors), where=lengths > 0)


def passages(card):
    """按中文句号切分当前资料卡，去掉只有型号的标题。"""
    if "chunks" in card:
        return [row["text"] for row in card["chunks"]]
    return [
        sentence.strip() + "。"
        for sentence in card["text"].split("。")
        if sentence.strip() and not sentence.strip().endswith("产品参数")
    ]


def search(question, cards, k=2):
    """先限定唯一型号，再按余弦降序返回最多 k 条有概念重叠的原文。"""
    if k < 1:
        raise ValueError("k 必须为正数")
    card = retrieve(question, cards)
    if card is None:
        return []
    texts = passages(card)
    if not texts:
        return []

    matrix = np.stack([embed(text) for text in texts])
    query = embed(question)
    return rank(card, texts, normalize(matrix), normalize(query), k)


def make_hit(card, text, position, score):
    hit = {"part": card["part"], "source": card["source"], "text": text, "score": float(score)}
    if "chunks" in card:
        hit["metadata"] = card["chunks"][position]["metadata"]
    return hit


def rank(card, texts, matrix, query, k):
    """两种编码器共用排序逻辑，输入已归一化的向量。"""
    scores = matrix @ query
    order = np.argsort(-scores, kind="stable")
    return [
        make_hit(card, texts[i], i, scores[i])
        for i in order[:k] if scores[i] > 0
    ]
