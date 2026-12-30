"""Tests for the FastAPI backend (datasets + slice endpoints).

Uses a synthetic data root so it is fast and independent of the real volumes.
The key correctness check is that the binary slice endpoint returns exactly what
``extract_slice`` produces directly.
"""

import dataclasses
import json
import struct

import h5py
import numpy as np
import pytest
from fastapi.testclient import TestClient

import nebula3d
from nebula3d.core import HKLVolume
from nebula3d.io import save_delta_pdf
from nebula3d.pipeline import pipeline_paths
from nebula3d.server import deltapdf as dpdf_mod
from nebula3d.server import volumes as vol_mod
from nebula3d.server.app import create_app
from nebula3d.server.config import ServerConfig
from nebula3d.server.datasets import _detect_temp, discover_datasets
from nebula3d.server.routers import datasets as datasets_router
from nebula3d.utils import ub_from_lattice
from nebula3d.visualization import extract_slice

UB = 2 * np.pi * np.eye(3) / 4.0
STEM = "sample_300K_test_cc_sub_bkg"
SLUG = "sample-300K-test-cc-sub-bkg"


def _vol(shape=(7, 9, 11), seed=0):
    rng = np.random.default_rng(seed)
    data = 1.0 + rng.normal(0.0, 0.3, shape)
    return HKLVolume.from_arrays(data, (-3, 3), (-4, 4), (-5, 5), ub_matrix=UB)


@pytest.fixture
def env(tmp_path):
    (tmp_path / "raw").mkdir()
    (tmp_path / "processed").mkdir()
    vol = _vol()
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs",
                           proc_dir=tmp_path / "processed")
    nebula3d.save(vol, paths.ringremoved)
    nebula3d.save(vol, paths.backfilled)
    vol_mod.clear_cache()
    app = create_app(ServerConfig(data_root=tmp_path))
    return TestClient(app), vol


def _parse_envelope(body: bytes):
    (hlen,) = struct.unpack("<I", body[:4])
    header = json.loads(body[4:4 + hlen].decode("utf-8"))
    data = np.frombuffer(body[4 + hlen:], dtype="<f4").reshape(
        header["ny"], header["nx"])
    return header, data


def test_health(env):
    client, _ = env
    assert client.get("/api/health").json() == {"status": "ok"}


@pytest.mark.parametrize(("name", "temperature"), [
    ("sample_0.3K", "0.3K"),
    ("sample_1.5K", "1.5K"),
    ("x_0.05K", "0.05K"),
    ("T=2.5 K", "2.5K"),
    ("sample_300K", "300K"),
    ("sample_10mK", None),
    ("scan.300K", "300K"),
    ("sample_300.K", None),
    ("sample_without_temperature", None),
    ("sample_00.30k", "00.30K"),
    ("sample_00300 k", "00300K"),
    ("sample_20K_0.3K", "20K"),
    ("sample_0.3K_20K", "0.3K"),
    ("sample_0p3K", "3K"),
    ("sample300Kelvin", "300K"),
])
def test_detect_temp_keeps_the_number_as_written(name, temperature):
    assert _detect_temp(name) == temperature


def test_list_datasets_keeps_decimal_temperature(tmp_path):
    raw = tmp_path / "raw" / "sample_0.3K.nxs"
    raw.parent.mkdir()
    nebula3d.save(_vol(), raw)
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))

    response = client.get("/api/datasets")
    assert response.status_code == 200
    data = response.json()
    assert len(data) == 1
    assert data[0]["raw_name"] == raw.name
    assert data[0]["temperature"] == "0.3K"


def test_list_datasets_reflects_disk(env):
    client, _ = env
    data = client.get("/api/datasets").json()
    assert len(data) == 1
    ds = data[0]
    assert ds["id"] == SLUG
    assert ds["temperature"] == "300K"
    status = {s["name"]: s["exists"] for s in ds["stages"]}
    assert status["ringremoved"] is True
    assert status["backfilled"] is True
    assert status["raw"] is False          # no .nxs synthesised
    assert status["braggpunched"] is False
    assert status["flattened"] is False
    assert status["delta_pdf"] is False
    # volume ids are addressable
    vid = {s["name"]: s["volume_id"] for s in ds["stages"]}
    assert vid["ringremoved"] == f"{SLUG}.ringremoved"


def test_list_datasets_dates_each_output(env, tmp_path):
    # When each output was written, so the console can tell an output older
    # than one upstream of it (made before that stage last ran); none when it
    # does not exist.
    import os

    client, _ = env
    ds = client.get("/api/datasets").json()[0]
    mtime = {s["name"]: s["mtime"] for s in ds["stages"]}
    assert mtime["braggpunched"] is None and mtime["raw"] is None
    ring = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs",
                          proc_dir=tmp_path / "processed").ringremoved
    assert mtime["ringremoved"] == os.stat(ring).st_mtime
    assert isinstance(mtime["backfilled"], float)


def test_list_datasets_says_what_the_delta_pdf_was_made_from(env, tmp_path):
    # The ΔPDF's file records its input; the listing names that output, so
    # the console follows the flatten link only when the ΔPDF was made from
    # the flattened volume. The other stages carry none.
    import os

    import h5py

    client, _ = env
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs",
                           proc_dir=tmp_path / "processed")
    assert client.get("/api/datasets").json()[0]["stages"][-1]["source"] is None
    axis = np.linspace(-5.0, 5.0, 5)
    for source, expected in ((paths.backfilled.name, "backfilled"),
                             ("elsewhere.h5", None)):
        with h5py.File(paths.delta_pdf, "w") as fh:
            fh.create_dataset("data", data=np.zeros((5, 5, 5), np.float32))
            for ax in ("x_axis", "y_axis", "z_axis"):
                fh.create_dataset(ax, data=axis)
            fh.attrs["q_max"] = 5.0
            fh.attrs["source_file"] = source
            fh.attrs["transform_config"] = "apodize=hann"
        stages = {s["name"]: s for s in client.get("/api/datasets").json()[0]["stages"]}
        assert stages["delta_pdf"]["source"] == expected
        assert all(s["source"] is None for n, s in stages.items() if n != "delta_pdf")
        os.utime(paths.delta_pdf, ns=(1, 1 + len(source)))  # a new version of the file


def test_list_datasets_identifies_the_raw_file(env, tmp_path):
    # A saved session checks its input is still the file it was saved with:
    # the raw file's size and mtime, which change when it is replaced or
    # re-reduced under the same name; none when it is not on disk.
    import os

    client, _ = env
    assert client.get("/api/datasets").json()[0]["raw_file"] is None
    raw = tmp_path / "raw" / f"{STEM}.nxs"
    raw.write_bytes(b"x" * 100)
    first = client.get("/api/datasets").json()[0]["raw_file"]
    assert first == {"size": 100, "mtime": os.stat(raw).st_mtime}
    raw.write_bytes(b"y" * 120)
    os.utime(raw, (first["mtime"] + 5, first["mtime"] + 5))
    second = client.get("/api/datasets").json()[0]["raw_file"]
    assert second["size"] == 120 and second["mtime"] == first["mtime"] + 5


def test_release_lets_go_of_cached_volumes_and_keeps_files(env, tmp_path):
    # Close in the console: the server keeps no volume of it in memory, and
    # nothing on disk changes; the next view loads the volume again.
    client, vol = env
    vid = f"{SLUG}.ringremoved"
    assert client.get(f"/api/volumes/{vid}/meta").status_code == 200
    assert client.get(f"/api/volumes/{vid}/coverage").status_code == 200
    assert vol_mod._cache and vol_mod._coverage_cache
    files = sorted(p.name for p in (tmp_path / "processed").iterdir())

    assert client.post("/api/release").json() == {"released": True}
    assert not vol_mod._cache and not vol_mod._coverage_cache and not vol_mod._ub_cache
    assert sorted(p.name for p in (tmp_path / "processed").iterdir()) == files
    assert client.get(f"/api/volumes/{vid}/meta").status_code == 200


def test_data_root_can_be_switched(tmp_path):
    (tmp_path / "raw").mkdir()
    (tmp_path / "processed").mkdir()
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs",
                           proc_dir=tmp_path / "processed")
    nebula3d.save(_vol(), paths.ringremoved)

    alt = tmp_path / "alt_data"
    (alt / "raw").mkdir(parents=True)
    (alt / "processed").mkdir()
    alt_stem = "sample_325K_alt_cc_sub_bkg"
    alt_slug = "sample-325K-alt-cc-sub-bkg"
    alt_paths = pipeline_paths(alt / "raw" / f"{alt_stem}.nxs",
                               proc_dir=alt / "processed")
    nebula3d.save(_vol(seed=1), alt_paths.ringremoved)

    app = create_app(ServerConfig(data_root=tmp_path))
    client = TestClient(app)

    assert client.get("/api/data-root").json()["data_root"] == str(tmp_path)
    assert client.get("/api/datasets").json()[0]["id"] == SLUG

    switched = client.put("/api/data-root", json={"data_root": str(alt)})
    assert switched.status_code == 200
    body = switched.json()
    assert body["data_root"] == str(alt)
    assert body["raw_exists"] is True
    assert body["processed_exists"] is True
    assert body["n_datasets"] == 1
    assert client.get("/api/datasets").json()[0]["id"] == alt_slug

    missing = client.put("/api/data-root", json={"data_root": str(tmp_path / "nope")})
    assert missing.status_code == 400


def test_data_root_browse_switches_selected_folder(tmp_path, monkeypatch):
    (tmp_path / "raw").mkdir()
    (tmp_path / "processed").mkdir()

    alt = tmp_path / "picked"
    (alt / "raw").mkdir(parents=True)
    (alt / "processed").mkdir()
    alt_stem = "sample_350K_picked_cc_sub_bkg"
    alt_slug = "sample-350K-picked-cc-sub-bkg"
    alt_paths = pipeline_paths(alt / "raw" / f"{alt_stem}.nxs",
                               proc_dir=alt / "processed")
    nebula3d.save(_vol(seed=2), alt_paths.ringremoved)

    monkeypatch.setattr(datasets_router, "_choose_directory", lambda _initial: alt)

    app = create_app(ServerConfig(data_root=tmp_path))
    client = TestClient(app)

    blocked = client.post("/api/data-root/browse")
    assert blocked.status_code == 403

    picked = client.post("/api/data-root/browse", headers={"X-Nebula3d-Local": "1"})
    assert picked.status_code == 200
    body = picked.json()
    assert body["data_root"] == str(alt)
    assert body["n_datasets"] == 1
    assert client.get("/api/datasets").json()[0]["id"] == alt_slug


def test_data_root_browse_cancel_leaves_root(tmp_path, monkeypatch):
    (tmp_path / "raw").mkdir()
    (tmp_path / "processed").mkdir()
    monkeypatch.setattr(datasets_router, "_choose_directory", lambda _initial: None)

    app = create_app(ServerConfig(data_root=tmp_path))
    client = TestClient(app)

    canceled = client.post("/api/data-root/browse", headers={"X-Nebula3d-Local": "1"})
    assert canceled.status_code == 409
    assert client.get("/api/data-root").json()["data_root"] == str(tmp_path)


@pytest.mark.parametrize("dpdf_name", ["full_chain", "short_legacy", "both"])
def test_discovery_no_phantom_from_delta_pdf_names(tmp_path, dpdf_name):
    """``*_delta_pdf.h5`` files attach to their dataset instead of spawning a
    phantom one — whether named with the full pipeline chain
    (``…_backfilled_delta_pdf.h5``) or the short legacy stem
    (``{stem}_delta_pdf.h5``).  Regression: both names previously slipped past
    the seeding skip-check (in opposite directions) and created a duplicate
    dataset carrying only the ΔPDF stage."""
    (tmp_path / "raw").mkdir()
    proc = tmp_path / "processed"
    proc.mkdir()
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs", proc_dir=proc)
    nebula3d.save(_vol(), paths.ringremoved)
    nebula3d.save(_vol(), paths.backfilled)
    if dpdf_name in ("full_chain", "both"):
        _write_dpdf(paths.delta_pdf)               # …_backfilled_delta_pdf.h5
    if dpdf_name in ("short_legacy", "both"):
        _write_dpdf(proc / f"{STEM}_delta_pdf.h5")  # short legacy name

    datasets = discover_datasets(ServerConfig(data_root=tmp_path))

    assert len(datasets) == 1
    ds = datasets[0]
    assert ds.id == SLUG
    assert next(s for s in ds.stages if s.name == "delta_pdf").exists is True


def _dpdf_of(datasets, stem):
    """The ΔPDF file the listing gives the dataset *stem*, or None."""
    ds = next(d for d in datasets if d.stem == stem)
    return next((s.path.name for s in ds.stages if s.name == "delta_pdf" and s.exists), None)


