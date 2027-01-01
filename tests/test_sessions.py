"""Day 7.5：用真实的临时 SQLite 库，仅替换模型和 MCP 传输。"""

import asyncio
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock, patch

import pytest

from autoeng_agent.core.mcp_loop import run_mcp_agent
from autoeng_agent.database import open_database
from autoeng_agent.exceptions import AgentError
from autoeng_agent.mcp_agent import main as agent_main
from autoeng_agent.mcp_router import Router
from autoeng_agent.repository import ConversationRepository
from autoeng_agent.sessions import main, new_session, save_pair, select_history
from autoeng_agent.tools.session_dc import CURRENT, POWER, RESISTANCE, plan_dc

FIRST = "12 V、48 Ω，求电流。"
NEXT = "刚才那个电路的功率是多少？"


def request(name, **args):
    return {"role": "assistant", "tool_calls": [{"id": name, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}]}


AMP = request(CURRENT, voltage_v=12, resistance_ohm=48)
WATT = request(POWER, voltage_v=12, current_a=.25)


@pytest.fixture
def lab(tmp_path):
    client = Mock(tools=[{"type": "function", "function": {"name": name}}
                         for name in (CURRENT, POWER, RESISTANCE)], dispatch=AsyncMock())

    @asynccontextmanager
    async def connect(*args, **kwargs):
        router = Router(kwargs["policy"], kwargs["journal"])
        router.register("engineering", client)
        yield router

    path = tmp_path / "history.sqlite3"
    with patch("autoeng_agent.core.mcp_loop.connect_services", connect), patch(
            "autoeng_agent.core.mcp_loop.chat") as chat:
        yield path, new_session(path), chat, client.dispatch


def ask(path, sid, question, **kwargs):
    return asyncio.run(run_mcp_agent(question, session_id=sid, cache=path.parent, **kwargs))


def test_restart_recalculate_and_link(lab):
    path, sid, chat, dispatch = lab
    chat.side_effect = [AMP, WATT, AMP, WATT]
    dispatch.side_effect = [{"current_a": .25}, {"current_a": .25}, {"power_w": 3}]
    assert "0.25 A" in ask(path, sid, FIRST)
    with open_database(path) as db:
        db.execute("UPDATE messages SET content = '错误的 99 A' WHERE role = 'assistant'")
    assert "3 W" in ask(path, sid, NEXT)
    sent = chat.call_args_list[1]
    assert [m["role"] for m in sent.args[0]] == ["system", "user", "assistant", "user"]
    assert [m["content"] for m in sent.args[0][1:]] == [FIRST, "错误的 99 A", NEXT]
    assert [s["function"]["name"] for s in sent.kwargs["tools"]] == [CURRENT]
    assert [c.args[0]["name"] for c in dispatch.await_args_list] == [CURRENT, CURRENT, POWER]
    with open_database(path) as db:
        repo = ConversationRepository(db)
        tasks = repo.list_tasks(sid)
        assert len(tasks) == 2
        assert all(len(repo.list_run_ids(t.task_id)) == 1 for t in tasks)
        assert len(repo.list_messages(sid)) == 4
        assert db.execute("SELECT count(*) FROM runs WHERE status='completed'").fetchone() == (2,)


def test_other_session_and_zero_budget_do_not_inherit(lab):
    path, sid, chat, dispatch = lab
    chat.side_effect = [AMP]
    dispatch.return_value = {"current_a": .25}
    ask(path, sid, FIRST)
    assert "请明确" in ask(path, new_session(path), NEXT)
    assert "请明确" in ask(path, sid, NEXT, history_tokens=0)
    assert "请明确" in ask(path, sid, NEXT)  # 前一个任务资料不足，不能越过它取旧值。
    assert chat.call_count == 1
    with pytest.raises(ValueError, match="不存在"):
        ask(path, "unknown", FIRST)


