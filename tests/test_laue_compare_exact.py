"""The Laue comparison on data whose equivalents agree exactly (THY-86).

Data symmetrised already (but declaring none) or noise-free hold their class
to the storage's rounding: R_int of every class they hold is the rounding
residue (about 1e-16 in float64, 1e-8 in float32, or exactly 0 where the
storage collapses the equivalents), which the rule cannot read as counting
noise. Before THY-86 the rule compared those residues: the Bragg sensing's
symmetrised orthorhombic volume, exactly mmm, got 2/m (c unique) (mmm's residue
1.9x -1's, rising at z = 500), and bit-identical data got "no meaningful
preference" with broken classes present. A class whose R_int is at most
EXACT (1e-6) now holds exactly: the suggestion is the largest such class,
flagged, the rule not applied.

Known truth, synthetic only: a model with no symmetry of its own (a radial
background, random plane waves, Gaussian Bragg peaks of random amplitudes),
averaged analytically over the class G, so it holds G and nothing above it;
noise-free (float64 and float32), averaged again by the symmetry average or
image by image, and with independent counting noise (the rule's regime, which
must keep its answers and numbers). Near the floor (R_int a few 1e-6, noise
about a constant) nothing holds exactly and the data stay undecided.
"""

from __future__ import annotations

import json
import math

import numpy as np
import pytest

import nebula3d
from nebula3d import webbridge
from nebula3d.analysis import laue_compare as lc
from nebula3d.analysis.laue_compare import (
    EXACT,
    Candidate,
    Reading,
    compare_laue_classes,
    judge,
)
from nebula3d.core import HKLVolume
from nebula3d.server import laue
from nebula3d.symmetry import GridSymmetry, laue_group, symmetry_average
from nebula3d.utils import ub_from_lattice
from tests.test_bragg_sense import gauss, thin

CELLS = {
    "ortho": ((4.5, 5.0, 5.6, 90.0, 90.0, 90.0), (2.0, 2.0, 2.0), (41, 41, 41)),
    "tetra": ((4.5, 4.5, 6.0, 90.0, 90.0, 90.0), (2.0, 2.0, 2.0), (41, 41, 41)),
    "hex": ((4.0, 4.0, 6.0, 90.0, 90.0, 120.0), (2.0, 2.0, 1.5), (41, 41, 31)),
}
CLASSES = (("-1", "ortho"), ("2/m (b unique)", "ortho"), ("2/m (c unique)", "ortho"),
           ("mmm", "ortho"), ("4/mmm", "tetra"), ("6/mmm", "hex"))


def _model(label: str, cell: str, seed: int = 0):
    """λ_G: the model averaged over G's operations on h, k, l (analytic), σ."""
    lat, span, n = CELLS[cell]
    ub = ub_from_lattice(*lat)
    metric = ub.T @ ub
    hkl = np.stack(np.meshgrid(*[np.linspace(-s, s, k) for s, k in zip(span, n)],
                               indexing="ij"))
    rng = np.random.default_rng(1000 + seed)
    waves = rng.uniform(-1.5, 1.5, size=(12, 3))
    phases = rng.uniform(0.0, 2 * math.pi, size=12)
    amps = rng.uniform(0.02, 0.05, size=12)
    table = 50.0 * rng.lognormal(0.0, 0.5, size=(9, 9, 9))

    def g(x: np.ndarray) -> np.ndarray:
        q2 = np.einsum("i...,ij,j...->...", x, metric, x)
        out = 0.05 + 0.3 * np.exp(-np.sqrt(q2) / 3.0)
        env = np.exp(-np.sqrt(q2) / 4.0)
        for w, p, a in zip(waves, phases, amps):
            out = out + a * (1.0 + np.cos(2 * math.pi * np.tensordot(w, x, 1) + p)) * env
        node = np.rint(x)
        d = x - node
        d2 = np.einsum("i...,ij,j...->...", d, metric, d)
        idx = tuple(np.clip(node[i].astype(int) + 4, 0, 8) for i in range(3))
        amp = np.where(q2 < 1e-12, 0.0, table[idx] * np.exp(-0.02 * q2))
        return out + amp * np.exp(-d2 / (2 * 0.1 ** 2))

    ops = laue_group(label).ops
    lam = sum(g(np.tensordot(np.asarray(m, dtype=float), hkl, 1)) for m in ops) / len(ops)
    return lam, np.sqrt(lam / 400.0 + 0.005 ** 2), [(-s, s) for s in span], ub, ops


