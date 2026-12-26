"""Interactive 3D-DeltaPDF comparison for multiple related files.

Shows one row per DeltaPDF file × three lattice-plane real-space cuts:

    col 0: x_H – y_K  (at z_L = cut)   drawn at γ
    col 1: x_H – z_L  (at y_K = cut)   drawn at β
    col 2: y_K – z_L  (at x_H = cut)   drawn at α

Each section is drawn at its file's real cell angle (its unit cell's α/β/γ,
90° if absent), so on-screen distances are true Å.  A file without a unit cell
is labelled in units of a, b, c instead.

Each column (plane) uses its own colour scale: p<PERCENTILE> of |DeltaPDF| at
r > 3 Å in that plane's central slice, pooled across all loaded files. Related
files are directly comparable *within* a plane, while every plane uses its full
dynamic range. The contrast × slider multiplies these.

Run::

    PYTHONPATH=src MPLCONFIGDIR=/tmp/mpl \\
      python3 examples/explore_delta_pdf_multi.py

Env:
    PDF_FILES comma-separated DeltaPDF .h5 paths. If unset, auto-detects up to
              three newest data/processed/*_delta_pdf.h5 files.
    PDF_LABELS optional comma-separated row labels matching PDF_FILES.
    RMAX      display half-window in Å for all axes (default: 50;
              without a cell: in units of a, b, c, default ÷ 2π)
    PERCENTILE global colour-scale percentile at r > 3 Å (default: 98)
    CONTRAST_MIN / CONTRAST_MAX  contrast-× slider range (default: 0.1 / 20)
"""
import os
import sys
from pathlib import Path

import matplotlib

SMOKE = bool(int(os.environ.get("SMOKE", "0")))
matplotlib.use("Agg" if SMOKE else "macosx")

import matplotlib.pyplot as plt
import numpy as np
from _axis_units import pdf_units
from matplotlib.widgets import CheckButtons, Slider

from nebula3d.analysis.delta_pdf import real_space_radius
from nebula3d.io import load_delta_pdf
from nebula3d.visualization.slices import draw_unit_cell, oblique_transform

HERE = Path(__file__).resolve().parent
PROC = HERE.parent / "data" / "processed"

PCT = float(os.environ.get("PERCENTILE", "98.0"))
CMIN = float(os.environ.get("CONTRAST_MIN", "0.1"))
CMAX = float(os.environ.get("CONTRAST_MAX", "20.0"))


def _resolve_files() -> list[tuple[str, Path]]:
    """Return ``(label, path)`` pairs for DeltaPDF files."""
    files_env = os.environ.get("PDF_FILES", "").strip()
    if files_env:
        paths = [Path(p.strip()) for p in files_env.split(",") if p.strip()]
    else:
        paths = sorted(
            PROC.glob("*_delta_pdf.h5"), key=lambda q: q.stat().st_mtime,
            reverse=True,
        )[:3]
        paths.reverse()
    if not paths:
        sys.exit("no DeltaPDF files found: set PDF_FILES=/path/a.h5,/path/b.h5")

    labels_env = os.environ.get("PDF_LABELS", "").strip()
    labels = [x.strip() for x in labels_env.split(",")] if labels_env else []
    out = []
    for i, path in enumerate(paths):
        label = labels[i] if i < len(labels) and labels[i] else path.stem.replace("_delta_pdf", "")
        out.append((label, path))
    return out


# ------------------------------------------------------------------
# load all three ΔPDF files
# ------------------------------------------------------------------
items = _resolve_files()
datasets = {}
labels = []
REF = None   # the first file's units: RMAX and the cut sliders are in these
for label, p in items:
    if not p.exists():
        sys.exit(f"DeltaPDF file does not exist for {label}: {p}")
    labels.append(label)
    print(f"loading {label}: {p.name} ...", flush=True)
    pdf = load_delta_pdf(p)  # either file layout
    units = pdf_units(pdf)
    if REF is None:
        REF = units
        RMAX = float(os.environ.get("RMAX", 50.0 * REF.per_angstrom))
    to_own = units.per_angstrom / REF.per_angstrom
    rmax = RMAX * to_own
    data, x, y, z = pdf.data, pdf.x_axis, pdf.y_axis, pdf.z_axis
    apod = str(pdf.logs.get("apodization", "?"))
    lat = pdf.cell  # (a, b, c, α, β, γ) or None
    alpha, beta, gamma = lat[3:] if lat is not None else (90.0, 90.0, 90.0)
    angles = [gamma, beta, alpha]  # per column: x_H–y_K, x_H–z_L, y_K–z_L
    # Crop of the native (oblique) axes that fills the ±RMAX display square: a
    # section at angle θ needs v up to RMAX/sin θ and h up to RMAX·(1 + |cot θ|).
    crop = rmax * max(max(1.0 + abs(np.cos(np.radians(t))) / np.sin(np.radians(t)),
                          1.0 / np.sin(np.radians(t))) for t in angles)
    mx = np.abs(x) <= crop
    my = np.abs(y) <= crop
    mz = np.abs(z) <= crop
    datasets[label] = dict(data=data, x=x, y=y, z=z, apod=apod, lat=lat,
                           units=units, to_own=to_own, rmax=rmax,
                           angles=angles, mx=mx, my=my, mz=mz,
                           xw=x[mx], yw=y[my], zw=z[mz])
    print(f"  shape={data.shape}  apod={apod}", flush=True)

