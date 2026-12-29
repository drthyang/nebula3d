# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""The back-FFT consistency view transforms as the dataset's run did.

The ΔPDF stage records its transform in the ΔPDF's provenance
(``transform_config``); the view reads it back for the window, its σ, shape
and support, the padding and the subtractions, keeps the full |Q| range (no
crop, by design), and says in its response where its settings came from: the
run's record, or the package defaults when there is none (``settings``).
"""

from __future__ import annotations

import dataclasses
import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

import nebula3d
from nebula3d import webbridge
from nebula3d.core import HKLVolume
from nebula3d.demo import demo_volume
from nebula3d.io import load_delta_pdf, save_delta_pdf
from nebula3d.pipeline import (
    DeltaPdfParams,
    PipelineParams,
    consistency_reconstruction,
    delta_pdf_settings_from_config,
    delta_pdf_transform_config,
    pipeline_paths,
    run_pipeline,
)
from nebula3d.server import consistency as cons
from nebula3d.server.app import create_app
from nebula3d.server.config import ServerConfig

STEM = "synthetic_settings"
SLUG = "synthetic-settings"
HANN = DeltaPdfParams(apodization="hann", gaussian_sigma=0.5)
DEFAULT_WINDOW = {f: getattr(DeltaPdfParams(), f) for f in cons.WINDOW_FIELDS}


def _paths(root):
    return pipeline_paths(root / "raw" / f"{STEM}.nxs", proc_dir=root / "processed")


def _run(root, delta_pdf=HANN, stages=None, flatten=True):
    """The pipeline on a small synthetic volume under *root*, as the native app
    runs it (float64, its ΔPDF made with *delta_pdf*, the flatten on or off)."""
    paths = _paths(root)
    if not paths.input.exists():
        paths.input.parent.mkdir(parents=True, exist_ok=True)
        nebula3d.save(demo_volume(25), paths.input)
    kw = {} if stages is None else {"stages": stages}
    run_pipeline(paths.input, PipelineParams(delta_pdf=delta_pdf, flatten_enabled=flatten),
                 proc_dir=root / "processed", force=True, **kw)
    return paths


def _client(root):
    return TestClient(create_app(ServerConfig(data_root=root)))


def _write_backfilled(root):
    """A dataset with a backfilled volume and no ΔPDF."""
    paths = _paths(root)
    for name in ("raw", "processed"):
        (root / name).mkdir(exist_ok=True)
    rng = np.random.default_rng(0)
    vol = HKLVolume.from_arrays(1.0 + rng.normal(0.0, 0.3, (9, 11, 13)), (-3, 3), (-4, 4),
                                (-5, 5), ub_matrix=2 * np.pi * np.eye(3) / 4.0)
    nebula3d.save(vol, paths.ringremoved)
    nebula3d.save(vol, paths.backfilled)
    return paths


def _write_record(path, **logs):
    """A ΔPDF file whose provenance holds *logs* only."""
    axis = np.linspace(-5.0, 5.0, 4)
    save_delta_pdf(path, np.zeros((4, 4, 4)), axis, axis, axis, logs=logs)


@pytest.fixture(autouse=True)
def _fresh_caches():
    cons.clear_cache()
    yield
    cons.clear_cache()


# ---------------------------------------------------------------------------
# The record: transform_config read back
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("p", [
    DeltaPdfParams(),
    HANN,
    DeltaPdfParams(apodization="none", zero_pad=False, subtract_mean=False,
                   crop_hkl=(4.0, 8.0, 15.0), q_band=(0.5, 9.0), subtract_smooth_bg=0.3,
                   window_shape="ellipsoid", window_support=False),
    DeltaPdfParams(subtract_smooth_bg=(1.0, 2.0, 3.0), window_shape="separable"),
])
def test_the_transform_record_reads_back_as_written(p):
    assert DeltaPdfParams(**delta_pdf_settings_from_config(delta_pdf_transform_config(p))) == p


def test_a_record_gives_only_what_it_holds():
    # The example scripts' stamp: no q_band, window_shape or window_support.
    old = "apodize=hann;gaussian_sigma=0.5;zero_pad=1;subtract_mean=1;crop_hkl=;subtract_bg="
    assert delta_pdf_settings_from_config(old) == {
        "apodization": "hann", "gaussian_sigma": 0.5, "zero_pad": True,
        "subtract_mean": True, "crop_hkl": None, "subtract_smooth_bg": None}
    # The browser's WebGPU path appends its FFT; a key it does not know is no setting.
    gpu = delta_pdf_transform_config(HANN) + ";fft=webgpu-f32-p5"
    assert DeltaPdfParams(**delta_pdf_settings_from_config(gpu)) == HANN
    assert delta_pdf_settings_from_config("") == {}
    assert delta_pdf_settings_from_config("kind=3dpdf_bragg_kept") == {}


@pytest.mark.parametrize("bad", [
    "apodize=boxcar", "gaussian_sigma=wide", "zero_pad=yes", "window_shape=round",
    "crop_hkl=4,8", "q_band=1", "subtract_bg=1,2",
])
def test_a_record_that_does_not_read_back_is_refused(bad):
    with pytest.raises(ValueError, match="transform_config"):
        delta_pdf_settings_from_config(bad)


# ---------------------------------------------------------------------------
# The view: the run's settings, and where they came from
# ---------------------------------------------------------------------------
def test_a_run_made_with_hann_05_is_viewed_with_hann_05(tmp_path):
    """The known answer: the run's window, not the package's gaussian 0.4."""
    paths = _run(tmp_path, HANN)
    served = _client(tmp_path).get(f"/api/consistency/{SLUG}/meta")
    assert served.status_code == 200, served.text
    meta = served.json()
    assert meta["settings"] == {
        "source": "run",
        "note": None,
        "delta_pdf": paths.delta_pdf.name,
        "made_from": paths.flattened.name,
        "input": paths.flattened.name,
        "same_input": True,
        "defaulted": [],
        "apodization": "hann",
        "gaussian_sigma": 0.5,
        "zero_pad": True,
        "subtract_mean": True,
        "subtract_smooth_bg": None,
        "window_shape": "auto",
        "window_support": True,
        "run_crop_hkl": None,
        "run_q_band": None,
    }
    assert meta["metrics"]["apodization"] == "hann"
    # Computed with that window, not only labelled with it.
    vol = nebula3d.load(paths.flattened, dtype=None)
    hann = consistency_reconstruction(vol, HANN)["metrics"]
    gaussian = consistency_reconstruction(vol, DeltaPdfParams())["metrics"]
    for key in ("pearson_r", "normalized_rms", "pearson_r_even", "n_voxels"):
        assert meta["metrics"][key] == pytest.approx(hann[key], rel=1e-12, abs=0.0), key
    assert gaussian["normalized_rms"] != pytest.approx(hann["normalized_rms"], rel=1e-4)
    # So, over the full range, it reproduces the run's own saved check.
    check = _client(tmp_path).get(f"/api/consistency/{SLUG}/check").json()["metrics"]
    assert check["apodization"] == "hann"
    for key in ("pearson_r", "normalized_rms", "pearson_r_even", "n_voxels"):
        assert meta["metrics"][key] == pytest.approx(check[key], abs=1e-9), key
    # The browser build reads the same record.
    webbridge.setup(workdir=str(tmp_path))
    bridged = json.loads(webbridge.consistency_meta_json(SLUG))
    assert bridged["settings"] == meta["settings"]
    assert bridged["metrics"]["normalized_rms"] == pytest.approx(
        hann["normalized_rms"], rel=1e-12)


def test_the_view_follows_a_re_run_of_the_delta_pdf(tmp_path):
    """Re-running the ΔPDF stage with other settings leaves its input volume
    untouched; the view must not serve the reconstruction cached for the
    old ones."""
    paths = _run(tmp_path, HANN)
    client = _client(tmp_path)
    assert client.get(f"/api/consistency/{SLUG}/meta").json()["settings"]["apodization"] == "hann"
    mtime = paths.flattened.stat().st_mtime_ns
    _run(tmp_path, DeltaPdfParams(), stages=("pdf",))
    assert paths.flattened.stat().st_mtime_ns == mtime
    meta = client.get(f"/api/consistency/{SLUG}/meta").json()
    assert (meta["settings"]["apodization"], meta["settings"]["gaussian_sigma"]) == (
        "gaussian", 0.4)
    assert meta["metrics"]["apodization"] == "gaussian"  # recomputed, not the cached hann


def test_the_saved_band_records_the_transform_it_was_made_with(tmp_path):
    _run(tmp_path, HANN)
    saved = _client(tmp_path).post(f"/api/consistency/{SLUG}/save",
                                   params={"q_min": 1.0, "q_max": 6.0})
    assert saved.status_code == 200, saved.text
    logs = load_delta_pdf(saved.json()["path"], read_data=False).logs
    assert logs["transform_config"] == delta_pdf_transform_config(
        dataclasses.replace(HANN, q_band=(1.0, 6.0)))
    assert logs["apodization"] == "hann"


def test_without_a_record_the_view_takes_the_defaults_and_says_so(tmp_path):
    paths = _write_backfilled(tmp_path)
    record, filled = paths.delta_pdf.name, paths.backfilled.name
    fallback = f"the view falls back to {filled}"
    client = _client(tmp_path)
    settings = client.get(f"/api/consistency/{SLUG}/meta").json()["settings"]
    assert settings["source"] == "defaults"
    assert settings["note"] == f"no ΔPDF on disk for this dataset; {fallback}"
    assert (settings["delta_pdf"], settings["made_from"], settings["same_input"]) == (
        None, None, None)
    assert settings["input"] == filled
    assert settings["defaulted"] == list(cons.WINDOW_FIELDS)
    assert {f: settings[f] for f in cons.WINDOW_FIELDS} == DEFAULT_WINDOW

    # A ΔPDF that records no transform (but its input, which the view takes),
    # one that records only what the view does not apply (its crop), and one
    # that is no ΔPDF at all.
    _write_record(paths.delta_pdf, q_max=11.9, source_file=filled)
    settings = client.get(f"/api/consistency/{SLUG}/meta").json()["settings"]
    assert settings["source"] == "defaults"
    # No calculation number means the first transform, which changed on this unequal box.
    earlier = cons.PDF_EARLIER.format(name=record)
    assert settings["note"] == f"{record} records no transform settings; {earlier}"
    assert (settings["input"], settings["same_input"]) == (filled, True)
    assert {f: settings[f] for f in cons.WINDOW_FIELDS} == DEFAULT_WINDOW
    _write_record(paths.delta_pdf, transform_config="crop_hkl=2,3,4")
    settings = client.get(f"/api/consistency/{SLUG}/meta").json()["settings"]
    assert settings["source"] == "defaults" and settings["run_crop_hkl"] == [2.0, 3.0, 4.0]
    assert settings["note"] == (f"{record} records no transform settings; "
                                f"{record} does not name its input; {fallback}; {earlier}")
    paths.delta_pdf.write_bytes(b"")
    settings = client.get(f"/api/consistency/{SLUG}/meta").json()["settings"]
    assert settings["source"] == "defaults" and settings["made_from"] is None
    assert settings["note"].startswith(f"{record} could not be read")
    assert settings["note"].endswith(f"; {fallback}")


def test_a_partial_record_names_the_settings_it_lacks(tmp_path):
    """A stamp written before window_shape and window_support existed: the
    run's window, and those two from the defaults, by name."""
    paths = _write_backfilled(tmp_path)
    _write_record(paths.delta_pdf, source_file=paths.backfilled.name, transform_config=(
        "apodize=hann;gaussian_sigma=0.5;zero_pad=0;subtract_mean=1;crop_hkl=2,3,4;subtract_bg="))
    settings = _client(tmp_path).get(f"/api/consistency/{SLUG}/meta").json()["settings"]
    assert settings["source"] == "run"
    assert settings["note"] == cons.PDF_EARLIER.format(name=paths.delta_pdf.name)
    assert settings["defaulted"] == ["window_shape", "window_support"]
    assert (settings["apodization"], settings["gaussian_sigma"], settings["zero_pad"]) == (
        "hann", 0.5, False)
    assert (settings["window_shape"], settings["window_support"]) == ("auto", True)
    # The crop is the run's, reported; the view keeps the full range.
    assert settings["run_crop_hkl"] == [2.0, 3.0, 4.0]
    assert settings["same_input"] is True