@pytest.mark.parametrize(("stems", "dpdf_base", "owners"), [
    # The file has one dataset's exact name: it is that dataset's alone.
    (("foo", "foo_2"), "foo", ("foo",)),
    (("foo", "foo_2", "foo_300K_b"), "foo", ("foo",)),
    # An old short name that begins two datasets' names is neither's.
    (("foo_a", "foo_b"), "foo", ()),
    # An old short name that begins one dataset's name only is still its own.
    (("foo_a", "bar"), "foo", ("foo_a",)),
])
def test_a_delta_pdf_is_listed_with_its_own_dataset_only(tmp_path, stems, dpdf_base, owners):
    """A short-named ``{base}_delta_pdf.h5`` was given to every dataset whose
    name begins with *base*: ``foo_2`` showed, and would have analysed, the
    ΔPDF of ``foo``."""
    (tmp_path / "raw").mkdir()
    proc = tmp_path / "processed"
    proc.mkdir()
    for i, stem in enumerate(stems):
        nebula3d.save(_vol(seed=i), tmp_path / "raw" / f"{stem}.nxs")
    _write_dpdf(proc / f"{dpdf_base}_delta_pdf.h5")

    datasets = discover_datasets(ServerConfig(data_root=tmp_path))

    assert sorted(d.stem for d in datasets) == sorted(stems)
    assert {stem: _dpdf_of(datasets, stem) for stem in stems} == {
        stem: (f"{dpdf_base}_delta_pdf.h5" if stem in owners else None) for stem in stems}


@pytest.mark.parametrize("reverse", [False, True], ids=["sorted", "reverse-sorted"])
def test_a_dataset_takes_the_longest_short_named_delta_pdf(tmp_path, monkeypatch, reverse):
    """The longest short name is taken regardless of directory listing order."""
    from pathlib import Path

    (tmp_path / "raw").mkdir()
    proc = tmp_path / "processed"
    proc.mkdir()
    nebula3d.save(_vol(), tmp_path / "raw" / "foo_bar_2.nxs")
    for base in ("foo", "foo_bar"):
        _write_dpdf(proc / f"{base}_delta_pdf.h5")

    glob = Path.glob

    def ordered_glob(path, pattern):
        files = glob(path, pattern)
        if path == proc and pattern == "*_delta_pdf.h5":
            return iter(sorted(files, reverse=reverse))
        return files

    monkeypatch.setattr(Path, "glob", ordered_glob)

    datasets = discover_datasets(ServerConfig(data_root=tmp_path))

    assert [d.stem for d in datasets] == ["foo_bar_2"]
    assert _dpdf_of(datasets, "foo_bar_2") == "foo_bar_delta_pdf.h5"


def test_a_dataset_keeps_its_own_delta_pdf_beside_a_short_named_one(tmp_path):
    """``foo_2`` has a ΔPDF under the pipeline's full name, ``foo`` one under
    the old short name: each is listed with its own."""
    (tmp_path / "raw").mkdir()
    proc = tmp_path / "processed"
    proc.mkdir()
    for i, stem in enumerate(("foo", "foo_2")):
        nebula3d.save(_vol(seed=i), tmp_path / "raw" / f"{stem}.nxs")
    own = pipeline_paths(tmp_path / "raw" / "foo_2.nxs", proc_dir=proc).delta_pdf
    _write_dpdf(own)
    _write_dpdf(proc / "foo_delta_pdf.h5")

    datasets = discover_datasets(ServerConfig(data_root=tmp_path))

    assert _dpdf_of(datasets, "foo") == "foo_delta_pdf.h5"
    assert _dpdf_of(datasets, "foo_2") == own.name


def test_volume_meta(env):
    client, vol = env
    m = client.get(f"/api/volumes/{SLUG}.ringremoved/meta").json()
    assert m["shape"] == list(vol.data.shape)
    assert m["h_range"] == [-3.0, 3.0]
    assert m["l_range"] == [-5.0, 5.0]
    assert m["lattice"]["a"] == pytest.approx(4.0)
    assert "hk" in m["planes"] and "0kl" in m["planes"]


def test_volume_meta_says_where_sigma_came_from(tmp_path):
    """A NeXus Viewer hand-off without /entry/sigma: σ is √|I|, and on its
    normalized values the meta carries the note the agent reads."""
    import h5py

    (tmp_path / "raw").mkdir()
    (tmp_path / "processed").mkdir()
    n = 15
    with h5py.File(tmp_path / "raw" / f"{STEM}.nxs", "w") as f:
        entry = f.create_group("entry")
        entry["data"] = np.random.default_rng(0).uniform(0.05, 0.6, (n, n, n))
        for name in ("h_axis", "k_axis", "l_axis"):
            entry[name] = np.linspace(-2, 2, n)
        entry["ub_matrix"] = UB
    vol_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    m = client.get(f"/api/volumes/{SLUG}.raw/meta").json()
    assert m["sigma"] == "estimated"
    assert "√|I|" in m["sigma_note"] and "non-integer" in m["sigma_note"]


@pytest.mark.parametrize("layout", ["mantid", "entry"])
def test_declared_symmetry(tmp_path, layout):
    """A NeXus Viewer export's symmetry and symmetry_ops reach the volume meta:
    attributes of the nebula3d group in the Mantid layout, of /entry in the
    legacy one."""
    import h5py

    path = tmp_path / "viewer.nxs"
    write = _write_export if layout == "mantid" else _write_entry
    write(path, _vol(), symmetry="-1", symmetry_ops="h,k,l; -h,-k,-l")
    label, ops = vol_mod.declared_symmetry(path)
    assert label == "-1"
    assert ops == [[[1, 0, 0], [0, 1, 0], [0, 0, 1]], [[-1, 0, 0], [0, -1, 0], [0, 0, -1]]]
    plain = tmp_path / "plain.h5"
    with h5py.File(plain, "w") as f:
        f.create_group("entry")
    assert vol_mod.declared_symmetry(plain) == (None, None)
    nebula3d.save(_vol(), tmp_path / "own.nxs")   # NEBULA3D's own output declares none
    assert vol_mod.declared_symmetry(tmp_path / "own.nxs") == (None, None)


def test_volume_coverage(env):
    client, vol = env
    c = client.get(f"/api/volumes/{SLUG}.ringremoved/coverage").json()
    assert c["id"] == f"{SLUG}.ringremoved"
    assert len(c["q"]) == len(c["counted"])  # a 7×9×11 volume has no 50-voxel shell
    assert 0 < c["box_q"] < c["box_corner_q"]
    assert c["measured_q_max"] is None and c["q_step"] == 0.1
    assert client.get("/api/volumes/nope.ringremoved/coverage").status_code == 404


SIX_MMM_TEXT = "h,k,l; h+k,-h,l; k,h,l; h,k,-l"


def _hex_ub(a, c):
    astar = 4 * np.pi / (np.sqrt(3) * a)
    return np.array([[astar, astar / 2, 0], [0, astar * np.sqrt(3) / 2, 0], [0, 0, 2 * np.pi / c]])


def _hex_crystal(ub, ub_true, symmetrise=False):
    """A 61³ volume indexed with *ub* whose Bragg peaks sit at the nodes of *ub_true*."""
    from nebula3d.symmetry import GridSymmetry, parse_symmetry_ops

    vol = HKLVolume.from_arrays(np.full((61, 61, 61), 10.0), (-3, 3), (-3, 3), (-3, 3),
                                ub_matrix=ub)
    hkl = np.stack(np.meshgrid(vol.h_axis, vol.k_axis, vol.l_axis, indexing="ij"), axis=-1)
    for g in np.array(np.meshgrid(*[np.arange(-3, 4)] * 3, indexing="ij")).reshape(3, -1).T:
        if g.any():
            d = (hkl - np.linalg.inv(ub) @ ub_true @ g) @ ub.T
            vol.data += 500 * np.exp(-(d ** 2).sum(-1) / (2 * 0.15 ** 2))
    if symmetrise:
        sym = GridSymmetry.for_volume(vol, parse_symmetry_ops(SIX_MMM_TEXT))
        sym.orbit_mean(vol.data, vol.mask.copy())
    return vol


def _write_export(path, vol, **attrs):
    """*vol* as the NeXus Viewer exports it: the Mantid layout, with its
    attributes on the nebula3d group."""
    from nebula3d.io.mantid_nxs import MDDim, write_md_histo

    labels = ("[H,0,0]", "[0,K,0]", "[0,0,L]")
    axes = (vol.h_axis, vol.k_axis, vol.l_axis)
    dims = [MDDim(label, axis, "r.l.u.", "HKL", tuple(np.eye(3)[i]))
            for i, (label, axis) in enumerate(zip(labels, axes))]
    write_md_histo(path, vol.data, dims, content="hkl_volume", valid=vol.mask,
                   ub_matrix=vol.ub_matrix, attrs=attrs)


def _write_entry(path, vol, **attrs):
    """*vol* in the NeXus Viewer's legacy layout, with /entry attributes."""
    with h5py.File(path, "w") as f:
        entry = f.create_group("entry")
        for name, values in (("data", vol.data), ("mask", vol.mask), ("h_axis", vol.h_axis),
                             ("k_axis", vol.k_axis), ("l_axis", vol.l_axis),
                             ("ub_matrix", vol.ub_matrix)):
            entry.create_dataset(name, data=values)
        for key, value in attrs.items():
            entry.attrs[key] = value


