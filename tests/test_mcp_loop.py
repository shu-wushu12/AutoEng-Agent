"""Day 6.7：用模拟模型和服务检查执行顺序，单独验证真实 MCP 元数据边界。"""

import asyncio
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock, patch

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from autoeng_agent.config import Settings
from autoeng_agent.core.mcp_loop import (
    AMP, CALC, DEFAULT, GBW_QUERY, LOOKUP, RC, run_mcp_agent,
)
from autoeng_agent.exceptions import (
    AgentError, MaxRoundsExceededError, ModelResponseError, RetryLimitExceededError, ToolExecutionError,
)
from autoeng_agent.core.reliability import Policy, RunTrace
from autoeng_agent.database import open_database
from autoeng_agent.history import history
from autoeng_agent.mcp_client import MCPClientError, MCPTransientError, request
from autoeng_agent.mcp_router import Router, connect_services
from autoeng_agent.mcp_spice import create_server
from autoeng_agent.tools.simulation import AMP as SERVER_AMP


def call(name, **args):
    return {"role": "assistant", "tool_calls": [{
        "id": "id-" + name, "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }]}


FIND = call(LOOKUP, question=GBW_QUERY)
ESTIMATE = call(CALC)
SIMULATE = call(AMP)


def service(*names):
    return Mock(tools=[{"type": "function", "function": {"name": name}} for name in names],
                dispatch=AsyncMock())


@pytest.fixture
def clients(tmp_path, monkeypatch):
    monkeypatch.setattr("autoeng_agent.core.reliability.uuid4", lambda: Mock(hex="a"*32))
    dc = service("mcp_current_amps", "mcp_calculate_power", "mcp_calculate_resistance")
    ds = service(LOOKUP)
    spice = service(RC, AMP)
    ds.dispatch.return_value = {"datasheet": dict(
        status="verified", part="LM358B", symbol="GBW", parameter="增益带宽积", limit="typ",
        temperature="TA = 25°C", value="1.2", unit="MHz", default_temperature=False,
        condition="", defaults="25°C", notes="", citation=dict(
            document="SLOS068AB", section="5.5", page=6, row=31, source="local", sha256="a"*64))}
    folder = tmp_path / "reports" / ("a"*32)
    folder.mkdir(parents=True)
    files = {}
    for key, filename in [("markdown", "report.md"), ("csv", "sweep.csv"), ("png", "bode.png")]:
        (folder / filename).write_bytes(b"test")
        files[key] = str(folder / filename)
    spice.dispatch.return_value = dict(status="measured", evidence_checked=True, gbw_hz=1200000,
        theoretical_hz=120000, ngspice_hz=142248, interpolated_hz=142248, deviation_percent=18.54, files=files)
    return dc, ds, spice


@pytest.fixture
def lab(clients):
    dc, ds, spice = clients
    router = Router()
    for key, client in zip(("engineering", "datasheet", "spice"), (dc, ds, spice)):
        router.register(key, client)

    @asynccontextmanager
    async def connect(*args, **kwargs):
        router.journal = kwargs["journal"]
        router.policy = kwargs["policy"]
        yield router

    with patch("autoeng_agent.core.mcp_loop.connect_services", connect):
        yield dc, ds, spice


def run(tmp_path, replies, question=DEFAULT, **limits):
    with patch("autoeng_agent.core.mcp_loop.chat", side_effect=replies) as chat:
        answer = asyncio.run(run_mcp_agent(question, cache=tmp_path, settings=Settings(**limits)))
    return answer, chat


@pytest.mark.parametrize("same_source", [True, False])
def test_project_handoff(lab, tmp_path, monkeypatch, same_source):
    from autoeng_agent.projects import Evidence, create_project, inspect_project
    source = Evidence(("a" if same_source else "b") * 64, 31, 1200000)
    monkeypatch.setattr("autoeng_agent.projects.read_evidence", lambda cache: source)
    project = create_project(tmp_path, "LM358B")
    with patch("autoeng_agent.core.mcp_loop.chat", side_effect=[FIND, ESTIMATE, SIMULATE]):
        run_project = run_mcp_agent("验证项目", cache=tmp_path, project_id=project.project_id)
        if same_source:
            assert "142.248" in asyncio.run(run_project)
            lab[2].dispatch.assert_awaited_once()
            assert "142.248" in inspect_project(tmp_path, project.project_id)[2]
        else:
            with pytest.raises(AgentError, match="项目修订"):
                asyncio.run(run_project)
            lab[2].dispatch.assert_not_awaited()
            assert "暂无已核验" in inspect_project(tmp_path, project.project_id)[2]


def test_handoff_and_messages(lab, tmp_path):
    dc, ds, spice = lab
    answer, chat = run(tmp_path, [FIND, ESTIMATE, SIMULATE])
    assert all(t in answer for t in ["120 kHz", "142.248", "+18.54%", "#page=6", "report.md"])
    dc.dispatch.assert_not_awaited()
    ds.dispatch.assert_awaited_once()
    assert chat.call_count == 3
    assert {t["function"]["name"] for t in chat.call_args.kwargs["tools"]} == {LOOKUP, CALC, AMP}
    messages = chat.call_args.args[0]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "tool", "assistant", "tool"]
    assert messages[-1]["tool_call_id"] == "id-" + CALC
    assert json.loads(messages[-1]["content"])["bandwidth_hz"] == 120000
    spice.dispatch.assert_awaited_once_with(SIMULATE["tool_calls"][0]["function"], meta={
        "autoeng/estimate": dict(gbw_hz=1200000, noise_gain=10, bandwidth_hz=120000,
                                 page=6, row=31, sha256="a"*64)})


def test_runtime_orders_reversed_step_declarations(lab, tmp_path, monkeypatch):
    from autoeng_agent.workflow import AMPLIFIER

    monkeypatch.setattr("autoeng_agent.plan.simulation_steps", lambda goal: AMPLIFIER[::-1])
    answer, _ = run(tmp_path, [SIMULATE, FIND, ESTIMATE, SIMULATE])
    assert "142.248" in answer
    lab[1].dispatch.assert_awaited_once()
    lab[2].dispatch.assert_awaited_once()


def test_runtime_resolves_the_declared_step_ids(lab, tmp_path, monkeypatch):
    from autoeng_agent.plan import Plan

    seen = []
    resolve = Plan.resolve_inputs

    def observe(plan, step_id, results):
        inputs = resolve(plan, step_id, results)
        seen.append((step_id, set(results), set(inputs)))
        return inputs

    monkeypatch.setattr(Plan, "resolve_inputs", observe)
    run(tmp_path, [FIND, ESTIMATE, SIMULATE])
    assert seen == [
        ("estimate_01", {"lookup_01"}, {"evidence"}),
        ("simulate_01", {"lookup_01", "estimate_01"}, {"evidence", "estimate"}),
    ]


def test_workflow_distinguishes_model_requests_from_dispatch(lab, tmp_path):
    from autoeng_agent.workflow import AMPLIFIER

    journal = RunTrace()
    with patch("autoeng_agent.core.mcp_loop.chat", side_effect=[SIMULATE, FIND, ESTIMATE, SIMULATE]):
        asyncio.run(run_mcp_agent(DEFAULT, cache=tmp_path, journal=journal))
    requests = [e["tool"] for e in journal.events if e["event"] == "requested"]
    dispatches = [(e["service"], e["tool"]) for e in journal.events if e["event"] == "dispatch"]
    assert requests == [AMP] + [s.tool for s in AMPLIFIER]
    assert dispatches == [(s.executor, s.tool) for s in AMPLIFIER if s.executor != "host"]
    assert journal.report_verified


def test_workflow_cannot_dispatch_twice_after_success(clients, tmp_path):
    from autoeng_agent.core.mcp_loop import Task
    from autoeng_agent.exceptions import ToolArgumentError
    from autoeng_agent.tools.simulation import parse_experiment

    _, ds, spice = clients
    router = Router()
    router.register("datasheet", ds)
    router.register("spice", spice)
    task = Task(DEFAULT, parse_experiment(DEFAULT), router, tmp_path)

    async def exercise():
        for reply in (FIND, ESTIMATE, SIMULATE):
            await task.step(reply["tool_calls"][0]["function"])
        assert task.needed is None
        with pytest.raises(ToolArgumentError, match="禁止重复"):
            await task.step(SIMULATE["tool_calls"][0]["function"])

    asyncio.run(exercise())
    spice.dispatch.assert_awaited_once()


@pytest.mark.parametrize("bad", [SIMULATE, call(LOOKUP, question="LM358 典型 GBW"), call(CALC),
                                 {"content": "我猜是 100 kHz"}])
def test_recovery(lab, tmp_path, bad):
    answer, chat = run(tmp_path, [bad, FIND, ESTIMATE, SIMULATE])
    assert "120 kHz" in answer and chat.call_count == 4
    assert chat.call_args_list[1].args[0][-1]["role"] in ("tool", "system")
    lab[1].dispatch.assert_awaited_once()
    lab[2].dispatch.assert_awaited_once()


def test_batch_rejected_and_extra_arg_repaired(lab, tmp_path):
    batch = {"role": "assistant", "tool_calls": FIND["tool_calls"] + SIMULATE["tool_calls"]}
    answer, chat = run(tmp_path, [batch, FIND, ESTIMATE, call(AMP, bandwidth_hz=1), SIMULATE])
    assert "120 kHz" in answer
    assert [m["tool_call_id"] for m in chat.call_args_list[1].args[0][-2:]] == ["id-"+LOOKUP, "id-"+AMP]
    lab[2].dispatch.assert_awaited_once()


def test_limits_and_malformed(lab, tmp_path):
    with pytest.raises(RetryLimitExceededError):
        run(tmp_path, [SIMULATE, SIMULATE], max_retries=1)
    with pytest.raises(MaxRoundsExceededError):
        run(tmp_path, [FIND, ESTIMATE], max_rounds=2)
    with pytest.raises(ModelResponseError):
        run(tmp_path, [{"tool_calls": FIND["tool_calls"]*2}])
    lab[2].dispatch.assert_not_awaited()


def test_insufficient(lab, tmp_path):
    lab[1].dispatch.return_value = {"datasheet": {"status": "insufficient", "reason": "资料不足"}}
    assert run(tmp_path, [FIND])[0] == "资料不足"
    lab[2].dispatch.assert_not_awaited()


@pytest.mark.parametrize("field,value", [("part", "LM358"), ("unit", "Hz"), ("temperature", "TA = 60°C")])
def test_reject_inapplicable_evidence(lab, tmp_path, field, value):
    lab[1].dispatch.return_value["datasheet"][field] = value
    with pytest.raises(AgentError):
        run(tmp_path, [FIND, ESTIMATE])
    lab[2].dispatch.assert_not_awaited()


@pytest.mark.parametrize("field,value", [("evidence_checked", False), ("ngspice_hz", 90000),
                                         ("theoretical_hz", 1), ("deviation_percent", 0)])
def test_reject_inconsistent_result(lab, tmp_path, field, value):
    lab[2].dispatch.return_value[field] = value
    with pytest.raises(AgentError, match="核验失败"):
        run(tmp_path, [FIND, ESTIMATE, SIMULATE])


def test_no_replay(lab, tmp_path):
    lab[2].dispatch.side_effect = ToolExecutionError("timeout")
    answer, chat = run(tmp_path, [FIND, ESTIMATE, SIMULATE, SIMULATE])
    assert "部分完成" in answer and "120 kHz" in answer and "report.md" not in answer
    assert chat.call_count == 3
    lab[2].dispatch.assert_awaited_once()


def test_disallowed_goal(lab, tmp_path):
    answer, chat = run(tmp_path, [], DEFAULT.replace("10", "20"))
    assert "仅支持" in answer
    chat.assert_not_called()


def test_dynamic_dc_route(lab, tmp_path):
    lab[0].dispatch.side_effect = [{"current_a": 0.25}, {"power_w": 3}]
    answer, chat = run(tmp_path, [
        call("mcp_current_amps", voltage_v=12, resistance_ohm=48),
        call("mcp_calculate_power", voltage_v=12, current_a=0.25), {"content": "3 W"}
    ], "12 V 加在 48 Ω 电阻上，求功率")
    assert answer == "3 W" and lab[0].dispatch.await_count == 2
    assert json.loads(chat.call_args_list[1].args[0][-1]["content"]) == {"current_a": 0.25}


@pytest.mark.parametrize("failure", ["startup", "duplicate", "body"])
def test_stack_cleanup(tmp_path, failure):
    events = []

    @asynccontextmanager
    async def fake(*args, **kwargs):
        i = len(events)
        if i == 2 and failure == "startup":
            raise MCPClientError("启动失败")
        events.append(i)
        try:
            yield service(str(0 if i == 2 and failure == "duplicate" else i))
        finally:
            events.append(f"close{i}")

    async def exercise():
        with pytest.raises(MCPClientError):
            async with connect_services(tmp_path, Settings()):
                assert failure == "body"
                raise MCPClientError("中途停止")

    with patch("autoeng_agent.mcp_router.connect_mcp", fake):
        asyncio.run(exercise())
    n = 2 if failure == "startup" else 3
    assert events == list(range(n)) + [f"close{i}" for i in reversed(range(n))]


def test_metadata_mismatch_stops_before_ngspice(tmp_path):
    (tmp_path / "day56").mkdir()
    (tmp_path / "day56/slom472.zip").touch()
    row = dict(part="LM358B", symbol="GBW", temperature="TA = 25°C", unit="MHz", document="SLOS068AB",
               page=6, row=31, typ="1.2", condition="", sha256="a"*64)
    (tmp_path / "lm358.rows.json").write_text(json.dumps([row]), encoding="utf8")

    async def exercise():
        async with create_connected_server_and_client_session(create_server(tmp_path)) as session:
            result = await session.call_tool(SERVER_AMP, {}, meta={"autoeng/estimate": {"sha256": "wrong"}})
            assert result.isError and "evidence:" in result.content[0].text
    with patch("autoeng_agent.mcp_spice.measure_gain10") as simulate:
        asyncio.run(exercise())
        simulate.assert_not_called()


def test_stale_report_rejected(lab, tmp_path, monkeypatch):
    monkeypatch.setattr("autoeng_agent.core.reliability.uuid4", lambda: Mock(hex="b"*32))
    with pytest.raises(AgentError, match="不属于本次"):
        run(tmp_path, [FIND, ESTIMATE, SIMULATE])


def test_report_required(lab, tmp_path):
    (tmp_path / "reports" / ("a"*32) / "bode.png").unlink()
    with pytest.raises(AgentError, match="报告文件"):
        run(tmp_path, [FIND, ESTIMATE, SIMULATE])


def test_reject_unrelated_service(lab, tmp_path):
    router = Router()
    router.register("engineering", lab[1])
    with pytest.raises(MCPClientError):
        router.select("datasheet", LOOKUP)


def test_direct_datasheet(lab, tmp_path):
    answer, _ = run(tmp_path, [FIND], GBW_QUERY)
    assert "1.2 MHz" in answer
    lab[2].dispatch.assert_not_awaited()


def test_rc_locked_to_question(lab, tmp_path):
    correct = call(RC, resistance_ohm=1000, capacitance_farad=1e-6)
    bad = call(RC, resistance_ohm=10, capacitance_farad=1e-6)
    from autoeng_agent.rc import rc_cutoff_hz
    theory = rc_cutoff_hz(1000, 1e-6)
    lab[2].dispatch.return_value.update(interpolated_hz=159.158, ngspice_hz=159.158, status="passed",
        resistance_ohm=1000, capacitance_farad=1e-6, theoretical_hz=theory, tolerance_percent=.1,
        deviation_percent=100 * (159.158 / theory - 1))
    answer, _ = run(tmp_path, [bad, correct], "仿真 RC 低通，R=1kΩ，C=1uF")
    assert "159.158 Hz" in answer
    lab[2].dispatch.assert_awaited_once()
    lab[2].dispatch.return_value["resistance_ohm"] = 2000
    with pytest.raises(AgentError, match="RC 工况"):
        run(tmp_path, [correct], "仿真 RC 低通，R=1kΩ，C=1uF")


# Day 6.8 故障注入。保留真实 Router 和 AsyncExitStack，仅替换 stdio 边界。
def inject_services(clients, closed, offline=None):
    pending = iter(zip(("engineering", "datasheet", "spice"), clients))

    @asynccontextmanager
    async def connect(*args, **kwargs):
        name, client = next(pending)
        if name == offline:
            raise MCPClientError("private details")
        if name + "_hang" == offline:
            await asyncio.Event().wait()
        try:
            yield client
        finally:
            closed.append(name)

    return patch("autoeng_agent.mcp_router.connect_mcp", connect)


@pytest.mark.parametrize("offline, expected", [
    ("engineering", "completed"), ("datasheet", "failed"),
    ("spice", "partial"), ("spice_hang", "partial"),
])
def test_degraded_startup(clients, tmp_path, offline, expected):
    closed = []
    journal = RunTrace(tmp_path)
    with inject_services(clients, closed, offline), patch(
        "autoeng_agent.core.mcp_loop.chat", side_effect=[FIND, ESTIMATE, SIMULATE]
    ) as chat:
        coro = run_mcp_agent(DEFAULT, cache=tmp_path, journal=journal, sqlite=True,
                             policy=Policy(startup_timeout=.02))
        if expected == "failed":
            with pytest.raises(MCPClientError, match="datasheet"):
                asyncio.run(coro)
            chat.assert_not_called()
        else:
            answer = asyncio.run(coro)
            assert "120 kHz" in answer
            if expected == "partial":
                assert "未执行仿真" in answer and "142" not in answer
                assert chat.call_count == 2
                assert AMP not in str(chat.call_args.kwargs["tools"])
            else:
                assert "142.248" in answer
    assert clients[2].dispatch.await_count == int(expected == "completed")
    assert closed == [n for n in ("spice", "datasheet", "engineering") if not offline.startswith(n)]
    raw = journal.path.read_text(encoding="utf8")
    assert all(value not in raw for value in [DEFAULT, GBW_QUERY, "private details", "a"*64])
    rows = [json.loads(line) for line in raw.splitlines()]
    assert rows == journal.events and rows[-1]["event"] == expected
    assert [r["seq"] for r in rows] == list(range(1, len(rows) + 1))
    assert {r["run_id"] for r in rows} == {journal.run_id}
    assert sum(r["event"] == "offline" for r in rows) == 1
    with open_database(tmp_path / "history.sqlite3") as db:
        stored = history(db, run_id=journal.run_id)
    assert stored["status"] == expected
    assert [r["event"] for r in stored["events"]] == [r["event"] for r in rows]
    assert bool(stored["report_relpath"]) == (expected == "completed")
    assert "private details" not in str(stored)


def test_transient_read_recovery(lab, tmp_path):
    read = lab[1].dispatch
    read.side_effect = [MCPTransientError("one"), MCPTransientError("two"), read.return_value]
    journal = RunTrace()
    with patch("autoeng_agent.core.mcp_loop.chat", side_effect=[FIND, ESTIMATE, SIMULATE]) as chat, patch(
        "autoeng_agent.mcp_router.asyncio.sleep", new_callable=AsyncMock
    ) as sleep:
        result = asyncio.run(run_mcp_agent(DEFAULT, cache=tmp_path, journal=journal,
                             settings=Settings(max_retries=0), policy=Policy(read_retries=2)))
    assert "142.248" in result and chat.call_count == 3
    assert read.await_count == 3 and lab[2].dispatch.await_count == 1
    assert [a.args[0] for a in sleep.await_args_list] == [.2, .4]
    assert [e["attempt"] for e in journal.events if e["event"] == "retry"] == [1, 2]


@pytest.mark.parametrize("error, attempts", [(MCPTransientError, 2), (MCPClientError, 1), (ToolExecutionError, 1)])
def test_read_failure_stops(lab, tmp_path, error, attempts):
    lab[1].dispatch.side_effect = error("fault")
    with pytest.raises(error):
        run(tmp_path, [FIND])
    assert lab[1].dispatch.await_count == attempts
    lab[2].dispatch.assert_not_awaited()


def test_ambiguous_spice_timeout(lab, tmp_path):
    lab[2].dispatch.side_effect = MCPTransientError("lost reply")
    answer, _ = run(tmp_path, [FIND, ESTIMATE, SIMULATE])
    assert "未自动重放" in answer and "120 kHz" in answer
    lab[2].dispatch.assert_awaited_once()


@pytest.mark.parametrize("external", [True, False])
def test_cancel_or_deadline(clients, tmp_path, external):
    closed = []
    journal = RunTrace()

    async def exercise():
        started = asyncio.Event()

        async def hang(*args, **kwargs):
            started.set()
            await asyncio.Event().wait()

        clients[2].dispatch.side_effect = hang
        policy = Policy(task_timeout=5 if external else .2)
        task = asyncio.create_task(run_mcp_agent(DEFAULT, cache=tmp_path, journal=journal,
                                                 policy=policy, sqlite=True))
        if external:
            await asyncio.wait_for(started.wait(), timeout=2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(AgentError, match="预算耗尽"):
                await task
        assert started.is_set()

    with inject_services(clients, closed), patch(
        "autoeng_agent.core.mcp_loop.chat", side_effect=[FIND, ESTIMATE, SIMULATE]
    ):
        asyncio.run(exercise())
    assert closed == ["spice", "datasheet", "engineering"]
    assert journal.events[-1]["event"] == ("cancelled" if external else "timed_out")
    with open_database(tmp_path / "history.sqlite3") as db:
        assert history(db)[0]["status"] == journal.events[-1]["event"]
    clients[2].dispatch.assert_awaited_once()


def test_protocol_timeout_is_transient():
    async def exercise():
        async with request("read", .01):
            await asyncio.Event().wait()

    with pytest.raises(MCPTransientError):
        asyncio.run(exercise())


@pytest.mark.parametrize("kwargs", [{"task_timeout": float("nan")}, {"backoff": 0},
                                    {"read_retries": True}, {"read_retries": 4}])
def test_bad_policy(kwargs):
    with pytest.raises(ValueError):
        Policy(**kwargs)


def test_log_io_error(tmp_path, caplog):
    blocked = tmp_path / "file"
    blocked.touch()
    journal = RunTrace(blocked)
    journal.emit("started")
    assert journal.events and journal.path is None and "写入失败" in caplog.text


def test_spice_evidence_rejection_is_fatal(lab, tmp_path):
    lab[2].dispatch.side_effect = ToolExecutionError("evidence: inconsistent")
    with pytest.raises(AgentError, match="拒绝"):
        run(tmp_path, [FIND, ESTIMATE, SIMULATE])
    lab[2].dispatch.assert_awaited_once()


def test_rc_no_replay(lab, tmp_path):
    lab[2].dispatch.side_effect = MCPTransientError("timeout")
    with pytest.raises(MCPTransientError):
        run(tmp_path, [call(RC, resistance_ohm=1000, capacitance_farad=1e-6)],
            "仿真 RC 低通，R=1kΩ，C=1uF")
    lab[2].dispatch.assert_awaited_once()


def test_dc_recovers_without_datasheet(clients, tmp_path):
    clients[0].dispatch.side_effect = [MCPTransientError("timeout"), {"current_a": 0.25}]
    with inject_services(clients, [], "datasheet"), patch("autoeng_agent.core.mcp_loop.chat", side_effect=[
        call("mcp_current_amps", voltage_v=12, resistance_ohm=48), {"content": "0.25 A"}
    ]) as chat:
        result = asyncio.run(run_mcp_agent("12 V、48 Ω，求电流", cache=tmp_path,
                                           policy=Policy(task_timeout=5)))
    assert chat.call_args.kwargs["settings"].timeout <= 5
    assert result == "0.25 A" and clients[0].dispatch.await_count == 2


def test_model_timeout(lab, tmp_path):
    with patch("autoeng_agent.core.mcp_loop.asyncio.to_thread", side_effect=TimeoutError):
        with pytest.raises(AgentError, match="模型单轮"):
            run(tmp_path, [])
    lab[1].dispatch.assert_not_awaited()


def test_run_plan_cli(lab, tmp_path, capsys):
    from autoeng_agent.mcp_agent import main

    with patch("autoeng_agent.core.mcp_loop.chat") as chat:
        main([DEFAULT, "--run-plan", "--trace", "--cache", str(tmp_path)])
    chat.assert_not_called()
    output = capsys.readouterr().out
    assert output.index("lookup_01") < output.index("estimate_01") < output.index("simulate_01")
    assert "142.248" in output
    lab[1].dispatch.assert_awaited_once()
    lab[2].dispatch.assert_awaited_once()


@pytest.mark.parametrize("args", [[], ["求功率", "--new-session"], ["查看项目", "--project", "p"]])
def test_run_plan_requires_explicit_simulation(tmp_path, args):
    from autoeng_agent.mcp_agent import main

    with pytest.raises(SystemExit) as error:
        main(["--run-plan", "--cache", str(tmp_path), *args])
    assert error.value.code == 2
    assert not (tmp_path / "history.sqlite3").exists()


def test_planner_rejects_before_connecting(tmp_path):
    with patch("autoeng_agent.core.mcp_loop.connect_services") as connect:
        answer = asyncio.run(run_mcp_agent(DEFAULT.replace("10", "20"), cache=tmp_path, run_plan=True))
    assert "仅支持" in answer
    connect.assert_not_called()


def test_run_plan_spice_offline(clients, tmp_path):
    with inject_services(clients, [], "spice"):
        answer = asyncio.run(run_mcp_agent(DEFAULT, cache=tmp_path, run_plan=True))
    assert "部分完成" in answer and "120 kHz" in answer
    clients[2].dispatch.assert_not_awaited()


def test_executor_cannot_retry_lost_reply(lab, tmp_path):
    from autoeng_agent.core.executor import SimulationExecutor
    from autoeng_agent.exceptions import ToolArgumentError
    from autoeng_agent.plan import plan_question

    router = Router()
    router.register("spice", lab[2])
    lab[2].dispatch.side_effect = MCPTransientError("timeout")
    executor = SimulationExecutor(plan_question("仿真 RC 低通，R=1kΩ，C=1uF"), router, tmp_path)

    async def exercise():
        with pytest.raises(MCPTransientError):
            await executor.run()
        with pytest.raises(ToolArgumentError, match="禁止重复"):
            await executor.run()

    asyncio.run(exercise())
    lab[2].dispatch.assert_awaited_once()


@pytest.fixture
def amplifier(clients, tmp_path):
    from autoeng_agent.core.executor import SimulationExecutor
    from autoeng_agent.plan import plan_question

    router = Router()
    router.register("datasheet", clients[1])
    router.register("spice", clients[2])
    return SimulationExecutor(plan_question(DEFAULT), router, tmp_path)


def test_step_invalid_requests_stay_pending(amplifier, clients):
    from autoeng_agent.exceptions import ToolArgumentError

    async def exercise():
        for bad in [SIMULATE, call(LOOKUP, question="wrong")]:
            with pytest.raises(ToolArgumentError):
                await amplifier.step(bad["tool_calls"][0]["function"])
            assert amplifier.steps.record("lookup_01").status == "pending"
        clients[1].dispatch.assert_not_awaited()
        await amplifier.run()

    asyncio.run(exercise())
    results = amplifier.plan_results()
    assert results["lookup_01"]["value"] == "1.2"
    assert results["estimate_01"]["bandwidth_hz"] == 120000
    assert results["simulate_01"]["ngspice_hz"] == 142248
    assert results["simulate_01"]["files"]["csv"].endswith("sweep.csv")


def test_step_insufficient_blocks_both_dependents(amplifier, clients):
    clients[1].dispatch.return_value = {"datasheet": {"status": "insufficient", "reason": "资料不足"}}
    asyncio.run(amplifier.run())
    assert amplifier.status == "insufficient"
    assert [amplifier.steps.record(s.step_id).status for s in amplifier.plan.steps] == [
        "failed", "skipped", "skipped"]
    assert not amplifier.plan_results()
    clients[2].dispatch.assert_not_awaited()


@pytest.mark.parametrize("failure", ["lost", "mismatch", "missing_file"])
def test_step_unverified_report_is_not_a_result(amplifier, clients, failure):
    from pathlib import Path

    data = clients[2].dispatch.return_value
    if failure == "lost":
        clients[2].dispatch.side_effect = ToolExecutionError("timeout")
        assert "未自动重放" in asyncio.run(amplifier.run())
        assert amplifier.steps.record("simulate_01").reason == "spice_unknown"
    else:
        if failure == "mismatch":
            data["ngspice_hz"] = 100
        else:
            Path(data["files"]["csv"]).unlink()
        with pytest.raises(AgentError):
            asyncio.run(amplifier.run())
    assert amplifier.steps.record("simulate_01").status == "failed"
    assert set(amplifier.plan_results()) == {"lookup_01", "estimate_01"}
    assert amplifier.planned_step() is None
    assert not amplifier.router.journal.report_verified
    clients[2].dispatch.assert_awaited_once()


def test_step_running_then_cancelled(amplifier, clients):
    from autoeng_agent.exceptions import ToolArgumentError

    async def exercise():
        entered = asyncio.Event()

        async def wait_for_reply(*args, **kwargs):
            entered.set()
            await asyncio.Future()

        clients[2].dispatch.side_effect = wait_for_reply
        task = asyncio.create_task(amplifier.run())
        await asyncio.wait_for(entered.wait(), timeout=2)
        assert amplifier.steps.record("simulate_01").status == "running"
        with pytest.raises(ToolArgumentError):
            await amplifier.run()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())
    assert amplifier.steps.record("simulate_01").status == "failed"
    assert amplifier.steps.record("simulate_01").reason == "CancelledError"
    assert "simulate_01" not in amplifier.plan_results()
    clients[2].dispatch.assert_awaited_once()


def test_step_model_mode_offline_trace(clients, tmp_path):
    lines = []
    with inject_services(clients, [], "spice"), patch("autoeng_agent.core.mcp_loop.chat",
                                                      side_effect=[FIND, ESTIMATE]):
        asyncio.run(run_mcp_agent(DEFAULT, cache=tmp_path, trace=lines.append))
    assert lines[-3:] == ["步骤状态 lookup_01 → succeeded", "步骤状态 estimate_01 → succeeded",
                          "步骤状态 simulate_01 → skipped (spice_offline)"]
