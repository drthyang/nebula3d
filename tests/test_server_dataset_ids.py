"""Dataset identity uses synthetic names and volumes, independent of listing order."""

import re
from types import SimpleNamespace

import numpy as np
import pytest

import nebula3d
from nebula3d.core import HKLVolume
from nebula3d.server import datasets, tuning
from nebula3d.server.config import ServerConfig


@pytest.fixture
def cfg(tmp_path):
    config = ServerConfig(data_root=tmp_path)
    config.raw_dir.mkdir()
    config.processed_dir.mkdir()
    return config


def _raw(cfg, stem, value=1):
    path = cfg.raw_dir / f"{stem}.nxs"
    vol = HKLVolume.from_arrays(np.full((3, 3, 3), value, dtype=float),
                                (-1, 1), (-1, 1), (-1, 1))
    nebula3d.save(vol, path)
    return path


def _ids(cfg):
    return {d.stem: d.id for d in datasets.discover_datasets(cfg) if d.artifacts is None}


def test_clashing_raw_ids_open_and_run_their_own_file(cfg, monkeypatch):
    from fastapi.testclient import TestClient

    from nebula3d.server.app import create_app

    paths = [_raw(cfg, "demo 10K", 2), _raw(cfg, "demo_10K", 7)]
    before = {p: p.read_bytes() for p in paths}
    app = create_app(cfg)
    started = []

    def start(raw, *args, **kwargs):
        started.append(raw)
        return SimpleNamespace(snapshot=lambda: {
            "id": "synthetic-job", "input": str(raw), "status": "done", "n_events": 0})

    monkeypatch.setattr(app.state.jobs, "start", start)
    client = TestClient(app)
    listed = client.get("/api/datasets").json()
    assert [d["stem"] for d in listed] == ["demo 10K", "demo_10K"]
    assert [d["temperature"] for d in listed] == ["10K", "10K"]
    assert len({d["id"] for d in listed}) == 2
    assert all(d["id"] != "demo-10K" for d in listed)
    for item, path, value in zip(listed, paths, [2, 7]):
        identity = item["id"]
        assert datasets.find_dataset(cfg, identity).raw_path == path
        assert datasets.resolve_volume(cfg, f"{identity}.raw").path == path
        np.testing.assert_array_equal(nebula3d.load(path).data, value)
        assert client.get(f"/api/volumes/{identity}.raw/meta").status_code == 200
        assert client.get(f"/api/datasets/{identity}").status_code == 200
        assert client.post("/api/pipeline/stale", json={"dataset_id": identity}).status_code == 200
        assert client.post("/api/pipeline/run", json={"dataset_id": identity}).status_code == 200
    assert started == paths
    assert datasets.find_dataset(cfg, "demo-10K") is None
    assert datasets.resolve_volume(cfg, "demo-10K.raw") is None
    assert client.get("/api/volumes/demo-10K.raw/meta").status_code == 404
    for endpoint in ("stale", "run"):
        assert client.post(f"/api/pipeline/{endpoint}",
                           json={"dataset_id": "demo-10K"}).status_code == 404
    assert started == paths
    assert {p: p.read_bytes() for p in paths} == before


def test_ids_are_stem_only_and_unshared_ids_are_unchanged(cfg):
    first = _raw(cfg, "demo 10K")
    _raw(cfg, "MiXeD..20K__name")
    assert _ids(cfg) == {"demo 10K": "demo-10K", "MiXeD..20K__name": "MiXeD-20K-name"}
    second = _raw(cfg, "demo_10K")
    expected = {"demo 10K": "demo-10K-_2304a18301", "demo_10K": "demo-10K-_0966bb16de",
                "MiXeD..20K__name": "MiXeD-20K-name"}
    assert _ids(cfg) == expected
    _raw(cfg, "unrelated")
    assert _ids(cfg) == {**expected, "unrelated": "unrelated"}
    second.unlink()
    _raw(cfg, "demo--10K")
    assert _ids(cfg)[first.stem] == "demo-10K-_2304a18301"


def test_ids_include_processed_only_stems_and_cannot_equal_plain_slugs(cfg):
    for stem in ("demo 10K", "demo_10K", "demo--10K", "demo-10K-2304a18301",
                 "demo-10K-_2304a18301", "!!!", "???"):
        (cfg.raw_dir / f"{stem}.nxs").touch()
    for stem in ("only processed", "only_processed"):
        (cfg.processed_dir / f"{stem}_ringremoved.h5").touch()
    identities = _ids(cfg)
    assert len(identities) == len(set(identities.values())) == 9
    assert identities["demo 10K"] == "demo-10K-_2304a18301"
    assert all(re.fullmatch(r"[A-Za-z0-9_-]+", value) for value in identities.values())
    assert identities["!!!"].startswith("_")
    assert identities["???"].startswith("_")
    assert all("_" in identities[stem] for stem in ("only processed", "only_processed"))
    assert datasets.find_dataset(cfg, "only-processed") is None
    assert datasets.find_dataset(cfg, "") is None


def test_one_empty_slug_has_a_usable_id(cfg):
    _raw(cfg, "!!!")
    identity = _ids(cfg)["!!!"]
    assert re.fullmatch(r"_[0-9a-f]{10}", identity)
    assert datasets.resolve_volume(cfg, f"{identity}.raw") is not None