def test_volume_ring_isotropy(tmp_path):
    """/rings judges shells: an isotropic powder ring is one, maxima along a few
    directions at the same |Q| are not."""
    n = 61
    blank = HKLVolume.from_arrays(np.zeros((n, n, n)), (-3, 3), (-3, 3), (-3, 3),
                                  ub_matrix=np.eye(3))
    H, K, L = blank.hkl_grid()
    q = blank.q_magnitude()
    ring = np.exp(-0.5 * ((q - 2.0) / 0.06) ** 2)
    lobes = sum(np.exp(-0.5 * ((H - h) ** 2 + (K - k) ** 2 + (L - l_) ** 2) / 0.25 ** 2)
                for h, k, l_ in [(2.6, 0, 0), (-2.6, 0, 0), (0, 0, 2.6), (0, 0, -2.6)])
    data = 1.0 + ring + 3.0 * lobes + np.random.default_rng(0).normal(0.0, 0.01, q.shape)
    vol = HKLVolume.from_arrays(data, (-3, 3), (-3, 3), (-3, 3), ub_matrix=np.eye(3))
    (tmp_path / "raw").mkdir()
    (tmp_path / "processed").mkdir()
    nebula3d.save(vol, tmp_path / "raw" / f"{STEM}.nxs")
    vol_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    r = client.get(f"/api/volumes/{SLUG}.raw/rings", params={"q": "2.0,2.6", "fwhm": "0.14,0.14"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rule"] == {"direction_share": 0.9, "height_share": 0.15}
    assert [s["is_ring"] for s in body["shells"]] == [True, False]
    assert body["shells"][0]["isotropy"] > 0.9
    assert body["not_judged"] is None  # 0.1 Å⁻¹ a voxel: 1.6 voxels across 0.16 Å⁻¹
    # No shell: the grid's own limit alone.
    alone = client.get(f"/api/volumes/{SLUG}.raw/rings", params={"q": "", "fwhm": ""})
    assert alone.status_code == 200, alone.text
    assert (alone.json()["shells"], alone.json()["not_judged"]) == ([], None)
    bad_params = ({"q": "2.0", "fwhm": "0.1,0.1"}, {"q": "x", "fwhm": "0.1"},
                  {"q": "-1", "fwhm": "0.1"}, {"q": "nan", "fwhm": "0.1"},
                  {"q": "2.0", "fwhm": "inf"}, {"q": "inf,2.0", "fwhm": "0.1,0.1"})
    for bad in bad_params:
        assert client.get(f"/api/volumes/{SLUG}.raw/rings", params=bad).status_code == 400


def test_volume_ring_isotropy_on_a_grid_too_coarse(tmp_path):
    """/rings on a grid too coarse to judge any ring (0.3 Å⁻¹ a voxel, under one
    voxel across 0.16 Å⁻¹): not judged, the grid's reason given for the volume
    and every shell, with shells or none."""
    from nebula3d.preprocessing.ring_isotropy import grid_too_coarse

    q = np.linalg.norm(np.stack(np.meshgrid(*[np.linspace(-3, 3, 21)] * 3, indexing="ij")), axis=0)
    vol = HKLVolume.from_arrays(1.0 + np.exp(-0.5 * ((q - 2.0) / 0.06) ** 2), (-3, 3), (-3, 3),
                                (-3, 3), ub_matrix=np.eye(3))
    reason = grid_too_coarse(vol)
    assert reason.startswith("grid too coarse: ")
    (tmp_path / "raw").mkdir()
    (tmp_path / "processed").mkdir()
    nebula3d.save(vol, tmp_path / "raw" / f"{STEM}.nxs")
    vol_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    for q_, fwhm in (("2.0", "0.14"), ("", "")):
        body = client.get(f"/api/volumes/{SLUG}.raw/rings", params={"q": q_, "fwhm": fwhm}).json()
        assert body["not_judged"] == reason
        assert all(s["not_judged"] == reason and not s["is_ring"] for s in body["shells"])
        assert len(body["shells"]) == len([x for x in q_.split(",") if x])


def test_ring_shells_must_be_finite_and_positive():
    # The browser bridge parses /rings requests with the same function.
    assert vol_mod.parse_ring_shells("2.45, 3.66", "0.08,0.08") == [(2.45, 0.08), (3.66, 0.08)]
    assert vol_mod.parse_ring_shells("", "") == []  # the grid's own limit alone
    many = ",".join(["1"] * 65)
    for q, fwhm in [("nan", "0.1"), ("2", "inf"), ("-inf", "0.1"), ("2", "0"), ("2", ""),
                    ("2,3", "0.1"), (many, many)]:
        with pytest.raises(ValueError):
            vol_mod.parse_ring_shells(q, fwhm)


def test_volume_ub_check(tmp_path):
    """The UB check on a NeXus Viewer export: a volume symmetrised under the
    operations it declares takes the symmetric fit, which finds the cell the
    peaks were put on."""
    a, c, a_true, c_true = 4.0, 5.0, 4.04, 4.95
    vol = _hex_crystal(_hex_ub(a, c), _hex_ub(a_true, c_true), symmetrise=True)
    (tmp_path / "raw").mkdir()
    (tmp_path / "processed").mkdir()
    _write_entry(tmp_path / "raw" / f"{STEM}.nxs", vol, symmetry_ops=SIX_MMM_TEXT)
    vol_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    r = client.get(f"/api/volumes/{SLUG}.raw/ub", params={"cell": "1,1,1"})
    assert r.status_code == 200, r.text
    u = r.json()
    assert u["fit"] == "symmetric" and u["symmetrised"] is True and u["operations"] == 4
    assert u["operations_from"] == f"{STEM}.nxs"
    assert u["cell"][:3] == pytest.approx([a_true, a_true, c_true], abs=2e-3)
    assert u["rms"] < 0.01 < u["rms_start"]
    # A cell error: the same relative offset at every |Q| along a direction, gone after.
    in_plane = [o for o in u["radial"] if o["direction"] == "in-plane"]
    assert in_plane
    assert all(o["before"] == pytest.approx(a / a_true - 1, abs=1e-3) for o in in_plane)
    assert all(abs(o["after"]) < 1e-3 for o in u["radial"])
    # Symmetrised under operations with an inversion a shifted origin averages out.
    assert u["mean_offset_rlu"] == pytest.approx([0, 0, 0], abs=1e-3)
    assert u["origin_doubt"] is None
    assert client.get(f"/api/volumes/{SLUG}.raw/ub", params={"cell": "2,0,2"}).status_code == 400


@pytest.mark.parametrize("nk, a, coarse", [
    (49, 4.0, True),
    (55, 4 * np.pi / 3, False),  # 1.5 × (2π/a) × (6/54) = 0.25 exactly
    (59, 4.0, False),
])
def test_volume_ub_check_with_operations_that_do_not_map_the_grid(tmp_path, nk, a, coarse):
    """Operations borrowed for a grid binned otherwise (K coarser than H)
    cannot map it onto itself: the check fits the rotation and the cell, the
    operations constraining the cell only, instead of failing with a 422."""
    from nebula3d import webbridge

    a_true = a * 1.01
    ub, ub_true = 2 * np.pi / a * np.eye(3), 2 * np.pi / a_true * np.eye(3)
    vol = HKLVolume.from_arrays(np.full((61, nk, 61), 10.0), (-3, 3), (-3, 3), (-3, 3),
                                ub_matrix=ub)
    hkl = np.stack(np.meshgrid(vol.h_axis, vol.k_axis, vol.l_axis, indexing="ij"), axis=-1)
    for g in np.array(np.meshgrid(*[np.arange(-2, 3)] * 3, indexing="ij")).reshape(3, -1).T:
        if g.any():
            d = (hkl - np.linalg.inv(ub) @ ub_true @ g) @ ub.T
            vol.data += 500 * np.exp(-(d ** 2).sum(-1) / (2 * 0.15 ** 2))
    (tmp_path / "raw").mkdir()
    (tmp_path / "processed").mkdir()
    _write_entry(tmp_path / "raw" / f"{STEM}.nxs", vol, symmetry_ops="h,k,l; -k,h,l; -h,-k,-l")
    vol_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    r = client.get(f"/api/volumes/{SLUG}.raw/ub", params={"cell": "1,1,1"})
    assert r.status_code == 200, r.text
    u = r.json()
    assert u["fit"] == "both" and u["operations"] == 3
    assert u["symmetry_break"] is None and u["symmetrised"] is None
    # The four-fold still constrains the cell: a = b, at the lattice the peaks sit on.
    assert u["cell"][0] == pytest.approx(u["cell"][1], abs=1e-6)
    assert u["cell"][:3] == pytest.approx([a_true] * 3, abs=2e-3)
    webbridge.setup(workdir=str(tmp_path))
    bridged = json.loads(webbridge.volume_ub_check_json(f"{SLUG}.raw"))
    warning = "The grid is coarse for this check: the turn can be wrong."
    assert u["grid_warning"] == bridged["grid_warning"] == (warning if coarse else None)


@pytest.mark.parametrize("layout", ["mantid", "entry"])
def test_volume_ub_check_takes_the_symmetry_of_the_export(tmp_path, layout):
    """An unsymmetrised volume declares no symmetry; its symmetrised export,
    which names it as its source, does: the check fits the rotation and a cell
    constrained by the export's operations."""
    from scipy.spatial.transform import Rotation

    turn = Rotation.from_rotvec(np.radians(0.5) * np.array([1, 2, 3]) / np.sqrt(14)).as_matrix()
    ub = _hex_ub(4.0, 5.0)
    vol = _hex_crystal(ub, turn @ _hex_ub(4.02, 4.98))
    (tmp_path / "raw").mkdir()
    (tmp_path / "processed").mkdir()
    _write_entry(tmp_path / "raw" / f"{STEM}.nxs", vol)
    write = _write_export if layout == "mantid" else _write_entry
    write(tmp_path / "raw" / f"{STEM}_sym6mmm.nxs", _hex_crystal(ub, ub, symmetrise=True),
          symmetry_ops=SIX_MMM_TEXT, source_file=f"{STEM}.nxs")
    assert vol_mod.symmetry_ops_for(tmp_path / "raw" / f"{STEM}.nxs")[1] == f"{STEM}_sym6mmm.nxs"
    vol_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    u = client.get(f"/api/volumes/{SLUG}.raw/ub", params={"cell": "1,1,1"}).json()
    assert u["operations_from"] == f"{STEM}_sym6mmm.nxs" and u["operations"] == 4
    assert u["fit"] == "both" and u["symmetrised"] is False
    assert u["angle_deg"] == pytest.approx(0.5, abs=0.02)
    assert u["cell"] == pytest.approx([4.02, 4.02, 4.98, 90, 90, 120], abs=2e-3)


def test_bragg_profile_missing_returns_empty_state(env):
    client, _ = env
    r = client.get(f"/api/bragg/{SLUG}/profile")
    assert r.status_code == 200
    body = r.json()
    assert body["dataset_id"] == SLUG
    assert body["has_profile"] is False
    assert body["n_peaks"] == 0
    assert body["peaks"] == []


def test_bragg_profile_reads_saved_json(tmp_path):
    (tmp_path / "raw").mkdir()
    proc = tmp_path / "processed"
    proc.mkdir()
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs", proc_dir=proc)
    nebula3d.save(_vol(), paths.braggpunched)
    paths.bragg_profile_json.write_text(json.dumps({
        "schema_version": 1,
        "width_labels": ["Qx", "Qy", "Qz"],
        "hkl_width_labels": ["H", "K", "L"],
        "width_units": {"hkl": "r.l.u.", "q": "Å⁻¹"},
        "n_peaks": 1,
        "fit_covariance": True,
        "punch_frame": "q",
        "punch_footprint": "ellipsoid",
        "fit_unconstrained": True,
        "peaks": [{
            "index": 0,
            "source_node_hkl": [1, 0, 0],
            "center_hkl": [1.0, 0.0, 0.0],
            "q_abs": 1.57,
            "intensity": 4.2,
            "local_background": 1.1,
            "width_hkl": [0.3, 0.2, 0.1],
            "width_q": [0.12, 0.08, 0.04],
            "principal_width_hkl": [0.3, 0.2, 0.1],
            "principal_width_q": [0.12, 0.08, 0.04],
            "principal_directions_hkl": [
                [1.0, 0.0, 0.0],
                [0.0, 1.0, 0.0],
                [0.0, 0.0, 1.0],
            ],
            "fit_kind": "tilted",
        }],
    }), encoding="utf-8")

    app = create_app(ServerConfig(data_root=tmp_path))
    client = TestClient(app)
    r = client.get(f"/api/bragg/{SLUG}/profile")

    assert r.status_code == 200
    body = r.json()
    assert body["has_profile"] is True
    assert body["fit_covariance"] is True
    assert body["peaks"][0]["width_q"] == [0.12, 0.08, 0.04]
    # How the holes were cut, which the assessment cites.
    assert (body["punch_footprint"], body["fit_unconstrained"]) == ("ellipsoid", True)
    assert body["node_test"] is None  # every node judged: the record has none


def test_bragg_profile_gives_the_nodes_the_node_test_left(tmp_path):
    """The punch's record (G2): the nodes whose background shell held fewer
    voxels than the node test needs, how many of those it examined, the grid
    against the limit, and the notice its log ends on. A record that is not
    one gives none."""
    from nebula3d.pipeline import node_test_notice

    (tmp_path / "raw").mkdir()
    proc = tmp_path / "processed"
    proc.mkdir()
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs", proc_dir=proc)
    nebula3d.save(_vol(), paths.braggpunched)
    notice = node_test_notice(703, 728, 0.1611, 0.1433)
    record = {"examined": 728, "under_floor": 703, "min_voxels": 8, "voxel_q": 0.1611,
              "needs_q": 0.1433, "left_to_search": True, "notice": notice}
    profile = {"schema_version": 1, "n_peaks": 0, "peaks": [], "node_test": record}
    paths.bragg_profile_json.write_text(json.dumps(profile), encoding="utf-8")
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    assert client.get(f"/api/bragg/{SLUG}/profile").json()["node_test"] == record

    profile["node_test"] = {"examined": 728}
    paths.bragg_profile_json.write_text(json.dumps(profile), encoding="utf-8")
    assert client.get(f"/api/bragg/{SLUG}/profile").json()["node_test"] is None


def test_bragg_profile_answers_304_while_the_record_stands(tmp_path):
    """The record is tens of MB on a large volume and the console reads it
    each time it reads the run: asked again with its ETag, the route answers
    304 with no body while the file stands, and the record afresh, under a
    new tag, once the punch writes it again or it is gone."""
    import os

    (tmp_path / "raw").mkdir()
    proc = tmp_path / "processed"
    proc.mkdir()
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs", proc_dir=proc)
    nebula3d.save(_vol(), paths.braggpunched)
    profile = {"schema_version": 1, "n_peaks": 0, "peaks": []}
    paths.bragg_profile_json.write_text(json.dumps(profile), encoding="utf-8")
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    url = f"/api/bragg/{SLUG}/profile"

    first = client.get(url)
    tag = first.headers["etag"]
    assert first.status_code == 200 and tag.startswith('"') and first.json()["has_profile"] is True
    assert first.headers["cache-control"] == "no-cache"
    again = client.get(url, headers={"If-None-Match": tag})
    assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == tag
    # A list of tags, a weak one among them, matches too; another tag does not.
    assert client.get(url, headers={"If-None-Match": f'"x", W/{tag}'}).status_code == 304
    assert client.get(url, headers={"If-None-Match": '"x"'}).status_code == 200

    # Written again (the same size, a later mtime): a new tag and the new record.
    profile["schema_version"] = 2
    paths.bragg_profile_json.write_text(json.dumps(profile), encoding="utf-8")
    st = paths.bragg_profile_json.stat()
    os.utime(paths.bragg_profile_json, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    fresh = client.get(url, headers={"If-None-Match": tag})
    assert fresh.status_code == 200 and fresh.json()["schema_version"] == 2
    assert fresh.headers["etag"] != tag

    # Gone: the empty record, under a tag of its own.
    paths.bragg_profile_json.unlink()
    gone = client.get(url, headers={"If-None-Match": fresh.headers["etag"]})
    assert gone.status_code == 200 and gone.json()["has_profile"] is False
    assert client.get(url, headers={"If-None-Match": gone.headers["etag"]}).status_code == 304

    # An unknown dataset is still a 404.
    assert client.get("/api/bragg/no-such-dataset/profile").status_code == 404


def test_ring_diagnostics_missing_returns_empty_state(env):
    client, _ = env
    r = client.get(f"/api/rings/{SLUG}/diagnostics")
    assert r.status_code == 200
    assert r.json() == {
        "dataset_id": SLUG,
        "diagnostics_path": r.json()["diagnostics_path"],
        "has_diagnostics": False,
        "status": None,
        "unconfirmed_at_grid": None,
        "summary": None,
        "removed_shells": None,
        "phases": None,
        "phase_summary": None,
    }
    assert r.json()["diagnostics_path"].endswith("_ringremoved_diagnostics.json")
    assert client.get("/api/rings/nope/diagnostics").status_code == 404


def test_ring_diagnostics_give_the_rings_left_unconfirmed_on_the_grid(tmp_path):
    """The ring removal's record (G1): the rings the pooled model detected and
    could not confirm on its grid, as its run log gives them, from the
    diagnostics the ring stage writes. The demo's Al rings on 0.2 r.l.u. a
    voxel (0.3 Å⁻¹). Diagnostics older than the volume describe a removal
    that no longer exists, and give nothing; a removal that left no shell
    unconfirmed gives none."""
    import os

    from nebula3d.demo import DemoModel, demo_volume
    from nebula3d.pipeline import RingParams, remove_rings, unconfirmed_rings_notice
    from nebula3d.preprocessing import write_global_ring_diagnostics

    (tmp_path / "raw").mkdir()
    proc = tmp_path / "processed"
    proc.mkdir()
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs", proc_dir=proc)
    vol = demo_volume(41, seed=3, model=DemoModel(sro_amp=0.09), dtype=np.float32)
    lines: list[str] = []
    out = remove_rings(vol, RingParams(ring_model="pooled"),
                       progress=lambda stage, status, frac, msg: lines.append(msg))
    nebula3d.save(out, paths.ringremoved)
    write_global_ring_diagnostics(getattr(out, "_ring_diagnostics"), paths.ring_diagnostics_json)
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))

    body = client.get(f"/api/rings/{SLUG}/diagnostics").json()
    assert body["has_diagnostics"] is True and body["status"] == "no_confirmed_rings"
    left = body["unconfirmed_at_grid"]
    assert left["count"] == len(left["q_centers"]) > 0
    assert left["needs"] == "1 voxel across 0.16 Å⁻¹"
    assert lines[-1].endswith(f". ⚠ {left['notice']}")
    assert left["notice"] == unconfirmed_rings_notice(left["count"], left["needs"])
    assert " ring candidate" in left["notice"] and "not confirmed at this grid" in left["notice"]

    written = paths.ring_diagnostics_json.stat().st_mtime
    os.utime(paths.ringremoved, (written + 10, written + 10))
    stale = client.get(f"/api/rings/{SLUG}/diagnostics").json()
    assert stale["has_diagnostics"] is False and stale["unconfirmed_at_grid"] is None

    paths.ring_diagnostics_json.write_text(json.dumps({"algorithm": "pooled", "status": "fitted"}),
                                           encoding="utf-8")
    os.utime(paths.ring_diagnostics_json, (written + 20, written + 20))
    none_left = client.get(f"/api/rings/{SLUG}/diagnostics").json()
    assert none_left["has_diagnostics"] is True and none_left["status"] == "fitted"
    assert none_left["unconfirmed_at_grid"] is None

    paths.ring_diagnostics_json.write_text("{not json", encoding="utf-8")
    os.utime(paths.ring_diagnostics_json, (written + 30, written + 30))
    assert client.get(f"/api/rings/{SLUG}/diagnostics").status_code == 500


def test_ring_diagnostics_give_the_phase_match(tmp_path):
    """The phase the rings the Al lines leave may be (THY-62): the match's
    record as the ring stage wrote it, and its line for the Pilot; none
    where no phase was named."""
    import os

    (tmp_path / "raw").mkdir()
    proc = tmp_path / "processed"
    proc.mkdir()
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs", proc_dir=proc)
    nebula3d.save(_vol(), paths.ringremoved)
    record = {"version": 1, "rings": [{"q": 2.2224, "fwhm": 0.08, "snr": 7.2, "source": "ring"}],
              "candidates": [{"phase": "Sn", "group": "flux", "status": "possible",
                              "scale": -0.0017, "matched": 2, "of": 3,
                              "lines": [{"hkl": "200", "q": 2.2203, "ring": 2.2224}],
                              "hidden": [], "missing": [], "unmatched": [3.6]}],
              "unmatched": [3.6]}
    paths.ring_diagnostics_json.write_text(json.dumps(
        {"algorithm": "pooled", "status": "fitted", "powder_phases": record}), encoding="utf-8")
    later = paths.ringremoved.stat().st_mtime + 5
    os.utime(paths.ring_diagnostics_json, (later, later))
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    body = client.get(f"/api/rings/{SLUG}/diagnostics").json()
    assert body["phases"] == record
    assert body["removed_shells"] == []
    assert body["phase_summary"].startswith("possibly Sn flux: 2 of 3 rings matched, scale -0.2 %")
    record["candidates"] = []
    paths.ring_diagnostics_json.write_text(json.dumps(
        {"algorithm": "pooled", "status": "fitted", "powder_phases": record}), encoding="utf-8")
    os.utime(paths.ring_diagnostics_json, (later + 5, later + 5))
    body = client.get(f"/api/rings/{SLUG}/diagnostics").json()
    assert body["phases"]["candidates"] == [] and body["phase_summary"] is None


@pytest.mark.parametrize("plane,value", [("hk", 0.0), ("0kl", 0.0), ("h0l", 1.0)])
def test_slice_matches_extract_slice(env, plane, value):
    client, vol = env
    r = client.get(f"/api/volumes/{SLUG}.ringremoved/slice",
                   params={"plane": plane, "value": value})
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/octet-stream"
    header, data = _parse_envelope(r.content)

    ref = extract_slice(vol, plane=plane, value=value)
    assert data.shape == ref.data.shape
    np.testing.assert_allclose(data, ref.data.astype("float32"), rtol=1e-5,
                               atol=1e-5, equal_nan=True)
    assert header["x_label"] == ref.x_label
    assert header["y_label"] == ref.y_label
    np.testing.assert_allclose(header["x_axis"], ref.x_axis, rtol=1e-6)


def test_slice_unknown_volume_404(env):
    client, _ = env
    assert client.get("/api/volumes/nope.ringremoved/slice").status_code == 404


def test_slice_missing_stage_404(env):
    client, _ = env
    # flattened was never written
    assert client.get(f"/api/volumes/{SLUG}.flattened/slice").status_code == 404


def test_slice_bad_plane_400(env):
    client, _ = env
    r = client.get(f"/api/volumes/{SLUG}.ringremoved/slice",
                   params={"plane": "zz"})
    assert r.status_code == 400


# ---------------------------------------------------------------------------
# ΔPDF endpoints
# ---------------------------------------------------------------------------
def _write_dpdf(path, nx=6, ny=8, nz=10, *, layout="mantid", angles=None):
    """A small ΔPDF file: the Mantid MDHistoWorkspace layout NEBULA3D writes, or
    the legacy root one (data, x/y/z_axis, ``lat_*`` attrs).  *angles* are the
    cell's (α, β, γ); None means 90° — and no angle attrs in a legacy file, as
    in files written before the angles were stored."""
    rng = np.random.default_rng(2)
    data = rng.normal(0.0, 1.0, (nx, ny, nz)).astype(np.float64)
    x = np.linspace(-10, 10, nx)
    y = np.linspace(-12, 12, ny)
    z = np.linspace(-15, 15, nz)
    if layout == "mantid":
        ub = ub_from_lattice(5.8, 10.4, 24.7, *(angles or (90.0, 90.0, 90.0)))
        save_delta_pdf(path, data, x, y, z, ub_matrix=ub, logs={"q_max": 11.9})
        return data, x, y, z
    with h5py.File(path, "w") as fh:
        fh.create_dataset("data", data=data)
        fh.create_dataset("x_axis", data=x)
        fh.create_dataset("y_axis", data=y)
        fh.create_dataset("z_axis", data=z)
        fh.attrs["lat_a"] = 5.8
        fh.attrs["lat_b"] = 10.4
        fh.attrs["lat_c"] = 24.7
        fh.attrs["q_max"] = 11.9
        if angles is not None:
            fh.attrs["lat_alpha"], fh.attrs["lat_beta"], fh.attrs["lat_gamma"] = angles
    return data, x, y, z


def _dpdf_client(tmp_path, **kw):
    (tmp_path / "raw").mkdir()
    (tmp_path / "processed").mkdir()
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs",
                           proc_dir=tmp_path / "processed")
    data, x, y, z = _write_dpdf(paths.delta_pdf, **kw)
    dpdf_mod.clear_cache()
    app = create_app(ServerConfig(data_root=tmp_path))
    return TestClient(app), data, x, y, z


