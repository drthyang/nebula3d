# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The ΔPDF's smooth background (``subtract_smooth_bg``) where voxels hold no data.

Unmeasured voxels go into the transform's input as 0.  A plain Gaussian blur
averaged those zeros into the background, which near the edge of the coverage
came out too low, so ``I − background`` had a positive shelf there and the
shelf was transformed.  The background is now the normalised blur over the
voxels that hold data, ``G*(I·S) / G*S`` on them, and 0 where none is held:
the support's voxels when a support is given, the finite ones when not.  A
volume where every voxel holds data is blurred as before, bit for bit.

Every expectation is a known answer worked out apart from the code: a
constant's background is that constant; the normalised sum is written out in
the test with a Gaussian kernel of its own (scipy's truncation at 4σ and its
``"nearest"`` edges); the inverse returns its input.  Synthetic data only.
"""

from __future__ import annotations

import ast
import warnings
from pathlib import Path

import numpy as np
import pytest
from scipy.ndimage import gaussian_filter

from nebula3d.analysis.delta_pdf import compute_delta_pdf, invert_delta_pdf
from nebula3d.core import HKLVolume
from nebula3d.pipeline import (
    DeltaPdfParams,
    delta_pdf_settings_from_config,
    delta_pdf_transform_config,
)

N = 41  # voxels per axis, ±2 r.l.u. in steps of 0.1
UB = 0.8 * np.eye(3)


def _volume(data: np.ndarray, step: float = 0.1) -> HKLVolume:
    half = tuple((n - 1) / 2 * step for n in data.shape)
    return HKLVolume.from_arrays(data, *((-h, h) for h in half), ub_matrix=UB)


def _ball(radius: float, n: int = N, step: float = 0.1) -> np.ndarray:
    """|hkl| ≤ radius (r.l.u.): a coverage that ends inside the box."""
    a = (np.arange(n) - (n - 1) / 2) * step
    h, k, l = np.meshgrid(a, a, a, indexing="ij")
    return h * h + k * k + l * l <= radius * radius


# ---------------------------------------------------------------------------
# A constant: its background is itself, and nothing is left to transform
# ---------------------------------------------------------------------------
def test_a_constant_inside_a_support_leaves_no_shelf():
    """I = 50 on a ball of radius 1.5 r.l.u. in a ±2 box, given as the support.
    The background of a constant over the voxels that hold it is the constant,
    so I − background is 0 there and the ΔPDF of the input is 0.  Before, the
    zeros outside the ball pulled the blur down near its edge: a shelf of tens
    on a level of 50, and a ΔPDF far from 0."""
    supp = _ball(1.5)
    data = np.where(supp, 50.0, 0.0)
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # no division warning, no invalid value
        d = compute_delta_pdf(_volume(data), subtract_smooth_bg=0.5, support=supp)
    assert d.smooth_bg is not None
    np.testing.assert_allclose(d.smooth_bg[supp], 50.0, rtol=1e-12)
    assert np.all(d.smooth_bg[~supp] == 0.0)
    assert np.isfinite(d.data).all()
    assert float(np.abs(d.data).max()) < 1e-6


def test_a_constant_with_non_finite_voxels_and_no_support_leaves_no_shelf():
    """The same with the voxels outside the ball NaN and no support: the blur
    skips them as it skips unsupported ones, and they hold no background."""
    supp = _ball(1.5)
    data = np.where(supp, 50.0, np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        d = compute_delta_pdf(_volume(data), subtract_smooth_bg=0.5)
    assert d.smooth_bg is not None
    np.testing.assert_allclose(d.smooth_bg[supp], 50.0, rtol=1e-12)
    assert np.all(d.smooth_bg[~supp] == 0.0)
    assert np.isfinite(d.data).all()
    assert float(np.abs(d.data).max()) < 1e-6


# ---------------------------------------------------------------------------
# A field that varies: the normalised sum, written out
# ---------------------------------------------------------------------------
def _normalised_blur(values: np.ndarray, held: np.ndarray,
                     sigma_px: tuple[float, float, float]) -> np.ndarray:
    """Σⱼ g(i−j)·Iⱼ·Sⱼ / Σⱼ g(i−j)·Sⱼ at every voxel i with Sᵢ, NaN elsewhere.

    g is the product over the axes of exp(−½(o/σ)²) for offsets |o| ≤ ⌊4σ + ½⌋
    (only o = 0 where σ = 0), and a neighbour past a face is the face voxel
    (``mode="nearest"``).  The kernel's normalisation cancels in the ratio."""
    shape = values.shape
    radius = [int(4.0 * s + 0.5) if s > 0 else 0 for s in sigma_px]
    idx = np.indices(shape)
    num = np.zeros(shape)
    den = np.zeros(shape)
    for oh in range(-radius[0], radius[0] + 1):
        for ok in range(-radius[1], radius[1] + 1):
            for ol in range(-radius[2], radius[2] + 1):
                w = 1.0
                for o, s in zip((oh, ok, ol), sigma_px):
                    w *= np.exp(-0.5 * (o / s) ** 2) if s > 0 else 1.0
                j = tuple(np.clip(idx[d] + o, 0, shape[d] - 1)
                          for d, o in enumerate((oh, ok, ol)))
                num += w * np.where(held[j], values[j], 0.0)
                den += w * held[j]
    return np.where(held, num / np.where(held, den, 1.0), np.nan)


