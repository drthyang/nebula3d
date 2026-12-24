# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""Synthetic skirt readings; answers from planted functions, never the reader."""

import dataclasses

import numpy as np
import pytest
from scipy.special import erf

from nebula3d.analysis import skirt
from nebula3d.analysis.bragg import _BraggProfile


def profile(width=0.025):
    d = np.linspace(0, 0.5, 51)
    raw = np.tile(np.exp(-0.5 * (d / width) ** 2), (1, 3, 1))
    return _BraggProfile(np.array([4.0]), d, raw.copy(), (60,), raw=raw)


def samples(kind="isotropic", *, step=0.02, radius=0.5, ub=None, n=60):
    """Identical planted local voxels at independently ordered bright nodes.

    A fixed 4% exponential skirt, amplitude 100, noise scatter .01. The
    finite-cylinder correction at .25 is below 2%; background is known zero.
    A blurred one-sided edge is the Gaussian convolution of a step, erf.
    """
    reader = skirt.Skirt(np.eye(3) if ub is None else ub, step, radius)
    ax = np.arange(-0.5, 0.5001, 0.02)
    loc = np.array(np.meshgrid(ax, ax, ax, indexing="ij")).reshape(3, -1).T
    r = np.linalg.norm(loc, axis=1)
    halo = 4 * np.exp(-r / 0.1)
    if kind == "none":
        halo *= 0
    elif kind == "rho":
        halo *= np.exp(-0.5 * (loc[:, 1:] ** 2).sum(1) / 0.025**2)
    elif kind == "across":
        halo *= np.exp(-0.5 * loc[:, 0] ** 2 / 0.025**2)
    elif kind == "one-sided":
        # One half-space: the rho pair averages to half, as do the transverse
        # pairs through its blurred edge. No sharp selection at zero.
        halo *= 0.5 * (1 + erf(loc[:, 0] / (np.sqrt(2) * 0.025)))
    vals = 100 * np.exp(-0.5 * (r / 0.025) ** 2) + halo
    for i in range(n):
        center = np.array([i + 2.0, 0, 0])
        reader.sample(center, center, np.eye(3), loc, np.ones(r.size, bool),
                      vals, 0.0, 100.0, 0.03)
    return reader


def finish(reader, *, width=0.025, scatter=0.01):
    return reader.finish(profile(width), np.zeros(len(reader.samples), int), lambda: scatter)


def test_no_skirt():
    result = finish(samples("none"))
    assert abs(result.steady) < 0.01
    assert abs(result.total) < 0.01


def test_known_isotropic_share():
    result = finish(samples())
    hand = 4 * np.exp(-0.25 / 0.1) / 0.01
    assert result.steady == pytest.approx(hand, rel=0.1)


@pytest.mark.parametrize("kind", ["rho", "across"])
def test_one_direction_is_not_steady(kind):
    assert finish(samples(kind)).steady < 1.5


def test_blurred_one_sided_edge_is_half():
    ratio = finish(samples("one-sided")).steady / finish(samples()).steady
    assert 0.35 < ratio < 0.55


@pytest.mark.parametrize("a", [0.0, 0.02])
def test_growth_split(a):
    q = np.linspace(1.1, 4, 60)
    amp = 50 + np.arange(60) % 17
    x = (a + 0.003 * q**3) * amp
    fit = skirt.growth_split(amp, q, x)
    assert fit == pytest.approx(a, rel=0.05, abs=1e-12)
    if a == 0:
        result = skirt.Reading(fit * np.median(amp), 5, None, 60, 60, 60)
        assert not any(line.startswith("hint:") for line in result.lines("own"))


@pytest.mark.parametrize("case,reason", [
    ("few", "19 bright peaks, 20 needed"),
    ("coarse", "grid coarser than 0.1 Å⁻¹"),
    ("wide", "the peaks are wider than half the reading distance"),
    ("short", "a neighbouring node is too close: the reading point lies nearer to it"),
    ("missing", "0 bright peaks, 20 needed"),
    ("span", "the peaks span too little |Q|"),
    ("scatter", "the diffuse scatter is zero or not finite"),
    ("radius", "the profile reach is less than 0.5 Å⁻¹"),
])
def test_not_read_reasons(case, reason):
    r = samples(n=19 if case == "few" else 60,
                step=0.101 if case == "coarse" else 0.02,
                radius=0.49 if case == "radius" else 0.5,
                ub=np.diag([0.25, 1, 1]) if case == "short" else None)
    if case == "missing":
        for p in r.samples:
            p.values[:] = np.nan
    if case == "span":
        r.samples = [dataclasses.replace(p, q=2.0) for p in r.samples]
    result = finish(r, width=0.1 if case == "wide" else 0.025,
                    scatter=0 if case == "scatter" else 0.01)
    assert result.lines("own") == (f"skirt reading: not read ({reason})",)


