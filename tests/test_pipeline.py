"""End-to-end integration test of the full pipeline on synthetic data.

Exercises the real API:
    PatchedRingModel → bragg_mask → backfill_bragg
    → compute_delta_pdf
"""

import dataclasses
import warnings

import numpy as np
import pytest

from nebula3d.analysis import backfill_bragg, bragg_mask, compute_delta_pdf
from nebula3d.core import HKLVolume
from nebula3d.preprocessing import PatchedRingModel
from nebula3d.preprocessing.ring_model import _gaussian

RING_Q = 2.6
RING_SIGMA = 0.08


def _azimuthal_texture(vol: HKLVolume) -> np.ndarray:
    """T(phi) = 1 + 0.3 cos(2 phi) in the hk0 plane — anisotropic ring."""
    H, K, L = vol.hkl_grid()
    hkl = np.stack([H, K, L], axis=-1)
    Q = hkl @ vol.ub_matrix.T
    phi = np.arctan2(Q[..., 1], Q[..., 0])
    return 1.0 + 0.3 * np.cos(2 * phi)


def _synthetic_vol(shape=(25, 25, 25), seed=0):
    rng = np.random.default_rng(seed)
    h = np.linspace(-3, 3, shape[0])
    k = np.linspace(-3, 3, shape[1])
    l = np.linspace(-3, 3, shape[2])
    ub = 2 * np.pi * np.eye(3) / 4.0
    vol = HKLVolume.from_arrays(
        np.ones(shape), (h[0], h[-1]), (k[0], k[-1]), (l[0], l[-1]), ub_matrix=ub
    )
    q_mag = vol.q_magnitude()
    H, K, L = vol.hkl_grid()

    diffuse = 1.0 + 0.4 * np.cos(np.pi * H) * np.cos(np.pi * K) + 0.2 * np.cos(2 * np.pi * L)
    ring = _azimuthal_texture(vol) * _gaussian(q_mag, 60.0, RING_Q, RING_SIGMA)

    bragg = np.zeros(shape)
    for hb, kb, lb in [(0, 0, 0), (1, 0, 0), (0, 1, 0), (-1, 0, 0)]:
        ih = int(np.argmin(np.abs(h - hb)))
        ik = int(np.argmin(np.abs(k - kb)))
        il = int(np.argmin(np.abs(l - lb)))
        bragg[ih, ik, il] = 500.0

    data = diffuse + ring + bragg + rng.normal(0, 0.05, shape)
    return HKLVolume.from_arrays(data, (h[0], h[-1]), (k[0], k[-1]), (l[0], l[-1]), ub_matrix=ub)


def test_full_pipeline_runs_and_produces_finite_dpdf():
    vol = _synthetic_vol()

    # (1) Factored ring model: fit with an explicit hint, then subtract.
    model = PatchedRingModel(n_patches=24, n_fourier=4, n_radial_bins=30,
                             snr_mask_threshold=2.0)
    fitted = model.fit(vol, ring_hints=[RING_Q])
    assert len(fitted.rings) == 1
    assert np.isfinite(fitted.rank1_variance)
    vol2, I_ring = model.subtract(vol, fitted)
    assert np.isfinite(vol2.data).all()
    assert np.isfinite(I_ring).all()

    # (2) Bragg punch (the ring model's SNR mask stays masked too).
    b_keep = bragg_mask(vol2, punch_frame="q", punch_q_radius=0.35 * np.pi / 2)
    punched = vol2.mask & ~b_keep
    vol2.apply_mask(b_keep)
    assert not vol2.mask.all()

    # (3) Backfill every punched hole from its surroundings.  The box corners
    # the ring model left unmodelled reach the box edge, so they stay masked.
    vol_diffuse = backfill_bragg(vol2, method="laplace", punched=punched)
    assert np.isfinite(vol_diffuse.data).all()
    assert vol_diffuse.mask[punched | vol2.mask].all()

    # (4) 3D-ΔPDF.
    dpdf = compute_delta_pdf(vol_diffuse, apodization="hann", zero_pad=False)
    assert dpdf.data.shape == vol.data.shape
    assert np.isfinite(dpdf.data).all()


