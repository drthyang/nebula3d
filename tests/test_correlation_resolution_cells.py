# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The resolution's damping of a ΔPDF, for one width and for three, in every cell.

The known answer is written here, not taken from the package: a peak at every
lattice vector n of height exp(−r/ξ)·exp(−σ_Q²·r²/2), with r² = nᵀ·G·n and the
metric tensor G_ij = a_i·a_j·cos θ_ij. The fit is given the width and has to
return ξ along every axis. Every cell, length and width is made up.

Three widths are the FWHM of a sharp Bragg peak on straight cuts along a*, b*
and c*. More than one Gaussian can have these cuts; the one the fit assumes is
written down in Q here, and its damping at a lattice vector is its Fourier
integral, summed on a grid.

The cell lengths are whole numbers of voxels, so every peak sits on one: a peak
between voxels is read to a few percent (tests/test_correlation_length.py),
which here would hide a small error of the damping.
"""

from __future__ import annotations

import functools
import itertools
import json

import numpy as np
import pytest

from nebula3d.analysis.correlation_length import (
    _resolution_tensor,
    correlation_lengths,
    width_warning,
)
from nebula3d.symmetry import parse_symmetry_ops

STEP = 0.25  # Å per voxel
WIDTH = 0.3  # the planted peaks' Gaussian σ, Å
NOISE = 0.003  # of a height of 1 at r = 0
N = 121  # voxels along each axis: ±15 Å
FWHM_PER_SIGMA = 2.0 * np.sqrt(2.0 * np.log(2.0))

#: name: cell lengths, angles, the Laue class's name and generators on (h, k, l)
CELLS = {
    "cubic": ((4.25, 4.25, 4.25), (90.0, 90.0, 90.0), "m-3m", "-k,h,l; k,l,h; h,k,-l"),
    "orthorhombic": ((4.0, 4.75, 5.5), (90.0, 90.0, 90.0), "mmm", "h,-k,-l; -h,k,-l"),
    "hexagonal": ((4.5, 4.5, 5.25), (90.0, 90.0, 120.0), "6/mmm",
                  "h+k,-h,l; k,h,l; h,k,-l"),
    "trigonal": ((4.75, 4.75, 5.0), (90.0, 90.0, 120.0), "-3m1", "k,-h-k,l; k,h,-l"),
    "rhombohedral": ((4.75, 4.75, 4.75), (72.0, 72.0, 72.0), "-3m", "k,l,h; -k,-h,-l"),
    "monoclinic": ((4.25, 5.0, 4.75), (90.0, 115.0, 90.0), "2/m", "-h,k,-l"),
    "triclinic": ((4.25, 4.75, 5.25), (80.0, 105.0, 98.0), "-1", "-h,-k,-l"),
}
OBLIQUE = [name for name, (_, angles, _, _) in CELLS.items() if angles != (90.0, 90.0, 90.0)]


def _cosines(angles):
    """cos θ_ij between the axes a, b, c: the metric tensor of unit axes."""
    al, be, ga = np.cos(np.radians(angles))
    m = np.array([[1.0, ga, be], [ga, 1.0, al], [be, al, 1.0]])
    m[np.abs(m) < 1e-12] = 0.0
    return m


@functools.cache
def _peak_in_q(name, fwhm):
    """The peak assumed for the widths *fwhm* along a*, b*, c*: a grid of points
    t (q = t₁·ê*₁ + t₂·ê*₂ + t₃·ê*₃, ê* the reciprocal axes' unit vectors) and
    the peak there, exp(−½·Σ_ij cos θ*_ij·t_i·t_j/(σ_i·σ_j)), its sum 1. On the
    cut along one axis two of the t are 0, and exp(−t_i²/(2σ_i²)) is left."""
    lat, angles = np.array(CELLS[name][0]), CELLS[name][1]
    star = np.linalg.inv(_cosines(angles) * np.outer(lat, lat))
    length = np.sqrt(np.diag(star))  # |a*_i| / 2π
    cosines = star / np.outer(length, length)
    sigma = np.array(fwhm) / FWHM_PER_SIGMA
    span = 6.0 * np.sqrt(np.diag(np.linalg.inv(cosines)))  # six σ of each t_i, in σ_i
    t = np.stack(np.meshgrid(*[np.linspace(-m, m, 49) for m in span], indexing="ij"),
                 axis=-1).reshape(-1, 3)
    peak = np.exp(-0.5 * ((t @ cosines) * t).sum(1))
    return t * sigma, peak / peak.sum(), length


@functools.cache
def _damping_at(name, fwhm, n):
    """∫ peak(q)·cos(q·r) dq at r = n₁a + n₂b + n₃c: q·r = Σ t_i·n_i/(|a*_i|/2π)."""
    t, peak, length = _peak_in_q(name, fwhm)
    return float(peak @ np.cos(t @ (np.array(n) / length)))


@functools.cache
def _planted(name, xi, fwhm, xi_c=None, k=(0.0, 0.0, 0.0)):
    """The volume of *name*'s cell, and its axes (Å along a, b, c). With *xi_c*
    (c at right angles to a and b) the length is *xi* in the plane and *xi_c*
    along c; *k* gives the peak at n the sign and size cos 2π k·n. *fwhm* is one
    width, or three along a*, b*, c*."""
    lat, angles = np.array(CELLS[name][0]), CELLS[name][1]
    unit = _cosines(angles)
    metric = unit * np.outer(lat, lat)
    axis = (np.arange(N) - N // 2) * STEP
    data = NOISE * np.random.default_rng(0).standard_normal((N, N, N))
    half = 10  # voxels: 2.5 Å along an axis
    reach = [int(axis[-1] // a) for a in lat]
    for n in itertools.product(*[range(-m, m + 1) for m in reach]):
        if not any(n):
            continue
        r = np.sqrt(np.array(n) @ metric @ np.array(n))
        at = np.array(n) * lat
        centre = np.round(at / STEP).astype(int) + N // 2
        cut = tuple(slice(max(c - half, 0), min(c + half + 1, N)) for c in centre)
        d = np.stack(np.meshgrid(*[axis[cut[i]] - at[i] for i in range(3)], indexing="ij"), axis=-1)
        decay = r / xi if xi_c is None else np.hypot(
            np.sqrt(max(r ** 2 - at[2] ** 2, 0.0)) / xi, at[2] / xi_c)
        size = np.exp(-decay) * (
            _damping_at(name, fwhm, n) if isinstance(fwhm, tuple)
            else np.exp(-0.5 * (fwhm / FWHM_PER_SIGMA * r) ** 2))
        size *= np.cos(2 * np.pi * np.dot(k, n))
        data[cut] += size * np.exp(-0.5 * ((d @ unit) * d).sum(-1) / WIDTH ** 2)
    return data.astype(np.float32), [axis, axis, axis]


def _fit(name, xi, fwhm, given, *, symmetry=True, xi_c=None, k=(0.0, 0.0, 0.0), **kw):
    lat, angles, label, ops = CELLS[name]
    data, axes = _planted(name, xi, fwhm, xi_c, k)
    if symmetry:
        kw.update(symmetry_ops=parse_symmetry_ops(ops), symmetry_label=label)
    kw.setdefault("n_boot", 0)
    return correlation_lengths(data, *axes, angles, lat, resolution_fwhm=given, **kw)


@pytest.mark.parametrize("name", CELLS)
@pytest.mark.parametrize("xi, fwhm", [(12.0, 0.15), (7.0, 0.22)])
def test_one_width_gives_the_planted_length_in_every_cell(name, xi, fwhm):
    fit = _fit(name, xi, fwhm, fwhm)
    assert "not applied" not in fit.grouped_by
    assert fit.xi_axes == pytest.approx((xi,) * 3, rel=0.03)
    assert fit.xi == pytest.approx((xi,) * 3, rel=0.03)
    # The damping is that of the distance alone, and so is the cut at 1/e.
    sigma = fwhm / FWHM_PER_SIGMA
    assert fit.damping == pytest.approx(np.exp(-0.5 * (sigma * fit.r) ** 2), rel=1e-9)
    reach = np.sqrt(2.0) / sigma
    assert fit.r_range <= reach * (1 + 1e-9)
    if fit.ceiling_from == "resolution":
        assert fit.ceiling == pytest.approx(reach)
    else:  # the small volume ends first
        assert (fit.ceiling_from, fit.ceiling) == ("range", fit.r_range)
    assert fit.envelope(np.array([5.0 / xi]))[0] * fit.sigma == pytest.approx(
        np.exp(-5.0 / xi), rel=0.03)  # the plotted curve


@pytest.mark.parametrize("name", OBLIQUE)
def test_every_vector_within_the_reach_of_the_resolution_is_fitted(name):
    """No symmetry: one value per pair ±n. The vectors fitted are those with
    r ≤ √2/σ_Q, counted here from the metric tensor."""
    xi, fwhm = 12.0, 0.22
    fit = _fit(name, xi, fwhm, fwhm, symmetry=False)
    lat = np.array(CELLS[name][0])
    metric = _cosines(CELLS[name][1]) * np.outer(lat, lat)
    m = [int(N // 2 * STEP / a + 1e-9) for a in lat]
    n = np.array(list(itertools.product(*[range(-k, k + 1) for k in m])), dtype=float)
    r = np.sqrt(((n @ metric) * n).sum(1))
    inside = (r >= fit.origin_radius) & (r <= np.sqrt(2.0) * FWHM_PER_SIGMA / fwhm)
    assert 2 * fit.n_values == int(inside.sum())
    assert fit.xi_axes == pytest.approx((xi,) * 3, rel=0.03)


@pytest.mark.parametrize("name", ["hexagonal", "triclinic"])
def test_one_width_is_three_equal_ones(name):
    """The server gives one width as three; both are the same fit, bootstrap
    and all, also when one length is fitted."""
    one, three = (_fit(name, 12.0, 0.15, given, n_boot=20) for given in (0.15, (0.15,) * 3))
    assert (one.xi, one.xi_axes, one.xi_low, one.xi_high) == (
        three.xi, three.xi_axes, three.xi_low, three.xi_high)
    assert all(lo <= 12.0 * 1.02 and hi >= 12.0 * 0.98
               for lo, hi in zip(one.xi_axes_low, one.xi_axes_high))
    iso = _fit(name, 12.0, 0.15, 0.15, isotropic=True)
    assert iso.xi == pytest.approx((12.0,) * 3, rel=0.03)


def test_two_different_lengths_on_a_hexagonal_cell():
    """12 Å in the plane and 6 Å along c, damped by one width."""
    fit = _fit("hexagonal", 12.0, 0.15, 0.15, xi_c=6.0)
    assert fit.xi_axes == pytest.approx((12.0, 12.0, 6.0), rel=0.03)
    assert fit.xi == pytest.approx((12.0, 12.0, 6.0), rel=0.03)


def test_one_width_with_a_propagation_vector_on_a_triclinic_cell():
    """Features that change sign and size along a: k = (1/3, 0, 0)."""
    k = (1 / 3, 0.0, 0.0)
    fit = _fit("triclinic", 12.0, 0.15, 0.15, k=k, modulation=k)
    assert fit.xi_axes == pytest.approx((12.0,) * 3, rel=0.03)
    assert fit.xi == pytest.approx((12.0,) * 3, rel=0.03)


#: Widths (Å⁻¹) along a*, b*, c* that the cell's symmetry allows.
THREE = [("orthorhombic", (0.15, 0.11, 0.08)),
         ("hexagonal", (0.15, 0.15, 0.08)), ("hexagonal", (0.08, 0.08, 0.15)),
         ("trigonal", (0.15, 0.15, 0.10)),
         ("monoclinic", (0.15, 0.15, 0.08)), ("monoclinic", (0.08, 0.12, 0.16)),
         ("triclinic", (0.15, 0.15, 0.10)), ("triclinic", (0.16, 0.08, 0.12))]


def _basis(name):
    """The cell's axes as columns, by Cholesky from its metric tensor."""
    lat, angles = np.array(CELLS[name][0]), CELLS[name][1]
    return np.linalg.cholesky(_cosines(angles) * np.outer(lat, lat)).T


@pytest.mark.parametrize("name, fwhm", THREE)
def test_the_damping_of_three_widths_is_the_transform_of_the_peak_assumed(name, fwhm):
    """At a lattice vector: the Fourier integral of the peak of :func:`_peak_in_q`."""
    basis = _basis(name)
    c = _resolution_tensor(np.array(fwhm) / FWHM_PER_SIGMA, basis)
    for n in itertools.product(range(4), range(-3, 4), range(-3, 4)):
        r = basis @ np.array(n)
        assert np.exp(-0.5 * r @ c @ r) == pytest.approx(
            _damping_at(name, fwhm, n), abs=1e-6), n


@pytest.mark.parametrize("name, fwhm", THREE)
def test_three_widths_give_the_planted_length(name, fwhm):
    fit = _fit(name, 12.0, fwhm, fwhm)
    lat, angles, _, ops = CELLS[name]
    assert width_warning(fwhm, parse_symmetry_ops(ops), lat, angles) is None
    assert "not applied" not in fit.grouped_by
    assert fit.xi_axes == pytest.approx((12.0,) * 3, rel=0.03)
    assert fit.xi == pytest.approx((12.0,) * 3, rel=0.03)


def test_a_hexagonal_peak_damps_the_six_images_of_a_vector_alike():
    """Equal widths along a* and b*: the peak has the cell's six-fold axis."""
    basis = _basis("hexagonal")
    c = _resolution_tensor(np.array([0.15, 0.15, 0.08]) / FWHM_PER_SIGMA, basis)
    for n in ((1, 0, 0), (1, 1, 0), (2, 1, 1), (3, 1, 2)):
        images = [n]
        for _ in range(5):  # x, y, z → x − y, x, z
            x, y, z = images[-1]
            images.append((x - y, x, z))
        assert len(set(images)) == 6
        sizes = [np.exp(-0.5 * (basis @ m) @ c @ (basis @ m)) for m in np.array(images, float)]
        assert sizes == pytest.approx([sizes[0]] * 6, rel=1e-12)


@pytest.mark.parametrize("name", [*OBLIQUE, "cubic"])
def test_nearly_equal_widths_give_nearly_the_result_of_one(name):
    """0.15, 0.15, 0.1501 is a hair from one width of 0.15: so are the
    lengths, the vectors fitted and the ceiling."""
    one = _fit(name, 12.0, 0.15, 0.15)
    widths = (0.15, 0.15, 0.1501)
    near = _fit(name, 12.0, 0.15, widths)
    lat, angles, _, ops = CELLS[name]
    warning = width_warning(widths, parse_symmetry_ops(ops), lat, angles)
    assert bool(warning) == (name in ("cubic", "rhombohedral"))
    assert near.xi == pytest.approx(one.xi, rel=2e-3)
    assert near.n_values == one.n_values
    assert near.damping == pytest.approx(one.damping, rel=5e-3)
    assert near.ceiling == pytest.approx(one.ceiling, rel=5e-3)
    basis = _basis(name)
    for small in (1e-3, 1e-6, 1e-9):
        c = _resolution_tensor(np.array([1.0, 1.0, 1.0 + small]), basis)
        assert np.abs(c - np.eye(3)).max() < 10 * small


@pytest.mark.parametrize("name, fwhm", [
    ("hexagonal", (0.25, 0.25, 0.15)), ("rhombohedral", (0.25, 0.25, 0.2501)),
    ("monoclinic", (0.25, 0.15, 0.20)), ("triclinic", (0.20, 0.25, 0.15))])
def test_the_ceiling_is_the_shortest_reach_of_the_damping(name, fwhm):
    """The distance at which the peak's transform falls to 1/e, in the
    direction where that comes first: searched over directions r = Σ x_i·a_i,
    from the exponent of :func:`_peak_in_q`."""
    fit = _fit(name, 12.0, fwhm, fwhm, symmetry=False)
    lat = np.array(CELLS[name][0])
    metric = _cosines(CELLS[name][1]) * np.outer(lat, lat)
    star = np.linalg.inv(metric)
    length = np.sqrt(np.diag(star))
    inner = np.linalg.inv(star / np.outer(length, length))
    x = np.random.default_rng(0).standard_normal((400_000, 3)) / lat
    r = np.sqrt(((x @ metric) * x).sum(1))
    s = x / length * np.array(fwhm) / FWHM_PER_SIGMA
    shortest = (np.sqrt(2.0) * r / np.sqrt(((s @ inner) * s).sum(1))).min()
    assert fit.ceiling_from == "resolution"
    assert fit.ceiling == pytest.approx(shortest, rel=2e-3)
    # every vector up to the ceiling is fitted: counted from the metric tensor
    m = [int(N // 2 * STEP / a + 1e-9) for a in lat]
    n = np.array(list(itertools.product(*[range(-k, k + 1) for k in m])), dtype=float)
    d = np.sqrt(((n @ metric) * n).sum(1))
    inside = (d >= fit.origin_radius) & (d <= fit.ceiling)
    assert 2 * int((fit.r <= fit.ceiling).sum()) == int(inside.sum())


@pytest.mark.parametrize("name, fwhm", [
    ("orthorhombic", (0.25, 0.20, 0.12)), ("hexagonal", (0.25, 0.25, 0.12)),
    ("trigonal", (0.12, 0.12, 0.25)), ("monoclinic", (0.25, 0.12, 0.20)),
    ("triclinic", (0.20, 0.25, 0.12))])
def test_the_vectors_kept_are_those_the_peaks_transform_leaves_above_1_over_e(name, fwhm):
    """All of them, and no other: one value per pair ±n, no symmetry. The
    damping of every lattice vector in the volume is the Fourier integral."""
    fit = _fit(name, 12.0, fwhm, fwhm, symmetry=False)
    lat = np.array(CELLS[name][0])
    metric = _cosines(CELLS[name][1]) * np.outer(lat, lat)
    m = [int(N // 2 * STEP / a + 1e-9) for a in lat]
    want, past = [], 0
    for n in itertools.product(*[range(-k, k + 1) for k in m]):
        r = float(np.sqrt(np.array(n) @ metric @ np.array(n)))
        if n <= (0, 0, 0) or r < fit.origin_radius:  # one of ±n
            continue
        damping = _damping_at(name, fwhm, n)
        assert abs(damping - np.exp(-1.0)) > 1e-5, n  # none on the edge
        if damping > np.exp(-1.0):
            want.append((round(r, 6), damping))
            past += r > fit.ceiling
    assert past > 10  # a cut at one distance would lose these
    got = sorted(zip(np.round(fit.r, 6), fit.damping))
    assert len(got) == len(want)
    assert np.array(got) == pytest.approx(np.array(sorted(want)), abs=2e-6)


@pytest.mark.parametrize("name", OBLIQUE)
def test_one_width_keeps_its_bits_on_a_slanted_cell(name):
    """One width damps by the distance alone, σ_Q²·1 with no cell in it; three
    equal widths are that width. To the last bit."""
    basis = _basis(name)
    for sigma in np.random.default_rng(0).uniform(0.005, 0.15, 1000):
        assert np.array_equal(_resolution_tensor(np.full(3, sigma), basis),
                              np.diag(np.full(3, sigma) ** 2))
    one, three = _fit(name, 12.0, 0.15, 0.15), _fit(name, 12.0, 0.15, (0.15,) * 3)
    assert one.xi == three.xi and one.xi_axes == three.xi_axes
    assert one.ceiling == three.ceiling
    assert np.array_equal(one.damping, three.damping)


def test_right_angled_cells_keep_their_bits():
    """On a right-angled cell the damping's tensor is the one of 0.6.0 and
    0.7.0 to the last bit, for one width and for three: that sum is written
    out here. Many cells: σ squared as a number, not as an
    array, differs on about one in a thousand."""
    rng = np.random.default_rng(0)
    for _ in range(10_000):
        basis = np.diag(rng.uniform(2.0, 20.0, 3))
        star = np.linalg.inv(basis)
        star /= np.linalg.norm(star, axis=1, keepdims=True)
        one, three = np.full(3, rng.uniform(0.005, 0.15)), rng.uniform(0.005, 0.15, 3)
        for sigma_q in (one, three):
            assert np.array_equal(_resolution_tensor(sigma_q, basis),
                                  (star.T * sigma_q ** 2) @ star)


def test_the_route_on_a_hexagonal_cell(tmp_path):
    """The page's answer: the lengths, and the gain its plot divides by."""
    # Imported here: Pyodide has no server (scripts/wasm32/env-only.txt).
    from fastapi.testclient import TestClient

    from nebula3d import webbridge
    from nebula3d.server.app import create_app
    from nebula3d.server.config import ServerConfig
    from tests.test_correlation_length_api import URL, VID, write_decay_dataset

    lat, angles, label, ops = CELLS["hexagonal"]
    data, axes = _planted("hexagonal", 12.0, 0.15)
    write_decay_dataset(tmp_path, data, axes, symmetry=(label, ops), cell=lat, angles=angles)
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    r = client.post(URL, json={"resolution_fwhm": 0.15, "n_boot": 0})
    assert r.status_code == 200, r.text
    fit = r.json()["fit"]
    assert fit["xi_axes"] == pytest.approx([12.0] * 3, rel=0.03)
    want = np.exp(-0.5 * (0.15 / FWHM_PER_SIGMA * np.array(fit["points"]["r"])) ** 2)
    assert fit["points"]["gain"] == pytest.approx(want, abs=2e-4)
    warning = ("These three widths do not follow the declared symmetry: "
               "the lengths can be wrong, the more so the more they differ.")
    webbridge.setup(workdir=str(tmp_path))
    for widths, options, expected, reason in [
        (0.15, {}, None, None),
        ([0.16, 0.16, 0.11], {}, None, None),
        ([0.16, 0.08, 0.11], {}, warning, None),
        ([0.16, 0.1600000001, 0.11], {}, warning, None),
        ([0.16, 0.08, 0.11], {"symmetry": "1"}, None, None),
        ([0.16, 0.08, 0.11], {"symmetry": "m-3m"}, None, None),  # incompatible cell
        ([10, 8, 11], {}, warning, "the resolution damps every vector"),
        ([10, 10, 11], {}, None, "the resolution damps every vector"),
        ([0.16, 0.08, 0.11], {"min_sigma": 1e9}, warning, "values read reach"),
        ([0.16, 0.08, 0.11], {"r_max": 1}, warning, "no vector lies"),
        ([0.16, 0.08, 0.11], {"differences": [[0, 0, 0.5]], "modulation": [0, 0, 0.5]},
         warning, "the pattern is weak at every vector"),
        ([0.16, 0.08, 0.11], {"lat": [0.1] * 3}, warning, "Too many vectors"),
    ]:
        body = {"resolution_fwhm": widths, "n_boot": 0, **options}
        served = client.post(URL, json=body).json()
        bridged = json.loads(webbridge.dpdf_correlation_lengths_json(VID, json.dumps(body)))
        assert served == bridged
        assert served["width_warning"] == expected
        if reason:
            assert served["fit"] is None
            assert reason in served["refused"] and warning not in served["refused"]
            assert served["refused"].startswith(("No decay measured: ", "Too many vectors"))
        else:
            assert served["refused"] is None and "width_warning" not in served["fit"]