@pytest.mark.parametrize("sigma", [0.12, (0.12, 0.0, 0.15)], ids=["isotropic", "sigma_k=0"])
@pytest.mark.parametrize("with_support", [True, False], ids=["support", "non-finite"])
def test_a_varying_field_takes_the_normalised_sum(sigma, with_support):
    """A smooth field plus noise on a lumpy coverage (a ball with holes), on a
    15 × 13 × 11 grid of step 0.1 r.l.u.: the background at every voxel that
    holds data is the normalised sum, to rounding, and 0 elsewhere."""
    rng = np.random.default_rng(5)
    shape = (15, 13, 11)
    idx = np.indices(shape).astype(float)
    values = 20.0 + 3.0 * idx[0] - 0.4 * idx[1] ** 2 + rng.normal(0.0, 1.0, shape)
    held = _ball(0.6, n=15)[:, 1:14, 2:13] & (rng.random(shape) > 0.15)
    data = np.where(held, values, 0.0 if with_support else np.nan)
    d = compute_delta_pdf(_volume(data), subtract_smooth_bg=sigma,
                          support=held if with_support else None)
    s = (sigma, sigma, sigma) if np.isscalar(sigma) else sigma
    want = _normalised_blur(values, held, tuple(v / 0.1 for v in s))
    assert d.smooth_bg is not None
    np.testing.assert_allclose(d.smooth_bg[held], want[held], rtol=1e-10)
    assert np.all(d.smooth_bg[~held] == 0.0)


# ---------------------------------------------------------------------------
# Harmless edges
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("with_support", [True, False], ids=["support", "non-finite"])
def test_a_plane_with_no_data_under_a_zero_sigma_stays_harmless(with_support):
    """σ = (0, 0.5, 0.5): each H plane is blurred on its own.  An H plane with
    no voxel holding data has nothing to normalise by (G*S = 0 there): its
    background is 0, with no division warning, NaN or infinity anywhere."""
    supp = _ball(1.8)
    supp[25] = False  # the plane H = 0.4
    data = np.where(supp, 50.0 + np.indices(supp.shape)[1], 0.0 if with_support else np.nan)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        d = compute_delta_pdf(_volume(data), subtract_smooth_bg=(0.0, 0.5, 0.5),
                              support=supp if with_support else None)
        back = invert_delta_pdf(d)
    assert d.smooth_bg is not None
    assert np.all(d.smooth_bg[25] == 0.0)
    assert np.isfinite(d.smooth_bg).all() and np.isfinite(d.data).all()
    assert np.isfinite(back.data).all()


def test_the_inverse_returns_the_input_on_the_support_and_nothing_off_it():
    """compute → invert with a support: on the supported voxels the inverse
    gives back I (the background goes back where it was taken off); off them
    it gives 0, since no background was taken there, and marks them unreliable.
    Before, the old blur was added back off the support too."""
    supp = _ball(1.6)
    h = ((np.arange(N) - (N - 1) / 2) * 0.1)[:, None, None]
    # a curve along H, centrosymmetric as the transform's input must be (the forward
    # transform keeps the real part, so an odd field would not come back)
    data = np.where(supp, 50.0 + 4.0 * h * h, 0.0)
    d = compute_delta_pdf(_volume(data), subtract_smooth_bg=0.5, support=supp)
    back = invert_delta_pdf(d)
    reliable = back.mask
    assert reliable.any() and not reliable[~supp].any()
    np.testing.assert_allclose(back.data[reliable], data[reliable], rtol=1e-9)
    assert np.all(back.data[~supp] == 0.0)


# ---------------------------------------------------------------------------
# Where nothing moves: every voxel holds data
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("dtype", [np.float64, np.float32])
@pytest.mark.parametrize("sigma", [(0.3, 0.5, 0.0), (0.0, 0.4, 0.2), 1.5, (0.0, 1.5, 1.5)])
def test_every_voxel_holding_data_is_the_plain_blur_bit_for_bit(sigma, dtype):
    """No unmeasured voxel: the background is the plain blur, computed as it
    was (scipy's gaussian_filter, ``mode="nearest"``), to the last bit; and an
    all-True support is no support.  Dividing by G*S = G*1 there would not do:
    in float64 it moves bits at (0, 0.4, 0.2), 1.5 and (0, 1.5, 1.5)."""
    rng = np.random.default_rng(11)
    data = (30.0 + rng.normal(0.0, 2.0, (N, N, N))).astype(dtype)
    plain = compute_delta_pdf(_volume(data), subtract_smooth_bg=sigma)
    assert plain.smooth_bg is not None
    s = (sigma, sigma, sigma) if np.isscalar(sigma) else sigma
    want = gaussian_filter(data, sigma=tuple(v / 0.1 for v in s), mode="nearest")
    assert np.array_equal(plain.smooth_bg, want)
    full = compute_delta_pdf(_volume(data), subtract_smooth_bg=sigma,
                             support=np.ones(data.shape, dtype=bool))
    assert np.array_equal(full.data, plain.data)
    assert np.array_equal(full.smooth_bg, plain.smooth_bg)


