"""End-to-end test of the in-browser bridge (:mod:`nebula3d.webbridge`).

Exercises the same code path the Pyodide build uses — minus Pyodide itself —
on a tiny synthetic volume: set up the virtual workspace, run the full pipeline,
then pull the dataset listing, HKL/ΔPDF/consistency metadata, and binary slice
envelopes, asserting they have the shapes the React viewers decode.

The bridge must stay importable without FastAPI (it runs under Pyodide), so the
import itself is part of the contract under test.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import nebula3d
from nebula3d import webbridge


def _decode_envelope(buf: bytes) -> tuple[dict, np.ndarray]:
    """Decode [uint32 header_len][JSON header][float32 data] (the wire format)."""
    (header_len,) = struct.unpack_from("<I", buf, 0)
    header = json.loads(buf[4 : 4 + header_len].decode("utf-8"))
    data = np.frombuffer(buf[4 + header_len :], dtype="<f4")
    return header, data


def test_webbridge_imports_without_fastapi():
    """The bridge (and the server helpers it reuses) must not import FastAPI.

    Run in a fresh interpreter: FastAPI is unavailable under Pyodide, so dragging
    it in transitively would break the in-browser build.  A subprocess isolates
    this from other tests in the suite (e.g. test_server) that do import FastAPI.
    """
    code = (
        "import sys; import nebula3d.webbridge; "
        "assert 'fastapi' not in sys.modules, sorted(sys.modules)"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                          text=True)
    assert proc.returncode == 0, proc.stderr


@pytest.fixture
def ran_pipeline(tmp_path):
    """Run the full pipeline once on a synthetic volume in a temp workspace."""
    webbridge.setup(workdir=str(tmp_path / "work"))
    dataset_id = webbridge.make_demo_input(n=25)

    events: list[tuple] = []

    def progress(stage, status, fraction, message):
        events.append((stage, status, fraction, message))

    datasets_json = webbridge.run(
        "", "{}", flatten_enabled=True, force=True, progress=progress)
    return dataset_id, json.loads(datasets_json), events


def test_demo_input_is_labelled_synthetic_and_stored_float32(tmp_path):
    """The demo must never pass for measured data, and is stored in the
    precision the browser computes in (half the MEMFS / heap of float64)."""
    webbridge.setup(workdir=str(tmp_path / "work"))
    dataset_id = webbridge.make_demo_input(n=9)
    assert dataset_id == "synthetic-rocksalt"
    (raw,) = (tmp_path / "work" / "raw").glob("*.nxs")
    assert raw.name == "synthetic_rocksalt.nxs"
    vol = nebula3d.load(raw, dtype=None)
    assert vol.data.dtype == np.float32 and vol.sigma.dtype == np.float32


def test_datasets_give_the_raw_size_but_not_the_copy_time(tmp_path):
    """A saved session checks its raw input against the file's size; the
    in-memory copy's mtime is when the browser wrote it, so none is given."""
    webbridge.setup(workdir=str(tmp_path / "work"))
    dataset_id = webbridge.make_demo_input(n=9)
    (raw,) = (tmp_path / "work" / "raw").glob("*.nxs")
    (ds,) = [d for d in json.loads(webbridge.datasets_json()) if d["id"] == dataset_id]
    assert ds["raw_file"] == {"size": raw.stat().st_size, "mtime": None}


def test_select_input_runs_the_named_dataset_not_the_last_loaded(tmp_path):
    """With two volumes loaded, a run reduces the one the UI names; a dataset
    the workspace does not hold (the worker was restarted) reports false so
    the engine reloads it."""
    webbridge.setup(workdir=str(tmp_path / "work"))
    demo_id = webbridge.make_demo_input(n=9)
    demo_raw = tmp_path / "work" / "raw" / "synthetic_rocksalt.nxs"
    other_id = webbridge.load_input("other_sample.nxs", str(demo_raw))
    assert webbridge._S.input.name == "other_sample.nxs"

    assert json.loads(webbridge.select_input(demo_id)) is True
    assert webbridge._S.input == demo_raw
    assert webbridge._S.dataset_id == demo_id

    assert json.loads(webbridge.select_input(other_id)) is True
    assert webbridge._S.input.name == "other_sample.nxs"

    webbridge.setup(workdir=str(tmp_path / "fresh"))
    assert json.loads(webbridge.select_input(demo_id)) is False


def test_bridge_returns_and_selects_listed_ids_with_clashing_stems(tmp_path):
    webbridge.setup(workdir=str(tmp_path / "work"))
    upload = tmp_path / "upload.nxs"
    nebula3d.save(nebula3d.HKLVolume.from_arrays(
        np.ones((3, 3, 3)), (-1, 1), (-1, 1), (-1, 1)), upload)
    assert webbridge.load_input("demo 10K.nxs", str(upload)) == "demo-10K"
    assert webbridge.load_input("demo_10K.nxs", str(upload)) == "demo-10K-_0966bb16de"
    assert webbridge.load_input("demo 10K.nxs", str(upload)) == "demo-10K-_2304a18301"
    listed = json.loads(webbridge.datasets_json())
    for ds in listed:
        assert json.loads(webbridge.select_input(ds["id"])) is True
        assert webbridge._S.dataset_id == ds["id"]
        assert webbridge._S.input.name == ds["raw_name"]
        assert json.loads(webbridge.volume_meta_json(f"{ds['id']}.raw"))["id"] == f"{ds['id']}.raw"
    assert json.loads(webbridge.select_input("demo-10K")) is False


def test_bridge_demo_returns_its_listed_id_with_a_clash(tmp_path):
    webbridge.setup(workdir=str(tmp_path / "work"))
    (tmp_path / "work" / "raw" / "synthetic rocksalt.nxs").touch()
    identity = webbridge.make_demo_input(n=9)
    listed = {d["raw_name"]: d["id"] for d in json.loads(webbridge.datasets_json())}
    assert identity == listed["synthetic_rocksalt.nxs"]
    assert identity != "synthetic-rocksalt"


def test_run_streams_progress_for_every_stage(ran_pipeline):
    _id, _datasets, events = ran_pipeline
    stages_seen = {ev[0] for ev in events}
    # Every pipeline stage should have emitted at least one progress event,
    # but the symmetry average: off by default, it says nothing.
    assert (set(webbridge.run.__globals__["STAGES"]) - {"symmetry_average"}).issubset(stages_seen)
    assert any(status == "done" for _s, status, _f, _m in events)


def test_datasets_listing_has_all_stages(ran_pipeline):
    dataset_id, datasets, _events = ran_pipeline
    assert len(datasets) == 1
    ds = datasets[0]
    assert ds["id"] == dataset_id
    assert ds["temperature"] is None
    by_name = {s["name"]: s for s in ds["stages"]}
    for stage in ("raw", "ringremoved", "braggpunched", "backfilled",
                  "flattened", "delta_pdf"):
        assert stage in by_name, stage
        assert by_name[stage]["volume_id"] == f"{dataset_id}.{stage}"
    # The cleanup stages and the ΔPDF should all exist on disk after the run.
    assert by_name["ringremoved"]["exists"]
    assert by_name["delta_pdf"]["exists"]
    assert by_name["delta_pdf"]["kind"] == "delta_pdf"
    # Each output is dated, in the order the run wrote them; the raw input,
    # which no stage writes, is not.
    assert by_name["raw"]["mtime"] is None
    assert by_name["ringremoved"]["mtime"] <= by_name["delta_pdf"]["mtime"]
    # The ΔPDF says which output it was made from (its file records it).
    assert by_name["delta_pdf"]["source"] in ("flattened", "backfilled")
    assert by_name["backfilled"]["source"] is None


def test_hkl_meta_and_slice(ran_pipeline):
    dataset_id, _datasets, _events = ran_pipeline
    vid = f"{dataset_id}.ringremoved"
    meta = json.loads(webbridge.volume_meta_json(vid))
    assert meta["id"] == vid
    assert meta["kind"] == "hkl"
    assert meta["shape"] == [25, 25, 25]
    assert "hk" in meta["planes"]
    # What made the file: the flatten records its settings, no other stage does.
    assert meta["flatten_settings"] is None
    flat = json.loads(webbridge.volume_meta_json(f"{dataset_id}.flattened"))
    assert flat["flatten_settings"]["fit_q_range"] == [0.8, 10.0]
    assert flat["flatten_settings"]["floor_percentile"] == 25.0

    env = webbridge.volume_slice(vid, "hk", 0.01, False)
    header, data = _decode_envelope(bytes(env))
    assert header["cut_value"] == pytest.approx(0)
    assert header["nx"] * header["ny"] == data.size
    assert header["ny"] == 25 and header["nx"] == 25


def test_dpdf_meta_and_slice(ran_pipeline):
    dataset_id, _datasets, _events = ran_pipeline
    vid = f"{dataset_id}.delta_pdf"
    meta = json.loads(webbridge.dpdf_meta_json(vid))
    assert meta["id"] == vid
    assert len(meta["shape"]) == 3
    assert set(meta["planes"]) == {"xy", "xz", "yz"}

    env = webbridge.dpdf_slice(vid, "xy", 0.01)
    header, data = _decode_envelope(bytes(env))
    assert header["cut_value"] == pytest.approx(0)
    assert header["nx"] * header["ny"] == data.size
    assert header["robust_max"] > 0


