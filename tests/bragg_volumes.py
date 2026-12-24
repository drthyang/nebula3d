# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Tsung-han Yang
"""Synthetic volumes with Bragg peaks of a known shape, for the tests.

``thin`` builds a volume over the H = 0 and ±1 planes with one peak shape at
every integer node, and ``gauss`` is a Gaussian shape for it. They were in
tests/test_bragg_sense.py, which also imports the native server
(``nebula3d.server.app``, whose job manager imports multiprocessing). A test
module that needs only the volumes imports them from here, so it still
collects where the native server cannot be imported: in Pyodide (the wasm32
CI job). Only synthetic data: never a measured volume.
"""

from __future__ import annotations

import math

import numpy as np

from nebula3d.core import HKLVolume

STEP = 0.05
SPAN = 5.0


def thin(shape, *, cell=(4.5, 4.5, 4.5), step=STEP, span=SPAN, noise=0.01, seed=0,
         symmetrise=False):
    """A volume over H = ±1.05 and K, L = ±span with a peak of *shape* at every
    node of the H = 0 and ±1 planes past |Q| = 1 Å⁻¹, on a flat level with noise."""
    rng = np.random.default_rng(seed)
    h = np.arange(-21, 22) * step
    k = np.arange(-span, span + step / 2, step)
    ub = np.diag([2 * math.pi / c for c in cell])
    kk, ll = np.meshgrid(k, k, indexing="ij")
    data = np.zeros((h.size, k.size, k.size))
    for ih, hv in enumerate(h):
        hn = round(hv)
        if abs(hv - hn) > 0.2:
            continue
        for kn in range(-int(span) + 1, int(span)):
            for ln in range(-int(span) + 1, int(span)):
                q = float(np.linalg.norm(ub @ [hn, kn, ln]))
                if q < 1.0:
                    continue
                data[ih] += shape((kk - kn) / step, (ll - ln) / step, (hv - hn) / step, q)
    data += 1.0 + noise * rng.standard_normal(data.shape)
    if symmetrise:
        data = sum(data[::a, ::b, ::c] for a in (1, -1) for b in (1, -1) for c in (1, -1)) / 8
    return HKLVolume.from_arrays(data, (h[0], h[-1]), (k[0], k[-1]), (k[0], k[-1]), ub_matrix=ub)


def gauss(sx, sy, angle=0.0, amp=5.0):
    """A Gaussian in voxels, its axes sx, sy turned by *angle* degrees in the K–L plane."""
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))

    def f(dk, dl, dh, q):
        u, v = c * dk + s * dl, -s * dk + c * dl
        return amp * np.exp(-0.5 * ((u / sx) ** 2 + (v / sy) ** 2 + dh**2))

    return f