def test_bragg_local_backfill_uses_nearby_background_level():
    data = np.ones((9, 9, 9), dtype=float) * 0.5
    sigma = np.ones_like(data) * 0.1
    vol = HKLVolume.from_arrays(data, (-1, 1), (-1, 1), (-1, 1), sigma=sigma)
    vol.data[4, 4, 4] = 100.0
    vol.mask[4, 4, 4] = False

    filled = backfill_bragg(vol, method="local", local_radius=1)

    assert filled.mask.all()
    assert abs(float(filled.data[4, 4, 4]) - 0.5) < 1e-12


def test_direct_beam_fill_uses_background_outside_not_adjacent_halo():
    # Background 0.3 everywhere, a punched/unmeasured beam ball at the origin
    # (|Q|<=0.25) wrapped in a negative over-subtraction halo (|Q| 0.25–0.40)
    # that hugs the beam.  The direct-beam fill should reach *past* the halo to
    # the true background, whereas the generic dilated-shell fill is pulled into
    # the halo.
    n = 41
    data = np.full((n, n, n), 0.3, dtype=float)
    vol = HKLVolume.from_arrays(data, (-1, 1), (-1, 1), (-1, 1))
    q = vol.q_magnitude()
    holes = q <= 0.25
    halo = (q > 0.25) & (q <= 0.40)
    vol.data[holes] = -9.0
    vol.mask[holes] = False
    vol.data[halo] = -2.0
    i0 = n // 2

    new = backfill_bragg(vol, method="local", direct_beam_fill=True,
                         direct_beam_q_gap=0.2, direct_beam_q_width=0.15)
    old = backfill_bragg(vol, method="local", direct_beam_fill=False)

    assert np.isfinite(new.data).all()
    # NEW: whole beam ball replaced with the ~0.3 background sampled outside.
    assert abs(float(new.data[i0, i0, i0]) - 0.3) < 0.05
    assert np.allclose(new.data[holes | halo], new.data[i0, i0, i0])
    # OLD: generic fill samples the adjacent −2 halo, so it goes negative.
    assert float(old.data[i0, i0, i0]) < 0.0

    # The Laplace method routes the beam through the same outside-|Q| fill.
    lap = backfill_bragg(vol, method="laplace", direct_beam_q_gap=0.2,
                         direct_beam_q_width=0.15)
    np.testing.assert_allclose(lap.data[holes | halo], 0.3)


@pytest.mark.parametrize("method", ["laplace", "local", "q_shell"])
@pytest.mark.parametrize("step, shadow", [(0.04, False), (0.055, False), (0.063, True)])
def test_direct_beam_and_measured_ring_share_the_outer_level(method, step, shadow):
    from scipy import ndimage

    from nebula3d.pipeline import BackfillParams, PunchParams, backfill, punch_bragg_output

    vol = HKLVolume.from_arrays(np.full((41,) * 3, 5.0), *[(-0.8, 0.8)] * 3,
                                ub_matrix=np.eye(3) * step / 0.04)
    beam = punch_bragg_output(vol, PunchParams(mode="integer")).punched
    # Above 0.05 the Q cutoff alone misses the entire one-voxel ring.
    band = ndimage.binary_dilation(beam) & ~beam
    vol.data[band] = -3.0
    vol.sigma[band] = 20.0
    notes = []

    def run():
        punched = np.zeros_like(beam) if shadow else ~vol.mask
        return backfill(vol, BackfillParams(method=method), punched=punched,
                        progress=lambda s, st, f, m: notes.append(m))

    # With a measured origin even a nearby punch must leave the ring alone.
    vol.mask[22, 20, 20] = False
    clear = run()
    np.testing.assert_array_equal(clear.data[band], vol.data[band])
    assert not any("direct beam" in m for m in notes)

    vol.mask[:] = ~beam
    filled = run()
    np.testing.assert_array_equal(filled.data[beam | band], 5.0)
    np.testing.assert_array_equal(filled.sigma[band], np.sqrt(5.0))
    keep = vol.mask & ~band
    np.testing.assert_array_equal(filled.data[keep], vol.data[keep])
    np.testing.assert_array_equal(filled.sigma[keep], vol.sigma[keep])
    assert [m for m in notes if "direct beam" in m] == [
        f"direct beam: filled the hole and {band.sum():,} measured voxels "
        "from the outer shell (within 0.05 1/A in Q, at least the next voxel)"]


