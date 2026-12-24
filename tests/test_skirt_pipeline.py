# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""The skirt is log-only, once at the first integer profile learning."""

import dataclasses
import json

import numpy as np
import pytest
from scipy.special import erf

import nebula3d
from nebula3d import pipeline
from nebula3d.analysis.bragg import BraggRemover, Detection, _BraggProfile, _PeakPunch
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.modulation import Modulation
from nebula3d.validation.same_bits import compare


@pytest.fixture(scope="module")
def volume():
    return synthetic_lattice()


@pytest.mark.parametrize("mode", ["integer", "both", "search", "auto"])
@pytest.mark.parametrize("footprint", ["own", "profile", "tail", "ellipsoid"])
def test_pipeline_logs_once_and_leaves_every_output_alone(volume, mode, footprint, monkeypatch):
    p = pipeline.PunchParams(mode=mode, punch_footprint=footprint)
    lines = []
    before = {k: v.tobytes() for k, v in vars(volume).items() if isinstance(v, np.ndarray)}
    enabled = pipeline.punch_bragg_output(volume, p, progress=lambda *a: lines.append(a[-1]))
    readings = [line for line in lines if line.startswith("skirt reading")]
    expected = mode in {"integer", "both"} and footprint != "ellipsoid"
    assert len(readings) == int(expected)
    if expected:
        assert readings[0].startswith("skirt reading, 0.25 Å⁻¹")
        i = lines.index(readings[0])
        assert lines[i - 1].startswith({"own": "own-width", "profile": "profile-matched",
                                       "tail": "tail-following"}[footprint] + " punch:")
    real = BraggRemover._learn_profile

    def disabled(self, vol, peaks, **kw):
        kw.pop("skirt_log", None)
        return real(self, vol, peaks, **kw)

    monkeypatch.setattr(BraggRemover, "_learn_profile", disabled)
    disabled_lines = []
    off = pipeline.punch_bragg_output(volume, p,
                                     progress=lambda *a: disabled_lines.append(a[-1]))
    assert not any(line.startswith("skirt reading") for line in disabled_lines)
    for name in ("data", "mask", "sigma"):
        a, b = getattr(enabled.volume, name), getattr(off.volume, name)
        assert a.dtype == b.dtype and a.tobytes() == b.tobytes()
    for name in ("punched", "round2"):
        a, b = getattr(enabled, name), getattr(off, name)
        assert (a is None and b is None) or a.tobytes() == b.tobytes()
    assert json.dumps(enabled.profile, sort_keys=True) == json.dumps(off.profile, sort_keys=True)
    assert before == {k: v.tobytes() for k, v in vars(volume).items()
                      if isinstance(v, np.ndarray)}


@pytest.mark.parametrize("guard", [None, 0.12, 0.2])
def test_tail_summary_says_declared_guard(volume, guard):
    lines = []
    pipeline.punch_bragg_output(
        volume, pipeline.PunchParams(mode="integer", punch_footprint="tail",
                                     integer_h_guard_hkl=guard),
        modulation=Modulation.parse({"k": "1/3, 0, 0", "form": "planes"}),
        progress=lambda *a: lines.append(a[-1]))
    summary = next(line for line in lines if line.startswith("tail-following punch:"))
    end = "off" if guard is None else f"±{guard:g} r.l.u."
    assert summary.endswith(f"; H guard {end} (modulation declared)")


def test_tail_summary_without_profile():
    lines = []
    pipeline.punch_bragg_output(
        demo_volume(9), pipeline.PunchParams(mode="integer", punch_footprint="tail"),
        progress=lambda *a: lines.append(a[-1]))
    assert ("tail-following punch: too few bright peaks to learn the Bragg "
            "profile; every peak gets the ellipsoid punch") in lines


def test_tail_summary_exact_words_without_modulation():
    lines = []
    log = pipeline._PunchLog(lambda *a: lines.append(a[-1]),
                             pipeline.PunchParams(mode="integer", punch_footprint="tail"), None)
    profile = _BraggProfile(np.array([1., 2., 3.]), np.array([0., 0.5]),
                            np.zeros((3, 3, 2)), (134, 133, 133))
    log.detected(Detection([], 1.0, profile, {}, {}, None, 0, 0))
    assert lines[-1] == ("tail-following punch: Bragg profile learned from 400 peaks in "
                         "3 |Q| range(s); H guard off (no modulation declared)")


def test_saved_pipeline_outputs_and_stage_records_are_identical(tmp_path, monkeypatch):
    inp = tmp_path / "synthetic.nxs"
    nebula3d.save(synthetic_lattice(), inp)
    p = pipeline.PipelineParams(rings_enabled=False, flatten_enabled=False,
                                punch=pipeline.PunchParams(mode="both"))
    lines = []
    stages = ("punch", "backfill", "pdf")
    pipeline.run_pipeline(inp, p, proc_dir=tmp_path / "on", stages=stages,
                          progress=lambda *a: lines.append(a[-1]))
    assert sum(line.startswith("skirt reading") for line in lines) == 1
    real = BraggRemover._learn_profile

    def disabled(self, vol, peaks, **kw):
        kw.pop("skirt_log", None)
        return real(self, vol, peaks, **kw)

    monkeypatch.setattr(BraggRemover, "_learn_profile", disabled)
    pipeline.run_pipeline(inp, dataclasses.replace(p), proc_dir=tmp_path / "off", stages=stages)
    result = compare(tmp_path / "on", tmp_path / "off")
    assert result.verdict == "identical", result.report()


