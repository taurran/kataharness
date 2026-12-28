"""Keeps every run of these tests within the load limits of ``kata_limits``."""
import kata_limits
import pytest

_limits = None


def pytest_configure(config):
    global _limits
    _limits = _limits or kata_limits.apply()


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    if _limits:
        _limits.before_test(item.nodeid)