@pytest.fixture(params=["mantid", "legacy"])
def dpdf_env(tmp_path, request):
    return _dpdf_client(tmp_path, layout=request.param)


def test_dpdf_meta(dpdf_env):
    client, data, _, _, _ = dpdf_env
    m = client.get(f"/api/deltapdf/{SLUG}.delta_pdf/meta").json()
    assert m["shape"] == list(data.shape)
    assert m["x_range"] == [-10.0, 10.0]
    assert m["z_range"] == [-15.0, 15.0]
    assert m["lattice"]["a"] == pytest.approx(5.8)
    assert m["q_max"] == pytest.approx(11.9)
    assert m["planes"] == ["xy", "xz", "yz"]


@pytest.mark.parametrize(
    "plane,fixed_axis,xl,yl",
    [("xy", "z", "x_H (Å)", "y_K (Å)"),
     ("xz", "y", "x_H (Å)", "z_L (Å)"),
     ("yz", "x", "y_K (Å)", "z_L (Å)")],
)
def test_dpdf_slice_matches_transpose(dpdf_env, plane, fixed_axis, xl, yl):
    client, data, x, y, z = dpdf_env
    r = client.get(f"/api/deltapdf/{SLUG}.delta_pdf/slice",
                   params={"plane": plane, "value": 0.0})
    assert r.status_code == 200
    header, arr = _parse_envelope(r.content)

    axis = {"x": x, "y": y, "z": z}[fixed_axis]
    i = int(np.argmin(np.abs(axis - 0.0)))
    ref = {
        "xy": data[:, :, i].T,
        "xz": data[:, i, :].T,
        "yz": data[i, :, :].T,
    }[plane].astype("float32")
    assert arr.shape == ref.shape
    np.testing.assert_allclose(arr, ref, rtol=1e-5, atol=1e-5)
    assert header["x_label"] == xl
    assert header["y_label"] == yl


def test_dpdf_file_without_angles_is_drawn_at_right_angles(tmp_path):
    """Files written before the cell angles were stored: no angles in the meta,
    every section drawn at 90°, and the section plane sits |cut| from the origin."""
    client, _, _, _, z = _dpdf_client(tmp_path, layout="legacy")
    m = client.get(f"/api/deltapdf/{SLUG}.delta_pdf/meta").json()
    assert m["lattice"]["gamma"] is None
    r = client.get(f"/api/deltapdf/{SLUG}.delta_pdf/slice",
                   params={"plane": "xy", "value": 4.0})
    header, _ = _parse_envelope(r.content)
    cut = float(z[int(np.argmin(np.abs(z - 4.0)))])
    assert header["axes_angle"] == 90.0
    assert header["r_center"] == [0.0, 0.0]
    assert header["r_perp"] == pytest.approx(abs(cut))


@pytest.mark.parametrize("layout", ["mantid", "legacy"])
@pytest.mark.parametrize("plane,angle", [("xy", 115.0), ("xz", 100.0), ("yz", 75.0)])
def test_dpdf_slices_carry_the_real_section_angle(tmp_path, layout, plane, angle):
    """With the cell angles stored (the oriented lattice; lat_alpha/beta/gamma
    in a legacy file), each section reports its own angle (γ for x_H–y_K, β
    for x_H–z_L, α for y_K–z_L) and the meta lists them."""
    client, *_ = _dpdf_client(tmp_path, layout=layout, angles=(75.0, 100.0, 115.0))

    m = client.get(f"/api/deltapdf/{SLUG}.delta_pdf/meta").json()
    assert (m["lattice"]["alpha"], m["lattice"]["beta"], m["lattice"]["gamma"]) == (
        pytest.approx(75.0), pytest.approx(100.0), pytest.approx(115.0))
    r = client.get(f"/api/deltapdf/{SLUG}.delta_pdf/slice",
                   params={"plane": plane, "value": 0.0})
    header, _ = _parse_envelope(r.content)
    assert header["axes_angle"] == pytest.approx(angle)


def test_dpdf_features_lists_extrema_in_angstrom_and_lattice_units(dpdf_env):
    """The ΔPDF's strongest extrema (analysis.dpdf_features), served: each
    vector in Å along a, b, c and in lattice units, the strongest first."""
    client, *_ = dpdf_env
    r = client.get(f"/api/deltapdf/{SLUG}.delta_pdf/features", params={"min_sigma": 1, "limit": 5})
    assert r.status_code == 200, r.text
    f = r.json()
    assert f["sigma"] > 0 and f["min_sigma"] == 1 and 0 < len(f["groups"]) <= 5
    assert f["n_extrema"] >= len(f["groups"])
    sizes = [g["size_sigma"] for g in f["groups"]]
    assert sizes == sorted(sizes, reverse=True) and sizes[-1] >= 1
    for g in f["groups"]:
        assert g["sign"] in (1, -1) and g["n"] >= len(g["vectors"]) >= 1
        for v, u in zip(g["vectors"], g["vectors_rlu"]):
            # lattice units to 4 decimals: within 0.5e-4 of a cell edge (24.7 Å)
            assert [u[0] * 5.8, u[1] * 10.4, u[2] * 24.7] == pytest.approx(v, abs=2e-3)
            assert g["length"] >= f["origin_radius"]
    # No raw file, so no symmetry declared: grouped by sign, length and size.
    assert f["grouped_by"] == "sign, length and size (no symmetry declared)"
    assert all(g["multiplicity"] is None and 1 <= g["mean_size_sigma"] <= g["size_sigma"]
               for g in f["groups"])
    url = f"/api/deltapdf/{SLUG}.delta_pdf/features"
    assert client.get(url, params={"min_sigma": 0}).status_code == 422
    assert client.get(url, params={"limit": 0}).status_code == 422


