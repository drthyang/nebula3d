# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""What the page and the agent are told of a volume that records no unit cell.

Its ΔPDF's positions are in units of a, b and c, one per axis, and nothing is
given in Å.  Known answers: an intensity cos 2π(2h + k) has its ΔPDF at
±(2, 1, 0); a decay exp(−r/ξ) is planted with ξ = 2 cells, 8 Å in a cube of 4 Å.
"""

from __future__ import annotations

import json
import struct

import numpy as np
import pytest

import nebula3d
from nebula3d.analysis import compute_delta_pdf
from nebula3d.core import HKLVolume
from nebula3d.io import save_delta_pdf
from nebula3d.server import deltapdf, volumes
from nebula3d.utils import ub_from_lattice
from nebula3d.visualization.slices import extract_slice_dpdf

CELL = (4.0, 5.0, 6.0, 90.0, 90.0, 90.0)
TWO_PI = 2.0 * np.pi


def _volume(ub, n=41):
    """Intensity 1 + ½·cos 2π(2h + k) on ±2 r.l.u., with a little noise."""
    ax = np.linspace(-2.0, 2.0, n)
    h, k = ax[:, None, None], ax[None, :, None]
    data = np.broadcast_to(1.0 + 0.5 * np.cos(2 * np.pi * (2 * h + k)), (n, n, n))
    data = data + 1e-3 * np.random.default_rng(0).standard_normal(data.shape)
    vol = HKLVolume.from_arrays(data, (-2, 2), (-2, 2), (-2, 2), sigma=np.ones_like(data))
    vol.ub_matrix = np.array(ub, dtype=np.float64)
    return vol


def _saved(path, ub):
    pdf = compute_delta_pdf(_volume(ub))
    save_delta_pdf(path, pdf.data, pdf.x_axis, pdf.y_axis, pdf.z_axis, ub_matrix=ub)
    return pdf


@pytest.fixture
def bare(tmp_path):
    _saved(tmp_path / "none.h5", np.eye(3))
    return tmp_path / "none.h5"


@pytest.fixture
def celled(tmp_path):
    _saved(tmp_path / "cell.h5", ub_from_lattice(*CELL))
    return tmp_path / "cell.h5"


def _header(envelope):
    n = struct.unpack("<I", envelope[:4])[0]
    return json.loads(envelope[4:4 + n])


def test_the_meta_names_the_unit_loaded_or_not(bare, celled):
    for path, unit in ((bare, "a, b, c"), (celled, "Å")):
        deltapdf.clear_cache()
        assert deltapdf.dpdf_meta(path)["length_unit"] == unit
        deltapdf.load_dpdf(path)
        assert deltapdf.dpdf_meta(path)["length_unit"] == unit


@pytest.mark.parametrize("plane, value, labels, cut, celled_labels, celled_cut", [
    ("xy", 2.0, ("x (a)", "y (b)"), "z = 2 c", ("x_H (Å)", "y_K (Å)"), "z_L = 12 Å"),
    ("xz", 2.0, ("x (a)", "z (c)"), "y = 2 b", ("x_H (Å)", "z_L (Å)"), "y_K = 10 Å"),
    ("yz", 2.0, ("y (b)", "z (c)"), "x = 2 a", ("y_K (Å)", "z_L (Å)"), "x_H = 8 Å"),
])
def test_slice_labels(bare, celled, plane, value, labels, cut, celled_labels, celled_cut):
    def near(text):  # "z = 1.95 c" → ("z", 1.95, "c")
        name, rest = text.split(" = ")
        number, unit = rest.split(" ")
        return name, float(number), unit

    length = dict(xy=6.0, xz=5.0, yz=4.0)[plane]
    for path, at, want, want_cut in ((bare, value, labels, cut),
                                     (celled, value * length, celled_labels, celled_cut)):
        h = _header(deltapdf.dpdf_slice_envelope(path, plane, at))
        assert (h["x_label"], h["y_label"]) == want
        got, expected = near(h["cut_label"]), near(want_cut)
        assert got[::2] == expected[::2]
        assert got[1] == pytest.approx(expected[1], rel=0.06)  # the nearest voxel


def test_the_colour_scale_is_what_it_was(bare, monkeypatch):
    """The hint left out r < 3 of 2π a cell: the same voxels are left out now."""
    d = deltapdf.load_dpdf(bare)
    for plane, axes in (("xy", (d.x_axis, d.y_axis)), ("yz", (d.y_axis, d.z_axis))):
        h = _header(deltapdf.dpdf_slice_envelope(bare, plane, 0.0))
        c = d.data.shape[0] // 2
        cut = d.data[:, :, c].T if plane == "xy" else d.data[c].T
        r = np.hypot(*np.meshgrid(*(TWO_PI * a for a in axes), indexing="xy"))
        want = np.percentile(np.abs(cut.astype("f4")[r > 3.0]), 98.0)
        assert h["robust_max"] == pytest.approx(float(want), rel=1e-6)


def test_the_strongest_feature_is_two_a_and_one_b(bare, celled):
    f = deltapdf.dpdf_features(bare)
    g = f["groups"][0]
    step = 41 * 0.1  # the box's width in r.l.u.: one voxel is 1/step of a cell
    assert np.abs(g["vectors_rlu"][0]) == pytest.approx([2, 1, 0], abs=0.51 / step)
    assert g["vectors_rlu"] == g["vectors"]
    assert g["length"] is None and f["origin_radius"] is None

    f = deltapdf.dpdf_features(celled)
    g = f["groups"][0]
    assert np.abs(g["vectors"][0]) == pytest.approx([8, 5, 0], abs=0.51 * 6 / step)
    assert g["length"] == pytest.approx(np.linalg.norm(g["vectors"][0]), abs=1e-3)
    assert f["origin_radius"] > 0


def test_features_without_a_cell_are_grouped_by_the_declared_operations_only(tmp_path, monkeypatch):
    """Three equal peaks at (2 1 0), (1 2 0), (0 1 2): one entry each, and under
    4/mmm the first two are one. The same map with a cubic cell is grouped as before."""
    n = 61
    ax = (np.arange(n) - n // 2) / 10.0
    x, y, z = np.meshgrid(ax, ax, ax, indexing="ij")
    data = 0.01 * np.random.default_rng(0).standard_normal((n, n, n))
    for u in ((2, 1, 0), (1, 2, 0), (0, 1, 2)):
        for a, b, c in (u, tuple(-i for i in u)):
            data += np.exp(-((x - a) ** 2 + (y - b) ** 2 + (z - c) ** 2) / 0.03)
    save_delta_pdf(tmp_path / "none.h5", data, ax, ax, ax, ub_matrix=np.eye(3))
    save_delta_pdf(tmp_path / "cell.h5", data, 4 * ax, 4 * ax, 4 * ax,
                   ub_matrix=ub_from_lattice(4, 4, 4, 90, 90, 90))

    def read(name, declared):
        monkeypatch.setattr(volumes, "declared_symmetry", lambda _path: declared)
        f = deltapdf.dpdf_features(tmp_path / name, min_sigma=20.0, declared_by=tmp_path)
        return f["grouped_by"], [g["n"] for g in f["groups"]]

    ops = [[[0, -1, 0], [1, 0, 0], [0, 0, 1]], [[0, 1, 0], [1, 0, 0], [0, 0, 1]],
           [[1, 0, 0], [0, 1, 0], [0, 0, -1]]]
    text, sizes = read("none.h5", (None, None))
    assert text.startswith("each ± pair on its own: no symmetry declared") and sizes == [1, 1, 1]
    text, sizes = read("none.h5", ("4/mmm", ops))
    assert text.endswith("not checked against a unit cell: the file records none")
    assert sorted(sizes) == [1, 2]
    assert read("cell.h5", (None, None)) == ("sign, length and size (no symmetry declared)", [3])


def test_the_volume_has_no_cell(tmp_path):
    for name, ub, want in (("none", np.eye(3), [None] * 6),
                           ("cell", ub_from_lattice(*CELL), list(CELL))):
        path = tmp_path / f"{name}.nxs"
        nebula3d.save(_volume(ub, n=11), path)
        got = list(volumes.volume_meta(path)["lattice"].values())
        assert got == (want if want[0] is None else pytest.approx(want))


def test_sections_of_a_transform_in_memory():
    """The comparison page's sections, and plot_slice's."""
    for ub, unit, value in ((np.eye(3), "abc", 2.0), (ub_from_lattice(*CELL), "ÅÅÅ", 12.0)):
        pdf = compute_delta_pdf(_volume(ub))
        sd = extract_slice_dpdf(pdf, "xy", value)
        letters = "xyz" if unit == "abc" else "XYZ"
        assert sd.x_label == f"{letters[0]} ({unit[0]})"
        assert sd.y_label == f"{letters[1]} ({unit[1]})"
        name, rest = sd.cut_label.split(" = ")
        assert name == letters[2] and rest.split(" ")[1] == unit[2]


def _decaying(path, *, xi=2.0, step=0.125, n=81):
    """Features at every lattice vector within ±5 cells, exp(−r/ξ) high, r in
    cells of a cube, saved without a cell."""
    ax = (np.arange(n) - n // 2) * step
    data = 1e-4 * np.random.default_rng(1).standard_normal((n, n, n))
    peak = np.exp(-ax**2 / (2 * 0.09**2))
    m = np.arange(-5, 6)
    comb = np.stack([np.exp(-(ax - i)**2 / (2 * 0.09**2)) for i in m])
    r = np.sqrt(sum(g.astype(float)**2 for g in np.meshgrid(m, m, m, indexing="ij")))
    height = np.where(r > 0, np.exp(-r / xi), 0.0)
    data += np.einsum("ijk,ix,jy,kz->xyz", height, comb, comb, comb, optimize=True)
    data += peak[:, None, None] * peak[None, :, None] * peak[None, None, :]
    save_delta_pdf(path, data, ax, ax, ax, ub_matrix=np.eye(3))


def test_the_correlation_length_uses_the_typed_cell(tmp_path):
    path = tmp_path / "decay.h5"
    _decaying(path)
    out = deltapdf.dpdf_correlation_lengths(path, {"lat": [4.0, 4.0, 4.0], "n_boot": 0})
    assert out["refused"] is None
    assert out["fit"]["xi"] == pytest.approx([8.0, 8.0, 8.0], rel=0.01)
    out = deltapdf.dpdf_correlation_lengths(
        path, {"lat": [4.0, 4.0, 8.0], "isotropic": False, "n_boot": 0})
    assert out["lat"] == [4.0, 4.0, 8.0]
    # its nearest neighbours lie at 4 Å along a and b and at 8 Å along c
    assert out["fit"]["r_nearest"] == pytest.approx(4.0, abs=1e-6)
    with pytest.raises(ValueError, match="records no cell: give lat"):
        deltapdf.dpdf_correlation_lengths(path, {"n_boot": 0})


def _orthorhombic(path, lat, xi, *, step=0.125, half=4):
    """As :func:`_decaying`, r in Å of the cell *lat*, at the vectors within *half*."""
    ax = np.arange(-half / step - 2, half / step + 3) * step
    n = ax.size
    m = np.arange(-half, half + 1)
    comb = np.stack([np.exp(-(ax - i)**2 / (2 * 0.09**2)) for i in m])
    r = np.sqrt(sum((a * g.astype(float))**2
                    for a, g in zip(lat, np.meshgrid(m, m, m, indexing="ij"))))
    data = 1e-4 * np.random.default_rng(1).standard_normal((n, n, n))
    data += np.einsum("ijk,ix,jy,kz->xyz", np.exp(-r / xi), comb, comb, comb, optimize=True)
    save_delta_pdf(path, data, ax, ax, ax, ub_matrix=np.eye(3))


@pytest.mark.parametrize("isotropic", [True, False])
def test_each_axis_takes_its_own_typed_length(tmp_path, isotropic):
    """ξ = 16 Å in a cell of 8, 10 and 12 Å: one length for all three gives another."""
    path = tmp_path / "decay.h5"
    _orthorhombic(path, (8.0, 10.0, 12.0), 16.0)
    out = deltapdf.dpdf_correlation_lengths(
        path, {"lat": [8.0, 10.0, 12.0], "isotropic": isotropic, "n_boot": 0})
    assert out["refused"] is None
    assert out["fit"]["xi"] == pytest.approx([16.0] * 3, rel=0.01)


def test_operations_the_typed_cell_does_not_keep_are_named_with_it(tmp_path):
    """A fourfold axis in a cell typed 8, 10, 12: the file records no cell to blame."""
    path = tmp_path / "decay.h5"
    _orthorhombic(path, (8.0, 10.0, 12.0), 16.0)
    out = deltapdf.dpdf_correlation_lengths(
        path, {"lat": [8.0, 10.0, 12.0], "n_boot": 0, "symmetry": "4/mmm"})
    text = out["fit"]["grouped_by"]
    assert "changes the cell you typed (8, 10, 12, 90, 90, 90)" in text
    assert "records" not in text


def test_sigma_and_the_origin_disk_are_taken_in_the_files_units(bare):
    """The disk is 0.05 of the box's half-width, in cells, and σ the spread of the
    voxels outside it, counted here by hand."""
    d = deltapdf.load_dpdf(bare)
    f = deltapdf.dpdf_features(bare)
    grid = np.meshgrid(d.x_axis, d.y_axis, d.z_axis, indexing="ij")
    half = max(np.abs(a).max() for a in (d.x_axis, d.y_axis, d.z_axis))
    outside = d.data[np.sqrt(sum(g**2 for g in grid)) >= 0.05 * half]
    mad = np.median(np.abs(outside - np.median(outside)))
    assert f["sigma"] == pytest.approx(1.4826 * mad, rel=1e-3)
    assert f["origin_radius"] is None  # no length of the crystal's
    assert deltapdf.dpdf_floor(bare)[1] == pytest.approx(0.05 * half)
