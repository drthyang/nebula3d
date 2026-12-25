# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""CI's test runs, shared out over processes and machines, and the check on them.

    python scripts/ci/shards.py run 3.12 [--machine 1/2] [-- pytest arguments]
        Runs this machine's share of the test files in one environment, four
        processes at a time. Each writes what it ran to test-report/.
    python scripts/ci/shards.py check <folder of reports>
        Fails unless every environment's every process reported once, from the
        Python its name says, none failed, and every test file ran exactly once
        in each environment. It counts files: not the tests inside one.
    python scripts/ci/shards.py refresh <run id> [<run id> ...]
        Rewrites test-times.json from finished CI runs (needs gh).
    python scripts/ci/shards.py list <folder of reports>
        The tests and their outcomes, one a line, to compare two runs with.

The files go to the processes by measured time (test-times.json), each file
whole, so a module's fixtures are made once. The times only place a file: one
without a time still runs, and one whose file is gone is not looked at. Every
machine works out the same plan from the same commit. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import tempfile
import threading
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TIMES = REPO / "scripts/ci/test-times.json"
ENV_ONLY = REPO / "scripts/wasm32/env-only.txt"
PINS = REPO / ".github/constraints/pyodide-0.27.7.txt"
REPORTS = REPO / "test-report"

#: The environments that run the Python tests, and the one that runs the console's.
CPYTHON = ("3.10", "3.11", "3.12", "3.13", "pins")
WASM = "wasm32"
FRONTEND = "frontend"
ENVIRONMENTS = (*CPYTHON, WASM, FRONTEND)
#: What has to have written an environment's reports ("runtime" in them).
RUNTIME = {env: f"CPython {env}" for env in CPYTHON} | {
    "pins": "CPython 3.12", WASM: "wasm32 3.12", FRONTEND: "Node"}

#: pytest processes at a time: the processors of GitHub's machine.
PROCESSES = 4
#: Seconds to plan with for a file nobody has timed.
UNKNOWN = 20.0

NAME = re.compile(r"^(?P<env>.+)-(?P<i>\d+)-of-(?P<n>\d+)\.json$")


def python_files() -> list[str]:
    """The test files pytest collects: its patterns, under pyproject's testpaths."""
    found = {p for pattern in ("test_*.py", "*_test.py") for p in (REPO / "tests").rglob(pattern)}
    return sorted(p.relative_to(REPO).as_posix() for p in found)


