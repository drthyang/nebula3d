# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The mask in a text volume (.hkl, .dat, .txt).

NEBULA3D writes six columns, ``h k l I sigma valid``, under a header line that
names them.  Read back, the sixth is the mask.  Files are written here by hand
as well, so that what is expected does not come from NEBULA3D's own writer.
"""

from __future__ import annotations

import os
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


def test_a_seventh_column_changes_nothing(tmp_path):
    rows = tuple((*r, 1 - r[5]) for r in ROWS)
    vol = nebula3d.load(_write(tmp_path / "v.txt", HEADER, rows=rows, ncols=7))
    assert vol.mask[:, 0, 0].tolist() == [True, False, True, False]


@pytest.mark.parametrize("head", [
    "## h k l I sigma valid", "h k l I sigma valid",
    "# h k l I sigma batch\n## h k l I sigma valid",
    "# h k l I sigma valid\n# h k l I sigma batch",
    "# h k l I sigma valid\n## H K L Int sig batch",
    "# h k l I sigma valid\n# h k l intensity esd batch",
    "# h k l I sigma valid\n# h k l F2 sigF2 batch", "# h k l I sigma valid\n# h k l I dI batch"])
def test_only_our_own_line_nearest_the_data_names_the_mask(tmp_path, head):
    """One "#", and no line below it that names other columns."""
    path = _write(tmp_path / "v.txt", head)
    if not head.startswith("#"):
        with pytest.raises(ValueError):
            nebula3d.load(path)
    else:
        assert nebula3d.load(path).mask.all()


@pytest.mark.parametrize("head", [
    "# h k l I sigma batch\n# h k l I sigma valid", "# h k l I sigma valid\n# T = 100 K",
    "# h k l I sigma valid\n# h k l in reciprocal lattice units",
    "# h k l I sigma valid\n# h k l are in rlu", "# h k l I sigma valid\n# h k l"])
def test_other_comments_do_not_hide_the_header(tmp_path, head):
    vol = nebula3d.load(_write(tmp_path / "v.txt", head))
    assert vol.mask[:, 0, 0].tolist() == [True, False, True, False]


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


@pytest.mark.parametrize("rejected, later", [(True, True), (False, True), (True, False)])
def test_a_mask_corrected_later_is_noticed_wherever_it_stands(tmp_path, rejected, later):
    """The file's size stays, and its bytes are compared at the start, the
    middle and the end only: 41 x 41 x 41 voxels are 4.5 MB.  One voxel more,
    the first one, and none any more."""
    from nebula3d.pipeline import PipelineParams, _raw_identity, resume_plan, run_pipeline

    p, proc, raw = PipelineParams(**STAGES_ON), tmp_path / "processed", tmp_path / "v.txt"
    vol = _made_up(rejected and later, n=41)
    vol.mask[13, 25, 24] = later
    nebula3d.save(vol, raw)
    run_pipeline(raw, p, proc_dir=proc)
    assert resume_plan(raw, p, proc_dir=proc) == {}
    identity = _raw_identity(raw)
    vol.mask[13, 25, 24] = not later
    nebula3d.save(vol, raw)
    assert _raw_identity(raw) == identity  # the bytes compared are the same
    plan = resume_plan(raw, p, proc_dir=proc)
    assert set(plan) == MADE
    assert plan["punch"] == ("v.txt changed since it was made" if rejected
                             else "v.txt marks rejected voxels, and it was made with "
                                  "them taken as measured")


def test_a_result_of_another_file_of_the_same_size_and_date_does_not_stay(tmp_path, monkeypatch):
    """All measured; then another file in its place with one voxel rejected
    and the date kept, and a forced run; then the first file back."""
    from nebula3d import pipeline

    p, proc, raw = pipeline.PipelineParams(**STAGES_ON), tmp_path / "processed", tmp_path / "v.txt"
    vol, date = _made_up(False), (1_700_000_000, 1_700_000_000)

    def put(rejected):
        new = tmp_path / "new.txt"
        vol.mask[5, 12, 12] = not rejected
        nebula3d.save(vol, new)
        os.utime(new, date)
        os.replace(new, raw)

    put(False)
    pipeline.run_pipeline(raw, p, proc_dir=proc)
    put(True)
    pipeline.run_pipeline(raw, p, proc_dir=proc, force=True)
    put(False)
    for cache in ("_MASK_COLUMNS", "_RAW_DIGESTS"):  # as in a new process
        monkeypatch.setattr(pipeline, cache, {})
    assert set(pipeline.resume_plan(raw, p, proc_dir=proc)) == MADE


@pytest.mark.parametrize("suffix", [".hkl", ".dat", ".txt", ".TXT", ".Hkl"])
def test_the_record_holds_the_mask_that_was_read(tmp_path, suffix):
    """Each row's h, k, l and whether it is measured, in their order, and only
    where the raw file is read."""
    import hashlib

    from nebula3d.pipeline import PipelineParams, read_stage_record, run_pipeline

    vol, raw = _made_up(), tmp_path / f"v{suffix}"
    nebula3d.save(vol, raw)
    paths = run_pipeline(raw, PipelineParams(**STAGES_ON), proc_dir=tmp_path / "processed")
    rows = "".join(f"{h:.4f} {k:.4f} {l:.4f} {int(m)}\n" for h, k, l, m in
                   zip(*(g.ravel() for g in vol.hkl_grid()), vol.mask.ravel()))
    source = read_stage_record(paths.braggpunched)["source"]
    assert source["mask_column"] == hashlib.sha256(rows.encode()).hexdigest()
    assert set(source) == {"raw", "edge_trim", "mask_column"}
    for later in (paths.backfilled, paths.flattened):
        assert set(read_stage_record(later)["source"]) == {"record"}


@pytest.mark.parametrize("valid", [0, 2, 0.5, "nan"])
def test_the_scan_rejects_what_the_load_rejects(tmp_path, valid):
    from nebula3d.io.hkl_reader import text_mask_digest

    row = (1, 0, 0, 900.0, 30.0, valid)
    path = _write(tmp_path / "v.txt", HEADER, rows=(ROWS[0], row, ROWS[2]))
    same = _write(tmp_path / "same.txt", HEADER, rows=(ROWS[0], (*row[:5], 0), ROWS[2]))
    assert text_mask_digest(path) == text_mask_digest(same) is not None
    assert nebula3d.load(path).mask[:, 0, 0].tolist() == [True, False, True]


def test_the_scan_sees_two_rows_exchange_their_places(tmp_path):
    """The column reads 1, 0, 1, 0 in both files, but another voxel is rejected."""
    from nebula3d.io.hkl_reader import text_mask_digest

    path = _write(tmp_path / "v.txt", HEADER)
    other = _write(tmp_path / "other.txt", HEADER, rows=(
        (*ROWS[1][:3], *ROWS[0][3:]), (*ROWS[0][:3], *ROWS[1][3:]), *ROWS[2:]))
    assert nebula3d.load(path).mask[:, 0, 0].tolist() == [True, False, True, False]
    assert nebula3d.load(other).mask[:, 0, 0].tolist() == [False, True, True, False]
    assert path.stat().st_size == other.stat().st_size
    assert None not in (text_mask_digest(path), text_mask_digest(other))
    assert text_mask_digest(path) != text_mask_digest(other)


@pytest.mark.parametrize("ncols, found", [(4, False), (5, False), (6, True), (7, True)])
def test_the_scan_needs_the_sixth_column(tmp_path, ncols, found):
    from nebula3d.io.hkl_reader import text_mask_digest

    rows = tuple((*r, 1) for r in ROWS)
    path = _write(tmp_path / "v.txt", HEADER, rows=rows, ncols=ncols)
    assert (text_mask_digest(path) is not None) is found


def test_the_scan_leaves_other_files_alone(tmp_path):
    from nebula3d.io.hkl_reader import text_mask_digest

    assert text_mask_digest(_write(tmp_path / "v.csv", HEADER)) is None
    assert text_mask_digest(_write(tmp_path / "v.nxs", HEADER)) is None
    assert text_mask_digest(_write(tmp_path / "v.txt", None)) is None


@pytest.mark.parametrize("value", ["nan", "inf"])
def test_a_voxel_without_a_number_was_always_rejected(tmp_path, value):
    """Results from a file that rejects only such voxels are right already."""
    from nebula3d.io.hkl_reader import text_mask_digest

    row = (1, 0, 0, value, 1.0, 0)
    assert text_mask_digest(_write(tmp_path / "v.txt", HEADER, rows=(ROWS[0], row))) is None
    assert text_mask_digest(_write(tmp_path / "w.txt", HEADER, rows=(*ROWS, (4, *row[1:])))) \
        is not None


def test_the_scan_is_made_again_for_a_changed_file(tmp_path):
    from nebula3d.pipeline import _mask_column

    path = _write(tmp_path / "v.txt", HEADER)
    first = _mask_column(path)
    assert first is not None and _mask_column(path) == first
    size = path.stat().st_size
    _write(path, HEADER, rows=(ROWS[1], ROWS[0], *ROWS[2:]))
    os.utime(path, (1_700_000_000, 1_700_000_000))
    assert path.stat().st_size == size
    assert _mask_column(path) not in (None, first)
    _write(path, HEADER, rows=tuple((*r[:5], 1) for r in ROWS))
    os.utime(path, (1_700_000_060, 1_700_000_060))
    assert path.stat().st_size == size
    assert _mask_column(path) is None


def test_the_scan_reads_the_whole_file(tmp_path):
    """4.5 MB, read in parts of 4 MB: the last voxel counts."""
    from nebula3d.io.hkl_reader import text_mask_digest

    vol, path, seen = _made_up(n=41), tmp_path / "v.txt", set()
    for vol.mask[-1, -1, -1] in (True, False):
        nebula3d.save(vol, path)
        seen.add(text_mask_digest(path))
    assert len(seen) == 2


@pytest.mark.parametrize("value", ["nan", "inf"])
def test_a_voxel_without_a_number_is_rejected_whatever_its_flag(tmp_path, value):
    from nebula3d.io.hkl_reader import text_mask_digest

    one, zero = (_write(tmp_path / f"{v}.txt", HEADER, rows=(*ROWS, (4, 0, 0, value, 1.0, v)))
                 for v in (1, 0))
    assert nebula3d.load(one).mask[:, 0, 0].tolist() == [True, False, True, False, False]
    assert text_mask_digest(one) == text_mask_digest(zero) is not None


@pytest.mark.parametrize("value", [0.0, -3.0])
def test_a_rejected_voxel_counts_whatever_its_intensity(tmp_path, value):
    from nebula3d.io.hkl_reader import text_mask_digest

    path = _write(tmp_path / "v.txt", HEADER, rows=(ROWS[0], (1, 0, 0, value, 1.0, 0)))
    assert text_mask_digest(path) is not None


@pytest.mark.parametrize("how", ["put in its place", "written in place"])
def test_the_scan_is_made_again_for_a_file_of_the_same_size_and_date(tmp_path, how):
    """As a copy or an archive leaves it."""
    from nebula3d.pipeline import _mask_column

    path = _write(tmp_path / "v.txt", HEADER)
    other = _write(tmp_path / "other.txt", HEADER, rows=(ROWS[1], ROWS[0], *ROWS[2:]))
    for f in (path, other):
        os.utime(f, (1_700_000_000, 1_700_000_000))
    first, st = _mask_column(path), path.stat()
    if how == "put in its place":
        os.replace(other, path)
    else:
        path.write_bytes(other.read_bytes())
        os.utime(path, (1_700_000_000, 1_700_000_000))
    assert (path.stat().st_size, path.stat().st_mtime_ns) == (st.st_size, st.st_mtime_ns)
    assert _mask_column(path) not in (None, first)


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
    from nebula3d.pipeline import _mask_column

    raw = tmp_path / "v.txt"
    raw.write_text(HEADER + "\n" + text, encoding="utf-8")
    assert _mask_column(raw) is None
    assert _mask_column(tmp_path / "missing.txt") is None
    with pytest.raises(ValueError):
        nebula3d.load(raw)
