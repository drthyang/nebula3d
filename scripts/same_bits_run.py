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
  precision the browser build computes in (``RunPolicy.browser()``, applied by
  ``webbridge._browser_settings``);
- ``second-settings``: the symmetry average, pooled rings, the ``profile``
  punch footprint and the ``model`` flatten with its Q² term (the stages after
  the average share over its orbits, which the defaults do not);
- ``second-settings-lowmem``: the same in low-memory mode, where the sharing
  runs in lean memory (``orbit_mean`` in place, one thread);
- ``preflight``: the records the server computes before a run (UB check, Laue
  comparison, ring survey, Bragg sensing) and the shell floors of ``default``'s
  flattened output.

With ``--input`` they are ``run`` (the pipeline with the given settings) and
``preflight`` (the same records, with those settings; the shell floors of
``run``'s flattened output).

With ``--oblique`` the one run is ``hexagonal``: the pipeline with the app's
defaults on a synthetic volume of a hexagonal cell (:data:`OBLIQUE_CELL`),
whose reciprocal axes a* and b* meet at 60°. The demo's cell is cubic, so code
that treats the axes as orthogonal (the own-width punch before pull request
241, THY-113) moves nothing there; on this volume it moves the punch and every
stage after it, and the gate then asks for the punch's calculation number to
be raised (THY-121). Its raw volume is built once beside the demo's
(:func:`build_oblique`) and read by both sides.

Both sides of a comparison must read the same raw file: a stage records the
bytes of its input, and two builds of the demo differ in their time stamps. So
the demo is built once, into ``--demo-root`` (by ``scripts/demo/synthetic_volume.py``),
and reused when it is already there; without ``--demo-root`` it is built
beside the runs, in ``DIR/input``. With ``--own-demo`` each side also builds
the demo with its own package, into ``DIR/demo-input``, which is compared
like any output (its time stamps are clock fields): a change to the demo
itself is then seen, while the runs still read the one shared build.

Each run is a process of its own, as a job of the server is, so that a mode
set through the environment holds for that run alone. The seconds of each are
printed. ``DIR`` also gets the side record (``same_bits_side.json``): the
versions of the package and of Python, numpy, scipy and h5py this side ran
with. The comparison holds each stage file's version attribute to its own
side's version, and the rest of the record to the other side's.

A run that wrote nothing must not pass the gate. So a pipeline run that
wrote no ``.h5`` file fails, as does a preflight run whose shell floors have
no flattened output to read; every ``.h5`` a pipeline run wrote must record
the run's precision (float32 for ``browser-float32``, float64 otherwise); and
each run states the files it writes (``Leg.files``), which

    PYTHONPATH=src python scripts/same_bits_run.py --out DIR ... --check-outputs

checks after the runs, with the same arguments: a file missing or one not
stated exits with code 2. The gate (``scripts/same_bits_gate.sh``) runs it
on each side.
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


#: The files of the preflight records.
PREFLIGHT_FILES: tuple[str, ...] = (
    "ub_check.json", "laue_compare.json", "ring_survey.json", "bragg_sense.json",
    "shell_floors.json")


def _head_module(name: str, path: Path) -> ModuleType:
    """A module of this checkout, loaded from its file as *name*: the same
    whatever package is on ``PYTHONPATH`` (the base of a pull request may not
    have it)."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _head_stages() -> ModuleType:
    """This checkout's stage table, ``nebula3d.stages`` (standard library only)."""
    return _head_module("_stages_of_this_checkout",
                        HERE.parent / "src" / "nebula3d" / "stages.py")


def pipeline_files(settings: dict[str, Any]) -> tuple[str, ...]:
    """The files a pipeline run with the console's *settings* writes
    (``{stem}``: the raw file's name without its suffix), as the stage table
    says: each stage it switches on, with the side files its settings leave
    (the ring diagnostics by ring model), the ΔPDF and its check with its
    figure."""
    table = _head_stages()

    def on(name: str, default: bool) -> bool:
        value = settings.get(name)
        return default if value is None else bool(value)

    # The settings as the runner's PipelineParams holds them: a switch the
    # console leaves out is on, the optional symmetry average's off; the
    # runner's flatten is on, and its check runs and draws its figure.
    params = SimpleNamespace(
        **{s.switch: on(s.switch, not s.optional)
           for s in table.STAGE_TABLE if s.switch is not None},
        rings=SimpleNamespace(ring_model=str(settings.get("rings_model") or "pooled")))
    params.flatten_enabled = params.pdf_check_enabled = params.pdf_check_figure = True
    names = table.file_names("{stem}")
    return tuple(names[field] for field in table.written(params))


@dataclass(frozen=True)
class Leg:
    """One run: its sub-folder, what it does, the mode it runs in, and the
    files it writes into its sub-folder (``{stem}``: the raw file's name
    without its suffix)."""

    name: str
    kind: str  #: "pipeline" or "preflight"
    files: tuple[str, ...]
    settings: dict[str, Any] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    floors_of: str | None = None  #: preflight: the pipeline run whose flattened output it reads
    #: The storage precision, set after the console's settings are read, as the
    #: browser sets it (precision is not one of the console's settings).
    precision: str | None = None


#: The demo's runs. A later mode (a thread count, say) is one more line here.
DEMO_LEGS: tuple[Leg, ...] = (
    Leg("default", "pipeline", pipeline_files({})),
    Leg("low-memory", "pipeline", pipeline_files({}), env={"NEBULA3D_LOW_MEMORY": "1"}),
    Leg("browser-float32", "pipeline", pipeline_files({}), env={"NEBULA3D_LOW_MEMORY": "1"},
        precision="float32"),
    Leg("second-settings", "pipeline", pipeline_files(SECOND_SETTINGS), settings=SECOND_SETTINGS),
    Leg("second-settings-lowmem", "pipeline", pipeline_files(SECOND_SETTINGS),
        settings=SECOND_SETTINGS, env={"NEBULA3D_LOW_MEMORY": "1"}),
    Leg("preflight", "preflight", PREFLIGHT_FILES, floors_of="default"),
)


#: The oblique run (``--oblique``): the defaults, on a hexagonal cell.
OBLIQUE_LEGS: tuple[Leg, ...] = (
    Leg("hexagonal", "pipeline", pipeline_files({})),
)

#: The oblique run's cell (a, b, c in Å; α, β, γ in degrees): a* and b* at 60°.
OBLIQUE_CELL: tuple[float, ...] = (4.5, 4.5, 6.0, 90.0, 90.0, 120.0)
#: Its grid points per axis, over ±2 r.l.u.
OBLIQUE_N = 81


def input_legs(settings: dict[str, Any]) -> tuple[Leg, ...]:
    """The runs of a volume of one's own (``--input``)."""
    return (
        Leg("run", "pipeline", pipeline_files(settings), settings=settings),
        Leg("preflight", "preflight", PREFLIGHT_FILES, settings=settings, floors_of="run"),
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
    return _head_module("_same_bits_of_this_checkout",
                        HERE.parent / "src" / "nebula3d" / "validation" / "same_bits.py")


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
        check_precision(leg, target)
        return
    flattened = before = None
    if leg.floors_of is not None:
        made = pipeline_paths(raw, proc_dir=out / leg.floors_of)
        if not made.flattened.is_file():
            raise SystemExit(f"[{leg.name}] the shell floors read {made.flattened}, "
                             f"which run {leg.floors_of!r} did not write")
        flattened = made.flattened
        before = made.backfilled if made.backfilled.exists() else None
    _head_same_bits().write_preflight_records(
        raw, target, params, flattened=flattened, before_flatten=before)


def check_precision(leg: Leg, target: Path) -> None:
    """A pipeline run wrote ``.h5`` files, each recording the run's precision
    (``/MDHistoWorkspace/nebula3d@dtype``): a run that drops its precision
    would else pass under its name."""
    import h5py

    written = sorted(target.glob("*.h5"))
    if not written:
        raise SystemExit(f"[{leg.name}] wrote no .h5 file into {target}")
    want = leg.precision or "float64"
    for path in written:
        with h5py.File(path, "r") as fh:
            group = fh.get("MDHistoWorkspace/nebula3d")
            got = None if group is None else group.attrs.get("dtype")
        got = got.decode() if isinstance(got, bytes) else got
        if got != want:
            raise SystemExit(f"[{leg.name}] {path.name} records precision {got!r}, not {want!r}")


#: Where ``--own-demo`` builds the side's own demo, in the runs' folder.
OWN_DEMO = "demo-input"


def expected_files(legs: tuple[Leg, ...], stem: str, *, shared_input: str | None,
                   own_demo: str | None = None) -> set[str]:
    """Every file a run of *legs* leaves in its folder: the side record, each
    leg's :attr:`Leg.files` in its sub-folder, the demo's raw volume when it
    was built there (*shared_input*, relative), and the side's own build of
    the demo (*own_demo*, relative)."""
    found = {_head_same_bits().SIDE_RECORD}
    for leg in legs:
        found |= {f"{leg.name}/{pattern.format(stem=stem)}" for pattern in leg.files}
    found |= {name for name in (shared_input, own_demo) if name is not None}
    return found


def check_outputs(out: Path, expected: set[str]) -> list[str]:
    """What in *out* is not as *expected*: one line per file missing or not
    stated (a dangling link counts as a file)."""
    if not out.is_dir():
        return [f"{out} is not a folder"]
    present = {p.relative_to(out).as_posix() for p in out.rglob("*") if not p.is_dir()}
    return ([f"missing: {name}" for name in sorted(expected - present)]
            + [f"not stated: {name}" for name in sorted(present - expected)])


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


def oblique_name(n: int = OBLIQUE_N) -> str:
    return f"synthetic_hexagonal_{n}x{n}x{n}.nxs"


def build_oblique(root: Path, n: int = OBLIQUE_N) -> Path:
    """The oblique run's raw volume under *root*, built unless it is there:
    Bragg peaks round in Q (σ_Q = 0.08 Å⁻¹, 1000 over a level of 10) at every
    node of ±2 r.l.u. on :data:`OBLIQUE_CELL`, a weak diffuse modulation, and
    unit noise (a fixed seed)."""
    raw = root / "raw" / oblique_name(n)
    if raw.exists():
        print(f"oblique: reusing {raw}", flush=True)
        return raw
    import numpy as np

    import nebula3d
    from nebula3d.core import HKLVolume
    from nebula3d.utils import ub_from_lattice

    t0 = time.perf_counter()
    ub = ub_from_lattice(*OBLIQUE_CELL)
    ax = np.linspace(-2.0, 2.0, n)
    h, k, l = np.meshgrid(ax, ax, ax, indexing="ij")
    # |ΔQ| from the nearest node: UB times the offset from it (Å⁻¹)
    off = np.stack([h - np.round(h), k - np.round(k), l - np.round(l)], axis=-1) @ ub.T
    d2 = (off * off).sum(axis=-1)
    del off
    data = (10.0 + 1000.0 * np.exp(-0.5 * d2 / 0.08**2)
            + 0.5 * np.cos(np.pi * h) * np.cos(np.pi * k) * np.cos(np.pi * l))
    data += np.random.default_rng(1).normal(size=data.shape)
    raw.parent.mkdir(parents=True, exist_ok=True)
    nebula3d.save(HKLVolume.from_arrays(data, (-2.0, 2.0), (-2.0, 2.0), (-2.0, 2.0),
                                        sigma=np.ones(data.shape), ub_matrix=ub),
                  raw, compression=None)
    print(f"oblique: built {raw} in {time.perf_counter() - t0:.1f} s", flush=True)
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
    ap.add_argument("--oblique", action="store_true",
                    help="the oblique run instead of the demo's: the defaults on a hexagonal "
                         "cell, its raw volume built once into --demo-root")
    ap.add_argument("--own-demo", action="store_true",
                    help="also build the demo with this side's package, into DIR/demo-input, "
                         "to be compared")
    ap.add_argument("--check-outputs", action="store_true",
                    help="run nothing: check that DIR holds the files the runs state "
                         "(exit code 2 if not)")
    ap.add_argument("--leg", help=argparse.SUPPRESS)  # one run, in this process
    ap.add_argument("--raw", type=Path, help=argparse.SUPPRESS)  # with --leg: the input
    args = ap.parse_args(argv)

    if args.settings is not None and args.input is None:
        ap.error("--settings goes with --input")
    if args.own_demo and args.input is not None:
        ap.error("--own-demo goes with the demo, not with --input")
    if args.oblique and (args.input is not None or args.own_demo):
        ap.error("--oblique goes alone: not with --input or --own-demo")
    settings: dict[str, Any] = {}
    if args.settings is not None:
        settings = json.loads(args.settings.read_text())
        if not isinstance(settings, dict):
            ap.error(f"{args.settings} must hold a JSON object")
    legs = (OBLIQUE_LEGS if args.oblique
            else DEMO_LEGS if args.input is None else input_legs(settings))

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
    demo_name = (oblique_name() if args.oblique
                 else f"synthetic_rocksalt_{args.n}x{args.n}x{args.n}.nxs")
    if args.check_outputs:
        # As a run names its outputs: after the input path is resolved.
        stem = (args.input.resolve().stem if args.input is not None
                else Path(demo_name).stem)
        shared = (f"input/raw/{demo_name}"
                  if args.input is None and args.demo_root is None else None)
        own = f"{OWN_DEMO}/raw/{demo_name}" if args.own_demo else None
        problems = check_outputs(out, expected_files(legs, stem, shared_input=shared,
                                                     own_demo=own))
        for line in problems:
            print(f"[check-outputs] {line}", file=sys.stderr)
        if problems:
            print(f"[check-outputs] {out}: not as the runs state ({len(problems)} files)",
                  file=sys.stderr)
            return 2
        print(f"[check-outputs] {out}: the files the runs state, no others", flush=True)
        return 0
    targets = [out / leg.name for leg in legs] + ([out / OWN_DEMO] if args.own_demo else [])
    for target in targets:
        if target.exists() and any(target.iterdir()):
            raise SystemExit(f"{target} is not empty: give --out a new folder")
    out.mkdir(parents=True, exist_ok=True)
    (out / _head_same_bits().SIDE_RECORD).write_text(
        json.dumps(side_record(), indent=1, sort_keys=True) + "\n")
    if args.own_demo:  # this side's build of the demo, to be compared
        build_demo(out / OWN_DEMO, args.n)
    if args.input is not None:
        raw = args.input.resolve()
        if not raw.is_file():
            raise SystemExit(f"{raw} is not a file")
    elif args.oblique:
        raw = build_oblique((args.demo_root or out / "input").resolve())
    else:
        raw = build_demo((args.demo_root or out / "input").resolve(), args.n)

    t_all = time.perf_counter()
    for leg in legs:
        command = [sys.executable, str(Path(__file__).resolve()), "--out", str(out),
                   "--leg", leg.name, "--raw", str(raw)]
        if args.input is not None:
            command += ["--input", str(raw)]
        if args.oblique:
            command += ["--oblique"]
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
