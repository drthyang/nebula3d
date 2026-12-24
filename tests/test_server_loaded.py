"""Load volume… and Use demo in the native console (nebula3d.server.loaded).

The file window is a stand-in: it returns the path a user would have picked.
Everything after it is the real server on synthetic volumes.
"""

import hashlib
import os
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import h5py
import numpy as np
import pytest
from fastapi.testclient import TestClient

import nebula3d
from nebula3d.core import HKLVolume
from nebula3d.io import save_delta_pdf
from nebula3d.pipeline import pipeline_paths, run_pipeline
from nebula3d.server import loaded, picker
from nebula3d.server.app import create_app
from nebula3d.server.config import ServerConfig
from nebula3d.server.datasets import discover_datasets
from nebula3d.server.params import build_params
from nebula3d.server.routers import datasets as routes
from nebula3d.server.schemas import PipelineRunRequest

LOCAL = {"X-Nebula3d-Local": "1"}
UB = 2 * np.pi * np.eye(3) / 4.0


def _vol(seed=0, shape=(7, 9, 11)):
    data = 1.0 + np.random.default_rng(seed).normal(0.0, 0.3, shape)
    return HKLVolume.from_arrays(data, (-3, 3), (-4, 4), (-5, 5), ub_matrix=UB)


def _file(path, seed=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    nebula3d.save(_vol(seed), path)
    return path


def _dpdf(path):
    axis = np.linspace(-10, 10, 6)
    save_delta_pdf(path, np.ones((6, 6, 6)), axis, axis, axis, ub_matrix=UB)


def _state(path):
    st = path.stat()
    return hashlib.sha256(path.read_bytes()).hexdigest(), st.st_mtime_ns, st.st_ino, st.st_size


@pytest.fixture
def root(tmp_path):
    return tmp_path / "data"


@pytest.fixture
def client(root):
    root.mkdir()
    return TestClient(create_app(ServerConfig(data_root=root)), client=("127.0.0.1", 50000))


@pytest.fixture
def pick(client, monkeypatch):
    """Load volume…, with this path picked in the window (None: Cancel)."""
    def go(path):
        monkeypatch.setattr(routes, "_choose_volume", lambda _initial: path)
        return client.post("/api/load/browse", headers=LOCAL)
    return go


# ---------------------------------------------------------------------------
# A loaded volume
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("suffix", [".nxs", ".h5", ".hdf5", ".NXS"])
def test_a_loaded_volume_is_a_dataset_and_its_file_is_left_alone(tmp_path, root, client, pick,
                                                                 suffix):
    source = _file(tmp_path / "elsewhere" / "crystal_45K.nxs")
    source = source.rename(source.with_suffix(suffix))
    before = _state(source)

    got = pick(source)
    assert got.status_code == 200
    assert got.json() == {
        "dataset_id": "crystal-45K", "raw_name": "crystal_45K.nxs",
        "loaded_from": str(source), "processed_dir": str(root / "processed"),
        "renamed_because": None}

    (ds,) = client.get("/api/datasets").json()
    assert ds["id"] == "crystal-45K"
    assert ds["temperature"] == "45K"
    assert ds["loaded_from"] == str(source)
    # A saved session checks its input by these: they are the volume's own.
    assert ds["raw_file"] == {"size": before[3], "mtime": source.stat().st_mtime}
    # The preview reads it.
    meta = client.get("/api/volumes/crystal-45K.raw/meta")
    assert meta.status_code == 200
    assert _state(source) == before


def test_nothing_of_the_volumes_size_is_written(tmp_path, root, pick):
    source = _file(tmp_path / "elsewhere" / "crystal.nxs")
    pick(source)
    (link,) = (root / "raw").iterdir()
    assert link.is_symlink()
    assert link.lstat().st_size < 1000 < source.stat().st_size
    assert os.path.samefile(link, source)


def test_a_run_of_a_loaded_volume_writes_in_the_data_folder_only(tmp_path, root, pick):
    source = _file(tmp_path / "elsewhere" / "crystal.nxs")
    before = _state(source)
    pick(source)
    (ds,) = discover_datasets(ServerConfig(data_root=root))
    params = build_params(PipelineRunRequest(dataset_id=ds.id))
    run_pipeline(ds.raw_path, params, proc_dir=root / "processed", stages=("rings",))
    assert (root / "processed" / "crystal_ringremoved.h5").is_file()
    assert [p.name for p in source.parent.iterdir()] == ["crystal.nxs"]
    assert _state(source) == before


def test_the_same_file_again_is_the_same_dataset(tmp_path, root, client, pick):
    source = _file(tmp_path / "elsewhere" / "crystal.nxs")
    first = pick(source).json()
    assert pick(source).json() == first
    assert len(client.get("/api/datasets").json()) == 1

    # One that is in raw/ already is found there, and gets no link.
    own = _file(root / "raw" / "own.nxs", seed=1)
    assert pick(own).json() == {"dataset_id": "own", "raw_name": "own.nxs",
                                "loaded_from": None, "processed_dir": str(root / "processed"),
                                "renamed_because": None}
    assert sorted(p.name for p in (root / "raw").iterdir()) == ["crystal.nxs", "own.nxs"]


def test_loading_again_returns_the_tagged_id(root, client, pick):
    first = _file(root / "raw" / "demo 10K.nxs")
    second = _file(root / "raw" / "demo_10K.nxs", seed=1)
    for path, identity in ((first, "demo-10K-_2304a18301"),
                           (second, "demo-10K-_0966bb16de")):
        assert pick(path).json()["dataset_id"] == identity
        assert client.get(f"/api/datasets/{identity}").json()["raw_name"] == path.name


@pytest.mark.parametrize("pair", [False, True])
def test_load_keeps_slug_refusals_even_with_unique_ids(tmp_path, root, client, pick, pair):
    _file(root / "raw" / "demo 10K.nxs")
    if pair:
        _file(root / "raw" / "demo_10K.nxs", seed=1)
    cfg = ServerConfig(data_root=root)
    target = root / "raw" / "demo-10K.nxs"
    assert loaded._taken(cfg, target) == "taken"
    assert loaded._holders(cfg, target) == {
        "same_id": ["raw/demo 10K.nxs", "raw/demo_10K.nxs"] if pair else ["raw/demo 10K.nxs"]}
    before = client.get("/api/datasets").json()
    source = _file(tmp_path / "elsewhere" / "demo-10K.nxs", seed=2)
    got = pick(source).json()
    assert got["raw_name"] == "demo-10K_2.nxs"
    assert got["dataset_id"] == "demo-10K-2"
    assert got["renamed_because"] == "taken"
    assert [d for d in client.get("/api/datasets").json()
            if d["id"] != "demo-10K-2"] == before


@pytest.mark.parametrize("pair", [False, True])
def test_demo_keeps_same_id_refusal_words(root, client, pair):
    _file(root / "raw" / "synthetic-rocksalt.nxs")
    names = ["raw/synthetic-rocksalt.nxs"]
    if pair:
        _file(root / "raw" / "synthetic rocksalt.nxs", seed=1)
        names.insert(0, "raw/synthetic rocksalt.nxs")
    before = client.get("/api/datasets").json()
    got = client.post("/api/load/demo", headers=LOCAL)
    assert got.status_code == 422
    assert got.json()["detail"] == (
        "The demo cannot be written as raw/synthetic_rocksalt.nxs: "
        f"it would have the id of another dataset ({', '.join(names)}). To use the demo, "
        f"move or remove {'them' if pair else 'it'}, or choose another data folder.")
    assert client.get("/api/datasets").json() == before


def test_existing_demo_returns_its_listed_id_after_a_clash(root, client, monkeypatch):
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    assert client.post("/api/load/demo", headers=LOCAL).json()["dataset_id"] == "synthetic-rocksalt"
    _file(root / "raw" / "synthetic rocksalt.nxs")
    listed = {d["raw_name"]: d["id"] for d in client.get("/api/datasets").json()}
    identity = client.post("/api/load/demo", headers=LOCAL).json()["dataset_id"]
    assert identity == listed["synthetic_rocksalt.nxs"]
    assert identity != "synthetic-rocksalt"


def test_cancel_changes_nothing(root, client, pick):
    before = client.get("/api/data-root").json()
    got = pick(None)
    assert got.status_code == 200
    assert got.json()["dataset_id"] is None
    assert client.get("/api/data-root").json() == before
    assert list(root.iterdir()) == []


def test_the_window_opens_where_the_last_volume_was(tmp_path, root, client, monkeypatch):
    source = _file(tmp_path / "elsewhere" / "crystal.nxs")
    asked = []
    monkeypatch.setattr(routes, "_choose_volume",
                        lambda initial: asked.append(initial) or source)
    for _ in range(2):
        assert client.post("/api/load/browse", headers=LOCAL).status_code == 200
    assert asked == [root, source.parent]


def test_the_data_folder_may_change_while_the_window_is_open(tmp_path, root, client,
                                                             monkeypatch):
    other = tmp_path / "other data"
    other.mkdir()
    source = _file(tmp_path / "elsewhere" / "crystal.nxs")

    def pick(_initial):
        client.put("/api/data-root", json={"data_root": str(other)})
        return source
    monkeypatch.setattr(routes, "_choose_volume", pick)
    got = client.post("/api/load/browse", headers=LOCAL).json()
    assert got["processed_dir"] == str(other / "processed")
    assert [d["id"] for d in client.get("/api/datasets").json()] == ["crystal"]
    assert list(root.iterdir()) == []


# ---------------------------------------------------------------------------
# Two files of one name, and what the folder has already
# ---------------------------------------------------------------------------
def _outputs(root, stem):
    p = pipeline_paths(root / "raw" / f"{stem}.nxs", proc_dir=root / "processed")
    return {v for k, v in vars(p).items() if k not in ("input", "pdf_input")}


def test_two_files_of_one_name_keep_their_outputs_apart(tmp_path, root, client, pick):
    a = _file(tmp_path / "22K" / "volume.nxs", seed=1)
    b = _file(tmp_path / "45K" / "volume.nxs", seed=2)
    c = _file(tmp_path / "other" / "45K" / "volume.nxs", seed=3)
    got = [pick(p).json() for p in (a, b, c)]
    names = [g["raw_name"] for g in got]
    assert names == ["volume.nxs", "volume_2.nxs", "volume_3.nxs"]
    assert [g["renamed_because"] for g in got] == [None, "taken", "taken"]

    listed = {d["id"]: d["loaded_from"] for d in client.get("/api/datasets").json()}
    assert listed == {"volume": str(a), "volume-2": str(b), "volume-3": str(c)}
    outputs = [_outputs(root, Path(n).stem) for n in names]
    assert not (outputs[0] & outputs[1] or outputs[0] & outputs[2] or outputs[1] & outputs[2])

    # Each is itself, whichever is loaded again.
    assert [pick(p).json()["raw_name"] for p in (c, a, b)] == [names[2], names[0], names[1]]


@pytest.mark.parametrize("have", ["raw", "ringremoved", "symmetrized", "full_delta_pdf",
                                  "short_delta_pdf", "longer_delta_pdf", "same_id"])
def test_a_loaded_volume_takes_over_nothing_the_folder_has(tmp_path, root, client, pick, have):
    """Neither a dataset's outputs nor its place in the list."""
    paths = pipeline_paths(root / "raw" / "crystal_a.nxs", proc_dir=root / "processed")
    (root / "processed").mkdir()
    if have == "raw":
        _file(root / "raw" / "crystal_a.nxs", seed=5)
    elif have == "same_id":  # another name, the same dataset id
        _file(root / "raw" / "crystal a.nxs", seed=5)
    elif have.endswith("delta_pdf"):
        _dpdf({"full_delta_pdf": paths.delta_pdf,
               # by the old scripts' short names (datasets._find_delta_pdf)
               "short_delta_pdf": root / "processed" / "crystal_delta_pdf.h5",
               "longer_delta_pdf": root / "processed" / "crystal_a_b_delta_pdf.h5"}[have])
    else:
        nebula3d.save(_vol(5), getattr(paths, have))
    before = client.get("/api/datasets").json()
    assert len(before) == 1

    source = _file(tmp_path / "elsewhere" / "crystal_a.nxs", seed=6)
    got = pick(source).json()
    # An old short-named ΔPDF would be taken for crystal_a_2 too.
    assert got["raw_name"] == ("loaded_crystal_a.nxs" if have == "short_delta_pdf"
                               else "crystal_a_2.nxs")
    # Why it is not crystal_a, as the page says it.
    assert got["renamed_because"] == {"raw": "taken", "same_id": "taken",
                                      "longer_delta_pdf": "listing"}.get(have, "outputs")
    after = {d["id"]: d for d in client.get("/api/datasets").json()}
    new = after.pop(got["dataset_id"])
    assert [s["name"] for s in new["stages"] if s["exists"]] == ["raw"]
    assert list(after.values()) == before


@pytest.mark.parametrize(("name", "temperature"), [("FeGe_300K.nxs", "300K"),
                                                   ("sample_0.3K.nxs", "0.3K"),
                                                   ("crystal.nxs", None)])
def test_a_renamed_link_keeps_the_files_temperature(tmp_path, client, pick, name, temperature):
    """The folders' names have temperatures of their own: none of them is
    read as the volume's."""
    for folder in ("a", "scan4k", "other/scan4k"):
        assert pick(_file(tmp_path / folder / name)).status_code == 200
    listed = client.get("/api/datasets").json()
    assert len(listed) == 3
    assert [d["temperature"] for d in listed] == [temperature] * 3


def test_an_old_short_named_delta_pdf_takes_no_new_name(tmp_path, root, client, pick, reads):
    """One is taken for every name that begins with its own
    (datasets._find_delta_pdf): numbering the file's name is no use."""
    _file(root / "raw" / "sample.nxs", seed=1)
    (root / "processed").mkdir()
    _dpdf(root / "processed" / "sample_delta_pdf.h5")
    before = client.get("/api/datasets").json()
    got = pick(_file(tmp_path / "sample_run2" / "sample.nxs", seed=2))
    assert got.status_code == 200
    assert got.json()["raw_name"] == "loaded_sample.nxs"
    after = {d["id"]: d for d in client.get("/api/datasets").json()}
    assert [s["name"] for s in after.pop("loaded-sample")["stages"] if s["exists"]] == ["raw"]
    assert list(after.values()) == before


@pytest.mark.parametrize("name", ["結晶", "###"])
def test_a_name_with_nothing_for_an_id_still_loads(tmp_path, client, pick, name):
    got = pick(_file(tmp_path / "elsewhere" / f"{name}.nxs")).json()
    # The folder has no other file of that name: that is not why it is renamed.
    assert got["raw_name"] == f"volume_{name}.nxs"
    assert (got["dataset_id"], got["renamed_because"]) == ("volume", "no_id")
    assert client.get("/api/volumes/volume.raw/meta").status_code == 200


def test_a_numbered_name_after_volume_keeps_its_first_reason(tmp_path, client, pick):
    """What the page says of such a name (web/src/pages/dataSource.ts): "no_id"
    is why volume_ goes before it, and a number after it means volume_<name>,
    the first one tried, was not free."""
    pick(_file(tmp_path / "a" / "温度.nxs"))
    got = pick(_file(tmp_path / "b" / "時間.nxs", seed=1)).json()
    assert (got["raw_name"], got["renamed_because"]) == ("volume_時間_2.nxs", "no_id")


def test_a_volume_moved_after_it_was_loaded(tmp_path, root, client, pick):
    source = _file(tmp_path / "elsewhere" / "crystal.nxs")
    pick(source)
    source.rename(tmp_path / "moved.nxs")
    (ds,) = client.get("/api/datasets").json()  # its outputs stay to be seen
    assert ds["loaded_from"] == str(source)
    assert ds["raw_file"] is None
    ran = client.post("/api/pipeline/run", json={"dataset_id": "crystal"})
    assert ran.status_code == 400
    assert f"{source} is not there any more" in ran.json()["detail"]
    # Loaded from its new place it is a dataset beside the old one's outputs.
    assert pick(tmp_path / "moved.nxs").json()["raw_name"] == "moved.nxs"


# ---------------------------------------------------------------------------
# A load always ends
# ---------------------------------------------------------------------------
@pytest.fixture
def reads(monkeypatch):
    """The folder's datasets as a load reads them, counted, with *then* run
    after each read.  Past 500 reads the load is taken to run for ever: it
    fails rather than hang the suite."""
    real = loaded._ds.discover_datasets
    state = SimpleNamespace(n=0, then=None)

    def discover(cfg, **kwargs):
        state.n += 1
        if state.n > 500:
            raise RuntimeError("the load never ends")
        got = real(cfg, **kwargs)
        if state.then is not None:
            state.then(state.n)
        return got
    monkeypatch.setattr(loaded._ds, "discover_datasets", discover)
    return state


def test_a_load_ends_when_every_name_is_taken(tmp_path, root, client, pick, reads):
    """An old short-named ΔPDF (datasets._find_delta_pdf) is taken for every
    name that begins with its own; here every name tried does."""
    _file(root / "raw" / "sample.nxs", seed=1)
    (root / "processed").mkdir()
    _dpdf(root / "processed" / "sample_delta_pdf.h5")
    _dpdf(root / "processed" / "loaded_delta_pdf.h5")
    before = client.get("/api/datasets").json()
    got = pick(_file(tmp_path / "sample_run2" / "sample.nxs", seed=2))
    assert got.status_code == 422
    assert "No name in" in got.json()["detail"]
    assert "Choose another data folder, or rename the file" in got.json()["detail"]
    assert [p.name for p in (root / "raw").iterdir()] == ["sample.nxs"]
    assert client.get("/api/datasets").json() == before


def test_a_folder_that_changes_during_a_load(tmp_path, root, client, pick, reads):
    """Another volume comes into raw/ just after the load first reads it."""
    other = _file(tmp_path / "other.nxs", seed=3)

    def change(n):
        if n == 1:
            os.symlink(other, root / "raw" / "other.nxs")
    reads.then = change
    got = pick(_file(tmp_path / "elsewhere" / "crystal.nxs"))
    assert got.status_code == 200
    assert got.json()["raw_name"] == "crystal.nxs"
    assert sorted(d["id"] for d in client.get("/api/datasets").json()) == ["crystal", "other"]


def test_two_loads_at_once_both_end(tmp_path, root, reads):
    """Beta is loaded while alpha's load has read the folder and not yet
    linked its volume."""
    root.mkdir()
    cfg = ServerConfig(data_root=root)
    alpha_read, beta_done = threading.Event(), threading.Event()

    def hold_alpha(_n):
        if threading.current_thread().name == "alpha" and not alpha_read.is_set():
            alpha_read.set()
            beta_done.wait(timeout=1.0)
    reads.then = hold_alpha
    got = {}

    def load(name):
        try:
            got[name] = loaded.load_volume(cfg, _paths[name]).raw_path.name
        except Exception as exc:  # noqa: BLE001 - the test reports it
            got[name] = exc
        finally:
            if name == "beta":
                beta_done.set()
    _paths = {"alpha": _file(tmp_path / "x" / "alpha.nxs", seed=1),
              "beta": _file(tmp_path / "y" / "beta.nxs", seed=2)}
    threads = {name: threading.Thread(target=load, args=(name,), name=name, daemon=True)
               for name in ("alpha", "beta")}
    threads["alpha"].start()
    assert alpha_read.wait(timeout=10)
    threads["beta"].start()
    for t in threads.values():
        t.join(timeout=20)
        assert not t.is_alive(), f"{t.name}'s load never ended"
    assert got == {"alpha": "alpha.nxs", "beta": "beta.nxs"}
    assert sorted(d.id for d in discover_datasets(cfg)) == ["alpha", "beta"]


# ---------------------------------------------------------------------------
# What is refused, and how it is said
# ---------------------------------------------------------------------------
def test_a_file_that_is_no_volume_is_refused_and_leaves_nothing(tmp_path, root, pick):
    text = tmp_path / "notes.txt"
    text.write_text("x")
    broken = tmp_path / "broken.nxs"
    broken.write_bytes(b"not HDF5")
    other = tmp_path / "other.h5"
    with h5py.File(other, "w") as f:
        f["x"] = 1
    dpdf = tmp_path / "result.h5"
    _dpdf(dpdf)
    for path, words in ((text, ".nxs, .h5, .hdf5"), (broken, "cannot be read as a volume"),
                        (other, "cannot be read as a volume"), (dpdf, "delta_pdf"),
                        (tmp_path / "gone.nxs", "cannot be read as a volume")):
        got = pick(path)
        assert got.status_code == 422, path
        assert words in got.json()["detail"]
        assert path.name in got.json()["detail"]
    assert list(root.iterdir()) == []


def _legacy(path, data_shape=(4, 5, 6), axes=None):
    """A file in the older NEBULA3D layout (hkl_reader._load_hdf5)."""
    axes = axes or data_shape
    with h5py.File(path, "w") as f:
        entry = f.create_group("entry")
        entry["data"] = np.ones(data_shape)
        for name, n in zip(("h_axis", "k_axis", "l_axis"), axes):
            entry[name] = np.linspace(-1, 1, n)
    return path


def test_a_file_with_an_entry_data_that_is_no_volume_is_refused(tmp_path, root, client, pick):
    """The older layout's entry/data is checked as the Mantid one is: by what
    the file says of itself, before anything is registered."""
    empty = tmp_path / "empty.nxs"
    with h5py.File(empty, "w") as f:
        f.create_group("entry/data")
    image = tmp_path / "detector_image.nxs"  # an ordinary 2D NeXus data file
    with h5py.File(image, "w") as f:
        f["entry/data/data"] = np.ones((8, 8))
        f["entry/data"].attrs["signal"] = "data"
    named = _legacy(tmp_path / "named_axis.h5")  # numbers, with an axis of words
    with h5py.File(named, "a") as f:
        del f["entry/h_axis"]
        f["entry/h_axis"] = np.array([b"a", b"b", b"c", b"d"])
    words_data = _legacy(tmp_path / "words.h5")
    with h5py.File(words_data, "a") as f:
        del f["entry/data"]
        f["entry/data"] = np.full((4, 5, 6), b"x")
    for path, words in ((empty, "entry/data is a group"), (image, "entry/data is a group"),
                        (_legacy(tmp_path / "flat.h5", data_shape=(4, 5)), "2D, not a 3D"),
                        (_legacy(tmp_path / "axes.h5", axes=(4, 5, 7)), "entry/l_axis does not"),
                        (_legacy(tmp_path / "noaxes.h5", axes=(4, 5)), "entry/l_axis is missing"),
                        (named, "entry/h_axis holds no numbers"),
                        (words_data, "entry/data holds no numbers"),
                        (_legacy(tmp_path / "nothing.h5", data_shape=(0, 0, 0)), "no points"),
                        (_legacy(tmp_path / "no_l.h5", data_shape=(4, 5, 0)), "no points")):
        got = pick(path)
        assert got.status_code == 422, path
        assert "cannot be read as a volume" in got.json()["detail"]
        assert words in got.json()["detail"], got.json()["detail"]
        assert path.name in got.json()["detail"]
    assert list(root.iterdir()) == []
    assert client.get("/api/datasets").json() == []

    # A volume in that layout still loads, and its preview reads it: in single
    # or double precision, as counts, and with its σ and mask.
    got = pick(_legacy(tmp_path / "old_layout.h5"))
    assert got.status_code == 200
    assert client.get("/api/volumes/old-layout.raw/meta").status_code == 200
    for name, dtype, axis_dtype in (("single", np.float32, np.float32),
                                    ("double", np.float64, np.float64),
                                    ("counts", np.int32, np.float64)):
        path = _legacy(tmp_path / f"{name}.h5")
        with h5py.File(path, "a") as f:
            for key in ("data", "h_axis", "k_axis", "l_axis"):
                values = f[f"entry/{key}"][()]
                del f[f"entry/{key}"]
                f[f"entry/{key}"] = values.astype(dtype if key == "data" else axis_dtype)
            f["entry/sigma"] = np.ones((4, 5, 6), dtype=dtype)
            f["entry/mask"] = np.ones((4, 5, 6), dtype=bool)
        assert pick(path).status_code == 200, name
        assert client.get(f"/api/volumes/{name}.raw/meta").status_code == 200, name


def test_a_data_folder_that_cannot_be_written_says_so(tmp_path, root, pick):
    (root / "raw").write_text("a file where the folder should be")
    got = pick(_file(tmp_path / "elsewhere" / "crystal.nxs"))
    assert got.status_code == 422
    assert "Choose a data folder that can be written" in got.json()["detail"]


def test_without_symbolic_links_a_hard_link_and_never_a_copy(tmp_path, root, pick, monkeypatch):
    def refuse(*_a, **_k):
        raise OSError(1314, "A required privilege is not held by the client")
    monkeypatch.setattr(loaded.os, "symlink", refuse)
    source = _file(tmp_path / "elsewhere" / "crystal.nxs")
    assert pick(source).status_code == 200
    assert (root / "raw" / "crystal.nxs").stat().st_ino == source.stat().st_ino

    monkeypatch.setattr(loaded.os, "link", refuse)
    got = pick(_file(tmp_path / "elsewhere" / "second.nxs"))
    assert got.status_code == 422
    assert "Could not make a link" in got.json()["detail"]
    assert [p.name for p in (root / "raw").iterdir()] == ["crystal.nxs"]


# ---------------------------------------------------------------------------
# Who may ask, and where no window can open
# ---------------------------------------------------------------------------
def test_the_path_comes_from_the_window_only(tmp_path, root, client, pick):
    source = _file(tmp_path / "elsewhere" / "crystal.nxs")
    pick(None)  # the user cancels, whatever the request holds
    got = client.post(f"/api/load/browse?path={source}", headers=LOCAL,
                      json={"path": str(source), "source": str(source)})
    assert got.json()["dataset_id"] is None
    assert client.get("/api/datasets").json() == []


def test_another_site_cannot_ask(client, monkeypatch):
    # Stand-ins: a request the guard let through fails here, and no window
    # opens on the computer that runs the tests, nor is the demo written.
    def let_through(what):
        return lambda *_a, **_k: pytest.fail(f"another site's request {what}")
    monkeypatch.setattr(routes, "_choose_volume", let_through("opened the file window"))
    monkeypatch.setattr(routes, "_choose_directory", let_through("opened the folder window"))
    monkeypatch.setattr(picker.subprocess, "run", let_through("ran a window's command"))
    monkeypatch.setattr(loaded, "load_demo", let_through("wrote the demo"))
    for url in ("/api/load/browse", "/api/load/demo", "/api/data-root/browse"):
        assert client.post(url).status_code == 403
        preflight = client.options(url, headers={
            "Origin": "https://example.invalid", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-nebula3d-local"})
        assert "access-control-allow-origin" not in preflight.headers


@pytest.mark.parametrize(("host", "opens"), [
    ("127.0.0.1", True), ("::1", True), ("::ffff:127.0.0.1", True),
    ("192.0.2.7", False), ("not-an-address", False)])
def test_no_window_for_a_page_open_on_another_computer(root, monkeypatch, host, opens):
    root.mkdir()
    asked = []
    monkeypatch.setattr(routes, "_choose_volume", lambda initial: asked.append(initial))
    app = create_app(ServerConfig(data_root=root))
    got = TestClient(app, client=(host, 1)).post("/api/load/browse", headers=LOCAL)
    assert got.status_code == (200 if opens else 501)
    assert asked == ([root] if opens else [])
    if not opens:
        assert "not on this one" in got.json()["detail"]
        assert "raw/" in got.json()["detail"]


@pytest.mark.parametrize(("host", "writes"), [
    ("127.0.0.1", True), ("::1", True), ("192.0.2.7", False), ("not-an-address", False)])
def test_no_demo_for_a_page_open_on_another_computer(root, monkeypatch, host, writes):
    """A server started for the network (--host 0.0.0.0) takes no 45 MB from it."""
    root.mkdir()
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    app = create_app(ServerConfig(data_root=root))
    got = TestClient(app, client=(host, 1)).post("/api/load/demo", headers=LOCAL)
    assert got.status_code == (200 if writes else 403)
    assert (root / "raw" / "synthetic_rocksalt.nxs").is_file() == writes
    if not writes:
        assert "only a page open on that computer" in got.json()["detail"]
        assert list(root.iterdir()) == []


@pytest.mark.parametrize(("system", "env", "words"), [
    ("Linux", {}, "without a desktop"), ("Darwin", {"SSH_CONNECTION": "x"}, "over SSH")])
def test_a_server_without_a_desktop_says_so(root, client, monkeypatch, system, env, words):
    monkeypatch.setattr(picker.platform, "system", lambda: system)
    monkeypatch.setattr(picker.subprocess, "run", lambda *a, **k: pytest.fail("a window opened"))
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "SSH_CONNECTION"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    for url in ("/api/load/browse", "/api/data-root/browse"):
        got = client.post(url, headers=LOCAL)
        assert got.status_code == 501
        assert words in got.json()["detail"]
    assert client.get("/api/data-root").json()["data_root"] == str(root)


# ---------------------------------------------------------------------------
# The window itself (the commands; none is run)
# ---------------------------------------------------------------------------
@pytest.fixture
def ran(monkeypatch):
    """The commands run, each answered as the test sets it."""
    calls, answer = [], {"returncode": 0, "stdout": "", "stderr": ""}

    def run(args, **_kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, **answer)
    monkeypatch.setattr(picker.subprocess, "run", run)
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")
    return calls, answer


def test_the_macos_window(tmp_path, ran, monkeypatch):
    calls, answer = ran
    monkeypatch.setattr(picker.platform, "system", lambda: "Darwin")
    odd = tmp_path / 'a "b" \\c '
    odd.mkdir()
    answer["stdout"] = f"{odd}/crystal.nxs\n"
    assert picker.choose_file(odd / "not made yet", 'Say "a"', (".nxs",)) == odd / "crystal.nxs"
    script = calls[0][2]
    assert calls[0][:2] == ["osascript", "-e"]
    assert "choose file with prompt" in script
    assert '"Say \\"a\\""' in script
    # It opens in the nearest folder that exists: one that does not is an error.
    assert 'a \\"b\\" \\\\c "' in script.splitlines()[0]

    answer["stdout"] = "\n"  # Cancel
    assert picker.choose_directory(tmp_path, "x") is None
    assert "choose folder with prompt" in calls[1][2]

    answer.update(returncode=1, stderr="execution error: No user interaction allowed. (-1713)")
    with pytest.raises(picker.NoWindow, match="No user interaction allowed"):
        picker.choose_file(tmp_path, "x", (".nxs",))


def test_the_linux_window(tmp_path, ran, monkeypatch):
    calls, answer = ran
    monkeypatch.setattr(picker.platform, "system", lambda: "Linux")
    monkeypatch.setattr(picker.shutil, "which", lambda _name: "/usr/bin/zenity")
    answer["stdout"] = f"{tmp_path}/crystal.h5\n"
    assert picker.choose_file(tmp_path, "x", loaded.SUFFIXES) == tmp_path / "crystal.h5"
    assert "--file-filter=Volumes | *.nxs *.h5 *.hdf5" in calls[0]
    assert "--directory" not in calls[0]
    answer["returncode"] = 1  # Cancel
    assert picker.choose_directory(tmp_path, "x") is None
    assert "--directory" in calls[1]


# ---------------------------------------------------------------------------
# The demo, and a folder with its volumes in the wrong place
# ---------------------------------------------------------------------------
def test_the_demo_is_written_once_and_named_as_simulated(root, client, monkeypatch):
    monkeypatch.setattr(loaded, "DEMO_N", 17)
    got = client.post("/api/load/demo", headers=LOCAL)
    assert got.json() == {"dataset_id": "synthetic-rocksalt", "raw_name": "synthetic_rocksalt.nxs",
                          "loaded_from": None, "processed_dir": str(root / "processed"),
                          "renamed_because": None}
    dest = root / "raw" / "synthetic_rocksalt.nxs"
    assert nebula3d.load(dest).data.shape == (17, 17, 17)
    before = _state(dest)
    assert client.post("/api/load/demo", headers=LOCAL).json() == got.json()
    assert _state(dest) == before  # written again, its outputs would be stale
    assert [p.name for p in (root / "raw").iterdir()] == [dest.name]


@pytest.mark.parametrize("how", ["loaded", "copied"])
def test_use_demo_gives_the_demo_only(tmp_path, root, client, pick, monkeypatch, how):
    """A measured volume under the demo's name is never passed off as the demo,
    whether Load volume… linked it or it was put in raw/ by hand."""
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    measured = _file(tmp_path / "beamtime" / "synthetic_rocksalt.nxs", seed=4)
    there = root / "raw" / "synthetic_rocksalt.nxs"
    if how == "loaded":
        assert pick(measured).json()["raw_name"] == there.name
    else:
        there.parent.mkdir()
        there.write_bytes(measured.read_bytes())
    listed = client.get("/api/datasets").json()
    before = _state(measured), _state(there)

    got = client.post("/api/load/demo", headers=LOCAL)
    assert got.status_code == 422
    assert "is not the demo volume" in got.json()["detail"]
    assert (str(measured) in got.json()["detail"]) == (how == "loaded")
    assert client.get("/api/datasets").json() == listed
    assert (_state(measured), _state(there)) == before
    assert [p.name for p in there.parent.iterdir()] == [there.name]


@pytest.mark.parametrize("held", ["outputs", "short_named"])
def test_use_demo_takes_no_results_it_did_not_make(tmp_path, root, client, monkeypatch, held):
    """Outputs under the demo's name with no demo in raw/ (here an earlier
    run's, and a ΔPDF made from another volume), or an older short-named ΔPDF
    whose name begins the demo's and no other dataset's
    (datasets._find_delta_pdf): the demo would be listed with them, so it is
    refused, naming them, as Load volume… refuses such a name."""
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    proc = root / "processed"
    if held == "outputs":
        paths = pipeline_paths(root / "raw" / loaded.DEMO_FILE, proc_dir=proc)
        _file(paths.ringremoved, seed=5)
        _dpdf(paths.delta_pdf)
        names = sorted(f"processed/{p.name}" for p in (paths.delta_pdf, paths.ringremoved))
    else:
        proc.mkdir()
        _dpdf(proc / "synthetic_delta_pdf.h5")
        names = ["processed/synthetic_delta_pdf.h5"]
    listed = client.get("/api/datasets").json()
    raw_before = sorted(p.name for p in (root / "raw").glob("*")) if (root / "raw").is_dir() else []

    got = client.post("/api/load/demo", headers=LOCAL)
    assert got.status_code == 422
    detail = got.json()["detail"]
    assert "The demo cannot be written as raw/synthetic_rocksalt.nxs" in detail
    assert f"listed with outputs it did not make ({', '.join(names)})" in detail, detail
    assert client.get("/api/datasets").json() == listed
    raw_after = sorted(p.name for p in (root / "raw").glob("*")) if (root / "raw").is_dir() else []
    assert raw_after == raw_before


def test_use_demo_beside_a_dataset_with_its_own_short_named_delta_pdf(root, client, monkeypatch):
    """``synthetic`` has its ΔPDF under the old short name, which begins the
    demo's name too: the ΔPDF stays that dataset's, and the demo is taken
    with nothing but its volume."""
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    _file(root / "raw" / "synthetic.nxs", seed=6)
    (root / "processed").mkdir()
    _dpdf(root / "processed" / "synthetic_delta_pdf.h5")
    listed = client.get("/api/datasets").json()
    assert [s["name"] for s in listed[0]["stages"] if s["exists"]] == ["raw", "delta_pdf"]

    got = client.post("/api/load/demo", headers=LOCAL)
    assert got.status_code == 200, got.json()
    after = {d["id"]: d for d in client.get("/api/datasets").json()}
    demo = after.pop(got.json()["dataset_id"])
    assert [s["name"] for s in demo["stages"] if s["exists"]] == ["raw"]
    assert list(after.values()) == listed


def test_use_demo_leaves_a_short_named_delta_pdf_with_its_one_dataset(root, client, monkeypatch):
    """``synthetic_a`` is the one dataset the short name begins, so the ΔPDF
    is its own; with the demo there it would begin two names and be listed
    with neither.  The demo is refused, naming the files."""
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    _file(root / "raw" / "synthetic_a.nxs", seed=6)
    (root / "processed").mkdir()
    _dpdf(root / "processed" / "synthetic_delta_pdf.h5")
    listed = client.get("/api/datasets").json()
    assert [s["name"] for s in listed[0]["stages"] if s["exists"]] == ["raw", "delta_pdf"]

    got = client.post("/api/load/demo", headers=LOCAL)
    assert got.status_code == 422
    assert ("it would change what another dataset is listed with "
            "(processed/synthetic_delta_pdf.h5, raw/synthetic_a.nxs)") in got.json()["detail"]
    assert client.get("/api/datasets").json() == listed
    assert [p.name for p in (root / "raw").iterdir()] == ["synthetic_a.nxs"]


@pytest.mark.parametrize("held, words, names", [
    ("hidden", "it would hide another dataset from the list",
     ["processed/synthetic_rocksalt_extra_delta_pdf.h5"]),
    ("same_id", "it would have the id of another dataset", ["raw/synthetic-rocksalt.nxs"]),
])
def test_use_demo_says_how_it_would_change_another_dataset(root, client, monkeypatch, held,
                                                           words, names):
    """The refusal says what the demo would do with each file it names: a
    ΔPDF whose name extends the demo's is its own dataset, which the demo
    would hide (and not be listed with); a volume whose id is the demo's
    would share it."""
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    if held == "hidden":
        (root / "processed").mkdir()
        _dpdf(root / "processed" / "synthetic_rocksalt_extra_delta_pdf.h5")
    else:
        _file(root / "raw" / "synthetic-rocksalt.nxs", seed=8)
    listed = client.get("/api/datasets").json()

    got = client.post("/api/load/demo", headers=LOCAL)
    assert got.status_code == 422
    detail = got.json()["detail"]
    assert f"{words} ({', '.join(names)})" in detail, detail
    assert "listed with" not in detail, detail
    assert client.get("/api/datasets").json() == listed


@pytest.mark.parametrize("held", ["outputs", "short_named"])
def test_use_demo_takes_no_results_put_there_while_it_is_written(root, client, monkeypatch,
                                                                 held):
    """Outputs that appear under the demo's name while the demo is written
    (another server's run, another program) are refused as those found
    before it: the demo is not published, and nothing of it is left."""
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    proc = root / "processed"
    real_mark = loaded._mark_demo

    def mark_then_output(part):
        real_mark(part)
        if held == "outputs":
            _file(pipeline_paths(root / "raw" / loaded.DEMO_FILE, proc_dir=proc).ringremoved,
                  seed=5)
        else:
            proc.mkdir(exist_ok=True)
            _dpdf(proc / "synthetic_delta_pdf.h5")
    monkeypatch.setattr(loaded, "_mark_demo", mark_then_output)

    got = client.post("/api/load/demo", headers=LOCAL)
    assert got.status_code == 422
    assert "The demo cannot be written as raw/synthetic_rocksalt.nxs" in got.json()["detail"]
    assert list((root / "raw").iterdir()) == []  # neither the demo nor its .part


@pytest.mark.parametrize("placed", ["measured", "demo"])
def test_a_file_put_at_the_demos_name_while_it_is_written_is_kept(root, client, monkeypatch,
                                                                   placed):
    """Another program puts a file at raw/synthetic_rocksalt.nxs after Use demo
    found the name free and before the demo has its name: that file is never
    replaced. It is taken only when it is the demo itself (another server's)."""
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    dest = root / "raw" / loaded.DEMO_FILE
    real_mark = loaded._mark_demo
    put = {}

    def mark_then_place(part):
        real_mark(part)
        if placed == "measured":
            _file(dest, seed=7)
        else:
            dest.write_bytes(part.read_bytes())
        put["state"] = _state(dest)
    monkeypatch.setattr(loaded, "_mark_demo", mark_then_place)

    got = client.post("/api/load/demo", headers=LOCAL)
    if placed == "measured":
        assert got.status_code == 422
        assert "is not the demo volume" in got.json()["detail"]
    else:
        assert got.status_code == 200
        assert got.json()["raw_name"] == dest.name
    assert _state(dest) == put["state"]  # the file put there, as it was put
    assert [p.name for p in dest.parent.iterdir()] == [dest.name]  # no .part left


def test_without_hard_links_the_demo_is_still_written(root, client, monkeypatch):
    """A file system with no hard links (FAT, exFAT, some network shares): the
    demo is still written, under its name, and is the demo."""
    import errno

    def no_link(*_args, **_kwargs):
        raise OSError(errno.EPERM, "Operation not permitted")
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    monkeypatch.setattr(loaded.os, "link", no_link)
    got = client.post("/api/load/demo", headers=LOCAL)
    assert got.status_code == 200
    dest = root / "raw" / loaded.DEMO_FILE
    assert loaded._is_demo(dest)
    assert [p.name for p in dest.parent.iterdir()] == [dest.name]


@pytest.mark.parametrize("placed", ["measured", "demo"])
def test_without_hard_links_a_file_put_at_the_demos_name_is_kept(root, client, monkeypatch,
                                                                  placed):
    """As above, on a file system with no hard links (an exFAT or FAT drive):
    the demo's name is still never taken from a file put there meanwhile."""
    import errno

    def no_link(*_args, **_kwargs):
        raise OSError(errno.EPERM, "Operation not permitted")
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    monkeypatch.setattr(loaded.os, "link", no_link)
    dest = root / "raw" / loaded.DEMO_FILE
    real_mark = loaded._mark_demo
    put = {}

    def mark_then_place(part):
        real_mark(part)
        if placed == "measured":
            _file(dest, seed=7)
        else:
            dest.write_bytes(part.read_bytes())
        put["state"] = _state(dest)
    monkeypatch.setattr(loaded, "_mark_demo", mark_then_place)

    got = client.post("/api/load/demo", headers=LOCAL)
    if placed == "measured":
        assert got.status_code == 422
        assert "is not the demo volume" in got.json()["detail"]
    else:
        assert got.status_code == 200
    assert _state(dest) == put["state"]
    assert [p.name for p in dest.parent.iterdir()] == [dest.name]


def test_without_hard_links_a_demo_that_cannot_be_copied_leaves_nothing(root, client,
                                                                        monkeypatch):
    """The copy that stands in for the hard link breaks off (a full disk):
    neither the half-written demo nor the file being written is left."""
    import errno
    import shutil

    def no_link(*_args, **_kwargs):
        raise OSError(errno.EXDEV, "Cross-device link")

    def full(src, dst, *_a, **_k):
        dst.write(src.read(100))
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    monkeypatch.setattr(loaded.os, "link", no_link)
    monkeypatch.setattr(shutil, "copyfileobj", full)
    got = client.post("/api/load/demo", headers=LOCAL)
    assert got.status_code == 422
    assert "No space left on device" in got.json()["detail"]
    assert list((root / "raw").iterdir()) == []


def test_a_demo_that_cannot_be_written_leaves_nothing(root, client, monkeypatch):
    from nebula3d.io import mantid_nxs

    def full(_vol, path):
        path.write_bytes(b"half")
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(loaded, "DEMO_N", 9)
    monkeypatch.setattr(mantid_nxs, "save_mantid_nxs", full)
    got = client.post("/api/load/demo", headers=LOCAL)
    assert got.status_code == 422
    assert "No space left on device" in got.json()["detail"]
    assert list((root / "raw").iterdir()) == []


def test_a_folder_with_its_volumes_in_the_wrong_place(root, client):
    def loose():
        return client.get("/api/data-root").json()["loose_volumes"]
    assert loose() == 0
    for name in ("a.nxs", "b.h5", "c.HDF5", "notes.txt", "a_ringremoved.h5",
                 "a_ringremoved_braggpunched_backfilled_flattened_delta_pdf.h5"):
        (root / name).write_bytes(b"")
    (root / "folder.nxs").mkdir()
    assert loose() == 3
    # Once raw/ holds one, the folder is as it should be.
    _file(root / "raw" / "d.nxs")
    assert loose() == 0
