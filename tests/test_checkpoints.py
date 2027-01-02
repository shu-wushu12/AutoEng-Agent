"""Day 7.7 和 7.8：真实 SQLite 事务与独立进程中断，MCP 仅替换传输端。"""

import asyncio
import json
import subprocess
import sys
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest

from autoeng_agent.checkpoints import Checkpoint, main, resume_source
from autoeng_agent.core.mcp_loop import AMP, CALC, GBW_QUERY, LOOKUP, run_mcp_agent
from autoeng_agent.core.reliability import RunTrace
from autoeng_agent.database import initialize_database, open_database
from autoeng_agent.exceptions import AgentError
from autoeng_agent.mcp_client import MCPTransientError
from autoeng_agent.mcp_router import Router
from autoeng_agent.projects import Evidence, create_project, revise
from autoeng_agent.tools.datasheet import parse_query, verified_result
from autoeng_agent.trace_store import record_trace


def call(name, **args):
    return {"role": "assistant", "tool_calls": [{"id": name, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}]}


@pytest.fixture
def lab(tmp_path, monkeypatch):
    row = dict(part="LM358B", symbol="GBW", temperature="TA = 25°C", condition="", parameter="增益带宽积",
               unit="MHz", typ="1.2", defaults="25°C", notes="", document="SLOS068AB", source="local",
               sha256="a"*64, page=6, section="5.5", row=31, bbox=[1, 2, 3, 4])
    monkeypatch.setattr("autoeng_agent.projects.verified_gbw_row", lambda cache: row)
    monkeypatch.setattr("autoeng_agent.core.executor.verified_gbw_row", lambda cache: row)
    project = create_project(tmp_path, "测试")
    path = tmp_path / "history.sqlite3"
    chat = Mock(side_effect=[call(LOOKUP, question=GBW_QUERY), call(CALC), call(AMP)])
    monkeypatch.setattr("autoeng_agent.core.mcp_loop.chat", chat)
    lookup = AsyncMock(return_value={"datasheet": verified_result(row, parse_query(GBW_QUERY))})

    async def simulate(fn, meta=None):
        with open_database(path) as db:
            assert db.execute("SELECT stage FROM checkpoints WHERE run_id=?", (router.journal.run_id,)
                              ).fetchone() == ("spice_unknown",)
        assert meta["autoeng/estimate"]["bandwidth_hz"] == 120000
        folder = tmp_path / "reports" / router.journal.run_id
        folder.mkdir(parents=True)
        files = {}
        for key, name in (("markdown", "report.md"), ("csv", "sweep.csv"), ("png", "bode.png")):
            (folder / name).write_bytes(b"test")
            files[key] = str(folder / name)
        return dict(status="measured", evidence_checked=True, gbw_hz=1200000, theoretical_hz=120000,
                    ngspice_hz=142248, interpolated_hz=142248, deviation_percent=18.54, files=files)

    spice = AsyncMock(side_effect=simulate)
    router = Router()
    for service, name, dispatch in [("datasheet", LOOKUP, lookup), ("spice", AMP, spice)]:
        router.register(service, Mock(tools=[{"type": "function", "function": {"name": name}}],
                                      dispatch=dispatch))

    @asynccontextmanager
    async def connect(*args, **kwargs):
        router.journal = kwargs["journal"]
        yield router

    monkeypatch.setattr("autoeng_agent.core.mcp_loop.connect_services", connect)
    return project, path, chat, lookup, spice


def start(lab, pause=None):
    project, path, *_ = lab
    journal = RunTrace()
    answer = asyncio.run(run_mcp_agent("验证项目", project_id=project.project_id, cache=path.parent,
                                       checkpoint=True, pause_after=pause, journal=journal))
    return journal.run_id, answer


def resume(path, key):
    return asyncio.run(run_mcp_agent(None, cache=path.parent, resume=key))


@pytest.mark.parametrize("pause", ["lookup", "estimate"])
def test_resume_only_remaining_steps(lab, pause, capsys):
    project, path, chat, lookup, spice = lab
    key, answer = start(lab, pause)
    assert key in answer and not spice.await_count
    assert resume_source(path, key)[2].stage == pause + "_done"
    calls = chat.call_count
    assert "142.248" in resume(path, key)
    assert chat.call_count == calls and lookup.await_count == spice.await_count == 1
    main(["--cache", str(path.parent), "--run-id", key])
    child = json.loads(capsys.readouterr().out)[0]["resumed_by"]
    with open_database(path) as db:
        assert db.execute("SELECT parent_id,stage FROM checkpoints WHERE run_id=?", (child,)).fetchone() == (
            key, "verified")
        assert db.execute("SELECT report_relpath FROM runs WHERE run_id=?", (child,)).fetchone() == (
            f"reports/{child}/report.md",)
    for blocked in (key, child):
        with pytest.raises(ValueError):
            resume(path, blocked)
    assert spice.await_count == 1


