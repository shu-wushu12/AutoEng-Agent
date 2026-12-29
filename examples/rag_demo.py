"""本地运放资料卡问答。演示检索、构造提示、生成回答、展示来源。"""

import json
from pathlib import Path

from autoeng_agent.llm.ollama import chat
from autoeng_agent.rag import retrieve


def main():
    path = Path(__file__).resolve().parents[1] / "knowledge/opamps.json"
    cards = json.loads(path.read_text(encoding="utf-8"))
    question = input("请输入一个运放型号和参数问题：").strip()
    card = retrieve(question, cards)
    if card is None:
        print("无法定位唯一资料卡。请每次指定一个已收录的完整型号。")
        return

    print("检索原文", card["text"])
    messages = [
        {"role": "system", "content": (
            "仅依据资料回答指定型号的参数问题，标注单位和典型值或最大值。"
            "资料缺少所问参数或型号不一致时，回答“资料不足”。"
        )},
        {"role": "user", "content": f"问题：{question}\n资料：{card['text']}"},
    ]
    reply = chat(messages, reasoning_effort="none")
    print("模型回答", reply["content"])
    print("资料来源", card["source"])


if __name__ == "__main__":
    main()
