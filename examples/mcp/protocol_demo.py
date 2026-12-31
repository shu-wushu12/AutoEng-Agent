"""Day 6.1：离线模拟初始化后的 MCP 工具报文。只演示 current_amps。"""

import json

from autoeng_agent.exceptions import ToolArgumentError
from autoeng_agent.tools.registry import REGISTRY, dispatch

TOOLS = {"current_amps": REGISTRY["current_amps"]}


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def server_reply(request):
    """教学用的两个分支，只接收本例构造的请求。"""
    response = {"jsonrpc": "2.0", "id": request["id"]}
    if request["method"] == "tools/list":
        schema = TOOLS["current_amps"][0]["function"]
        tool = {"name": schema["name"], "description": schema["description"],
                "inputSchema": schema["parameters"]}
        return {**response, "result": {"tools": [tool]}}

    if request["method"] != "tools/call":
        return {**response, "error": {"code": -32601, "message": "未知方法"}}

    params = request["params"]
    if params["name"] not in TOOLS:
        return {**response, "error": {"code": -32602, "message": "未知工具"}}

    # 现有 dispatch 接收 JSON 字符串，适配时只在边界转换一次。
    function = {"name": params["name"], "arguments": encode(params["arguments"])}
    try:
        data = dispatch(function, registry=TOOLS)
    except ToolArgumentError as exc:
        result = {"isError": True, "content": [{"type": "text", "text": str(exc)}]}
    else:
        result = {"isError": False, "structuredContent": data,
                  "content": [{"type": "text", "text": encode(data)}]}
    return {**response, "result": result}


def exchange(request_id, method, params):
    """模拟 Client 的一次往返。JSON 编解码模拟消息边界，没有启动子进程。"""
    request = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
    outgoing = encode(request)
    print("Client → Server", outgoing)
    incoming = encode(server_reply(json.loads(outgoing)))
    print("Server → Client", incoming)
    reply = json.loads(incoming)
    if reply["id"] != request_id:
        raise ValueError("响应 ID 与请求不匹配")
    return reply


def main():
    tools = exchange(1, "tools/list", {})["result"]["tools"]
    name = tools[0]["name"]  # 演示只提供一个工具，由 Host 固定选择。
    for request_id, resistance in [(2, 2200), (3, 0)]:
        args = {"voltage_v": 12, "resistance_ohm": resistance}
        reply = exchange(request_id, "tools/call", {"name": name, "arguments": args})
        if "error" in reply:
            print("协议错误", reply["error"]["message"])
        elif reply["result"]["isError"]:
            print("工具错误", reply["result"]["content"][0]["text"])
        else:
            amps = reply["result"]["structuredContent"]["current_a"]
            print(f"电流 {amps * 1000:.4f} mA")


if __name__ == "__main__":
    main()
