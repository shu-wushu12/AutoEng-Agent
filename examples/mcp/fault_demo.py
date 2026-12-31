"""只注入一次启动故障，剩余服务和模型照常工作。"""

import argparse
from unittest.mock import patch

from autoeng_agent import mcp_agent, mcp_router
from autoeng_agent.mcp_client import MCPClientError


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("offline", choices=["engineering", "datasheet", "spice"])
    offline = parser.parse_args().offline
    original = mcp_router.connect_mcp

    def inject(params, **kwargs):
        if (params is None and offline == "engineering") or (
            params is not None and f"autoeng_agent.mcp_{offline}" in params.args
        ):
            raise MCPClientError("实验注入启动失败")
        return original(params, **kwargs)

    with patch.object(mcp_router, "connect_mcp", inject):
        mcp_agent.main(["--trace", "--jsonl"])


if __name__ == "__main__":
    main()
