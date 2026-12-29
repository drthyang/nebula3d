# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The correlation-length fit as the page asks for it: the server's route
(``POST /api/deltapdf/{id}/correlation-lengths``) and the browser build's
bridge call give :func:`nebula3d.analysis.correlation_length.correlation_lengths`'
result for the ΔPDF file, grouped by the symmetry the dataset declares.

The volumes are constructed ones (tests/test_correlation_length.py): lengths
of 12, 6 and 3 Å planted on an orthorhombic cell.
"""

from __future__ import annotations

import json
from pathlib import Path

import h5py
import numpy as np
import pytest
from fastapi.testclient import TestClient

from nebula3d import webbridge
from nebula3d.analysis.correlation_length import correlation_lengths
from nebula3d.io import save_delta_pdf
from nebula3d.pipeline import pipeline_paths
from nebula3d.server import deltapdf as dpdf_mod
from nebula3d.server.app import create_app
from nebula3d.server.config import ServerConfig
from nebula3d.symmetry import parse_symmetry_ops
from nebula3d.utils import ub_from_lattice
from tests.test_correlation_length import CELL, MMM, ORTHO, XI, _orthorhombic

STEM = "sample_ortho"
VID = "sample-ortho.delta_pdf"
URL = f"/api/deltapdf/{VID}/correlation-lengths"


def write_decay_dataset(root: Path, data: np.ndarray, axes: list[np.ndarray],
                        symmetry: tuple[str, str] | None = ("mmm", MMM),
                        stem: str = STEM, cell: tuple[float, ...] = CELL,
                        angles: tuple[float, ...] = ORTHO) -> None:
    """A data root of one dataset: a raw file that declares *symmetry* (None:
    nothing) on the cell (the orthorhombic one), and *data* as its ΔPDF."""
    (root / "raw").mkdir(parents=True, exist_ok=True)
    (root / "processed").mkdir(parents=True, exist_ok=True)
    paths = pipeline_paths(root / "raw" / f"{stem}.nxs", proc_dir=root / "processed")
    ub = ub_from_lattice(*cell, *angles)
    with h5py.File(paths.input, "w") as f:
        entry = f.create_group("entry")
        for name in ("h_axis", "k_axis", "l_axis"):
            entry[name] = np.linspace(-2.0, 2.0, 9)
        entry["data"] = np.ones((9, 9, 9))
        entry["ub_matrix"] = ub
        if symmetry is not None:
            entry.attrs["symmetry"], entry.attrs["symmetry_ops"] = symmetry
    save_delta_pdf(paths.delta_pdf, data, *axes, ub_matrix=ub, logs={"q_max": 12.0})


@pytest.fixture
def decay_root(tmp_path):
    data, axes = _orthorhombic()
    write_decay_dataset(tmp_path, data, axes)
    return tmp_path


def test_the_route_returns_the_fit_of_the_file_under_its_declared_symmetry(decay_root):
    data, axes = _orthorhombic()
    client = TestClient(create_app(ServerConfig(data_root=decay_root)))
    r = client.post(URL, json={"n_boot": 30})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["id"] == VID and out["refused"] is None
    assert out["lat"] == pytest.approx(CELL, rel=1e-6)  # the ΔPDF's own cell
    fit = out["fit"]
    want = correlation_lengths(data, *axes, ORTHO, CELL, n_boot=30,
                               symmetry_ops=parse_symmetry_ops(MMM), symmetry_label="mmm")
    assert fit["xi_axes"] == pytest.approx(want.xi_axes, abs=1e-3)
    assert fit["xi_axes"] == pytest.approx(XI, rel=0.03)  # the planted lengths
    assert fit["xi_axes_low"] == pytest.approx(want.xi_axes_low, abs=1e-3)
    assert fit["xi_axes_high"] == pytest.approx(want.xi_axes_high, abs=1e-3)
    assert fit["grouped_by"] == want.grouped_by and "mmm" in fit["grouped_by"]
    assert fit["free_components"] == 3 and fit["n_boot"] == want.n_boot
    assert (fit["n_values"], fit["n_features"]) == (want.n_values, want.n_features)
    assert fit["ceiling_from"] == "range"
    assert fit["ceiling"] == pytest.approx(want.ceiling, abs=1e-3)
    assert fit["modulation"] is None and fit["pattern_agreement"] is None
    assert fit["resolution_fwhm"] is None
    # The plot's points: every value (under the cap), as the fit holds them.
    points = fit["points"]
    assert fit["n_points"] == want.n_values == len(points["r"])
    assert points["rho"] == pytest.approx(want.rho, abs=1e-3)
    assert points["value"] == pytest.approx(want.values, abs=2e-3)
    assert set(points["gain"]) == {1.0}  # no pattern, no resolution


def test_the_request_sets_the_fit(decay_root):
    """Each field reaches the fit: the cell, the vectors, k, the resolution,
    the form, the range and the bootstrap."""
    data, axes = _orthorhombic()
    client = TestClient(create_app(ServerConfig(data_root=decay_root)))
    body = {"lat": [4.0, 5.0, 6.3], "differences": [[0, 0, 0]], "modulation": [0.5, 0.5, 0.5],
            "resolution_fwhm": [0.02, 0.03, 0.04], "power": 0.0, "r_max": 18.0,
            "isotropic": False, "punch_radius": 0.01, "min_sigma": 5.0, "n_boot": 0}
    r = client.post(URL, json=body)
    assert r.status_code == 200, r.text
    fit = r.json()["fit"]
    want = correlation_lengths(data, *axes, ORTHO, CELL, n_boot=0, modulation=(0.5, 0.5, 0.5),
                               resolution_fwhm=(0.02, 0.03, 0.04), r_max=18.0, punch_radius=0.01,
                               min_sigma=5.0, symmetry_ops=parse_symmetry_ops(MMM),
                               symmetry_label="mmm")
    assert fit["xi_axes"] == pytest.approx(want.xi_axes, abs=1e-3)
    assert fit["modulation"] == [0.5, 0.5, 0.5]
    assert fit["pattern_agreement"] == pytest.approx(1.0)  # the planted signs are (−1)^(h+k+l)
    assert fit["resolution_fwhm"] == pytest.approx([0.02, 0.03, 0.04], rel=1e-4)
    assert fit["min_sigma"] == 5.0 and fit["r_range"] <= 18.0
    # No bootstrap: the limits are not measured, and say so as null.
    assert fit["n_boot"] == 0 and fit["xi_axes_low"] == [None] * 3 == fit["xi_high"]
    assert max(fit["points"]["gain"]) <= 1.0 and min(fit["points"]["gain"]) > 0.3
    assert fit["points"]["damping"] == pytest.approx(want.damping, abs=1e-4)
    # One width is all three; one length is all three.
    one = client.post(URL, json={"resolution_fwhm": 0.03, "isotropic": True, "n_boot": 0}).json()
    assert one["fit"]["resolution_fwhm"] == pytest.approx([0.03] * 3, rel=1e-4)
    assert one["fit"]["free_components"] == 1 and len(set(one["fit"]["xi_axes"])) == 1


def test_without_a_declared_symmetry_the_values_are_grouped_by_inversion_alone(tmp_path):
    data, axes = _orthorhombic()
    write_decay_dataset(tmp_path, data, axes, symmetry=None)
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    fit = client.post(URL, json={"n_boot": 0}).json()["fit"]
    assert fit["grouped_by"].startswith("r ≡ −r only") and fit["free_components"] == 6
    assert fit["xi_axes"] == pytest.approx(XI, rel=0.03)


def test_a_symmetry_given_replaces_the_declared_one(tmp_path):
    """The request's Laue class (a preset's name, or generators) groups the
    values, whatever the file declares; one that is not the cell's is not
    applied, and the answer says so."""
    data, axes = _orthorhombic()
    write_decay_dataset(tmp_path, data, axes, symmetry=None)
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    named = client.post(URL, json={"symmetry": "mmm", "n_boot": 0}).json()["fit"]
    assert named["grouped_by"] == "declared symmetry (mmm: 8 operations, r ≡ −r)"
    assert named["free_components"] == 3 and named["xi_axes"] == pytest.approx(XI, rel=0.03)
    spelt = client.post(URL, json={"symmetry": MMM, "n_boot": 0}).json()["fit"]
    assert (spelt["grouped_by"], spelt["xi_axes"]) == (named["grouped_by"], named["xi_axes"])
    # "1" is inversion alone, whatever is declared; a cubic class is not this cell's.
    write_decay_dataset(tmp_path, data, axes, symmetry=("mmm", MMM))
    none = client.post(URL, json={"symmetry": "1", "n_boot": 0}).json()["fit"]
    assert none["grouped_by"] == "declared symmetry (1: 2 operations, r ≡ −r)"
    assert none["free_components"] == 6
    cubic = client.post(URL, json={"symmetry": "m-3m", "n_boot": 0}).json()["fit"]
    assert cubic["grouped_by"].startswith("r ≡ −r only") and "not applied" in cubic["grouped_by"]
    assert client.post(URL, json={"symmetry": "p6mm"}).status_code == 400


@pytest.mark.parametrize("flat", [False, True])
def test_too_few_features_is_an_answer_not_an_error(tmp_path, flat):
    """Noise or no spread at all: the route answers 200 and says why nothing was fitted."""
    shape = (61, 61, 61)
    axes = [(np.arange(s) - s // 2) * 0.25 for s in shape]
    noise = np.random.default_rng(3).standard_normal(shape).astype(np.float32)
    body = {}
    if flat:
        noise.fill(0)
        body = {"symmetry": "m-3m", "lat": [4.0] * 3, "resolution_fwhm": [0.1, 0.1, 0.2]}
    write_decay_dataset(tmp_path, noise, axes)
    client = TestClient(create_app(ServerConfig(data_root=tmp_path)))
    r = client.post(URL, json=body)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["fit"] is None and out["refused"].startswith("No decay measured: ")
    assert out["lat"] == pytest.approx(body.get("lat", CELL), rel=1e-6)
    assert bool(out["width_warning"]) == flat
    if flat:
        assert out["refused"].endswith("the ΔPDF has no spread outside the origin's disk.")


def test_the_plot_keeps_every_feature_and_thins_the_rest(decay_root, monkeypatch):
    client = TestClient(create_app(ServerConfig(data_root=decay_root)))
    whole = client.post(URL, json={"n_boot": 0}).json()["fit"]
    n_features = whole["n_features"]
    assert whole["n_points"] > n_features + 40
    monkeypatch.setattr(dpdf_mod, "CORRELATION_MAX_POINTS", n_features + 40)
    fit = client.post(URL, json={"n_boot": 0}).json()["fit"]
    points = fit["points"]
    assert fit["n_points"] == whole["n_points"] and len(points["r"]) == n_features + 40
    assert sum(abs(v) >= fit["min_sigma"] for v in points["value"]) == n_features
    # A cap below the features: the features alone.
    monkeypatch.setattr(dpdf_mod, "CORRELATION_MAX_POINTS", 3)
    points = client.post(URL, json={"n_boot": 0}).json()["fit"]["points"]
    assert len(points["value"]) == n_features
    assert all(abs(v) >= fit["min_sigma"] for v in points["value"])


@pytest.mark.parametrize("body, status", [
    ({"lat": [4.0, 0.0, 6.3]}, 400),  # a length that is not positive
    ({"modulation": [0, 0, 0]}, 400),  # no modulation
    ({"resolution_fwhm": -0.1}, 400),
    ({"power": 5}, 400),
    ({"r_max": 0}, 400),
    ({"n_boot": 5000}, 400),
    ({"differences": []}, 400),
    ({"differences": [[0, 0, 0]] * 65}, 400),
    ({"lat": [4.0, 5.0]}, 422),  # not the request's shape
    ({"differences": [[0.5, 0.5]]}, 422),
])
def test_a_malformed_request_is_refused(decay_root, body, status):
    client = TestClient(create_app(ServerConfig(data_root=decay_root)))
    r = client.post(URL, json=body)
    assert r.status_code == status, r.text


def test_the_route_knows_only_delta_pdf_volumes(decay_root):
    client = TestClient(create_app(ServerConfig(data_root=decay_root)))
    for stage, status in (("nope", 404), ("raw", 400)):
        url = f"/api/deltapdf/sample-ortho.{stage}/correlation-lengths"
        assert client.post(url, json={}).status_code == status


def test_the_bridge_gives_the_servers_answer(decay_root):
    """The browser build's fit is the native route's, field for field."""
    client = TestClient(create_app(ServerConfig(data_root=decay_root)))
    body = {"modulation": [0.5, 0.5, 0.5], "resolution_fwhm": 0.03, "n_boot": 20}
    served = client.post(URL, json=body)
    assert served.status_code == 200, served.text
    webbridge.setup(workdir=str(decay_root))
    bridged = webbridge.dpdf_correlation_lengths_json(VID, json.dumps(body))
    assert json.loads(bridged) == served.json()
    # A field given as null is one left out, as the route reads it.
    nulls = json.dumps({**body, "r_max": None, "lat": None})
    assert json.loads(webbridge.dpdf_correlation_lengths_json(VID, nulls)) == served.json()
    for bad in ("[]", json.dumps({"lat": [4.0, 5.0]}), json.dumps({"nope": 1})):
        with pytest.raises(ValueError):
            webbridge.dpdf_correlation_lengths_json(VID, bad)
