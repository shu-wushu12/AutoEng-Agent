"""把开发机上的个人配置与离线测试隔离。"""

import os

import pytest


NGSPICE = os.getenv("AUTOENG_NGSPICE")


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    for name in list(os.environ):
        if name.startswith("AUTOENG_"):
            monkeypatch.delenv(name)


@pytest.fixture
def configured_ngspice(clean_settings, monkeypatch):
    """仅在显式请求实机测试时恢复采集阶段读取的仿真程序路径。"""
    if not NGSPICE:
        pytest.skip("需要 AUTOENG_NGSPICE")
    monkeypatch.setenv("AUTOENG_NGSPICE", NGSPICE)