def _env_only() -> list[str]:
    lines = (line.strip() for line in ENV_ONLY.read_text().splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def env_only_modules() -> set[str]:
    """The modules left out whole on wasm32 (scripts/wasm32/env-only.txt)."""
    return {line for line in _env_only() if "::" not in line}


def env_only_tests() -> tuple[str, ...]:
    """The single tests left out there; pytest leaves out what starts with one."""
    return tuple(line for line in _env_only() if "::" in line)


def files_of(env: str) -> list[str]:
    """The test files that have to run in *env*."""
    if env == FRONTEND:
        web = (REPO / "web/src").rglob("*.test.ts")
        return sorted(p.relative_to(REPO).as_posix() for p in web)
    left_out = env_only_modules() if env == WASM else set()
    return [f for f in python_files() if f not in left_out]


def times_of(env: str) -> dict[str, float]:
    """The measured seconds of each file: wasm32's own, or CPython's."""
    if not TIMES.exists():
        return {}
    return json.loads(TIMES.read_text())["seconds"].get(WASM if env == WASM else "cpython", {})


def plan(files: Iterable[str], times: Mapping[str, float], count: int) -> list[list[str]]:
    """The files of each of *count* processes: the longest first, each to the least loaded."""
    shards: list[list[str]] = [[] for _ in range(count)]
    load = [0.0] * count
    for file in sorted(files, key=lambda f: (-times.get(f, UNKNOWN), f)):
        i = load.index(min(load))
        shards[i].append(file)
        load[i] += times.get(file, UNKNOWN)
    return [sorted(s) for s in shards]


# ------------------------------------------------------------------ run


def _command(env: str, files: Sequence[str], args: Sequence[str]) -> tuple[list[str], Path]:
    if env == WASM:
        node = ["node", "--experimental-wasm-jspi", "run_pytest.mjs", "../..", "--skip-env-only"]
        return [*node, "-p", "pytest_report", *args, *files], REPO / "scripts/wasm32"
    return [sys.executable, "-u", "-m", "pytest", "-p", "pytest_report", *args, *files], REPO


def run(env: str, machine: int, machines: int, args: Sequence[str]) -> int:
    count = machines * PROCESSES
    shards = plan(files_of(env), times_of(env), count)
    REPORTS.mkdir(exist_ok=True)
    lock = threading.Lock()
    codes: dict[int, int] = {}

    def one(i: int) -> None:
        report = REPORTS / f"{env}-{i}-of-{count}.json"
        report.unlink(missing_ok=True)
        command, folder = _command(env, shards[i - 1], args)
        extra = {"NEBULA_CI_REPORT": report.relative_to(REPO).as_posix() if env == WASM
                 else str(report)}
        if env != WASM:
            path = [str(REPO / "scripts/ci"), os.environ.get("PYTHONPATH", "")]
            extra["PYTHONPATH"] = os.pathsep.join(p for p in path if p)
            extra["COVERAGE_FILE"] = str(REPORTS / f"coverage.{env}.{i}")
            # Every process's numpy would start a BLAS thread for each processor, and
            # four of them wait on each other: a fifth of the machine's time. The
            # package's own threads (nebula3d.run_policy) are not these.
            extra["OPENBLAS_NUM_THREADS"] = "1"
        process = subprocess.Popen(command, cwd=folder, env={**os.environ, **extra}, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   encoding="utf-8", errors="replace")
        assert process.stdout is not None
        for line in process.stdout:
            with lock:
                print(f"[{i}] {line}", end="", flush=True)
        codes[i] = process.wait()

    mine = [i for i in range(1, count + 1) if (i - 1) // PROCESSES == machine - 1 and shards[i - 1]]
    threads = [threading.Thread(target=one, args=(i,)) for i in mine]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for i in mine:
        # A process that broke off, or a thread that never started one, has no code of 0.
        print(f"process {i} of {count}: {len(shards[i - 1])} files, exit code {codes.get(i)}")
    return 0 if mine and all(codes.get(i) == 0 for i in mine) else 1


# ------------------------------------------------------------------ check


def read_reports(folder: Path) -> dict[str, dict]:
    """The reports by their path in *folder*: two machines may have written the same name."""
    reports = {}
    for p in sorted(folder.rglob("*.json")):
        try:
            reports[p.relative_to(folder).as_posix()] = json.loads(p.read_text())
        except ValueError as e:
            sys.exit(f"::error::{p}: empty or cut off, not a report ({e})")
    return reports


def name_of(path: str) -> re.Match[str] | None:
    """The environment and the process a report's file name gives."""
    return NAME.match(path.rsplit("/", 1)[-1])


def pins() -> dict[str, str]:
    """The versions the "pins" environment is installed with."""
    lines = (line.strip() for line in PINS.read_text().splitlines())
    return dict(line.split("==") for line in lines if line and not line.startswith("#"))


def wrong_writer(env: str, report: Mapping) -> str | None:
    """What says that *report* was not written in *env*, or None."""
    runtime = report.get("runtime")
    if runtime != RUNTIME[env]:
        return f"written by {runtime}, not {RUNTIME[env]}"
    pinned = report.get("packages") == pins()
    if env == "pins" and not pinned:
        return f"written with {report.get('packages')}, not the pinned versions"
    if env == "3.12" and pinned:
        return "written with the pinned versions, so by the pins environment"
    return None


def problems_of(reports: Mapping[str, dict], expected: Mapping[str, Sequence[str]]) -> list[str]:
    """What is wrong with what ran, against the files *expected* in each environment."""
    problems: list[str] = []
    ran: dict[str, dict[str, list[int]]] = {env: {} for env in expected}
    seen: dict[str, dict[int, int]] = {env: {} for env in expected}  # process -> of how many
    for name, report in reports.items():
        m = name_of(name)
        if not m or m["env"] not in expected:
            problems.append(f"{name}: not a report of a known environment")
            continue
        env, i = m["env"], int(m["i"])
        if i in seen[env]:
            problems.append(f"{env}: process {i} reported more than once")
        seen[env][i] = int(m["n"])
        if wrong := wrong_writer(env, report):
            problems.append(f"{env}: process {i}'s report was {wrong}")
        if report["exit"] != 0:
            problems.append(f"{env}: process {i} ended with exit code {report['exit']}")
        bad = [t for t, r in report["tests"].items()
               if r["outcome"] not in ("passed", "skipped", "xfailed", "xpassed")]
        problems += [f"{env}: {t} {report['tests'][t]['outcome']}" for t in bad]
        problems += [f"{env}: {f} did not collect" for f in report["collection_errors"]]
        if env == WASM:
            listed = env_only_tests()
            left_out = [t for t in report["deselected"] if not t.startswith(listed)]
        else:
            left_out = report["deselected"]
        problems += [f"{env}: {t} was left out" for t in left_out]
        for file in sorted({t.split("::")[0] for t in report["tests"]}
                           | {f.split("::")[0] for f in report["skipped_files"]}):
            ran[env].setdefault(file, []).append(i)
    for env, files in expected.items():
        counts = set(seen[env].values())
        if not counts:
            problems.append(f"{env}: no report")
            continue
        if len(counts) > 1:
            problems.append(f"{env}: the reports disagree on the number of processes: "
                            f"{sorted(counts)}")
        problems += [f"{env}: process {i} of {max(counts)} did not report"
                     for i in range(1, max(counts) + 1) if i not in seen[env]]
        if not files:
            problems.append(f"{env}: no test file is expected")
        problems += [f"{env}: {f} ran nowhere" for f in files if f not in ran[env]]
        for file, where in ran[env].items():
            if len(where) > 1:
                problems.append(f"{env}: {file} ran {len(where)} times, in processes {where}")
            if file not in files:
                problems.append(f"{env}: {file} ran, but is not expected there")
    return problems


def check(folder: Path) -> int:
    reports = read_reports(folder)
    for env in ENVIRONMENTS:
        mine = [r for n, r in reports.items() if (m := name_of(n)) and m["env"] == env]
        outcomes = [t["outcome"] for r in mine for t in r["tests"].values()]
        said = ", ".join(f"{outcomes.count(o)} {o}" for o in sorted(set(outcomes)))
        print(f"{env}: {len(mine)} reports, {len(files_of(env))} test files, {said or 'no test'}")
    problems = problems_of(reports, {env: files_of(env) for env in ENVIRONMENTS})
    for p in problems:
        print(f"::error::{p}")
    if not problems:
        print("Every test file ran exactly once in each environment.")
    return 1 if problems else 0


# ------------------------------------------------------------------ list, refresh


def listing(folder: Path) -> list[str]:
    """``environment outcome test``, sorted: equal lists, equal tests."""
    lines = []
    for name, report in read_reports(folder).items():
        env = name_of(name)["env"]  # type: ignore[index]
        lines += [f"{env} {r['outcome']} {t}" for t, r in report["tests"].items()]
        lines += [f"{env} deselected {t}" for t in report["deselected"]]
        lines += [f"{env} skipped-whole {f}" for f in report["skipped_files"]]
    return sorted(lines)


def refresh(runs: Sequence[str]) -> int:
    seen: dict[str, dict[str, list[float]]] = {"cpython": {}, WASM: {}}
    for run_id in runs:
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["gh", "run", "download", run_id, "--pattern", "test-report-*",
                            "--dir", tmp], check=True, cwd=REPO)
            for name, report in read_reports(Path(tmp)).items():
                m = name_of(name)
                if not m or m["env"] == FRONTEND:
                    continue
                group = seen[WASM if m["env"] == WASM else "cpython"]
                for file, s in report["files"].items():
                    group.setdefault(file, []).append(s)
    seconds = {group: {f: round(statistics.median(v), 1) for f, v in sorted(files.items())
                       if (REPO / f).exists()}
               for group, files in seen.items()}
    TIMES.write_text(json.dumps({"runs": list(runs), "seconds": seconds}, indent=1) + "\n")
    return 0


def main(argv: Sequence[str]) -> int:
    argv, extra = (argv[:argv.index("--")], argv[argv.index("--") + 1:]) if "--" in argv else (
        argv, [])
    parser = argparse.ArgumentParser(description="CI's test runs, shared out and checked")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run")
    p.add_argument("environment", choices=(*CPYTHON, WASM))
    p.add_argument("--machine", default="1/1", help="this machine, of how many")
    for name in ("check", "list"):
        sub.add_parser(name).add_argument("folder", type=Path)
    sub.add_parser("refresh").add_argument("runs", nargs="+")
    a = parser.parse_args(argv)
    if a.command == "run":
        machine, machines = (int(x) for x in a.machine.split("/"))
        return run(a.environment, machine, machines, extra)
    if a.command == "check":
        return check(a.folder)
    if a.command == "list":
        print("\n".join(listing(a.folder)))
        return 0
    return refresh(a.runs)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
