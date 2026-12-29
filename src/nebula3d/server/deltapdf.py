# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang

"""Real-space 3D-ΔPDF loading and orthoslice extraction for the API.

ΔPDF ``.h5`` files (written by :func:`nebula3d.pipeline.write_delta_pdf_h5` /
``examples/delta_pdf.py``) hold different content from an :class:`HKLVolume`:
a signed real-space array indexed ``[ix, iy, iz]`` with axes x_H, y_K, z_L in Å
along a, b, c, plus the direct cell.  :func:`nebula3d.io.load_delta_pdf` reads
both layouts — the Mantid MDHistoWorkspace one (cell in the oriented lattice)
and the legacy root one (cell in ``lat_*`` attrs; files without
``lat_alpha/beta/gamma`` are treated as 90°).

Each slice header carries ``axes_angle`` (the real angle between its two axes:
γ for xy, β for xz, α for yz) plus ``r_center``/``r_perp``, so the client draws
the section at its true shape and can place true-|r| circles on it.

The three orthoslice planes match the matplotlib viewers:

    xy : x_H–y_K  (fix z_L)   — slice_hk0
    xz : x_H–z_L  (fix y_K)   — slice_h0l
    yz : y_K–z_L  (fix x_H)   — slice_0kl

Slices are packed into the same binary envelope as the reciprocal-space slices
(see :mod:`nebula3d.server.volumes`).  Because the ΔPDF is signed, the colour scale
hint is a robust *far-field* level (p98 of ``|ΔPDF|`` at in-plane r > 3 Å) so the
huge near-origin spike does not dominate; the client renders it diverging about 0.
"""

from __future__ import annotations

import json
import struct
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from nebula3d.analysis.delta_pdf import section_geometry
from nebula3d.io.delta_pdf_file import DeltaPdfFile, load_delta_pdf
from nebula3d.server.singleflight import SingleFlight
from nebula3d.server.versions import drop_other_versions, is_current

#: Orthoslice plane keys (and the axis each one fixes).
DPDF_PLANES: tuple[str, ...] = ("xy", "xz", "yz")

_CACHE_MAX = 3  # keep several DeltaPDF volumes resident for the comparison viewer
_cache: OrderedDict[tuple[str, float], DeltaPdfData] = OrderedDict()
_lock = threading.Lock()
# Simultaneous requests for one cold key share one load (server.singleflight).
_flights = SingleFlight()

#: The most pair-vector values one request reads (32 MB of float32): about 200
#: atoms a cell in a volume ±40 Å wide. A structure with more gets no values
#: (the page draws its markers hollow and says why).
PAIR_SIGNAL_MAX_VALUES = 8_000_000

#: The most pair differences a request may carry: the page draws structures of
#: up to 500 atoms a cell (``MAX_PAIR_ATOMS`` in ``web/src/structure/useStructure.ts``).
PAIR_SIGNAL_MAX_DIFFS = 250_000

# (σ, origin's radius) of the volumes read last, by (path, mtime): a few numbers each.
_FLOOR_MAX = 16
_floors: OrderedDict[tuple[str, float], tuple[float, float]] = OrderedDict()


# Whole-ΔPDF reads since the process started (cache misses), as
# nebula3d.server.volumes.read_count counts the volumes'.
_reads = 0

_META_FIELDS = ("x_axis", "y_axis", "z_axis", "lat_a", "lat_b", "lat_c", "q_max",
                "lat_alpha", "lat_beta", "lat_gamma",
                "window_shape", "window_scale", "window_open_weight", "units")

_ANGSTROM = ("Å", "Å", "Å")


def read_count() -> int:
    """How many times a ΔPDF's data were read from its file (cache misses)."""
    return _reads


def cached_count() -> int:
    """How many are held in the cache now."""
    with _lock:
        return len(_cache)


def set_cache_max(n: int) -> None:
    """Cap the ΔPDF cache (evicting oldest); the browser build shrinks it."""
    global _CACHE_MAX
    with _lock:
        _CACHE_MAX = max(1, int(n))
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)


