# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Distances on cells whose axes are not orthogonal.

The lattice's axes meet at right angles in a cubic, tetragonal or orthorhombic
cell only.  On a hexagonal (γ = 120°) or monoclinic (β ≠ 90°) one a length is
``|Q|² = hᵀ·G*·h`` with the reciprocal metric ``G* = UBᵀ·UB``, and
``|r|² = uᵀ·G·u`` with the direct metric.  Each test here takes a quantity
that used the orthogonal form and pins it on such a cell; on an orthogonal
cell the result stays bit for bit what it was.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np
import pytest

import nebula3d
from nebula3d.analysis import bragg_sense, compute_delta_pdf
from nebula3d.analysis.bragg import BraggRemover
from nebula3d.analysis.bragg_qa import refill_test
from nebula3d.analysis.bragg_sense import sense_bragg
from nebula3d.analysis.footprint import Footprint, Footprints, Place, spherical_frame
from nebula3d.analysis.tail_sweep import sweep_tails, voxel_q
from nebula3d.core import HKLVolume
from nebula3d.io import save_delta_pdf
from nebula3d.pipeline import PunchParams, bragg_profile_from_records
from nebula3d.utils import reciprocal_axes_cubic, reciprocal_axes_orthogonal, ub_from_lattice

# a = b ≠ c, γ = 120°; and the same lengths with β = 120° (b unique).
HEXAGONAL = (4.5, 4.5, 4.0, 90.0, 90.0, 120.0)
MONOCLINIC = (4.5, 4.0, 4.5, 90.0, 120.0, 90.0)
ORTHORHOMBIC = (4.5, 4.2, 4.0, 90.0, 90.0, 90.0)

N = 41


def _noise_volume(cell: tuple[float, ...], seed: int = 3) -> HKLVolume:
    """A flat level with noise on −2…2 r.l.u. (0.1 r.l.u. voxels) of *cell*."""
    rng = np.random.default_rng(seed)
    data = 1.0 + 0.05 * rng.standard_normal((N, N, N))
    return HKLVolume.from_arrays(data, (-2, 2), (-2, 2), (-2, 2),
                                 sigma=np.full((N, N, N), 0.05),
                                 ub_matrix=ub_from_lattice(*cell))


def _ball(centre: tuple[int, int, int], r: float) -> np.ndarray:
    i, j, k = np.ogrid[:N, :N, :N]
    return ((i - centre[0]) ** 2 + (j - centre[1]) ** 2 + (k - centre[2]) ** 2) <= r * r


def _holes() -> np.ndarray:
    punched = np.zeros((N, N, N), dtype=bool)
    for c in ((10, 8, 10), (10, 8, 30), (30, 8, 10), (30, 8, 30), (20, 8, 20)):
        punched |= _ball(c, 3)
    return punched


# ---------------------------------------------------------------------------
# which cells keep the orthogonal form
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("cell", [ORTHORHOMBIC, (4.5, 4.5, 4.0, 90.0, 90.0, 90.0),
                                  (4.0, 4.0, 4.0, 90.0, 90.0, 90.0)],
                         ids=["orthorhombic", "tetragonal", "cubic"])
def test_right_angled_cells_are_orthogonal_in_any_orientation(cell):
    ub = ub_from_lattice(*cell)
    assert reciprocal_axes_orthogonal(ub)
    for seed in range(5):
        rot, _ = np.linalg.qr(np.random.default_rng(seed).standard_normal((3, 3)))
        assert reciprocal_axes_orthogonal(rot @ ub)


@pytest.mark.parametrize("cell", [HEXAGONAL, MONOCLINIC, (4.5, 4.2, 4.0, 90.0, 90.001, 90.0),
                                  (4.0, 4.0, 4.0, 60.0, 60.0, 60.0)],
                         ids=["hexagonal", "monoclinic", "beta 90.001", "rhombohedral"])
def test_oblique_cells_are_not_orthogonal(cell):
    assert not reciprocal_axes_orthogonal(ub_from_lattice(*cell))


def test_only_a_cubic_cell_has_a_cubic_metric():
    for seed in range(3):
        rot, _ = np.linalg.qr(np.random.default_rng(seed).standard_normal((3, 3)))
        assert reciprocal_axes_cubic(rot @ ub_from_lattice(4.0, 4.0, 4.0))
    for cell in (ORTHORHOMBIC, (4.5, 4.5, 4.0, 90.0, 90.0, 90.0), HEXAGONAL, MONOCLINIC,
                 (4.0, 4.0, 4.0, 60.0, 60.0, 60.0), (4.0, 4.0, 4.00001, 90.0, 90.0, 90.0)):
        assert not reciprocal_axes_cubic(ub_from_lattice(*cell))


