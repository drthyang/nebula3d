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


# ---------------------------------------------------------------------------
# Saved results made before the sixth column was read
# ---------------------------------------------------------------------------
STAGES_ON = {"rings_enabled": False, "pdf_check_figure": False}
NO_CLEANUP = {**STAGES_ON, "punch_enabled": False, "backfill_enabled": False,
              "flatten_enabled": False}
MADE = {"punch", "backfill", "flatten", "pdf", "pdf_check"}


def _made_up(rejected: bool = True, n: int = 21) -> HKLVolume:
    """Noise over a level of 5; with *rejected*, a hundredth of the voxels
    rejected at 500, none of them near Q = 0."""
    rng = np.random.default_rng(0)
    data = 5 + rng.random((n, n, n))
    mask = rng.random(data.shape) > 0.01 if rejected else np.ones(data.shape, bool)
    c = slice(n // 2 - 3, n // 2 + 4)
    mask[c, c, c] = True
    data[~mask] = 500.0
    ax = np.linspace(-2, 2, n)
    return HKLVolume(data=data, sigma=np.ones_like(data), mask=mask,
                     h_axis=ax, k_axis=ax, l_axis=ax)


def _run_as_before(monkeypatch, raw, params, proc):
    """A run by the code before: the sixth column not read, and nothing about
    it in the records."""
    from nebula3d import pipeline
    from nebula3d.io import hkl_reader

    with monkeypatch.context() as old:
        old.setattr(hkl_reader, "_names_our_columns", lambda _path: False)
        old.setattr(pipeline, "_MASK_COLUMNS", {})
        return pipeline.run_pipeline(raw, params, proc_dir=proc)


@pytest.mark.parametrize("on, again", [(STAGES_ON, MADE), (NO_CLEANUP, {"pdf", "pdf_check"})],
                         ids=["all stages", "the ΔPDF alone"])
def test_results_made_with_the_mask_lost_are_made_again_once(tmp_path, monkeypatch, on, again):
    from nebula3d.io import load_delta_pdf
    from nebula3d.pipeline import PipelineParams, resume_plan, run_pipeline

    raw, p, proc = tmp_path / "v.txt", PipelineParams(**on), tmp_path / "processed"
    nebula3d.save(_made_up(), raw)
    paths = _run_as_before(monkeypatch, raw, p, proc)
    wrong = np.array(load_delta_pdf(paths.delta_pdf).data)

    plan = resume_plan(raw, p, proc_dir=proc)
    assert set(plan) == again
    first = "punch" if "punch" in again else "pdf"
    assert plan[first] == ("v.txt marks rejected voxels, and it was made with them "
                           "taken as measured")
    run_pipeline(raw, p, proc_dir=proc)
    fresh = run_pipeline(raw, p, proc_dir=tmp_path / "fresh")
    right = np.array(load_delta_pdf(paths.delta_pdf).data)
    np.testing.assert_array_equal(right, load_delta_pdf(fresh.delta_pdf).data)
    assert np.abs(right - wrong).max() > 0.1 * np.abs(right).max()
    if first == "punch":  # (the ΔPDF of the raw input is made again on every run)
        assert resume_plan(raw, p, proc_dir=proc) == {}


@pytest.mark.parametrize("kind", ["all measured", "no header", "another header", ".nxs", ".h5"])
def test_other_results_are_kept_and_their_records_do_not_change(tmp_path, monkeypatch, kind):
    from nebula3d.pipeline import PipelineParams, read_stage_record, resume_plan, run_pipeline

    p, proc = PipelineParams(**STAGES_ON), tmp_path / "processed"
    raw = tmp_path / ("v" + (kind if kind.startswith(".") else ".txt"))
    nebula3d.save(_made_up(rejected=kind != "all measured"), raw)
    if "header" in kind:
        head = "" if kind == "no header" else "# h k l I sigma flag\n"
        raw.write_text(head + raw.read_text(encoding="utf-8").split("\n", 1)[1], encoding="utf-8")
    paths = _run_as_before(monkeypatch, raw, p, proc)
    assert resume_plan(raw, p, proc_dir=proc) == {}
    fresh = run_pipeline(raw, p, proc_dir=tmp_path / "fresh")
    assert read_stage_record(fresh.braggpunched) == read_stage_record(paths.braggpunched)
    assert set(read_stage_record(fresh.braggpunched)["source"]) == {"raw", "edge_trim"}


def test_the_app_never_gives_the_reason(tmp_path, monkeypatch):
    """The app's raw inputs are .nxs files: results made in Python from a text
    file are, to it, results of another file."""
    from nebula3d.pipeline import PipelineParams, resume_plan
    from nebula3d.server.config import ServerConfig
    from nebula3d.server.datasets import discover_datasets, stale_outputs

    cfg = ServerConfig(data_root=tmp_path)
    cfg.raw_dir.mkdir()
    raw, p = cfg.raw_dir / "v.txt", PipelineParams(**STAGES_ON)
    nebula3d.save(_made_up(), raw)
    _run_as_before(monkeypatch, raw, p, cfg.processed_dir)
    assert "marks rejected voxels" in str(resume_plan(raw, p, proc_dir=cfg.processed_dir))
    (ds,) = discover_datasets(cfg)
    assert ds.raw_path.name == "v.nxs"
    reasons = stale_outputs(cfg, ds, p)
    assert reasons["braggpunched"] == "it was made from v.txt, not v.nxs"
    assert "marks rejected voxels" not in str(reasons)


@pytest.mark.parametrize("text", ["0 0 0 1 1 x\n", "0 0 0 1 1 1\n0 0 0 1 1 ?\n"])
def test_a_damaged_mask_column_is_left_to_the_load_to_report(tmp_path, text):
    from nebula3d.pipeline import _marks_rejected_voxels

    raw = tmp_path / "v.txt"
    raw.write_text(HEADER + "\n" + text, encoding="utf-8")
    assert not _marks_rejected_voxels(raw)
    assert not _marks_rejected_voxels(tmp_path / "missing.txt")
    with pytest.raises(ValueError):
        nebula3d.load(raw)
