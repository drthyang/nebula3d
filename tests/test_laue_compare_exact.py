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
    EXACT_ORBITS,
    EXACT_RHO,
    Candidate,
    Reading,
    compare_laue_classes,
    judge,
)
from nebula3d.core import HKLVolume
from nebula3d.server import laue
from nebula3d.symmetry import GridSymmetry, laue_group, symmetry_average
from nebula3d.utils import ub_from_lattice
from tests.bragg_volumes import gauss, thin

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
    assert cmp.reason.startswith(f"{label} holds exactly: over the measured voxels R_int ")
    assert " ≤ 1e-6 and x_noise " in cmp.reason
    assert " ≤ 0.01, below any counting noise, " in cmp.reason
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
        "mmm holds exactly: over the measured voxels R_int 0 ≤ 1e-6 and x_noise 0 ≤ 0.01, below "
        "any counting noise, so the data are already symmetrised over mmm or noise-free.")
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
    elif variant == "noisy_sym_f32" and label != "-1":
        # Averaged in float32 image by image: not bit-identical, the residue a
        # float32 rounding (-1's two images add the same either way round).
        assert 0.0 < cmp.exact["r_int"] < 1e-7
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


@pytest.mark.parametrize("extent, pairs, suggestion", [
    (0, 0, None), (0.25, 2, None), (0.5, 5, "mmm"),
])
def test_friedel_pairs_need_two_blocks_to_judge(extent, pairs, suggestion):
    vol = known("mmm", "ortho", "noisy")
    h, k, l_ax = np.ix_(vol.h_axis, vol.k_axis, vol.l_axis)
    vol.mask[:] = (h >= 0) & (k >= 0) & (l_ax >= -extent)
    cmp = compare_laue_classes(vol)
    friedel = cmp.candidate("-1").all
    assert friedel.pairs == pairs
    assert cmp.suggestion == suggestion
    if suggestion is None:
        assert cmp.reason == "Too few pairs to judge."
        assert friedel.ratio_se is None
        if pairs:
            assert friedel.ratio_se_orbits > 0
        assert cmp.suggested_by == {"all": None, "diffuse": None}
        assert not any(c.verdict_all.judged for c in cmp.candidates)
        assert cmp.common["suggestion"] is None
    else:
        assert friedel.ratio_se > 0


def test_one_diffuse_pair_leaves_the_full_reading_to_judge():
    vol = known("mmm", "ortho", "noisy", seed=2)
    vol.mask[:] = (vol.h_axis[:, None, None] > 0) | lc.bragg_neighbourhood(vol, radius_q=0.22)[0]
    vol.mask[15, 15, 15] = True  # The diffuse mate of (0.5, 0.5, 0.5).
    cmp = compare_laue_classes(vol)
    friedel = cmp.candidate("-1")
    assert (friedel.all.pairs, friedel.diffuse.pairs) == (1099, 1)
    assert friedel.all.ratio_se > 0 and friedel.diffuse.ratio_se is None
    assert cmp.suggestion == "mmm"
    assert cmp.suggested_by == {"all": "mmm", "diffuse": None}
    assert cmp.common["suggestion"] == "mmm"
    assert cmp.readings["diffuse"]["cannot_judge"] == (
        "fewer than two blocks contain pairs for the lowest class")
    assert not any(c.verdict_diffuse.judged for c in cmp.candidates)


def test_floor_margin_noise_a_few_times_the_floor_is_not_exact():
    # Counting noise of 5e-6 about a constant: R_int a few 1e-6, above the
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


def _mmm_with_noise(s: float, sigma_share: float, dtype) -> HKLVolume:
    """The mmm model with relative noise *s*, σ given as *sigma_share* of the
    intensity: R_int is about 0.56 s (-1) to 0.72 s (mmm), ρ about s / share."""
    lam, _, ranges, ub, _ = _model("mmm", "ortho")
    data = lam * (1 + s * np.random.default_rng(7).standard_normal(lam.shape))
    return HKLVolume.from_arrays(data.astype(dtype), *ranges,
                                 sigma=(sigma_share * lam).astype(dtype), ub_matrix=ub)