def _image_mean(data: np.ndarray, vol: HKLVolume, ops) -> np.ndarray:
    """*data* averaged over its on-grid images, operation by operation (the
    Bragg sensing test's symmetrise): equivalents agree to the last bits."""
    nh, nk, nl = data.shape
    i, j, l_ = np.meshgrid(np.arange(nh), np.arange(nk), np.arange(nl), indexing="ij")
    acc = np.zeros(data.shape, dtype=data.dtype)
    cnt = np.zeros(data.shape, dtype=np.int32)
    for r, t in GridSymmetry.for_volume(vol, ops).index_ops:
        si, sj, sl = (r[a, 0] * i + r[a, 1] * j + r[a, 2] * l_ + t[a] for a in range(3))
        ok = (si >= 0) & (si < nh) & (sj >= 0) & (sj < nk) & (sl >= 0) & (sl < nl)
        acc[ok] += data[si[ok], sj[ok], sl[ok]]
        cnt += ok
    return acc / np.maximum(cnt, 1)


def known(label: str, cell: str, variant: str, seed: int = 0) -> HKLVolume:
    """A volume of class *label*: "analytic" (noise-free), "exact" (the
    symmetry average over it: bit-identical equivalents), "noisy_sym" (noise,
    then averaged image by image), "noisy" (independent noise); "_f32" in
    float32."""
    lam, sigma, ranges, ub, ops = _model(label, cell, seed)
    base, f32 = variant.removesuffix("_f32"), variant.endswith("_f32")
    dt = np.float32 if f32 else np.float64
    data = lam
    if base in ("noisy", "noisy_sym"):
        data = lam + sigma * np.random.default_rng(seed).standard_normal(lam.shape)
    data = data.astype(dt)
    if base == "noisy_sym":
        data = _image_mean(data, HKLVolume.from_arrays(data, *ranges, ub_matrix=ub), ops)
    vol = HKLVolume.from_arrays(data, *ranges, sigma=sigma.astype(dt), ub_matrix=ub)
    if base == "exact":
        symmetry_average(vol, GridSymmetry.for_volume(vol, ops))
    return vol


def _ops(label: str) -> frozenset:
    return frozenset(tuple(int(x) for x in np.asarray(m).ravel()) for m in laue_group(label).ops)


def _holds_exactly(cmp, label: str) -> None:
    """*label* is suggested as the class that holds exactly, flagged; every
    class it contains holds exactly, the others are not judged."""
    assert cmp.suggestion == label
    assert cmp.suggested_by == {"all": label, "diffuse": label}
    assert cmp.exact["class"] == label and cmp.exact["tau"] == EXACT
    assert 0.0 <= cmp.exact["r_int"] <= EXACT
    assert cmp.reason.startswith(f"{label} holds exactly: R_int ")
    assert "over the measured voxels, below any counting noise" in cmp.reason
    assert f"averaged over {label}, R_int cannot show" in cmp.exact["flag"]
    assert all(r["cannot_judge"] == "exact" and not r["tells_apart"]
               for r in cmp.readings.values())
    assert cmp.common["suggestion"] is None and cmp.common["flag"] is None
    top = _ops(label)
    for c in cmp.candidates:
        for reading in ("all", "diffuse", "common_all", "common_diffuse"):
            v = getattr(c, f"verdict_{reading}")
            if _ops(c.label) <= top:
                assert v.exact and v.supported and v.judged and not v.rises, (c.label, reading)
            else:
                assert not v.judged and not v.supported and not v.exact, (c.label, reading)
        if _ops(c.label) <= top:
            assert c.all.r_int <= EXACT
        else:
            # The classes above it break it by far more than the floor.
            assert c.all.r_int > 1e-3


