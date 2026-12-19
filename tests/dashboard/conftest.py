"""Register custom markers used by dashboard tests."""

import pytest


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "perf: performance budget checks")