def test_short_hash_collision_uses_full_digests(cfg, monkeypatch):
    import hashlib

    # Deliberately collide the prefix only; the expected digests are test constants.
    digests = {b"demo 10K": "a" * 10 + "1" * 54, b"demo_10K": "a" * 10 + "2" * 54}
    monkeypatch.setattr(hashlib, "sha256", lambda value: SimpleNamespace(
        hexdigest=lambda: digests[value]))
    for stem in ("demo 10K", "demo_10K"):
        (cfg.raw_dir / f"{stem}.nxs").touch()
    assert _ids(cfg) == {"demo 10K": "demo-10K-_" + "a" * 10 + "1" * 54,
                         "demo_10K": "demo-10K-_" + "a" * 10 + "2" * 54}


@pytest.mark.parametrize("remove", ["owner", "other"])
def test_tuning_run_never_moves_to_another_raw_file(cfg, remove):
    owner = _raw(cfg, "demo 10K")
    run = tuning.new_run(cfg, "demo-10K", owner, "punch")
    (run.chain / "chosen.h5").touch()
    view = tuning.view_id("demo-10K", run.id)
    assert datasets.find_dataset(cfg, view).raw_path == owner
    other = _raw(cfg, "demo_10K")
    assert all(d.artifacts is None for d in datasets.discover_datasets(cfg))
    assert datasets.find_dataset(cfg, view) is None
    assert datasets.find_dataset(cfg, tuning.view_id("demo-10K", run.id, "punch-1")) is None
    (owner if remove == "owner" else other).unlink()
    if remove == "owner":
        assert all(d.artifacts is None for d in datasets.discover_datasets(cfg))
        assert datasets.find_dataset(cfg, view) is None
        assert datasets.find_dataset(cfg, tuning.view_id("demo-10K", run.id, "punch-1")) is None
    else:
        assert datasets.find_dataset(cfg, view).raw_path == owner


def test_tagged_tuning_views_resolve_their_own_file(cfg):
    owner = _raw(cfg, "demo 10K")
    other = _raw(cfg, "demo_10K")
    run = tuning.new_run(cfg, "demo-10K-_2304a18301", owner, "punch")
    (run.chain / "chosen.h5").touch()
    for trial in (None, "punch-1"):
        view = tuning.view_id("demo-10K-_2304a18301", run.id, trial)
        assert datasets.find_dataset(cfg, view).raw_path == owner
        assert datasets.resolve_volume(cfg, f"{view}.raw").path == owner
    owner.unlink()
    assert datasets.find_dataset(cfg, view) is None
    assert datasets.find_dataset(cfg, "demo-10K").raw_path == other


def test_old_tuning_run_does_not_attach_when_only_the_other_stem_remains(cfg):
    owner = _raw(cfg, "demo 10K")
    run = tuning.new_run(cfg, "demo-10K", owner, "punch")
    (run.chain / "chosen.h5").touch()
    _raw(cfg, "demo_10K")
    owner.unlink()
    assert all(d.artifacts is None for d in datasets.discover_datasets(cfg))
    for trial in (None, "punch-1"):
        view = tuning.view_id("demo-10K", run.id, trial)
        assert datasets.find_dataset(cfg, view) is None
        assert datasets.resolve_volume(cfg, f"{view}.raw") is None


@pytest.mark.parametrize("endpoint", ["volume", "stale", "run"])
def test_shared_id_is_404(cfg, endpoint, monkeypatch):
    from fastapi.testclient import TestClient

    from nebula3d.server.app import create_app

    _raw(cfg, "demo 10K")
    _raw(cfg, "demo_10K")
    app = create_app(cfg)
    monkeypatch.setattr(app.state.jobs, "start", lambda *a, **k: SimpleNamespace(
        snapshot=lambda: {"id": "synthetic-job", "input": "unused", "status": "done",
                          "n_events": 0}))
    client = TestClient(app)
    response = (client.get("/api/volumes/demo-10K.raw/meta") if endpoint == "volume"
                else client.post(f"/api/pipeline/{endpoint}", json={"dataset_id": "demo-10K"}))
    assert response.status_code == 404


@pytest.mark.parametrize("action", ["trial", "promote"])
def test_tuning_rejects_a_reassigned_plain_id(cfg, monkeypatch, action):
    from fastapi.testclient import TestClient

    from nebula3d.server.app import create_app

    owner = _raw(cfg, "demo 10K")
    app = create_app(cfg)
    client = TestClient(app)
    start = client.post("/api/tuning/runs", json={
        "dataset_id": "demo-10K", "first_stage": "punch"}).json()
    run = tuning.load_run(cfg, start["run_id"])
    trial = run.trial_dir("punch-1")
    trial.mkdir()
    saved = trial / "synthetic-output.h5"
    saved.write_bytes(b"original trial")
    _raw(cfg, "demo_10K", 7)
    owner.unlink()
    started = []
    monkeypatch.setattr(app.state.jobs, "start", lambda raw, *a, **k: (
        started.append(raw) or SimpleNamespace(snapshot=lambda: {
            "id": "synthetic-job", "input": str(raw), "status": "done", "n_events": 0})))
    if action == "trial":
        response = client.post("/api/pipeline/run", json={
            "dataset_id": "demo-10K", "stages": ["punch"],
            "tuning": {"run_id": run.id, "trial": "punch-1"}})
    else:
        response = client.post(f"/api/tuning/runs/{run.id}/promote", json={"trial": "punch-1"})
    assert response.status_code == 400
    assert response.json()["detail"] == f"run {run.id} belongs to 'demo-10K'"
    assert not started
    assert saved.read_bytes() == b"original trial"
    assert not list(run.chain.iterdir())
    # Starting a new run records the current file; it has no old ownership to inherit.
    fresh = client.post("/api/tuning/runs", json={
        "dataset_id": "demo-10K", "first_stage": "punch"}).json()
    assert tuning.load_run(cfg, fresh["run_id"]).raw_path.name == "demo_10K.nxs"
