"""通过真实 MCP 子进程请求固定电路实验，默认运行 RC 和运放。"""

import argparse
import asyncio
import json
from pathlib import Path

from autoeng_agent.exceptions import AutoEngError
from autoeng_agent.mcp_client import connect_mcp
from autoeng_agent.mcp_router import spice_parameters as parameters
from autoeng_agent.tools.simulation import AMP, RC

CACHE = Path(__file__).resolve().parents[2] / ".autoeng-cache"


async def run(args):
    async with connect_mcp(parameters(CACHE, args.timeout), timeout=args.timeout + 30) as client:
        print("已发现", [tool["function"]["name"] for tool in client.tools])
        tasks = []
        if args.circuit in ("rc", "both"):
            tasks.append((RC, dict(resistance_ohm=args.r, capacitance_farad=args.c)))
        if args.circuit in ("amp", "both"):
            tasks.append((AMP, {}))
        for name, values in tasks:
            result = await client.dispatch({"name": "mcp_" + name, "arguments": json.dumps(values)})
            print(name, json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("circuit", choices=["rc", "amp", "both"], nargs="?", default="both")
    parser.add_argument("--r", type=float, default=1000, help="电阻 Ω")
    parser.add_argument("--c", type=float, default=1e-6, help="电容 F")
    parser.add_argument("--timeout", type=float, default=15)
    args = parser.parse_args()
    try:
        asyncio.run(run(args))
    except (AutoEngError, ValueError) as exc:
        raise SystemExit(str(exc)) from exc