def test_one_section_of_a_monoclinic_cell_is_right_angled_and_one_is_not():
    ub = ub_from_lattice(*MONOCLINIC)  # b unique: a* ⟂ b*, b* ⟂ c*, a* and c* at 60°
    assert reciprocal_axes_orthogonal(ub, axes=(0, 1))
    assert reciprocal_axes_orthogonal(ub, axes=(1, 2))
    assert not reciprocal_axes_orthogonal(ub, axes=(0, 2))


# ---------------------------------------------------------------------------
# refill_test: the ΔPDF error's |r| bands
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("cell", [HEXAGONAL, MONOCLINIC], ids=["hexagonal", "monoclinic"])
def test_refill_bands_reach_the_longest_vector_of_an_oblique_cell(cell):
    """The ΔPDF grid spans ±5 cells along each axis.  With a = 4.5 Å at 120°
    to the other 4.5 Å axis its longest vector lies along their difference:
    |5a − 5b| = 5·√3·4.5 = 39.0 Å in the plane, 43.0 Å with the third axis's
    20 Å, so the 40–80 Å band holds voxels.  Taking the axes as orthogonal
    gives 37.6 Å at most and leaves the band empty."""
    out = refill_test(_noise_volume(cell), _holes(), shift=(0, 12, 0), method="laplace")
    assert np.isfinite(out["pdf_error"]["40-80"]["rms"])


def test_refill_bands_on_an_orthogonal_cell_end_where_they_did():
    # 5·√(4.5² + 4.2² + 4.0²) = 36.7 Å: nothing past 40 Å
    out = refill_test(_noise_volume(ORTHORHOMBIC), _holes(), shift=(0, 12, 0), method="laplace")
    assert np.isnan(out["pdf_error"]["40-80"]["rms"])
    assert np.isfinite(out["pdf_error"]["20-40"]["rms"])


def test_refill_gives_no_bands_in_angstrom_without_a_cell():
    """Its |r| bands are in Å; how well the holes were filled is judged as before."""
    vol = dataclasses.replace(_noise_volume(ORTHORHOMBIC), ub_matrix=np.eye(3))
    with_pdf, without = (refill_test(vol, _holes(), shift=(0, 12, 0), method="laplace",
                                     delta_pdf=wanted) for wanted in (True, False))
    assert with_pdf == {**without, "pdf_error": {}}


@pytest.mark.skipif(sys.platform == "emscripten", reason="Pyodide starts no processes")
def test_the_punch_qa_script_prints_no_length_in_angstrom_without_a_cell(tmp_path):
    """examples/qa_punch_fill.py on a small punched run, with a ΔPDF beside it."""
    vol, holes = _noise_volume(ORTHORHOMBIC), _holes()
    said = {}
    for name, ub in (("cell", vol.ub_matrix), ("none", np.eye(3))):
        folder = tmp_path / name
        folder.mkdir()
        path = folder / "made_up_braggpunched.h5"
        run = dataclasses.replace(vol, ub_matrix=ub, mask=vol.mask & ~holes)
        nebula3d.save(run, path)
        with h5py.File(path, "a") as f:
            f["/entry/punched"] = holes
        pdf = compute_delta_pdf(run)
        save_delta_pdf(folder / "made_up_braggpunched_backfilled_delta_pdf.h5", pdf.data,
                       pdf.x_axis, pdf.y_axis, pdf.z_axis, ub_matrix=ub)
        said[name] = subprocess.run(
            [sys.executable, str(Path(__file__).parents[1] / "examples/qa_punch_fill.py")],
            check=True, capture_output=True, text=True,
            env={**os.environ, "PUNCHED": str(path), "REFILL": "laplace"}).stdout
    assert " Å " in said["cell"] and "no unit cell" not in said["cell"]
    assert "ΔPDF error by |r| left out: this file records no unit cell" in said["none"]
    assert " Å " not in said["none"]