# ---------------------------------------------------------------------------
# The volume THY-86 was seen on
# ---------------------------------------------------------------------------
def test_the_bragg_sensing_volume_symmetrised_over_mmm_is_mmm_in_float64():
    # 1-2 ulp between equivalents (the flips summed in another order): the rule
    # gave 2/m (c unique) on them, mmm's residue 1.9x -1's.
    vol = thin(gauss(0.8, 0.8), cell=(4.5, 5.0, 5.6), symmetrise=True)
    cmp = compare_laue_classes(vol)
    _holds_exactly(cmp, "mmm")
    assert 0 < cmp.exact["r_int"] < 1e-15


def test_the_same_volume_symmetrised_in_float32_is_mmm():
    # Averaged in float32, the equivalents differ by a float32 ulp: R_int ~1e-8.
    raw = thin(gauss(0.8, 0.8), cell=(4.5, 5.0, 5.6))
    d = raw.data.astype(np.float32)
    d = sum(d[::a, ::b, ::c] for a in (1, -1) for b in (1, -1) for c in (1, -1)) / np.float32(8)
    vol = HKLVolume.from_arrays(d, (raw.h_axis[0], raw.h_axis[-1]),
                                (raw.k_axis[0], raw.k_axis[-1]),
                                (raw.l_axis[0], raw.l_axis[-1]), ub_matrix=raw.ub_matrix)
    cmp = compare_laue_classes(vol)
    _holds_exactly(cmp, "mmm")
    assert 0 < cmp.exact["r_int"] < 1e-7


def test_the_browser_bridge_reads_the_volume_in_float32_as_mmm(tmp_path):
    # The browser's float32 collapses the float64 file's equivalents to the same
    # value: R_int 0, which gave "no meaningful preference".
    work = tmp_path / "work"
    (work / "raw").mkdir(parents=True)
    nebula3d.save(thin(gauss(0.8, 0.8), cell=(4.5, 5.0, 5.6), symmetrise=True),
                  work / "raw" / "thy86_mmm.nxs")
    laue.clear_cache()
    webbridge.setup(workdir=str(work))
    out = json.loads(webbridge.volume_laue_compare_json("thy86-mmm.raw", "{}"))
    assert out["suggestion"] == "mmm"
    assert out["exact"]["class"] == "mmm" and out["exact"]["r_int"] == 0.0
    assert out["reason"] == (
        "mmm holds exactly: R_int 0 ≤ 1e-6 over the measured voxels, below any counting noise, "
        "so the data are already symmetrised over mmm or noise-free.")
    assert out["exact"]["flag"] == (
        "mmm's equivalents agree beyond any counting noise: if the data were averaged over mmm, "
        "R_int cannot show the sample's own class. Classes above mmm are not judged.")
    assert all(c["verdict"]["all"]["exact"] for c in out["candidates"])
    assert "holds exactly" in out["rule"]["text"]


# ---------------------------------------------------------------------------
# Known truth: exact data give their class, noisy data keep the rule's answer
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("variant", ["analytic", "analytic_f32", "exact", "exact_f32",
                                     "noisy_sym", "noisy_sym_f32"])
@pytest.mark.parametrize(("label", "cell"), CLASSES)
def test_data_that_hold_their_class_exactly_suggest_it(label, cell, variant):
    cmp = compare_laue_classes(known(label, cell, variant))
    _holds_exactly(cmp, label)
    if variant == "exact_f32":
        # One mean written to every member, bit-identical, and summed exactly
        # in float64: R_int 0 (in float64 only the orbit mean's own rounding).
        assert cmp.exact["r_int"] == 0.0
    elif not variant.endswith("_f32"):
        assert cmp.exact["r_int"] < 1e-13