# ---------------------------------------------------------------------------
# The run's stamp: a ΔPDF made with the old blur reads as stale
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("bg", [1.5, (0.0, 1.5, 1.5)])
def test_a_run_with_the_smooth_background_stamps_the_normalised_blur(bg):
    """A run with the option on ends its stamp with ``smooth_bg=normalised``,
    so a ΔPDF made with the old blur (whose stamp lacks it) no longer matches
    and is made again; the stamp still reads back as the run's settings.  A
    run with the option off keeps its stamp."""
    p = DeltaPdfParams(subtract_smooth_bg=bg)
    stamp = delta_pdf_transform_config(p)
    assert stamp.endswith(";smooth_bg=normalised")
    assert DeltaPdfParams(**delta_pdf_settings_from_config(stamp)) == p
    assert "smooth_bg=" not in delta_pdf_transform_config(DeltaPdfParams())


# ---------------------------------------------------------------------------
# The example scripts: their stamp and run_pipeline.py's guard
# ---------------------------------------------------------------------------
EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def _from_script(name: str, functions: tuple[str, ...] = (), assign: str | None = None,
                 **names: object) -> dict:
    """The named functions of ``examples/<name>`` and its assignment to
    *assign*, run in a namespace holding *names*: a script's stamp without
    running the script (it loads a volume and transforms it at import)."""
    tree = ast.parse((EXAMPLES / name).read_text(encoding="utf-8"))
    body = [n for n in tree.body
            if (isinstance(n, ast.FunctionDef) and n.name in functions)
            or (assign is not None and isinstance(n, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id == assign for t in n.targets))]
    ns: dict = {"Path": Path, **names}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(EXAMPLES / name), "exec"), ns)
    return ns


@pytest.mark.parametrize(("env", "bg", "text"), [
    ("1.5", 1.5, "1.5"), ("0,1.5,1.5", (0.0, 1.5, 1.5), "0,1.5,1.5"), ("0", None, "")])
def test_the_example_scripts_stamp_the_normalised_blur_and_the_guard_reads_it(tmp_path, env, bg,
                                                                               text):
    """examples/delta_pdf.py (and pdf_3d.py) end the stamp with
    ``smooth_bg=normalised`` when SUBTRACT_BG is on, as the pipeline does, and
    examples/run_pipeline.py expects it: a ΔPDF stamped as before the change
    reads as current only without the option.  Without it the stamps are
    what they were.  (The crop is set: with none, run_pipeline.py expects
    ``crop_hkl=,,`` and never matches, an older and separate matter.)"""
    from nebula3d.io import save_delta_pdf

    before = ("apodize=hann;gaussian_sigma=0.5;zero_pad=1;subtract_mean=1;crop_hkl=2,3,4;"
              f"subtract_bg={text}")
    settings = dict(apodize="hann", gaussian_sigma=0.5, zero_pad=True, subtract_mean=True,
                    crop_hkl=(2.0, 3.0, 4.0), subtract_bg=bg)
    written = _from_script("delta_pdf.py", ("_param_string",), "transform_config",
                           **settings)["transform_config"]
    kept = _from_script("pdf_3d.py", ("_param_string",), "transform_config",
                        **settings)["transform_config"]
    guard = _from_script("run_pipeline.py", ("_param_string", "_subtract_bg_config",
                                             "_pdf_transform_config", "_pdf_is_current"))
    expected = guard["_pdf_transform_config"](
        {"APODIZE": "hann", "GAUSSIAN_SIGMA": "0.5", "CROP_H": "2", "CROP_K": "3",
         "CROP_L": "4", "SUBTRACT_BG": env})
    key = ";smooth_bg=normalised" if bg else ""
    assert written == before + key
    assert kept == before + ";kind=3dpdf_bragg_kept" + key
    assert expected == written
    # a ΔPDF file stamped as before the change
    old = tmp_path / "old.nxs"
    a = np.linspace(-1.0, 1.0, 3)
    save_delta_pdf(old, np.zeros((3, 3, 3)), a, a, a,
                   logs={"source_file": "in.nxs", "transform_config": before})
    assert guard["_pdf_is_current"](old, "in.nxs", expected) is (bg is None)

