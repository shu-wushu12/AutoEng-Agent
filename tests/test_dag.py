"""Day 8.2：从步骤输入建图，验证静态分层和动态就绪条件。"""

from graphlib import TopologicalSorter
from itertools import permutations

import pytest

from autoeng_agent.dag import Step, WorkflowDAG
from autoeng_agent.workflow import AMPLIFIER, LOW_PASS, main, next_step
from examples.dag_demo import design_graph


def node(name, *inputs):
    return Step(name, "host", inputs, name)


def test_amplifier_keeps_direct_evidence_edge():
    graph = WorkflowDAG(AMPLIFIER)
    assert graph.successors == {"evidence": ["estimate", "report"], "estimate": ["report"], "report": []}
    assert graph.indegree == {"evidence": 0, "estimate": 1, "report": 2}
    assert graph.layers == (("evidence",), ("estimate",), ("report",))
    assert graph.order == AMPLIFIER


def test_all_declaration_orders_agree_with_graphlib():
    for steps in permutations(AMPLIFIER):
        dependencies = {step.output: set(step.inputs) - {"goal"} for step in steps}
        expected = tuple(TopologicalSorter(dependencies).static_order())
        assert tuple(s.output for s in WorkflowDAG(steps).order) == expected
        assert next_step(steps, {"goal"}) == AMPLIFIER[0]


def test_rc_has_no_internal_edges():
    graph = WorkflowDAG(LOW_PASS)
    assert graph.indegree == {"report": 0}
    assert graph.successors == {"report": []}
    assert graph.ready_steps({"goal"}) == LOW_PASS
    assert graph.next_step({"goal", "report"}) is None


def test_ready_is_not_a_barrier_between_layers():
    graph = design_graph()
    assert graph.layers == (("evidence", "rf"), ("estimate",), ("summary",))
    available = {"goal", "evidence"}
    assert [s.output for s in graph.ready_steps(available)] == ["rf", "estimate"]
    assert available == {"goal", "evidence"}
    assert graph.next_step(available | {"estimate"}).output == "rf"
    assert graph.next_step(available | {"estimate", "rf"}).output == "summary"
    assert graph.next_step({"goal", "rf"}).output == "evidence"
    assert graph.next_step({"goal"}).output == "evidence"


def test_invalid_completed_branch_is_checked_even_if_another_is_ready():
    with pytest.raises(ValueError, match="summary.*rf"):
        design_graph().ready_steps({"goal", "evidence", "estimate", "summary"})


@pytest.mark.parametrize("steps, reason", [
    ((), "至少"),
    ((node("goal"),), "外部输入"),
    ((node(""),), "不能为空"),
    ((node("a"), node("a")), "重复输出"),
    ((node("a", "goal", "goal"),), "重复输入"),
    ((node("a", "typo"),), "typo.*生产者"),
    ((node("a", "a"),), "循环依赖"),
    ((node("a", "b"), node("b", "a")), "循环依赖"),
    ((node("start", "goal"), node("a", "b"), node("b", "a"), node("end", "b")), "无法排序.*a, b, end"),
])
def test_bad_graph_rejected_before_execution(steps, reason):
    with pytest.raises(ValueError, match=reason):
        WorkflowDAG(steps)


def test_long_chain_without_recursion():
    graph = WorkflowDAG(node(str(i), str(i-1) if i else "goal") for i in reversed(range(1500)))
    assert len(graph.layers) == 1500
    assert graph.layers[0] == ("0",)
    assert graph.layers[-1] == ("1499",)


def test_preview_dag(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    main(["--dag"])
    out = capsys.readouterr().out
    assert "evidence  入度 0  出度 2" in out and "第 3 层  report" in out
    assert not list(tmp_path.iterdir())