def test_cli_pause_and_resume(lab, capsys):
    from autoeng_agent.mcp_agent import main as run_cli

    project, path, _, lookup, spice = lab
    options = ["--cache", str(path.parent), "--project", project.project_id]
    with pytest.raises(SystemExit) as paused:
        run_cli(["验证项目", *options, "--pause-after", "estimate"])
    assert paused.value.code == 2
    key = capsys.readouterr().out.split("恢复 ID ")[1].split()[0]
    assert not spice.await_count
    run_cli(["--cache", str(path.parent), "--resume", key])
    assert "142.248" in capsys.readouterr().out
    assert lookup.await_count == spice.await_count == 1


def test_cli_rejects_checkpoint_before_session_creation(monkeypatch):
    from autoeng_agent.mcp_agent import main as run_cli

    create = Mock()
    monkeypatch.setattr("autoeng_agent.mcp_agent.new_session", create)
    with pytest.raises(SystemExit) as invalid:
        run_cli(["查看项目", "--project", "demo", "--checkpoint", "--new-session"])
    assert invalid.value.code == 2
    create.assert_not_called()


def test_lost_reply_is_never_replayed(lab):
    _, path, _, _, spice = lab
    spice.side_effect = MCPTransientError("lost")
    key, answer = start(lab)
    assert "未自动重放" in answer
    with pytest.raises(ValueError, match="禁止重放"):
        resume(path, key)
    assert spice.await_count == 1


@pytest.mark.parametrize("failure", ["lookup_done", "estimate_done", "spice_unknown", "verified"])
def test_write_failure_is_closed(lab, failure):
    _, path, _, _, spice = lab
    with open_database(path) as db:
        db.execute(f"""CREATE TRIGGER reject_stage BEFORE UPDATE ON checkpoints
                       WHEN NEW.stage='{failure}' BEGIN SELECT RAISE(ABORT,'fault'); END""")
    with pytest.raises(AgentError, match="检查点"):
        start(lab)
    assert spice.await_count == int(failure == "verified")
    with open_database(path) as db:
        stage, = db.execute("SELECT stage FROM checkpoints").fetchone()
        assert stage == {"lookup_done": "ready", "estimate_done": "lookup_done",
                         "spice_unknown": "estimate_done", "verified": "spice_unknown"}[failure]
        assert db.execute("SELECT report_digest FROM project_runs").fetchone() == (None,)


def test_changed_revision_or_source_blocks_recovery(lab, monkeypatch):
    project, path, _, _, spice = lab
    key, _ = start(lab, "estimate")
    with monkeypatch.context() as patch:
        patch.setattr("autoeng_agent.projects.read_evidence", lambda cache: Evidence("b"*64, 31, 1.2e6))
        with pytest.raises(AgentError, match="证据"):
            resume(path, key)
    revise(path.parent, project.project_id, 1, gain=20)
    with pytest.raises(AgentError, match="改版"):
        resume(path, key)
    spice.assert_not_awaited()


def test_takeover_fences_previous_writer(lab):
    project, path, _, _, _ = lab

    async def exercise():
        original, child = RunTrace(), RunTrace()
        for journal in (original, child):
            journal.project, journal.project_action = project, "verify"
        original.checkpoint = Checkpoint()
        async with record_trace(path, original):
            original.emit("started")
            await original.flush()
            child.checkpoint = resume_source(path, original.run_id)[2]
            async with record_trace(path, child):
                child.emit("started")
                await child.flush()
                original.emit("lookup_done")
                with pytest.raises(AgentError, match="接续"):
                    await original.flush()
        assert not original.sqlite_saved
    asyncio.run(exercise())