def nidx(ax, v):
    return int(np.argmin(np.abs(ax - v)))


def _slices(d, ix, iy, iz):
    mx, my, mz, data = d["mx"], d["my"], d["mz"], d["data"]
    return [
        data[np.ix_(mx, my, [iz])][:, :, 0],
        data[np.ix_(mx, [iy], mz)][:, 0, :],
        data[np.ix_([ix], my, mz)][0, :, :],
    ]


# ------------------------------------------------------------------
# per-plane colour scale: p<PCT> of |ΔPDF| at r>3 Å in each plane's central
# slice, pooled across all loaded files.  Each column (plane) gets its own
# scale, so the files stay directly comparable *within* a plane and every
# plane uses its full dynamic range — a single global scale washes the weaker
# planes out and saturates the stronger ones.  The contrast × slider multiplies
# these.  The central slices computed here are reused as the initial panels.
# ------------------------------------------------------------------
print(f"computing per-plane colour scale (p{PCT:.0f} at r>3 Å) ...", flush=True)
central = {}
_col_vals = [[], [], []]
for label in labels:
    d = datasets[label]
    central[label] = _slices(d, nidx(d["x"], 0.0), nidx(d["y"], 0.0), nidx(d["z"], 0.0))
    a12 = [(d["xw"], d["yw"]), (d["xw"], d["zw"]), (d["yw"], d["zw"])]
    for ci, (img, (a1, a2), angle) in enumerate(zip(central[label], a12, d["angles"])):
        # true in-plane r > 3 Å, inside the displayed ±RMAX square
        h, v = a1[:, None], a2[None, :]
        cos_t = 0.0 if angle == 90.0 else np.cos(np.radians(angle))
        sin_t = 1.0 if angle == 90.0 else np.sin(np.radians(angle))
        rr = ((real_space_radius(h, v, 0.0, (90.0, 90.0, angle)) > 3.0 * d["units"].per_angstrom)
              & (np.abs(h + v * cos_t) <= d["rmax"]) & (np.abs(v * sin_t) <= d["rmax"]))
        _col_vals[ci].append(np.abs(img[rr]))
vmax_col = [max(float(np.percentile(np.concatenate(v), PCT)), 1e-6) for v in _col_vals]
del _col_vals
print("  per-plane vmax = "
      + ", ".join(f"{p}±{vmax_col[i]:.4g}" for i, p in enumerate(["H-K", "H-L", "K-L"])),
      flush=True)

# use first dataset's axes for the shared cut sliders
ref = datasets[labels[0]]

# ------------------------------------------------------------------
# figure layout: 3 rows × 3 cols
# ------------------------------------------------------------------
fig, axes = plt.subplots(len(labels), 3, figsize=(21, 5.5 * len(labels)), squeeze=False)
plt.subplots_adjust(left=0.05, right=0.99, bottom=0.16, top=0.93,
                    wspace=0.26, hspace=0.42)

COL_PLANES = ["x_H – y_K  (z_L cut)", "x_H – z_L  (y_K cut)", "y_K – z_L  (x_H cut)"]

panels = {}   # panels[temp][col] = AxesImage

for ri, label in enumerate(labels):
    d = datasets[label]
    imgs0 = central[label]
    a12 = [(d["xw"], d["yw"]), (d["xw"], d["zw"]), (d["yw"], d["zw"])]

    u = d["units"]
    xlabels = [f"x_H ({u.x})", f"x_H ({u.x})", f"y_K ({u.y})"]
    ylabels = [f"y_K ({u.y})", f"z_L ({u.z})", f"z_L ({u.z})"]

    panels[label] = []
    for ci, (img, (a1, a2), xl, yl, plane, angle) in enumerate(
            zip(imgs0, a12, xlabels, ylabels, COL_PLANES, d["angles"])):
        ax = axes[ri][ci]
        im = ax.imshow(img.T, origin="lower", aspect="equal",
                       extent=[a1[0], a1[-1], a2[0], a2[-1]],
                       transform=oblique_transform(ax, angle),
                       cmap="RdBu_r", vmin=-vmax_col[ci], vmax=vmax_col[ci],
                       interpolation="bilinear")
        ax.set_xlim(-d["rmax"], d["rmax"])
        ax.set_ylim(-d["rmax"], d["rmax"])
        ax.set_title(f"{label}  {plane}", fontsize=10)
        ax.set_xlabel(xl, fontsize=8)
        ax.set_ylabel(yl if abs(angle - 90.0) < 1e-6
                      else f"⊥ {xl};  {yl.split()[0]} at {angle:.1f}°",
                      fontsize=8)
        fig.colorbar(im, ax=ax, shrink=0.7)
        panels[label].append(im)