@pytest.mark.parametrize("dtype", [np.float64, np.float32])
@pytest.mark.parametrize("s", [1.2e-6, 1.5e-6, 1.9e-6])
def test_counting_noise_of_a_millionth_is_noise_for_the_rule(s, dtype):
    # Noise of 1-2 ppm with σ to match: R_int straddles 1e-6 (at 1.5e-6 the
    # small orbits fall below it, mmm's not: by R_int alone 2/m (b) held
    # exactly), but ρ is 0.99: counting noise, not agreement beyond it. The
    # rule reads it and finds mmm.
    cmp = compare_laue_classes(_mmm_with_noise(s, s, dtype))
    assert min(c.all.ratio for c in cmp.candidates) > EXACT_RHO
    assert cmp.exact["class"] is None and cmp.suggestion == "mmm"


@pytest.mark.parametrize("dtype", [np.float64, np.float32])
def test_a_pair_straddling_the_r_int_floor(dtype):
    # σ a thousand times the noise (ρ about 1e-3): at s = 1.2e-6 every class is
    # at R_int ≤ 1e-6 and mmm holds exactly; at 1.9e-6 none is, and the rule
    # finds mmm.
    below = compare_laue_classes(_mmm_with_noise(1.2e-6, 1.2e-3, dtype))
    above = compare_laue_classes(_mmm_with_noise(1.9e-6, 1.9e-3, dtype))
    assert max(c.all.r_int for c in below.candidates) <= EXACT
    _holds_exactly(below, "mmm")
    assert min(c.all.r_int for c in above.candidates) > EXACT
    assert above.exact["class"] is None and above.suggestion == "mmm"


@pytest.mark.parametrize("dtype", [np.float64, np.float32])
def test_a_pair_straddling_the_rho_floor(dtype):
    # R_int below 1e-6 in both (noise 1e-6): with σ 200 ppm ρ is 5e-3 and mmm
    # holds exactly; with σ 50 ppm ρ is 2e-2, above 1e-2, and the rule decides.
    below = compare_laue_classes(_mmm_with_noise(1e-6, 2e-4, dtype))
    above = compare_laue_classes(_mmm_with_noise(1e-6, 5e-5, dtype))
    assert max(c.all.ratio for c in below.candidates) <= EXACT_RHO
    _holds_exactly(below, "mmm")
    assert max(c.all.r_int for c in above.candidates) <= EXACT
    assert min(c.all.ratio for c in above.candidates) > EXACT_RHO
    assert above.exact["class"] is None and above.suggestion == "mmm"


@pytest.mark.parametrize("cell", ["tetra", "hex"])
@pytest.mark.parametrize("dtype", [np.float64, np.float32])
def test_isotropic_data_with_noise_are_a_genuine_tie_and_stay_undecided(cell, dtype):
    # A diffuse that depends on |Q| alone, with counting noise: every class
    # holds it within the noise, and so do whole |Q| shells. No class may be
    # forced: no meaningful preference, nothing held exactly.
    lat, span, n = CELLS[cell]
    ub = ub_from_lattice(*lat)
    axes = [np.linspace(-s, s, k) for s, k in zip(span, n)]
    hkl = np.stack(np.meshgrid(*axes, indexing="ij"))
    q = np.sqrt(np.einsum("i...,ij,j...->...", hkl, ub.T @ ub, hkl))
    lam = 0.05 + 0.3 * np.exp(-q / 3.0) + 0.1 * np.exp(-((q - 2.0) / 0.3) ** 2)
    sigma = np.sqrt(lam / 400.0 + 0.005 ** 2)
    data = lam + sigma * np.random.default_rng(11).standard_normal(lam.shape)
    vol = HKLVolume.from_arrays(data.astype(dtype), *[(-s, s) for s in span],
                                sigma=sigma.astype(dtype), ub_matrix=ub)
    cmp = compare_laue_classes(vol)
    assert cmp.exact["class"] is None
    assert cmp.suggestion is None and cmp.reason.startswith("No meaningful preference")


