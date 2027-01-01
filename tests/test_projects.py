"""项目修订、证据失效、跨会话查询。所有文件均在 pytest 临时目录。"""

import asyncio
import json
import sqlite3
from unittest.mock import patch

import pytest

from autoeng_agent.core.mcp_loop import run_mcp_agent
from autoeng_agent.core.reliability import RunTrace
from autoeng_agent.database import initialize_database, open_database
from autoeng_agent.projects import (
    Design, Evidence, create_project, inspect_project, main,
    read_evidence, report_digest, revise, revision_log,
)
from autoeng_agent.repository import ConversationRepository
from autoeng_agent.sessions import new_session
from autoeng_agent.trace_store import record_trace


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr("autoeng_agent.projects.read_evidence", lambda cache: Evidence("a"*64, 31, 1.2e6))
    return create_project(tmp_path, "实验 A")


@pytest.mark.parametrize("fields", [
    {"gain": 1}, {"gain": float("nan")}, {"gain": True}, {"rail_v": 0},
    {"load_ohm": -1}, {"rg_ohm": float("inf")}, {"gain": 1e308, "rg_ohm": 1e308},
])
def test_invalid_design(fields):
    with pytest.raises(ValueError):
        Design(**fields)


def test_revision_isolation_and_stale_editor(tmp_path, project):
    second = revise(tmp_path, project.project_id, 1, gain=20)
    assert second.design.rf_ohm == 19000
    assert second.evidence == project.evidence
    with pytest.raises(ValueError, match="新修订"):
        revise(tmp_path, project.project_id, 1, gain=30)
    with pytest.raises(ValueError, match="未改变"):
        revise(tmp_path, project.project_id, 2, gain=20)
    original, valid, summary = inspect_project(tmp_path, project.project_id, 1)
    assert original == project and valid and "120 kHz" in summary and "历史" in summary
    assert "60 kHz" in inspect_project(tmp_path, project.project_id)[2]
    other = create_project(tmp_path, "实验 A")
    assert other.project_id != project.project_id
    with pytest.raises(ValueError):
        inspect_project(tmp_path, other.project_id, 2)


def test_no_evidence_and_corrupt_pdf(tmp_path):
    item = create_project(tmp_path, "仅设计")
    assert item.evidence is None
    (tmp_path / "lm358.pdf").write_bytes(b"not a pdf")
    (tmp_path / "lm358.rows.json").write_text(json.dumps([{
        "part": "LM358B", "symbol": "GBW", "document": "SLOS068AB", "section": "5.5",
        "temperature": "TA = 25°C", "unit": "MHz", "page": 6, "condition": "",
    }]), encoding="utf8")
    assert read_evidence(tmp_path) is None
    with patch("autoeng_agent.core.mcp_loop.connect_services") as services:
        answer = asyncio.run(run_mcp_agent("验证项目", cache=tmp_path, project_id=item.project_id))
        assert "证据缺失" in answer and "120 kHz" not in answer
        services.assert_not_called()


def test_changed_source_requires_new_revision(tmp_path, project, monkeypatch):
    changed = Evidence("b"*64, 31, 1.2e6)
    monkeypatch.setattr("autoeng_agent.projects.read_evidence", lambda cache: changed)
    _, valid, answer = inspect_project(tmp_path, project.project_id)
    assert not valid and "120 kHz" not in answer
    updated = revise(tmp_path, project.project_id, 1)
    assert updated.evidence == changed and updated.revision == 2
    assert inspect_project(tmp_path, project.project_id)[1]


@pytest.mark.parametrize("change", [{"gain": 20}, {"load_ohm": 2000}, {"rail_v": 5}, {"rg_ohm": 500}])
def test_unsupported_design_stops_before_model(tmp_path, project, change):
    revise(tmp_path, project.project_id, 1, **change)
    journal = RunTrace()
    with patch("autoeng_agent.core.mcp_loop.connect_services") as services:
        asyncio.run(run_mcp_agent("验证项目", cache=tmp_path, project_id=project.project_id, journal=journal))
        services.assert_not_called()
    assert [e["event"] for e in journal.events] == ["started", "unsupported"]
    with open_database(tmp_path / "history.sqlite3") as db:
        assert db.execute("SELECT revision, report_digest FROM project_runs").fetchall() == [(2, None)]


def test_snapshot_survives_edit_clear_and_report_change(tmp_path, project):
    path = tmp_path / "history.sqlite3"
    key = project.project_id
    a, b = new_session(path), new_session(path)
    trace = RunTrace()
    trace.project, trace.project_action = project, "verify"
    files = tmp_path / "reports" / trace.run_id
    files.mkdir(parents=True)
    for name in ("report.md", "sweep.csv", "bode.png"):
        (files / name).write_bytes(b"fixture")
    with open_database(path) as db:
        task = ConversationRepository(db).create_task(a)

    async def measure():
        async with record_trace(path, trace, task.task_id):
            trace.emit("started")
            revise(tmp_path, key, 1, gain=20)
            trace.report_verified = True
            trace.project_result = (142248, 142248.084, report_digest(tmp_path, trace.run_id))
            trace.emit("completed")

    asyncio.run(measure())
    with open_database(path) as db:
        ConversationRepository(db).clear_session(a)
        assert [(row[0], row[-1]) for row in revision_log(db, key)] == [(2, 0), (1, 1)]
    answer = asyncio.run(run_mcp_agent("查看项目", cache=tmp_path, session_id=b, project_id=key))
    assert "60 kHz" in answer and "142.248" not in answer
    assert "142.248" in inspect_project(tmp_path, key, 1)[2]
    (files / "sweep.csv").write_bytes(b"changed")
    stale = inspect_project(tmp_path, key, 1)[2]
    assert "未通过复核" in stale and "142.248" not in stale
    with open_database(path) as db:
        assert ConversationRepository(db).list_messages(b)[-1].content == answer
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_project_cli_and_explicit_actions(tmp_path, capsys):
    args = ["--cache", str(tmp_path)]
    main([*args, "create", "演示"])
    key = capsys.readouterr().out.split()[2]
    main([*args, "revise", key, "--gain", "20", "--base", "1"])
    main([*args, "log", key])
    main([*args, "show", key])
    text = capsys.readouterr().out
    assert "v2" in text and "v1" in text and "19000 Ω" in text
    with pytest.raises(ValueError, match="明确"):
        asyncio.run(run_mcp_agent("改为20并仿真", cache=tmp_path, project_id=key))


def test_version_two_upgrade_rollback(tmp_path):
    path = tmp_path / "v2.sqlite3"
    initialize_database(path)
    with open_database(path) as db:
        db.execute("DROP TABLE verification_requests")
        db.execute("DROP TABLE checkpoints")
        db.execute("DROP TABLE project_runs")
        db.execute("DROP TABLE project_revisions")
        db.execute("DROP TABLE projects")
        db.execute("PRAGMA user_version = 2")
        db.execute("INSERT INTO runs(run_id,started_utc,status) VALUES ('a','utc','completed')")
        db.execute("CREATE INDEX project_history ON runs(status)")
    with pytest.raises(sqlite3.OperationalError):
        initialize_database(path)
    with open_database(path) as db:
        assert db.execute("PRAGMA user_version").fetchone() == (2,)
        assert not db.execute("SELECT name FROM sqlite_master WHERE name='projects'").fetchall()
        db.execute("DROP INDEX project_history")
    initialize_database(path)
    with open_database(path) as db:
        assert db.execute("SELECT run_id FROM runs").fetchall() == [("a",)]
        assert db.execute("PRAGMA user_version").fetchone() == (5,)