# ------------------------------------------------------------------
# unit-cell gridlines (one set per dataset row, toggleable)
# ------------------------------------------------------------------
gridlines_all = []
for ri, label in enumerate(labels):
    d = datasets[label]
    lat = d["lat"]
    if lat is None:
        continue
    a_len, b_len, c_len = lat[:3]
    panel_axes = [(d["xw"], d["yw"]), (d["xw"], d["zw"]), (d["yw"], d["zw"])]
    spacings = [(a_len, b_len), (a_len, c_len), (b_len, c_len)]
    for ax, (a1, a2), (sx, sy), angle in zip(axes[ri], panel_axes, spacings,
                                             d["angles"]):
        gridlines_all.extend(draw_unit_cell(ax, (a1[0], a1[-1]), (a2[0], a2[-1]),
                                            sx, sy, angle))

# ------------------------------------------------------------------
# sliders
# ------------------------------------------------------------------
axc = "lightgoldenrodyellow"
ax_sx = plt.axes([0.07, 0.118, 0.55, 0.022], facecolor=axc)
ax_sy = plt.axes([0.07, 0.080, 0.55, 0.022], facecolor=axc)
ax_sz = plt.axes([0.07, 0.042, 0.55, 0.022], facecolor=axc)
ax_sc = plt.axes([0.76, 0.080, 0.18, 0.022], facecolor=axc)
s_x = Slider(ax_sx, f"x_H cut ({REF.x})", float(ref["x"].min()), float(ref["x"].max()), valinit=0.0)
s_y = Slider(ax_sy, f"y_K cut ({REF.y})", float(ref["y"].min()), float(ref["y"].max()), valinit=0.0)
s_z = Slider(ax_sz, f"z_L cut ({REF.z})", float(ref["z"].min()), float(ref["z"].max()), valinit=0.0)
s_c = Slider(ax_sc, "contrast ×", CMIN, CMAX, valinit=1.0)

ax_chk = plt.axes([0.76, 0.028, 0.18, 0.040])
ax_chk.set_frame_on(False)
chk = CheckButtons(ax_chk, ["unit cells"], [True])


def _toggle_grid(_label):
    vis = chk.get_status()[0]
    for ln in gridlines_all:
        ln.set_visible(vis)
    fig.canvas.draw_idle()


chk.on_clicked(_toggle_grid)


def update(_):
    c = s_c.val
    for label in labels:
        d = datasets[label]
        ix = nidx(d["x"], s_x.val * d["to_own"])
        iy = nidx(d["y"], s_y.val * d["to_own"])
        iz = nidx(d["z"], s_z.val * d["to_own"])
        imgs = _slices(d, ix, iy, iz)
        titles = [
            f"{label}  x_H–y_K  (z_L={d['z'][iz]:+.1f} {d['units'].z})",
            f"{label}  x_H–z_L  (y_K={d['y'][iy]:+.1f} {d['units'].y})",
            f"{label}  y_K–z_L  (x_H={d['x'][ix]:+.1f} {d['units'].x})",
        ]
        for ci, (im, img, ttl) in enumerate(zip(panels[label], imgs, titles)):
            im.set_data(img.T)
            im.set_clim(-vmax_col[ci] * c, vmax_col[ci] * c)   # per-plane scale × contrast
            im.axes.set_title(ttl, fontsize=10)
    fig.canvas.draw_idle()


for s in (s_x, s_y, s_z, s_c):
    s.on_changed(update)

fig.suptitle(
    f"3D-DeltaPDF comparison  ·  ±{RMAX:.3g} {REF.r}  ·  per-plane scale "
    "(files comparable within a column)  — drag cut sliders; contrast × to rescale",
    y=0.975, fontsize=13,
)

if SMOKE:
    out = HERE / "_delta_pdf_multi_smoke.png"
    fig.savefig(out, dpi=100, bbox_inches="tight")
    print(f"[SMOKE] saved {out.name}", flush=True)
else:
    print("Drag the cut sliders to move each orthogonal plane. "
          "Close the window to exit.", flush=True)
    plt.show()
