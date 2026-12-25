"""Hand-calculated reciprocal extents; all volumes and covariances are synthetic."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from nebula3d.analysis.bragg import BraggRemover
from nebula3d.core import HKLVolume
from nebula3d.pipeline import bragg_profile_from_records

HEX = np.array([[1., .5, 0.], [0., np.sqrt(3) / 2, 0.], [0., 0., 1.]])
ORTHO = np.diag([1., 2., 3.])
TRICLINIC = np.array([[1., .6, .3], [0., .8, .4], [0., 0., np.sqrt(.75)]])


def record(monkeypatch, ub, cov_q, frame="q", steps=(.1, .2, .3), shape=None):
    vol = HKLVolume.from_arrays(
        np.zeros((9, 9, 9)), *[(-4 * s, 4 * s) for s in steps], ub_matrix=ub)
    rem = BraggRemover(punch_frame=frame, punch_q_radius=.25,
                       integer_fit_radius_n_sigma=2.5)
    inv = np.linalg.inv(ub)
    cov = None if cov_q is None else inv @ cov_q @ inv.T / 2.5**2
    monkeypatch.setattr(BraggRemover, "measure_peak_covariances", lambda *args: [cov])
    # A separate, tilted punch covariance with twice the measured extent.
    fit_q = np.diag([.04, .01, .0225]) if cov_q is None else cov_q * 4 + np.eye(3) * .0025
    if shape is None:
        shape = np.linalg.inv(inv @ fit_q @ inv.T)
    peak = SimpleNamespace(center_hkl=(.2, .2, .3), source_node_hkl=None,
                           intensity=10., local_background=1., significance=9.,
                           footprint=SimpleNamespace(shape=shape, kind="tilted"))
    return bragg_profile_from_records(vol, rem, [peak])


def ellipse(angle):
    t = np.deg2rad(angle)
    rot = np.array([[np.cos(t), -np.sin(t), 0], [np.sin(t), np.cos(t), 0], [0, 0, 1]])
    return rot @ np.diag([.16**2, .08**2, .05**2]) @ rot.T


@pytest.mark.parametrize("angle,expected", [
    (0, [.16, np.sqrt(.0112), .05]),
    (30, [np.sqrt(.0208), np.sqrt(.0208), .05]),
    (90, [.08, np.sqrt(.0208), .05]),
    (150, [np.sqrt(.0208), .08, .05]),
])
def test_hexagonal_rotated_ellipse(monkeypatch, angle, expected):
    row = record(monkeypatch, HEX, ellipse(angle))["peaks"][0]
    np.testing.assert_allclose(row["measured_width_q"], expected, atol=1e-14)
    np.testing.assert_allclose(row["width_q"], np.sqrt(4 * np.square(expected) + .0025))


@pytest.mark.parametrize("ub", [HEX, ORTHO, TRICLINIC])
def test_round_peak(monkeypatch, ub):
    row = record(monkeypatch, ub, np.eye(3) * .05**2)["peaks"][0]
    np.testing.assert_allclose(row["measured_width_q"], [.05] * 3, atol=1e-14)


def test_zero_axis_keeps_finite_widths(monkeypatch):
    row = record(monkeypatch, ORTHO, np.diag([0., .206**2, .08**2]))["peaks"][0]
    np.testing.assert_allclose(row["measured_width_q"], [0., .206, .08], atol=1e-14)
    np.testing.assert_allclose(
        row["measured_width_q"], np.array(row["measured_width_hkl"]) * [1, 2, 3])


def test_triclinic_tilt_and_unequal_voxel_flags(monkeypatch):
    # Q covariance: xx=.01, yy=.04, zz=.0025, xy=.012.
    # b*=(.6,.8,0): .0036+.0256+.01152=.04072.
    # c*=(.3,.4,sqrt(.75)): .0009+.0064+.001875+.00288=.012055.
    cov = np.array([[.01, .012, 0], [.012, .04, 0], [0, 0, .0025]])
    row = record(monkeypatch, TRICLINIC, cov, steps=(.1, .6, .5))["peaks"][0]
    np.testing.assert_allclose(row["measured_width_q"], np.sqrt([.01, .04072, .012055]))
    # Half voxels: sqrt(.01+.1296+.0225)/2;
    # sqrt(.0036+.36+.0625)/2; sqrt(.0009+.09+.25)/2.
    assert row["resolution_limited"] == [True, True, True]


def test_hexagonal_floor_includes_other_grid_axes(monkeypatch):
    row = record(monkeypatch, HEX, np.diag([.08**2, .24**2, .2**2]))["peaks"][0]
    # a*: floor sqrt(.1²+(.5*.2)²)/2=.0707107, width .08.
    # b*: floor sqrt((.5*.1)²+.2²)/2=.1030776, width sqrt(.0448).
    assert row["resolution_limited"] == [False, False, False]
    narrow = record(monkeypatch, HEX, np.eye(3) * .06**2)["peaks"][0]
    assert narrow["resolution_limited"] == [True, True, True]


def test_kind_and_unmeasurable(monkeypatch):
    out = record(monkeypatch, HEX, None)
    assert out["width_q_kind"] == "extent"
    row = out["peaks"][0]
    assert row["measured_width_q"] is row["measured_width_hkl"] is row["resolution_limited"] is None


@pytest.mark.parametrize("frame", ["q", "spherical"])
def test_singular_punch_shape_is_finite(monkeypatch, frame):
    out = record(monkeypatch, ORTHO, ellipse(30), frame, shape=np.diag([25., 25., 0.]))
    row = out["peaks"][0]
    for name in ("width_hkl", "width_q", "principal_width_hkl", "principal_width_q",
                 "measured_width_hkl", "measured_width_q"):
        assert np.isfinite(row[name]).all(), name
    if frame == "q":
        np.testing.assert_allclose(row["width_q"], [.2, .4, 0.])
    json.dumps(out, allow_nan=False)


def test_spherical_record_unchanged_key_by_key(monkeypatch):
    out = record(monkeypatch, TRICLINIC, ellipse(30), frame="spherical")
    # The record as main wrote it before the reciprocal frame changed.  Floats to
    # rounding only: the last bit depends on the platform's linear algebra, and
    # the same-bits gate compares the bits within one environment.
    expected = json.loads(
        Path(__file__).with_name("reciprocal_widths_spherical.json").read_text())
    assert list(out) == list(expected)
    (row,), (want,) = out.pop("peaks"), expected.pop("peaks")
    assert json.loads(json.dumps(out)) == expected
    assert list(row) == list(want)
    for name, value in want.items():
        if name == "principal_directions_hkl":  # an axis has no sign
            np.testing.assert_allclose(np.abs(row[name]), np.abs(value), rtol=1e-9)
        elif isinstance(value, (float, list)) and name != "resolution_limited":
            np.testing.assert_allclose(row[name], value, rtol=1e-9, atol=1e-12, err_msg=name)
        else:
            assert row[name] == value, name


@pytest.mark.parametrize("ub,along", [
    (ORTHO, [0., .08, .18]),
    (HEX, [.02, .04, .06]),
    (TRICLINIC, [.042, .07, .08]),
])
def test_sampled_tilted_peak_with_zero_grid_axis(ub, along):
    # Three connected voxels, excess weights 1, 2, 1 at -d, 0, d.
    # d=(0,.04,.06) in HKL; covariance=d dᵀ/2, no core cut.
    # Each expected Q width is 2.5/sqrt(2) times |û·UB d|.
    data = np.ones((11, 11, 11))
    data[5, 4, 4] += 1
    data[5, 5, 5] += 2
    data[5, 6, 6] += 1
    vol = HKLVolume.from_arrays(data, (-.1, .1), (-.2, .2), (-.3, .3), ub_matrix=ub)
    rem = BraggRemover(punch_frame="q", punch_q_radius=.25,
                       integer_fit_threshold_frac=0, integer_fit_noise_n_mad=0)
    peak = SimpleNamespace(center_hkl=(0., 0., 0.), source_node_hkl=None,
                           intensity=3., local_background=1., significance=2., footprint=None)
    row = bragg_profile_from_records(vol, rem, [peak])["peaks"][0]
    np.testing.assert_allclose(
        row["measured_width_q"], np.array(along) * 2.5 / np.sqrt(2), atol=1e-14)
    np.testing.assert_allclose(
        row["measured_width_hkl"], np.array([0., .04, .06]) * 2.5 / np.sqrt(2), atol=1e-14)
    expected_flags = [True, False, False] if ub is ORTHO else [False, False, False]
    assert row["resolution_limited"] == expected_flags


def test_saved_record_server_and_browser_bridge(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    import nebula3d
    from nebula3d import webbridge
    from nebula3d.pipeline import pipeline_paths, write_bragg_profile_json
    from nebula3d.server.app import create_app
    from nebula3d.server.config import ServerConfig
    from nebula3d.server.modulation import bragg_profile_payload
    from nebula3d.server.schemas import BraggProfileOut

    webbridge.setup(workdir=str(tmp_path))
    dataset = webbridge.make_demo_input(n=9)
    raw = next((tmp_path / "raw").glob("*.nxs"))
    paths = pipeline_paths(raw, proc_dir=tmp_path / "processed")
    nebula3d.save(nebula3d.load(raw), paths.braggpunched)
    cfg = ServerConfig(data_root=tmp_path)
    client = TestClient(create_app(cfg))
    for frame in ["q", "spherical"]:
        profile = record(monkeypatch, HEX, ellipse(30), frame)
        write_bragg_profile_json(profile, paths.bragg_profile_json)
        saved = json.loads(paths.bragg_profile_json.read_text())
        assert saved == profile
        assert ("width_q_kind" in saved) == (frame == "q")
        payload = bragg_profile_payload(cfg, dataset)
        assert payload.get("width_q_kind") == ("extent" if frame == "q" else None)
        assert BraggProfileOut(**payload).width_q_kind == payload.get("width_q_kind")
        bridge = json.loads(webbridge.bragg_profile_json(dataset))
        served = client.get(f"/api/bragg/{dataset}/profile")
        assert served.status_code == 200
        assert served.json() == bridge
        assert ("width_q_kind" in bridge) == (frame == "q")
        assert bridge.get("width_q_kind") == payload.get("width_q_kind")
        assert bridge["peaks"][0]["measured_width_q"] == profile["peaks"][0]["measured_width_q"]


def test_orthogonal_tilt_equals_hkl_width_times_axis_length(monkeypatch):
    row = record(monkeypatch, ORTHO, ellipse(30))["peaks"][0]
    np.testing.assert_allclose(row["measured_width_q"], np.sqrt([.0208, .0112, .0025]))
    np.testing.assert_allclose(
        row["measured_width_q"], np.array(row["measured_width_hkl"]) * [1, 2, 3])