@pytest.mark.parametrize("declared", [True, False])
def test_dpdf_features_are_grouped_by_the_symmetry_the_raw_file_declares(tmp_path, declared):
    """The raw file declares m-3m (a NeXus Viewer export's symmetry and
    symmetry_ops): the ΔPDF's peaks on two m-3m orbits, their copies unequal,
    are two entries, each of its multiplicity. Declaring nothing, they are
    grouped by sign, length and size, which splits the unequal copies."""
    from tests.test_dpdf_features import M3M, write_declared_dataset

    write_declared_dataset(tmp_path, STEM, ("m-3m", M3M) if declared else None)
    dpdf_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    r = client.get(f"/api/deltapdf/{SLUG}.delta_pdf/features", params={"min_sigma": 8, "limit": 30})
    assert r.status_code == 200, r.text
    f = r.json()
    assert f["n_extrema"] == 27  # 24 + 3, one per ± pair
    if not declared:
        assert f["grouped_by"] == "sign, length and size (no symmetry declared)"
        assert len(f["groups"]) > 2 and sum(g["n"] for g in f["groups"]) == 27
        return
    assert f["grouped_by"] == "declared symmetry (m-3m: 48 operations, r ≡ −r)"
    assert [(g["sign"], g["n"], g["multiplicity"]) for g in f["groups"]] == [(1, 24, 24),
                                                                             (-1, 3, 3)]
    general, axial = f["groups"]
    assert general["size_sigma"] == max(general["sizes_sigma"]) > general["mean_size_sigma"]
    # The representative first, in Å and in lattice units; ⟨1 0 0⟩ at a = 4 Å.
    assert general["vectors_rlu"][0] == pytest.approx([x / 4.0 for x in general["vectors"][0]],
                                                      abs=1e-4)
    for u in general["vectors_rlu"]:
        assert sorted(abs(x) for x in u) == pytest.approx([0.25, 0.5, 0.75], abs=0.03)
    for u in axial["vectors_rlu"]:
        assert sorted(abs(x) for x in u) == pytest.approx([0.0, 0.0, 1.0], abs=0.03)
    assert axial["length"] == pytest.approx(4.0, abs=0.05)


def _decode_pair_signal(buf: bytes):
    """[uint32 header length][JSON header][int32 table (n, 6)][float32 values]."""
    (n,) = struct.unpack_from("<I", buf, 0)
    header = json.loads(buf[4:4 + n].decode("utf-8"))
    assert (4 + n) % 4 == 0  # the numbers after the header are aligned
    if header["skipped"]:
        return header, None, None
    table = np.frombuffer(buf, dtype="<i4", count=6 * header["n_vectors"], offset=4 + n)
    values = np.frombuffer(buf, dtype="<f4", offset=4 + n + table.nbytes)
    return header, table.reshape(-1, 6), values


def test_dpdf_pair_signal_reads_the_volume_at_a_structures_vectors(dpdf_env):
    """The ΔPDF at each pair vector, in robust σ (analysis.dpdf_features),
    served for the page's structure overlay: every vector inside the volume in
    one answer, as the analysis reads them."""
    from nebula3d.analysis.dpdf_features import pair_vector_signal

    client, data, x, y, z = dpdf_env
    url = f"/api/deltapdf/{SLUG}.delta_pdf/pair-signal"
    body = {"diffs": [[0.5, 0.5, 0.0], [0.0, 0.0, 0.0], [0.25, 0.1, 0.4]], "lat": [5.8, 10.4, 24.7]}
    r = client.post(url, json=body)
    assert r.status_code == 200, r.text
    header, table, values = _decode_pair_signal(r.content)
    want = pair_vector_signal(data, x, y, z, (90.0, 90.0, 90.0), body["diffs"], body["lat"])
    assert header["sigma"] == pytest.approx(want.sigma) and header["sigma"] > 0
    assert header["origin_radius"] == pytest.approx(0.75)  # 5 % of ±15 Å
    assert header["n_vectors"] == 3 and header["n_values"] == values.size and not header["skipped"]
    np.testing.assert_array_equal(table[:, :3], want.first)
    np.testing.assert_array_equal(table[:, 3:], want.count)
    np.testing.assert_array_equal(values, want.values)
    # (0.5 + n)·5.8 within ±10 Å: n = −2 … 1; n·24.7 within ±15 Å: n = 0.
    assert table[0].tolist() == [-2, -1, 0, 4, 2, 1]
    # u = 0 is in the origin's disk: no value.
    zero = int(table[0, 3:].prod()) + (1 * table[1, 4] + 1) * table[1, 5] + 0
    assert table[1].tolist() == [-1, -1, 0, 3, 3, 1] and np.isnan(values[zero])
    assert np.isfinite(values[: int(table[0, 3:].prod())]).all()

    # No vectors: an empty table.
    empty = _decode_pair_signal(client.post(url, json={"diffs": [], "lat": body["lat"]}).content)
    assert empty[0]["n_values"] == 0 and empty[1].shape == (0, 6) and empty[2].size == 0
    # Malformed: a length that is not positive; a body that is not the request.
    assert client.post(url, json={**body, "lat": [5.8, 0.0, 24.7]}).status_code == 400
    assert client.post(url, json={"diffs": [[0.5, 0.5]], "lat": body["lat"]}).status_code == 422
    assert client.post(f"/api/deltapdf/{SLUG}.nope/pair-signal", json=body).status_code == 404


def test_dpdf_pair_signal_answers_304_while_the_file_and_the_request_stand(tmp_path):
    """One answer covers a structure in a volume and can be tens of MB: asked
    again with its ETag, the route answers 304 without reading the volume,
    and afresh for another structure or once the ΔPDF is written again."""
    import os

    client, *_ = _dpdf_client(tmp_path)
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs", proc_dir=tmp_path / "processed")
    url = f"/api/deltapdf/{SLUG}.delta_pdf/pair-signal"
    body = {"diffs": [[0.5, 0.5, 0.0]], "lat": [5.8, 10.4, 24.7]}
    first = client.post(url, json=body)
    tag = first.headers["etag"]
    assert first.status_code == 200 and tag.startswith('"')
    assert first.headers["cache-control"] == "no-cache"
    again = client.post(url, json=body, headers={"If-None-Match": tag})
    assert again.status_code == 304 and again.content == b"" and again.headers["etag"] == tag

    # Another structure, or other lengths: another answer under another tag.
    for other in ({**body, "diffs": [[0.5, 0.25, 0.0]]}, {**body, "lat": [5.8, 10.4, 12.0]}):
        r = client.post(url, json=other, headers={"If-None-Match": tag})
        assert r.status_code == 200 and r.headers["etag"] != tag

    # The ΔPDF written again (a later mtime): read again.
    st = paths.delta_pdf.stat()
    os.utime(paths.delta_pdf, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    fresh = client.post(url, json=body, headers={"If-None-Match": tag})
    assert fresh.status_code == 200 and fresh.headers["etag"] != tag
    assert fresh.content == first.content


def test_dpdf_pair_signal_skips_a_structure_with_too_many_vectors(tmp_path, monkeypatch):
    client, *_ = _dpdf_client(tmp_path)
    monkeypatch.setattr(dpdf_mod, "PAIR_SIGNAL_MAX_VALUES", 5)
    r = client.post(f"/api/deltapdf/{SLUG}.delta_pdf/pair-signal",
                    json={"diffs": [[0.5, 0.5, 0.0]], "lat": [5.8, 10.4, 24.7]})
    assert r.status_code == 200
    header, table, values = _decode_pair_signal(r.content)
    assert header["skipped"] == "too_many" and header["n_values"] == 8 and header["max_values"] == 5
    assert table is None and values is None


def test_dpdf_pair_signal_reads_an_oblique_cell_with_its_angles(tmp_path):
    """The origin's disk is a true length: on a hexagonal cell (γ = 120°) a
    vector along a + b is shorter than its components suggest."""
    client, *_ = _dpdf_client(tmp_path, angles=(90.0, 90.0, 120.0))
    body = {"diffs": [[0.1, 0.1, 0.0], [0.1, -0.1, 0.0]], "lat": [6.0, 6.0, 24.7]}
    r = client.post(f"/api/deltapdf/{SLUG}.delta_pdf/pair-signal", json=body)
    header, table, values = _decode_pair_signal(r.content)
    assert header["origin_radius"] == pytest.approx(0.75)
    at = [int((0 - t[0]) * t[4] * t[5] + (0 - t[1]) * t[5] + (0 - t[2])) for t in table]
    n0 = int(table[0, 3:].prod())
    # (0.6, 0.6, 0) Å is 0.6 Å long at 120° (inside the disk); (0.6, −0.6, 0) Å is 1.04 Å.
    assert np.isnan(values[at[0]]) and np.isfinite(values[n0 + at[1]])


def test_dpdf_bad_plane_400(dpdf_env):
    client, *_ = dpdf_env
    r = client.get(f"/api/deltapdf/{SLUG}.delta_pdf/slice", params={"plane": "hk"})
    assert r.status_code == 400


def test_dpdf_endpoint_rejects_hkl_volume(env):
    client, _ = env
    assert client.get(f"/api/deltapdf/{SLUG}.ringremoved/meta").status_code == 400


def test_hkl_endpoint_rejects_dpdf_volume(dpdf_env):
    client, *_ = dpdf_env
    assert client.get(f"/api/volumes/{SLUG}.delta_pdf/slice").status_code == 400


# ---------------------------------------------------------------------------
# back-FFT consistency endpoints
# ---------------------------------------------------------------------------
def test_consistency_meta_and_band(env):
    """Meta returns metrics + |Q| span; a sub-band limits the metric region."""
    client, _ = env
    full = client.get(f"/api/consistency/{SLUG}/meta")
    assert full.status_code == 200
    m = full.json()
    assert m["q_data_max"] > 0
    assert "kl" in m["planes"]
    assert m["metrics"]["q_band"] is None
    full_vox = m["metrics"]["n_voxels"]

    qmax = m["q_data_max"]
    banded = client.get(f"/api/consistency/{SLUG}/meta",
                        params={"q_min": qmax * 0.3, "q_max": qmax * 0.7})
    assert banded.status_code == 200
    mb = banded.json()
    assert mb["metrics"]["q_band"][0] == pytest.approx(qmax * 0.3)
    assert 0 < mb["metrics"]["n_voxels"] < full_vox   # the shell is a subset


def test_consistency_slice_envelope(env):
    client, _ = env
    r = client.get(f"/api/consistency/{SLUG}/slice",
                   params={"panel": "recon", "plane": "kl", "value": 0.0})
    assert r.status_code == 200
    header, data = _parse_envelope(r.content)
    assert data.shape == (header["ny"], header["nx"])
    assert header["x_label"] and header["y_label"]


def test_consistency_bad_panel_400(env):
    client, _ = env
    r = client.get(f"/api/consistency/{SLUG}/slice",
                   params={"panel": "nope", "plane": "kl"})
    assert r.status_code == 400


def test_consistency_unknown_dataset_404(env):
    client, _ = env
    assert client.get("/api/consistency/does-not-exist/meta").status_code == 404
    assert client.get("/api/consistency/does-not-exist/check").status_code == 404


def test_consistency_check_reads_saved_json(env, tmp_path):
    """The saved check is served as written (NaN → null), with no FFT."""
    client, _ = env
    r = client.get(f"/api/consistency/{SLUG}/check")
    assert r.status_code == 200
    assert r.json()["has_check"] is False
    assert r.json()["metrics"] is None

    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs",
                           proc_dir=tmp_path / "processed")
    paths.pdf_check_json.write_text(json.dumps({
        "pearson_r": 0.978, "normalized_rms": 0.21, "rms": 0.01,
        "n_voxels": 100, "per_plane_r": {"0": float("nan")},
        "crop_hkl": None, "q_band": None, "apodization": "none",
    }))
    body = client.get(f"/api/consistency/{SLUG}/check").json()
    assert body["has_check"] is True
    assert body["metrics"]["pearson_r"] == pytest.approx(0.978)
    assert body["metrics"]["per_plane_r"] == {"0": None}


def test_consistency_check_stale_when_older_than_dpdf(env, tmp_path):
    """A check older than the ΔPDF describes a ΔPDF that no longer exists."""
    import os

    client, _ = env
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs",
                           proc_dir=tmp_path / "processed")
    paths.pdf_check_json.write_text(json.dumps(
        {"pearson_r": 0.99, "normalized_rms": 0.1}))
    paths.delta_pdf.write_bytes(b"")
    t = paths.pdf_check_json.stat().st_mtime
    os.utime(paths.delta_pdf, (t + 10, t + 10))
    body = client.get(f"/api/consistency/{SLUG}/check").json()
    assert body["has_check"] is False
    assert body["metrics"] is None


# ---------------------------------------------------------------------------
# request → PipelineParams mapping
# ---------------------------------------------------------------------------
def test_build_params_punch_significance_override():
    """The significance gate defaults to 5σ; a value overrides it, 0 turns it off."""
    from nebula3d.server.params import build_params
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn

    def gate(**kw):
        req = PipelineRunRequest(dataset_id="x", params=StageParamsIn(**kw))
        return build_params(req).punch.min_significance

    assert gate() == 5.0
    assert gate(punch_min_significance=7.5) == 7.5
    assert gate(punch_min_significance=0) is None


def test_build_params_gate_off_falls_back_to_the_floors():
    """Integer nodes are judged by significance; with the gate off, by the floors."""
    from nebula3d.pipeline import bragg_remover
    from nebula3d.server.params import build_params
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn

    def punch(**kw):
        req = PipelineRunRequest(dataset_id="x", params=StageParamsIn(**kw))
        return build_params(req).punch

    assert punch().integer_detect == "significance"
    off = punch(punch_min_significance=0)
    assert off.integer_detect == "floors"
    bragg_remover(off)  # a valid remover: the floors need no gate


def test_build_params_punch_supercell_and_h_guard():
    """A supercell factor per axis (the others stay 1); an H guard, 0 = off."""
    from nebula3d.server.params import build_params
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn

    def punch(**kw):
        req = PipelineRunRequest(dataset_id="x", params=StageParamsIn(**kw))
        return build_params(req).punch

    assert punch().supercell == (1, 1, 1)
    assert punch().integer_h_guard_hkl == 0.12
    assert punch(punch_supercell_h=2, punch_supercell_k=2,
                 punch_supercell_l=2).supercell == (2, 2, 2)
    assert punch(punch_supercell_l=3).supercell == (1, 1, 3)
    assert punch(punch_h_guard=0.2).integer_h_guard_hkl == 0.2
    assert punch(punch_h_guard=0).integer_h_guard_hkl is None