@dataclass
class DeltaPdfData:
    data: np.ndarray  # (nx, ny, nz)
    x_axis: np.ndarray
    y_axis: np.ndarray
    z_axis: np.ndarray
    lat_a: float | None
    lat_b: float | None
    lat_c: float | None
    q_max: float | None
    lat_alpha: float | None = None
    # The transform's window as recorded in the provenance (None if absent).
    window_shape: str | None = None
    window_scale: float | None = None
    window_open_weight: float | None = None
    lat_beta: float | None = None
    lat_gamma: float | None = None
    # The axes' units: Å, or a, b, c when no cell is known
    # (:attr:`nebula3d.io.delta_pdf_file.DeltaPdfFile.units`).
    units: tuple[str, str, str] = _ANGSTROM

    @property
    def in_angstrom(self) -> bool:
        return self.units == _ANGSTROM

    @property
    def cell_angles(self) -> tuple[float, float, float]:
        """(α, β, γ) in degrees; 90° for any angle the file does not record."""
        return tuple(  # type: ignore[return-value]
            90.0 if v is None else v
            for v in (self.lat_alpha, self.lat_beta, self.lat_gamma))


def _cached_dpdf(key: tuple[str, float]) -> DeltaPdfData | None:
    with _lock:
        d = _cache.get(key)
        if d is not None:
            _cache.move_to_end(key)
        return d


def load_dpdf(path: Path) -> DeltaPdfData:
    """Load a ΔPDF ``.h5``, caching by ``(path, mtime)``.  Requests that
    arrive while the file is being read wait for that read and share it.
    One version of a file is kept (:mod:`nebula3d.server.versions`)."""
    key = (str(path), path.stat().st_mtime)
    d = _cached_dpdf(key)
    return d if d is not None else _flights.run(("dpdf", key), lambda: _read_dpdf(path, key))


def _read_dpdf(path: Path, key: tuple[str, float]) -> DeltaPdfData:
    d = _cached_dpdf(key)  # loaded since the caller looked
    if d is not None:
        return d
    if is_current(path, key[1]):  # the old version goes before the new one is read
        with _lock:
            drop_other_versions(_cache, key)
    f = load_delta_pdf(path)  # dtype=None: keep the ΔPDF's own precision
    assert f.data is not None
    d = DeltaPdfData(data=f.data, **_described(f))
    global _reads
    with _lock:
        _reads += 1  # read, whether or not it is kept
    if not is_current(path, key[1]):
        return d  # the file changed meanwhile: this version is not kept
    with _lock:
        drop_other_versions(_cache, key)
        _cache[key] = d
        _cache.move_to_end(key)
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return d


def _described(f: DeltaPdfFile) -> dict:
    """What a :class:`DeltaPdfData` holds beside its data, from the file as read
    (with or without its data)."""
    lat = f.lattice
    q_max = f.logs.get("q_max")
    return {
        "x_axis": f.x_axis,
        "y_axis": f.y_axis,
        "z_axis": f.z_axis,
        "lat_a": lat["a"],
        "lat_b": lat["b"],
        "lat_c": lat["c"],
        "q_max": float(q_max) if isinstance(q_max, float) else None,
        "lat_alpha": lat["alpha"],
        "lat_beta": lat["beta"],
        "lat_gamma": lat["gamma"],
        "window_shape": str(f.logs["window_shape"]) if "window_shape" in f.logs else None,
        "window_scale": _float_log(f.logs, "window_scale"),
        "window_open_weight": _float_log(f.logs, "window_open_weight"),
        "units": f.units,
    }


def _float_log(logs: dict, key: str) -> float | None:
    v = logs.get(key)
    return float(v) if isinstance(v, (int, float)) else None


def release_data() -> None:
    """Drop the cached ΔPDFs, which hold the memory, and keep the few numbers
    read off each (its σ and origin's radius, by ``(path, mtime)``)."""
    with _lock:
        _cache.clear()


def clear_cache() -> None:
    with _lock:
        _cache.clear()
        _floors.clear()