def test_dpdf_features_json(ran_pipeline):
    from nebula3d.server.schemas import DpdfFeatureGroupOut, DpdfFeaturesOut

    dataset_id, _datasets, _events = ran_pipeline
    vid = f"{dataset_id}.delta_pdf"
    f = json.loads(webbridge.dpdf_features_json(vid, 5.0, 4))
    assert f["id"] == vid and f["min_sigma"] == 5.0
    assert 0 < len(f["groups"]) <= 4
    assert all(g["size_sigma"] >= 5.0 and g["length"] >= f["origin_radius"] for g in f["groups"])
    # The fields the server's response has, no more and no fewer.
    assert set(f) == set(DpdfFeaturesOut.model_fields)
    assert all(set(g) == set(DpdfFeatureGroupOut.model_fields) for g in f["groups"])
    # The demo's raw file declares no symmetry.
    assert f["grouped_by"] == "sign, length and size (no symmetry declared)"
    with pytest.raises(ValueError):
        webbridge.dpdf_features_json(vid, 0.0, 4)


def test_dpdf_pair_signal_is_the_servers_answer(ran_pipeline):
    """The browser build reads the ΔPDF at a structure's pair vectors as the
    native route does: the same bytes for the same request."""
    from nebula3d.server import deltapdf as dpdf_mod

    dataset_id, _datasets, _events = ran_pipeline
    vid = f"{dataset_id}.delta_pdf"
    request = {"diffs": [[0.5, 0.5, 0.0], [0.25, 0.0, 0.5]], "lat": [4.0, 4.0, 4.0]}
    env = bytes(webbridge.dpdf_pair_signal(vid, json.dumps(request)))
    (n,) = struct.unpack_from("<I", env, 0)
    header = json.loads(env[4:4 + n].decode("utf-8"))
    assert header["sigma"] > 0 and header["n_vectors"] == 2 and header["skipped"] is None
    values = np.frombuffer(env, dtype="<f4", offset=4 + n + 4 * 6 * 2)
    assert values.size == header["n_values"] > 0 and np.isfinite(values).any()
    stage = webbridge._resolve(vid, "delta_pdf")
    assert env == dpdf_mod.dpdf_pair_signal_envelope(stage.path, request["diffs"], request["lat"])
    for bad in ("[]", json.dumps({"diffs": [[0.5, 0.5]], "lat": [4.0, 4.0, 4.0]}),
                json.dumps({"diffs": [[0.5, 0.5, 0.0]], "lat": [4.0, 4.0]})):
        with pytest.raises(ValueError):
            webbridge.dpdf_pair_signal(vid, bad)


@pytest.mark.parametrize("declared", [True, False])
def test_dpdf_features_json_is_the_servers_response(tmp_path, declared):
    """The browser build's features are the native server's, field for field,
    with the raw file declaring m-3m and declaring nothing."""
    from fastapi.testclient import TestClient

    from nebula3d.server.app import create_app
    from nebula3d.server.config import ServerConfig
    from tests.test_dpdf_features import M3M, write_declared_dataset

    write_declared_dataset(tmp_path, "sample_cubic", ("m-3m", M3M) if declared else None)
    vid = "sample-cubic.delta_pdf"
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    served = client.get(f"/api/deltapdf/{vid}/features", params={"min_sigma": 8, "limit": 30})
    assert served.status_code == 200, served.text
    webbridge.setup(workdir=str(tmp_path))
    bridged = json.loads(webbridge.dpdf_features_json(vid, 8.0, 30))
    assert bridged == served.json()
    assert bridged["grouped_by"].startswith("declared symmetry (m-3m" if declared else "sign,")


def test_volume_shell_floors_json_is_the_servers_response(tmp_path, monkeypatch):
    """The browser build's whole-volume shell floors are the native server's,
    field for field: computed natively by the server and in low-memory mode
    by the bridge, as in the browser."""
    from fastapi.testclient import TestClient

    from nebula3d.server import volumes as vol_mod
    from nebula3d.server.app import create_app
    from nebula3d.server.config import ServerConfig
    from nebula3d.server.schemas import ShellFloorsOut
    from tests.test_server import SLUG, write_flatten_stages

    write_flatten_stages(tmp_path)
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    for vid, settings in ((f"{SLUG}.flattened", {}),
                          (f"{SLUG}.flattened", {"percentile": 10.0, "q_step": 0.1,
                                                 "min_count": 5}),
                          (f"{SLUG}.backfilled", {})):
        monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "0")  # native; restored after the test
        vol_mod.clear_cache()
        served = client.get(f"/api/volumes/{vid}/shell-floors", params=settings)
        assert served.status_code == 200, served.text
        vol_mod.clear_cache()  # the bridge computes its own
        webbridge.setup(workdir=str(tmp_path))  # low-memory mode, as in the browser
        bridged = json.loads(webbridge.volume_shell_floors_json(vid, **settings))
        assert bridged == served.json()
        assert set(bridged) == set(ShellFloorsOut.model_fields)
    assert bridged["before_id"] is None
    flattened = json.loads(webbridge.volume_shell_floors_json(f"{SLUG}.flattened"))
    assert flattened["before_id"] == f"{SLUG}.backfilled"
    with pytest.raises(ValueError):
        webbridge.volume_shell_floors_json(f"{SLUG}.flattened", percentile=101.0)
    with pytest.raises(KeyError):
        webbridge.volume_shell_floors_json("nope.flattened")


@pytest.mark.parametrize("stored", ["nan", "zeros", "coarse", "demo", "cubic", "hexagonal"])
def test_volume_coverage_json_is_the_servers_response(tmp_path, stored, monkeypatch):
    """Both adapters measure the run's input without changing the slices' volume."""
    from fastapi.testclient import TestClient

    from nebula3d.analysis.coverage import q_coverage
    from nebula3d.analysis.ub_refine import regrid
    from nebula3d.pipeline import PipelineParams, _write_nebula3d_attrs, load_input, pipeline_paths
    from nebula3d.server import volumes as vol_mod
    from nebula3d.server.app import create_app
    from nebula3d.server.config import ServerConfig
    from nebula3d.server.schemas import CoverageOut
    from tests.test_coverage import Q_CUT, cut_volume
    from tests.test_dpdf_features import M3M, SIX_MMM
    from tests.test_edge_trim import EDGE_CASES, edge_case
    from tests.test_server import SLUG, STEM

    (tmp_path / "raw").mkdir()
    (tmp_path / "processed").mkdir()
    path = tmp_path / "raw" / f"{STEM}.nxs"
    if stored in EDGE_CASES:
        vol = edge_case(stored)
        if stored == "demo":
            vol = regrid(vol, 1.01 * vol.ub_matrix)
    elif stored == "coarse":
        vol = nebula3d.HKLVolume.from_arrays(np.ones((25,) * 3), *[(-3, 3)] * 3,
                                             ub_matrix=np.eye(3) * np.pi / 2)
        vol.mask[:] = vol.q_magnitude() <= 2.7
    else:
        vol = cut_volume(stored)
    nebula3d.save(vol, path)
    if stored in ("cubic", "hexagonal"):
        _write_nebula3d_attrs(path, symmetry_ops=M3M if stored == "cubic" else SIX_MMM)
    if stored == "demo":
        _write_nebula3d_attrs(path, regrid_operations=M3M, source_file="original.nxs")
    stage = pipeline_paths(path, proc_dir=tmp_path / "processed").ringremoved
    nebula3d.save(vol, stage)
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    vid = f"{SLUG}.raw"

    def serve(volume_id, trim):
        params = {} if trim == 1 else {"edge_trim": trim}
        response = client.get(f"/api/volumes/{volume_id}/coverage", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    def bridge(volume_id, trim):
        args = () if trim == 1 else (trim,)
        return json.loads(webbridge.volume_coverage_json(volume_id, *args))

    def snapshot(cached):
        return [a.tobytes() for a in (cached.mask, cached.data, cached.sigma)]

    def check(read, precision):
        vol_mod.release()
        cached = vol_mod.load_volume(path)
        before = snapshot(cached)
        answers = []
        for trim in (0, 1, 2):
            params = PipelineParams(edge_trim=trim, precision=precision)
            expected = q_coverage(load_input(path, params))
            with monkeypatch.context() as mp:
                mp.setattr(nebula3d, "load", lambda *a, **kw: pytest.fail("reread cached input"))
                got = read(vid, trim)
            assert vol_mod.load_volume(path) is cached
            assert snapshot(cached) == before
            assert set(got) == set(CoverageOut.model_fields)
            assert got["id"] == vid
            for key in got.keys() - {"id", "q", "counted"}:
                assert got[key] == getattr(expected, key)
            for key in ("q", "counted"):
                assert got[key] == [round(float(x), 4) for x in getattr(expected, key)]
            answers.append(got)
        saved_id = f"{SLUG}.ringremoved"
        assert read(saved_id, 2) == {**answers[0], "id": saved_id}
        return answers

    monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "0")
    served = check(serve, "float64")
    webbridge.setup(workdir=str(tmp_path))
    assert check(bridge, "float32") == served
    untrimmed, trimmed, _ = served
    if stored not in EDGE_CASES:
        assert untrimmed["q_max_edge"] == pytest.approx(2.7 if stored == "coarse" else Q_CUT,
                                                        abs=untrimmed["q_step"] / 2)
        if stored != "zeros":
            assert trimmed["measured_q_max"] == trimmed["full_q_max"]
        else:
            assert trimmed["measured_q_max"] > trimmed["box_q"] > trimmed["full_q_max"]


