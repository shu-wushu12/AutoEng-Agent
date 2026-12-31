"""离线验证评测器，防止错误终态、错误参数和重复写入被计为成功。"""

from evals.mcp_release import CASES, CURRENT, POWER, score, summarize


def test_wrong_argument_and_extra_request():
    case = CASES[0]
    events = [{"event": "requested"}] * 3 + [
        {"event": "dispatch", "tool": name} for name, _ in case.steps
    ] + [{"event": "completed", "elapsed_ms": 1}]
    row = score(case, events, [CURRENT, (POWER[0], {"current_a": 25})], "3 W")
    assert (row["correct"], row["requests"]) == (1, 3)
    assert not row["passed"]
    assert not score(case, events, case.steps, "13 W")["passed"]
    assert score(case, events, case.steps, "3 W")["passed"]


def test_stop_requires_cause_and_no_model():
    case = next(c for c in CASES if c.name == "no_source")
    events = [{"event": "offline", "service": "datasheet"},
              {"event": "failed", "error": "MCPClientError", "elapsed_ms": 100}]
    assert score(case, events, [], "")["passed"]
    assert not score(case, events[1:], [], "")["passed"]
    assert not score(case, [{"event": "model"}] + events, [], "")["passed"]


def test_duplicate_write_rejected():
    case = next(c for c in CASES if c.name == "gain10")
    events = [{"event": "requested"}] * 3 + [
        {"event": "dispatch", "tool": case.steps[i][0]} for i in (0, 2, 2)
    ] + [{"event": "completed", "elapsed_ms": 1}]
    assert not score(case, events, case.steps, "120 kHz / 142.248 kHz")["passed"]


def test_latency_excludes_fast_stops():
    rows = [dict(group=group, elapsed_ms=t, passed=True, correct=0, requests=0)
            for group, t in [("normal", 100), ("normal", 400), ("stop", 0)]]
    result = summarize(rows)
    assert result["normal_ms"] == {"p50": 250, "p95": 400}
    assert result["metrics"]["normal"] == [2, 2]
    assert result["metrics"]["stop"] == [1, 1]