def dpdf_meta(path: Path) -> dict:
    """A ΔPDF's shape, axis ranges, cell and window.  From the cached ΔPDF when
    it is loaded, else from the file's header alone (its axes, cell and
    provenance, ``read_data=False``): the same values, and no volume read."""
    d = _cached_dpdf((str(path), path.stat().st_mtime))
    if d is not None:
        shape: tuple[int, ...] = d.data.shape
        m = {k: getattr(d, k) for k in _META_FIELDS}
    else:
        f = load_delta_pdf(path, read_data=False)
        assert f.shape is not None
        shape, m = f.shape, _described(f)
    x_axis, y_axis, z_axis = m["x_axis"], m["y_axis"], m["z_axis"]
    return {
        "shape": [int(n) for n in shape],
        "x_range": [float(x_axis[0]), float(x_axis[-1])],
        "y_range": [float(y_axis[0]), float(y_axis[-1])],
        "z_range": [float(z_axis[0]), float(z_axis[-1])],
        "lattice": {"a": m["lat_a"], "b": m["lat_b"], "c": m["lat_c"],
                    "alpha": m["lat_alpha"], "beta": m["lat_beta"], "gamma": m["lat_gamma"]},
        "length_unit": _length_unit(m["units"]),
        "q_max": m["q_max"],
        "planes": list(DPDF_PLANES),
        "window_shape": m["window_shape"],
        "window_scale": m["window_scale"],
        "window_open_weight": m["window_open_weight"],
    }


def _length_unit(units: tuple[str, str, str]) -> str:
    """The unit of positions, as the page is told it: ``"Å"``, or
    ``"a, b, c"``, one per axis, when no cell is known."""
    return "Å" if units == _ANGSTROM else ", ".join(units)


def _nearest(axis: np.ndarray, value: float) -> int:
    return int(np.argmin(np.abs(axis - value)))


#: The in-plane radius (Å) inside which the colour scale does not look; without
#: a cell, 3/2π of one (2π Å stood for a cell before it had units of its own).
COLOUR_R_MIN = 3.0


def _robust_far(data2d: np.ndarray, xs: np.ndarray, ys: np.ndarray,
                r_min: float = COLOUR_R_MIN, pct: float = 98.0,
                axes_angle: float = 90.0) -> float:
    """p<pct> of |ΔPDF| at in-plane radius > r_min, in the axes' unit (skip
    near-origin spike).

    The in-plane radius is the true one for axes meeting at ``axes_angle``.
    """
    xg, yg = np.meshgrid(xs, ys, indexing="xy")  # (ny, nx), matching data2d [y, x]
    cos_t = 0.0 if axes_angle == 90.0 else float(np.cos(np.radians(axes_angle)))
    r = np.sqrt(np.maximum(xg**2 + yg**2 + 2.0 * cos_t * xg * yg, 0.0))
    vals = np.abs(data2d[r > r_min])
    vals = vals[np.isfinite(vals)]
    if vals.size == 0:
        vals = np.abs(data2d[np.isfinite(data2d)])
    if vals.size == 0:
        return 1.0
    return float(np.percentile(vals, pct)) or 1.0


def _cut_value(d: DeltaPdfData, plane: str, value: float) -> float:
    """The grid value actually cut along the plane's fixed axis (its unit)."""
    fixed = {"xy": d.z_axis, "xz": d.y_axis, "yz": d.x_axis}[plane]
    return float(fixed[_nearest(fixed, value)])