# ---------------------------------------------------------------------------
# The floor in every reading
# ---------------------------------------------------------------------------
def _exact_diffuse_noisy_bragg(drop: float = 0.0) -> HKLVolume:
    """The exact mmm volume with 2 % noise only within 0.06 r.l.u. of the
    Bragg nodes (the review's case): the diffuse holds mmm to the last bit
    (-1 and the 2/m read 0 there), the full reading does not; *drop* of the
    voxels unmeasured, so the common subset is not the whole."""
    vol = known("mmm", "ortho", "exact")
    d = vol.data.copy()
    h, k, l_ = np.meshgrid(vol.h_axis, vol.k_axis, vol.l_axis, indexing="ij")
    near = ((np.abs(h - np.rint(h)) < 0.06) & (np.abs(k - np.rint(k)) < 0.06)
            & (np.abs(l_ - np.rint(l_)) < 0.06))
    rng = np.random.default_rng(2)
    d[near] *= 1 + 0.02 * rng.standard_normal(int(near.sum()))
    s = np.array(vol.sigma, copy=True)
    gone = rng.random(d.shape) < drop
    d[gone], s[gone] = 0.0, 0.0
    out = HKLVolume.from_arrays(d, (vol.h_axis[0], vol.h_axis[-1]),
                                (vol.k_axis[0], vol.k_axis[-1]),
                                (vol.l_axis[0], vol.l_axis[-1]), sigma=s, ub_matrix=vol.ub_matrix)
    out.mask[gone] = False
    return out


def test_residue_against_a_diffuse_reference_at_zero_is_no_rise():
    # The first build of THY-86 counted mmm's 6e-17 of diffuse residue against
    # -1's 0 as a rise, with no z-test: 2/m (c unique), flagged. origin/main and
    # now: mmm, unflagged.
    cmp = compare_laue_classes(_exact_diffuse_noisy_bragg())
    assert cmp.exact["class"] is None
    assert cmp.suggestion == "mmm" and cmp.disagreement is None
    mmm = cmp.candidate("mmm")
    assert mmm.diffuse.r_int <= EXACT and mmm.all.r_int > 1e-4
    assert mmm.verdict_diffuse.supported and not mmm.verdict_diffuse.rises


def test_residue_against_a_common_subset_reference_at_zero_is_no_rise():
    # The same with a fifth of the voxels unmeasured: on the common subset's
    # diffuse -1 and the 2/m read 0 and mmm 3e-17. The first build gave -1,
    # flagged twice; origin/main and now: mmm, no flag.
    cmp = compare_laue_classes(_exact_diffuse_noisy_bragg(drop=0.2))
    assert cmp.common["share"] < 1.0
    assert cmp.suggestion == "mmm" and cmp.disagreement is None
    assert cmp.common["suggestion"] == "mmm" and cmp.common["flag"] is None
    mmm = cmp.candidate("mmm")
    assert mmm.common_diffuse.r_int <= EXACT
    assert mmm.verdict_common_diffuse.supported and not mmm.verdict_common_diffuse.rises


# ---------------------------------------------------------------------------
# Constant, empty and partly unmeasured volumes
# ---------------------------------------------------------------------------
def test_a_constant_volume_holds_every_class_exactly_and_an_empty_one_none():
    n = 31
    ub = ub_from_lattice(4.5, 4.5, 6.0)
    one = compare_laue_classes(HKLVolume.from_arrays(np.full((n, n, n), 1.0), (-2.0, 2.0),
                                                     (-2.0, 2.0), (-2.0, 2.0), ub_matrix=ub))
    # Every class reads 0: the largest, flagged (whether data exactly isotropic
    # should rather give no preference is open, THY-86 review).
    _holds_exactly(one, "4/mmm")
    assert one.exact["r_int"] == 0.0
    zero = compare_laue_classes(HKLVolume.from_arrays(np.zeros((n, n, n)), (-2.0, 2.0),
                                                      (-2.0, 2.0), (-2.0, 2.0), ub_matrix=ub))
    # Σ|I| = 0: no R_int at all, so nothing holds exactly, and nothing is suggested.
    assert all(c.all.r_int is None for c in zero.candidates)
    assert zero.exact["class"] is None and zero.suggestion is None