def _view_and_check(root) -> tuple[dict, dict]:
    client = _client(root)
    return (client.get(f"/api/consistency/{SLUG}/meta").json(),
            client.get(f"/api/consistency/{SLUG}/check").json()["metrics"])


def _reproduces(meta: dict, check: dict) -> None:
    for key in ("pearson_r", "normalized_rms", "pearson_r_even", "n_voxels"):
        assert meta["metrics"][key] == pytest.approx(check[key], abs=1e-9), key


def test_the_page_opens_at_the_band_the_run_was_made_with(tmp_path, monkeypatch):
    """The settings alone give the run's |Q| band, with no volume read and no
    round trip; the round trip asked for with it covers that band only."""
    band = (1.25, 4.6)
    _run(tmp_path, dataclasses.replace(HANN, q_band=band))
    client = _client(tmp_path)
    with monkeypatch.context() as m:
        def refuse(*_a, **_k):
            raise AssertionError("the settings read a volume or ran a round trip")
        m.setattr(cons, "load_volume", refuse)
        m.setattr(cons, "consistency_reconstruction", refuse)
        served = client.get(f"/api/consistency/{SLUG}/settings")
        webbridge.setup(workdir=str(tmp_path))
        bridged = json.loads(webbridge.consistency_settings_json(SLUG))
    assert served.status_code == 200, served.text
    settings = served.json()
    assert tuple(settings["run_q_band"]) == band
    assert bridged == settings
    full, check = _view_and_check(tmp_path)
    assert full["settings"] == settings
    banded = client.get(f"/api/consistency/{SLUG}/meta",
                        params={"q_min": band[0], "q_max": band[1]}).json()
    assert tuple(banded["metrics"]["q_band"]) == tuple(check["q_band"]) == band
    assert 0 < banded["metrics"]["n_voxels"] < full["metrics"]["n_voxels"]
    # Re-run over the full range: the settings follow the record.
    _run(tmp_path, HANN, stages=("pdf",))
    assert client.get(f"/api/consistency/{SLUG}/settings").json()["run_q_band"] is None


