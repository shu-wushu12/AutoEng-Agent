from autoeng_agent.llm.ollama import chat


if __name__ == "__main__":
    reply = chat([{"role": "user", "content": "用一句中文解释什么是电阻。/no_think"}])
    # print(reply["content"])
    print(reply)
    print(type(reply))
    print(reply.keys())