@pytest.mark.parametrize("variant", ["exact", "exact_f32"])
def test_unmeasured_and_nan_voxels_leave_the_exact_class(variant):
    vol = known("mmm", "ortho", variant)
    rng = np.random.default_rng(5)
    gone = rng.random(vol.data.shape) < 0.15
    nan = ~gone & (rng.random(vol.data.shape) < 0.02)
    vol.mask[gone] = False
    vol.data[gone] = 0.0
    vol.data[nan] = np.nan
    cmp = compare_laue_classes(vol)
    _holds_exactly(cmp, "mmm")
    assert cmp.measured == int((~gone & ~nan).sum())


# ---------------------------------------------------------------------------
# A reference at exactly 0
# ---------------------------------------------------------------------------
def _reading(ratio: float, nonzero: int = 100) -> Reading:
    return Reading(r_int=ratio * 0.5, noise=0.5, ratio=ratio, ratio_se=0.01, orbits=100,
                   voxels=200, pairs=100, nonzero=nonzero)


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
    # ... but rounding residue at the floor is no disagreement, in any reading.
    residue = Reading(r_int=1e-17, noise=0.5, ratio=2e-17, ratio_se=0.0, orbits=100,
                      voxels=200, pairs=100, nonzero=100)
    assert lc._rises(residue, _reading(0.0), 0.1, 2.0)[0] is False
    assert lc._rises(residue, Reading(r_int=1e-18, noise=0.5, ratio=2e-18, ratio_se=0.0,
                                      orbits=100, voxels=200, pairs=100, nonzero=100),
                     0.1, 2.0)[0] is False
    # A reference at 0 on fewer than 32 orbits with intensity may agree by
    # chance: nothing rises against it (the rule as before THY-86).
    assert lc._rises(_reading(0.4), _reading(0.0, EXACT_ORBITS - 1), 0.1, 2.0)[0] is False
    assert lc._rises(_reading(0.4), _reading(0.0, EXACT_ORBITS), 0.1, 2.0)[0] is True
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
    few = [_candidate("-1", 0.0, []), _candidate("2/m (c unique)", 0.4, ["-1"])]
    few[0].all = _reading(0.0, EXACT_ORBITS - 1)
    assert not lc._tells_apart(few, _reading(0.3), "all", 0.1, 2.0)[0]


def test_an_unbounded_rise_reads_infinity_in_the_reason():
    # mmm disagrees on the diffuse, where -1 and 2/m (c) agree to the last bit:
    # its rise against -1's 0 is unbounded, written ∞ (not "–").
    def cand(label, subgroups, all_ratio, dif_r_int, dif_ratio):
        c = _candidate(label, all_ratio, subgroups)
        c.diffuse = Reading(r_int=dif_r_int, noise=0.5, ratio=dif_ratio, ratio_se=0.01,
                            orbits=100, voxels=200, pairs=100, nonzero=100)
        return c

    cands = [cand("-1", [], 1.0, 0.0, 0.0), cand("2/m (c unique)", ["-1"], 1.0, 0.0, 0.0),
             cand("mmm", ["-1", "2/m (c unique)"], 1.02, 0.02, 0.4)]
    shells = _reading(5.0)
    cmp = lc.LaueComparison(candidates=cands, refused=[],
                            isotropic={"all": shells, "diffuse": shells}, bragg={},
                            measured=200, sigma_estimated=False)
    lc._suggest(cmp)
    assert cmp.suggestion == "2/m (c unique)"
    mmm = cmp.candidate("mmm").verdict_diffuse
    assert mmm.rises and mmm.rise is None
    assert "; mmm rose ∞× against -1 on the diffuse." in cmp.reason


# ---------------------------------------------------------------------------
# What only looks exact: dilution, and chance agreement on few orbits
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("pedestal", [1e5, 1e6, 1e7])
def test_a_pedestal_with_sigma_given_does_not_pass_for_agreement(pedestal):
    # mmm data with counting noise on a tetragonal cell, plus a constant: R_int
    # falls below 1e-6 (it is divided by Σ|I|), ρ stays at the noise (0.99).
    lam, sigma, ranges, ub, _ = _model("mmm", "tetra")
    data = lam + sigma * np.random.default_rng(1).standard_normal(lam.shape)
    cmp = compare_laue_classes(HKLVolume.from_arrays(data + pedestal, *ranges, sigma=sigma,
                                                     ub_matrix=ub))
    assert max(c.all.r_int for c in cmp.candidates) <= EXACT
    assert cmp.exact["class"] is None and cmp.suggestion == "mmm"