@pytest.mark.parametrize("scatter", [float("nan"), float("inf"), -1.0])
def test_invalid_scatter(scatter):
    assert finish(samples(), scatter=scatter).reason == "the diffuse scatter is zero or not finite"


def test_exact_log_words_and_printed_thresholds():
    result = dataclasses.replace(finish(planted_sides(np.full((3, 2), 5.)), scatter=1),
                                 steady=0.2, total=2.2, far=0.2,
                                 bright=100, counted=133, stacked=400)
    assert result.lines("own") == (
        "skirt reading, 0.25 Å⁻¹ from the 100 brightest peaks, × the diffuse scatter: "
        "steady 0.2 · all of the halo 2.2 · 0.40 Å⁻¹ out 0.2 (133 of 400 peaks read)",)
    high = dataclasses.replace(result, steady=3.00001, total=4, far=15.6, excluded=True)
    lines = high.lines("own")
    assert lines[0].endswith(" (sides that reach a neighbouring node left out)")
    assert lines[1] == (
        "hint: a steady skirt in every direction (3 or more × the diffuse scatter). "
        "The Tail-following footprint follows it; this hole leaves it as a rim. "
        "Nothing was switched: the choice is yours")
    assert lines[2] == (
        "the skirt is still 16 × the diffuse scatter 0.40 Å⁻¹ out; "
        "the Tail-following hole reaches 0.5 Å⁻¹ at most")
    rounded = dataclasses.replace(high, steady=2.99999)
    assert rounded.lines("own")[1] == lines[1]
    assert len(rounded.lines("tail")) == 2
    low = dataclasses.replace(high, steady=2.94)
    assert low.lines("own")[1] == (
        "no hint: the steady part is under 3. The rest may grow with |Q|, "
        "as thermal diffuse and some instrument tails do; this reading cannot tell them apart")
    assert low.lines("tail")[-1] == (
        "the steady skirt reads under 3 (2.9). On sharp peaks the own-width hole cuts less diffuse")
    assert len(low.lines("tail")) == 4
    assert dataclasses.replace(result, far=None).lines("own")[0].endswith(
        "0.40 Å⁻¹ out not read (133 of 400 peaks read)")
    assert len(dataclasses.replace(result, far=9.94).lines("own")) == 1
    assert len(dataclasses.replace(result, far=9.99999).lines("own")) == 2
    assert result.lines("tail")[-1] == (
        "the steady skirt reads under 3 (0.2). On sharp peaks the own-width hole cuts less diffuse")
    assert dataclasses.replace(result, total=2.99999).lines("own")[1].startswith("no hint:")
    assert dataclasses.replace(high, weakest=2.99999).lines("own")[1] == lines[1]
    weak = dataclasses.replace(high, weakest=2.94)
    assert weak.lines("own")[1] == (
        "no hint: at least one side of the peaks carries little of it "
        "(weakest side 2.9 × the diffuse scatter)")
    missing = dataclasses.replace(high, all_sides=False)
    assert missing.lines("own")[1] == "no hint: at least one side of the peaks could not be read"
    assert dataclasses.replace(weak, all_sides=False).lines("own")[1] == weak.lines("own")[1]
    zero = dataclasses.replace(result, steady=-0.001, total=-0.001, far=-0.001)
    assert "-0.0" not in " ".join(zero.lines("tail"))


def test_far_has_its_own_node_exclusions_and_missing_medians():
    r = samples(ub=np.diag([0.6, 1, 1]))
    assert not r.samples[0].excluded[0].any()  # .25 < half .6
    assert r.samples[0].excluded[1, 0].all()  # .40 > half .6
    result = finish(r)
    assert result.reason is None and result.far is None and result.excluded
    assert "out not read" in result.lines("own")[0]


def test_nearest_integer_node_on_oblique_cells_and_ties():
    # A short lattice vector a*-b* even though both basis vectors are long.
    ub = np.array([[1, 0.9, 0], [0, 0.15, 0], [0, 0, 1]])
    point = np.array([0.1, -0.15, 0])
    assert skirt.nearer_node(ub, point)
    assert not skirt.nearer_node(np.eye(3), np.array([0.5, 0, 0]))
    assert skirt.nearer_node(np.eye(3), np.array([0.500001, 0, 0]))
    # Independent brute-force Euclidean distances, including fitted offsets.
    nodes = np.indices((17, 17, 17)).reshape(3, -1).T - 8
    nodes = nodes[np.any(nodes, axis=1)] @ ub.T
    for point in np.random.default_rng(22).uniform(-0.45, 0.45, (20, 3)):
        expected = np.any(((nodes - point) ** 2).sum(1) < (point**2).sum())
        assert skirt.nearer_node(ub, point) == expected