def test_volume_texture_json_is_the_servers_response(tmp_path, monkeypatch):
    """The browser build's fill texture over every punch hole is the native
    server's, field for field: computed natively by the server and in
    low-memory mode by the bridge, as in the browser."""
    from fastapi.testclient import TestClient

    from nebula3d.pipeline import pipeline_paths
    from nebula3d.server import volumes as vol_mod
    from nebula3d.server.app import create_app
    from nebula3d.server.config import ServerConfig
    from nebula3d.server.schemas import TextureOut
    from tests.test_server import SLUG, STEM, write_texture_stages

    write_texture_stages(tmp_path, n=61, bias=0.5, share=0.8)
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    vid = f"{SLUG}.backfilled"
    for params in ({}, {"limit": 5, "floor": 0.6, "one_way": 0.5},
                   {"limit": 0, "min_holes": 30, "min_sigma": 2.0}):
        monkeypatch.setenv("NEBULA3D_LOW_MEMORY", "0")  # native; restored after the test
        vol_mod.clear_cache()
        served = client.get(f"/api/volumes/{vid}/texture", params=params)
        assert served.status_code == 200, served.text
        vol_mod.clear_cache()  # the bridge computes its own
        webbridge.setup(workdir=str(tmp_path))  # low-memory mode, as in the browser
        bridged = json.loads(webbridge.volume_texture_json(vid, **params))
        assert bridged == served.json()
        assert set(bridged) == set(TextureOut.model_fields)
    assert bridged["holes"] == [] and not bridged["judged"]  # 27 holes, 30 asked for
    with pytest.raises(ValueError):
        webbridge.volume_texture_json(vid, one_way=1.5)
    with pytest.raises(ValueError):
        webbridge.volume_texture_json(vid, limit=-1)
    with pytest.raises(ValueError, match="backfilled"):
        webbridge.volume_texture_json(f"{SLUG}.braggpunched")
    with pytest.raises(KeyError):
        webbridge.volume_texture_json("nope.backfilled")
    pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs",
                   proc_dir=tmp_path / "processed").braggpunched.unlink()
    with pytest.raises(FileNotFoundError):
        webbridge.volume_texture_json(vid)


def test_consistency_meta_and_slice(ran_pipeline):
    dataset_id, _datasets, _events = ran_pipeline
    meta = json.loads(webbridge.consistency_meta_json(dataset_id))
    assert "metrics" in meta
    assert "pearson_r" in meta["metrics"]
    assert len(meta["shape"]) == 3

    # The reciprocal panels slice on HKL planes; the ΔPDF panel on real-space ones.
    for panel, plane in (("data", "hk"), ("recon", "hk"), ("residual", "hk"),
                         ("dpdf", "xy")):
        env = webbridge.consistency_slice(dataset_id, panel, plane, 0.0)
        header, data = _decode_envelope(bytes(env))
        assert header["nx"] * header["ny"] == data.size


def test_consistency_check_json(ran_pipeline):
    """The run's saved check is what the pipeline logged, read without an FFT."""
    dataset_id, _datasets, events = ran_pipeline
    check = json.loads(webbridge.consistency_check_json(dataset_id))
    assert check["dataset_id"] == dataset_id
    assert check["has_check"] is True
    r = check["metrics"]["pearson_r"]
    logged = [m for s, st, _f, m in events if s == "pdf_check" and st == "done"]
    assert logged and f"r={r:.5f}" in logged[-1]
    with pytest.raises(KeyError):
        webbridge.consistency_check_json("nope")


def test_unknown_volume_raises(ran_pipeline):
    with pytest.raises(KeyError):
        webbridge.volume_meta_json("nope.ringremoved")


def test_bragg_profile_json(ran_pipeline):
    dataset_id, _datasets, _events = ran_pipeline
    prof = json.loads(webbridge.bragg_profile_json(dataset_id))
    assert prof["dataset_id"] == dataset_id
    assert prof["has_profile"] is True
    assert prof["n_peaks"] == len(prof["peaks"]) > 0
    assert prof["width_labels"]


def test_bragg_profile_json_is_the_servers_response(ran_pipeline, tmp_path):
    """The punch's record in the browser build is the native server's, field
    for field. On the run's 25 points (0.5 Å⁻¹ a voxel) no node's background
    shell holds the node test's 8 voxels: the record says how many nodes the
    test left to the search pass, with the notice the punch's done line ends
    on (G2)."""
    from fastapi.testclient import TestClient

    from nebula3d.pipeline import node_test_notice
    from nebula3d.server.app import create_app
    from nebula3d.server.config import ServerConfig
    from nebula3d.server.schemas import BraggProfileOut

    dataset_id, _datasets, events = ran_pipeline
    bridged = json.loads(webbridge.bragg_profile_json(dataset_id))
    client = TestClient(create_app(ServerConfig(data_root=tmp_path / "work")))
    served = client.get(f"/api/bragg/{dataset_id}/profile")
    assert served.status_code == 200, served.text
    assert bridged == served.json()
    assert set(bridged) == set(BraggProfileOut.model_fields) - {"width_q_kind"}
    left = bridged["node_test"]
    assert left["under_floor"] == left["examined"] > 0 and left["left_to_search"] is True
    assert left["voxel_q"] > left["needs_q"] == 0.1433
    assert left["notice"] == node_test_notice(left["under_floor"], left["examined"],
                                              left["voxel_q"], left["needs_q"])
    (done,) = [m for stage, status, _f, m in events if stage == "punch" and status == "done"]
    assert done.endswith(f". ⚠ {left['notice']}")
    # Every node was left to the search: the peaks at nodes are its, as their records say.
    assert {p["found_by"] for p in bridged["peaks"]} == {"search"}
    assert any(p["source_node_hkl"] is not None for p in bridged["peaks"])


def test_modulation_payloads_are_the_servers(ran_pipeline, tmp_path):
    """The browser build's modulation payloads are the native server's, byte
    for byte: the check of a declaration, a slice's labels from the punch's
    record, and the record in the punch's profile (the run's default, which
    declares nothing since plan 4.15's P3)."""
    from fastapi.testclient import TestClient

    from nebula3d.server.app import create_app
    from nebula3d.server.config import ServerConfig

    dataset_id, _datasets, _events = ran_pipeline
    client = TestClient(create_app(ServerConfig(data_root=tmp_path / "work")))
    for body in ({}, {"modulation": "none"}, {"modulation": "1/3, 0, 0"},
                 {"modulation": {"k": "0.2, 0, 1/2", "order": 2}, "cell": [2, 1, 1],
                  "symmetry_ops": "h+k,-h,l; -h,-k,-l"},
                 {"modulation": {"k": "1/3, 0"}}):
        served = client.post("/api/modulation/check", json=body)
        assert served.status_code == 200, served.text
        assert json.loads(webbridge.modulation_check_json(json.dumps(body))) == served.json()
    for plane, value, interp in (("hk", 0.0, False), ("kl", 1.0 / 3.0, False),
                                 ("h0l", 0.5, True)):
        served = client.get(f"/api/modulation/{dataset_id}/labels",
                            params={"plane": plane, "value": value, "interp": interp})
        assert served.status_code == 200, served.text
        bridged = webbridge.modulation_labels_slice(dataset_id, plane, value, interp)
        assert bridged == served.content
    header, labels = _decode_envelope(bridged)
    assert header["recorded"] is True and header["declared"] is None
    assert header["legend"] == [] and not labels.any()
    assert labels.size == header["nx"] * header["ny"]
    record = json.loads(webbridge.bragg_profile_json(dataset_id))["modulation"]
    assert header["cell"] == record["cell"]
    assert record["declared"] is None and record["legacy"] is None
    assert record["bunching"] is None
    with pytest.raises(KeyError):
        webbridge.modulation_labels_slice("nope", "hk", 0.0)


def test_bragg_profile_json_missing_file(ran_pipeline):
    from pathlib import Path

    dataset_id, _datasets, _events = ran_pipeline
    prof = json.loads(webbridge.bragg_profile_json(dataset_id))
    Path(prof["profile_path"]).unlink()
    prof2 = json.loads(webbridge.bragg_profile_json(dataset_id))
    assert prof2["has_profile"] is False
    assert prof2["peaks"] == []