def test_build_params_punch_tail_footprint():
    """The Tail-following footprint reaches the punch as "tail", the guard as
    set beside it: the punch turns the guard off where it cuts, only with no
    modulation declared (tests/test_punch_tail_footprint.py)."""
    from nebula3d.pipeline import bragg_remover
    from nebula3d.server.params import build_params
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn

    def params(**kw):
        return build_params(PipelineRunRequest(dataset_id="x", params=StageParamsIn(**kw)))

    tail = params(punch_footprint="tail")
    assert tail.punch.punch_footprint == "tail"
    assert tail.punch.integer_h_guard_hkl == 0.12 and tail.modulation is None
    assert bragg_remover(tail.punch).punch_footprint == "tail"  # a valid remover
    declared = params(punch_footprint="tail", modulation={"k": "1/3, 0, 0"}, punch_h_guard=0.2)
    assert declared.punch.integer_h_guard_hkl == 0.2 and declared.modulation is not None
    assert params().punch.punch_footprint == "own"


def test_build_params_flatten_model_overrides():
    """The flatten defaults to the model with no ion (a constant only); an ion
    adds its c·F(Q)² term, and "none" keeps the constant only."""
    from nebula3d.server.params import build_params
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn

    def flat(**kw):
        req = PipelineRunRequest(dataset_id="x", params=StageParamsIn(**kw))
        return build_params(req).flatten

    assert (flat().estimator, flat().ion) == ("model", None)
    assert flat(flatten_ion="Dy3+").ion == "Dy3+"
    assert flat(flatten_ion="none").ion is None
    assert flat(flatten_estimator="floor").estimator == "floor"


def test_build_params_ring_overrides():
    """Ring-removal overrides reach RingParams; omitted ones keep the defaults."""
    from nebula3d.pipeline import RingParams
    from nebula3d.server.routers.pipeline import build_params
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn

    defaults = build_params(PipelineRunRequest(dataset_id="x"))
    assert defaults.rings.n_patches == RingParams().n_patches
    assert defaults.rings.n_fourier == RingParams().n_fourier
    assert defaults.rings.slice_axis == RingParams().slice_axis

    overridden = build_params(PipelineRunRequest(
        dataset_id="x",
        params=StageParamsIn(rings_n_patches=48, rings_n_fourier=10,
                             rings_slice_axis="L"),
    ))
    assert overridden.rings.n_patches == 48
    assert overridden.rings.n_fourier == 10
    assert overridden.rings.slice_axis == "L"
    # ring model defaults to the stack-pooled sector model; the others are opt-in
    assert defaults.rings.ring_model == "pooled"
    parametric = build_params(PipelineRunRequest(
        dataset_id="x",
        params=StageParamsIn(rings_model="parametric", rings_ring_width=0.3,
                             rings_radial_mode="peaks"),
    ))
    assert parametric.rings.ring_model == "parametric"
    assert parametric.rings.ring_width == 0.3
    assert parametric.rings.ring_radial_mode == "peaks"
    # the parametric radial model defaults to the continuous rolling sweep
    assert defaults.rings.ring_radial_mode == "rolling"
    global_v2 = build_params(PipelineRunRequest(
        dataset_id="x",
        params=StageParamsIn(
            rings_model="global_v2",
            rings_global_material="aluminum",
            rings_global_subtraction="diagnose_only",
            rings_global_confidence_z=1.5,
            rings_global_angular_lmax=3,
            rings_global_min_snr=7.0,
        ),
    ))
    assert global_v2.rings.ring_model == "global_v2"
    assert global_v2.rings.global_material == "aluminum"
    assert global_v2.rings.global_subtraction == "diagnose_only"
    assert global_v2.rings.global_confidence_z == 1.5
    assert global_v2.rings.global_angular_lmax == 3
    assert global_v2.rings.global_min_snr == 7.0
    pooled = build_params(PipelineRunRequest(
        dataset_id="x",
        params=StageParamsIn(rings_model="pooled", rings_pooled_sectors=48,
                             rings_pooled_window_deg=7.5),
    ))
    assert pooled.rings.ring_model == "pooled"
    assert pooled.rings.pooled_sectors == 48
    assert pooled.rings.pooled_window_deg == 7.5
    # an unrelated stage keeps its default
    from nebula3d.pipeline import PunchParams
    assert overridden.punch.min_intensity == PunchParams().min_intensity


def test_build_params_punch_overrides():
    """Punch overrides reach PunchParams; per-axis radii fall back to defaults."""
    from nebula3d.pipeline import PunchParams
    from nebula3d.server.routers.pipeline import build_params
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn

    base = PunchParams()
    overridden = build_params(PipelineRunRequest(
        dataset_id="x",
        params=StageParamsIn(
            punch_mode="search",
            punch_margin=0.05,
            punch_phi_tail_hkl=0.3,
        ),
    )).punch

    assert overridden.mode == "search"
    assert overridden.margin == 0.05
    assert overridden.phi_tail_hkl == 0.3

    # omitting every punch field leaves PunchParams untouched
    defaults = build_params(PipelineRunRequest(dataset_id="x")).punch
    assert defaults.mode == base.mode
    assert defaults.punch_spherical_radii == base.punch_spherical_radii
    assert defaults.phi_tail_hkl == base.phi_tail_hkl
    # the per-peak spherical frame is the default (since 2026-06-27)
    assert defaults.punch_frame == "spherical"


def test_build_params_punch_search_floor_and_protected_planes():
    """The search floor and the legacy protected H planes reach the run; []
    turns the protection off, and bad values are refused. A request that
    leaves the protection unset declares nothing, the default (plan 4.15, P3)."""
    from nebula3d.pipeline import PunchParams, default_modulation
    from nebula3d.server.routers.pipeline import build_params
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn

    base = PunchParams()
    assert base.search_exclude_h_fractions is None  # the default is a declaration now

    def run(**kw):
        return build_params(PipelineRunRequest(dataset_id="x", params=StageParamsIn(**kw)))

    def punch(**kw):
        return run(**kw).punch

    p = punch(punch_search_floor=8.0, punch_search_protect_h=[],
              punch_search_protect_half_width=0.05)
    assert p.search_min_intensity == 8.0 and p.search_min_prominence == 8.0
    assert p.search_exclude_h_fractions is None
    assert p.search_exclude_h_half_width == 0.05
    assert punch(punch_search_protect_h=[0.5]).search_exclude_h_fractions == (0.5,)
    # unset fields keep the defaults: nothing declared, no legacy planes
    q = run()
    assert q.punch.search_exclude_h_fractions is None and q.modulation is None
    assert default_modulation() is None
    assert q.punch.search_min_intensity == base.search_min_intensity
    assert punch(punch_search_max_width_ratio=2.5).search_max_width_ratio == 2.5
    assert punch(punch_search_max_width_ratio=0).search_max_width_ratio is None  # 0 = off
    assert q.punch.search_max_width_ratio is None
    for bad in ({"punch_search_floor": 0.0}, {"punch_search_protect_h": [1.2]},
                {"punch_search_protect_half_width": -0.1},
                {"punch_search_max_width_ratio": 0.5}):
        with pytest.raises(ValueError):
            punch(**bad)


def test_build_params_reads_the_samples_modulation():
    """A request declares the sample's modulation as Modulation.parse reads
    it; "none" declares none; with the legacy fields as well it is refused."""
    from nebula3d.modulation import Modulation
    from nebula3d.server.routers.pipeline import build_params
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn

    def run(**kw):
        return build_params(PipelineRunRequest(dataset_id="x", params=StageParamsIn(**kw)))

    declared = {"k": "1/5, 0, 1/2", "order": "2", "form": "points", "half_width": "0.06"}
    assert run(modulation=declared).modulation == Modulation.parse(declared)
    assert run(modulation="0, 0, 1/2").modulation == Modulation.parse("0, 0, 1/2")
    assert run(modulation="none").modulation is None
    assert run(modulation={"k": ""}).modulation is None
    with pytest.raises(ValueError, match="not both"):
        run(modulation="none", punch_search_protect_h=[0.5])
    with pytest.raises(ValueError, match="choose 'points' or 'planes'"):
        run(modulation={"k": "1/5, 0, 0", "form": "rods"})


@pytest.mark.parametrize("legacy", [
    {}, {"punch_search_protect_h": []}, {"punch_search_protect_h": [0.25]},
    {"punch_search_protect_h": [0.5], "punch_search_protect_half_width": 0.05},
    {"punch_search_protect_half_width": 0.05}, {"punch_search_protect_half_width": 0.0},
    {"punch_search_protect_h": [], "punch_search_protect_half_width": 0.05},
    {"punch_search_protect_h": [0.3333, 0.6667], "punch_search_protect_half_width": 0.08},
], ids=lambda kw: ",".join(f"{k[21:]}={v}" for k, v in kw.items()) or "none")
def test_a_request_with_the_legacy_planes_protects_what_they_name(legacy):
    """A console that knows only the legacy fields: the voxels the search
    leaves alone are the H fractions it names, ± its half width (0.08 when it
    names none), voxel for voxel, on 6/m data too. Over the default, which
    declares nothing since P3: a request that names no fractions, a half width
    alone among them, protects nothing."""
    from nebula3d.analysis.bragg import BraggRemover
    from nebula3d.pipeline import bragg_remover
    from nebula3d.server.routers.pipeline import build_params
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn
    from nebula3d.symmetry import GridSymmetry, parse_symmetry_ops
    from tests.test_symmetry import SIX_M, _hex_volume

    vol = _hex_volume()
    gs = GridSymmetry.for_volume(vol, parse_symmetry_ops(SIX_M))
    fractions = legacy.get("punch_search_protect_h", ())
    half = legacy.get("punch_search_protect_half_width", 0.08)
    old = BraggRemover(search_exclude_h_fractions=tuple(fractions) or None,
                       search_exclude_h_half_width=half, symmetry_ops=gs.ops)
    p = build_params(PipelineRunRequest(dataset_id="x", params=StageParamsIn(**legacy)))
    new = dataclasses.replace(bragg_remover(p.punch), symmetry_ops=gs.ops,
                              search_protect=p.modulation)
    np.testing.assert_array_equal(np.broadcast_to(new._search_excluded_mask(vol), vol.shape),
                                  np.broadcast_to(old._search_excluded_h_mask(vol), vol.shape))


def _labels_dataset(tmp_path, record):
    """A dataset whose punch stage is on disk with a record of what its search
    left alone (*record*: the profile's ``modulation``, or None for none)."""
    (tmp_path / "raw").mkdir(parents=True)
    proc = tmp_path / "processed"
    proc.mkdir()
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs", proc_dir=proc)
    vol = HKLVolume.from_arrays(np.ones((61, 21, 11)), (-3, 3), (-1, 1), (-1, 1), ub_matrix=UB)
    nebula3d.save(vol, paths.ringremoved)
    nebula3d.save(vol, paths.braggpunched)
    profile = {"schema_version": 1, "n_peaks": 0, "peaks": []}
    if record is not None:
        profile["modulation"] = record
    paths.bragg_profile_json.write_text(json.dumps(profile), encoding="utf-8")
    vol_mod.clear_cache()
    return TestClient(create_app(ServerConfig(data_root=tmp_path))), vol


def test_modulation_labels_follow_the_runs_record(tmp_path):
    """A slice's labels are the positions the run's search left alone, read
    from the punch's record (its declaration, cell and symmetry), voxel for
    voxel as the punch's own mask; the legend names them."""
    from nebula3d.modulation import Modulation

    declared = Modulation.parse({"k": "1/3, 0, 0", "form": "planes"})
    record = {"declared": declared.to_json(), "cell": [1, 1, 1], "symmetry_ops": None,
              "legacy": None, "bunching": None}
    client, vol = _labels_dataset(tmp_path / "declared", record)
    r = client.get(f"/api/modulation/{SLUG}/labels", params={"plane": "hk", "value": 0.0})
    assert r.status_code == 200 and r.headers["content-type"] == "application/octet-stream"
    header, labels = _parse_envelope(r.content)
    assert header["recorded"] is True and header["declared"] == declared.to_json()
    assert [p["label"] for p in header["legend"]] == ["H ≡ 1/3 (mod 1)", "H ≡ 2/3 (mod 1)"]
    mask = np.broadcast_to(declared.mask(vol), vol.shape)
    il = int(np.argmin(np.abs(vol.l_axis)))
    np.testing.assert_array_equal(labels.T > 0, mask[:, :, il])  # "hk": H across, K down
    assert set(np.unique(labels)) == {0.0, 1.0, 2.0}
    assert header["x_axis"] == vol.h_axis.tolist() and header["cut_label"] == "L = 0 r.l.u."
    # A run that protected the legacy planes: they are labelled the same way.
    legacy = {"declared": None, "cell": [1, 1, 1], "symmetry_ops": None,
              "legacy": {"h_centers": None, "h_fractions": [0.6667], "half_width": 0.08},
              "bunching": None}
    client, _ = _labels_dataset(tmp_path / "legacy", legacy)
    header, labels = _parse_envelope(client.get(f"/api/modulation/{SLUG}/labels").content)
    assert [p["label"] for p in header["legend"]] == ["H ≡ 0.6667 (mod 1)"]
    covered = vol.h_axis[np.any(labels.T > 0, axis=1)]
    assert sorted({round(float(h) % 1, 2) for h in covered}) == [0.6, 0.7]  # 0.6667 ± 0.08
    # A record written before the punch kept one: no labels, and it says so.
    client, _ = _labels_dataset(tmp_path / "old", None)
    header, labels = _parse_envelope(client.get(f"/api/modulation/{SLUG}/labels").content)
    assert header["recorded"] is False and header["legend"] == [] and not labels.any()
    assert client.get(f"/api/modulation/{SLUG}/labels", params={"plane": "xy"}).status_code == 400
    assert client.get("/api/modulation/nope/labels").status_code == 404