def dpdf_slice_envelope(path: Path, plane: str, value: float) -> bytes:
    """Extract one orthoslice and pack it into the binary slice envelope."""
    d = load_dpdf(path)
    if d.in_angstrom:
        names, units = {"x": "x_H", "y": "y_K", "z": "z_L"}, dict.fromkeys("xyz", "Å")
    else:
        names, units = {"x": "x", "y": "y", "z": "z"}, dict(zip("xyz", d.units))
    if plane == "xy":  # x_H–y_K, fix z_L
        iz = _nearest(d.z_axis, value)
        data2d = np.ascontiguousarray(d.data[:, :, iz].T, dtype="<f4")
        xs, ys, fixed, at = d.x_axis, d.y_axis, "z", float(d.z_axis[iz])
    elif plane == "xz":  # x_H–z_L, fix y_K
        iy = _nearest(d.y_axis, value)
        data2d = np.ascontiguousarray(d.data[:, iy, :].T, dtype="<f4")
        xs, ys, fixed, at = d.x_axis, d.z_axis, "y", float(d.y_axis[iy])
    elif plane == "yz":  # y_K–z_L, fix x_H
        ix = _nearest(d.x_axis, value)
        data2d = np.ascontiguousarray(d.data[ix, :, :].T, dtype="<f4")
        xs, ys, fixed, at = d.y_axis, d.z_axis, "x", float(d.x_axis[ix])
    else:
        raise ValueError(f"unknown ΔPDF plane {plane!r}")
    xl, yl = (f"{names[c]} ({units[c]})" for c in plane)
    cut = f"{names[fixed]} = {at:.3g} {units[fixed]}"

    angle, center, perp = section_geometry(
        d.cell_angles, plane[0], plane[1], _cut_value(d, plane, value))
    header = {
        "ny": int(data2d.shape[0]),
        "nx": int(data2d.shape[1]),
        "x_axis": np.asarray(xs, dtype=float).tolist(),
        "y_axis": np.asarray(ys, dtype=float).tolist(),
        "x_label": xl,
        "y_label": yl,
        "cut_label": cut,
        "robust_max": _robust_far(
            data2d, xs, ys, axes_angle=angle,
            r_min=COLOUR_R_MIN if d.in_angstrom else COLOUR_R_MIN / (2.0 * np.pi)),
        "axes_angle": angle,
        "r_center": list(center),
        "r_perp": perp,
    }
    hb = json.dumps(header).encode("utf-8")
    return struct.pack("<I", len(hb)) + hb + data2d.tobytes()


def dpdf_features(path: Path, min_sigma: float = 5.0, limit: int = 12, *,
                  declared_by: Path | None = None) -> dict:
    """The ΔPDF's strongest extrema, grouped
    (:func:`nebula3d.analysis.dpdf_features.strongest_features`), with each
    vector in Å along a, b, c and in lattice units.  Without a cell both are in
    units of a, b, c, and a length and the origin's radius do not exist (None).

    *declared_by* is the file that declares the point group the data were
    symmetrised with: the volume the ΔPDF was made from, or the dataset's raw
    input (:func:`nebula3d.server.datasets.symmetry_declared_by`), whose
    ``symmetry`` and ``symmetry_ops`` the volume meta reports too. With operations declared
    there, the extrema are grouped by them, in the cell this ΔPDF records;
    without, by sign, length and size. Without a cell the operations are applied
    unchecked, and with none declared nothing is grouped. ``grouped_by`` says
    which."""
    from nebula3d.analysis.dpdf_features import strongest_features
    from nebula3d.server.volumes import declared_symmetry

    d = load_dpdf(path)
    cell = (d.lat_a, d.lat_b, d.lat_c)
    label, ops = declared_symmetry(declared_by) if declared_by is not None else (None, None)
    f = strongest_features(d.data, d.x_axis, d.y_axis, d.z_axis, d.cell_angles,
                           min_sigma=min_sigma, limit=limit, symmetry_ops=ops,
                           symmetry_label=label, cell_lengths=cell,
                           fractional=not d.in_angstrom)

    def clean(x: float, digits: int) -> float:
        return round(float(x), digits) + 0.0  # no −0.0

    def lattice_units(v: tuple[float, float, float]) -> list[float] | None:
        if not d.in_angstrom:
            return [clean(x, 4) for x in v]
        if any(c is None or not c > 0 for c in cell):
            return None
        return [clean(x / c, 4) for x, c in zip(v, cell)]  # type: ignore[operator]

    return {
        "sigma": float(f.sigma) if np.isfinite(f.sigma) else None,
        "min_sigma": float(f.min_sigma),
        "origin_radius": float(f.origin_radius) if d.in_angstrom else None,
        "n_extrema": f.n_extrema,
        "grouped_by": f.grouped_by,
        "groups": [
            {
                "sign": g.sign,
                "length": clean(g.length, 4) if d.in_angstrom else None,
                "size_sigma": clean(g.size_sigma, 4),
                "mean_size_sigma": clean(g.mean_size_sigma, 4),
                "value": float(g.value),
                "n": g.n,
                "multiplicity": g.multiplicity,
                "vectors": [[clean(x, 4) for x in v] for v in g.vectors],
                "vectors_rlu": [lattice_units(v) for v in g.vectors],
                "sizes_sigma": [clean(x, 4) for x in g.sizes_sigma],
            }
            for g in f.groups
        ],
    }