def test_bragg_profile_json_unknown_dataset(ran_pipeline):
    with pytest.raises(KeyError):
        webbridge.bragg_profile_json("nope")


def test_ring_diagnostics_json_is_the_servers_response(tmp_path):
    """The ring removal's record in the browser build is the native server's,
    field for field. The demo on 41 points over ±4 r.l.u. (0.3 Å⁻¹ a voxel):
    the rings the pooled model detected and could not confirm on that grid,
    with the notice its run log line ends on (G1)."""
    from fastapi.testclient import TestClient

    from nebula3d.server.app import create_app
    from nebula3d.server.config import ServerConfig
    from nebula3d.server.schemas import RingDiagnosticsOut

    webbridge.setup(workdir=str(tmp_path / "work"))
    dataset_id = webbridge.make_demo_input(n=41)
    events: list[tuple] = []
    webbridge.run("rings", "{}", flatten_enabled=True, force=True,
                  progress=lambda *ev: events.append(ev))
    bridged = json.loads(webbridge.ring_diagnostics_json(dataset_id))
    client = TestClient(create_app(ServerConfig(data_root=tmp_path / "work")))
    served = client.get(f"/api/rings/{dataset_id}/diagnostics")
    assert served.status_code == 200, served.text
    assert bridged == served.json()
    assert set(bridged) == set(RingDiagnosticsOut.model_fields)
    left = bridged["unconfirmed_at_grid"]
    assert bridged["has_diagnostics"] is True and left["count"] > 0
    (done,) = [m for stage, status, _f, m in events if stage == "rings" and status == "done"]
    assert done.endswith(f". ⚠ {left['notice']}")
    with pytest.raises(KeyError):
        webbridge.ring_diagnostics_json("nope")


def test_ring_diagnostics_json_without_a_ring_left(ran_pipeline):
    """On the run's 25 points (0.5 Å⁻¹ a voxel) the pooled model detects no
    shell: its record has none left unconfirmed, and its log no notice."""
    dataset_id, _datasets, events = ran_pipeline
    record = json.loads(webbridge.ring_diagnostics_json(dataset_id))
    assert record["has_diagnostics"] is True and record["unconfirmed_at_grid"] is None
    (done,) = [m for stage, status, _f, m in events if stage == "rings" and status == "done"]
    assert "⚠" not in done


def test_volume_ub_check_json(tmp_path):
    """The UB check through the bridge, on the demo crystal (a = 4.2 Å, its UB
    right): no symmetry declared, so the rotation and a triclinic cell are fitted."""
    webbridge.setup(workdir=str(tmp_path / "work"))
    ds = webbridge.make_demo_input(n=101)
    out = json.loads(webbridge.volume_ub_check_json(f"{ds}.raw", "1,1,1"))
    assert out["id"] == f"{ds}.raw"
    assert out["fit"] == "both" and out["symmetrised"] is None
    assert out["cell"][:3] == pytest.approx([4.2, 4.2, 4.2], rel=2e-3)
    assert out["angle_deg"] < 0.05
    # The mean offset the fit leaves, r.l.u.: none on a right UB and origin.
    assert max(abs(x) for x in out["mean_offset_rlu"]) < 1e-3 and out["origin_doubt"] is None
    with pytest.raises(ValueError, match="cell must be"):
        webbridge.volume_ub_check_json(f"{ds}.raw", "0,1,1")


def test_save_dpdf_envelope(ran_pipeline):
    dataset_id, _datasets, _events = ran_pipeline
    env = bytes(webbridge.save_dpdf(dataset_id, q_min=0.5, q_max=3.0))
    (header_len,) = struct.unpack_from("<I", env, 0)
    header = json.loads(env[4 : 4 + header_len].decode("utf-8"))
    assert header["filename"].endswith(".h5")
    assert "delta_pdf" in header["filename"]
    payload = env[4 + header_len:]
    assert payload[:8] == b"\x89HDF\r\n\x1a\n"  # HDF5 magic signature
    # The temp file must not linger in the workspace (unlinked after read).
    cfg = webbridge._S.cfg
    assert cfg is not None
    assert header["filename"] not in {p.name for p in cfg.processed_dir.iterdir()}


def test_inspect_input_admits_full_resolution_volume(tmp_path):
    """A real full-resolution grid (301×401×401 = 48.4 M voxels, float64) must
    pass the browser memory gate — the 4 GB Pyodide heap plus the memory-lean
    float64 pipeline admit it (no precision reduction, see webbridge budget).

    Metadata-only file: the gate reads just the HDF5 dataset shape, so the
    dataset is never written (h5py allocates contiguous storage lazily).
    """
    import h5py

    webbridge.setup(workdir=str(tmp_path / "work"))
    path = tmp_path / "full_res.h5"
    with h5py.File(path, "w") as f:
        f.create_group("entry").create_dataset(
            "data", shape=(301, 401, 401), dtype="f8")

    report = json.loads(webbridge.inspect_input("full_res.h5", str(path)))
    assert report["shape"] == [301, 401, 401]
    assert report["n_voxels"] == 301 * 401 * 401
    assert report["ok"] is True, report["message"]


def test_inspect_input_still_rejects_oversized_volume(tmp_path):
    """Beyond the physical 4 GB WASM ceiling the gate must still refuse."""
    import h5py

    webbridge.setup(workdir=str(tmp_path / "work"))
    path = tmp_path / "huge.h5"
    with h5py.File(path, "w") as f:
        f.create_group("entry").create_dataset(
            "data", shape=(501, 501, 501), dtype="f8")  # 125 M voxels

    report = json.loads(webbridge.inspect_input("huge.h5", str(path)))
    assert report["ok"] is False
    assert "native build" in report["message"]
    # QUICKSTART's route: nebula3d is not on PyPI, so it installs from a clone.
    assert 'pip install -e ".[web]"' in report["message"]
    assert "git clone https://github.com/drthyang/nebula3d" in report["message"]
    assert 'pip install "nebula3d' not in report["message"]


def test_inspect_dataset_json_is_the_load_gate_for_a_volume_already_here(tmp_path):
    """The console asks before a run (web/src/api/browserLimit.ts): the same
    report as the gate at load, for a dataset in the workspace that never
    passed it, such as a regridded volume."""
    work = tmp_path / "work"
    webbridge.setup(workdir=str(work))
    huge = _shape_only_volume(work / "raw" / "regridded.nxs", (501, 501, 501))
    small = _shape_only_volume(work / "raw" / "small.nxs", (101, 101, 101))
    try:
        report = json.loads(webbridge.inspect_dataset_json("regridded"))
        assert report == json.loads(webbridge.inspect_input("regridded.nxs", huge))
        assert report["ok"] is False and report["n_voxels"] == 501**3
        assert report["est_peak_mb"] * 1e6 > webbridge._BROWSER_PEAK_BUDGET_BYTES
        assert json.loads(webbridge.inspect_dataset_json("small"))["ok"] is True

        # A phone's gate is the tab-wide one, as at load.
        webbridge.setup(workdir=str(work), mobile=True)
        phone = json.loads(webbridge.inspect_dataset_json("small"))
        assert phone == json.loads(webbridge.inspect_input("small.nxs", small))
        assert phone["device"] == "mobile"
    finally:
        webbridge.setup(workdir=str(work))
    with pytest.raises(KeyError):
        webbridge.inspect_dataset_json("not-here")


def _shape_only_volume(path, shape):
    import h5py

    with h5py.File(path, "w") as f:
        f.create_group("entry").create_dataset("data", shape=shape, dtype="f8")
    return str(path)


def test_inspect_input_phone_gate_is_tab_wide(tmp_path):
    """On a phone / tablet the whole tab is budgeted (the OS kills the one
    content process and the browser reloads the page): ~5 M voxels, the 161³
    demo (4.2 M) fits, a desktop-sized volume is refused with a message that
    points to a desktop browser.  setup() without mobile restores the desktop
    gate."""
    demo = _shape_only_volume(tmp_path / "demo.h5", (161, 161, 161))
    mid = _shape_only_volume(tmp_path / "mid.h5", (201, 201, 151))  # 6.1 M
    try:
        webbridge.setup(workdir=str(tmp_path / "work"), mobile=True)
        report = json.loads(webbridge.inspect_input("demo.h5", demo))
        assert report["ok"] is True, report["message"]
        assert report["device"] == "mobile"
        assert 4_300_000 < report["ceiling_voxels"] < 8_000_000
        # the estimate counts the runtime, not just the pipeline's heap
        assert report["est_peak_mb"] > 550 + 4.2 * 125

        report = json.loads(webbridge.inspect_input("mid.h5", mid))
        assert report["ok"] is False
        message = report["message"]
        assert "phone or tablet" in message
        assert "desktop browser" in message
        assert "native build" in message
    finally:
        webbridge.setup(workdir=str(tmp_path / "work"))

    report = json.loads(webbridge.inspect_input("mid.h5", mid))
    assert report["ok"] is True and report["device"] == "desktop"
    assert report["ceiling_voxels"] == 80_000_000