def test_first_100_and_all_counted_in_growth_fit():
    r = skirt.Skirt(np.eye(3), 0.02, 0.5)
    q = np.linspace(1.2, 5, 140)
    amp = np.linspace(200, 20, 140)
    for i in range(140):
        near = (0.02 + 0.003 * q[i]**3) * amp[i]
        values = np.full((2, 3, 2), near)
        values[1] = i / 10
        if i < 10:
            values[0] = np.nan
        r.samples.append(skirt.PeakSides(q[i], amp[i], values, np.zeros((2, 3, 2), bool)))
    result = finish(r, scatter=1)
    # The first ten have no reading. The bright subset is indices [10,110).
    assert (result.bright, result.counted, result.stacked) == (100, 130, 140)
    assert result.steady == pytest.approx(0.02 * np.median(amp[10:110]), rel=1e-10)
    assert result.total == pytest.approx(np.median((0.02 + 0.003 * q[10:110]**3) * amp[10:110]))
    assert result.far == pytest.approx(5.95)


def test_widths_follow_each_peaks_stack_range():
    r = samples()
    narrow, wide = profile(), profile(0.1)
    combined = dataclasses.replace(narrow, raw=np.concatenate((narrow.raw, wide.raw)))
    which = np.tile([0, 1], 30)
    result = r.finish(combined, which, lambda: 0.01)
    assert result.reason is None and result.counted == 30


def test_not_read_precedence():
    r = samples(n=19, step=0.2, radius=0.4)
    assert finish(r, width=0.1, scatter=0).reason == "19 bright peaks, 20 needed"
    r = samples(step=0.2)
    assert finish(r, width=0.1, scatter=0).reason == "grid coarser than 0.1 Å⁻¹"
    r = samples(ub=np.diag([0.25, 1, 1]))
    assert finish(r, width=0.1).reason == "the peaks are wider than half the reading distance"


def test_one_excluded_peak_does_not_blame_axis_for_missing_measurements():
    r = samples(n=30)
    r.samples[10].excluded[0, 0, :] = True
    for p in r.samples[11:]:
        p.values[:] = np.nan
    assert finish(r).lines("own") == (
        "skirt reading: not read (10 bright peaks, 20 needed)",)


def test_excluding_the_only_measured_side_explains_not_read():
    r = samples()
    for p in r.samples:
        p.values[0, 0, 1] = np.nan
        p.excluded[0, 0, 0] = True
    assert finish(r).reason == (
        "a neighbouring node is too close: the reading point lies nearer to it")


def test_inputs_are_borrowed_read_only_and_failures_are_contained(monkeypatch):
    r = samples()
    p = profile()
    for a in (p.raw, p.profiles, p.distances):
        a.flags.writeable = False
    assert r.finish(p, np.zeros(60, int), lambda: 0.01).reason is None

    def fail(*args):
        raise FloatingPointError("planted numerical failure")

    monkeypatch.setattr(skirt, "growth_split", fail)
    assert finish(r).lines("own") == (
        "skirt reading: not read (the numerical reading could not be completed)",)
    monkeypatch.setattr(skirt, "nearer_node", fail)
    assert finish(samples()).reason == skirt.FAILURE


def planted_sides(values, n=60):
    reader = skirt.Skirt(np.eye(3), 0.02, 0.5)
    for q in np.linspace(1.2, 5, n):
        reader.samples.append(skirt.PeakSides(
            q, 100.0, np.broadcast_to(values, (2, 3, 2)).copy(),
            np.zeros((2, 3, 2), bool)))
    return reader


def test_total_uses_the_weaker_group_and_both_transverse_axes():
    r = planted_sides(np.array([[9., 9.], [2., 2.], [6., 6.]]))
    result = finish(r, scatter=1)
    # Radial 9, transverse (2+2+6+6)/4 = 4. No side may be hidden by that mean.
    assert result.total == pytest.approx(4)
    assert result.lines("own")[1] == (
        "no hint: at least one side of the peaks carries little of it "
        "(weakest side 2.0 × the diffuse scatter)")


