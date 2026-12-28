"""把开发机上的个人配置与离线测试隔离。"""

import os

import pytest


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch):
    for name in list(os.environ):
        if name.startswith("AUTOENG_"):
            monkeypatch.delenv(name)
