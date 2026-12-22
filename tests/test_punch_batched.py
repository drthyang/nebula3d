# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The punch's node test and peak records for many nodes at once
(``analysis.bragg_batch``) give the bits of the node-at-a-time functions.

Held here, on simulated volumes only, every result compared field by field
and byte for byte (a float by its 64 bits, so −0.0 is not 0.0 and a NaN is
its payload; an array by its dtype, shape and bytes):

- the node test's records and the report it leaves, against
  ``_detect_integer_per_node``, on volumes made to break it: windows cut by
  the grid's edge, steps that do not divide 1, oblique cells (hexagonal,
  triclinic), a grid fine against the resolution (large boxes, long runs to
  add), a coarse one (boxes of a single voxel, shells under the floor), a
  volume three voxels thin, unmeasured space with NaN, infinite intensities,
  unusable errors and zeros of both signs, whole-number intensities (ties),
  and single precision; under twelve settings; at 1, 2, 4, 8 and 12 threads
  and under the browser's policy;
- the peak records' covariances against ``measure_peak_covariance``;
- every stacked node ellipsoid, box, ceiling and fitted footprint against one
  call per node (not a sample), and the sample check that sends a call back
  to one node at a time when a stacked bit differs;
- the kernels (medians, sums) against numpy on adversarial runs;
- that the comparison is not blind: kernels wrong in the last bit or in a
  zero's sign are seen;
- a whole run, every output file, with and without this module.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import re
import struct
import warnings
from pathlib import Path
from typing import Any

import numpy as np
import pytest

import nebula3d
from nebula3d import pipeline, run_policy
from nebula3d.analysis import bragg_batch
from nebula3d.analysis.bragg import BraggRemover
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.pipeline import PipelineParams, PunchParams, bragg_remover, run_pipeline
from nebula3d.run_policy import RunPolicy, use_policy
from nebula3d.utils.lean import median_1d
from nebula3d.validation import same_bits

# ---- comparing results bit for bit -------------------------------------------


def _bits(x: Any) -> Any:
    """*x* as nested tuples equal only when every part has the same type and
    the same bytes."""
    if isinstance(x, np.ndarray):
        return ("array", x.dtype.str, x.shape, np.ascontiguousarray(x).tobytes())
    if isinstance(x, (float, np.floating)):
        return (type(x).__name__, struct.pack("<d", float(x)))
    if isinstance(x, (bool, int, str, np.integer, np.bool_)) or x is None:
        return (type(x).__name__, x)
    if isinstance(x, (tuple, list)):
        return (type(x).__name__, tuple(_bits(v) for v in x))
    if isinstance(x, dict):
        return ("dict", tuple((k, _bits(v)) for k, v in x.items()))
    if dataclasses.is_dataclass(x):
        return (type(x).__name__,
                tuple((f.name, _bits(getattr(x, f.name))) for f in dataclasses.fields(x)))
    raise TypeError(f"no bit form for {type(x).__name__}")


def _differences(got: Any, want: Any, where: str = "") -> list[str]:
    """Where two results differ, as readable lines (empty: the same bits)."""
    if _bits(got) == _bits(want):
        return []
    if type(got) is not type(want):
        return [f"{where}: {type(got).__name__} against {type(want).__name__}"]
    if isinstance(want, (list, tuple)):
        if len(got) != len(want):
            return [f"{where}: {len(got)} entries against {len(want)}"]
        return [d for i, (a, b) in enumerate(zip(got, want))
                for d in _differences(a, b, f"{where}[{i}]")]
    if isinstance(want, dict):
        if list(got) != list(want):
            return [f"{where}: keys {list(got)} against {list(want)}"]
        return [d for k in want for d in _differences(got[k], want[k], f"{where}.{k}")]
    if dataclasses.is_dataclass(want):
        return [d for f in dataclasses.fields(want)
                for d in _differences(getattr(got, f.name), getattr(want, f.name),
                                      f"{where}.{f.name}")]
    return [f"{where}: {got!r} against {want!r}"]


def test_the_comparison_sees_a_signed_zero_and_a_nan_payload() -> None:
    assert _differences([1.0, (0.0,)], [1.0, (-0.0,)])
    quiet = np.float64(np.nan)
    other = np.frombuffer(struct.pack("<Q", 0x7FF8000000000001), "<f8")[0]
    assert _differences(np.array([quiet]), np.array([other]))
    assert not _differences({"a": np.zeros(2)}, {"a": np.zeros(2)})


# ---- the volumes (all made from the simulated demo) ---------------------------


def _cubic() -> HKLVolume:
    return demo_volume(81, extent=4.0)


def _off_grid() -> HKLVolume:
    """Steps that do not divide 1 and a box of unequal sides: nodes between
    voxels, windows cut by the box's edge."""
    v = demo_volume(73, extent=3.3)
    cut = (slice(None), slice(4, 64), slice(11, 71))
    return HKLVolume(
        data=np.ascontiguousarray(v.data[cut]), sigma=np.ascontiguousarray(v.sigma[cut]),
        mask=np.ascontiguousarray(v.mask[cut]), h_axis=v.h_axis, k_axis=v.k_axis[cut[1]],
        l_axis=v.l_axis[cut[2]], ub_matrix=v.ub_matrix)


def _hexagonal() -> HKLVolume:
    """a* and b* at 60°: every node ellipsoid tilted in H, K, L."""
    v = demo_volume(81, extent=4.0)
    s, c = 1.25, 0.8
    ub = np.array([[s, s * 0.5, 0.0], [0.0, s * np.sqrt(3.0) / 2.0, 0.0], [0.0, 0.0, c]])
    return dataclasses.replace(v, ub_matrix=ub)


def _triclinic() -> HKLVolume:
    v = demo_volume(61, extent=3.0)
    ub = np.array([[1.31, 0.27, -0.18], [0.05, 1.12, 0.33], [-0.09, 0.14, 0.93]])
    return dataclasses.replace(v, ub_matrix=ub)


def _fine() -> HKLVolume:
    """A grid fine against the resolution: apertures of 8 voxels and more,
    shells of hundreds, width-test boxes of thousands."""
    v = demo_volume(121, extent=2.0)
    return dataclasses.replace(v, ub_matrix=np.eye(3))


def _coarse() -> HKLVolume:
    """A grid coarse against the resolution: boxes of one voxel, shells under the floor."""
    return demo_volume(33, extent=4.0)


def _thin() -> HKLVolume:
    """Three L planes: every box cut along L."""
    v = demo_volume(81, extent=4.0)
    cut = (slice(None), slice(None), slice(39, 42))
    return HKLVolume(
        data=np.ascontiguousarray(v.data[cut]), sigma=np.ascontiguousarray(v.sigma[cut]),
        mask=np.ascontiguousarray(v.mask[cut]), h_axis=v.h_axis, k_axis=v.k_axis,
        l_axis=v.l_axis[cut[2]], ub_matrix=v.ub_matrix)


def _counts() -> HKLVolume:
    """Whole-number intensities: ties in every median and maximum, zeros of one sign."""
    v = demo_volume(81, extent=4.0)
    data = np.maximum(np.round(v.data * 40.0), 0.0) + 0.0
    return dataclasses.replace(v, data=data, sigma=np.sqrt(np.maximum(data, 1.0)))


