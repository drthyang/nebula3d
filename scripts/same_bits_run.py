#!/usr/bin/env python
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""Run the pipeline and the preflight records into a folder, for the same-bits gate.

Two such folders, written from the same input by the code before and after a
change, are compared with ``python -m nebula3d.validation same-bits`` (the
gate: docs/development.md, "Same-bits gate"). The package under test is the one
on ``PYTHONPATH``; this script and its settings are the same on both sides.

    # the public demo (simulated data), each run into its own sub-folder of DIR
    PYTHONPATH=src python scripts/same_bits_run.py --out DIR --demo-root SHARED

    # one volume of your own, with the console's settings in a JSON file
    PYTHONPATH=src python scripts/same_bits_run.py --out DIR --input RAW --settings FILE.json

With no ``--input`` the runs are:

- ``default``: the pipeline with the app's defaults;
- ``low-memory``: the same in low-memory mode (``NEBULA3D_LOW_MEMORY=1``, the
  browser build's code path, run natively);
- ``browser-float32``: low-memory mode in float32 storage precision, the
  precision the browser build computes in (``webbridge._apply_browser_precision``);
- ``second-settings``: the symmetry average, pooled rings, the ``profile``
  punch footprint and the ``model`` flatten with its Q² term;
- ``preflight``: the records the server computes before a run (UB check, Laue
  comparison, ring survey, Bragg sensing) and the shell floors of ``default``'s
  flattened output.

With ``--input`` they are ``run`` (the pipeline with the given settings) and
``preflight`` (the same records, with those settings; the shell floors of
``run``'s flattened output).

Both sides of a comparison must read the same raw file: a stage records the
bytes of its input, and two builds of the demo differ in their time stamps. So
the demo is built once, into ``--demo-root`` (by ``scripts/demo/synthetic_volume.py``),
and reused when it is already there; without ``--demo-root`` it is built
beside the runs, in ``DIR/input``.

Each run is a process of its own, as a job of the server is, so that a mode
set through the environment holds for that run alone. The seconds of each are
printed. ``DIR`` also gets the side record (``same_bits_side.json``): the
versions of the package and of Python, numpy, scipy and h5py this side ran
with. The comparison holds each stage file's version attribute to its own
side's version, and the rest of the record to the other side's.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from nebula3d.pipeline import PipelineParams

HERE = Path(__file__).resolve().parent

#: The settings of the ``second-settings`` run, as the console sends them. The
#: demo is cubic (rock salt, m-3m); it is averaged over mmm, a subgroup of its
#: class: the same code with 8 operations in place of 48, in a fifth of the time.
SECOND_SETTINGS: dict[str, Any] = {
    "symmetry_average_enabled": True,
    "symmetry_average_laue": "mmm",
    "edge_trim": 1,
    "rings_model": "pooled",
    "punch_footprint": "profile",
    "flatten_estimator": "model",
    "flatten_q2": True,
}


@dataclass(frozen=True)
class Leg:
    """One run: its sub-folder, what it does and the mode it runs in."""

    name: str
    kind: str  #: "pipeline" or "preflight"
    settings: dict[str, Any] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    floors_of: str | None = None  #: preflight: the pipeline run whose flattened output it reads
    #: The storage precision, set after the console's settings are read, as the
    #: browser sets it (precision is not one of the console's settings).
    precision: str | None = None


#: The demo's runs. A later mode (a thread count, say) is one more line here.
DEMO_LEGS: tuple[Leg, ...] = (
    Leg("default", "pipeline"),
    Leg("low-memory", "pipeline", env={"NEBULA3D_LOW_MEMORY": "1"}),
    Leg("browser-float32", "pipeline", env={"NEBULA3D_LOW_MEMORY": "1"}, precision="float32"),
    Leg("second-settings", "pipeline", settings=SECOND_SETTINGS),
    Leg("preflight", "preflight", floors_of="default"),
)


def input_legs(settings: dict[str, Any]) -> tuple[Leg, ...]:
    """The runs of a volume of one's own (``--input``)."""
    return (
        Leg("run", "pipeline", settings=settings),
        Leg("preflight", "preflight", settings=settings, floors_of="run"),
    )


class _Settings:
    """The console's settings as the server's ``build_params`` reads them: a
    field that is not set reads ``None``."""

    def __init__(self, values: dict[str, Any]) -> None:
        self.__dict__.update(values)

    def __getattr__(self, _name: str) -> None:
        return None


def build_params(settings: dict[str, Any]) -> PipelineParams:
    """The run's ``PipelineParams`` for the console's *settings* (the server's
    own translation, ``nebula3d.server.params.build_params``)."""
    from nebula3d.server.params import build_params as server_build_params

    try:  # a mistyped name would be dropped unseen; the schema needs pydantic
        from nebula3d.server.schemas import StageParamsIn
    except ImportError:
        pass
    else:
        unknown = sorted(set(settings) - set(StageParamsIn.model_fields))
        if unknown:
            raise SystemExit(f"unknown settings: {', '.join(unknown)}")
    request = SimpleNamespace(flatten_enabled=True, params=_Settings(settings))
    return server_build_params(request)  # type: ignore[arg-type]


def _head_same_bits() -> ModuleType:
    """This checkout's ``nebula3d.validation.same_bits``, loaded from its file:
    the records are then written the same way whatever package is on
    ``PYTHONPATH`` (the base of a pull request may not have the module)."""
    path = HERE.parent / "src" / "nebula3d" / "validation" / "same_bits.py"
    spec = importlib.util.spec_from_file_location("_same_bits_of_this_checkout", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def run_leg(leg: Leg, raw: Path, out: Path) -> None:
    """Run *leg* in this process, into ``out/<leg.name>``."""
    import nebula3d
    from nebula3d.pipeline import pipeline_paths, run_pipeline

    print(f"[{leg.name}] nebula3d from {Path(nebula3d.__file__).parent}", flush=True)
    params = build_params(leg.settings)
    if leg.precision is not None:
        params.precision = leg.precision  # type: ignore[assignment]
    target = out / leg.name
    if leg.kind == "pipeline":
        run_pipeline(raw, params, proc_dir=target)
        return
    flattened = before = None
    if leg.floors_of is not None:
        made = pipeline_paths(raw, proc_dir=out / leg.floors_of)
        if made.flattened.exists():
            flattened = made.flattened
            before = made.backfilled if made.backfilled.exists() else None
    _head_same_bits().write_preflight_records(
        raw, target, params, flattened=flattened, before_flatten=before)


def side_record() -> dict[str, str]:
    """The versions this side runs with (the package on ``PYTHONPATH``)."""
    import h5py
    import numpy
    import scipy

    import nebula3d

    return {"nebula3d_version": nebula3d.__version__, "python": platform.python_version(),
            "numpy": numpy.__version__, "scipy": scipy.__version__,
            "h5py": h5py.__version__, "hdf5": h5py.version.hdf5_version}


def build_demo(root: Path, n: int) -> Path:
    """The demo's raw volume (``n``³) under *root*, built unless it is there."""
    raw = root / "raw" / f"synthetic_rocksalt_{n}x{n}x{n}.nxs"
    if raw.exists():
        print(f"demo: reusing {raw}", flush=True)
        return raw
    t0 = time.perf_counter()
    subprocess.run(
        [sys.executable, str(HERE / "demo" / "synthetic_volume.py"), str(root), str(n), str(n)],
        check=True, stdout=subprocess.DEVNULL)
    print(f"demo: built {raw} in {time.perf_counter() - t0:.1f} s", flush=True)
    return raw


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, type=Path, help="the folder the runs are written into")
    ap.add_argument("--input", type=Path, help="a raw volume of your own (default: the demo)")
    ap.add_argument("--settings", type=Path,
                    help="with --input: the console's settings, a JSON object (default: none set)")
    ap.add_argument("--demo-root", type=Path,
                    help="where the demo's raw volume is built, or found (default: OUT/input)")
    ap.add_argument("--n", type=int, default=161, help="the demo's grid points per axis (161)")
    ap.add_argument("--legs", help="only these runs, comma-separated (default: all)")
    ap.add_argument("--leg", help=argparse.SUPPRESS)  # one run, in this process
    ap.add_argument("--raw", type=Path, help=argparse.SUPPRESS)  # with --leg: the input
    args = ap.parse_args(argv)

    if args.settings is not None and args.input is None:
        ap.error("--settings goes with --input")
    settings: dict[str, Any] = {}
    if args.settings is not None:
        settings = json.loads(args.settings.read_text())
        if not isinstance(settings, dict):
            ap.error(f"{args.settings} must hold a JSON object")
    legs = DEMO_LEGS if args.input is None else input_legs(settings)

    if args.leg is not None:  # the child process of one run
        run_leg(next(leg for leg in legs if leg.name == args.leg), args.raw, args.out)
        return 0

    if args.legs:
        asked = [name.strip() for name in args.legs.split(",") if name.strip()]
        unknown = [name for name in asked if name not in {leg.name for leg in legs}]
        if unknown:
            ap.error(f"unknown runs {unknown}; choose from {[leg.name for leg in legs]}")
        legs = tuple(leg for leg in legs if leg.name in asked)

    out: Path = args.out.resolve()
    for leg in legs:
        target = out / leg.name
        if target.exists() and any(target.iterdir()):
            raise SystemExit(f"{target} is not empty: give --out a new folder")
    out.mkdir(parents=True, exist_ok=True)
    (out / _head_same_bits().SIDE_RECORD).write_text(
        json.dumps(side_record(), indent=1, sort_keys=True) + "\n")
    if args.input is not None:
        raw = args.input.resolve()
        if not raw.is_file():
            raise SystemExit(f"{raw} is not a file")
    else:
        raw = build_demo((args.demo_root or out / "input").resolve(), args.n)

    t_all = time.perf_counter()
    for leg in legs:
        command = [sys.executable, str(Path(__file__).resolve()), "--out", str(out),
                   "--leg", leg.name, "--raw", str(raw)]
        if args.input is not None:
            command += ["--input", str(raw)]
        if args.settings is not None:
            command += ["--settings", str(args.settings.resolve())]
        t0 = time.perf_counter()
        done = subprocess.run(command, env={**os.environ, **leg.env})
        if done.returncode != 0:
            print(f"[{leg.name}] FAILED (exit code {done.returncode})", file=sys.stderr)
            return 1
        print(f"[{leg.name}] {time.perf_counter() - t0:.1f} s", flush=True)
    print(f"same-bits runs: {len(legs)} in {time.perf_counter() - t_all:.1f} s -> {out}",
          flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