def test_the_settings_of_a_dataset_with_nothing_to_transform(tmp_path):
    assert _client(tmp_path).get("/api/consistency/nope/settings").status_code == 404
    webbridge.setup(workdir=str(tmp_path))
    with pytest.raises(FileNotFoundError):
        webbridge.consistency_settings_json("nope")


def test_the_view_transforms_what_the_run_transformed(tmp_path):
    """A run with the flatten off made its ΔPDF from the backfilled volume,
    and a flattened volume it did not use sits beside it (here written by a
    flatten run after it), which "flattened, else backfilled" would pick: the
    view transforms the backfilled one, as the run did, and so reproduces the
    run's own saved check, which the flattened volume does not."""
    paths = _run(tmp_path, HANN, flatten=False)
    _run(tmp_path, HANN, stages=("flatten",))
    assert paths.flattened.exists()
    meta, check = _view_and_check(tmp_path)
    settings = meta["settings"]
    assert (settings["source"], settings["note"]) == ("run", None)
    assert settings["made_from"] == settings["input"] == paths.backfilled.name
    assert settings["same_input"] is True
    _reproduces(meta, check)
    flattened = consistency_reconstruction(nebula3d.load(paths.flattened, dtype=None), HANN)
    assert flattened["metrics"]["normalized_rms"] != pytest.approx(
        check["normalized_rms"], rel=1e-6)
    # The browser build follows the same record.
    webbridge.setup(workdir=str(tmp_path))
    assert json.loads(webbridge.consistency_meta_json(SLUG))["settings"] == settings


