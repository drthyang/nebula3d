"""Tests for nebula3d.visualization slice extraction and colour limits."""

import matplotlib

matplotlib.use("Agg")  # headless; no display needed

import dataclasses
from types import SimpleNamespace

import numpy as np
import pytest

from nebula3d.core import HKLVolume
from nebula3d.visualization import (
    extract_slice,
    interactive_slices,
    plot_overview,
    plot_slice,
)
from nebula3d.visualization.interactive import _take_plane
from nebula3d.visualization.slices import _PLANE, _interp_plane, extract_slice_dpdf


def _ramp_volume(shape=(5, 6, 7)):
    """Volume whose intensity varies linearly along L, so the interpolated
    plane value is analytically predictable."""
    h0, h1 = -2.0, 2.0
    k0, k1 = -3.0, 3.0
    l0, l1 = 0.0, 3.0
    ub = 2 * np.pi * np.eye(3) / 4.0
    l_axis = np.linspace(l0, l1, shape[2])
    # data[h,k,l] = l-coordinate value (independent of h,k)
    data = np.broadcast_to(l_axis, shape).astype(np.float64).copy()
    return HKLVolume.from_arrays(
        data, (h0, h1), (k0, k1), (l0, l1), ub_matrix=ub
    ), l_axis


def test_extract_slice_nearest_snaps_to_grid():
    vol, l_axis = _ramp_volume()
    target = 0.3333
    sl = extract_slice(vol, "hk", target, interp=False)
    nearest = float(l_axis[np.argmin(np.abs(l_axis - target))])
    # every voxel equals the snapped L value (ramp along L)
    assert np.allclose(sl.data, nearest)
    assert f"{nearest:.4g}" in sl.cut_label


@pytest.mark.parametrize("axis, value, index", [
    (np.linspace(-2, 2, 21), 1.1, 15),
    (np.linspace(-0.2, 8.2, 15), 0.1, 0),
    (np.arange(-10, 11) / 5, 1.1, 15),
    (np.arange(-10, 11) / 5, 1.1 - 1e-12, 15),
    (np.arange(-10, 11) / 5, 1.1 + 1e-12, 16),
    (np.arange(-2, 3), -0.5, 1),
    (np.arange(-2, 3), 0.5, 2),
    (np.array([3.5, 1.2, 1.0, -1.0]), 1.1, 1),
    (np.array([3.5, 1.2, 1.0, -1.0]), 1.1 - 1e-12, 2),
    (np.array([0, 1 - np.finfo(float).eps, 1, 2]), 1, 2),
])
def test_nearest_plane_uses_first_index_at_midpoint(axis, value, index):
    # Encode the plane index in its pixels, independently of the coordinate.
    data = np.broadcast_to(np.arange(len(axis))[:, None, None], (len(axis), 2, 3)).astype(float)
    k, l = np.arange(2), np.arange(3)
    vol = SimpleNamespace(data=data, mask=np.ones_like(data, bool), h_axis=axis, k_axis=k, l_axis=l)
    pdf = SimpleNamespace(data=data, x_axis=axis, y_axis=k, z_axis=l,
                          ub_matrix=None, cell_angles=(90, 90, 90))
    regular = extract_slice(vol, "0kl", value)
    slider = _take_plane(vol, "kl", value)
    real = extract_slice_dpdf(pdf, "yz", value)
    for sl in (regular, slider, real):
        assert np.all(sl.data == index)
    assert regular.cut_value == real.cut_value == axis[index]
    assert regular.cut_label == slider.cut_label == f"H = {axis[index]:.4g} r.l.u."
    assert real.cut_label == f"X = {axis[index]:.2g} Å"


def test_extract_slice_interp_honours_offgrid_value():
    vol, l_axis = _ramp_volume()
    target = 0.3333
    assert target not in set(l_axis)  # genuinely off-grid
    sl = extract_slice(vol, "hk", target, interp=True)
    # ramp along L => interpolated plane equals the exact target everywhere
    assert np.allclose(sl.data, target, atol=1e-9)
    assert "0.3333" in sl.cut_label


def test_extract_slice_interp_is_nan_aware():
    vol, l_axis = _ramp_volume()
    # mask out one bracketing plane's voxel; interp should fall back to the other
    i1 = int(np.searchsorted(l_axis, 0.3333))
    vol.mask[0, 0, i1] = False
    sl = extract_slice(vol, "hk", 0.3333, interp=True)
    assert np.isfinite(sl.data[0, 0])  # no NaN bleed at the masked corner


def test_interp_out_of_range_clamps():
    vol, l_axis = _ramp_volume()
    below = extract_slice(vol, "hk", -100.0, interp=True)
    above = extract_slice(vol, "hk", 100.0, interp=True)
    assert np.allclose(below.data, l_axis[0])
    assert np.allclose(above.data, l_axis[-1])


