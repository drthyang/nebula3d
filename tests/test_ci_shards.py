# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""How CI shares out the test files, and its check that each ran exactly once
(scripts/ci/shards.py)."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]


def _script(name: str):
    spec = importlib.util.spec_from_file_location(f"ci_{name}", REPO / f"scripts/ci/{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


shards = _script("shards")

FILES = ["tests/test_a.py", "tests/test_b.py", "tests/test_c.py"]


def _report(*files: str, exit: int = 0, outcome: str = "passed", **over) -> dict:
    tests = {f"{f}::test_it": {"outcome": outcome, "seconds": 1.0} for f in files}
    return {"runtime": "CPython 3.12", "packages": {"numpy": "2.3.5"}, "exit": exit,
            "files": dict.fromkeys(files, 1.0), "tests": tests, "deselected": [],
            "skipped_files": [], "collection_errors": []} | over


def _good() -> dict[str, dict]:
    return {"3.12-1-of-2.json": _report(*FILES[:2]), "3.12-2-of-2.json": _report(FILES[2])}


def _problems(reports: dict[str, dict]) -> list[str]:
    return shards.problems_of(reports, {"3.12": FILES})


def test_every_file_goes_to_one_process_timed_or_not():
    times = {f: 5.0 for f in shards.python_files()[::2]} | {"tests/test_gone.py": 500.0}
    for count in (1, 4, 8):
        parts = shards.plan(shards.python_files(), times, count)
        assert len(parts) == count
        assert sorted(f for part in parts for f in part) == shards.python_files()


def test_the_longest_files_are_spread():
    times = {"a": 9.0, "b": 8.0, "c": 2.0, "d": 1.0}
    assert shards.plan("dcba", times, 2) == [["a", "d"], ["b", "c"]]


def test_this_file_is_among_the_test_files_and_wasm32_leaves_out_only_its_list():
    files = shards.python_files()
    assert "tests/test_ci_shards.py" in files
    left_out = set(files) - set(shards.files_of("wasm32"))
    assert left_out == shards.env_only_modules() and left_out


def test_a_complete_run_has_no_problem():
    assert _problems(_good()) == []
    # A module skipped whole has no test, and was not forgotten.
    skipped = _report(skipped_files=[FILES[2]])
    assert _problems(_good() | {"3.12-2-of-2.json": skipped}) == []


@pytest.mark.parametrize(("change", "said"), [
    ({"3.12-2-of-2.json": _report("tests/test_b.py")}, "test_c.py ran nowhere"),
    ({"3.12-2-of-2.json": _report("tests/test_b.py", FILES[2])}, "test_b.py ran 2 times"),
    ({"3.12-2-of-2.json": None}, "process 2 of 2 did not report"),
    ({"3.12-1-of-2.json": None, "3.12-2-of-2.json": None}, "3.12: no report"),
    ({"3.12-2-of-3.json": _report(FILES[2])}, "disagree on the number"),
    ({"3.12-2-of-2.json": _report(FILES[2], exit=1)}, "process 2 ended with exit code 1"),
    ({"3.12-2-of-2.json": _report(FILES[2], outcome="failed")}, "test_c.py::test_it failed"),
    ({"3.12-2-of-2.json": _report(FILES[2], collection_errors=["x"])}, "x did not collect"),
    ({"3.12-2-of-2.json": _report(FILES[2], deselected=["x::y"])}, "x::y was left out"),
    ({"3.12-2-of-2.json": _report(FILES[2], "tests/test_d.py")}, "test_d.py ran, but"),
    ({"3.14-1-of-1.json": _report(*FILES)}, "not a report of a known environment"),
    ({"3.12-2-of-2.json": _report(FILES[2], runtime="CPython 3.11")}, "by CPython 3.11, not"),
    ({"3.12-2-of-2.json": _report(FILES[2], runtime="wasm32 3.12")}, "by wasm32 3.12, not"),
    ({"3.12-2-of-2.json": _report(FILES[2], runtime=None)}, "by None, not CPython 3.12"),
    ({"3.12-2-of-2.json": _report(FILES[2], packages=shards.pins())}, "by the pins environment"),
])
def test_what_is_missing_or_wrong_is_named(change, said):
    reports = {n: r for n, r in (_good() | change).items() if r is not None}
    assert any(said in p for p in _problems(reports)), _problems(reports)


def test_the_pins_are_told_from_plain_3_12():
    reports = {"pins-1-of-1.json": _report(*FILES, packages=shards.pins())}
    assert shards.problems_of(reports, {"pins": FILES}) == []
    reports = {"pins-1-of-1.json": _report(*FILES)}
    assert any("not the pinned versions" in p for p in shards.problems_of(reports, {"pins": FILES}))


def test_two_machines_with_the_same_share_are_seen(tmp_path):
    for machine, name in (("0", "3.12-1-of-2"), ("1", "3.12-1-of-2"), ("2", "3.12-2-of-2")):
        (tmp_path / machine).mkdir()
        files = FILES[2:] if name.endswith("2-of-2") else FILES[:2]
        (tmp_path / machine / f"{name}.json").write_text(json.dumps(_report(*files)))
    problems = _problems(shards.read_reports(tmp_path))
    assert "3.12: process 1 reported more than once" in problems
    # Without the second machine's copy nothing is wrong.
    (tmp_path / "1/3.12-1-of-2.json").unlink()
    assert _problems(shards.read_reports(tmp_path)) == []


@pytest.mark.parametrize("text", ["", '{"exit": 0, "tests": {'])
def test_an_empty_or_cut_off_report_is_named(tmp_path, text):
    (tmp_path / "3.12-1-of-2.json").write_text(text)
    with pytest.raises(SystemExit, match=r"3\.12-1-of-2\.json: empty or cut off"):
        shards.read_reports(tmp_path)


def test_a_report_says_which_python_wrote_it():
    report = _script("pytest_report")
    assert re.fullmatch(r"(CPython|wasm32) 3\.\d+", report.runtime())
    assert set(report.PINNED) == set(shards.pins())


def _not_waited_for(workflow: str) -> set[str]:
    """The jobs of ci.yml that its last job, "CI passed", does not need."""
    text = workflow.split("\njobs:\n")[1]
    jobs = re.split(r"^  (?=[^\s#])", text, flags=re.M)[1:]
    names = {job.split(":")[0].strip("\"'") for job in jobs}
    last = [job for job in jobs if "\n    name: CI passed\n" in job]
    assert len(last) == 1
    needs = re.search(r"^    needs: \[(.*)\]$", last[0], re.M)[1].split(", ")
    assert set(needs) <= names
    return names - set(needs) - {last[0].split(":")[0]}


def test_the_last_job_waits_for_every_other_job():
    workflow = (REPO / ".github/workflows/ci.yml").read_text()
    assert _not_waited_for(workflow) == set()
    # A job added and forgotten, before or after the last one.
    job = "  extra:\n    runs-on: ubuntu-latest\n"
    assert _not_waited_for(workflow.replace("\njobs:\n", f"\njobs:\n{job}")) == {"extra"}
    assert _not_waited_for(f"{workflow.rstrip()}\n{job}") == {"extra"}