def test_argument_feedback_and_wrong_result(lab):
    path, sid, chat, dispatch = lab
    chat.side_effect = [request(CURRENT, voltage_v=24, resistance_ohm=48), AMP]
    dispatch.return_value = {"current_a": .5}
    with pytest.raises(AgentError, match="复算"):
        ask(path, sid, FIRST)
    dispatch.assert_awaited_once_with(AMP["tool_calls"][0]["function"], meta=None)
    with open_database(path) as db:
        assert ConversationRepository(db).list_messages(sid) == []
        assert db.execute("SELECT status FROM runs").fetchone() == ("failed",)


def test_pair_transaction_rollback(lab, caplog):
    path, sid, chat, dispatch = lab
    chat.side_effect = [AMP]
    dispatch.return_value = {"current_a": .25}
    with open_database(path) as db:
        db.execute("""CREATE TRIGGER stop_answer BEFORE INSERT ON messages
                      WHEN NEW.role='assistant' BEGIN SELECT RAISE(ABORT, 'private'); END""")
    assert "0.25 A" in ask(path, sid, FIRST)
    assert "未保存" in caplog.text and "private" not in caplog.text
    with open_database(path) as db:
        assert ConversationRepository(db).list_messages(sid) == []
    assert "请明确" in ask(path, sid, NEXT)
    dispatch.assert_awaited_once()


def test_session_commands_and_targeted_clear(lab, capsys):
    path, sid, chat, dispatch = lab
    chat.side_effect = [AMP]
    dispatch.return_value = {"current_a": .25}
    options = ["--cache", str(path.parent)]
    agent_main([FIRST, "--new-session", *options])
    with open_database(path) as db:
        other = db.execute("SELECT session_id FROM sessions WHERE session_id != ?", (sid,)).fetchone()[0]
        task = ConversationRepository(db).create_task(sid)
    save_pair(path, task.task_id, "私密内容", "答复")
    capsys.readouterr()
    main(options)
    listed = capsys.readouterr().out
    assert other in listed and FIRST not in listed and "私密内容" not in listed
    main([*options, "--show", other])
    assert FIRST in capsys.readouterr().out
    main([*options, "--clear", other])
    with open_database(path) as db:
        repo = ConversationRepository(db)
        assert repo.get_session(other) is None and not repo.list_tasks(other)
        assert len(repo.list_messages(sid)) == 2
        assert db.execute("SELECT task_id FROM runs").fetchall() == [(None,)]
        assert db.execute("SELECT COUNT(*) FROM run_events").fetchone()[0] > 0
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    with pytest.raises(SystemExit, match="不存在"):
        main([*options, "--clear", other])


def test_window_uses_whole_recent_pairs():
    pairs = [("新", "a"), ("旧", "b")]
    assert select_history(pairs, 27) == []
    assert select_history(pairs, 28) == pairs[:1]
    assert select_history(pairs, 56) == pairs[::-1]
    with pytest.raises(ValueError):
        select_history(pairs, -1)


def test_explicit_changes_and_new_context():
    old = [(FIRST, "0.25 A"), (NEXT, "3 W")]
    steps, context = plan_dc("电阻改为24 Ω，功率呢？", old)
    assert len(context) == 4 and steps[-1].expected == 6
    steps, context = plan_dc("电压为 10 V，电流为 250 mA，求电阻", old)
    assert context == [] and steps[0].expected == 40
    steps, context = plan_dc("5 V、1 kΩ，求功率", old)
    assert not context and steps[-1].expected == .025


@pytest.mark.parametrize("question", [
    "电压改为24 Ω，功率呢？", "电阻改为0 Ω，功率呢？", "改为12，功率呢？",
    "12 V、48 Ω、24 Ω，求电流", "12 V、48 Ω，求电流和功率", "交流 12 V、48 Ω，求功率",
])
def test_ambiguous_inputs_stop(question):
    assert plan_dc(question, [(FIRST, "0.25 A")]) == (None, [])