# ---------------------------------------------------------------------------
# tail sweep: the level at each distance from a node's hole
# ---------------------------------------------------------------------------
def _shell_sweep(cell: tuple[float, ...], node: tuple[int, int, int],
                 omega_dir: tuple[float, float, float]):
    """Round 2 at one node whose hole (a Q-sphere of 0.10 Å⁻¹) sits inside a
    shell of diffuse, 20σ high, at one distance in Å⁻¹ from the node (8 voxels
    past the hole, 2.5 voxels thick): the same at every direction, so no tail.
    The turn moves the node by 8 voxels, so the search reaches the shell."""
    ub = ub_from_lattice(*cell)
    step, rho = 0.02, 0.10
    axes = [np.round(np.arange(n - hw, n + hw + step / 2, step), 10)
            for n, hw in zip(node, (0.9, 0.9, 0.5))]
    grid = np.meshgrid(*axes, indexing="ij")
    d = np.linalg.norm(np.stack([g - n for g, n in zip(grid, node)], axis=-1) @ ub.T, axis=-1)
    vol = HKLVolume(data=np.ones(d.shape), sigma=np.full(d.shape, 0.5),
                    mask=np.ones(d.shape, dtype=bool),
                    h_axis=axes[0], k_axis=axes[1], l_axis=axes[2], ub_matrix=ub)
    v, _ = voxel_q(vol)
    vol.data = 1.0 + 10.0 * np.exp(-((d - rho - 8.0 * v) ** 2) / (2.0 * (2.5 * v) ** 2))
    q = ub @ np.asarray(node, dtype=float)
    axis = np.asarray(omega_dir, dtype=float)
    omega = axis * (8.0 * v / np.linalg.norm(np.cross(axis, q)))
    # The node's round-1 hole: the Q-sphere of radius rho, cut at the node.
    hole = (Footprint.fixed(ub.T @ ub / rho**2),
            Place(tuple(float(n) for n in node),
                  tuple(int(np.argmin(np.abs(a - n))) for a, n in zip(axes, node)), node=node))
    return sweep_tails(vol, d > rho, Footprints(vol, BraggRemover()), [hole], omega,
                       z_gate=5.0, setting="on")


@pytest.mark.parametrize(("cell", "node", "omega_dir"), [
    (HEXAGONAL, (1, 1, 0), (0.0, 0.0, 1.0)),    # searched along a* − b*
    (HEXAGONAL, (1, -1, 0), (0.0, 0.0, 1.0)),   # searched along a* + b*
    (HEXAGONAL, (1, 0, 0), (0.0, 0.0, 1.0)),
    (MONOCLINIC, (1, 0, 1), (0.0, 1.0, 0.0)),   # searched along a* − c*
    (MONOCLINIC, (1, 0, -1), (0.0, 1.0, 0.0)),
], ids=["hex 110", "hex 1-10", "hex 100", "mono 101", "mono 10-1"])
def test_sweep_level_follows_diffuse_at_one_distance_on_an_oblique_cell(cell, node, omega_dir):
    """Diffuse centred on the node is the same at one |ΔQ| from its hole, so
    the level of that distance's ring is its own and no voxel stands above it.
    Rings taken on the grid's axes as if orthogonal mix distances from 0.71 to
    1.22 times the true one (γ* = 60°), and the shell reads as 42 to 206 tail
    voxels at 5σ."""
    out = _shell_sweep(cell, node, omega_dir)
    assert out.nodes[0].hole > 100  # the node was searched, with its hole
    assert out.tail_voxels == (0, 0)
    assert out.added.size == 0


@pytest.mark.parametrize("cell", [ORTHORHOMBIC, (4.5, 4.5, 4.0, 90.0, 90.0, 90.0)],
                         ids=["orthorhombic", "tetragonal"])
def test_sweep_level_follows_diffuse_at_one_distance_on_an_orthogonal_cell(cell):
    out = _shell_sweep(cell, (1, 1, 0), (0.0, 0.0, 1.0))
    assert out.nodes[0].hole > 100
    assert out.tail_voxels == (0, 0)


# ---------------------------------------------------------------------------
# Bragg sensing: a peak's tilt off the section's axes
# ---------------------------------------------------------------------------
# One section per cell whose two reciprocal axes are oblique, or right-angled:
# (the cell, the thin axis, the section's name).
_HK0 = ((5.2, 5.2, 4.5, 90.0, 90.0, 120.0), 2, "hk0")      # a* and b* at 60°
_H0L = ((5.2, 4.5, 5.2, 90.0, 120.0, 90.0), 1, "h0l")      # a* and c* at 60°
_HK0_RIGHT = ((4.5, 4.5, 4.5, 90.0, 90.0, 90.0), 2, "hk0")


