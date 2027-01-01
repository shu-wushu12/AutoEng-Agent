"""离线边界检查 + 可选真实 ngspice 子进程对照。"""

import asyncio
import json
import os
from pathlib import Path
import shutil
from threading import Event
from unittest.mock import Mock, patch

import numpy as np
import pytest
from mcp.server.fastmcp.exceptions import ToolError
from mcp.shared.memory import create_connected_server_and_client_session

from autoeng_agent.bode import BodeSweep, sweep_rc
from autoeng_agent.mcp_client import connect_mcp
from autoeng_agent.mcp_spice import create_server
from autoeng_agent.spice import MeasurementError, SimulationError, SimulationTimeout
from autoeng_agent.tools.simulation import AMP, RC
from examples.mcp.spice_demo import CACHE, parameters
from examples.spice.lm358b_gain import measure

ARGS = dict(resistance_ohm=1000, capacitance_farad=1e-6)
NGSPICE = os.getenv("AUTOENG_NGSPICE")


def test_discovery_and_argument_boundary(tmp_path):
    async def exercise():
        async with create_connected_server_and_client_session(create_server(tmp_path)) as session:
            tools = {t.name: t for t in (await session.list_tools()).tools}
            assert set(tools) == {RC, AMP}
            assert tools[AMP].inputSchema["properties"] == {}
            assert set(tools[RC].inputSchema["required"]) == set(ARGS)
            for t in tools.values():
                assert t.inputSchema["additionalProperties"] is False
                assert "files" in t.outputSchema["required"]
            for args in [
                dict(ARGS, netlist="bad.cir"), dict(ARGS, executable="other"),
                dict(ARGS, timeout=9), dict(ARGS, cache="../"), dict(ARGS, resistance_ohm=True),
                dict(ARGS, capacitance_farad="1u"), dict(ARGS, resistance_ohm=0),
                dict(ARGS, capacitance_farad=-1), {"resistance_ohm": 100},
            ]:
                assert (await session.call_tool(RC, args)).isError, args
            assert (await session.call_tool(AMP, {"gain": 20})).isError
            assert (await session.call_tool(AMP, {"archive": "test.zip"})).isError
            assert (await session.call_tool(RC, dict(ARGS, capacitance_farad=1e-20))).isError
            missing = await session.call_tool(AMP, {})
            assert missing.isError and "slom472.zip" in missing.content[0].text

    with patch("autoeng_agent.mcp_spice.sweep_rc") as rc, patch("autoeng_agent.mcp_spice.measure_gain10") as amp:
        asyncio.run(exercise())
        rc.assert_not_called()
        amp.assert_not_called()
    assert not (tmp_path / "reports").exists()


def sample(fc=159.155):
    f = np.array([0.1, fc, 100000.])
    return BodeSweep(f, 1/(1+1j*f/fc), 1/(2*np.pi*0.001), fc)


def test_errors_then_success_and_tolerance(tmp_path):
    async def exercise():
        async with create_connected_server_and_client_session(create_server(tmp_path, 2)) as session:
            for category in ["timeout:", "simulation:", "measurement:", "storage:"]:
                failed = await session.call_tool(RC, ARGS)
                assert failed.isError and category in failed.content[0].text
                assert not (tmp_path / "reports").exists()
            for status in ["passed", "out_of_tolerance"]:
                reply = await session.call_tool(RC, ARGS)
                assert not reply.isError and reply.structuredContent["status"] == status

    with patch("autoeng_agent.mcp_spice.sweep_rc", side_effect=[
        SimulationTimeout("late"), SimulationError("failed"), MeasurementError("no fc"),
        PermissionError(), sample(), sample(170)
    ]) as sweep:
        asyncio.run(exercise())
        assert all(c.kwargs["timeout"] == 2 for c in sweep.call_args_list)
    assert len(list(tmp_path.glob("reports/*/report.md"))) == 2


def test_no_partial_report(tmp_path):
    from autoeng_agent.spice_reports import save_report

    figure = Mock()
    figure.savefig.side_effect = OSError("disk full")
    with pytest.raises(OSError):
        save_report(tmp_path, "test", "body", sample(), figure)
    assert not list((tmp_path / "reports").iterdir())


