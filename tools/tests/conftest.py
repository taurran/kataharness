"""Keeps every run of these tests within the load limits of ``kata_limits`` and away from the user's own installed Kata."""
from pathlib import Path

import kata_limits
import pytest

import kata_install

_limits = None


def pytest_configure(config):
    global _limits
    _limits = _limits or kata_limits.apply()


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    if _limits:
        _limits.before_test(item.nodeid)


@pytest.fixture(autouse=True)
def _own_install_root(monkeypatch, tmp_path_factory):
    """Without ``--install-root`` the installer uses the home folder. A test that forgets it must not reach the real one (AM-106)."""
    real, home = kata_install._install_root, Path.home().resolve()
    folder = []

    def install_root(raw):
        found = real(raw)
        if raw is not None or found != home / ".kata-install":
            return found
        folder[:] = folder or [tmp_path_factory.mktemp("install-root")]
        return folder[0]

    monkeypatch.setattr(kata_install, "_install_root", install_root)
