"""Day 8.1：离线计划、前置条件和禁止越序。"""

import subprocess
import sys

import pytest

from autoeng_agent.tools.bandwidth import Goal
from autoeng_agent.tools.simulation import parse_experiment
from autoeng_agent.workflow import DEFAULT, main, next_step, simulation_steps


def test_amplifier_progress():
    steps = simulation_steps(parse_experiment(DEFAULT))
    assert [(s.executor, s.tool) for s in steps] == [
        ("datasheet", "mcp_lookup_datasheet"),
        ("host", "estimate_bandwidth"),
        ("spice", "mcp_simulate_lm358b_amplifier"),
    ]
    available = {"goal"}
    for step, output in zip(steps, ("evidence", "estimate", "report"), strict=True):
        assert next_step(steps, available) == step
        assert set(step.inputs) == available
        assert step.output == output
        available.add(output)
    assert next_step(steps, available) is None


@pytest.mark.parametrize("available", [set(), {"goal", "estimate"}, {"goal", "evidence", "report"}])
def test_invalid_progress(available):
    with pytest.raises(ValueError):
        next_step(simulation_steps(parse_experiment(DEFAULT)), available)


@pytest.mark.parametrize("goal", [Goal("LM358B", 20), (0, 1), (1, float("inf")), (True, 1)])
def test_reject_invalid_goal(goal):
    with pytest.raises(ValueError):
        simulation_steps(goal)


def test_rc_preview(capsys):
    main(["仿真 RC 低通，R=1kΩ，C=1uF"])
    title, step = capsys.readouterr().out.splitlines()
    assert "1000 Ω" in title and "1e-06 F" in title
    assert "mcp_simulate_rc_lowpass" in step


@pytest.mark.parametrize("question", ["12 V、48 Ω，求电流", "仿真 RC 低通，R=1kΩ", DEFAULT.replace("10", "20")])
def test_unsupported_preview(question, capsys):
    with pytest.raises(SystemExit) as exc:
        main([question])
    assert exc.value.code == 2
    assert not capsys.readouterr().out


def test_preview_in_empty_directory(tmp_path):
    result = subprocess.run([sys.executable, "-I", "-X", "utf8", "-m", "autoeng_agent.workflow"],
                            cwd=tmp_path, capture_output=True, encoding="utf8", timeout=15, check=True)
    assert "未执行" in result.stdout and "estimate_bandwidth" in result.stdout
    assert not list(tmp_path.iterdir())