def test_temp_cleanup_after_timeout():
    files = []

    def timeout(path, **kwargs):
        assert path.is_file()
        files.append(path)
        raise SimulationTimeout("test")

    with patch("autoeng_agent.bode.run_ngspice", side_effect=timeout):
        with pytest.raises(SimulationTimeout):
            sweep_rc(1000, 1e-6)
    assert files and not files[0].parent.exists()


def check_sweep(result, sweep, cache):
    assert result["theoretical_hz"] == pytest.approx(sweep.theoretical_hz)
    assert result["ngspice_hz"] == pytest.approx(sweep.ngspice_hz, rel=1e-8)
    assert result["interpolated_hz"] == pytest.approx(sweep.interpolated_hz, rel=1e-8)
    assert result["points"] == len(sweep.frequency_hz)
    files = {k: Path(v) for k, v in result["files"].items()}
    folder = files["markdown"].parent
    assert folder.parent == (cache / "reports").resolve()
    assert {p.parent for p in files.values()} == {folder}
    assert {p.name for p in folder.iterdir()} == {"bode.png", "sweep.csv", "report.md"}
    assert files["png"].read_bytes().startswith(b"\x89PNG")
    assert "![波特图](bode.png)" in files["markdown"].read_text(encoding="utf8")
    data = np.loadtxt(files["csv"], delimiter=",", skiprows=1)
    np.testing.assert_allclose(data[:, 0], sweep.frequency_hz, rtol=1e-9)
    np.testing.assert_allclose(data[:, 1]+1j*data[:, 2], sweep.transfer, rtol=1e-7, atol=1e-10)


async def remote(cache, name, args):
    async with connect_mcp(parameters(cache), timeout=45) as client:
        return await client.dispatch({"name": "mcp_"+name, "arguments": json.dumps(args)})


@pytest.mark.skipif(not NGSPICE, reason="需要 AUTOENG_NGSPICE")
@pytest.mark.parametrize("r,c,start,stop", [(1000, 1e-6, 0.1, 1e5), (100, 1e-9, 1e-4, 1e9)])
def test_real_rc(tmp_path, r, c, start, stop, monkeypatch):
    # clean_settings 清空了开发机环境。显式把同一程序交给本地计算与 MCP 子进程。
    monkeypatch.setenv("AUTOENG_NGSPICE", NGSPICE)
    local = sweep_rc(r, c, start_hz=start, stop_hz=stop)
    result = asyncio.run(remote(tmp_path, RC, dict(resistance_ohm=r, capacitance_farad=c)))
    check_sweep(result, local, tmp_path)
    assert result["status"] == "passed"
    assert abs(result["deviation_percent"]) <= 0.1


@pytest.mark.skipif(not NGSPICE or not (CACHE/"day56/slom472.zip").is_file()
                    or not (CACHE/"lm358.rows.json").is_file(), reason="需要 ngspice、TI 模型和本地参数表")
def test_real_amp(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOENG_NGSPICE", NGSPICE)
    (tmp_path / "day56").mkdir()
    for rel in ("day56/slom472.zip", "lm358.rows.json"):
        shutil.copyfile(CACHE / rel, tmp_path / rel)
    local = measure()
    result = asyncio.run(remote(tmp_path, AMP, {}))
    check_sweep(result, local.sweep, tmp_path)
    assert result["status"] == "measured"
    assert result["theoretical_hz"] == 120000
    assert result["dc_gain"] == pytest.approx(local.dc_gain)
    assert result["offset_output_v"] == pytest.approx(local.outputs[-1])
    assert result["deviation_percent"] == pytest.approx(local.deviation_percent)


def test_cancelled_wait_does_not_release_worker_lock(tmp_path):
    started, release, finished = Event(), Event(), Event()

    def blocking_job(*args):
        started.set()
        try:
            release.wait(5)
            raise SimulationTimeout("test")
        finally:
            finished.set()

    async def exercise():
        server = create_server(tmp_path)
        task = asyncio.create_task(server.call_tool(RC, ARGS))
        try:
            assert await asyncio.to_thread(started.wait, 3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            with pytest.raises(ToolError, match="busy:"):
                await server.call_tool(RC, ARGS)
        finally:
            release.set()
            assert await asyncio.to_thread(finished.wait, 3)

    with patch("autoeng_agent.mcp_spice.run_rc", side_effect=blocking_job) as job:
        asyncio.run(exercise())
        job.assert_called_once()