def _elongated_peaks(section: tuple, along: tuple[float, float]) -> HKLVolume:
    """A volume thin along the section's third axis (±1.05 r.l.u.), with a peak
    at every node of its planes 0 and ±1 past |Q| = 1 Å⁻¹: a Gaussian in Q,
    3 voxels long along the in-plane direction *along* (its components on the
    section's two reciprocal axes, r.l.u.) and 1 voxel across it."""
    cell, thin_axis, _ = section
    ub = ub_from_lattice(*cell)
    ax, ay = (i for i in range(3) if i != thin_axis)
    step, span = 0.05, 4.0
    wide = np.arange(-span, span + step / 2, step)
    thin = np.arange(-21, 22) * step
    xs, ys = np.meshgrid(wide, wide, indexing="ij")
    voxel = float(np.linalg.norm(ub[:, ax])) * step
    long_dir = ub[:, ax] * along[0] + ub[:, ay] * along[1]
    long_dir = long_dir / np.linalg.norm(long_dir)
    normal = np.cross(ub[:, ax], ub[:, ay])
    short_dir = np.cross(normal / np.linalg.norm(normal), long_dir)
    planes = np.zeros((thin.size, wide.size, wide.size))
    for it, tv in enumerate(thin):
        tn = round(float(tv))
        if abs(tv - tn) > 0.2:
            continue
        for nx in range(-3, 4):
            for ny in range(-3, 4):
                node = np.zeros(3)
                node[ax], node[ay], node[thin_axis] = nx, ny, tn
                if np.linalg.norm(ub @ node) < 1.0:
                    continue
                dq = (xs - nx)[..., None] * ub[:, ax] + (ys - ny)[..., None] * ub[:, ay]
                u, w = dq @ long_dir / voxel, dq @ short_dir / voxel
                planes[it] += 5.0 * np.exp(-0.5 * ((u / 3.0) ** 2 + w**2 + ((tv - tn) / step) ** 2))
    planes += 1.0 + 0.01 * np.random.default_rng(0).standard_normal(planes.shape)
    data = np.moveaxis(planes, 0, thin_axis)  # (thin, x, y) -> H, K, L order
    ranges = [(wide[0], wide[-1])] * 3
    ranges[thin_axis] = (thin[0], thin[-1])
    return HKLVolume.from_arrays(data, *ranges, ub_matrix=ub)


def _tilted_share(section: tuple, along: tuple[float, float]) -> float:
    name = section[2]
    record = sense_bragg(_elongated_peaks(section, along), PunchParams(), declared=False,
                         cuts=((name, 0.0), (name, 1.0)))
    assert record["not_judged"] is None
    assert record["evidence"]["median_elongation"] > 2.0
    return record["evidence"]["tilted_elongated_share"]


@pytest.mark.parametrize("section", [_HK0, _H0L], ids=["hexagonal hk0", "monoclinic h0l"])
@pytest.mark.parametrize("along", [(1.0, 0.0), (0.0, 1.0)], ids=["first axis", "second axis"])
def test_a_peak_along_a_reciprocal_axis_of_an_oblique_section_is_not_tilted(section, along):
    """Peaks elongated along a* or b* lie along an axis of the section, which
    the default footprint (an ellipse on the section's r.l.u. axes) follows.
    Measured in an orthonormal frame on the first axis, the second one, 60°
    away, read as 30° off the axes."""
    assert _tilted_share(section, along) == 0.0


@pytest.mark.parametrize("section", [_HK0, _H0L], ids=["hexagonal hk0", "monoclinic h0l"])
@pytest.mark.parametrize("along", [(1.0, 1.0), (-1.0, 2.0)],
                         ids=["between the axes", "at 90° to the first"])
def test_a_peak_30_degrees_off_both_axes_of_an_oblique_section_is_tilted(section, along):
    """a* + b* lies 30° from each axis; 2b* − a* lies at 90° to a* and 30° from
    b*, which the orthonormal frame read as on its second axis (0°)."""
    assert _tilted_share(section, along) == 1.0


def test_tilt_on_a_right_angled_section():
    assert _tilted_share(_HK0_RIGHT, (0.0, 1.0)) == 0.0
    assert _tilted_share(_HK0_RIGHT, (1.0, 1.0)) == 1.0


# ---------------------------------------------------------------------------
# fitted Bragg peaks: the principal widths in Q
# ---------------------------------------------------------------------------
ORTHORHOMBIC_LONG_B = (4.5, 6.5, 4.0, 90.0, 90.0, 90.0)
CUBIC = (4.0, 4.0, 4.0, 90.0, 90.0, 90.0)


def _q_ellipsoid_record(ub: np.ndarray, semi_axes: tuple[float, float, float],
                        frame: np.ndarray, centre=(1.0, 0.0, 0.0)) -> SimpleNamespace:
    """A punched peak whose footprint is the Q ellipsoid with *semi_axes* (Å⁻¹)
    along the orthonormal columns of *frame*: A_Q = F·diag(1/r²)·Fᵀ, and in
    H K L, A = UBᵀ·A_Q·UB."""
    a_q = (frame / np.asarray(semi_axes) ** 2) @ frame.T
    return SimpleNamespace(footprint=Footprint.fixed(ub.T @ a_q @ ub, kind="ellipsoid"),
                           center_hkl=centre, intensity=100.0,
                           local_background=1.0, significance=50.0, source_node_hkl=(1, 0, 0))


def _principal_q(cell: tuple[float, ...], semi_axes, frame) -> list[float]:
    vol = _noise_volume(cell)
    record = bragg_profile_from_records(
        vol, BraggRemover(), [_q_ellipsoid_record(vol.ub_matrix, semi_axes, frame)])
    return record["peaks"][0]["principal_width_q"]