@pytest.mark.parametrize("stage", ["estimate_done", "spice_unknown"])
def test_abrupt_process_exit(lab, stage):
    project, path, chat, lookup, spice = lab
    # 在专用子进程模拟强制退出，不运行真实外部服务，也不执行 finally。
    code = """
import asyncio, os, sys
from pathlib import Path
from autoeng_agent.checkpoints import Checkpoint
from autoeng_agent.core.reliability import RunTrace
from autoeng_agent.database import open_database
from autoeng_agent.projects import load_revision
from autoeng_agent.trace_store import record_trace
async def crash():
    path = Path(sys.argv[1])
    j = RunTrace()
    with open_database(path) as db:
        j.project = load_revision(db, sys.argv[2])
    j.project_action, j.checkpoint = "verify", Checkpoint(request_id="crash-test")
    async with record_trace(path, j):
        for event in ("started","lookup_done","estimate_done","spice_unknown"):
            j.emit(event)
            await j.flush()
            if event == sys.argv[3]:
                os._exit(77)
asyncio.run(crash())
"""
    child = subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(path), project.project_id, stage],
                           timeout=15)
    assert child.returncode == 77
    with open_database(path) as db:
        key, status = db.execute("SELECT run_id,status FROM runs").fetchone()
        assert status == "running"
    with pytest.raises(AgentError, match="请求已登记" if stage == "estimate_done" else "禁止重放"):
        submit(lab, "crash-test")
    if stage == "estimate_done":
        assert "142.248" in resume(path, key)
        spice.assert_awaited_once()
    else:
        with pytest.raises(ValueError, match="禁止重放"):
            resume(path, key)
        spice.assert_not_awaited()
    chat.assert_not_called()
    lookup.assert_not_awaited()


def test_v3_migration_and_legacy_refusal(lab):
    project, path, *_ = lab
    with open_database(path) as db:
        db.execute("DROP TABLE verification_requests")
        db.execute("DROP TABLE checkpoints")
        db.execute("PRAGMA user_version = 3")
        db.execute("INSERT INTO runs(run_id,started_utc,status) VALUES ('legacy','utc','running')")
    initialize_database(path)
    with pytest.raises(ValueError, match="旧轨迹"):
        resume(path, "legacy")
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (5,)
        assert db.execute("SELECT project_id FROM projects").fetchone() == (project.project_id,)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def submit(lab, request_id="demo-1", **options):
    project, path, *_ = lab
    return asyncio.run(run_mcp_agent("验证项目", project_id=project.project_id, cache=path.parent,
                                     request_id=request_id, **options))


def test_idempotency_cli_reuses_exact_run_after_another_measurement(lab, capsys):
    from autoeng_agent.mcp_agent import main as run_cli

    project, path, chat, lookup, spice = lab
    chat.side_effect = [call(LOOKUP, question=GBW_QUERY), call(CALC), call(AMP)] * 2
    first = RunTrace()
    submit(lab, journal=first)
    submit(lab, "intentional-retest")
    calls = chat.call_count
    run_cli(["验证项目", "--cache", str(path.parent), "--project", project.project_id, "--request-id", "demo-1"])
    answer = capsys.readouterr().out
    assert first.run_id in answer and "复用" in answer and "142.248" in answer
    assert chat.call_count == calls and lookup.await_count == spice.await_count == 2
    with open_database(path) as db:
        assert db.execute("SELECT count(*) FROM runs").fetchone() == (2,)


def test_idempotency_follows_resume(lab):
    _, path, _, _, spice = lab
    parent = RunTrace()
    submit(lab, journal=parent, pause_after="estimate")
    with pytest.raises(AgentError, match=parent.run_id):
        submit(lab)
    resume(path, parent.run_id)
    with open_database(path) as db:
        child, = db.execute("SELECT run_id FROM verification_requests").fetchone()
    assert child != parent.run_id and child in submit(lab)
    spice.assert_awaited_once()


def test_idempotency_conflicts(lab):
    project, path, _, _, spice = lab
    submit(lab)
    other = create_project(path.parent, "其他")
    with pytest.raises(AgentError, match="其他项目"):
        submit((other, path))
    revise(path.parent, project.project_id, 1, gain=20)
    with pytest.raises(AgentError, match="修订"):
        submit(lab)
    spice.assert_awaited_once()


@pytest.mark.parametrize("file", ["report.md", "sweep.csv", "bode.png"])
def test_idempotency_refuses_damaged_result(lab, file):
    _, path, _, _, spice = lab
    journal = RunTrace()
    submit(lab, journal=journal)
    (path.parent / "reports" / journal.run_id / file).write_bytes(b"changed")
    with pytest.raises(AgentError, match="拒绝复用或重发"):
        submit(lab)
    spice.assert_awaited_once()


def test_idempotency_lost_reply(lab):
    *_, spice = lab
    spice.side_effect = MCPTransientError("lost")
    submit(lab)
    with pytest.raises(AgentError, match="禁止重放"):
        submit(lab)
    spice.assert_awaited_once()