def dpdf_floor(path: Path) -> tuple[float, float]:
    """The ΔPDF's robust σ outside the origin's disk and the disk's radius (Å;
    without a cell in units of a, b, c, taken as equally long)
    (:func:`nebula3d.analysis.dpdf_features.sigma_outside_origin`), kept by
    ``(path, mtime)`` so that a second structure does not take the median of
    the volume again."""
    from nebula3d.analysis.dpdf_features import sigma_outside_origin

    key = (str(path), path.stat().st_mtime)

    def cached() -> tuple[float, float] | None:
        with _lock:
            return _floors.get(key)

    def measure() -> tuple[float, float]:
        hit = cached()
        if hit is not None:
            return hit
        d = load_dpdf(path)
        floor = sigma_outside_origin(d.data, d.x_axis, d.y_axis, d.z_axis, d.cell_angles)
        with _lock:
            _floors[key] = floor
            while len(_floors) > _FLOOR_MAX:
                _floors.popitem(last=False)
        return floor

    hit = cached()
    return hit if hit is not None else _flights.run(("floor", key), measure)


def _pair_request(diffs: object, lengths: object) -> tuple[np.ndarray, np.ndarray]:
    """A pair-signal request's differences (n, 3) and cell lengths (3,), checked."""
    try:
        d = np.asarray(diffs, dtype="<f8")
        lat = np.asarray(lengths, dtype="<f8")
    except (TypeError, ValueError) as exc:
        raise ValueError("diffs must be a list of [u, v, w] and lat three lengths") from exc
    if d.size == 0:
        d = d.reshape(0, 3)
    if d.ndim != 2 or d.shape[1] != 3 or lat.shape != (3,):
        raise ValueError("diffs must be a list of [u, v, w] and lat three lengths")
    if len(d) > PAIR_SIGNAL_MAX_DIFFS:
        raise ValueError(f"at most {PAIR_SIGNAL_MAX_DIFFS} pair differences are read")
    if not (np.isfinite(d).all() and np.isfinite(lat).all() and (lat > 0).all()):
        raise ValueError("pair differences must be finite and the cell lengths positive")
    return np.ascontiguousarray(d), np.ascontiguousarray(lat)


def dpdf_pair_signal_etag(path: Path, diffs: object, lengths: object) -> str:
    """A validator (an HTTP ETag) for :func:`dpdf_pair_signal_envelope`'s answer
    to one request: it changes with the ΔPDF file (its path, mtime, size and
    inode), the request (the differences and the lengths) and this package's
    version. Asked again with it, the route answers 304 without reading the
    volume. Raises ``ValueError`` for a malformed request."""
    import hashlib

    from nebula3d import __version__

    d, lat = _pair_request(diffs, lengths)
    st = path.stat()
    asked = hashlib.sha256(d.tobytes() + lat.tobytes()).hexdigest()
    key = f"{path}|{st.st_mtime_ns}:{st.st_size}:{st.st_ino}|{__version__}|{asked}"
    return '"' + hashlib.sha256(key.encode("utf-8")).hexdigest()[:32] + '"'