@pytest.mark.parametrize("method", ["laplace", "local", "q_shell"])
@pytest.mark.parametrize("group", [None, "6/mmm", "-3"])
def test_coarse_beam_band_includes_equivalent_face_neighbours(method, group):
    from nebula3d.pipeline import BackfillParams, backfill
    from nebula3d.symmetry import GridSymmetry, laue_group

    ub = np.array([[1, 0.5, 0], [0, np.sqrt(0.75), 0], [0, 0, 1.2]]) * 0.063
    vol = HKLVolume.from_arrays(np.full((13,) * 3, 5.0), *[(-6, 6)] * 3, ub_matrix=ub)
    vol.mask[6, 6, 6] = False
    h, k, l = np.indices(vol.shape) - 6
    faces = abs(h) + abs(k) + abs(l) == 1
    # Both rotations take a face neighbour to the (1, -1, 0) diagonal.
    diagonals = (abs(h) == 1) & (k == -h) & (l == 0)
    vol.data[faces | diagonals] = -3.0
    vol.sigma[faces | diagonals] = 20.0
    symmetry = GridSymmetry.for_volume(vol, laue_group(group).ops) if group else None
    notes = []
    filled = backfill(vol, BackfillParams(method=method), symmetry=symmetry,
                      progress=lambda s, st, f, m: notes.append(m))
    band = faces | diagonals if group else faces
    np.testing.assert_array_equal(filled.data != vol.data, band)
    np.testing.assert_array_equal(filled.sigma != vol.sigma, band)
    np.testing.assert_array_equal(filled.data[band], 5.0)
    np.testing.assert_array_equal(filled.sigma[band], filled.sigma[6, 6, 6])
    assert any(f"{band.sum()} measured voxels" in m for m in notes)


@pytest.mark.parametrize("steps, edge, node", [
    ((0.063, 0.063, 0.0693), 0.18, (3, 2, 2)),
    ((0.03, 0.03, 0.12), 0.09, (0, 0, 2)),
])
def test_a_gap_after_the_origin_step_leaves_a_bridged_node_its_own_fill(steps, edge, node):
    vol = HKLVolume.from_arrays(np.full((25,) * 3, 5.0), *[(-12, 12)] * 3,
                                ub_matrix=np.diag(steps))
    q = vol.q_magnitude()
    beam = q <= edge
    if node == (0, 0, 2):
        beam[12, 12, 13] = True  # bridge along the coarse axis
        vol.data[8, 12, 12] = -3.0  # one fine step outside the hole
    vol.mask[beam] = False
    pos = tuple(12 + i for i in node)
    vol.mask[pos] = False
    vol.data[tuple(slice(i - 1, i + 2) for i in pos)] = 9.0

    filled = backfill_bragg(vol, method="local", local_radius=1)
    np.testing.assert_array_equal(filled.data[beam], 5.0)
    assert filled.data[8, 12, 12] == 5.0
    assert filled.data[pos] == 9.0


def test_beam_band_follows_the_q_metric_and_skips_other_holes():
    # The hexagonal sixfold maps an axial step to a diagonal of the same length.
    ub = [[0.05, 0.025, 0], [0, 0.025 * np.sqrt(3), 0], [0, 0, 0.005]]
    vol = HKLVolume.from_arrays(np.full((25,) * 3, 5.0), *[(-12, 12)] * 3,
                                ub_matrix=np.array(ub))
    vol.mask[12, 12, 12] = False
    vol.data[13, 11, 12] = vol.data[13, 13, 12] = -3.0
    vol.data[12, 12, 2] = -3.0  # ten steps on the fine axis
    vol.data[11:14, 11:14, 21:24] = 9.0
    vol.mask[12, 12, 22] = False

    filled = backfill_bragg(vol, method="local", local_radius=1)
    assert filled.data[13, 11, 12] == 5.0
    assert filled.data[13, 13, 12] == -3.0
    assert filled.data[12, 12, 2] == 5.0
    assert filled.data[12, 12, 22] == 9.0


def _ramp_vol(n=15):
    """A linear ramp: harmonic, so an exact Laplace fill must reproduce it."""
    i, j, k = np.meshgrid(*(np.arange(n),) * 3, indexing="ij")
    data = 0.3 + 0.10 * i + 0.05 * j - 0.02 * k
    return HKLVolume.from_arrays(data.astype(float), (-1, 1), (-1, 1), (-1, 1)), data


def test_bragg_laplace_backfill_continues_surrounding_gradient():
    for gap in (0, 1, 2):
        vol, truth = _ramp_vol()
        vol.mask[5:8, 5:8, 4:9] = False       # an elongated Bragg hole
        vol.mask[10, 3, 11] = False           # and a single-voxel one
        vol.data[~vol.mask] = 100.0

        filled = backfill_bragg(vol, method="laplace", laplace_gap=gap,
                                direct_beam_fill=False)

        assert filled.mask.all()
        np.testing.assert_allclose(filled.data, truth, atol=1e-8)


