"""kata_pytest_report: a small pytest plugin that writes exact test ids and results as JSON (L43).

It is loaded with ``PYTEST_ADDOPTS="-p kata_pytest_report"`` and reads two more variables:
``KATA_PYTEST_REPORT``, the report path, and ``KATA_PYTEST_SKIP``, a JSON list of node ids to
leave out. All three are removed from this process at once, so a test that starts pytest
itself is not affected. ``report_readers`` sets them and reads the report.

Ids are compared as whole ids. ``--deselect`` compares beginnings: ``test_add`` would also
remove ``test_add_more``.

Standard library and pytest only: nothing else of Kata is importable here.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.pop("PYTEST_ADDOPTS", None)
_report_path = os.environ.pop("KATA_PYTEST_REPORT", None)
_skip = set(json.loads(os.environ.pop("KATA_PYTEST_SKIP", None) or "[]"))

_WEIGHT = {"skipped": 0, "passed": 1, "failed": 2}
_tests: dict[str, str] = {}
_errors: set[str] = set()


@pytest.hookimpl(optionalhook=True)
def pytest_configure_node(node):
    """pytest-xdist: its workers no longer see the variables, so they get the list this way."""
    node.workerinput["kata_skip"] = sorted(_skip)


def pytest_collection_modifyitems(config, items):
    skip = _skip | set(getattr(config, "workerinput", {}).get("kata_skip", ()))
    left_out = [item for item in items if item.nodeid in skip]
    if left_out:
        items[:] = [item for item in items if item.nodeid not in skip]
        config.hook.pytest_deselected(items=left_out)


def pytest_collectreport(report):
    if report.failed:
        _errors.add(report.nodeid)


def pytest_runtest_logreport(report):
    # Setup and teardown also report "passed". Only the call itself says that a test passed.
    if report.outcome not in _WEIGHT or (report.outcome == "passed" and report.when != "call"):
        return
    before = _tests.get(report.nodeid, "skipped")
    _tests[report.nodeid] = max(before, report.outcome, key=_WEIGHT.__getitem__)


def pytest_sessionfinish():
    if _report_path is None:
        return
    statuses = list(_tests.values())
    report = {"tests": _tests, "errors": sorted(_errors), **{word: statuses.count(word) for word in _WEIGHT}}
    path = Path(_report_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