def dpdf_pair_signal_envelope(path: Path, diffs: object, lengths: object) -> bytes:
    """The ΔPDF at a structure's pair vectors
    (:func:`nebula3d.analysis.dpdf_features.pair_vector_signal`), for the
    page's structure overlay: one answer per structure and volume, which the
    page keeps while the cuts move.

    *diffs* are the structure's distinct pair differences as fractions of its
    cell along the ΔPDF's a, b, c, and *lengths* the cell lengths (Å) the page
    draws them at: 1, 1, 1 for a ΔPDF without a cell. The answer is ``[uint32
    LE header length][JSON header, padded with spaces to a multiple of 4
    bytes][int32 LE table][float32 LE values]``. The table holds six numbers
    per difference, in the request's order: its first lattice translation
    inside the volume along a, b, c and how many there are along each. The
    values are ΔPDF/σ, each difference's block after the one before it,
    translation ``n`` at ``((n0 − first0)·count1 + n1 − first1)·count2 + n2 −
    first2``; NaN inside the origin's disk (``origin_radius`` in the header,
    with ``sigma``). A translation outside the table is outside the volume.

    With more than ``PAIR_SIGNAL_MAX_VALUES`` values the header says
    ``"skipped": "too_many"`` and nothing follows it. Raises ``ValueError``
    for a malformed request.
    """
    from nebula3d.analysis.dpdf_features import TooManyVectors, pair_vector_signal

    d, lat = _pair_request(diffs, lengths)
    vol = load_dpdf(path)
    sigma, origin_radius = dpdf_floor(path)
    header: dict[str, object] = {
        "sigma": float(sigma) if sigma > 0 else None,
        "origin_radius": float(origin_radius),
        "n_vectors": int(len(d)),
        "max_values": PAIR_SIGNAL_MAX_VALUES,
        "skipped": None,
    }
    body = b""
    try:
        sig = pair_vector_signal(vol.data, vol.x_axis, vol.y_axis, vol.z_axis, vol.cell_angles,
                                 d, lat, floor=(sigma, origin_radius),
                                 max_values=PAIR_SIGNAL_MAX_VALUES)
    except TooManyVectors as exc:
        header.update(n_values=exc.n_values, skipped="too_many")
    else:
        header["n_values"] = int(sig.values.size)
        table = np.concatenate([sig.first, sig.count], axis=1).astype("<i4")
        body = table.tobytes() + sig.values.astype("<f4", copy=False).tobytes()
    hb = json.dumps(header).encode("utf-8")
    hb += b" " * (-(4 + len(hb)) % 4)
    return struct.pack("<I", len(hb)) + hb + body


#: The most pair differences a correlation-length request may carry: a
#: lattice's own translations (the centring's, at most four) or one kind of
#: pair of a structure.
CORRELATION_MAX_DIFFERENCES = 64

#: The most bootstrap fits a request may ask for.
CORRELATION_MAX_BOOT = 1000

#: The most values a correlation-length answer carries for the page's plot of
#: the decay: every feature first, then the rest thinned evenly.
CORRELATION_MAX_POINTS = 4000


def _triple(value: object, what: str) -> tuple[float, float, float]:
    try:
        v = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{what} must be three numbers") from exc
    if v.shape != (3,) or not np.isfinite(v).all():
        raise ValueError(f"{what} must be three numbers")
    return (float(v[0]), float(v[1]), float(v[2]))