def test_modulation_labels_read_the_record_once_per_version(tmp_path):
    """The punch's record is tens of MB on a large volume and a check asks
    for three planes' labels at once: it is parsed once while it stands, and
    again when the file changes."""
    import os

    from nebula3d.modulation import Modulation
    from nebula3d.server import modulation as mod_mod

    def record(k):
        return {"declared": Modulation.parse({"k": k, "form": "planes"}).to_json(),
                "cell": [1, 1, 1], "symmetry_ops": None, "legacy": None, "bunching": None}

    client, _ = _labels_dataset(tmp_path, record("1/3, 0, 0"))
    profile = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs",
                             proc_dir=tmp_path / "processed").bragg_profile_json
    mod_mod._recorded_modulation.cache_clear()

    def reads():
        return mod_mod._recorded_modulation.cache_info().misses

    def legend(plane):
        r = client.get(f"/api/modulation/{SLUG}/labels", params={"plane": plane})
        return [p["label"] for p in _parse_envelope(r.content)[0]["legend"]]

    assert [legend(p) for p in ("hk", "hl", "kl")] == [["H ≡ 1/3 (mod 1)", "H ≡ 2/3 (mod 1)"]] * 3
    assert reads() == 1
    saved = json.loads(profile.read_text(encoding="utf-8"))
    saved["modulation"] = record("1/4, 0, 0")
    stamp = os.stat(profile).st_mtime + 5
    profile.write_text(json.dumps(saved), encoding="utf-8")
    os.utime(profile, (stamp, stamp))
    assert legend("hk")[0] == "H ≡ 1/4 (mod 1)"
    assert reads() == 2


def test_modulation_labels_need_a_punch_record(env):
    client, _ = env
    r = client.get(f"/api/modulation/{SLUG}/labels")
    assert r.status_code == 404 and "no punch record" in r.json()["detail"]


def test_modulation_check_says_what_a_declaration_protects(env):
    """Before a run: what a declaration protects, or what is wrong with it.
    Absent, it is the pipeline's default, which declares nothing since P3; and
    "none", nothing."""
    client, _ = env

    def check(**body):
        r = client.post("/api/modulation/check", json=body)
        assert r.status_code == 200
        return r.json()

    default = check()
    assert default["ok"] and default["default"] and default["declared"] is None
    assert default["positions"] == [] and default["description"] == (
        "no modulation declared: the punch's search leaves no position alone")
    thirds = check(modulation={"k": "1/3, 0, 0", "form": "planes"})
    assert thirds["ok"] and not thirds["default"] and thirds["declared"]["form"] == "planes"
    assert thirds["description"].startswith("k = (1/3, 0, 0), m = 1, as planes")
    none = check(modulation="none")
    assert none["ok"] and none["declared"] is None and none["positions"] == []
    points = check(modulation={"k": "0.2, 0, 1/2", "order": 2}, symmetry_ops="h+k,-h,l; h,k,-l")
    assert points["ok"] and points["declared"]["k"] == [["1/5", "0", "1/2"]]
    assert len(points["positions"]) == 12
    assert points["positions"][0]["vector"] == ["1/5", "0", "1/2"]
    assert points["positions"][0]["coordinate"] is None
    doubled = check(modulation={"k": "1/3, 0, 0", "form": "planes"}, cell=[2, 1, 1])
    assert [p["label"] for p in doubled["positions"]] == ["H ≡ 1/3 (mod 2)", "H ≡ 5/3 (mod 2)"]
    not_a_symmetry = [[[2, 0, 0], [0, 1, 0], [0, 0, 1]]]
    for body, says in (({"modulation": "1/3, 0"}, "three components"),
                       ({"modulation": "1/3,0,0", "cell": [0, 1, 1]}, "three positive integers"),
                       ({"modulation": "1/3,0,0", "symmetry_ops": not_a_symmetry},
                        "not a lattice symmetry")):
        bad = check(**body)
        assert not bad["ok"] and says in bad["error"] and bad["positions"] == []


def test_build_params_stage_switches():
    """The cleanup stages' switches reach PipelineParams: unset, on; false,
    off. The flatten's is the request's flatten_enabled."""
    from nebula3d.server.params import build_params
    from nebula3d.server.schemas import PipelineRunRequest

    def switches(**req):
        p = build_params(PipelineRunRequest(dataset_id="x", **req))
        return (p.rings_enabled, p.punch_enabled, p.backfill_enabled, p.flatten_enabled)

    assert switches() == (True, True, True, True)
    # the page's request, as the server parses its JSON
    assert switches(params={"rings_enabled": False, "punch_enabled": True,
                            "backfill_enabled": True}) == (False, True, True, True)
    assert switches(params={"punch_enabled": False}) == (True, False, True, True)
    assert switches(params={"backfill_enabled": False}) == (True, True, False, True)
    assert switches(flatten_enabled=False,
                    params={"rings_enabled": True}) == (True, True, True, False)


def test_build_params_flatten_q2_and_fit_range():
    """The b·Q² term and the fit range's end reach FlattenParams; a fit range
    ending before it starts is refused."""
    from nebula3d.pipeline import FlattenParams
    from nebula3d.server.routers.pipeline import build_params
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn

    def flat(**kw):
        return build_params(PipelineRunRequest(dataset_id="x", params=StageParamsIn(**kw))).flatten

    base = FlattenParams()
    assert not base.q2_term
    f = flat(flatten_q2=True, flatten_fit_q_max=16.0)
    assert f.q2_term and f.fit_q_range == (base.fit_q_range[0], 16.0)
    assert flat().fit_q_range == base.fit_q_range
    with pytest.raises(ValueError):
        flat(flatten_fit_q_max=0.5)


def test_build_params_qspace_punch_overrides():
    """Q-space punch overrides (frame + isotropic / per-axis radii) reach PunchParams."""
    from nebula3d.pipeline import PunchParams
    from nebula3d.server.routers.pipeline import build_params
    from nebula3d.server.schemas import PipelineRunRequest, StageParamsIn

    base = PunchParams()
    iso = build_params(PipelineRunRequest(
        dataset_id="x",
        params=StageParamsIn(punch_frame="q", punch_q_radius=0.1),
    )).punch
    assert iso.punch_frame == "q"
    assert iso.punch_q_radius == 0.1

    # per-axis: a and c overridden, b falls back to the default punch_q_radii
    anis = build_params(PipelineRunRequest(
        dataset_id="x",
        params=StageParamsIn(punch_frame="q",
                             punch_q_radius_a=0.08, punch_q_radius_c=0.2),
    )).punch
    assert anis.punch_q_radii == (0.08, base.punch_q_radii[1], 0.2)

    # spherical is the default frame; the q radii remain available for frame="q"
    assert base.punch_frame == "spherical"
    assert base.punch_q_radii == (0.097, 0.072, 0.115)
    assert base.punch_spherical_radii == (0.097, 0.072, 0.115)

    # spherical-frame radii overrides reach PunchParams (rρ, rθ overridden;
    # rφ falls back to the default spherical radii)
    sph = build_params(PipelineRunRequest(
        dataset_id="x",
        params=StageParamsIn(punch_frame="spherical",
                             punch_spherical_radius_rho=0.13,
                             punch_spherical_radius_theta=0.05),
    )).punch
    assert sph.punch_frame == "spherical"
    assert sph.punch_spherical_radii == (0.13, 0.05, base.punch_spherical_radii[2])

    # Covariance-fit constraints toggle (the fit itself is always on)
    cov = build_params(PipelineRunRequest(
        dataset_id="x",
        params=StageParamsIn(punch_fit_unconstrained=True),
    )).punch
    assert cov.integer_fit_unconstrained is True
    assert base.integer_optimize_shape is True
    assert base.integer_fit_unconstrained is False


# ---------------------------------------------------------------------------
# pipeline job execution (real worker process)
# ---------------------------------------------------------------------------
def test_job_manager_runs_pipeline_in_process(tmp_path):
    import time

    from nebula3d.pipeline import DeltaPdfParams, PipelineParams, pipeline_paths
    from nebula3d.server.jobs import JobManager

    proc = tmp_path / "processed"
    proc.mkdir()
    inp = tmp_path / "s.nxs"
    paths = pipeline_paths(inp, proc_dir=proc)

    # seed a punched volume so backfill → flatten → pdf can run without the slow
    # ring/punch stages (and without a real Mantid .nxs).
    rng = np.random.default_rng(0)
    shape = (17, 17, 17)
    vol = HKLVolume.from_arrays(
        np.abs(rng.normal(1.0, 0.2, shape)), (-3, 3), (-3, 3), (-3, 3), ub_matrix=UB)
    for idx in [(8, 8, 8), (7, 8, 9)]:
        vol.data[idx] = -9.0
        vol.mask[idx] = False
    nebula3d.save(vol, paths.braggpunched)

    params = PipelineParams(
        delta_pdf=DeltaPdfParams(apodization="hann", zero_pad=False, crop_hkl=None))
    job = JobManager().start(inp, params, proc_dir=proc,
                             stages=("backfill", "flatten", "pdf"))

    deadline = time.time() + 120
    while job.status == "running" and time.time() < deadline:
        time.sleep(0.2)

    assert job.status == "done", (job.status, job.error)
    assert paths.delta_pdf.exists()
    stages_done = {e["stage"] for e in job.events if e.get("status") == "done"}
    assert {"backfill", "flatten", "pdf"} <= stages_done


class _EndedWorker:
    """A worker process that has already exited, as the drain sees it."""

    def __init__(self, exitcode):
        self.exitcode = exitcode

    def is_alive(self):
        return False


def _drained(monkeypatch, process, queued=(), status="running"):
    import queue

    from nebula3d.server import jobs as jobs_mod

    monkeypatch.setattr(jobs_mod, "_POLL_S", 0.01)
    q: queue.Queue = queue.Queue()
    for ev in queued:
        q.put(ev)
    job = jobs_mod.Job(id="j", input_name="s.nxs", status=status, _process=process)
    jobs_mod.JobManager()._drain(job, q)
    return job


def test_job_fails_when_its_worker_dies_without_a_word(monkeypatch):
    # A worker the OS kills (the OOM killer) puts neither done nor error: the
    # job must end, or its page and the Pilot's run wait on it forever.
    job = _drained(monkeypatch, _EndedWorker(-9),
                   queued=[{"type": "progress", "stage": "rings", "status": "start"}])
    assert job.status == "error"
    assert "killed (signal 9)" in job.error and "memory" in job.error
    assert len(job.events) == 1  # what it ran stays in the log

    crashed = _drained(monkeypatch, _EndedWorker(1))
    assert crashed.status == "error" and "exited with code 1" in crashed.error


def test_job_keeps_the_last_word_its_worker_put_before_exiting(monkeypatch):
    # A worker that ended normally: its done (or error) is still read, never
    # mistaken for a silent death.
    done = _drained(monkeypatch, _EndedWorker(0), queued=[{"type": "done"}])
    assert (done.status, done.error) == ("done", None)
    failed = _drained(monkeypatch, _EndedWorker(0),
                      queued=[{"type": "error", "message": "ValueError: bad"}])
    assert (failed.status, failed.error) == ("error", "ValueError: bad")
    # A cancelled job's terminated worker leaves it cancelled.
    cancelled = _drained(monkeypatch, _EndedWorker(-15), status="cancelled")
    assert (cancelled.status, cancelled.error) == ("cancelled", None)


def test_job_manager_reports_a_killed_worker(tmp_path):
    import os
    import signal
    import time

    from nebula3d.pipeline import PipelineParams
    from nebula3d.server.jobs import JobManager

    if not hasattr(signal, "SIGKILL"):
        pytest.skip("no SIGKILL on this platform")
    inp = tmp_path / "s.nxs"
    vol = HKLVolume.from_arrays(np.ones((9, 9, 9)), (-1, 1), (-1, 1), (-1, 1), ub_matrix=UB)
    nebula3d.save(vol, inp)
    job = JobManager().start(inp, PipelineParams(), proc_dir=tmp_path / "processed")
    os.kill(job._process.pid, signal.SIGKILL)  # what the OOM killer does

    deadline = time.time() + 20
    while job.status == "running" and time.time() < deadline:
        time.sleep(0.1)
    assert job.status == "error", job.snapshot()
    assert "killed (signal 9)" in job.error