def test_bragg_local_backfill_is_flat_where_laplace_follows_gradient():
    vol, truth = _ramp_vol()
    vol.mask[5:8, 5:8, 4:9] = False
    local = backfill_bragg(vol, method="local", direct_beam_fill=False)
    # the flat median plateau misses the ramp by up to its half-width
    assert np.abs(local.data - truth)[~vol.mask].max() > 0.1


def test_bragg_laplace_gap_takes_boundary_past_leaked_bragg_tail():
    from scipy import ndimage

    data = np.ones((15, 15, 15))
    vol = HKLVolume.from_arrays(data, (-1, 1), (-1, 1), (-1, 1))
    hole = np.zeros(vol.shape, dtype=bool)
    hole[6:9, 6:9, 6:9] = True
    tail = ndimage.binary_dilation(
        hole, structure=ndimage.generate_binary_structure(3, 1)) & ~hole
    vol.data[hole] = 50.0
    vol.data[tail] = 5.0                      # Bragg tail just past the punch
    vol.mask[hole] = False

    adjacent = backfill_bragg(vol, method="laplace", laplace_gap=0,
                              direct_beam_fill=False)
    past = backfill_bragg(vol, method="laplace", laplace_gap=1,
                          direct_beam_fill=False)

    assert adjacent.data[hole].min() > 4.0    # pulled up to the tail level
    np.testing.assert_array_equal(adjacent.data[tail], 5.0)  # only the punch changes
    # the fill also replaces the band it skips, so no bright rim is left
    # around a fill that never saw it
    np.testing.assert_allclose(past.data[hole | tail], 1.0, atol=1e-8)


def test_bragg_laplace_orphan_hole_keeps_its_measured_band():
    from scipy import ndimage

    data = np.full((11, 11, 11), 0.5)
    vol = HKLVolume.from_arrays(data, (-1, 1), (-1, 1), (-1, 1))
    cross = ndimage.generate_binary_structure(3, 1)
    hole = np.zeros(vol.shape, dtype=bool)
    hole[5, 5, 5] = True
    band = ndimage.binary_dilation(hole, cross) & ~hole
    wall = ndimage.binary_dilation(hole, cross, iterations=2) & ~band & ~hole
    vol.data[band] = 2.0
    vol.data[wall] = 0.0                      # unmeasured all around the band
    vol.mask[wall | hole] = False
    vol.data[hole] = 100.0

    # Only the hole was punched: the wall is coverage, no boundary for the solve.
    filled = backfill_bragg(vol, method="laplace", direct_beam_fill=False, punched=hole)

    # no measured boundary: the hole gets the global median, the band its data
    assert float(filled.data[5, 5, 5]) == 0.5
    np.testing.assert_array_equal(filled.data[band], 2.0)


def test_bragg_laplace_backfill_orphan_hole_gets_global_median():
    data = np.full((9, 9, 9), 0.5)
    vol = HKLVolume.from_arrays(data, (-1, 1), (-1, 1), (-1, 1))
    for d in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
        nb = (4 + d[0], 4 + d[1], 4 + d[2])
        vol.data[nb] = 0.0                    # unmeasured all around
        vol.mask[nb] = False
    vol.data[4, 4, 4] = 100.0
    vol.mask[4, 4, 4] = False
    hole = np.zeros(vol.shape, dtype=bool)
    hole[4, 4, 4] = True

    # Only the hole was punched: its neighbours are coverage, no boundary.
    filled = backfill_bragg(vol, method="laplace", direct_beam_fill=False, punched=hole)

    assert float(filled.data[4, 4, 4]) == 0.5


def test_bragg_laplace_backfill_batches_whole_holes():
    # A cap below the total unknown count splits the solve into batches of
    # whole holes; each block is independent, so the fill must not change.
    vol, truth = _ramp_vol(21)
    for c in ((4, 4, 4), (4, 15, 10), (15, 5, 14), (16, 16, 5), (10, 10, 10)):
        vol.mask[c[0]:c[0] + 3, c[1]:c[1] + 3, c[2]:c[2] + 2] = False
    vol.data[~vol.mask] = 100.0
    notes: list[str] = []

    one = backfill_bragg(vol, method="laplace", direct_beam_fill=False)
    # each hole + its 1-voxel band is 18 + 42 = 60 unknowns
    split = backfill_bragg(vol, method="laplace", direct_beam_fill=False,
                           laplace_max_unknowns=130, report=notes.append)

    assert notes == []  # nothing oversized, CG converged
    np.testing.assert_allclose(split.data, one.data, atol=1e-8)
    np.testing.assert_allclose(split.data, truth, atol=1e-8)
    np.testing.assert_array_equal(split.sigma, one.sigma)