def test_memory_budget_follows_the_device_class(tmp_path):
    """The memory bar's budgets are the size gate's own: the heap budget on a
    desktop, the tab-wide budget on a phone / tablet."""
    try:
        webbridge.setup(workdir=str(tmp_path / "work"), mobile=True)
        budget = json.loads(webbridge.memory_budget_json())
        assert budget == {
            "device": "mobile",
            "heap_budget_bytes": webbridge._BROWSER_PEAK_BUDGET_BYTES,
            "tab_budget_bytes": webbridge._PHONE_TAB_BUDGET_BYTES,
        }
    finally:
        webbridge.setup(workdir=str(tmp_path / "work"))
    budget = json.loads(webbridge.memory_budget_json())
    assert budget["device"] == "desktop" and budget["tab_budget_bytes"] is None
    # the heap budget leaves room under Pyodide's 4 GiB ceiling
    assert budget["heap_budget_bytes"] < 4 * 2**30


# ---------------------------------------------------------------------------
# run_async — the parallel-rings orchestration seam
# ---------------------------------------------------------------------------
def test_run_async_without_pool_delegates(tmp_path):
    """Natively there is no JS ring pool, so run_async must behave exactly
    like run(): full pipeline, every stage present."""
    import asyncio

    webbridge.setup(workdir=str(tmp_path / "work"))
    dataset_id = webbridge.make_demo_input(n=25)
    events: list[tuple] = []

    def progress(stage, status, fraction, message):
        events.append((stage, status, fraction, message))

    datasets = json.loads(asyncio.run(webbridge.run_async(
        "", "{}", flatten_enabled=True, force=True, progress=progress)))
    by_name = {s["name"]: s for s in datasets[0]["stages"]}
    assert datasets[0]["id"] == dataset_id
    assert by_name["delta_pdf"]["exists"]
    stages_seen = {ev[0] for ev in events}
    assert (set(webbridge.STAGES) - {"symmetry_average"}).issubset(stages_seen)


def test_run_async_with_pool_matches_sync_run(tmp_path, monkeypatch):
    """With a (fake) pool installed, run_async fans the ring stage out through
    nebula3d.ringworker and must reproduce run()'s artifacts bit for bit.  The
    pool serves the per-plane models, so this pins ``patched``."""
    import asyncio

    import nebula3d
    from tests.test_ring_parallel import FakeExecutor

    params = json.dumps({"rings_model": "patched"})
    # Reference: plain sync run in workspace A.
    webbridge.setup(workdir=str(tmp_path / "a"))
    webbridge.make_demo_input(n=25)
    webbridge.run("", params, flatten_enabled=True, force=True)
    ring_a = sorted((tmp_path / "a" / "processed").glob("*_ringremoved.h5"))[0]
    vol_a = nebula3d.load(ring_a)

    # Parallel: fake pool + FakeExecutor in workspace B.
    monkeypatch.setattr(webbridge, "_ring_pool_js", lambda: object())
    monkeypatch.setattr(webbridge, "_JsPlaneExecutor",
                        lambda pool, progress=None: FakeExecutor(n_workers=3))
    webbridge.setup(workdir=str(tmp_path / "b"))
    webbridge.make_demo_input(n=25)
    events: list[tuple] = []

    def progress(stage, status, fraction, message):
        events.append((stage, status, fraction, message))

    datasets = json.loads(asyncio.run(webbridge.run_async(
        "", params, flatten_enabled=True, force=True, progress=progress)))
    ring_b = sorted((tmp_path / "b" / "processed").glob("*_ringremoved.h5"))[0]
    vol_b = nebula3d.load(ring_b)

    assert np.array_equal(vol_a.data, vol_b.data)
    assert np.array_equal(vol_a.mask, vol_b.mask)
    assert np.array_equal(vol_a.sigma, vol_b.sigma)
    # The fan-out label reaches the progress stream, and downstream stages ran.
    assert any("3-way" in ev[3] for ev in events if ev[0] == "rings")
    by_name = {s["name"]: s for s in datasets[0]["stages"]}
    assert by_name["delta_pdf"]["exists"]


def test_run_async_refuses_a_missing_step_before_the_pool_starts(tmp_path, monkeypatch):
    """The punch switched on, left out and without an output: said before the ring stage, which
    the pool computes on its own ahead of run_pipeline."""
    import asyncio

    from nebula3d.pipeline import StaleInputError

    webbridge.setup(workdir=str(tmp_path))
    webbridge.make_demo_input(n=25)
    monkeypatch.setattr(webbridge, "_ring_pool_js", lambda: object())
    monkeypatch.setattr(webbridge, "_JsPlaneExecutor", lambda *_a, **_k: pytest.fail("computed"))
    with pytest.raises(StaleInputError, match="the Bragg punch is switched on but has no output"):
        asyncio.run(webbridge.run_async("rings,backfill", json.dumps({"rings_model": "patched"}),
                                        flatten_enabled=True))


def test_run_async_pool_skipped_when_rings_current(tmp_path, monkeypatch):
    """A resume run whose ring artifact is current must not engage the pool
    (resume_plan is the shared gate)."""
    import asyncio

    webbridge.setup(workdir=str(tmp_path / "work"))
    webbridge.make_demo_input(n=25)
    webbridge.run("", "{}", flatten_enabled=True, force=True)

    def _boom(pool):  # noqa: ANN001
        raise AssertionError("pool must not be constructed on a current resume")

    monkeypatch.setattr(webbridge, "_ring_pool_js", lambda: object())
    monkeypatch.setattr(webbridge, "_JsPlaneExecutor", _boom)
    events: list[tuple] = []

    def progress(stage, status, fraction, message):
        events.append((stage, status, fraction, message))

    asyncio.run(webbridge.run_async(
        "", "{}", flatten_enabled=True, force=False, progress=progress))
    assert any(status == "skip" for st, status, _f, _m in events if st == "rings")


def test_run_async_from_the_punch_fans_out_stale_rings_and_reuses_current_ones(
        tmp_path, monkeypatch):
    """The console's run from the punch with the symmetry average off: every
    enabled stage, force_from the punch. A ring setting changed since leaves
    the ring output stale, and the pool makes it again (resume_plan,
    the shared gate, decides it by its record); a current one is reused
    without the pool."""
    import asyncio

    from tests.test_ring_parallel import FakeExecutor

    stages = ",".join(st for st in webbridge.STAGES if st != "symmetry_average")
    webbridge.setup(workdir=str(tmp_path / "work"))
    dataset_id = webbridge.make_demo_input(n=25)
    webbridge.run("", json.dumps({"rings_model": "patched"}), flatten_enabled=True, force=True)
    changed = json.dumps({"rings_model": "patched", "rings_n_patches": 4})
    stale = json.loads(webbridge.stale_outputs_json(dataset_id, changed, True))["stale"]
    assert "ringremoved" in stale

    built: list[object] = []

    def executor(pool, progress=None):  # noqa: ANN001
        built.append(pool)
        return FakeExecutor(n_workers=3)

    monkeypatch.setattr(webbridge, "_ring_pool_js", lambda: object())
    monkeypatch.setattr(webbridge, "_JsPlaneExecutor", executor)
    events: list[tuple] = []

    def progress(stage, status, fraction, message):
        events.append((stage, status, fraction, message))

    asyncio.run(webbridge.run_async(
        stages, changed, flatten_enabled=True, force=False, force_from="punch",
        progress=progress))
    assert len(built) == 1
    assert any("3-way" in ev[3] for ev in events if ev[0] == "rings")
    assert json.loads(webbridge.stale_outputs_json(dataset_id, changed, True)) == {"stale": {}}

    events.clear()
    asyncio.run(webbridge.run_async(
        stages, changed, flatten_enabled=True, force=False, force_from="punch",
        progress=progress))
    assert len(built) == 1
    assert any(status == "skip" for st, status, _f, _m in events if st == "rings")
    assert any(status == "done" for st, status, _f, _m in events if st == "punch")


# ---------------------------------------------------------------------------
# the symmetry average (stage 0), switched on from params_json
# ---------------------------------------------------------------------------
_SYMMETRIZE = {"symmetry_average_enabled": True, "symmetry_average_laue": "4/mmm"}


def test_run_with_the_symmetry_average_switched_on(tmp_path):
    """The page switches stage 0 on with a Laue class in params_json: it runs
    before the ring removal, its output is listed between raw and the ring
    removal, and the volumes after it declare its operations."""
    webbridge.setup(workdir=str(tmp_path / "work"))
    dataset_id = webbridge.make_demo_input(n=25)  # 4/mmm: the rods break the cubic 3-fold
    events: list[tuple] = []
    datasets = json.loads(webbridge.run(
        "symmetry_average,rings", json.dumps(_SYMMETRIZE), flatten_enabled=True,
        force=True, progress=lambda *a: events.append(a)))
    stages = datasets[0]["stages"]
    assert [s["name"] for s in stages][:3] == ["raw", "symmetrized", "ringremoved"]
    by_name = {s["name"]: s for s in stages}
    assert by_name["symmetrized"]["exists"] and by_name["ringremoved"]["exists"]
    assert any(e[0] == "symmetry_average" and e[1] == "done" and "4/mmm" in e[3]
               for e in events)
    for stage in ("symmetrized", "ringremoved"):
        meta = json.loads(webbridge.volume_meta_json(f"{dataset_id}.{stage}"))
        assert meta["symmetry"] == "4/mmm" and len(meta["symmetry_ops"]) == 16


