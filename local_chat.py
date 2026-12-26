"""通过 Ollama 的 OpenAI 兼容接口发送一轮对话。"""

import json
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

URL = "http://127.0.0.1:11434/v1/chat/completions"
MODEL = "qwen3.5:4b"


def chat(messages, tools=None):
    body = {"model": MODEL, "messages": messages, "stream": False, "temperature": 0}
    if tools:
        body["tools"] = tools

    request = Request(
        URL,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    # 只连接本机，跳过系统代理。
    client = build_opener(ProxyHandler({}))
    try:
        with client.open(request, timeout=180) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise RuntimeError(exc.read().decode("utf-8", errors="replace")) from exc
    except (URLError, TimeoutError) as exc:
        raise RuntimeError("请检查 Ollama 是否在运行，并用 ollama list 确认模型。") from exc

    return result["choices"][0]["message"]


if __name__ == "__main__":
    reply = chat([{"role": "user", "content": "用一句中文解释什么是电阻。/no_think"}])
    # print(reply["content"])
    print(reply)
    print(type(reply))
    print(reply.keys())