def synthetic_lattice(n=121, extent=3.0, halo=0.04, kind="even"):
    """Narrow isotropic peaks on flat, noisy diffuse; no measured data."""
    ax = np.linspace(-extent, extent, n)
    data = 1 + np.random.default_rng(72).normal(0, 0.01, (n, n, n))
    half = int(np.ceil(0.5 / (ax[1] - ax[0])))
    bound = int(extent) - 1
    for node in np.ndindex(*([2 * bound + 1] * 3)):
        c = np.asarray(node) - bound
        if not np.any(c):
            continue
        ix = [int(np.argmin(np.abs(ax - v))) for v in c]
        sl = tuple(slice(i - half, i + half + 1) for i in ix)
        grids = np.meshgrid(*(ax[s] - v for s, v in zip(sl, c)), indexing="ij")
        r = np.sqrt(sum(g**2 for g in grids))
        amp = 80 + (13 * c[0] + 7 * c[1] + 3 * c[2]) % 11 * 4
        shape = np.ones_like(r)
        if kind == "rod":
            shape = np.exp(-0.5 * (grids[0]**2 + grids[1]**2) / 0.03**2)
        elif kind == "plane":
            shape = np.exp(-0.5 * grids[2]**2 / 0.03**2)
        elif kind == "missing-phi":
            # Azimuth is (-k,h,0), with y at either pole.
            phi = np.array([-c[1], c[0], 0.], float)
            if not phi.any():
                phi[1] = 1
            phi /= np.linalg.norm(phi)
            across = sum(g * v for g, v in zip(grids, phi))
            shape = np.exp(-0.5 * across**2 / 0.03**2)
        elif kind == "plus-rho":
            along = sum(g * v for g, v in zip(grids, c)) / np.linalg.norm(c)
            shape = 0.5 * (1 + erf(along / (np.sqrt(2) * 0.025)))
        elif kind == "one-bright":
            shape *= np.array_equal(c, [1, 1, 0])
            if shape.any():
                amp = 1000
        elif kind == "absolute":
            # Same halo height, very different core amplitudes. One extreme core
            # drives the amplitude fit down, without any |Q| growth in the halo.
            amp = 10000 if np.array_equal(c, [2, 2, 2]) else amp
        skirt_amp = 100 * halo if kind == "absolute" else amp * halo
        data[sl] += (amp * np.exp(-0.5 * (r / 0.025)**2)
                     + skirt_amp * shape * np.exp(-r / 0.1) * (r <= 0.5))
    return HKLVolume.from_arrays(data, (-extent, extent), (-extent, extent),
                                 (-extent, extent), ub_matrix=np.eye(3),
                                 sigma=np.full(data.shape, 0.01))


@pytest.mark.parametrize("halo", [0.0, 0.04])
def test_real_stacking_reads_planted_skirt_and_original_scatter(halo, monkeypatch):
    from nebula3d.analysis.skirt import Skirt

    vol = synthetic_lattice(halo=halo)
    readings, scatters = [], []
    real = Skirt.finish
    original_scatter = BraggRemover._diffuse_scatter(
        *BraggRemover._q_shell_stats(vol, BraggRemover().search_q_step)[2:])

    def capture(self, profile, which, scatter):
        def value():
            scatters.append(scatter())
            return scatters[-1]
        result = real(self, profile, which, value)
        readings.append(result)
        return result

    monkeypatch.setattr(Skirt, "finish", capture)
    pipeline.punch_bragg_output(vol, pipeline.PunchParams(mode="both"))
    assert len(readings) == 1 and readings[0].reason is None
    assert scatters == [original_scatter]
    if halo == 0:
        assert abs(readings[0].steady) < 0.2 and abs(readings[0].total) < 0.2
    else:
        # Independent scale estimate: the first 100 are mostly the brighter
        # planted amplitudes (~104). The exact voxel means have their own test.
        hand = halo * 104 * np.exp(-2.5) / original_scatter
        assert readings[0].steady == pytest.approx(hand, rel=0.1)