def _turned_frame(seed: int) -> np.ndarray:
    return np.linalg.qr(np.random.default_rng(seed).standard_normal((3, 3)))[0]


@pytest.mark.parametrize("cell", [HEXAGONAL, MONOCLINIC, ORTHORHOMBIC_LONG_B],
                         ids=["hexagonal", "monoclinic", "orthorhombic a != b"])
@pytest.mark.parametrize("seed", [0, 1, 2])
def test_principal_widths_in_q_are_the_q_ellipsoids_semi_axes(cell, seed):
    """A footprint that is an ellipsoid in Q with semi-axes 0.115, 0.097 and
    0.072 Å⁻¹ has those as its principal widths in Q, however it is turned and
    whatever the cell.  The lengths in Q of its principal axes taken in H K L
    components are those only when a* = b* = c* at right angles: they gave
    0.105 to 0.113, not 0.115, and an anisotropy of 1.39 to 1.56, not 1.60."""
    got = _principal_q(cell, (0.097, 0.072, 0.115), _turned_frame(seed))
    assert got == pytest.approx([0.115, 0.097, 0.072], rel=1e-9)


def test_principal_widths_in_q_on_a_cubic_cell():
    got = _principal_q(CUBIC, (0.097, 0.072, 0.115), _turned_frame(0))
    assert got == pytest.approx([0.115, 0.097, 0.072], rel=1e-12)