def _gaps() -> HKLVolume:
    """Unmeasured space (beyond a sphere and inside a cone), NaN and infinite
    intensities, a slab without usable errors, and zeros of both signs
    about some nodes and over a whole window."""
    n, extent = 81, 4.0
    v = demo_volume(n, extent=extent)
    h, k, l = v.h_axis[:, None, None], v.k_axis[None, :, None], v.l_axis[None, None, :]
    gap = ((h * h + k * k + l * l > (1.05 * extent) ** 2)
           | (((h * h + k * k) < (0.12 * l) ** 2) & (abs(l) > 0.6 * extent)))
    v.mask &= ~gap
    v.data[gap] = 0.0
    v.sigma[gap] = 0.0
    rng = np.random.default_rng(8462)
    bad = rng.integers(0, 400, v.data.shape) == 0
    v.data[bad & (rng.integers(0, 2, v.data.shape) == 0)] = np.nan
    v.data[bad & ~np.isnan(v.data)] = np.inf
    slab = slice(n // 2 + 3, n // 2 + 14)
    v.sigma[slab] = np.where(rng.integers(0, 3, v.sigma[slab].shape) == 0, np.nan,
                             -v.sigma[slab] * rng.integers(0, 2, v.sigma[slab].shape))
    step = float(v.h_axis[1] - v.h_axis[0])
    w = int(round(0.3 / step))

    def box_at(node: tuple[int, int, int]) -> tuple[slice, slice, slice]:
        i, j, m = (int(np.argmin(np.abs(a - x))) for a, x in
                   zip((v.h_axis, v.k_axis, v.l_axis), node))
        return slice(i - w, i + w + 1), slice(j - w, j + w + 1), slice(m - w, m + w + 1)

    # Zeros of both signs about a few nodes, each node's own voxels left: the
    # window's median is then a zero whose sign is the sort's to pick.
    for node in ((2, 0, 0), (-2, 2, 0), (1, 1, 1), (0, -2, 2), (2, 2, 2)):
        box = box_at(node)
        keep = np.zeros(v.data[box].shape, dtype=bool)
        keep[w - 1:w + 2, w - 1:w + 2, w - 1:w + 2] = True
        zeros = np.where(rng.integers(0, 2, keep.shape) == 0, 0.0, -0.0)
        v.data[box] = np.where(keep, v.data[box], zeros)
    # A window of zeros of both signs: its maximum is one too.
    box = box_at((-1, -1, 1))
    v.data[box] = np.where(rng.integers(0, 2, v.data[box].shape) == 0, 0.0, -0.0)
    return v


def _single(v: HKLVolume) -> HKLVolume:
    """*v* stored in single precision, as the browser's build stores a volume."""
    return dataclasses.replace(v, data=v.data.astype(np.float32),
                               sigma=v.sigma.astype(np.float32))


MAKERS = {
    "cubic": _cubic,
    "off-grid": _off_grid,
    "hexagonal": _hexagonal,
    "triclinic": _triclinic,
    "fine": _fine,
    "coarse": _coarse,
    "thin": _thin,
    "counts": _counts,
    "gaps": _gaps,
    "fine, float32": lambda: _single(_fine()),
    "gaps, float32": lambda: _single(_gaps()),
}
_MADE: dict[str, HKLVolume] = {}


def _volume(name: str) -> HKLVolume:
    if name not in _MADE:
        _MADE[name] = MAKERS[name]()
    return _MADE[name]


SETTINGS = {
    "defaults": PunchParams(),
    "integer mode": PunchParams(mode="integer"),
    "MAD noise": PunchParams(significance_noise="mad"),
    "no width test": PunchParams(integer_max_shell_fraction=None),
    "Q-sphere window": PunchParams(detect_window_q=0.25),
    "wide aperture": PunchParams(significance_aperture=1.0, min_significance=4.0),
    "q frame": PunchParams(punch_frame="q", punch_q_radius=0.16),
    "fit ceiling in r.l.u.": PunchParams(integer_fit_max_radius_hkl=(0.2, 0.25, 0.3)),
    "fit unconstrained": PunchParams(integer_fit_unconstrained=True),
    "position fit only": PunchParams(integer_optimize_shape=False),
    "no fit": PunchParams(integer_optimize_position=False, integer_optimize_shape=False),
    "supercell": PunchParams(supercell=(1, 1, 2)),
}


def _remover(params: PunchParams, **more: Any) -> BraggRemover:
    remover = bragg_remover(params)
    return dataclasses.replace(remover, **more) if more else remover


def node_test_differences(vol: HKLVolume, params: PunchParams, *, at_least: int = 0,
                          stats: dict[str, Any] | None = None, **more: Any) -> list[str]:
    """Where the node test for all nodes at once differs from the node-at-a-time
    function: every record, field by field and byte for byte, and the report."""
    ours, theirs = _remover(params, **more), _remover(params, **more)
    want = theirs._detect_integer_per_node(vol, None, fp=theirs._bind(vol))
    stats = {} if stats is None else stats
    assert bragg_batch.covers(ours, vol)
    got = bragg_batch.node_test(ours, vol, ours._bind(vol), stats=stats)
    assert len(want) >= at_least, f"{len(want)} kept nodes: too few to prove anything"
    return (_differences(got, want, "peaks")
            + _differences(ours._node_report, theirs._node_report, "report"))


# ---- the node test ------------------------------------------------------------


@pytest.mark.parametrize("name", list(MAKERS))
def test_node_test_same_bits_on_every_volume(name: str) -> None:
    stats: dict[str, Any] = {}
    at_least = 0 if name in ("coarse", "thin") else 20
    assert node_test_differences(_volume(name), PunchParams(), at_least=at_least,
                                 stats=stats) == []
    assert stats["nodes"] > 0 and stats["examined"] > 0


@pytest.mark.parametrize("name", ["hexagonal", "gaps", "fine, float32"])
@pytest.mark.parametrize("setting", [s for s in SETTINGS if s != "defaults"])
def test_node_test_same_bits_under_every_setting(name: str, setting: str) -> None:
    assert node_test_differences(_volume(name), SETTINGS[setting]) == []


def test_the_core_fits_are_made_here_and_measure_peaks() -> None:
    """With the noise cut at zero most kept nodes' cores are measured, so the
    fits made at once are compared on many fitted centres and footprints."""
    stats: dict[str, Any] = {}
    for name in ("fine", "hexagonal", "gaps, float32"):
        assert node_test_differences(_volume(name), PunchParams(), stats=stats,
                                     integer_fit_noise_n_mad=0.0) == []
        assert stats["fitted_here"] > 20, name
    remover = _remover(PunchParams(), integer_fit_noise_n_mad=0.0)
    peaks = remover._detect_integer(_volume("fine"), [], fp=remover._bind(_volume("fine")))
    assert sum(p.centre_fitted for p in peaks) > 40
    assert sum(p.footprint is not None for p in peaks) > 40


def test_zeros_of_both_signs_and_the_origin_are_handed_back() -> None:
    stats: dict[str, Any] = {}
    assert node_test_differences(_volume("gaps"), PunchParams(mode="integer"), stats=stats) == []
    assert stats["handed_back"] >= 5
    stats.clear()
    assert node_test_differences(_volume("cubic"), PunchParams(), stats=stats) == []
    assert stats["handed_back"] == 0 and stats["stacked"] and stats["probes"] > 0


def test_the_punch_takes_the_node_test_for_all_nodes_and_the_floors_one_at_a_time(
        monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    real = bragg_batch.node_test

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append("batch")
        return real(*args, **kwargs)

    monkeypatch.setattr(bragg_batch, "node_test", spy)
    vol = _volume("cubic")
    _remover(PunchParams())._detect_integer(vol, [])
    assert calls == ["batch"]
    floors = BraggRemover(mode="integer", min_intensity=1.0)
    assert not bragg_batch.covers(floors, vol)
    floors._detect_integer(vol, [])
    assert calls == ["batch"]
    # Another layout or dtype goes to the node-at-a-time function whole.
    strided = dataclasses.replace(vol, data=np.asfortranarray(vol.data))
    assert not bragg_batch.covers(_remover(PunchParams()), strided)
    half = dataclasses.replace(vol, data=vol.data.astype(np.float16))
    assert not bragg_batch.covers(_remover(PunchParams()), half)


def test_a_unit_holds_at_most_its_share_of_voxels() -> None:
    """A unit stacks boxes of one size up to CHUNK voxels natively and
    LEAN_CHUNK in lean memory (the units of a step run at once on threads, so
    their size sets the step's memory), and a box larger than that alone."""
    assert bragg_batch.CHUNK == 1 << 17 and bragg_batch.LEAN_CHUNK == 1 << 16
    halves = np.array([[6, 6, 6]] * 500 + [[2, 3, 1]] * 3000 + [[40, 40, 40]] * 3)
    rows = np.arange(len(halves))
    for policy, chunk in ((RunPolicy(threads=8), bragg_batch.CHUNK),
                          (RunPolicy.browser(), bragg_batch.LEAN_CHUNK)):
        with use_policy(policy):
            parts = bragg_batch._parts(rows, halves, halves=True)
        assert sorted(np.concatenate([p[0] for p in parts]).tolist()) == rows.tolist()
        for members, half in parts:
            assert (halves[members] == half).all()
            box = int(np.prod(2 * half + 1))
            assert len(members) * box <= chunk or len(members) == 1
        windows = halves[:600] + 1
        with use_policy(policy):
            parts = bragg_batch._parts(rows[:600], windows, halves=False)
        for members, dims in parts:
            assert len(members) * int(np.prod(dims)) <= chunk


def test_a_volume_without_nodes() -> None:
    v = demo_volume(21, extent=0.4)
    assert _remover(PunchParams()).enumerate_bragg(v) == []
    assert node_test_differences(v, PunchParams()) == []


ZERO_TOP_PARAMS = PunchParams(mode="integer", integer_max_shell_fraction=None)


def _zero_tops() -> HKLVolume | None:
    """A background of −5 with a little noise and, at five nodes, a 3×3×3
    block of zeros of both signs: each window's maximum is a zero (its median
    is not), so which zero is the maximum is the reduction's to pick. Each
    block is drawn until ``np.nanmax`` of the node's window, as the
    node-at-a-time function takes it, gives the zero of the other sign than
    the first maximum in C order, the one the batched maximum finds: which
    one ``np.nanmax`` gives depends on numpy and the machine, so it is asked
    here, in the environment the test runs in. None when no draw gives one.
    (Review round 1 of pull request 251.)"""
    n, step = 41, 0.1
    axis = (np.arange(n) - n // 2) * step
    rng = np.random.default_rng(5803)
    data = -5.0 + 0.01 * rng.standard_normal((n, n, n))
    vol = HKLVolume(data=data, sigma=np.full(data.shape, 0.1), mask=np.ones(data.shape, bool),
                    h_axis=axis.copy(), k_axis=axis.copy(), l_axis=axis.copy(),
                    ub_matrix=np.eye(3) * (2.0 * np.pi / 4.0))
    remover = bragg_remover(ZERO_TOP_PARAMS)
    half = remover._detect_half_widths(vol)
    for node in ((1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 0), (-1, 0, 1)):
        i, j, k = (int(np.argmin(np.abs(axis - x))) for x in node)
        window = remover._box(vol, (i, j, k), half)
        for _ in range(400):
            block = np.where(rng.integers(0, 2, (3, 3, 3)) == 0, 0.0, -0.0)
            data[i - 1:i + 2, j - 1:j + 2, k - 1:k + 2] = block
            # the window as _detect_integer_per_node takes it, and its two maxima
            wv = np.where(vol.mask[window] & np.isfinite(data[window]), data[window], np.nan)
            top, first = np.nanmax(wv), wv.reshape(-1)[int(np.nanargmax(wv))]
            if top == 0 and bool(np.signbit(top)) != bool(np.signbit(first)):
                break
        else:
            return None
    return vol


def test_a_window_whose_maximum_is_a_zero_of_either_sign_is_handed_back() -> None:
    """The rule that hands back a window whose maximum is a zero while it
    holds a −0.0 (``also=top == 0``): without it a record's intensity is the
    zero the batched maximum finds first, where the node-at-a-time function
    records np.nanmax's, of the other sign here (see :func:`_zero_tops`)."""
    vol = _zero_tops()
    if vol is None:
        pytest.skip("np.nanmax here gives the first zero in C order on every draw")
    stats: dict[str, Any] = {}
    assert node_test_differences(vol, ZERO_TOP_PARAMS, stats=stats) == []
    assert stats["handed_back"] == 5
    remover = bragg_remover(ZERO_TOP_PARAMS)
    peaks = remover._detect_integer(vol, [], fp=remover._bind(vol))
    assert sum(p.intensity == 0 for p in peaks) == 5


# ---- extreme values and extreme grids (review round 2 of pull request 251) ------


MODES = ("errors raised", "warnings as errors")


def _outcome(fn: Any, mode: str) -> tuple[str, Any]:
    """What *fn* does: ("ok", its result's bit form) or the name of what it
    raised, under ``np.errstate(all="raise")`` or with warnings as errors."""
    with warnings.catch_warnings():
        if mode == "errors raised":
            warnings.simplefilter("ignore")
            state = np.errstate(all="raise")
        else:
            warnings.simplefilter("error")
            state = np.errstate()
        try:
            with state:
                return "ok", _bits(fn())
        except Exception as error:      # compared below, not handled
            return type(error).__name__, None


def _alike(vol: HKLVolume, remover: Any = None, centres: list[Any] | None = None) -> None:
    """The node test and the record's cores, all at once and one at a time,
    under ``np.errstate(all="raise")`` and with warnings as errors: in each,
    the same results and report, or the same error."""
    def made() -> BraggRemover:
        return remover() if remover is not None else BraggRemover(
            integer_detect="significance", min_significance=1)

    for mode in MODES:
        ours, theirs = made(), made()
        got = _outcome(lambda: bragg_batch.node_test(ours, vol, ours._bind(vol)), mode)
        want = _outcome(
            lambda: theirs._detect_integer_per_node(vol, None, fp=theirs._bind(vol)), mode)
        assert got == want, (mode, got[0], want[0])
        if got[0] == "ok":
            assert _bits(ours._node_report) == _bits(theirs._node_report), mode
        if centres:
            r = made()
            fp = r._bind(vol)
            got = _outcome(lambda: bragg_batch.peak_covariances(r, vol, centres, fp), mode)
            want = _outcome(lambda: [r.measure_peak_covariance(vol, c, fp) for c in centres],
                            mode)
            assert got == want, (mode, got[0], want[0])


@pytest.mark.parametrize("dtype, value", [(np.float32, 2e38), (np.float64, 1e308)])
def test_a_window_of_the_largest_values_behaves_as_one_node_at_a_time(dtype: type,
                                                                       value: float) -> None:
    """A 3×3×3 volume of one value near the largest of its precision: the
    window's median takes no mean of the middle two when the count is odd, as
    np.median does, so the node test gives no overflow warning or error the
    node-at-a-time function does not (Codex's case, review round 2)."""
    axis = np.linspace(0.9, 1.1, 3)
    vol = HKLVolume(data=np.full((3, 3, 3), value, dtype=dtype),
                    sigma=np.ones((3, 3, 3), dtype=dtype), mask=np.ones((3, 3, 3), bool),
                    h_axis=axis.copy(), k_axis=axis.copy(), l_axis=axis.copy(),
                    ub_matrix=np.eye(3))
    _alike(vol, centres=[(1.0, 1.0, 1.0), (0.9, 1.1, 1.0)])
    remover = BraggRemover(integer_detect="significance", min_significance=1)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert bragg_batch.node_test(remover, vol, remover._bind(vol)) == []
    assert remover._node_report["examined"] == 1


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_odd_runs_take_no_mean(dtype: type) -> None:
    """group_medians of runs of odd length near the precision's largest value
    raises nothing under np.errstate(all="raise"), as np.median does not; an
    even run takes the mean, as np.median's does, and overflows alike (it
    raises where the platform signals floating-point errors; WebAssembly,
    the browser's, signals none)."""
    big = np.finfo(dtype).max / 1.5
    values = np.array([big, big, big, -big, big, 1.0, big], dtype=dtype)
    counts = np.array([3, 3, 1], dtype=np.intp)

    def outcome(fn: Any) -> tuple[str, bytes]:
        try:
            return "ok", np.asarray(fn()).reshape(-1)[:1].tobytes()
        except FloatingPointError:
            return "FloatingPointError", b""

    with np.errstate(all="raise"):
        got = bragg_batch.group_medians(values, counts)
        for g, (start, n) in enumerate(((0, 3), (3, 3), (6, 1))):
            assert got[g].tobytes() == median_1d(values[start:start + n]).tobytes()
        even = values[:2]
        assert (outcome(lambda: bragg_batch.group_medians(even, np.array([2], dtype=np.intp)))
                == outcome(lambda: median_1d(even)))


def _cube(data: np.ndarray, sigma: float = 1.0) -> HKLVolume:
    """A 3×3×3 grid about the node (1, 1, 1), identity UB, all measured."""
    axis = np.linspace(0.9, 1.1, 3)
    return HKLVolume(data=data, sigma=np.full(data.shape, sigma), mask=np.ones(data.shape, bool),
                     h_axis=axis.copy(), k_axis=axis.copy(), l_axis=axis.copy(),
                     ub_matrix=np.eye(3))


def test_a_window_without_an_excess_takes_no_robust_sigma() -> None:
    """A window whose maximum is its median (13 × −1e308, 14 × +1e308) has no
    excess: the node-at-a-time function takes no MAD of it, and the batched
    one takes none either, so no |x − median| overflows (review round 2)."""
    data = np.array([-1e308] * 13 + [1e308] * 14).reshape(3, 3, 3)
    _alike(_cube(data))
    remover = BraggRemover(integer_detect="significance", min_significance=1)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert bragg_batch.node_test(remover, _cube(data), remover._bind(_cube(data))) == []
    assert remover._node_report["examined"] == 1


def test_what_the_node_at_a_time_function_takes_in_python_floats_never_raises() -> None:
    """Where the node-at-a-time function works in Python floats (the window's
    σ, 1.4826·MAD; z = excess / √var), an overflow gives inf silently: the
    batched arrays give inf too, under np.errstate(all="raise") (review round 2)."""
    big = 1.3e308
    data = np.ones((3, 3, 3))          # MAD of `big`: 14 of 27 voxels at |x − median| = big
    corners = [(i, j, k) for i in (0, 2) for j in (0, 2) for k in (0, 2)]
    edges = [p for p in np.ndindex(3, 3, 3) if sorted(p).count(1) == 1]
    for p in corners + edges[:5]:
        data[p] = -big
    data[edges[5]] = 0.0
    data[1, 1, 1] = big
    _alike(_cube(data))
    data = np.full((3, 3, 3), 0.01)    # z = 1e308 / √(1e-300): past the largest float
    data[1, 1, 1] = 1e308
    _alike(_cube(data, sigma=1e-150))


def _tiny_steps(n: int, peak: bool) -> HKLVolume:
    """H steps of 1e-20 r.l.u.: every window and ellipsoid is astronomically
    many voxels wide along H (Codex's case, review round 2); with *peak*, a
    bright voxel that reaches the shell, the significance and the fit."""
    data = np.ones((n, 3, 3))
    if peak:
        data[0, 1, 1] = 50.0
    return HKLVolume(data=data, sigma=np.ones(data.shape), mask=np.ones(data.shape, bool),
                     h_axis=np.arange(n) * 1e-20, k_axis=np.array([0.9, 1.0, 1.1]),
                     l_axis=np.array([0.9, 1.0, 1.1]), ub_matrix=np.eye(3))


def _codex_volume(case: str) -> tuple[HKLVolume, Any]:
    """The six inputs of Codex's second check of pull request 251 (3×3×3
    float64 unless said, axes 0.9 to 1.1, identity UB, σ = 1): each window
    holds a value whose arithmetic overflows or underflows, which the two
    paths took in different places before the safe bounds."""
    def remover(**more: Any) -> Any:
        return lambda: BraggRemover(integer_detect="significance", min_significance=1, **more)

    flat = {
        "1: two measured voxels of 1e308": [1e308] * 27,
        "2: a rejected core of -7e307 and 1e308": [-7e307] * 13 + [1e308] * 14,
        "3: 1.4826 x a MAD of 1.3e308": [-1.3e308] * 13 + [0.0] + [1.0] * 12 + [1.3e308],
        "4: noise² x n with noise from 8e153": [-8e153] * 13 + [0.0] + [8e153] * 12 + [9e153],
        "5a: subnormal values": [-1e-320] * 13 + [0.0] * 13 + [1e-320],
    }
    if case in flat:
        vol = _cube(np.array(flat[case]).reshape(3, 3, 3))
        if case.startswith("1"):
            mask = np.zeros(27, dtype=bool)
            mask[:2] = True
            vol = dataclasses.replace(vol, mask=mask.reshape(3, 3, 3))
        if case.startswith("4"):
            return vol, remover(significance_noise="mad", significance_aperture=2)
        return vol, remover()
    if case.startswith("5b"):
        data = np.zeros((3, 3, 3))
        data[1, 1, 1] = 1e-200
        return _cube(data, sigma=1e150), remover()
    # 6: a far shell of 1e308 that only the node-at-a-time function took a median of
    n = 17
    axis = np.linspace(0.6, 1.4, n)
    data, mask = np.zeros((n, n, n)), np.zeros((n, n, n), dtype=bool)
    far = [(0, j, k) for j in range(9, 12) for k in range(6, 9)] + [(1, 6, 5)]
    for p in [(8, 8, 8), (8, 8, 9), (8, 9, 8)] + far:
        mask[p] = True
    data[8, 8, 8] = 100.0
    for p in far:
        data[p] = 1e308
    vol = HKLVolume(data=data, sigma=np.ones(data.shape), mask=mask, h_axis=axis.copy(),
                    k_axis=axis.copy(), l_axis=axis.copy(), ub_matrix=np.eye(3))
    return vol, remover(integer_max_shell_fraction=0.15)


CODEX_CASES = ["1: two measured voxels of 1e308", "2: a rejected core of -7e307 and 1e308",
               "3: 1.4826 x a MAD of 1.3e308", "4: noise² x n with noise from 8e153",
               "5a: subnormal values", "5b: 1e-200 over σ of 1e150",
               "6: a far shell of 1e308"]


@pytest.mark.parametrize("case", CODEX_CASES)
def test_values_out_of_the_safe_bounds_run_as_one_node_at_a_time(case: str) -> None:
    """Each window holding a value out of the safe bounds is handed back
    before any arithmetic, so the node test and the record behave as the
    node-at-a-time functions do, errors and warnings included (review round 3)."""
    vol, remover = _codex_volume(case)
    _alike(vol, remover=remover, centres=[(1.0, 1.0, 1.0)])


def test_a_fit_window_out_of_the_safe_bounds_is_handed_back() -> None:
    """A flat detection window (no excess: the node-at-a-time function stops
    before any median) inside a fit window whose outer voxels hold 1e308, an
    even count of measured ones: the fit window is checked too, so its median
    is not taken here either."""
    n, c = 13, 6
    axis = np.linspace(0.4, 1.6, n)
    flat = HKLVolume(data=np.ones((n, n, n)), sigma=np.ones((n, n, n)),
                     mask=np.ones((n, n, n), bool), h_axis=axis.copy(), k_axis=axis.copy(),
                     l_axis=axis.copy(), ub_matrix=np.eye(3))
    remover = BraggRemover(integer_detect="significance", min_significance=1)
    fp = remover._bind(flat)
    window = fp.window((c, c, c), fp.ceiling((1.0, 1.0, 1.0)))
    detect = tuple(slice(c - h, c + h + 1) for h in remover._detect_half_widths(flat))
    ring = np.zeros((n, n, n), dtype=bool)
    ring[window] = True
    ring[detect] = False
    assert ring.sum() > 100                          # the fit window reaches past the detection one
    data, mask = np.ones((n, n, n)), np.zeros((n, n, n), dtype=bool)
    data[ring] = 1e308
    mask[window] = True
    mask[tuple(np.argwhere(ring)[0])] = False        # an even count of measured voxels
    vol = dataclasses.replace(flat, data=data, mask=mask)
    _alike(vol, remover=lambda: BraggRemover(integer_detect="significance", min_significance=1),
           centres=[(1.0, 1.0, 1.0)])


def _edge_cube(value: float, where: str) -> HKLVolume:
    """A 3×3×3 grid with a peak of 50 on a background of about 1, and *value*
    in the data of a corner voxel, or in the σ of the node's own voxel (σ is
    checked where the significance uses it, and it always uses that one)."""
    data = 1.0 + 0.01 * np.arange(27.0).reshape(3, 3, 3)
    data[1, 1, 1] = 50.0
    sigma = np.ones((3, 3, 3))
    if where == "data":
        data[0, 0, 0] = value
    else:
        sigma[1, 1, 1] = value
    vol = _cube(data)
    return dataclasses.replace(vol, sigma=sigma)


@pytest.mark.parametrize("where", ["data", "sigma"])
@pytest.mark.parametrize("edge, outside", [(bragg_batch.SAFE_MAX, np.inf),
                                           (bragg_batch.SAFE_MIN, 0.0),
                                           (-bragg_batch.SAFE_MAX, -np.inf),
                                           (-bragg_batch.SAFE_MIN, -0.0)])
def test_a_value_just_inside_the_bounds_stays_and_just_outside_is_handed_back(
        where: str, edge: float, outside: float) -> None:
    """At the bound a node stays in the many-at-once steps; one float further
    out it is handed back, the record's peak likewise for data, and the
    results are the node-at-a-time functions' either way."""
    remover = BraggRemover(integer_detect="significance", min_significance=1)
    for value, handed in ((edge, 0), (float(np.nextafter(edge, outside)), 1)):
        vol = _edge_cube(value, where)
        stats: dict[str, Any] = {}
        ours, theirs = (BraggRemover(integer_detect="significance", min_significance=1)
                        for _ in range(2))
        got = bragg_batch.node_test(ours, vol, ours._bind(vol), stats=stats)
        want = theirs._detect_integer_per_node(vol, None, fp=theirs._bind(vol))
        assert _differences(got, want) == []
        if where == "data":                 # (a σ of 1e30 at the node leaves no peak)
            assert len(want) == 1
        assert stats["handed_back"] == handed, (value, stats)
        if where == "data":
            fp = remover._bind(vol)
            stats = {}
            got_c = bragg_batch.peak_covariances(remover, vol, [(1.0, 1.0, 1.0)], fp, stats=stats)
            assert _differences(got_c, [remover.measure_peak_covariance(vol, (1.0, 1.0, 1.0),
                                                                        fp)]) == []
            assert stats["handed_back"] == handed, (value, stats)


def test_nothing_is_handed_back_on_the_demo() -> None:
    """On the demo (161³) no node and no record's peak is out of the safe bounds."""
    vol = demo_volume(161)
    remover = bragg_remover(PunchParams())
    stats: dict[str, Any] = {}
    peaks = bragg_batch.node_test(remover, vol, remover._bind(vol), stats=stats)
    assert stats["handed_back"] == 0 and len(peaks) > 100
    stats = {}
    fp = remover._bind(vol)
    bragg_batch.peak_covariances(remover, vol, [tuple(p.center_hkl) for p in peaks], fp,
                                 stats=stats)
    assert stats == {"peaks": len(peaks), "handed_back": 0}


def test_widths_wider_than_the_grid_behave_as_one_node_at_a_time() -> None:
    """Window and box widths far past the grid (more voxels than an int64
    holds) are clipped to the grid before they are counted in int64, as the
    node-at-a-time function cuts its Python ints: the same results."""
    vol = HKLVolume(data=np.ones((3, 1, 1)), sigma=np.ones((3, 1, 1)),
                    mask=np.ones((3, 1, 1), bool), h_axis=np.array([0.0, 1e-20, 2e-20]),
                    k_axis=np.array([1.0]), l_axis=np.array([1.0]), ub_matrix=np.eye(3))
    _alike(vol)
    remover = BraggRemover(integer_detect="significance", min_significance=1)
    assert bragg_batch.node_test(remover, vol, remover._bind(vol)) == []
    assert remover._node_report["examined"] == 1
    def fits() -> BraggRemover:
        return dataclasses.replace(
            bragg_remover(PunchParams(integer_max_shell_fraction=0.15)),
            integer_detect="significance", min_significance=1.0, integer_fit_noise_n_mad=0.0)

    for peak in (False, True):
        _alike(_tiny_steps(5, peak), remover=fits,
               centres=[(0.0, 1.0, 1.0), (2e-20, 0.95, 1.05)])


def test_a_box_is_its_window_and_at_most_twice_the_grid() -> None:
    """A box of any half-width about any voxel holds, in C order, exactly the
    voxels of the node-at-a-time window (``BraggRemover._box``, Python ints of
    any size), and is laid out at most 2·n − 1 voxels along an axis of n."""
    vol = _volume("thin")
    grid = bragg_batch._Grid(vol)
    remover = bragg_remover(PunchParams())
    rng = np.random.default_rng(7243)
    for half in ([1, 2, 3], [6, 6, 6], [40, 3, 1], [10**30, 10**25, 7]):
        voxels = np.stack([rng.integers(0, n, 30) for n in vol.shape], axis=1)
        clipped = bragg_batch.clipped_widths(half, vol.shape)
        box = bragg_batch._Box(grid, voxels, clipped)
        assert all(d <= 2 * n - 1 for d, n in zip(box.dims, vol.shape))
        on_grid = (box._inside if box._inside is not None
                   else np.ones((box.n, *box.dims), dtype=bool))
        for j, v in enumerate(voxels.tolist()):
            window = remover._box(vol, (v[0], v[1], v[2]), (half[0], half[1], half[2]))
            assert box.data[j][on_grid[j]].tobytes() == vol.data[window].reshape(-1).tobytes()


def _float32_axes(vol: HKLVolume) -> HKLVolume:
    return dataclasses.replace(vol, h_axis=vol.h_axis.astype(np.float32),
                               k_axis=vol.k_axis.astype(np.float32),
                               l_axis=vol.l_axis.astype(np.float32))


def test_float32_axes_go_to_the_node_at_a_time_functions() -> None:
    """No loader makes float32 axes, but a volume built with them is measured
    one node and one peak at a time: there a nearest voxel is found in
    float32 (an array less a Python float), and at a midpoint between two
    voxels float64 would pick the other (review round 1 of pull request 251)."""
    vol = _float32_axes(_volume("cubic"))
    remover = _remover(PunchParams(), integer_fit_noise_n_mad=0.0)
    assert not bragg_batch.covers(remover, vol) and not bragg_batch.covers_records(vol)
    assert bragg_batch.covers(remover, _volume("cubic"))
    assert bragg_batch.covers_records(_volume("cubic"))
    axes = (vol.h_axis, vol.k_axis, vol.l_axis)

    def mid(a: np.ndarray, j: int) -> float:
        return (float(a[j]) + float(a[j + 1])) / 2.0

    centres = []
    for i in range(80):          # midpoints between neighbouring voxels along every axis
        centres.append((mid(axes[0], i), float(axes[1][(i * 7) % 81]),
                        float(axes[2][(i * 13) % 81])))
        centres.append((float(axes[0][(i * 5) % 81]), mid(axes[1], i), mid(axes[2], (i * 3) % 80)))
    fp = remover._bind(vol)
    want = [remover.measure_peak_covariance(vol, c, fp) for c in centres]
    assert sum(w is not None for w in want) > 100
    assert _differences(remover.measure_peak_covariances(vol, centres, fp), want) == []
    ours, theirs = bragg_remover(PunchParams()), bragg_remover(PunchParams())
    got = ours._detect_integer(vol, [], fp=ours._bind(vol))
    assert _differences(got, theirs._detect_integer_per_node(vol, None, fp=theirs._bind(vol))) == []


THREADS = (1, 2, 4, 8, 12)


@pytest.mark.parametrize("threads", THREADS)
def test_node_test_same_bits_on_any_number_of_threads(threads: int,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """Many small units (20,000 voxels each), on as many threads as asked
    whatever the machine's cores, against the node-at-a-time function."""
    monkeypatch.setattr(bragg_batch, "CHUNK", 20_000)
    monkeypatch.setattr(run_policy, "_cores", lambda: 16)
    assert RunPolicy(threads=threads).threads_for(100) == threads
    with use_policy(RunPolicy(threads=threads)):
        for name in ("gaps", "fine", "hexagonal"):
            assert node_test_differences(_volume(name), PunchParams(),
                                         integer_fit_noise_n_mad=0.0) == [], name
            assert peak_covariance_differences(_volume(name)) == [], name


def test_node_test_same_bits_under_the_browsers_policy() -> None:
    """One thread, lean memory (units an eighth the size), single precision."""
    with use_policy(RunPolicy.browser()):
        for name in ("gaps, float32", "fine, float32", "hexagonal"):
            assert node_test_differences(_volume(name), PunchParams()) == [], name
            assert peak_covariance_differences(_volume(name)) == [], name


# ---- the peak records -----------------------------------------------------------


def peak_covariance_differences(vol: HKLVolume, params: PunchParams | None = None,
                                **more: Any) -> list[str]:
    """``measure_peak_covariances`` against ``measure_peak_covariance`` at each
    of a punch's peaks, a few hundred centres anywhere on the grid, the origin
    and the grid's corners among them."""
    remover = _remover(params or PunchParams(), integer_fit_noise_n_mad=0.0, **more)
    fp = remover._bind(vol)
    centres = [tuple(float(x) for x in p.center_hkl) for p in remover.detect(vol, fp).peaks]
    rng = np.random.default_rng(9173)
    axes = (vol.h_axis, vol.k_axis, vol.l_axis)
    centres += [tuple(float(rng.choice(a)) + float(rng.uniform(-0.03, 0.03)) for a in axes)
                for _ in range(300)]
    centres += [(0.0, 0.0, 0.0), tuple(float(a[0]) for a in axes),
                tuple(float(a[-1]) for a in axes)]
    want = [remover.measure_peak_covariance(vol, c, fp) for c in centres]
    got = remover.measure_peak_covariances(vol, centres, fp)
    assert sum(w is not None for w in want) > 20
    return _differences(got, want, "covariance")


@pytest.mark.parametrize("name", list(MAKERS))
def test_peak_covariances_same_bits(name: str) -> None:
    if name in ("coarse", "thin"):
        pytest.skip("too few measurable cores to prove anything")
    assert peak_covariance_differences(_volume(name)) == []


@pytest.mark.parametrize("setting", ["q frame", "fit ceiling in r.l.u.", "Q-sphere window"])
def test_peak_covariances_same_bits_under_other_settings(setting: str) -> None:
    assert peak_covariance_differences(_volume("hexagonal"), SETTINGS[setting]) == []


def test_the_record_of_a_punch_is_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    """The punch's record of its peaks, every row and value, against the
    record made with one measurement per peak, in the peaks' order."""
    from nebula3d.pipeline import bragg_profile_from_records

    def one_by_one(self: BraggRemover, v: HKLVolume, centres: Any, fp: Any = None) -> Any:
        return [self.measure_peak_covariance(v, c, fp) for c in centres]

    measured = 0
    for name in ("fine", "hexagonal", "gaps"):
        vol = _volume(name)
        remover = _remover(PunchParams(), integer_fit_noise_n_mad=0.0)
        result = remover.punch(vol)
        args = (vol, remover, result.found.peaks, result.found.footprint)
        got = bragg_profile_from_records(*args, footprints=result.footprints)
        with monkeypatch.context() as m:
            m.setattr(BraggRemover, "measure_peak_covariances", one_by_one)
            want = bragg_profile_from_records(*args, footprints=result.footprints)
        assert _differences(got, want, "record") == []
        measured += sum(row["measured_width_hkl"] is not None for row in want["peaks"])
    assert measured > 40


# ---- the stacked 3×3 routines, every node ------------------------------------------


def _centres(vol: HKLVolume, n: int, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    axes = (vol.h_axis, vol.k_axis, vol.l_axis)
    centres = np.stack([rng.choice(a, n) for a in axes], axis=1)
    # the origin, the pole (Q along c*), a node on each axis, a centre off the grid
    centres[:6] = [[0, 0, 0], [0, 0, 1], [0, 0, -2], [1, 0, 0], [0, 1, 0], [0.013, -0.02, 0.5]]
    return centres


@pytest.mark.parametrize("name", ["cubic", "hexagonal", "triclinic", "fine"])
def test_every_node_ellipsoid_box_and_ceiling_stacked_as_one_by_one(name: str) -> None:
    vol = _volume(name)
    fp = _remover(PunchParams())._bind(vol)
    centres = _centres(vol, 3000, 5527)
    steps = np.abs(np.asarray(fp.steps))
    for scale in (1.0, 0.5):
        got = bragg_batch.node_shapes_stacked(fp, centres, scale)
        want = bragg_batch.node_shapes_one_by_one(fp, centres, scale)
        assert got is not None
        assert np.array_equal(got[1], want[1]) and not want[1][0] and want[1][1:].all()
        assert got[0].tobytes() == want[0].tobytes()
        keep = want[1]
        for divide in (1.0, 4.0, 16.0):
            a = want[0][keep] / divide
            stacked = bragg_batch.half_boxes_stacked(a, steps, vol.shape)
            assert stacked is not None
            assert np.array_equal(stacked, bragg_batch.half_boxes_one_by_one(a, steps, vol.shape))
    sizes = bragg_batch.StackedSizes(fp, vol.shape)
    sizes._sample = lambda n: np.arange(0)   # type: ignore[method-assign]   # no sample: all stacked
    got_c = sizes.ceilings(centres)
    want_c = bragg_batch.StackedSizes(fp, vol.shape)._ceilings_one_by_one(centres)
    assert got_c[0].tobytes() == want_c[0].tobytes() and np.array_equal(got_c[1], want_c[1])


@pytest.mark.parametrize("name", ["cubic", "hexagonal", "triclinic", "fine"])
@pytest.mark.parametrize("setting", ["defaults", "fit ceiling in r.l.u.", "fit unconstrained"])
def test_every_fitted_footprint_stacked_as_one_by_one(name: str, setting: str) -> None:
    """400 made-up covariances (round, flat, needle-like, tilted) at random
    centres, the origin and the pole among them."""
    vol = _volume(name)
    fp = _remover(SETTINGS[setting])._bind(vol)
    rng = np.random.default_rng(6091)
    centres = _centres(vol, 400, 7319) + rng.uniform(-0.02, 0.02, (400, 3))
    centres[:2] = [[0, 0, 0], [0, 0, 1]]
    basis = rng.standard_normal((400, 3, 3))
    widths = 10.0 ** rng.uniform(-3.5, -0.3, (400, 3))
    cov = (basis * widths[:, None, :] ** 2) @ np.swapaxes(basis, 1, 2)
    cov = 0.5 * (cov + np.swapaxes(cov, 1, 2))
    got = bragg_batch.fitted_shapes_stacked(fp, centres, cov)
    want = bragg_batch.fitted_shapes_one_by_one(fp, centres, cov)
    assert got is not None
    assert np.array_equal(got[1], want[1]) and want[1].sum() == 399
    assert got[0].tobytes() == want[0].tobytes()


def test_a_frame_other_than_the_spherical_is_sized_one_by_one() -> None:
    vol = _volume("hexagonal")
    fp = _remover(SETTINGS["q frame"])._bind(vol)
    centres = _centres(vol, 50, 4826)
    assert bragg_batch.node_shapes_stacked(fp, centres, 1.0) is None
    sizes = bragg_batch.StackedSizes(fp, vol.shape)
    got = sizes.node_shapes(centres)
    want = bragg_batch.node_shapes_one_by_one(fp, centres, 1.0)
    assert _differences(got, want) == [] and sizes.stacked


def _one_ulp_off(real: Any) -> Any:
    """*real*, a stacked routine, with every defined matrix one unit in the last place up."""
    def off(*args: Any) -> Any:
        got = real(*args)
        if got is not None:
            got[0][got[1]] = np.nextafter(got[0][got[1]], np.inf)
        return got
    return off


@pytest.mark.parametrize("routine", ["node_shapes_stacked", "fitted_shapes_stacked"])
def test_a_stacked_bit_that_differs_sends_the_call_one_node_at_a_time(
        routine: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A stacked routine one unit in the last place off at every node: the
    sample sees it and the node test goes one node at a time, with the bits of
    the node-at-a-time function."""
    monkeypatch.setattr(bragg_batch, routine, _one_ulp_off(getattr(bragg_batch, routine)))
    stats: dict[str, Any] = {}
    assert node_test_differences(_volume("hexagonal"), PunchParams(), stats=stats,
                                 integer_fit_noise_n_mad=0.0) == []
    assert not stats["stacked"] and stats["fitted_here"] > 20


def test_without_the_sample_a_stacked_bit_that_differs_is_seen(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The same with no sample taken: the fitted footprints, one unit in the
    last place off, are in the records, and the comparison sees them."""
    monkeypatch.setattr(bragg_batch, "fitted_shapes_stacked",
                        _one_ulp_off(bragg_batch.fitted_shapes_stacked))
    monkeypatch.setattr(bragg_batch.StackedSizes, "_sample", lambda self, n: np.arange(0))
    assert node_test_differences(_volume("hexagonal"), PunchParams(),
                                 integer_fit_noise_n_mad=0.0) != []


def test_a_fall_back_is_logged_at_debug_level_and_nowhere_a_run_shows(
        caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    """When a stacked routine's sample differs, the call goes one node at a
    time and says so at debug level, on the module's logger only: not in the
    punch's log lines (what a run's log and NEBULA Pilot read) nor in its
    record, and the package configures no logging that would show it."""
    monkeypatch.setattr(bragg_batch, "node_shapes_stacked",
                        _one_ulp_off(bragg_batch.node_shapes_stacked))
    lines: list[str] = []
    with caplog.at_level(logging.DEBUG, logger="nebula3d.analysis.bragg_batch"):
        out = pipeline.punch_bragg_output(
            _volume("hexagonal"), PunchParams(),
            progress=lambda stage, status, fraction, message: lines.append(str(message)))
    said = [r for r in caplog.records if r.name == "nebula3d.analysis.bragg_batch"]
    assert said and all(r.levelno == logging.DEBUG for r in said)
    assert any("one node at a time" in r.getMessage() for r in said)
    shown = "\n".join(lines) + json.dumps(out.profile, default=str)
    words = ("bragg_batch", "one node at a time", "differed from one call per node")
    assert lines and not any(w in shown for w in words)
    # No module of the package sets up logging: a debug line reaches no handler.
    source = Path(bragg_batch.__file__).resolve().parents[1]
    setup = re.compile(r"basicConfig|addHandler|dictConfig|fileConfig|setLevel\(")
    assert [str(f) for f in source.rglob("*.py") if setup.search(f.read_text())] == []


def test_a_stacked_call_that_agrees_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG, logger="nebula3d.analysis.bragg_batch"):
        assert node_test_differences(_volume("hexagonal"), PunchParams()) == []
    assert [r for r in caplog.records if r.name == "nebula3d.analysis.bragg_batch"] == []


# ---- the kernels ------------------------------------------------------------------


def _runs(rng: np.random.Generator, longest: int) -> np.ndarray:
    counts = rng.integers(0, longest, int(rng.integers(1, 30)))
    counts[rng.integers(0, counts.size)] = rng.integers(0, 2)     # an empty or a single run
    return counts.astype(np.intp)


@pytest.mark.parametrize("dtype", [np.float64, np.float32])
def test_group_sums_add_in_numpys_order(dtype: type) -> None:
    rng = np.random.default_rng(3907)
    for longest in (4, 12, 40, 300, 9000, 20000):
        for _ in range(12 if longest > 1000 else 60):
            counts = _runs(rng, longest)
            values = (rng.standard_normal(int(counts.sum())) * 10.0 ** rng.integers(-6, 7))
            values = values.astype(dtype).astype(np.float64)
            got = bragg_batch.group_sums(values, counts)
            starts = np.cumsum(counts) - counts
            for g, (s, n) in enumerate(zip(starts, counts)):
                want = values[s:s + n].sum() if n else np.float64(0.0)
                assert got[g].tobytes() == want.tobytes()


def test_a_window_sum_is_a_row_sum_at_any_size() -> None:
    """The core fit sums a whole window (3-D, C order) where it stacks windows
    and sums rows: the same numbers, past numpy's buffer size too."""
    rng = np.random.default_rng(2654)
    for dims in ((3, 3, 3), (9, 11, 13), (21, 21, 21), (31, 29, 27)):
        stack = rng.standard_normal((5, *dims)) * 10.0 ** rng.integers(-3, 4, (5, 1, 1, 1))
        rows = stack.reshape(5, -1).sum(axis=1)
        for i in range(5):
            assert np.ascontiguousarray(stack[i]).sum().tobytes() == rows[i].tobytes()


@pytest.mark.parametrize("dtype", [np.float64, np.float32])
def test_group_medians_are_numpys(dtype: type) -> None:
    rng = np.random.default_rng(1738)
    for trial in range(300):
        counts = _runs(rng, int(rng.choice([4, 12, 40, 300])))
        if trial % 6 == 0:
            counts[:] = max(1, int(counts.max()))                 # every run fills its row
        values = rng.standard_normal(int(counts.sum())).astype(dtype)
        if trial % 3 == 0:
            values = np.round(values * 3)                          # ties, zeros of both signs
        got = bragg_batch.group_medians(values, counts)
        assert got.dtype == np.dtype(dtype)
        suspect = bragg_batch.zero_with_either_sign(values, counts, got)
        starts = np.cumsum(counts) - counts
        for g, (s, n) in enumerate(zip(starts, counts)):
            if n == 0:
                assert np.isnan(got[g])
                continue
            want = median_1d(values[s:s + n])
            assert want.dtype == got.dtype
            if got[g].tobytes() != want.tobytes():
                # only a zero's sign may differ, and that run is handed back
                assert want == 0 and got[g] == 0 and suspect[g]


def test_the_quadratic_form_is_the_node_at_a_time_expression_bit_for_bit() -> None:
    """δᵀAδ over stacked boxes against the expression the node-at-a-time
    functions write (``footprint.ellipsoid_inside``, the background shell, the
    width test), float by float, on boxes whose matrix is scaled so that one
    voxel's value sits within an ulp of 1.0 or 4.0, the shell's and the
    aperture's edges: the order of the terms is part of the bits (review
    round 1 of pull request 251)."""
    rng = np.random.default_rng(4417)
    n = 2000
    basis = rng.standard_normal((n, 3, 3))
    a = basis @ np.swapaxes(basis, 1, 2) + np.eye(3) * rng.uniform(0.1, 2.0, (n, 1, 1))
    a = 0.5 * (a + np.swapaxes(a, 1, 2))
    dh, dk, dl = (rng.uniform(-0.6, 0.6, (n, m)) for m in (3, 4, 5))

    def per_node(a1: np.ndarray, h: np.ndarray, k: np.ndarray, l: np.ndarray) -> np.ndarray:
        hh, kk, ll = h[:, None, None], k[None, :, None], l[None, None, :]
        return (a1[0, 0] * hh * hh + a1[1, 1] * kk * kk + a1[2, 2] * ll * ll
                + 2.0 * a1[0, 1] * hh * kk + 2.0 * a1[0, 2] * hh * ll + 2.0 * a1[1, 2] * kk * ll)

    # Scale each matrix so its box's voxel (1, 2, 3) sits on 1.0 or 4.0 (half each).
    edge = np.where(np.arange(n) % 2 == 0, 1.0, 4.0)
    for i in range(n):
        a[i] *= edge[i] / per_node(a[i], dh[i], dk[i], dl[i])[1, 2, 3]
    got = bragg_batch.quadratic_form(a, dh, dk, dl)
    want = np.stack([per_node(a[i], dh[i], dk[i], dl[i]) for i in range(n)])
    near = np.abs(want[:, 1, 2, 3] - edge) <= np.spacing(edge)       # within an ulp of the edge
    assert near[0::2].sum() > 500 and near[1::2].sum() > 500           # of 1.0, and of 4.0
    assert got.dtype == want.dtype and got.shape == want.shape
    assert got.tobytes() == want.tobytes()
    assert got[near].tobytes() == want[near].tobytes()


def test_a_zero_median_is_handed_back_only_with_a_negative_zero() -> None:
    values = np.array([0.0, 0.0, 1.0, 1.0, 2.0, 3.0, 0.0, 3.0, 5.0])
    counts = np.array([3, 3, 3], dtype=np.intp)
    medians = bragg_batch.group_medians(values, counts)
    assert list(medians) == [0.0, 2.0, 3.0]
    assert list(bragg_batch.zero_with_either_sign(values, counts, medians)) == [False] * 3
    values[1] = -0.0
    assert list(bragg_batch.zero_with_either_sign(values, counts, medians)) == [True, False, False]
    # a run whose maximum is a zero (*also*) is handed back when it holds a −0.0
    values[6] = -0.0
    assert list(bragg_batch.zero_with_either_sign(values, counts, medians)) == [True, False, False]
    top_zero = np.array([False, True, True])
    assert list(bragg_batch.zero_with_either_sign(values, counts, medians, also=top_zero)) == [
        True, False, True]


# ---- the comparison is not blind --------------------------------------------------


def _sums_reversed(values: np.ndarray, counts: np.ndarray) -> np.ndarray:
    """Each run added from its last value to its first: the same sum on paper."""
    starts = np.cumsum(counts) - counts
    return np.array([values[s:s + n][::-1].copy().sum() if n else 0.0
                     for s, n in zip(starts, counts)])


def _sums_padded(values: np.ndarray, counts: np.ndarray) -> np.ndarray:
    """Each run padded with zeros to the longest and summed as one block."""
    width = int(counts.max()) if counts.size else 0
    block = np.zeros((counts.size, max(width, 1)))
    starts = np.cumsum(counts) - counts
    block[np.repeat(np.arange(counts.size), counts),
          np.arange(values.size) - np.repeat(starts, counts)] = values
    return block.sum(axis=1)


def _upper_median(values: np.ndarray, counts: np.ndarray) -> np.ndarray:
    """The upper of the two middle values where ``np.median`` takes their mean."""
    starts = np.cumsum(counts) - counts
    return np.array([np.sort(values[s:s + n])[n // 2] if n else np.nan
                     for s, n in zip(starts, counts)], dtype=values.dtype)


def _no_negative_zero(values: np.ndarray, counts: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """Never hand a zero median back."""
    return np.zeros(len(rows), dtype=bool)


WRONG = {
    "sums reversed": ("group_sums", _sums_reversed),
    "sums padded": ("group_sums", _sums_padded),
    "upper median": ("group_medians", _upper_median),
    "no hand-back": ("has_negative_zero", _no_negative_zero),
}


@pytest.mark.parametrize("name", list(WRONG))
def test_a_wrong_kernel_is_seen(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """With a kernel wrong in the last bit or in a zero's sign, at least one
    volume differs: the comparison above is not blind."""
    monkeypatch.setattr(bragg_batch, *WRONG[name])
    found = [d for volume in ("gaps", "fine", "counts", "hexagonal")
             for d in node_test_differences(_volume(volume), PunchParams(mode="integer"),
                                            integer_fit_noise_n_mad=0.0)]
    assert found, f"the wrong kernel {name!r} was not noticed"


# ---- a whole run ---------------------------------------------------------------------


def _one_node_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every call to this module's node test and records goes to the node-at-a-time functions."""
    monkeypatch.setattr(bragg_batch, "covers", lambda remover, vol: False)
    monkeypatch.setattr(bragg_batch, "covers_records", lambda vol: False)


def test_a_whole_run_is_the_same_bits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every file of a run (the punched volume, its record, the backfill, the
    3D-ΔPDF among them) is identical with the node test and records at once
    and one node at a time, on the volume with gaps and zeros of both signs."""
    source = tmp_path / "gaps.h5"
    nebula3d.save(_volume("gaps"), str(source))
    run_pipeline(source, PipelineParams(), proc_dir=tmp_path / "at once")
    with monkeypatch.context() as m:
        _one_node_at_a_time(m)
        run_pipeline(source, PipelineParams(), proc_dir=tmp_path / "one at a time")
    result = same_bits.compare(tmp_path / "one at a time", tmp_path / "at once")
    assert result.verdict == "identical", result.report()