def test_after_a_run_with_the_flatten_off_the_view_still_matches_its_check(tmp_path):
    """The flatten on, then off: whichever volume the second run's ΔPDF stage
    took (run_pipeline's stage_input takes a flattened volume left on disk
    even with the flatten off), the view transforms the one its record
    names, and reproduces that run's saved check."""
    _run(tmp_path, HANN)
    _run(tmp_path, HANN, flatten=False)
    meta, check = _view_and_check(tmp_path)
    assert meta["settings"]["input"] == meta["settings"]["made_from"]
    assert meta["settings"]["same_input"] is True
    _reproduces(meta, check)


def test_a_record_whose_input_is_gone_falls_back_and_says_so(tmp_path):
    """The record names an input that is no longer on disk: the view keeps the
    run's window, falls back to the flattened volume, else the backfilled one,
    and says so."""
    paths = _write_backfilled(tmp_path)
    _write_record(paths.delta_pdf, source_file="removed_flattened.h5",
                  transform_config=delta_pdf_transform_config(HANN))
    settings = _client(tmp_path).get(f"/api/consistency/{SLUG}/meta").json()["settings"]
    assert settings["source"] == "run" and settings["apodization"] == "hann"
    assert settings["made_from"] == "removed_flattened.h5"
    assert (settings["input"], settings["same_input"]) == (paths.backfilled.name, False)
    assert settings["note"] == (
        f"{paths.delta_pdf.name} was made from removed_flattened.h5, which is not on disk; "
        f"the view falls back to {paths.backfilled.name}; "
        + cons.PDF_EARLIER.format(name=paths.delta_pdf.name))