def write_flatten_stages(root, settings=None):
    """A dataset under *root* whose backfilled and flattened stages exist:
    a uniform diffuse on a constant and a Q² pedestal, flattened as the
    pipeline's flatten stage writes it (constant only by default, so the Q²
    stays; its *settings* recorded).  Returns both volumes."""
    import dataclasses

    from nebula3d.pipeline import FlattenParams, _write_flatten_settings, flatten

    settings = settings or FlattenParams()
    rng = np.random.default_rng(11)
    filled = HKLVolume.from_arrays(np.zeros((33, 35, 37)), (-3, 3), (-3, 3), (-3, 3),
                                   ub_matrix=UB)
    q = filled.q_magnitude()
    filled.data[...] = 0.5 + 0.03 * q ** 2 + 0.2 * rng.random(q.shape)
    filled.mask &= q < 4.5
    # A copy: in low-memory mode the flatten subtracts in place over its input.
    flat = flatten(dataclasses.replace(filled, data=filled.data.copy()), settings)
    for name in ("raw", "processed"):
        (root / name).mkdir(exist_ok=True)
    paths = pipeline_paths(root / "raw" / f"{STEM}.nxs", proc_dir=root / "processed")
    nebula3d.save(filled, paths.ringremoved)
    nebula3d.save(filled, paths.backfilled)
    nebula3d.save(flat, paths.flattened)
    _write_flatten_settings(paths.flattened, settings)
    return filled, flat


def test_volume_shell_floors(tmp_path, monkeypatch):
    """/shell-floors: the flattened stage's floors over the whole volume, its
    input's on the same shells (the flatten's own levels) and the level."""
    from nebula3d.preprocessing import flatten_radial_background, shell_floors

    monkeypatch.delenv("NEBULA3D_LOW_MEMORY", raising=False)  # whatever ran before
    filled, flat = write_flatten_stages(tmp_path)
    vol_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    r = client.get(f"/api/volumes/{SLUG}.flattened/shell-floors")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == f"{SLUG}.flattened" and body["before_id"] == f"{SLUG}.backfilled"
    assert (body["q_step"], body["percentile"], body["min_count"]) == (0.05, 25.0, 20)
    assert body["flatten"]["fit_q_range"] == [0.8, 10.0] and body["flatten"]["q2_term"] is False
    want = shell_floors(flat, before=filled)

    def listed(a):
        return [None if not np.isfinite(x) else float(x) for x in a]

    assert body["floors"] == listed(want.floors)
    assert body["floors_before"] == listed(flatten_radial_background(filled).raw_levels)
    assert body["medians_before"] == listed(want.medians_before)
    assert body["counts"] == want.counts.tolist() and body["totals"] == want.totals.tolist()
    assert len(body["q_edges"]) == len(body["centres"]) + 1 == want.centres.size + 1
    assert body["level"] == float(want.level)
    # The flatten took the constant: the floors after it rise with the Q².
    floors = [f for f in body["floors"] if f is not None]
    assert floors[-1] - floors[0] > 0.3
    # Another stage alone, and the settings as asked.
    alone = client.get(f"/api/volumes/{SLUG}.backfilled/shell-floors",
                       params={"percentile": 10, "q_step": 0.1, "min_count": 5}).json()
    assert alone["before_id"] is None and alone["floors_before"] is None
    assert (alone["q_step"], alone["percentile"], alone["min_count"]) == (0.1, 10.0, 5)
    assert alone["level_count"] == int((filled.mask & np.isfinite(filled.data)).sum())
    assert alone["flatten"] is None  # the backfilled stage records no flatten
    for bad in ({"percentile": 101}, {"q_step": 0}, {"min_count": 0}, {"q_step": 1e-5}):
        assert client.get(f"/api/volumes/{SLUG}.flattened/shell-floors",
                          params=bad).status_code == 422
    assert client.get("/api/volumes/nope.flattened/shell-floors").status_code == 404


def test_volume_meta_gives_the_settings_the_flatten_recorded(tmp_path, monkeypatch):
    """The flattened stage's meta carries what made the file (the Pilot judges
    the flatten over the run's own fit range and percentile with it); a stage
    the flatten did not write carries none."""
    from nebula3d.pipeline import FlattenParams

    monkeypatch.delenv("NEBULA3D_LOW_MEMORY", raising=False)  # whatever ran before
    run = FlattenParams(floor_percentile=20.0, fit_q_range=(1.0, 4.0))
    write_flatten_stages(tmp_path, run)
    vol_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    flat = client.get(f"/api/volumes/{SLUG}.flattened/meta").json()
    assert flat["flatten_settings"]["fit_q_range"] == [1.0, 4.0]
    assert flat["flatten_settings"]["floor_percentile"] == 20.0
    assert flat["flatten_settings"] == client.get(
        f"/api/volumes/{SLUG}.flattened/shell-floors").json()["flatten"]
    for stage in ("ringremoved", "backfilled"):
        assert client.get(f"/api/volumes/{SLUG}.{stage}/meta").json()["flatten_settings"] is None


def test_volume_shell_floors_take_the_runs_own_settings(tmp_path, monkeypatch):
    """A flattened stage is measured with the settings its flatten recorded,
    here the 20th percentile, so the input's floors are that flatten's own
    levels; a setting asked for wins, and a stage without them takes the
    flatten's defaults."""
    from nebula3d.pipeline import FlattenParams
    from nebula3d.preprocessing import flatten_radial_background

    monkeypatch.delenv("NEBULA3D_LOW_MEMORY", raising=False)  # whatever ran before
    run = FlattenParams(floor_percentile=20.0, q2_term=True, fit_q_range=(1.0, 4.0))
    filled, _flat = write_flatten_stages(tmp_path, run)
    vol_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    body = client.get(f"/api/volumes/{SLUG}.flattened/shell-floors").json()
    assert body["percentile"] == 20.0
    assert body["flatten"]["floor_percentile"] == 20.0
    assert body["flatten"]["fit_q_range"] == [1.0, 4.0] and body["flatten"]["q2_term"] is True
    levels = flatten_radial_background(filled, floor_percentile=20.0).raw_levels
    assert body["floors_before"] == [None if not np.isfinite(x) else float(x) for x in levels]
    asked = client.get(f"/api/volumes/{SLUG}.flattened/shell-floors",
                       params={"percentile": 25}).json()
    assert asked["percentile"] == 25.0 and asked["flatten"] == body["flatten"]
    alone = client.get(f"/api/volumes/{SLUG}.backfilled/shell-floors").json()
    assert alone["percentile"] == 25.0 and alone["flatten"] is None


def write_texture_stages(root, record=True, node_test=None, **lattice):
    """A dataset under *root* whose punched and backfilled stages exist:
    holes punched on a lattice of nodes and filled as
    ``tests.test_fill_texture._lattice(**lattice)`` builds them, the punch's
    record written into the punched stage unless *record* is False (a file
    from before the punch recorded its holes), and with *node_test* (its node
    test's record, ``pipeline._node_test_record``) the punch's profile JSON
    holding it.  Returns the lattice."""
    import dataclasses
    import json

    from nebula3d.pipeline import _write_punched
    from tests.test_fill_texture import _lattice

    lat = _lattice(**lattice)
    for name in ("raw", "processed"):
        (root / name).mkdir(exist_ok=True)
    paths = pipeline_paths(root / "raw" / f"{STEM}.nxs", proc_dir=root / "processed")
    nebula3d.save(dataclasses.replace(lat.punched, mask=np.ones(lat.record.shape, bool)),
                  paths.ringremoved)
    nebula3d.save(lat.punched, paths.braggpunched)
    if record:
        _write_punched(paths.braggpunched, lat.record)
    if node_test is not None:
        paths.bragg_profile_json.write_text(
            json.dumps({"schema_version": 1, "peaks": [], "node_test": node_test}),
            encoding="utf-8")
    nebula3d.save(lat.filled, paths.backfilled)
    return lat


def test_volume_texture(tmp_path, monkeypatch):
    """/texture: the backfilled stage's fills against the punched stage's
    holes, read from the punch's record, judged by texture.ts's rule with
    their 3-D rims: fill_texture's numbers, the holes farthest outside their
    range listed first, the rule's limits as asked."""
    from nebula3d.analysis import fill_texture

    monkeypatch.delenv("NEBULA3D_LOW_MEMORY", raising=False)  # whatever ran before
    lat = write_texture_stages(tmp_path, n=61, bias=0.5, share=0.8)
    vol_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    url = f"/api/volumes/{SLUG}.backfilled/texture"
    r = client.get(url)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == f"{SLUG}.backfilled" and body["punched_id"] == f"{SLUG}.braggpunched"
    assert body["holes_from"] == "punch_record" and (body["rim"], body["min_rim"]) == (4, 8)
    assert ((body["min_sigma"], body["one_way"], body["min_holes"], body["floor"])
            == (0.5, 0.75, 5, 0.2))
    want = fill_texture(lat.punched, lat.filled, punch_record=lat.record)
    for name in ("n_holes", "n_judged", "judged", "median_fill_bias_sigma",
                 "median_fill_bias_level", "above_fraction", "below_fraction",
                 "above_floor_fraction", "below_floor_fraction", "systematic_fill_bias"):
        assert body[name] == getattr(want, name), name
    assert body["n_holes"] == 27 and body["systematic_fill_bias"]
    # The 20 holes farthest outside their range, in units of their level.
    rows = body["holes"]
    assert len(rows) == 20
    sizes = [abs(row["bias_level"]) for row in rows]
    assert sizes == sorted(sizes, reverse=True) and sizes[-1] > 0.45
    h = want.holes
    for row in rows:
        i = row["index"]
        assert row["centre_hkl"] == [round(float(v), 6) for v in h.centre_hkl[i]]
        assert (row["voxels"], row["rim_voxels"]) == (int(h.voxels[i]), int(h.rim_voxels[i]))
        for name in ("fill", "level", "sigma", "slope", "edge", "peaked", "bias",
                     "bias_sigma", "bias_level"):
            assert row[name] == float(getattr(h, name)[i]), name
        assert row["not_judged"] is None
    # Every hole, none, and the rule's limits as asked.
    assert len(client.get(url, params={"limit": 1000}).json()["holes"]) == 27
    assert client.get(url, params={"limit": 0}).json()["holes"] == []
    high = client.get(url, params={"floor": 0.6, "one_way": 0.5, "min_holes": 3}).json()
    assert (high["floor"], high["one_way"], high["min_holes"]) == (0.6, 0.5, 3)
    assert not high["systematic_fill_bias"]                   # the median is half the level
    assert high["median_fill_bias_level"] == body["median_fill_bias_level"]
    for bad in ({"limit": -1}, {"limit": 100_001}, {"one_way": 1.5}, {"min_holes": 0},
                {"floor": -0.1}, {"min_sigma": -1}, {"floor": "inf"}):
        assert client.get(url, params=bad).status_code == 422, bad
    assert client.get(f"/api/volumes/{SLUG}.braggpunched/texture").status_code == 400
    assert client.get("/api/volumes/nope.backfilled/texture").status_code == 404


@pytest.mark.parametrize("voxel_q, judged", [(0.1611, False), (0.0806, True)])
def test_volume_texture_reads_the_punchs_node_test(tmp_path, monkeypatch, voxel_q, judged):
    """/texture where the punch's record (its profile JSON) holds its node
    test: on a grid too coarse for the test (a voxel over the 0.1433 Å⁻¹ its
    shell needs, so the record carries the notice) the fills, half the level
    high in 80 % of the holes, are not judged, the reason given, and measured
    as without it; on a fine grid with a few nodes under the floor (the notice
    None) they are judged as before (G3)."""
    from nebula3d.analysis.bragg_fill_texture import NODE_TEST_TOO_COARSE
    from nebula3d.pipeline import _node_test_record

    monkeypatch.delenv("NEBULA3D_LOW_MEMORY", raising=False)  # whatever ran before
    node_test = _node_test_record({"examined": 92, "under_floor": 88, "min_voxels": 8,
                                   "voxel_q": voxel_q, "needs_q": 0.1433,
                                   "left_to_search": True})
    assert (node_test["notice"] is None) is judged
    write_texture_stages(tmp_path, node_test=node_test, n=61, bias=0.5, share=0.8)
    vol_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    body = client.get(f"/api/volumes/{SLUG}.backfilled/texture").json()
    assert body["holes_from"] == "punch_record" and body["n_holes"] == body["n_judged"] == 27
    assert body["median_fill_bias_level"] == pytest.approx(0.5, abs=0.02)
    assert body["above_floor_fraction"] == pytest.approx(0.8, abs=0.02)
    if judged:
        assert (body["judged"], body["systematic_fill_bias"], body["not_judged"]) == (
            True, True, None)
    else:
        assert (body["judged"], body["systematic_fill_bias"], body["not_judged"]) == (
            False, False, NODE_TEST_TOO_COARSE)
        assert body["not_judged"] == (
            "grid too coarse (the punch's node test could not resolve the holes at this grid)")


def test_volume_texture_without_a_punch_record(tmp_path, monkeypatch):
    """A punched stage written before the punch recorded its holes: they are
    texture.ts's own (unmeasured when punched, measured when filled), the
    same holes here; without the punched stage there is nothing to read."""
    monkeypatch.delenv("NEBULA3D_LOW_MEMORY", raising=False)  # whatever ran before
    write_texture_stages(tmp_path, record=False, n=61, bias=0.5, share=0.8)
    vol_mod.clear_cache()
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    url = f"/api/volumes/{SLUG}.backfilled/texture"
    body = client.get(url).json()
    assert body["holes_from"] == "masks" and body["n_holes"] == 27
    assert body["systematic_fill_bias"]
    assert body["above_floor_fraction"] == pytest.approx(0.8, abs=0.02)
    paths = pipeline_paths(tmp_path / "raw" / f"{STEM}.nxs", proc_dir=tmp_path / "processed")
    paths.braggpunched.unlink()
    assert client.get(url).status_code == 404