@pytest.mark.parametrize(("label", "cell"), CLASSES)
def test_noisy_data_keep_the_rules_answer_and_numbers(label, cell, monkeypatch):
    vol = known(label, cell, "noisy")
    cmp = compare_laue_classes(vol)
    assert cmp.suggestion == label
    assert cmp.exact["class"] is None and cmp.exact["flag"] is None
    assert not any(getattr(c, f"verdict_{r}").exact for c in cmp.candidates
                   for r in ("all", "diffuse", "common_all", "common_diffuse"))
    # With the floor switched off the comparison is the rule's alone: the
    # same table, verdicts, suggestion and reason, number for number.
    monkeypatch.setattr(lc, "EXACT", -1.0)
    off = compare_laue_classes(vol).to_dict()
    on = cmp.to_dict()
    for key in ("candidates", "isotropic", "readings", "suggestion", "suggested_by", "reason",
                "disagreement", "notes", "bootstrap", "common"):
        assert on[key] == off[key], key


def test_near_the_floor_nothing_holds_exactly_and_the_data_stay_undecided():
    # Counting noise of 5e-6 about a constant: R_int a few 1e-6, just above the
    # floor. Nothing holds exactly, the rule applies, and whole |Q| shells agree
    # within the noise: no class can be preferred.
    n = 41
    rng = np.random.default_rng(3)
    data = 1.0 + 5e-6 * rng.standard_normal((n, n, n))
    vol = HKLVolume.from_arrays(data, (-2.0, 2.0), (-2.0, 2.0), (-2.0, 2.0),
                                sigma=np.full((n, n, n), 5e-6),
                                ub_matrix=ub_from_lattice(4.5, 5.0, 5.6))
    cmp = compare_laue_classes(vol)
    assert min(c.all.r_int for c in cmp.candidates) > EXACT
    assert cmp.exact["class"] is None
    assert cmp.suggestion is None and cmp.reason.startswith("No meaningful preference")


# ---------------------------------------------------------------------------
# A reference at exactly 0
# ---------------------------------------------------------------------------
def _reading(ratio: float) -> Reading:
    return Reading(r_int=ratio * 0.5, noise=0.5, ratio=ratio, ratio_se=0.01, orbits=100,
                   voxels=200, pairs=100)


def _candidate(label: str, ratio: float, subgroups: list[str]) -> Candidate:
    g = laue_group(label)
    c = Candidate(label=label, generators=g.generators, group=g, metric_change=None,
                  subgroups=subgroups)
    c.all = _reading(ratio)
    return c


def test_any_disagreement_rises_against_a_reference_at_zero():
    # Exactly 0 is no counting noise: a class that disagrees at all is not
    # "within the noise" of it (before THY-86 it never rose).
    assert lc._rises(_reading(0.4), _reading(0.0), 0.1, 2.0) == (True, None, None)
    assert lc._rises(_reading(0.0), _reading(0.0), 0.1, 2.0) == (False, None, None)
    v = judge([_candidate("-1", 0.0, []), _candidate("2/m (c unique)", 0.4, ["-1"])], "all")
    assert v["-1"].supported
    assert v["2/m (c unique)"].rises and not v["2/m (c unique)"].supported


def test_shells_that_disagree_tell_the_classes_apart_from_a_class_at_zero():
    # Before THY-86 a lowest class at 0 made every reading "within the noise".
    cands = [_candidate("-1", 0.0, []), _candidate("2/m (c unique)", 0.4, ["-1"])]
    apart, rise, why = lc._tells_apart(cands, _reading(0.3), "all", 0.1, 2.0)
    assert apart and rise is None and why is None
    still, _, _ = lc._tells_apart(cands, _reading(0.0), "all", 0.1, 2.0)
    assert not still