def _number(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        raise ValueError(f"{what} must be a number")
    return float(value)


def _correlation_request(request: dict, cell: tuple[float | None, ...]) -> dict:
    """A correlation-length request's fields as
    :func:`nebula3d.analysis.correlation_length.correlation_lengths` takes
    them, checked; a field left out (or None) is the fit's default."""
    def given(name: str) -> object:
        return request.get(name)

    known = {"lat", "differences", "symmetry", "modulation", "resolution_fwhm", "power",
             "r_max", "isotropic", "punch_radius", "min_sigma", "n_boot"}
    unknown = sorted(set(request) - known)
    if unknown:
        raise ValueError(f"unknown field(s) {', '.join(unknown)}")
    out: dict = {}
    if given("lat") is not None:
        lat = _triple(given("lat"), "lat (the cell lengths, Å)")
    elif any(c is None or not c > 0 for c in cell):
        raise ValueError("this ΔPDF records no cell: give lat, the cell lengths in Å")
    else:
        lat = (float(cell[0]), float(cell[1]), float(cell[2]))  # type: ignore[arg-type]
    if not all(x > 0 for x in lat):
        raise ValueError("the cell lengths must be positive")
    out["lengths"] = lat
    if given("differences") is not None:
        try:
            d = np.asarray(given("differences"), dtype=np.float64)
        except (TypeError, ValueError) as exc:
            raise ValueError("differences must be a list of [u, v, w]") from exc
        if d.ndim != 2 or d.shape[1] != 3 or len(d) == 0 or not np.isfinite(d).all():
            raise ValueError("differences must be a list of [u, v, w]")
        if len(d) > CORRELATION_MAX_DIFFERENCES:
            raise ValueError(f"at most {CORRELATION_MAX_DIFFERENCES} pair differences are fitted")
        out["differences"] = d
    if given("symmetry") is not None:
        from nebula3d.symmetry import laue_group

        spec = given("symmetry")
        if not isinstance(spec, str) or len(spec) > 400:
            raise ValueError("symmetry must be a Laue class's name or its generators")
        group = laue_group(spec)
        out["symmetry_label"], out["symmetry_ops"] = group.label, list(group.ops)
    if given("modulation") is not None:
        k = _triple(given("modulation"), "modulation (k, r.l.u.)")
        if not any(k):
            raise ValueError("k = (0, 0, 0) is no modulation: leave it out")
        out["modulation"] = k
    if given("resolution_fwhm") is not None:
        w = given("resolution_fwhm")
        widths = _triple(w, "resolution_fwhm (Å⁻¹)") if isinstance(w, (list, tuple)) \
            else (_number(w, "resolution_fwhm (Å⁻¹)"),) * 3
        if any(x < 0 for x in widths):
            raise ValueError("the resolution's widths must not be negative")
        if any(widths):
            out["resolution_fwhm"] = widths
    if given("power") is not None:
        out["power"] = _number(given("power"), "power")
        if not 0 <= out["power"] <= 3:
            raise ValueError("power must be between 0 and 3")
    for name in ("r_max", "punch_radius", "min_sigma"):
        if given(name) is not None:
            out[name] = _number(given(name), name)
            if not out[name] > 0:
                raise ValueError(f"{name} must be positive")
    if given("isotropic") is not None:
        if not isinstance(given("isotropic"), bool):
            raise ValueError("isotropic must be true or false")
        out["isotropic"] = given("isotropic")
    if given("n_boot") is not None:
        n = given("n_boot")
        if isinstance(n, bool) or not isinstance(n, int) or not 0 <= n <= CORRELATION_MAX_BOOT:
            raise ValueError(f"n_boot must be a whole number from 0 to {CORRELATION_MAX_BOOT}")
        out["n_boot"] = n
    return out


def dpdf_correlation_lengths(path: Path, request: dict | None = None, *,
                             declared_by: Path | None = None) -> dict:
    """The correlation lengths of the ΔPDF's features at lattice translations
    (:func:`nebula3d.analysis.correlation_length.correlation_lengths`), for
    the page's panel.

    *request* holds the fit's settings, each optional: ``lat`` (the cell
    lengths the vectors are placed at, Å; the ΔPDF's own by default; a ΔPDF
    without a cell is read in this one, with right angles),
    ``differences`` (pair differences as fractions of the cell; the lattice
    vectors by default), ``symmetry`` (the point group the data were
    symmetrised with, as :func:`nebula3d.symmetry.laue_group` reads one: a
    preset's name or generators; by default the one *declared_by* declares),
    ``modulation`` (k, r.l.u.), ``resolution_fwhm``
    (Å⁻¹: one value, or three: the FWHM on a straight cut through the peak's
    centre along a*, b*, c*), ``power``, ``r_max`` (Å),
    ``isotropic``, ``punch_radius`` (Å⁻¹), ``min_sigma`` and ``n_boot``.
    *declared_by* is the file that declares the point group the data were
    symmetrised with, as :func:`dpdf_features` takes it.

    The answer holds ``lat`` (the lengths used), and either ``fit`` or
    ``refused``: why nothing was fitted (too few features, or too many
    vectors). ``fit`` carries the result's numbers (a bootstrap limit that
    was not measured is None) and ``points``, for a plot of the decay: for
    each value kept its |r| (Å), fitted ρ, value (σ, signed), ``gain``
    (|c|·E on the decay) and ``damping`` (E on the plateau).
    ``n_points`` says how many values there were. Raises ``ValueError`` for
    a malformed request.
    """
    from nebula3d.analysis.correlation_length import NoDecayMeasured, correlation_lengths
    from nebula3d.analysis.dpdf_features import TooManyVectors
    from nebula3d.server.volumes import declared_symmetry

    d = load_dpdf(path)
    args = _correlation_request(dict(request or {}), (d.lat_a, d.lat_b, d.lat_c))
    lengths = args.pop("lengths")
    if "symmetry_ops" not in args:
        label, ops = declared_symmetry(declared_by) if declared_by is not None else (None, None)
        args["symmetry_label"], args["symmetry_ops"] = label, ops
    axes, floor = (d.x_axis, d.y_axis, d.z_axis), None
    if d.in_angstrom:
        floor = dpdf_floor(path)
    else:  # units of a, b, c: in Å by the cell given, where σ and the origin's disk are found
        axes = (d.x_axis * lengths[0], d.y_axis * lengths[1], d.z_axis * lengths[2])
    out: dict[str, object] = {"lat": list(lengths), "refused": None, "fit": None}
    try:
        f = correlation_lengths(d.data, *axes, d.cell_angles, lengths, floor=floor, **args)
    except NoDecayMeasured as exc:
        out["refused"] = f"No decay measured: {exc}."
        return out
    except TooManyVectors as exc:
        out["refused"] = (f"Too many vectors to read ({exc.n_values}): "
                          "give r_max, or fewer pair differences.")
        return out

    def clean(x: float, digits: int = 4) -> float | None:
        return round(float(x), digits) + 0.0 if np.isfinite(x) else None

    def triple(v: tuple[float, float, float], digits: int = 4) -> list[float | None]:
        return [clean(x, digits) for x in v]

    # The plot's points: every feature, and the rest thinned evenly to the cap.
    size = np.abs(f.values)
    feature = size >= f.min_sigma
    keep = np.flatnonzero(feature)
    rest = np.flatnonzero(~feature)
    room = max(CORRELATION_MAX_POINTS - len(keep), 0)
    if len(rest) > room:
        pick = np.linspace(0, len(rest) - 1, room).round().astype(np.int64)
        rest = rest[pick] if room else rest[:0]
    shown = np.sort(np.concatenate([keep, rest]))
    gain = np.abs(f.pattern) * f.damping
    fwhm = None if f.resolution_sigma is None else [
        clean(s * 2.0 * float(np.sqrt(2.0 * np.log(2.0))), 6) for s in f.resolution_sigma]
    # The cell the operations were held against: the file's, or the one given for it.
    grouped_by = (f.grouped_by if d.in_angstrom else
                  f.grouped_by.replace("the cell the ΔPDF records", "the cell you typed"))
    out["fit"] = {
        "xi": triple(f.xi), "xi_low": triple(f.xi_low), "xi_high": triple(f.xi_high),
        "directions_uvw": [triple(v) for v in f.directions_uvw],
        "xi_axes": triple(f.xi_axes), "xi_axes_low": triple(f.xi_axes_low),
        "xi_axes_high": triple(f.xi_axes_high),
        "amplitude": clean(f.amplitude), "power": float(f.power), "plateau": clean(f.plateau),
        "scatter": clean(f.scatter), "noise": clean(f.noise),
        "sigma": float(f.sigma), "origin_radius": clean(f.origin_radius),
        "min_sigma": float(f.min_sigma),
        "n_vectors": f.n_vectors, "n_values": f.n_values, "n_features": f.n_features,
        "free_components": f.free_components, "grouped_by": grouped_by,
        "r_nearest": clean(f.r_nearest), "r_range": clean(f.r_range),
        "ceiling": clean(f.ceiling), "ceiling_from": f.ceiling_from, "n_boot": f.n_boot,
        "modulation": None if f.modulation is None else triple(f.modulation, 6),
        "pattern_agreement": None if f.pattern_agreement is None else clean(f.pattern_agreement),
        "resolution_fwhm": fwhm,
        "n_points": int(len(size)),
        "points": {
            "r": [clean(x, 3) for x in f.r[shown]],
            "rho": [clean(x, 4) for x in f.rho[shown]],
            "value": [clean(x, 3) for x in f.values[shown]],
            "gain": [clean(x, 4) for x in gain[shown]],
            "damping": [clean(x, 4) for x in f.damping[shown]],
        },
    }
    return out
