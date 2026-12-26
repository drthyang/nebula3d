# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The mask in a text volume (.hkl, .dat, .txt).

NEBULA3D writes six columns, ``h k l I sigma valid``, under a header line that
names them.  Read back, the sixth is the mask.  Files are written here by hand
as well, so that what is expected does not come from NEBULA3D's own writer.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

import nebula3d
from nebula3d import HKLVolume

HEADER = "# h k l I sigma valid"
SUFFIXES = (".hkl", ".dat", ".txt")

# Four voxels at k = l = 0; the second and the fourth are rejected.
ROWS = ((0, 0, 0, 10.0, 1.0, 1), (1, 0, 0, 900.0, 30.0, 0),
        (2, 0, 0, 12.0, 1.5, 1), (3, 0, 0, 800.0, 28.0, 0))


def _write(path: Path, head: str | None, rows=ROWS, ncols: int = 6) -> Path:
    lines = [] if head is None else [head]
    lines += [" ".join(str(v) for v in r[:ncols]) for r in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _volume(seed: int = 0) -> HKLVolume:
    """5 × 4 × 3 voxels, a third of them rejected, with values under the mask."""
    rng = np.random.default_rng(seed)
    shape = (5, 4, 3)
    mask = rng.random(shape) > 1 / 3
    assert mask.any() and not mask.all()
    data = np.round(rng.uniform(1, 9, shape), 3)
    data[~mask] = 5000.0  # a Bragg peak that was rejected
    return HKLVolume(
        data=data, sigma=np.round(rng.uniform(0.1, 1, shape), 3), mask=mask,
        h_axis=np.arange(5) * 0.5, k_axis=np.arange(4) * 0.25, l_axis=np.arange(3.0))


@pytest.mark.parametrize("suffix", SUFFIXES)
def test_the_mask_comes_back(tmp_path, suffix):
    vol = _volume()
    path = tmp_path / f"v{suffix}"
    nebula3d.save(vol, path)
    back = nebula3d.load(path)
    np.testing.assert_array_equal(back.mask, vol.mask)
    np.testing.assert_array_equal(back.data, vol.data)  # also under the mask
    np.testing.assert_array_equal(back.sigma, vol.sigma)


def test_rejected_voxels_of_a_file_written_by_hand(tmp_path):
    vol = nebula3d.load(_write(tmp_path / "v.txt", HEADER))
    assert vol.mask[:, 0, 0].tolist() == [True, False, True, False]
    assert vol.data[:, 0, 0].tolist() == [10.0, 900.0, 12.0, 800.0]
    assert np.nansum(vol.masked_data()) == 22.0  # 10 + 12, not 1722


@pytest.mark.parametrize("valid", ["nan", "inf", -1, 0.5, 2])
def test_only_1_is_measured(tmp_path, valid):
    """NEBULA3D writes 0 and 1; whatever else stands there does not say
    that the voxel was measured."""
    rows = ((0, 0, 0, 10.0, 1.0, 1), (1, 0, 0, 900.0, 30.0, valid), (2, 0, 0, 12.0, 1.5, "1.0"))
    vol = nebula3d.load(_write(tmp_path / "v.txt", HEADER, rows=rows))
    assert vol.mask[:, 0, 0].tolist() == [True, False, True]


def test_the_order_of_the_rows_does_not_matter(tmp_path):
    vol = nebula3d.load(_write(tmp_path / "v.txt", HEADER, rows=ROWS[::-1]))
    assert vol.mask[:, 0, 0].tolist() == [True, False, True, False]


def test_a_nan_under_the_mask_and_a_missing_row_stay_rejected(tmp_path):
    rows = ((0, 0, 0, 10.0, 1.0, 1), (1, 0, 0, "nan", "nan", 0),
            (2, 0, 0, "nan", 1.0, 1), (0, 1, 0, 3.0, 1.0, 1))
    vol = nebula3d.load(_write(tmp_path / "v.txt", HEADER, rows=rows))
    assert vol.mask[:, :, 0].tolist() == [[True, True], [False, False], [False, False]]
    assert np.isfinite(vol.data).all()


@pytest.mark.parametrize("head", [
    None, "# h k l I sigma multiplicity", "# h k l I sigma flag", "# made elsewhere",
    "# h k l I sigma valid batch"])
def test_a_sixth_column_from_elsewhere_is_not_a_mask(tmp_path, head):
    vol = nebula3d.load(_write(tmp_path / "v.txt", head))
    assert vol.mask.all()


def test_the_header_counts_only_above_the_data(tmp_path):
    path = _write(tmp_path / "v.txt", None)
    path.write_text(path.read_text(encoding="utf-8") + HEADER + "\n", encoding="utf-8")
    assert nebula3d.load(path).mask.all()


def test_the_header_is_found_below_another_comment(tmp_path):
    vol = nebula3d.load(_write(tmp_path / "v.txt", "# my sample\n\n#h  k l I sigma  valid"))
    assert vol.mask[:, 0, 0].tolist() == [True, False, True, False]


@pytest.mark.parametrize("ncols", [4, 5])
def test_our_header_over_fewer_columns_reads_as_before(tmp_path, ncols):
    vol = nebula3d.load(_write(tmp_path / "v.txt", HEADER, ncols=ncols))
    assert vol.mask.all()
    assert vol.sigma_estimated == (ncols == 4)

