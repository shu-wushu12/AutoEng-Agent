"""通过 Ollama 的 OpenAI 兼容接口发送一轮对话。"""

import json
import logging
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from autoeng_agent.config import load_settings
from autoeng_agent.exceptions import ModelConnectionError, ModelResponseError

logger = logging.getLogger(__name__)


def chat(messages, tools=None, *, settings=None):
    if settings is None:
        settings = load_settings()
    body = {"model": settings.model, "messages": messages, "stream": False, "temperature": 0}
    if tools:
        body["tools"] = tools

    request = Request(
        settings.url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    # 只连接本机，跳过系统代理。
    client = build_opener(ProxyHandler({}))
    logger.debug("向 Ollama 发送请求，消息数=%d", len(messages))
    try:
        with client.open(request, timeout=settings.timeout) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise ModelResponseError(f"Ollama 返回 HTTP {exc.code}，请检查模型名称和请求参数") from exc
    except (URLError, OSError) as exc:
        raise ModelConnectionError("连接 Ollama 失败或超时，请检查本地服务。") from exc
    except ValueError as exc:
        raise ModelResponseError("Ollama 返回的内容不是有效 JSON") from exc

    try:
        message = result["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelResponseError("Ollama 响应缺少助手消息") from exc
    if not isinstance(message, dict):
        raise ModelResponseError("助手消息必须是对象")
    return message