@pytest.mark.parametrize("level", [1e8, 1e10])
def test_saturated_peaks_with_sigma_given_do_not_pass_for_agreement(level):
    # 2/m (c unique) data with noise, 216 voxels around (±1, ±1, ±1) clipped to
    # one value: R_int over the measured voxels falls below 1e-6, ρ does not.
    lam, sigma, ranges, ub, _ = _model("2/m (c unique)", "ortho")
    data = lam + sigma * np.random.default_rng(4).standard_normal(lam.shape)
    h, k, l_ = np.meshgrid(*[np.linspace(a, b, n) for (a, b), n in zip(ranges, lam.shape)],
                           indexing="ij")
    sat = ((np.abs(np.abs(h) - 1) < 0.15) & (np.abs(np.abs(k) - 1) < 0.15)
           & (np.abs(np.abs(l_) - 1) < 0.15))
    data[sat] = level
    cmp = compare_laue_classes(HKLVolume.from_arrays(data, *ranges, sigma=sigma, ub_matrix=ub))
    assert int(sat.sum()) == 216
    assert cmp.candidate("mmm").all.r_int <= EXACT
    assert cmp.exact["class"] is None and cmp.suggestion == "2/m (c unique)"


def _pairs_only(values, n: int = 21) -> HKLVolume:
    """Only the Friedel pairs of len(*values*) voxels measured, each pair at
    its value, in distinct mmm orbits off the mirrors (so every class compares
    one orbit per pair), counts: σ estimated."""
    rng = np.random.default_rng(len(values))
    c = n // 2
    picks: set[tuple[int, int, int]] = set()
    while len(picks) < len(values):
        picks.add(tuple(int(x) for x in rng.integers(c + 1, n, size=3)))
    data = np.zeros((n, n, n))
    mask = np.zeros((n, n, n), dtype=bool)
    for (i, j, l_), v in zip(sorted(picks), values):
        for a, b, d in ((i, j, l_), (n - 1 - i, n - 1 - j, n - 1 - l_)):
            data[a, b, d] = v
            mask[a, b, d] = True
    vol = HKLVolume.from_arrays(data, (-1.0, 1.0), (-1.0, 1.0), (-1.0, 1.0),
                                ub_matrix=ub_from_lattice(4.5, 5.0, 5.6))
    vol.mask[:] = mask
    return vol


def test_counts_that_agree_by_chance_on_few_orbits_fall_back_to_the_rule():
    # Poisson counts of mean 0.3 on five measured Friedel pairs, as about one
    # draw in fifty gives them: 1, 0, 0, 0, 1, each pair equal. Every R_int is
    # 0, but on two orbits with counts that is chance: the rule decides, and
    # it cannot.
    cmp = compare_laue_classes(_pairs_only([1, 0, 0, 0, 1]))
    assert all(c.all.r_int == 0.0 and c.all.nonzero == 2 for c in cmp.candidates)
    assert cmp.exact["class"] is None
    assert cmp.suggestion is None and cmp.reason.startswith("No meaningful preference")


def test_thirty_two_orbits_with_intensity_hold_exactly_and_thirty_one_do_not():
    values = np.arange(1, EXACT_ORBITS + 1, dtype=float)
    held = compare_laue_classes(_pairs_only(values))
    assert all(c.all.nonzero == EXACT_ORBITS for c in held.candidates)
    _holds_exactly(held, "mmm")
    short = compare_laue_classes(_pairs_only(values[:-1]))
    assert all(c.all.nonzero == EXACT_ORBITS - 1 and c.all.r_int == 0.0
               for c in short.candidates)
    assert short.exact["class"] is None and short.suggestion is None


def test_the_reason_writes_x_noise_as_the_pilots_table_does():
    # Two decimals, trailing zeros dropped, as compare_laue_classes' x_noise (r2).
    assert [lc._x_noise(x) for x in (0.0, 6e-17, 0.004, 0.0051, 0.01, 0.1, 1.234)] == [
        "0", "0", "0", "0.01", "0.01", "0.1", "1.23"]