def test_run_async_with_pool_rings_the_symmetrized_volume(tmp_path, monkeypatch):
    """The out-of-band ring stage reads what the symmetry average wrote and
    finishes as run_pipeline's does (the removal shared over the orbits): the
    same ring output as the sync run, bit for bit."""
    import asyncio

    import nebula3d
    from tests.test_ring_parallel import FakeExecutor

    params = json.dumps({"rings_model": "patched", **_SYMMETRIZE})
    webbridge.setup(workdir=str(tmp_path / "a"))
    webbridge.make_demo_input(n=25)
    webbridge.run("symmetry_average,rings", params, flatten_enabled=True, force=True)
    ring_a = nebula3d.load(next((tmp_path / "a" / "processed").glob("*_ringremoved.h5")))

    monkeypatch.setattr(webbridge, "_ring_pool_js", lambda: object())
    monkeypatch.setattr(webbridge, "_JsPlaneExecutor",
                        lambda pool, progress=None: FakeExecutor(n_workers=3))
    webbridge.setup(workdir=str(tmp_path / "b"))
    webbridge.make_demo_input(n=25)
    events: list[tuple] = []
    asyncio.run(webbridge.run_async("symmetry_average,rings", params, flatten_enabled=True,
                                    force=True, progress=lambda *a: events.append(a)))
    processed = tmp_path / "b" / "processed"
    ring_b = nebula3d.load(next(processed.glob("*_ringremoved.h5")))
    assert next(processed.glob("*_symmetrized.h5")).exists()
    assert any("3-way" in ev[3] for ev in events if ev[0] == "rings")
    assert any("averaged over 16 symmetry operations" in ev[3] for ev in events
               if ev[0] == "rings")
    assert np.array_equal(ring_a.data, ring_b.data)
    assert np.array_equal(ring_a.mask, ring_b.mask)


# ---------------------------------------------------------------------------
# the stages' switches, which the page sends in params_json
# ---------------------------------------------------------------------------
def _numbers(path: Path) -> dict:
    import h5py

    out: dict = {}
    with h5py.File(path, "r") as f:
        f.visititems(lambda name, obj: out.__setitem__(name, obj[()])
                     if isinstance(obj, h5py.Dataset) and obj.dtype.kind in "biuf" else None)
    return out


def _same_numbers(a: Path, b: Path) -> bool:
    na, nb = _numbers(a), _numbers(b)
    return na.keys() == nb.keys() and all(
        np.array_equal(na[k], nb[k], equal_nan=True) for k in na)


def _demo_after_a_full_run(workdir: Path) -> Path:
    """A workspace with the demo input and every output of a full run."""
    webbridge.setup(workdir=str(workdir))
    webbridge.make_demo_input(n=25)
    webbridge.run("", "{}", flatten_enabled=True, force=True)
    return workdir / "processed"


_PUNCH_OFF = json.dumps({"rings_enabled": True, "punch_enabled": False,
                         "backfill_enabled": True})


def test_run_with_a_stage_switched_off_passes_its_input_through(tmp_path):
    """The bridge takes the page's switches in params_json: after a full run,
    a run with the punch off has the backfill read the ring-removed volume,
    never the punched one the full run left (which stays as it was), and
    gives a fresh punch-off run's backfilled volume."""
    from nebula3d.pipeline import pipeline_paths

    webbridge.setup(workdir=str(tmp_path / "fresh"))
    webbridge.make_demo_input(n=25)
    webbridge.run("rings,backfill", _PUNCH_OFF, flatten_enabled=True)
    fresh = next((tmp_path / "fresh" / "processed").glob("*_backfilled.h5"))

    proc = _demo_after_a_full_run(tmp_path / "work")
    paths = pipeline_paths(tmp_path / "work" / "raw" / "synthetic_rocksalt.nxs", proc_dir=proc)
    left = paths.braggpunched.read_bytes()
    assert not _same_numbers(paths.backfilled, fresh)  # the switch matters
    events: list[tuple] = []
    webbridge.run("rings,backfill,flatten,pdf,pdf_check", _PUNCH_OFF, flatten_enabled=True,
                  force=True, progress=lambda *a: events.append(a))

    assert ("backfill", "progress", None,
            f"Bragg punch disabled: the backfill reads {paths.ringremoved.name}") in events
    assert _same_numbers(paths.backfilled, fresh)
    assert paths.braggpunched.read_bytes() == left


def test_run_async_never_fans_out_a_switched_off_ring_stage(tmp_path, monkeypatch):
    """With the ring removal off, the ring pool is not engaged even when
    forced (resume_plan is the shared gate), and the punch reads the
    raw input."""
    import asyncio

    _demo_after_a_full_run(tmp_path / "work")

    def _boom(pool, progress=None):  # noqa: ANN001
        raise AssertionError("the pool must not run a switched-off ring stage")

    monkeypatch.setattr(webbridge, "_ring_pool_js", lambda: object())
    monkeypatch.setattr(webbridge, "_JsPlaneExecutor", _boom)
    events: list[tuple] = []
    params = json.dumps({"rings_model": "patched", "rings_enabled": False})
    asyncio.run(webbridge.run_async("", params, flatten_enabled=True, force=True,
                                    progress=lambda *a: events.append(a)))
    assert ("rings", "skip", None, "ring removal disabled (no powder rings removed)") in events
    assert ("punch", "progress", None,
            "ring removal disabled: the Bragg punch reads synthetic_rocksalt.nxs") in events


def test_the_webgpu_dpdf_takes_the_volume_run_pipeline_takes(tmp_path, monkeypatch):
    """The browser's WebGPU ΔPDF path resolves its input as run_pipeline's
    ΔPDF stage does: with the backfill and the flatten off, the punched
    volume, never the backfilled or flattened one a full run left, in
    processed/ or among a tuning trial's inputs; with every cleanup stage
    off, the raw input, which it leaves to the CPU path (its edge trim)."""
    import asyncio

    from nebula3d.pipeline import STAGES, pipeline_paths
    from nebula3d.server.params import build_params

    proc = _demo_after_a_full_run(tmp_path / "work")
    paths = pipeline_paths(tmp_path / "work" / "raw" / "synthetic_rocksalt.nxs", proc_dir=proc)

    async def no_gpu(gpu, plan):  # the GPU refuses: the CPU path takes over
        return None

    monkeypatch.setattr(webbridge, "_gpu_forward", no_gpu)

    def gpu_pdf(off: dict, stages=STAGES, inputs=None):
        params = build_params(webbridge._make_request(
            json.dumps(off), off.get("flatten_enabled", True)))
        # as run_async sets it: the browser's float32, the precision of the run above
        webbridge._browser_settings(params, json.dumps(off), run=True)
        events: list[tuple] = []
        done = asyncio.run(webbridge._run_pdf_stages_gpu(
            params, tuple(stages), True, None, lambda *a: events.append(a), object(),
            proc_dir=proc, inputs=inputs))
        return done, events

    notice = ("pdf", "progress", None,
              f"backfill and flatten disabled: the ΔPDF transforms {paths.braggpunched.name}, "
              "with no background removed")
    off = {"backfill_enabled": False, "flatten_enabled": False}
    done, events = gpu_pdf(off)
    assert done is False and notice in events
    inputs = {"rings": paths.ringremoved, "punch": paths.braggpunched,
              "backfill": paths.backfilled, "flatten": paths.flattened}
    done, events = gpu_pdf(off, stages=("pdf", "pdf_check"), inputs=inputs)
    assert done is False and notice in events
    done, events = gpu_pdf({"rings_enabled": False, "punch_enabled": False,
                            "backfill_enabled": False, "flatten_enabled": False})
    assert done is False and events == []


def test_browser_run_is_matplotlib_free(tmp_path):
    """The Pyodide boot no longer loads matplotlib (~9 MB of wheels), so a full
    browser-style run — import the bridge, make the demo input, run every
    stage — must succeed with matplotlib *uninstallable*: a fresh interpreter
    with the import blocked exactly as a missing package would be.  Guards
    both the lazy ``nebula3d.visualization`` import and the bridge skipping the
    native ``pdf_check`` PNG (the only matplotlib consumer on the run path)."""
    import subprocess
    import sys

    code = (
        "import sys\n"
        "sys.modules['matplotlib'] = None  # any `import matplotlib` -> ImportError\n"
        "import json\n"
        "from nebula3d import webbridge\n"
        f"webbridge.setup(workdir={str(tmp_path / 'work')!r})\n"
        "webbridge.make_demo_input(n=25)\n"
        "out = json.loads(webbridge.run('', '{}', flatten_enabled=True, force=True))\n"
        "assert out, 'no datasets returned'\n"
        "loaded = [m for m in sys.modules if m.startswith('matplotlib') "
        "and sys.modules[m] is not None]\n"
        "assert not loaded, loaded\n"
    )
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True,
                          text=True, env={**os.environ, "MPLCONFIGDIR": str(tmp_path)})
    assert proc.returncode == 0, proc.stderr


