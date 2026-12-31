"""三个本地 stdio 服务的启动配置与会话级路由。"""

import asyncio
import os
import sys
from contextlib import AsyncExitStack, asynccontextmanager

from mcp import StdioServerParameters

from .exceptions import ToolNotFoundError
from .core.reliability import Policy, RunTrace
from .mcp_client import MCPClientError, MCPTransientError, connect_mcp

READ_ONLY = {
    ("datasheet", "mcp_lookup_datasheet"),
    ("engineering", "mcp_current_amps"),
    ("engineering", "mcp_calculate_power"),
    ("engineering", "mcp_calculate_resistance"),
}


def datasheet_parameters(cache):
    keys = ("AUTOENG_CONFIG", "AUTOENG_PORT", "AUTOENG_TIMEOUT", "AUTOENG_EMBEDDING_MODEL")
    return StdioServerParameters(
        command=sys.executable,
        args=["-X", "utf8", "-m", "autoeng_agent.mcp_datasheet", "--cache", str(cache.resolve())],
        env={k: os.environ[k] for k in keys if k in os.environ},
    )


def spice_parameters(cache, timeout=15):
    program = os.getenv("AUTOENG_NGSPICE")
    return StdioServerParameters(
        command=sys.executable,
        args=["-X", "utf8", "-m", "autoeng_agent.mcp_spice",
              "--cache", str(cache.resolve()), "--timeout", str(timeout)],
        env={"AUTOENG_NGSPICE": program} if program else {},
    )


class Router:
    def __init__(self, policy=None, journal=None):
        self.policy = policy or Policy()
        self.journal = journal or RunTrace()
        self.offline = set()
        self.routes = {}
        self.schemas = {}

    def register(self, service, client):
        for schema in client.tools:
            name = schema["function"]["name"]
            if name in self.routes:
                raise MCPClientError(f"跨服务工具重名：{name}")
            self.routes[name] = (service, client)
            self.schemas[name] = schema

    def select(self, service, name):
        if service in self.offline:
            raise MCPClientError(f"{service} 离线，缺少本任务必需的工具 {name}")
        if name not in self.routes or self.routes[name][0] != service:
            raise MCPClientError(f"{service} 未提供预期工具 {name}")
        return self.schemas[name]

    async def dispatch(self, function, *, meta=None):
        name = function["name"]
        if name not in self.routes:
            raise ToolNotFoundError("工具未注册")
        service, client = self.routes[name]
        retries = self.policy.read_retries if (service, name) in READ_ONLY else 0
        for attempt in range(1, retries + 2):
            fields = dict(service=service, tool=name, attempt=attempt)
            self.journal.emit("dispatch", **fields)
            try:
                result = await client.dispatch(function, meta=meta)
            except Exception as exc:
                self.journal.emit("call_error", **fields, error=type(exc).__name__)
                if not isinstance(exc, MCPTransientError) or attempt > retries:
                    raise
                delay = self.policy.backoff * 2 ** (attempt - 1)
                self.journal.emit("retry", **fields, delay_s=delay)
                await asyncio.sleep(delay)
            else:
                self.journal.emit("received", **fields)
                return result


@asynccontextmanager
async def connect_services(cache, settings, *, degrade=False, policy=None, journal=None):
    # 同一异步任务按顺序进入 SDK 上下文，后进先出。启动失败时也会释放先前连接。
    datasheet = datasheet_parameters(cache)
    datasheet.env.update(AUTOENG_PORT=str(settings.port), AUTOENG_TIMEOUT=str(settings.timeout),
                         AUTOENG_EMBEDDING_MODEL=settings.embedding_model)
    spice = spice_parameters(cache)
    if journal is not None:
        spice.args.extend(["--report-id", journal.run_id])
    services = [
        ("engineering", None, 15),
        ("datasheet", datasheet, settings.timeout),
        ("spice", spice, 45),
    ]
    async with AsyncExitStack() as stack:
        router = Router(policy, journal)
        for service, params, timeout in services:
            router.journal.emit("connecting", service=service)
            try:
                async with asyncio.timeout(router.policy.startup_timeout):
                    client = await stack.enter_async_context(connect_mcp(params, timeout=timeout))
            except (MCPClientError, TimeoutError) as exc:
                if not degrade:
                    raise
                router.offline.add(service)
                router.journal.emit("offline", service=service, error=type(exc).__name__)
                continue
            router.register(service, client)
            router.journal.emit("ready", service=service)
        yield router
