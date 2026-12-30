import os
import subprocess
from unittest.mock import patch
from zipfile import ZipFile

import pytest

from autoeng_agent.spice import MeasurementError, run_batch
from examples.spice.lm358b_op import ARCHIVE, MEMBER, check_op, read_model, run_follower


def block(bias):
    return f"""No. of Data Rows : 1
v(vcc) = 2.5
v(vee) = -2.5
v(inp) = {bias}
v(out) = {bias + 0.00027}
v(out,inp) = 0.00027
i(vpos) = -3.0e-4
i(vneg) = 3.0e-4
i(vin) = 1e-8
"""


OUTPUT = "".join(block(v) for v in (0, -0.1, 0.1))


def test_pspice_opt_in(tmp_path):
    path = tmp_path / "follower.cir"
    path.write_text("test\n.end\n", encoding="ascii")
    with patch("autoeng_agent.spice.shutil.which", return_value="ngspice"), patch(
        "autoeng_agent.spice.subprocess.run", return_value=subprocess.CompletedProcess([], 0)
    ) as run:
        run_batch(path, pspice=True)
    assert run.call_args.args[0][1:5] == ["-n", "-D", "ngbehavior=ps", "-b"]


def test_valid_follower():
    assert len(check_op(OUTPUT, "Note: Dynamic gmin stepping completed")) == 3


@pytest.mark.parametrize("stdout,stderr", [
    (OUTPUT, "Warning: source stepping failed"),
    (OUTPUT.replace("v(vee) = -2.5", "v(vee) = 0"), ""),
    (OUTPUT.replace("v(out) = 0.00027", "v(out) = 6.578051"), ""),
    (OUTPUT.replace("i(vin) = 1e-8", "i(vin) = nan"), ""),
    (OUTPUT.replace("i(vpos) = -3.0e-4", "i(vpos) = 0"), ""),
    (OUTPUT.replace("v(inp) = 0.1", "v(inp) = 1"), ""),
    (block(0), ""),
])
def test_invalid_op(stdout, stderr):
    with pytest.raises(MeasurementError):
        check_op(stdout, stderr)


def test_model_change_requires_review(tmp_path):
    archive = tmp_path / "other.zip"
    with ZipFile(archive, "w") as package:
        package.writestr(MEMBER, b"not the reviewed model")
    with pytest.raises(ValueError, match="版本"):
        read_model(archive)


NGSPICE = os.getenv("AUTOENG_NGSPICE")


@pytest.mark.skipif(not NGSPICE or not ARCHIVE.is_file(), reason="需要本地 TI 模型和 ngspice")
def test_real_lm358b():
    zero, low, high = run_follower(executable=NGSPICE)
    assert zero["v(out)"] == pytest.approx(0.000269, abs=5e-6)
    assert (high["v(out)"] - low["v(out)"]) / 0.2 == pytest.approx(1, abs=1e-3)
