# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The browser build stores its working files with LZF + shuffle; what leaves
the browser as a file stays gzip.

A run's working files in the browser (the stage outputs and the ΔPDF) live in
Pyodide's in-memory filesystem and are read only by the package's own h5py, so
they take h5py's LZF filter with the byte shuffle: written several times
faster than gzip, a little larger.  LZF is h5py's own filter, which Mantid and
plain HDF5 readers without the plugin cannot decode, so the one file the
browser hands to the user (the consistency view's "Download ΔPDF") is written
with gzip.  The values, attributes and side files are the same either way;
native runs keep their uncompressed working files.

These tests run natively and on wasm32 (Pyodide's h5py writes and reads LZF):
the browser's policy is made as Pyodide makes it, by its platform.
"""

from __future__ import annotations

import dataclasses
import json
import struct
import sys

import h5py
import numpy as np
import pytest

import nebula3d
from nebula3d import pipeline, run_policy, webbridge
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.io.mantid_nxs import save_mantid_nxs, working_compression
from nebula3d.run_policy import RunPolicy, use_policy
from nebula3d.validation import same_bits

DATA = "MDHistoWorkspace/data"
SHAPE = (5, 6, 7)
#: Every stage that writes a file, the symmetry average and the flatten included.
PARAMS = pipeline.PipelineParams(
    symmetry_average_enabled=True,
    symmetry_average=pipeline.SymmetryAverageParams(laue="mmm"), flatten_enabled=True)


def _browser_policy(monkeypatch) -> RunPolicy:
    """:meth:`RunPolicy.browser` as Pyodide makes it (its platform), the
    platform then put back, so the run itself is this process's own."""
    with monkeypatch.context() as m:
        m.setattr(sys, "platform", "emscripten")
        return RunPolicy.browser()


def _vol(dtype=np.float64) -> HKLVolume:
    rng = np.random.default_rng(7)
    data = rng.normal(1.0, 0.5, SHAPE).astype(dtype)
    sigma = np.abs(rng.normal(0.1, 0.05, SHAPE)).astype(dtype)
    mask = rng.random(SHAPE) > 0.2
    data[~mask] = -99.0
    data[0, 0, 0] = np.nan  # a NaN stays a NaN
    mask[0, 0, 0] = False
    data[1, 1, 1] = -0.0    # and a signed zero keeps its sign
    return HKLVolume(
        data=data, sigma=sigma, mask=mask,
        h_axis=np.linspace(-1.0, 1.0, SHAPE[0]),
        k_axis=np.linspace(-0.5, 0.5, SHAPE[1]),
        l_axis=np.linspace(-1.5, 1.5, SHAPE[2]),
        ub_matrix=np.eye(3) * 1.57, instrument="test")


def _same_bits(a: np.ndarray, b: np.ndarray) -> bool:
    return a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()


def _filters(path, name: str) -> tuple[str | None, bool, tuple[int, ...] | None]:
    with h5py.File(path, "r") as f:
        ds = f[f"{DATA}/{name}"]
        return ds.compression, bool(ds.shuffle), ds.chunks


def _every_filter(path) -> dict[str, str | None]:
    """Each dataset of the file and its compression filter."""
    out: dict[str, str | None] = {}
    with h5py.File(path, "r") as f:
        f.visititems(lambda name, obj: out.__setitem__(name, obj.compression)
                     if isinstance(obj, h5py.Dataset) else None)
    return out


# ---------------------------------------------------------------------------
# the policy
# ---------------------------------------------------------------------------
def test_the_browser_policy_stores_its_working_files_with_lzf(monkeypatch):
    browser = _browser_policy(monkeypatch)
    assert browser.compression == "lzf"
    with use_policy(browser):
        assert working_compression() == "lzf"
    # The environment's policy under Pyodide is the same; a disk's is no filter.
    monkeypatch.setattr(sys, "platform", "emscripten")
    assert RunPolicy.from_environment().compression == "lzf"
    monkeypatch.setattr(sys, "platform", "linux")
    assert RunPolicy.from_environment().compression is None
    assert RunPolicy.browser().compression is None
    assert run_policy._working_compression_here() is None


# ---------------------------------------------------------------------------
# the writer
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("dtype", [np.float64, np.float32])
def test_an_lzf_volume_has_lzf_and_shuffle_on_its_arrays_and_the_same_values(tmp_path, dtype):
    vol = _vol(dtype)
    lzf, gz = tmp_path / "lzf.h5", tmp_path / "gzip.h5"
    save_mantid_nxs(vol, lzf, compression="lzf")
    save_mantid_nxs(vol, gz)  # the default stays gzip

    chunks = (1, *SHAPE[1:])
    for name in ("signal", "errors_squared", "num_events", "mask"):
        assert _filters(lzf, name) == ("lzf", True, chunks), name
        assert _filters(gz, name) == ("gzip", True, chunks), name

    # Read back: the same bits as the volume, and as the gzip file's.
    back = nebula3d.load(lzf, dtype=None)
    assert _same_bits(back.data, vol.data)      # NaN and -0.0 included
    assert _same_bits(back.sigma, vol.sigma)
    assert _same_bits(back.mask, vol.mask)
    with h5py.File(lzf, "r") as f, h5py.File(gz, "r") as g:
        assert _same_bits(f[f"{DATA}/signal"][()], vol.data.astype("<f8"))
        assert _same_bits(f[f"{DATA}/errors_squared"][()], vol.sigma.astype("<f8") ** 2)
        for name in ("signal", "errors_squared", "num_events", "mask"):
            a, b = f[f"{DATA}/{name}"], g[f"{DATA}/{name}"]
            assert _same_bits(a[()], b[()]), name
            assert a.fillvalue == b.fillvalue, name
            assert dict(a.attrs) == dict(b.attrs), name


# ---------------------------------------------------------------------------
# a run under the browser's policy
# ---------------------------------------------------------------------------
_RAW: list[bytes] = []


def _run(folder, policy: RunPolicy):
    inp = folder / "raw" / "synthetic_demo.nxs"
    inp.parent.mkdir(parents=True)
    if not _RAW:  # one raw file for every run: a file is stamped when written
        nebula3d.save(demo_volume(25), inp)
        _RAW.append(inp.read_bytes())
    inp.write_bytes(_RAW[0])
    return pipeline.run_pipeline(inp, PARAMS, proc_dir=folder / "processed", policy=policy)


def _outputs(paths) -> list:
    return [paths.symmetrized, paths.ringremoved, paths.braggpunched,
            paths.backfilled, paths.flattened, paths.delta_pdf]


def test_a_browser_run_writes_lzf_working_files_with_the_values_of_gzip_ones(
        tmp_path, monkeypatch):
    """Dataset for dataset, attribute for attribute and side file for side
    file (the same-bits gate's comparison), a browser run with LZF working
    files equals one with gzip working files: only the stored bytes differ."""
    browser = _browser_policy(monkeypatch)
    lzf = _run(tmp_path / "lzf", browser)
    gz = _run(tmp_path / "gzip", dataclasses.replace(browser, compression="gzip"))

    for out in _outputs(lzf):
        assert _filters(out, "signal")[:2] == ("lzf", True), out.name
        assert _filters(out, "errors_squared")[:2] == ("lzf", True), out.name
    for out in _outputs(gz):
        assert _filters(out, "signal")[:2] == ("gzip", True), out.name
    with h5py.File(lzf.braggpunched, "r") as f:  # the punch record keeps its gzip
        assert f[pipeline._PUNCHED_DATASET].compression == "gzip"

    found = same_bits.compare(tmp_path / "lzf" / "processed", tmp_path / "gzip" / "processed")
    assert found.verdict == "identical", found.report()
    assert found.datasets > 0 and found.json_files > 0
    for a, b in zip(_outputs(lzf), _outputs(gz)):
        assert pipeline.read_stage_record(a) == pipeline.read_stage_record(b)


# ---------------------------------------------------------------------------
# what leaves the browser
# ---------------------------------------------------------------------------
def test_the_downloaded_dpdf_is_gzip_while_the_working_files_are_lzf(tmp_path, monkeypatch):
    """The consistency view's "Download ΔPDF", the one file the browser hands
    out, is readable without h5py's LZF plugin: gzip (or no filter) on every
    dataset, whatever the working files are stored with."""
    # The bridge makes its policy per call: Pyodide's, by its platform.
    monkeypatch.setattr(run_policy, "_working_compression_here", lambda: "lzf")
    webbridge.setup(workdir=str(tmp_path / "work"))
    dataset_id = webbridge.make_demo_input(n=25)
    webbridge.run("", "{}", flatten_enabled=True, force=True)

    processed = tmp_path / "work" / "processed"
    working = sorted(processed.glob("*.h5"))
    assert working
    for path in working:
        assert _filters(path, "signal")[0] == "lzf", path.name

    env = bytes(webbridge.save_dpdf(dataset_id, q_min=0.5, q_max=3.0))
    (header_len,) = struct.unpack_from("<I", env, 0)
    header = json.loads(env[4:4 + header_len].decode("utf-8"))
    out = tmp_path / header["filename"]
    out.write_bytes(env[4 + header_len:])
    filters = _every_filter(out)
    assert filters[f"{DATA}/signal"] == "gzip"
    assert set(filters.values()) <= {"gzip", None}, filters
    # and it reads back as the ΔPDF it is
    assert np.isfinite(nebula3d.io.load_delta_pdf(out).data).any()


def test_the_set_aside_cap_keeps_the_volumes_the_gzip_cap_kept():
    """The desktop's cap on outputs kept in memory before an auto-mode fix:
    512 MB with gzip working files, times the demo's LZF / gzip set-aside
    ratio (174,755,871 / 126,022,420 bytes from the ring removal on, 161³),
    so outputs are kept up to the same volume (~17 M voxels) with LZF files."""
    assert webbridge._SET_ASIDE_MAX_BYTES == 710_000_000
    ratio = 174_755_871 / 126_022_420
    assert abs(webbridge._SET_ASIDE_MAX_BYTES - 512_000_000 * ratio) < 1_000_000
    demo_voxels = 161 ** 3
    lzf_cap_voxels = webbridge._SET_ASIDE_MAX_BYTES / (174_755_871 / demo_voxels)
    gzip_cap_voxels = 512_000_000 / (126_022_420 / demo_voxels)
    assert abs(lzf_cap_voxels / gzip_cap_voxels - 1) < 0.002