def test_bragg_laplace_backfill_oversized_region_gets_local_fill():
    # A masked region past the cap is a coverage gap, not a Bragg punch: it
    # gets the local shell median (bounded memory), and says so; ordinary
    # holes are still Laplace-filled.
    vol, truth = _ramp_vol(21)
    gap = (slice(3, 18), slice(3, 18), slice(12, 18))
    vol.mask[gap] = False                     # unmeasured block, enclosed (zeroed)
    vol.data[gap] = 0.0
    vol.mask[5:8, 5:8, 4:7] = False           # a Bragg punch
    vol.data[5:8, 5:8, 4:7] = 100.0
    notes: list[str] = []

    filled = backfill_bragg(vol, method="laplace", direct_beam_fill=False,
                            laplace_max_unknowns=1000, report=notes.append)
    local = backfill_bragg(vol, method="local", direct_beam_fill=False)

    assert filled.mask.all()
    assert len(notes) == 1 and "local shell median" in notes[0]
    np.testing.assert_array_equal(filled.data[gap], local.data[gap])
    np.testing.assert_allclose(filled.data[5:8, 5:8, 4:7],
                               truth[5:8, 5:8, 4:7], atol=1e-8)


def test_bragg_backfill_fills_each_punched_hole_from_its_own_surroundings():
    # A punch hole that touches unmeasured coverage (zeroed and masked by the
    # loader) used to merge with it, so the whole region shared one value set
    # by the coverage's far-away rim.  With the punch record the hole is filled
    # from the measured voxels around it, whatever it touches.
    vol, truth = _ramp_vol(21)
    vol.mask[:, :, 16:] = False               # unmeasured slab
    vol.data[:, :, 16:] = 0.0
    punched = np.zeros(vol.shape, dtype=bool)
    punched[1:4, 1:4, 13:16] = True           # a hole at the ramp's low end, touching it
    vol.mask[punched] = False
    vol.data[punched] = 100.0
    hole_level = float(truth[punched].mean())  # ~0.33; the slab rim's median is ~1.5
    # the measured voxels around the hole (the local fill's 2-voxel shell)
    from scipy import ndimage
    shell = (ndimage.binary_dilation(punched, np.ones((3, 3, 3), bool), iterations=2)
             & ~punched & vol.mask)
    notes: list[str] = []

    # unmeasured="all": the slab reaches the box edge, so by default it would
    # stay masked; here it is filled, to compare the hole with it.
    for method, kw in (("local", {}), ("laplace", {"laplace_max_unknowns": 1000})):
        merged = backfill_bragg(vol, method=method, direct_beam_fill=False,
                                report=notes.append, unmeasured="all", **kw)
        apart = backfill_bragg(vol, method=method, direct_beam_fill=False,
                               punched=punched, report=notes.append,
                               unmeasured="all", **kw)

        assert np.all(merged.data[punched] == merged.data[10, 10, 18]), method
        assert abs(float(merged.data[punched].mean()) - hole_level) > 0.5, method
        if method == "local":
            assert np.all(apart.data[punched] == np.median(vol.data[shell]))
        else:  # the ramp continues into the hole (free, not pinned, at the slab)
            np.testing.assert_allclose(apart.data[punched], truth[punched], atol=0.1)
        # the coverage itself still gets its shell median, apart from the hole
        assert np.all(apart.data[:, :, 16:] == apart.data[10, 10, 18]), method
        assert apart.mask.all()


def test_trim_coverage_edge_unmeasures_the_layer_next_to_unmeasured_space():
    from nebula3d.preprocessing import trim_coverage_edge

    vol, _ = _ramp_vol(15)
    vol.mask[:, :, 10:] = False               # unmeasured slab (zeroed by the loader)
    vol.data[:, :, 10:] = 0.0
    vol.data[:, :, 9] = 5e6                   # its barely-normalised edge layer

    assert trim_coverage_edge(vol, 1) == 15 * 15
    assert not vol.mask[:, :, 9].any() and vol.mask[:, :, :9].all()
    assert np.all(vol.data[:, :, 9] == 0.0) and np.all(vol.sigma[:, :, 9] == 0.0)
    assert trim_coverage_edge(vol, 0) == 0
    full, _ = _ramp_vol(15)                   # the volume's own faces are no edge
    assert trim_coverage_edge(full, 1) == 0 and full.mask.all()