def test_long_axis_neighbours_are_not_a_skirt_even_when_not_detected():
    axes = (np.linspace(-40, 40, 641), np.linspace(-1, 1, 41), np.linspace(-1, 1, 41))
    ub = np.diag([0.25, 1, 1])
    data = 1 + np.random.default_rng(4).normal(0, 0.01, (641, 41, 41))
    nodes = [h for h in range(-35, 36) if abs(h) >= 5]
    for h in nodes:
        # Every neighbouring node carries a narrow Gaussian, no halo.
        radial = np.exp(-0.5 * ((axes[0] - h) * 0.25 / 0.025)**2)
        across = np.exp(-0.5 * (axes[1] / 0.025)**2)
        data += 100 * radial[:, None, None] * across[None, :, None] * across[None, None, :]
    vol = HKLVolume.from_arrays(data, (-40, 40), (-1, 1), (-1, 1), ub_matrix=ub)
    # Only alternate nodes were detected. The reading must still exclude the
    # undetected odd nodes at ±.25 Q; the stack's ownership test cannot do so.
    peaks = []
    for h in nodes:
        if h % 2:
            continue
        ih = int(np.argmin(np.abs(axes[0] - h)))
        peaks.append(_PeakPunch(ih, 20, 20, float(data[ih, 20, 20]), (h, 0, 0),
                                source_node_hkl=(h, 0, 0), local_background=1.0))
    lines = []
    learned = BraggRemover(profile_q_bins=1)._learn_profile(vol, peaks, skirt_log=lines.extend)
    assert learned is not None and sum(learned.n_peaks) >= 20
    assert lines == ["skirt reading: not read (a neighbouring node is too close: "
                     "the reading point lies nearer to it)"]


def test_second_learning_does_not_read_again(volume, monkeypatch):
    first = BraggRemover._detect_integer
    learn = BraggRemover._learn_profile
    missed, learning = [], []

    def integer(self, *args, **kw):
        peaks = first(self, *args, **kw)
        missed[:] = [dataclasses.replace(peaks[-1], found_by="search")]
        return peaks[:-1]

    def learned(self, vol, peaks, **kw):
        learning.append(kw.get("skirt_log") is not None)
        return learn(self, vol, peaks, **kw)

    monkeypatch.setattr(BraggRemover, "_detect_integer", integer)
    monkeypatch.setattr(BraggRemover, "_claim_left_nodes", lambda *a, **kw: missed)
    monkeypatch.setattr(BraggRemover, "_learn_profile", learned)
    lines = []
    pipeline.punch_bragg_output(volume, pipeline.PunchParams(mode="both"),
                               progress=lambda *a: lines.append(a[-1]))
    assert learning == [True, False]
    assert sum(line.startswith("skirt reading") for line in lines) == 1


def test_numerical_failure_does_not_change_pipeline_output(monkeypatch):
    from nebula3d.analysis import skirt

    vol = synthetic_lattice()
    params = pipeline.PunchParams(mode="integer")
    good = pipeline.punch_bragg_output(vol, params)

    def fail(*args):
        raise np.linalg.LinAlgError("planted failure")

    monkeypatch.setattr(skirt, "growth_split", fail)
    lines = []
    failed = pipeline.punch_bragg_output(vol, params, progress=lambda *a: lines.append(a[-1]))
    assert "skirt reading: not read (the numerical reading could not be completed)" in lines
    assert good.volume.mask.tobytes() == failed.volume.mask.tobytes()
    assert json.dumps(good.profile, sort_keys=True) == json.dumps(failed.profile, sort_keys=True)


@pytest.mark.parametrize("kind,halo", [
    ("rod", 0.4), ("plane", 0.1), ("missing-phi", 0.04),
    ("missing-phi", 0.10), ("plus-rho", 0.04), ("one-bright", 0.04),
    ("even", 0.006), ("even", 0.01), ("even", 0.04),
])
def test_full_punch_hint_requires_a_skirt_on_every_side(kind, halo):
    lines = []
    pipeline.punch_bragg_output(
        synthetic_lattice(halo=halo, kind=kind), pipeline.PunchParams(mode="integer"),
        progress=lambda *a: lines.append(a[-1]))
    assert any(line.startswith("skirt reading,") for line in lines)
    assert any(line.startswith("hint:") for line in lines) == (kind == "even")


def test_absolute_halo_does_not_claim_growth():
    lines = []
    pipeline.punch_bragg_output(
        synthetic_lattice(halo=0.04, kind="absolute"), pipeline.PunchParams(mode="integer"),
        progress=lambda *a: lines.append(a[-1]))
    assert ("no hint: the steady part is under 3. The rest may grow with |Q|, "
            "as thermal diffuse and some instrument tails do; this reading cannot "
            "tell them apart") in lines


@pytest.mark.parametrize("guard", [None, 0., -0.1, 0.12, np.inf])
@pytest.mark.parametrize("declared", [False, True])
def test_same_hole_message_matches_actual_masks(volume, guard, declared):
    modulation = Modulation.parse({"k": "1/3, 0, 0", "form": "planes"}) if declared else None
    lines, outputs = [], []
    for footprint in ("profile", "tail"):
        log = []
        outputs.append(pipeline.punch_bragg_output(
            volume, pipeline.PunchParams(mode="integer", punch_footprint=footprint,
                                         integer_h_guard_hkl=guard),
            modulation=modulation, progress=lambda *a: log.append(a[-1])))
        lines.append(log)
    same = declared or guard is None or guard == np.inf
    assert np.array_equal(outputs[0].punched, outputs[1].punched) == same
    assert np.array_equal(outputs[0].volume.mask, outputs[1].volume.mask) == same
    message = ("a steady skirt in every direction (3 or more × the diffuse scatter). "
               "Tail-following would cut the same hole here")
    assert (message in lines[0]) == same
    assert any(line.startswith("hint:") for line in lines[0]) == (not same)