@pytest.mark.parametrize("count", [0, 19, 20])
def test_each_side_needs_twenty_of_the_same_bright_peaks(count):
    r = planted_sides(np.full((3, 2), 5.), n=140)
    for p in r.samples[count:100]:
        p.values[0, 2, 1] = np.nan
    # Forty readable peaks outside the first 100 cannot rescue this side.
    result = finish(r, scatter=1)
    lines = result.lines("own")
    if count < 20:
        assert lines[1] == "no hint: at least one side of the peaks could not be read"
    else:
        assert lines[1].startswith("hint:")
    assert result.all_sides == (count >= 20)
    assert result.weakest == 5


def test_uneven_exclusion_keeps_values_attached_to_their_sides():
    ub = np.diag([0.51, 1., 1.])
    reader = skirt.Skirt(ub, 0.02, 0.5)
    loc = np.concatenate([np.eye(3) * d * sign for d in (0.25, 0.4) for sign in (1, -1)])
    # At .25: +rho = 80, -rho = 4, theta = 6, phi = 10.
    vals = np.tile([80., 6., 10., 4., 6., 10.], 2)
    for i in range(60):
        node = np.array([i + 3., 0, 0])
        center = node + [0.02 / 0.51, 0, 0]
        reader.sample(center, node, np.eye(3), loc, np.ones(12, bool), vals, 0, 100, 0.03)
    result = finish(reader, scatter=1)
    # The +rho point is .27 from its node and .24 from its neighbour.
    # The -rho point is -.23. Only the latter contributes: min(4, (6+10)/2) = 4.
    assert result.total == pytest.approx(4)
    assert reader.samples[0].values[0, 0].tolist() == [80, 4]
    assert reader.samples[0].excluded[0, 0].tolist() == [True, False]
    assert result.lines("own")[1] == "no hint: at least one side of the peaks could not be read"


def test_narrow_cutoff_is_twice_the_fwhm():
    # FWHM = .06 * sqrt(8 ln 2) = .1413; .25 is between 1.5 and 2 FWHM.
    result = finish(planted_sides(np.full((3, 2), 5.)), width=0.06)
    assert result.reason == "the peaks are wider than half the reading distance"


def test_rhombohedral_short_111_names_the_neighbour_not_an_axis():
    gram = np.full((3, 3), -0.48)
    np.fill_diagonal(gram, 1.)
    ub = np.linalg.cholesky(gram).T
    rho = ub @ np.ones(3) / np.sqrt(0.12)
    theta = np.cross(rho, [0., 0., 1.]); theta /= np.linalg.norm(theta)
    frame = np.column_stack((rho, theta, np.cross(rho, theta)))
    assert np.linalg.norm(ub, axis=0) == pytest.approx(np.ones(3))
    assert np.linalg.norm(ub @ np.ones(3)) == pytest.approx(np.sqrt(0.12))
    r = skirt.Skirt(ub, 0.02, 0.5)
    loc = np.concatenate([np.eye(3) * d * sign for d in (0.25, 0.4) for sign in (1, -1)])
    for i in range(60):
        c = np.full(3, i + 3.)
        r.sample(c, c, frame, loc, np.ones(12, bool), np.full(12, 5.), 0, 100, 0.03)
    assert finish(r).reason == (
        "a neighbouring node is too close: the reading point lies nearer to it")


def test_far_line_uses_the_profile_reach():
    r = planted_sides(np.full((3, 2), 12.))
    r.radius = 0.75
    result = finish(r, scatter=1)
    assert result.lines("tail")[-1] == (
        "the skirt is still 12 × the diffuse scatter 0.40 Å⁻¹ out; "
        "the Tail-following hole reaches 0.75 Å⁻¹ at most")


@pytest.mark.parametrize("field", ["steady", "total", "far"])
def test_readings_never_print_negative_zero(field):
    result = dataclasses.replace(skirt.Reading(), **{field: -0.001})
    assert "-0.0" not in " ".join(result.lines("tail"))


@pytest.mark.parametrize("field,value,word", [
    ("steady", 2.99999, "On sharp peaks"), ("total", 2.99999, "no hint:"),
    ("far", 9.99999, "the skirt is still"),
])
def test_decisions_use_the_printed_decimal(field, value, word):
    result = dataclasses.replace(skirt.Reading(), **{field: value})
    present = word in " ".join(result.lines("tail"))
    assert present == (field != "steady")


def test_tail_under_three_says_under_three_not_unread():
    result = skirt.Reading(steady=2.94)
    assert result.lines("tail")[-1] == (
        "the steady skirt reads under 3 (2.9). On sharp peaks the own-width hole cuts less diffuse")
