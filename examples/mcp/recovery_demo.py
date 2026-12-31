"""只替换第一轮模型回复。后面的回复、三个服务和 ngspice 均为真实运行。"""

import asyncio
from unittest.mock import patch

from autoeng_agent.core.mcp_loop import AMP, DEFAULT, chat, run_mcp_agent
from autoeng_agent.exceptions import AutoEngError


def inject_once(messages, **kwargs):
    if len(messages) == 2:
        print("实验注入：首轮跳过查表，直接请求仿真")
        return {"role": "assistant", "tool_calls": [{
            "id": "injected", "type": "function",
            "function": {"name": AMP, "arguments": "{}"},
        }]}
    return chat(messages, **kwargs)


if __name__ == "__main__":
    try:
        with patch("autoeng_agent.core.mcp_loop.chat", inject_once):
            print(asyncio.run(run_mcp_agent(DEFAULT, trace=print)))
    except AutoEngError as exc:
        raise SystemExit(f"恢复未完成：{exc}") from exc