def test_punch_records_its_holes_for_the_backfill():
    from nebula3d.pipeline import BackfillParams, PunchParams, backfill, punch_bragg

    vol, _ = _ramp_vol(21)
    for c in ((5, 5, 5), (15, 10, 12)):
        vol.data[c] = 80.0                    # two sharp peaks at integer nodes
    vol.mask[:, :, 18:] = False               # and some unmeasured coverage
    out = punch_bragg(vol, PunchParams(mode="search"))
    punched = getattr(out, "_punched")

    assert punched.any()
    np.testing.assert_array_equal(punched, vol.mask & ~out.mask)
    seen: dict[str, object] = {}
    import nebula3d.pipeline as pipeline_mod
    real = pipeline_mod.backfill_bragg

    def spy(*a, **k):
        seen["punched"] = k["punched"]
        return real(*a, **k)

    pipeline_mod.backfill_bragg = spy
    try:
        backfill(out, BackfillParams())
    finally:
        pipeline_mod.backfill_bragg = real
    assert seen["punched"] is punched


def test_pipeline_backfill_logs_laplace_notes(monkeypatch):
    import nebula3d.pipeline as pipeline_mod
    from nebula3d.pipeline import BackfillParams, backfill

    real = pipeline_mod.backfill_bragg
    monkeypatch.setattr(pipeline_mod, "backfill_bragg",
                        lambda *a, **k: real(*a, laplace_max_unknowns=1000, **k))
    vol, _ = _ramp_vol(21)
    vol.mask[:, :, 16:] = False
    events: list[tuple[str, str, str]] = []

    with warnings.catch_warnings():
        warnings.simplefilter("error")        # routed to the log, not warned
        backfill(vol, BackfillParams(method="laplace"),
                 progress=lambda s, st, f, m: events.append((s, st, m)))
        # the slab reaches the box edge: left masked, and the log says so
        assert any(st == "progress" and "left masked" in m
                   for _, st, m in events)
        events.clear()
        backfill(vol, BackfillParams(method="laplace", unmeasured="all"),
                 progress=lambda s, st, f, m: events.append((s, st, m)))

    assert any(st == "progress" and "local shell median" in m
               for _, st, m in events)


def test_bragg_laplace_backfill_keeps_float32_storage():
    vol, truth = _ramp_vol()
    vol = dataclasses.replace(vol, data=vol.data.astype(np.float32),
                              sigma=vol.sigma.astype(np.float32))
    vol.mask[5:8, 5:8, 4:9] = False

    filled = backfill_bragg(vol, method="laplace", direct_beam_fill=False)

    assert filled.data.dtype == np.float32
    assert filled.sigma.dtype == np.float32
    np.testing.assert_allclose(filled.data, truth, atol=1e-5)


def test_pipeline_backfill_default_fills_from_surroundings():
    from nebula3d.pipeline import BackfillParams

    # never the |Q|-shell level: it is biased at every lattice node
    assert BackfillParams().method == "laplace"


def test_q_magnitude_matches_meshgrid_reference():
    """The broadcast |Q| accumulation must match the meshgrid formulation.

    q_magnitude used to build the full (nh,nk,nl) meshgrid + (...,3) Cartesian
    stack (~10 volume-sized arrays); it now accumulates |Q|² from broadcast 1-D
    axes.  Same float64 math, so it must agree to rounding error on an
    arbitrary (non-orthogonal) UB matrix.
    """
    rng = np.random.default_rng(7)
    ub = rng.standard_normal((3, 3)) * 1.5 + 2.0 * np.eye(3)
    vol = HKLVolume.from_arrays(
        rng.random((13, 11, 9)), (-2, 2), (-1.5, 1.5), (-1, 1), ub_matrix=ub)

    H, K, L = vol.hkl_grid()
    hkl = np.stack([H, K, L], axis=-1)
    ref = np.linalg.norm(hkl @ ub.T, axis=-1)

    assert np.allclose(vol.q_magnitude(), ref, rtol=1e-12, atol=1e-12)