# ---------------------------------------------------------------------------
# the q-frame punch: radii along a*, b*, c*
# ---------------------------------------------------------------------------
def _q_punch(cell: tuple[float, ...], *, radii: tuple[float, float, float] | None = None,
             radius: float | None = None, beam: bool = False,
             margin: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """The voxels a q-frame punch takes on a grid of 0.01 r.l.u. (101³, its
    centre the middle voxel), and the UB: the punch at the node (1, 0, 0) with
    radii along a*, b*, c* (*radii*) or one radius (*radius*, a Q-sphere), or
    the direct beam's at the origin with *radii*."""
    ub = ub_from_lattice(*cell)
    centre = (0.0, 0.0, 0.0) if beam else (1.0, 0.0, 0.0)
    n = 101
    vol = HKLVolume.from_arrays(np.full((n, n, n), 0.5), *[(c - 0.5, c + 0.5) for c in centre],
                                ub_matrix=ub)
    mid = n // 2
    kw = dict(mode="integer", min_intensity=10.0, min_prominence=0.5, intensity_scale=False,
              phi_tail_hkl=0.0, integer_optimize_position=False,
              integer_optimize_shape=False, punch_frame="q")
    if beam:
        remover = BraggRemover(punch_q_radius=0.01, margin=0.0, punch_incident_beam=True,
                               incident_beam_fit_covariance=False,
                               incident_beam_q_radii=radii, incident_beam_q_margin=margin, **kw)
    else:
        vol.data[mid, mid, mid] = 100.0
        size = {"punch_q_radii": radii} if radii is not None else {"punch_q_radius": radius}
        remover = BraggRemover(margin=margin, punch_incident_beam=False, **size, **kw)
    punched = ~remover.build_mask(vol)
    assert punched[mid, mid, mid]
    return punched, ub


def _reach(punched: np.ndarray, ub: np.ndarray,
           direction: tuple[int, int, int]) -> tuple[float, float]:
    """How far (Å⁻¹) the hole reaches from its centre along the line of voxels
    in *direction* (index steps), and one step's length: the mean of the two
    ways."""
    mid = punched.shape[0] // 2
    d = np.asarray(direction)
    step = float(np.linalg.norm(ub @ (0.01 * d)))
    count = 0
    for sign in (1, -1):
        t = 1
        while punched[tuple(mid + sign * t * d)]:
            t += 1
        count += t - 1
    return count / 2 * step, step


_AXES_HKL = ((1, 0, 0), (0, 1, 0), (0, 0, 1))


@pytest.mark.parametrize("cell", [HEXAGONAL, MONOCLINIC, ORTHORHOMBIC],
                         ids=["hexagonal", "monoclinic", "orthorhombic"])
@pytest.mark.parametrize("beam", [False, True], ids=["bragg node", "direct beam"])
def test_q_frame_radii_are_the_punch_reach_along_each_reciprocal_axis(cell, beam):
    """Radii of 0.20, 0.12 and 0.16 Å⁻¹ along a*, b*, c* punch that far along
    each axis.  As projections on the unit axes, summed as if those were
    orthogonal, the hexagonal punch reached 0.154 Å⁻¹ along a* and 0.115 along
    b* (0.77 and 0.96 of the radius)."""
    radii = (0.20, 0.12, 0.16)
    punched, ub = _q_punch(cell, radii=radii, beam=beam)
    for axis, r in zip(_AXES_HKL, radii):
        reach, step = _reach(punched, ub, axis)
        assert abs(reach - r) <= step


@pytest.mark.parametrize("beam", [False, True], ids=["bragg node", "direct beam"])
def test_a_margin_adds_to_the_reach_along_each_reciprocal_axis(beam):
    radii, margin = (0.20, 0.12, 0.16), 0.03
    punched, ub = _q_punch(HEXAGONAL, radii=radii, beam=beam, margin=margin)
    for axis, r in zip(_AXES_HKL, radii):
        reach, step = _reach(punched, ub, axis)
        assert abs(reach - (r + margin)) <= step


@pytest.mark.parametrize(("cell", "between"), [
    (HEXAGONAL, ((1, -1, 0), (1, 1, 0))),    # a* − b* (as long as a*) and a* + b* (√3 times)
    (MONOCLINIC, ((1, 0, -1), (1, 0, 1))),
], ids=["hexagonal", "monoclinic"])
@pytest.mark.parametrize("beam", [False, True], ids=["bragg node", "direct beam"])
def test_equal_q_frame_radii_reach_as_far_between_the_axes(cell, between, beam):
    """With one radius r along a*, b* and c* the punch is the sphere |δQ| ≤ r:
    it reaches r along a* − b* and along a* + b* too.  As the ellipsoid with
    the three axes for conjugate diameters and nothing between them,
    diag(|a*ᵢ|²/r²), it reached 0.71 r along a* − b*, a direction the lattice
    cannot tell from a*, and 1.22 r along a* + b*."""
    r = 0.16
    punched, ub = _q_punch(cell, radii=(r, r, r), beam=beam)
    for direction in (*_AXES_HKL, *between):
        reach, step = _reach(punched, ub, direction)
        assert abs(reach - r) <= step


@pytest.mark.parametrize("cell", [HEXAGONAL, MONOCLINIC, ORTHORHOMBIC],
                         ids=["hexagonal", "monoclinic", "orthorhombic"])
@pytest.mark.parametrize("margin", [0.0, 0.03])
def test_equal_q_frame_radii_punch_what_the_q_sphere_of_that_radius_does(cell, margin):
    r = 0.16
    by_axes, _ = _q_punch(cell, radii=(r, r, r), margin=margin)
    sphere, _ = _q_punch(cell, radius=r, margin=margin)
    if cell is ORTHORHOMBIC:
        # at right angles the per-axis form is kept, bit for bit as it was: equal to the
        # sphere but for voxels on the rim to the last bits
        assert int((by_axes ^ sphere).sum()) <= 0.001 * int(sphere.sum())
    else:
        assert np.array_equal(by_axes, sphere)


# ---------------------------------------------------------------------------
# Bragg sensing: the own footprint's fallback width (floor_w)
# ---------------------------------------------------------------------------
def _floor_extents(vol: HKLVolume, node: np.ndarray, ax: int, ay: int,
                   radii: tuple[float, float, float]) -> tuple[float, float]:
    """The resolution ellipsoid's section by the plane through *node*, and how
    far it reaches in each of the section's r.l.u. coordinates.  In H K L the
    ellipsoid is A = UBᵀ·A_Q·UB with A_Q = Σ v̂·v̂ᵀ/r² over (ρ̂, θ̂, φ̂); its
    section is the 2×2 block S of A on the plane's axes, dᵀ·S·d = 1, and
    coordinate i reaches √((S⁻¹)_ii)."""
    frame = spherical_frame(vol.ub_matrix, tuple(float(c) for c in node))
    a_q = sum(np.outer(v, v) / r**2 for v, r in zip(frame, radii))
    a_hkl = vol.ub_matrix.T @ a_q @ vol.ub_matrix
    reach = np.linalg.inv(a_hkl[np.ix_([ax, ay], [ax, ay])])
    return float(np.sqrt(reach[0, 0])), float(np.sqrt(reach[1, 1]))


@pytest.mark.parametrize("section", [_HK0, _H0L, _HK0_RIGHT,
                                     ((4.5, 4.2, 4.0, 90.0, 90.0, 90.0), 2, "hk0")],
                         ids=["hexagonal hk0", "monoclinic h0l", "cubic hk0", "orthorhombic hk0"])
def test_fallback_width_is_the_floors_half_extent_in_each_rlu_coordinate(section):
    """Where a peak's line width cannot be measured, its own footprint is the
    ellipse (x/rx)² + (y/ry)² ≤ 1 on the section's r.l.u. axes with rx, ry the
    resolution section's half-extents in x and y.  Taken as projections on an
    orthonormal frame built on the first axis, they were up to 26 % short on
    a section whose axes meet at 60°."""
    cell, thin_axis, name = section
    vol = _elongated_peaks(section, (1.0, 0.0))
    ax, ay = (i for i in range(3) if i != thin_axis)
    punch = PunchParams()
    peaks, _ = bragg_sense._peaks(vol, punch, ((name, 0.0), (name, 1.0)))
    assert len(peaks) >= 8
    for p in peaks:
        want = _floor_extents(vol, np.asarray(p["hkl"]), ax, ay, punch.punch_spherical_radii)
        assert p["floor_w"] == pytest.approx(want, rel=1e-9)


# ---------------------------------------------------------------------------
# Bragg sensing: the own footprint of a measured width (THY-113 P0-A)
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("widths", [(0.3, 0.3), (0.3, 0.18)], ids=["equal", "unequal"])
@pytest.mark.parametrize("section", [_HK0, _H0L, _HK0_RIGHT],
                         ids=["hexagonal hk0", "monoclinic h0l", "cubic hk0"])
def test_sensing_own_footprint_is_the_q_ellipse_of_its_radii(section, widths, monkeypatch):
    """The sensing models the punch's own-width hole on each section.  Every
    peak is given the same measured widths (wx, wy) r.l.u. on the section's
    two axes and an excess below the noise level, so its radii are wx/2 and
    wy/2 exactly (no margin).  The hole is then the set of offsets (x, y)
    with |(x/rx)·êx + (y/ry)·êy| ≤ 1, êx and êy the unit reciprocal axes of
    the section, here in a Cartesian frame with êx = (1, 0) and
    êy = (cos θ, sin θ), θ by hand (60°, or 90° on the cubic cell).  Equal
    widths on these sections (|a*| = |b*|, |a*| = |c*|) make it the Q disk;
    unequal ones make a wrong cross term show.  Before the fix the oblique
    sections' hole was the ellipse (x/rx)² + (y/ry)² ≤ 1 in r.l.u."""
    cell, thin_axis, name = section
    vol = _elongated_peaks(section, (1.0, 0.0))
    punch = PunchParams(margin=0.0)
    peaks, _ = bragg_sense._peaks(vol, punch, ((name, 0.0), (name, 1.0)))
    assert len(peaks) >= 8
    for p in peaks:
        p["fw"] = widths
        p["amp"] = 0.25 * p["noise"]  # below profile_n_sigma (0.5) × the noise
    holes: list[np.ndarray] = []
    left = bragg_sense._left

    def record(p, hole):
        holes.append(hole)
        return left(p, hole)

    monkeypatch.setattr(bragg_sense, "_left", record)
    bragg_sense._footprints(peaks, punch)
    # _left is called once per footprint per peak, the own footprint first
    own = holes[:: len(bragg_sense.FOOTPRINTS)]
    assert len(own) == len(peaks)
    theta = np.radians(90.0 if section is _HK0_RIGHT else 60.0)
    rx, ry = 0.5 * widths[0], 0.5 * widths[1]
    for p, hole in zip(peaks, own):
        ux, uy = p["gx"] / rx, p["gy"] / ry  # r.l.u. from the centroid, over the radii
        cx, cy = ux + uy * np.cos(theta), uy * np.sin(theta)
        quad = cx * cx + cy * cy
        assert float(np.abs(quad - 1.0).min()) > 1e-9
        np.testing.assert_array_equal(hole, quad <= 1.0)


# ---------------------------------------------------------------------------
# hole_rings: distances in the reciprocal metric (THY-113 P2-B)
# ---------------------------------------------------------------------------
def _hex_q(offset: np.ndarray) -> np.ndarray:
    """|ΔQ| (Å⁻¹) of index offsets (…, 3) on the 0.1 r.l.u. grid of the
    hexagonal cell above, written out by hand: a* = A·(1, 0, 0),
    b* = A·(½, √3/2, 0), c* = C·(0, 0, 1), A = 4π/(√3·a), C = 2π/c."""
    a, _, c = HEXAGONAL[:3]
    big_a, big_c = 4 * np.pi / (np.sqrt(3.0) * a), 2 * np.pi / c
    d = 0.1 * offset
    qx = big_a * (d[..., 0] + 0.5 * d[..., 1])
    qy = big_a * np.sqrt(3.0) / 2 * d[..., 1]
    qz = big_c * d[..., 2]
    return np.sqrt(qx * qx + qy * qy + qz * qz)


def test_hole_rings_on_a_hexagonal_cell_are_shells_in_q():
    """Two one-voxel holes: every other voxel within the last edge belongs to
    the nearer hole by |ΔQ| and to the shell of that distance.  The counts
    and the median of each shell (the data are the distance to the nearer
    hole, so a voxel in the wrong shell moves it) against a brute-force
    count.  Before the fix the distance was taken as if a* and b* met at a
    right angle, off by up to 41 % on this cell."""
    from nebula3d.analysis.bragg_qa import hole_rings

    vol = _noise_volume(HEXAGONAL)
    centres = np.array([(12, 18, 20), (27, 23, 21)])
    punched = np.zeros((N, N, N), dtype=bool)
    punched[tuple(centres.T)] = True
    index = np.stack(np.meshgrid(*(np.arange(N),) * 3, indexing="ij"), axis=-1)
    dist = np.stack([_hex_q(index - c) for c in centres])  # (2, N, N, N)
    near, d = np.argmin(dist, axis=0), np.min(dist, axis=0)
    edges = np.array([0.0, 0.25, 0.5, 0.75, 1.0])
    reach = (d > 0) & (d <= edges[-1])
    # no voxel within reach is as far from one hole as from the other, nor on an edge
    assert float(np.abs(dist[0] - dist[1])[reach].min()) > 1e-9
    assert float(np.abs(d[reach][:, None] - edges[None, :]).min()) > 1e-9
    data = np.where(punched, 100.0, d)
    rings = hole_rings(dataclasses.replace(vol, data=data, mask=~punched), punched,
                       edges_q=edges, min_count=1)
    for hole in range(2):
        for i in range(edges.size - 1):
            shell = reach & (near == hole) & (d >= edges[i]) & (d < edges[i + 1])
            assert int(rings.count[hole, i]) == int(shell.sum()), (hole, i)
            assert float(rings.median[hole, i]) == pytest.approx(float(np.median(d[shell])),
                                                                 rel=1e-12)


def _oblique_distance_of(ub: np.ndarray, axes: tuple, hole: tuple[int, int, int],
                         reach: float) -> tuple[np.ndarray, np.ndarray]:
    """``bragg_qa._oblique_hole_distance`` on a grid of *axes* with one
    one-voxel hole: the distance and label it gives every voxel."""
    from scipy import ndimage

    from nebula3d.analysis.bragg_qa import _oblique_hole_distance

    shape = tuple(len(a) for a in axes)
    vol = HKLVolume(data=np.zeros(shape), sigma=np.ones(shape), mask=np.ones(shape, dtype=bool),
                    h_axis=np.asarray(axes[0], dtype=np.float64),
                    k_axis=np.asarray(axes[1], dtype=np.float64),
                    l_axis=np.asarray(axes[2], dtype=np.float64), ub_matrix=ub)
    punched = np.zeros(shape, dtype=bool)
    punched[hole] = True
    labels, _ = ndimage.label(punched)
    return _oblique_hole_distance(vol, punched, labels, reach)


# a* and b* of unit length at 60°, c* of unit length at right angles to both
_UNIT_60 = np.array([[1.0, 0.5, 0.0], [0.0, np.sqrt(3.0) / 2, 0.0], [0.0, 0.0, 1.0]])


def test_hole_distance_on_an_unevenly_spaced_axis_finds_the_near_neighbour():
    """H = (0, 10, 10.1), a hole at H = 10, reach 0.2 Å⁻¹: the voxel at
    H = 10.1 is 0.1·|a*| = 0.1 Å⁻¹ from it.  The pre-selection's bound must
    use the axis's smallest step (0.1), not its first (10), or it is cut."""
    dist, near = _oblique_distance_of(_UNIT_60, ([0.0, 10.0, 10.1], [0.0], [0.0]), (1, 0, 0), 0.2)
    assert dist[2, 0, 0] == pytest.approx(0.1, rel=1e-9)
    assert near[2, 0, 0] == 1
    assert dist[0, 0, 0] > 0.2  # 10 Å⁻¹ away: past the reach (its distance, or inf if not asked)


@pytest.mark.parametrize("m", [1, 2, 3])
def test_hole_distance_keeps_a_voxel_at_exactly_the_reach(m):
    """A voxel m steps along c* from the hole, with the reach set to its own
    distance |UB·(hkl_v − hkl_h)| (c* is the cell's shortest axis, the
    smallest singular direction, so it sits exactly on the pre-selection's
    bound): it must keep that distance and the hole's label, not come back
    as beyond the reach by a rounding error in the bound."""
    gamma = np.radians(118.6)
    ub = np.array([[1.9, 1.7 * np.cos(gamma), 0.0], [0.0, 1.7 * np.sin(gamma), 0.0],
                   [0.0, 0.0, 0.3]])
    ax = (np.arange(9) - 4) * 0.02
    centre = np.array([ax[4], ax[4], ax[4]])
    reach = float(np.linalg.norm(ub @ (np.array([ax[4], ax[4], ax[4 + m]]) - centre)))
    dist, near = _oblique_distance_of(ub, (ax, ax, ax), (4, 4, 4), reach)
    assert dist[4, 4, 4 + m] == pytest.approx(reach, rel=1e-12)
    assert near[4, 4, 4 + m] == 1
