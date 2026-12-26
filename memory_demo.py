from local_chat import chat

messages = [
    {
        "role": "system",
        "content": "你是一名电子工程助手。使用中文简洁回答问题。"
    }
]

while True:

    messages = [
        {
            "role": "system",
            "content": "你是一名电子工程助手。"
        }
    ]

    question = input("用户：")

    if question == "exit":
        break
    messages.append({
        "role": "user",
        "content": question
    })

    reply = chat(messages)
    print("AI：", reply["content"])

    messages.append({
        "role": "assistant",
        "content": reply["content"]
    })

    print("当前消息数量：", len(messages))
