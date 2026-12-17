"""仅在使用本套件的 pytest.ini 时初始化业务报告。"""
from pathlib import Path

import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    if config.rootpath == Path(__file__).resolve().parent:
        from bedband.report.pytest_plugin import configure
        configure(config)
