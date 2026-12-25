# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""A pytest plugin for CI: what one pytest process ran, written as JSON.

``python -m pytest -p pytest_report`` with this folder on ``PYTHONPATH`` and
``NEBULA_CI_REPORT`` naming the file. Without the variable it does nothing.

The report holds the Python that wrote it, the exit code, each test's outcome
and seconds, each file's seconds, the tests deselected and the modules skipped
whole. It holds no message, value or reason, and a case of the held-out test
split, which runs under a masked name (tests/conftest.py), has no time of its own.
"""

import json
import os
import sys
from collections import defaultdict
from importlib import metadata
from pathlib import Path

import pytest

#: The masked name tests/conftest.py gives a held-out case.
MASKED = "test-split-case"
#: The packages whose versions tell the Pyodide-pinned environment from plain 3.12.
PINNED = ("numpy", "scipy", "h5py", "matplotlib")


def runtime() -> str:
    """The Python that runs this, as shards.py names it: "CPython 3.12"."""
    where = "wasm32" if sys.platform == "emscripten" else "CPython"
    return f"{where} {sys.version_info[0]}.{sys.version_info[1]}"


class Report:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.outcome: dict[str, str] = {}
        self.seconds: dict[str, float] = defaultdict(float)
        self.deselected: list[str] = []
        self.skipped_files: list[str] = []
        self.collection_errors: list[str] = []

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if report.failed:
            self.collection_errors.append(report.nodeid)
        elif report.skipped:
            self.skipped_files.append(report.nodeid)

    def pytest_deselected(self, items: list[pytest.Item]) -> None:
        self.deselected += [i.nodeid for i in items]

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self.seconds[report.nodeid] += report.duration
        if report.failed:
            self.outcome[report.nodeid] = "failed" if report.when == "call" else "error"
        elif report.skipped:
            self.outcome[report.nodeid] = "xfailed" if hasattr(report, "wasxfail") else "skipped"
        elif report.when == "call":
            self.outcome[report.nodeid] = "xpassed" if hasattr(report, "wasxfail") else "passed"

    def pytest_sessionfinish(self, exitstatus: int) -> None:
        files: dict[str, float] = defaultdict(float)
        for test, s in self.seconds.items():
            files[test.split("::")[0]] += s
        tests = {
            test: {"outcome": self.outcome.get(test, "unknown")}
            | ({} if MASKED in test else {"seconds": round(self.seconds[test], 2)})
            for test in sorted(self.seconds)
        }
        report = {
            "runtime": runtime(),
            "packages": {p: metadata.version(p) for p in PINNED},
            "exit": int(exitstatus),
            "files": {f: round(s, 1) for f, s in sorted(files.items())},
            "tests": tests,
            "deselected": sorted(self.deselected),
            "skipped_files": sorted(self.skipped_files),
            "collection_errors": sorted(self.collection_errors),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(report, indent=1) + "\n")


def pytest_configure(config: pytest.Config) -> None:
    path = os.environ.get("NEBULA_CI_REPORT")
    if path:
        # An absolute path: a test may change the working folder.
        config.pluginmanager.register(Report(Path(path).absolute()), "nebula-ci-report")