def test_swapped_plane_is_transpose():
    # asymmetric shape so a transpose is unambiguous
    data = np.arange(3 * 4 * 5, dtype=float).reshape(3, 4, 5)  # (H, K, L)
    vol = HKLVolume.from_arrays(data, (-1, 1), (-2, 2), (-3, 3))
    for a, b in [("kl", "lk"), ("hl", "lh"), ("hk", "kh")]:
        A = extract_slice(vol, a, 0.0)
        B = extract_slice(vol, b, 0.0)
        assert B.data.shape == A.data.shape[::-1]
        assert np.array_equal(B.data, A.data.T)
        # axes and labels swap too
        assert np.array_equal(B.y_axis, A.x_axis)
        assert np.array_equal(B.x_axis, A.y_axis)
        assert (B.y_label, B.x_label) == (A.x_label, A.y_label)


def test_mantid_aliases_map_to_principal_planes():
    data = np.arange(3 * 4 * 5, dtype=float).reshape(3, 4, 5)
    vol = HKLVolume.from_arrays(data, (-1, 1), (-2, 2), (-3, 3))
    for alias, principal in [("0kl", "kl"), ("h0l", "hl"), ("hk0", "hk")]:
        assert np.array_equal(
            extract_slice(vol, alias, 0.0).data,
            extract_slice(vol, principal, 0.0).data,
        )


def test_plot_slice_vmin_vmax_set_clim():
    vol, _ = _ramp_volume()
    ax = plot_slice(vol, "hk", 0.5, vmin=0.1, vmax=0.9)
    assert ax.images[0].get_clim() == (0.1, 0.9)


def test_plot_overview_shares_vmin_vmax_across_slices():
    vol, _ = _ramp_volume()
    fig = plot_overview(vol, vmin=0.2, vmax=0.8)
    slice_clims = [a.images[0].get_clim() for a in fig.axes if a.images]
    assert slice_clims  # three slice panels have images
    assert all(c == (0.2, 0.8) for c in slice_clims)


def test_interactive_slices_hkl_selector_retargets_slider():
    import matplotlib.pyplot as plt

    vol, _ = _ramp_volume()
    fig = interactive_slices(
        [("data", vol)],
        plane="0kl",
        value=0.0,
        value_slider=True,
        plane_selector=True,
        show=False,
    )
    try:
        widgets = fig._nebula3d_widgets
        s_val = widgets[3]
        plane_radio = widgets[4]

        assert s_val.label.get_text() == "H plane"
        assert s_val.valmin == float(vol.h_axis.min())
        assert s_val.valmax == float(vol.h_axis.max())

        plane_radio.set_active(1)
        assert s_val.label.get_text() == "K plane"
        assert s_val.valmin == float(vol.k_axis.min())
        assert s_val.valmax == float(vol.k_axis.max())
        assert "K =" in fig._suptitle.get_text()
        assert fig.axes[0].get_xlabel() == "H (r.l.u.)"
        assert fig.axes[0].get_ylabel() == "L (r.l.u.)"

        plane_radio.set_active(2)
        assert s_val.label.get_text() == "L plane"
        assert s_val.valmin == float(vol.l_axis.min())
        assert s_val.valmax == float(vol.l_axis.max())
        assert "L =" in fig._suptitle.get_text()
        assert fig.axes[0].get_xlabel() == "H (r.l.u.)"
        assert fig.axes[0].get_ylabel() == "K (r.l.u.)"
    finally:
        plt.close(fig)


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
def test_extract_slice_masks_only_its_plane_and_equals_the_masked_volume(dtype, monkeypatch):
    # A slice is the plane of masked_data() (NaN where masked), bit for bit,
    # without building that volume-sized copy: the server cuts many planes of
    # several large volumes at once.
    rng = np.random.default_rng(3)
    shape = (6, 7, 8)
    vol = HKLVolume.from_arrays(rng.normal(size=shape), (-1, 1), (-2, 2), (-3, 3), dtype=dtype)
    vol = dataclasses.replace(vol, mask=rng.random(shape) > 0.3)
    masked = vol.masked_data()
    assert np.isnan(masked).any() and np.isfinite(masked).any()
    monkeypatch.setattr(HKLVolume, "masked_data",
                        lambda self: pytest.fail("the whole volume was copied for one slice"))
    for plane, (fixed_attr, dim, *_, transpose) in _PLANE.items():
        axis = getattr(vol, fixed_attr)

        def of_masked(i, dim=dim, transpose=transpose):
            cut = np.take(masked, i, axis=dim)
            return cut.T if transpose else cut

        for i in range(axis.size):
            got = extract_slice(vol, plane, float(axis[i])).data
            assert got.dtype == dtype
            np.testing.assert_array_equal(got, of_masked(i))
            slider = _take_plane(vol, plane, float(axis[i]))
            assert slider.data.dtype == np.float64
            np.testing.assert_array_equal(slider.data, got)
        # Between two planes, and clamped beyond both ends.
        for value in (float(axis[1] + 0.3 * (axis[2] - axis[1])), -100.0, 100.0):
            want, _ = _interp_plane(of_masked, axis, value)
            np.testing.assert_array_equal(
                extract_slice(vol, plane, value, interp=True).data, want)
