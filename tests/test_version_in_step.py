# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""The version's copies agree with its one source.

``src/nebula3d/_version.py`` is the version (pyproject reads it). The console
carries its own copy, ``web/package.json`` (the badge and saved sessions read
it), and ``web/package-lock.json`` repeats it twice for the project itself.
Each bump has to change all of them; this fails when one is left behind.

Python writes a dev version as ``0.5.0.dev0`` (PEP 440), npm as ``0.5.0-dev.0``
(SemVer): the same version. A release is ``0.5.0`` in both.

``CITATION.cff``, the README's status line and the manual's cover name the last
*release*, not ``main``, so they are not held to it here.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# The forms the repo's numbering takes: 0.MINOR.PATCH, and between releases
# that with .devN (Python) or -dev.N (npm).
PY_FORM = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:\.dev(\d+))?$")
NPM_FORM = re.compile(r"^(\d+)\.(\d+)\.(\d+)(?:-dev\.(\d+))?$")


def python_version() -> str:
    text = (ROOT / "src" / "nebula3d" / "_version.py").read_text()
    found = re.findall(r'^__version__\s*=\s*"([^"]+)"\s*$', text, flags=re.M)
    assert len(found) == 1, "_version.py should set __version__ once, as a string literal"
    return found[0]


def npm_form(version: str) -> str:
    """The npm spelling of a Python version: 0.5.0.dev0 -> 0.5.0-dev.0."""
    m = PY_FORM.match(version)
    assert m, f"{version!r} is not 0.MINOR.PATCH or 0.MINOR.PATCH.devN"
    major, minor, patch, dev = m.groups()
    return f"{major}.{minor}.{patch}" + (f"-dev.{dev}" if dev is not None else "")


def web_copies() -> dict[str, str]:
    package = json.loads((ROOT / "web" / "package.json").read_text())
    lock = json.loads((ROOT / "web" / "package-lock.json").read_text())
    return {
        "web/package.json": package["version"],
        "web/package-lock.json (version)": lock["version"],
        'web/package-lock.json (packages[""].version)': lock["packages"][""]["version"],
    }


def test_the_source_is_in_the_repo_numbering() -> None:
    assert PY_FORM.match(python_version())


@pytest.mark.parametrize(
    ("version", "npm"),
    [("0.5.0.dev0", "0.5.0-dev.0"), ("0.5.0", "0.5.0"), ("1.12.3.dev4", "1.12.3-dev.4")],
)
def test_the_two_spellings(version: str, npm: str) -> None:
    assert npm_form(version) == npm
    assert NPM_FORM.match(npm)


@pytest.mark.parametrize("copy", list(web_copies()))
def test_every_copy_is_the_source(copy: str) -> None:
    want = npm_form(python_version())
    have = web_copies()[copy]
    source = python_version()
    assert have == want, f"{copy} says {have!r}; _version.py says {source!r} (npm: {want!r})"


def test_the_package_reports_the_source() -> None:
    import nebula3d

    assert nebula3d.__version__ == python_version()
