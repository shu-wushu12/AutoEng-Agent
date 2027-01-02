"""Day 8.3：结构化计划的契约、依赖、序列化和纯离线入口。"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from autoeng_agent.plan import Plan, PlanStep, simulation_plan
from autoeng_agent.tools.simulation import parse_experiment
from autoeng_agent.workflow import DEFAULT, RC


EXAMPLE = Path(__file__).resolve().parents[1] / "examples/day83.json"
RC_ARGS = {"resistance_ohm": 1000, "capacitance_farad": 1e-6}


def example():
    return json.loads(EXAMPLE.read_text(encoding="utf8"))


@pytest.mark.parametrize("question", [DEFAULT, "仿真 RC 低通，R=1kΩ，C=1uF"])
def test_builtin_roundtrip(question):
    plan = simulation_plan(parse_experiment(question))
    loaded = Plan.from_json(plan.to_json())
    assert loaded.steps == plan.steps
    assert loaded.graph.layers == plan.graph.layers
    assert loaded.to_json() == plan.to_json()


def test_distinguish_data_and_control_dependencies():
    data = example()
    data["steps"].reverse()
    plan = Plan.from_json(json.dumps(data))
    assert plan.by_id["simulate_a"].output == plan.by_id["simulate_b"].output == "report"
    assert {s.step_id for s in plan.ready_steps({})} == {"lookup_a", "lookup_b"}
    results = {"lookup_a": "a", "lookup_b": "b", "estimate_a": 1, "estimate_b": 2}
    assert [s.step_id for s in plan.ready_steps(results)] == ["simulate_a"]
    with pytest.raises(ValueError, match="未就绪"):
        plan.resolve_inputs("simulate_b", results)
    results["simulate_a"] = "previous report"
    assert plan.resolve_inputs("simulate_b", results) == {"evidence": "b", "estimate": 2}
    results["simulate_b"] = "second report"
    assert plan.ready_steps(results) == ()
    with pytest.raises(ValueError, match="已完成"):
        plan.resolve_inputs("simulate_b", results)


def test_repeated_rc_uses_own_arguments():
    args = RC_ARGS.copy()
    plan = Plan([PlanStep("a", RC, args), PlanStep("b", RC, dict(args, resistance_ohm=2200))])
    args.clear()
    loaded = Plan.from_json(plan.to_json())
    assert [s.arguments["resistance_ohm"] for s in loaded.ready_steps({})] == [1000, 2200]
    with pytest.raises(TypeError):
        loaded.steps[0].arguments["resistance_ohm"] = 2


def test_dependency_union_and_progress_validation():
    data = example()
    data["steps"][2]["depends_on"] = ["lookup_a"]
    plan = Plan.from_json(json.dumps(data))
    assert plan.graph.indegree["estimate_a"] == 1
    with pytest.raises(ValueError, match="未知已完成"):
        plan.ready_steps({"report"})
    with pytest.raises(ValueError, match="缺少前置"):
        plan.ready_steps({"estimate_a"})


@pytest.mark.parametrize("index, change, error", [
    (1, {"step_id": "lookup_a"}, "重复步骤"),
    (0, {"step_id": "goal"}, "无效步骤"),
    (0, {"step_id": "../bad"}, "无效步骤"),
    (0, {"tool": "unknown"}, "未知工具"),
    (0, {"executor": "other"}, "未知字段"),
    (0, {"arguments": {"question": "another part"}}, "固定"),
    (2, {"inputs": {}}, "inputs"),
    (2, {"inputs": {"evidence": "lookup_a"}}, "from_step"),
    (2, {"inputs": {"evidence": {"from_step": "missing"}}}, "生产者"),
    (2, {"inputs": {"evidence": {"from_step": "estimate_b"}}}, "类型不符"),
    (2, {"inputs": {"evidence": {"from_step": "lookup_a", "path": "secret"}}}, "from_step"),
    (2, {"arguments": {"gbw_hz": 1}}, "空对象"),
    (4, {"arguments": {"report_id": "manual"}}, "空对象"),
    (4, {"depends_on": ["simulate_b"]}, "循环依赖"),
    (4, {"depends_on": ["simulate_a"]}, "循环依赖"),
    (4, {"depends_on": ["lookup_a", "lookup_a"]}, "重复项"),
    (4, {"depends_on": "lookup_a"}, "列表"),
])
def test_invalid_step(index, change, error):
    data = example()
    data["steps"][index].update(change)
    with pytest.raises(ValueError, match=error):
        Plan.from_json(json.dumps(data))


def test_mixing_sources_is_rejected_even_with_correct_types():
    data = example()
    data["steps"][-1]["inputs"]["evidence"]["from_step"] = "lookup_a"
    with pytest.raises(ValueError, match="同一份手册证据"):
        Plan.from_json(json.dumps(data))


@pytest.mark.parametrize("value", [True, 0, -1, "1k", float("nan"), float("inf")])
def test_invalid_rc(value):
    with pytest.raises(ValueError):
        PlanStep("rc", RC, dict(RC_ARGS, resistance_ohm=value))


@pytest.mark.parametrize("text", [
    "[]", '{"version":true,"steps":[]}', '{"version":2,"steps":[]}',
    '{"version":1,"steps":[]}', '{"version":1,"steps":{}}',
    '{"version":1,"steps":[],"steps":[]}', '{"version":1,"steps":[{}]}',
])
def test_invalid_document(text):
    with pytest.raises(ValueError):
        Plan.from_json(text)


def test_duplicate_key_cannot_silently_replace_reference():
    text = EXAMPLE.read_text(encoding="utf8")
    bad = text.replace('"from_step": "lookup_a"', '"from_step": "lookup_b", "from_step": "lookup_a"', 1)
    with pytest.raises(ValueError, match="重复 JSON 字段 from_step"):
        Plan.from_json(bad)


def test_cli_is_offline(tmp_path):
    cmd = [sys.executable, "-I", "-X", "utf8", "-m", "autoeng_agent.plan"]

    def run(*args):
        return subprocess.run([*cmd, *args], cwd=tmp_path, capture_output=True, encoding="utf8", timeout=15)

    raw = run("--json")
    assert raw.returncode == 0 and len(Plan.from_json(raw.stdout).steps) == 3
    preview = run("--load", EXAMPLE)
    assert preview.returncode == 0 and "等待 simulate_a" in preview.stdout
    assert run(DEFAULT, "--load", EXAMPLE).returncode == 2
    assert run(DEFAULT.replace("10", "20")).returncode == 2
    assert not list(tmp_path.iterdir())
