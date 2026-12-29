"""单型号检索基线。调用方提供本地资料卡，不需要联网或向量模型。"""

import re


def retrieve(question, cards):
    """仅返回唯一命中的完整型号，避免把 LM358B 当成 LM358。"""
    tokens = set(re.findall(r"[A-Z0-9_-]+", question.upper()))
    matches = [card for card in cards if card["part"].upper() in tokens]
    if len(matches) == 1:
        return matches[0]
    return None
