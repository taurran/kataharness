"""Applies the machine-wide limits of ``kata_limits`` to every run of these tests."""
import kata_limits


def pytest_configure(config):
    kata_limits.apply()