# ---------------------------------------------------------------------------
# The CPython adapter at the Worker seam (web/src/llm/evals/devData/bridge.py)
# ---------------------------------------------------------------------------
# The replay tests (web/src/llm/evals/devData/) run the engine, the stores and
# the Pilot's tools over the pipeline worker's messages, answered by this
# bridge from the same webbridge over stdio. The TS side's type test pins its
# Worker to every WorkerRequest type; these pin the bridge to the same union,
# read from pyodideWorker.ts, and the frames both ends share.
_REPO = Path(__file__).resolve().parents[1]
_BRIDGE = _REPO / "web" / "src" / "llm" / "evals" / "devData" / "bridge.py"
_FRAME = struct.Struct("<II")


def _bridge_module():
    spec = importlib.util.spec_from_file_location("devdata_bridge", _BRIDGE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _worker_request_types() -> list[str]:
    """The `type`s of pyodideWorker.ts's WorkerRequest union, in order."""
    text = (_REPO / "web" / "src" / "workers" / "pyodideWorker.ts").read_text()
    union = re.search(r"type WorkerRequest =(.*?);\n\n", text, re.S)
    assert union, "pyodideWorker.ts no longer declares the WorkerRequest union"
    return re.findall(r'type: "(\w+)"', union.group(1))


def _bridge_env() -> dict[str, str]:
    path = os.pathsep.join(p for p in (str(_REPO / "src"), os.environ.get("PYTHONPATH")) if p)
    return {**os.environ, "PYTHONPATH": path}


class _StdioBridge:
    """A client of the bridge's frames: [u32 LE header len][u32 LE body len][JSON][bytes]."""

    def __init__(self, root):
        self.proc = subprocess.Popen(
            [sys.executable, str(_BRIDGE), "serve", "--root", str(root)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=_bridge_env())

    def send(self, header: dict, body: bytes = b"") -> None:
        data = json.dumps(header).encode()
        self.proc.stdin.write(_FRAME.pack(len(data), len(body)) + data + body)
        self.proc.stdin.flush()

    def recv(self) -> tuple[dict, bytes]:
        lengths = self.proc.stdout.read(_FRAME.size)
        if len(lengths) != _FRAME.size:
            self.proc.kill()
            pytest.fail(f"the bridge ended: {self.proc.stderr.read().decode()[-2000:]}")
        n_header, n_body = _FRAME.unpack(lengths)
        header = json.loads(self.proc.stdout.read(n_header))
        return header, self.proc.stdout.read(n_body) if n_body else b""

    def call(self, header: dict, body: bytes = b"") -> tuple[dict, bytes, list[dict]]:
        """Send one message; the reply to it, and the events before it."""
        self.send(header, body)
        events = []
        while True:
            reply, data = self.recv()
            if reply["id"] is None:
                events.append(reply)
                continue
            assert reply["id"] == header["id"], reply
            return reply, data, events


def test_the_bridge_handles_every_worker_message_type():
    types = _worker_request_types()
    assert types == ["boot", "load_file", "load_demo", "run_pipeline", "json_call", "slice_call"]
    assert set(_bridge_module().WORKER_TYPES) == set(types)


def test_the_bridge_runs_every_stage_of_the_pipeline():
    # A stage missing from its list would be dropped from the replays' runs,
    # as one missing from the worker's is from the browser's.
    from nebula3d.pipeline import STAGES

    assert tuple(_bridge_module().STAGES) == STAGES


def test_the_stdio_bridge_answers_every_message_type(tmp_path):
    from nebula3d.demo import demo_volume

    bridge = _StdioBridge(tmp_path / "root")
    answered = set()
    try:
        reply, _, events = bridge.call(
            {"id": 1, "type": "boot", "wheelBase": "https://example.invalid/", "mobile": False})
        assert reply["type"] == "result" and reply["payload"].startswith("native:nebula3d-")
        assert [e["type"] for e in events] == ["boot_status"] and events[0]["ready"] is True
        gpu, _ = bridge.recv()  # no WebGPU: the CPU FFT, as in a browser without it
        assert gpu == {"id": None, "type": "gpu_status", "available": False, "adapter": "",
                       "maxBufferMB": 0}
        answered.add("boot")

        small = tmp_path / "small.nxs"
        nebula3d.save(demo_volume(9, dtype=np.float32), small)
        reply, _, _ = bridge.call({"id": 2, "type": "load_file", "name": "small.nxs"},
                                  small.read_bytes())
        assert reply == {"id": 2, "type": "result", "payload": "small"}
        answered.add("load_file")

        # n: a coarse demo for the test (the worker always loads 161³).
        reply, _, _ = bridge.call({"id": 3, "type": "load_demo", "n": 25})
        assert reply["payload"] == "synthetic-rocksalt"
        answered.add("load_demo")

        reply, _, events = bridge.call({
            "id": 4, "type": "run_pipeline", "paramsJson": "{}", "flattenEnabled": True,
            "force": True, "forceFrom": None, "stages": None, "tuningRun": None,
            "tuningTrial": None})
        assert reply["type"] == "result", reply
        # Every stage streams progress, but the symmetry average: off by default.
        assert ({e["stage"] for e in events if e["type"] == "progress"}
                >= set(webbridge.STAGES) - {"symmetry_average"})
        assert {d["id"] for d in json.loads(reply["payload"])} == {"small", "synthetic-rocksalt"}
        answered.add("run_pipeline")

        reply, _, _ = bridge.call({"id": 5, "type": "json_call", "method": "dataset_json",
                                   "args": ["synthetic-rocksalt"]})
        assert json.loads(reply["payload"])["id"] == "synthetic-rocksalt"
        answered.add("json_call")

        reply, data, _ = bridge.call({"id": 6, "type": "slice_call", "method": "volume_slice",
                                      "args": ["synthetic-rocksalt.flattened", "hk0", 0, False]})
        assert reply == {"id": 6, "type": "result_binary"}
        header, values = _decode_envelope(data)
        assert values.size == header["nx"] * header["ny"] > 0
        answered.add("slice_call")

        # A Python exception is the error reply, as Pyodide words it: the traceback.
        for n, method in enumerate(("no_such_method", "_S", "volume_slice"), start=7):
            reply, _, _ = bridge.call({"id": n, "type": "json_call", "method": method,
                                       "args": ["nope"]})
            assert reply["type"] == "error" and reply["message"].startswith("Traceback"), reply

        # A dev case: built, run, kept, then given again from the snapshot.
        reply, _, _ = bridge.call({"id": "ctl-1", "type": "dev_case", "case": "dev-control",
                                   "n": 81, "arm": "B", "run": 1})
        assert reply["type"] == "result" and reply["payload"]["restored"] is False, reply
        dev_id = reply["payload"]["dataset_id"]
        assert dev_id.endswith("-B1") and "control" not in dev_id  # the label stays opaque
        reply, _, _ = bridge.call({"id": 20, "type": "run_pipeline", "paramsJson": "{}",
                                   "flattenEnabled": True, "force": False, "forceFrom": None,
                                   "stages": None, "tuningRun": None, "tuningTrial": None})
        (ran,) = json.loads(reply["payload"])  # the fresh workspace holds the case alone
        assert ran["id"] == dev_id and all(s["exists"] for s in ran["stages"])
        reply, _, _ = bridge.call({"id": "ctl-2", "type": "dev_snapshot", "case": "dev-control",
                                   "n": 81, "arm": "B", "run": 1})
        assert reply["payload"] is True
        reply, _, _ = bridge.call({"id": "ctl-3", "type": "dev_case", "case": "dev-control",
                                   "n": 81, "arm": "B", "run": 1})
        assert reply["payload"] == {"dataset_id": dev_id, "restored": True}
        reply, _, _ = bridge.call({"id": 21, "type": "json_call", "method": "datasets_json",
                                   "args": []})
        (restored,) = json.loads(reply["payload"])
        assert restored["stages"] == ran["stages"]
        # Only the dev split is built.
        reply, _, _ = bridge.call({"id": "ctl-4", "type": "dev_case", "case": "not-a-dev-case",
                                   "n": 81})
        assert reply["type"] == "error" and "is not a dev case" in reply["message"]
        # Symmetrised and declared so: a case of its own, its snapshot apart.
        from nebula3d.server.volumes import declared_symmetry

        sym = {"label": "m-3m", "ops": "-k,h,l; l,h,k; -h,-k,-l"}
        reply, _, _ = bridge.call({"id": "ctl-6", "type": "dev_case", "case": "dev-control",
                                   "n": 81, "arm": "B", "run": 1, "symmetrise": sym})
        assert reply["payload"] == {"dataset_id": dev_id, "restored": False}, reply
        (raw,) = (tmp_path / "root" / "snapshots").glob("*-n81-m3m/raw/*.nxs")
        label, ops = declared_symmetry(raw)
        assert label == "m-3m" and len(ops) == 48
        reply, _, _ = bridge.call({"id": 22, "type": "no_such_type"})
        assert reply["type"] == "error" and "no message 'no_such_type'" in reply["message"]

        reply, _, _ = bridge.call({"id": "ctl-5", "type": "terminate"})
        assert reply["payload"] is True
        assert bridge.proc.wait(timeout=30) == 0
    finally:
        if bridge.proc.poll() is None:
            bridge.proc.kill()
    assert answered == set(_worker_request_types())


def test_the_bridge_symmetrises_a_volume_and_declares_it_as_the_nexus_viewer_does(tmp_path):
    """``dev_case``'s ``symmetrise``: the volume symmetrised over the group the
    operations generate, a voxel unmeasured wherever an equivalent is, and the
    file declaring the symmetry and every operation of its group."""
    from nebula3d.demo import demo_volume
    from nebula3d.server.volumes import declared_symmetry

    bridge = _bridge_module()
    vol = demo_volume(17)  # counting noise: no symmetry to rounding
    vol.data[2, 3, 4] = np.nan
    group = bridge.symmetrised(vol, "-k,h,l; l,h,k; -h,-k,-l")
    assert group.order == 48
    holes = ~np.isfinite(vol.data)
    assert holes.sum() == 48  # the one unmeasured voxel's orbit (a general position)
    for r, t in group.index_ops[1:]:
        idx = np.indices(vol.data.shape).reshape(3, -1)
        image = tuple((r @ idx) + t[:, None])
        np.testing.assert_allclose(vol.data[image], vol.data.reshape(-1), rtol=1e-12,
                                   equal_nan=True)

    path = tmp_path / "sym.nxs"
    nebula3d.save(vol, path)
    bridge.declare(path, "m-3m", group)
    label, ops = declared_symmetry(path)
    assert label == "m-3m" and len(ops) == 48
    assert {json.dumps(m) for m in ops} == {json.dumps(m.tolist()) for m in group.ops}


def test_the_bridge_check_reads_the_browser_pins(tmp_path):
    bridge = _bridge_module()
    pins, python = bridge.read_pins(_REPO / ".github" / "constraints" / "pyodide-0.27.7.txt")
    assert python == "3.12" and set(pins) == {"numpy", "scipy", "h5py", "matplotlib"}

    here = ".".join(map(str, sys.version_info[:2]))
    same = tmp_path / "same.txt"
    same.write_text(f"# CPython {here}\nnumpy=={np.__version__}\n")
    other = tmp_path / "other.txt"
    other.write_text(f"# CPython {here}\nnumpy==0.0.1\n")

    def check(path):
        proc = subprocess.run([sys.executable, str(_BRIDGE), "check", "--pins", str(path)],
                              capture_output=True, text=True, env=_bridge_env())
        return proc.returncode, json.loads(proc.stdout)

    code, report = check(same)
    assert code == 0 and report["pins"]["differ"] == {}, report
    assert Path(report["nebula3d"]) == _REPO / "src" / "nebula3d" / "__init__.py"
    code, report = check(other)
    assert code == 1
    assert report["pins"]["differ"] == {"numpy": {"pinned": "0.0.1", "installed": np.__version__}}


@pytest.mark.parametrize("action", ["sync", "async", "promote"])
def test_bridge_tuning_refuses_a_reassigned_plain_id(tmp_path, monkeypatch, action):
    import asyncio

    from nebula3d.server import tuning

    webbridge.setup(workdir=str(tmp_path / "work"))
    upload = tmp_path / "upload.nxs"
    nebula3d.save(nebula3d.HKLVolume.from_arrays(
        np.ones((3, 3, 3)), (-1, 1), (-1, 1), (-1, 1)), upload)
    identity = webbridge.load_input("demo 10K.nxs", str(upload))
    start = json.loads(webbridge.tuning_start_json(identity, "punch"))
    cfg = webbridge._require_cfg()
    run = tuning.load_run(cfg, start["run_id"])
    trial = run.trial_dir("punch-1")
    trial.mkdir()
    saved = trial / "synthetic-output.h5"
    saved.write_bytes(b"original trial")
    webbridge.load_input("demo_10K.nxs", str(upload))
    (cfg.raw_dir / "demo 10K.nxs").unlink()
    assert json.loads(webbridge.select_input(identity))
    called = []
    monkeypatch.setattr(webbridge, "run_pipeline", lambda *a, **k: called.append(a[0]))
    with pytest.raises(ValueError, match=f"run {run.id} belongs to 'demo-10K'"):
        if action == "promote":
            webbridge.tuning_promote_json(run.id, "punch-1")
        elif action == "sync":
            webbridge.run("punch", "{}", False, tuning_run=run.id, tuning_trial="punch-1")
        else:
            asyncio.run(webbridge.run_async(
                "punch", "{}", False, tuning_run=run.id, tuning_trial="punch-1"))
    assert not called
    assert saved.read_bytes() == b"original trial"
    assert not list(run.chain.iterdir())
    fresh = json.loads(webbridge.tuning_start_json(identity, "punch"))
    assert tuning.load_run(cfg, fresh["run_id"]).raw_path.name == "demo_10K.nxs"


@pytest.mark.parametrize("reload_first", [False, True])
def test_bridge_remembers_clashing_names_across_workers(tmp_path, reload_first):
    names = ["demo 10K.nxs", "demo_10K.nxs"]
    ids = ["demo-10K-_2304a18301", "demo-10K-_0966bb16de"]
    uploads = []
    for i, value in enumerate((2, 7)):
        upload = tmp_path / f"upload-{i}.nxs"
        nebula3d.save(nebula3d.HKLVolume.from_arrays(
            np.full((3, 3, 3), value, dtype=float), (-1, 1), (-1, 1), (-1, 1)), upload)
        uploads.append(str(upload))
    webbridge.setup(workdir=str(tmp_path / "initial"))
    assert webbridge.load_input(names[0], uploads[0]) == "demo-10K"
    assert webbridge.load_input(names[1], uploads[1]) == ids[1]
    assert [d["id"] for d in json.loads(webbridge.datasets_json())] == ids
    remembered = json.dumps(names)
    for worker, index in enumerate([0, 1] if reload_first else [1, 0]):
        webbridge.setup(workdir=str(tmp_path / f"worker-{worker}"))
        assert json.loads(webbridge.select_input(ids[index], remembered)) is False
        assert json.loads(webbridge.datasets_json()) == []  # reservations are not datasets
        assert json.loads(webbridge.input_name_json(ids[index])) == names[index]
        assert json.loads(webbridge.input_name_json("demo-10K")) is None
        assert webbridge.load_input(names[index], uploads[index], remembered) == ids[index]
        listed = json.loads(webbridge.run("symmetry_average", "{}", False))
        assert [d["id"] for d in listed] == [ids[index]]
        assert listed[0]["raw_name"] == names[index]
        assert json.loads(webbridge.select_input("demo-10K", remembered)) is False
        assert json.loads(webbridge.select_input(ids[index], remembered)) is True
        np.testing.assert_array_equal(nebula3d.load(webbridge._S.input).data, (2, 7)[index])
        assert json.loads(webbridge.dataset_json(ids[index]))["id"] == ids[index]
        volume_id = f"{ids[index]}.raw"
        assert json.loads(webbridge.volume_meta_json(volume_id))["id"] == volume_id
    # Replacing a source under the same name keeps its identity, with the new data.
    assert webbridge.load_input(names[0], uploads[1], remembered) == ids[0]
    assert json.loads(webbridge.select_input(ids[0], remembered))
    np.testing.assert_array_equal(nebula3d.load(webbridge._S.input).data, 7)
    webbridge.setup(workdir=str(tmp_path / "closed"))
    assert webbridge.load_input(names[1], uploads[1], "[]") == "demo-10K"


def test_bridge_demo_keeps_its_id_when_only_it_is_reloaded(tmp_path):
    webbridge.setup(workdir=str(tmp_path / "initial"))
    assert webbridge.make_demo_input(n=9) == "synthetic-rocksalt"
    raw = webbridge._S.input
    webbridge.load_input("synthetic rocksalt.nxs", str(raw))
    identity = next(d["id"] for d in json.loads(webbridge.datasets_json())
                    if d["raw_name"] == "synthetic_rocksalt.nxs")
    names = json.dumps(["synthetic_rocksalt.nxs", "synthetic rocksalt.nxs"])
    webbridge.setup(workdir=str(tmp_path / "restarted"))
    assert json.loads(webbridge.select_input(identity, names)) is False
    assert json.loads(webbridge.input_name_json(identity)) == "synthetic_rocksalt.nxs"
    assert webbridge.make_demo_input(9, names) == identity
    assert [d["id"] for d in json.loads(webbridge.datasets_json())] == [identity]
    assert json.loads(webbridge.select_input(identity, names))
    webbridge.setup(workdir=str(tmp_path / "closed"))
    assert webbridge.make_demo_input(9, "[]") == "synthetic-rocksalt"