@pytest.mark.parametrize("value", [None, "broken", -1, float("inf"), 120000])
def test_invalid_saved_measurement_is_never_reused(lab, value):
    from autoeng_agent.projects import inspect_project

    project, path, _, _, spice = lab
    submit(lab)
    with open_database(path) as db:
        db.execute("UPDATE project_runs SET ngspice_hz=?", (value,))
    assert "暂不采纳" in inspect_project(path.parent, project.project_id)[2]
    with pytest.raises(AgentError, match="拒绝复用或重发"):
        submit(lab)
    spice.assert_awaited_once()


def test_idempotency_race_at_started(lab, monkeypatch):
    from threading import Barrier
    from autoeng_agent.idempotency import previous_result

    project, path, _, _, spice = lab
    barrier = Barrier(2, timeout=5)

    def simultaneous(*args):
        assert previous_result(*args) is None
        barrier.wait()

    monkeypatch.setattr("autoeng_agent.core.mcp_loop.previous_result", simultaneous)

    async def exercise():
        return await asyncio.gather(*(run_mcp_agent("验证项目", cache=path.parent,
            project_id=project.project_id, request_id="race") for _ in range(2)), return_exceptions=True)

    replies = asyncio.run(exercise())
    assert sum(isinstance(r, AgentError) and "并发登记" in str(r) for r in replies) == 1
    assert sum(isinstance(r, str) and "142.248" in r for r in replies) == 1
    spice.assert_awaited_once()
    with open_database(path) as db:
        for table in ("runs", "project_runs", "checkpoints", "verification_requests"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (1,)


@pytest.mark.parametrize("bad", ["", "a" * 65, "id with spaces", "../demo"])
def test_idempotency_bad_key(lab, bad):
    with pytest.raises(ValueError, match="请求 ID"):
        submit(lab, bad)
    lab[-1].assert_not_awaited()


def test_idempotency_upgrade_v4_no_invented_key(lab):
    _, path, *_ = lab
    key, _ = start(lab, "estimate")
    with open_database(path) as db:
        db.execute("DROP TABLE verification_requests")
        db.execute("PRAGMA user_version=4")
    initialize_database(path)
    with open_database(path) as db:
        assert db.execute("SELECT * FROM verification_requests").fetchall() == []
        assert db.execute("SELECT run_id,stage FROM checkpoints").fetchone() == (key, "estimate_done")


def test_idempotency_evidence_changed(lab, monkeypatch):
    submit(lab)
    monkeypatch.setattr("autoeng_agent.projects.read_evidence", lambda cache: None)
    with pytest.raises(AgentError, match="手册证据"):
        submit(lab)
    lab[-1].assert_awaited_once()


def test_idempotency_rollback_after_dispatch(lab):
    _, path, _, _, spice = lab
    with open_database(path) as db:
        db.execute("""CREATE TRIGGER reject_result BEFORE UPDATE OF report_digest ON project_runs
                      BEGIN SELECT RAISE(ABORT,'fault'); END""")
    with pytest.raises(AgentError, match="检查点写入失败"):
        submit(lab)
    with pytest.raises(AgentError, match="禁止重放"):
        submit(lab)
    spice.assert_awaited_once()


def test_idempotency_claim_failure_does_not_dispatch(lab):
    _, path, chat, _, spice = lab
    with open_database(path) as db:
        db.execute("""CREATE TRIGGER reject_request BEFORE INSERT ON verification_requests
                      BEGIN SELECT RAISE(ABORT,'fault'); END""")
    with pytest.raises(AgentError, match="检查点"):
        submit(lab)
    with open_database(path) as db:
        assert db.execute("SELECT count(*) FROM runs").fetchone() == (0,)
    chat.assert_not_called()
    spice.assert_not_awaited()


@pytest.mark.parametrize("pause", ["lookup", "estimate"])
def test_run_plan_resume_and_reuse(lab, pause):
    _, path, chat, lookup, spice = lab
    parent = RunTrace()
    lines = []
    submit(lab, journal=parent, pause_after=pause, run_plan=True, trace=lines.append)
    assert "步骤状态 simulate_01 → pending" in lines
    lines.clear()
    spice.assert_not_awaited()
    child = RunTrace()
    answer = asyncio.run(run_mcp_agent(None, cache=path.parent, resume=parent.run_id, run_plan=True,
                                       journal=child, trace=lines.append))
    assert "步骤状态 lookup_01 → succeeded (restored)" in lines
    assert ("步骤状态 estimate_01 → succeeded (restored)" in lines) == (pause == "estimate")
    assert "步骤状态 simulate_01 → succeeded" in lines
    assert "142.248" in answer and child.run_id in submit(lab, run_plan=True)
    chat.assert_not_called()
    lookup.assert_awaited_once()
    spice.assert_awaited_once()
