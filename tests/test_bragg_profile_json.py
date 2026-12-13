"""The punch's record is written compact (no indentation), and parses to the
same values as the indented text it was written as before."""
from __future__ import annotations

import json
import math

from nebula3d.pipeline import write_bragg_profile_json


def same(a, b) -> bool:
    """Equal as parsed JSON, to the bit: types, key order, the sign of zero,
    and NaN equal to NaN."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, float):
        if math.isnan(a) or math.isnan(b):
            return math.isnan(a) and math.isnan(b)
        return a == b and math.copysign(1.0, a) == math.copysign(1.0, b)
    return a == b


PROFILE = {
    "schema_version": 1,
    "n_peaks": 2,
    "fit_covariance": False,
    "punch_frame": None,
    "note": "width in \u00c5\u207b\u00b9 \"quoted\" a\\b,\n:ok",
    "widths": [0.1, 1 / 3, 2.5e-17, 1e22, 5e-324, 1.7976931348623157e308, 0.0, -0.0],
    "odd": [float("nan"), float("inf"), float("-inf")],
    "empty": {"list": [], "dict": {}},
    "peaks": [
        {"center_hkl": [1.0, -1.0, 2.0000000000000004], "n_vox": 12, "fit_kind": "fit"},
        {"center_hkl": [0.30000000000000004, 0, -3], "n_vox": 0, "fit_kind": None},
    ],
}


def test_the_written_record_is_compact_and_parses_to_the_record(tmp_path):
    out = tmp_path / "made" / "x_profile.json"
    write_bragg_profile_json(PROFILE, out)
    text = out.read_text(encoding="utf-8")
    assert same(json.loads(text), PROFILE)
    assert "\n" not in text and ", " not in text and ": " not in text
    assert text.isascii()  # escapes as before


def test_the_compact_text_parses_as_the_indented_text_did(tmp_path):
    out = tmp_path / "x_profile.json"
    write_bragg_profile_json(PROFILE, out)
    text = out.read_text(encoding="utf-8")
    before = json.dumps(PROFILE, indent=2)  # how the record was written before
    assert len(text) < len(before)
    assert same(json.loads(text), json.loads(before))
    # NaN and the infinities keep the spelling they had.
    assert "NaN" in text and "Infinity" in text and "-Infinity" in text


def test_same_tells_what_json_equality_does_not():
    assert not same([0.0], [-0.0]) and not same([1], [1.0]) and not same([1], [True])
    assert not same({"a": 1, "b": 2}, {"b": 2, "a": 1})
    assert same([float("nan")], [float("nan")])
