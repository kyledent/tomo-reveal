# Copyright (c) 2026, Diamond Light Source
# SPDX-License-Identifier: Apache-2.0
"""Volume helpers that run outside ChimeraX (numpy + mrcfile):

* :func:`split_labels` - one binary mask MRC per class of a label volume;
* :func:`make_phantom` - a small synthetic tomogram with three segmentation
  classes, for trying the tool and for its tests.
"""
from __future__ import annotations

import os
from typing import Dict, List, Optional


def _write(path: str, data, voxel: float) -> None:
    import mrcfile

    with mrcfile.new(path, overwrite=True) as m:
        m.set_data(data)
        m.voxel_size = voxel


def split_labels(path: str, out_dir: str, names: Optional[Dict[int, str]] = None) -> List[str]:
    """Write ``<out_dir>/<name>.mrc`` (int8, 0/1) for every non-zero value in
    the label volume ``path``; voxel size and origin are carried over."""
    import mrcfile
    import numpy as np

    names = names or {}
    os.makedirs(out_dir, exist_ok=True)
    written = []
    with mrcfile.mmap(path, permissive=True) as src:
        voxel = src.voxel_size.copy()
        origin = src.header.origin.copy()
        nstart = (src.header.nxstart, src.header.nystart, src.header.nzstart)
        values = [int(v) for v in np.unique(src.data) if v != 0]
        for value in values:
            name = names.get(value, f"label_{value}")
            out = os.path.join(out_dir, f"{name}.mrc")
            with mrcfile.new(out, overwrite=True) as dst:
                dst.set_data((src.data == value).astype(np.int8))
                dst.voxel_size = voxel
                dst.header.origin = origin
                dst.header.nxstart, dst.header.nystart, dst.header.nzstart = nstart
            written.append(out)
    return written


def make_phantom(out_dir: str, shape=(96, 192, 192), voxel: float = 10.0, seed: int = 0,
                 noise: float = 1.0) -> Dict[str, str]:
    """A synthetic tomogram (dark features on a noisy background) with three
    classes - vesicle membranes, globular particles, a filament - written as
    the tomogram, one binary mask per class, and one label volume.

    Returns ``{name: path}``.  Purely geometric: it is test input for the
    animation, not a simulation of anything.
    """
    import numpy as np

    rng = np.random.default_rng(seed)
    nz, ny, nx = shape
    z, y, x = np.mgrid[0:nz, 0:ny, 0:nx].astype(np.float32)

    membrane = np.zeros(shape, bool)
    centres = []
    for _ in range(3):
        r = rng.uniform(0.18, 0.3) * nz * 1.0
        c = np.array([rng.uniform(r, nz - r) if nz > 2 * r else nz / 2,
                      rng.uniform(r + 4, ny - r - 4), rng.uniform(r + 4, nx - r - 4)])
        d = np.sqrt((z - c[0]) ** 2 + (y - c[1]) ** 2 + (x - c[2]) ** 2)
        membrane |= np.abs(d - r) < 1.5
        centres.append((c, r))

    particles = np.zeros(shape, bool)
    placed = 0
    while placed < 40:
        c = np.array([rng.uniform(6, nz - 6), rng.uniform(6, ny - 6), rng.uniform(6, nx - 6)])
        if any(abs(np.linalg.norm(c - vc) - vr) < 6 for vc, vr in centres):
            continue
        particles |= (z - c[0]) ** 2 + (y - c[1]) ** 2 + (x - c[2]) ** 2 < 3.0 ** 2
        placed += 1
    particles &= ~membrane

    t = np.linspace(0, 1, 400)[:, None]
    p0 = np.array([nz * 0.2, ny * 0.1, nx * 0.05])
    p1 = np.array([nz * 0.8, ny * 0.9, nx * 0.95])
    pts = p0 + (p1 - p0) * t
    pts[:, 0] += 6 * np.sin(t[:, 0] * 6.0)
    filament = np.zeros(shape, bool)
    for p in pts:
        k0, j0, i0 = (int(round(v)) for v in p)
        sl = (slice(max(0, k0 - 3), k0 + 4), slice(max(0, j0 - 3), j0 + 4), slice(max(0, i0 - 3), i0 + 4))
        filament[sl] |= (z[sl] - p[0]) ** 2 + (y[sl] - p[1]) ** 2 + (x[sl] - p[2]) ** 2 < 2.0 ** 2
    filament &= ~(membrane | particles)

    labels = np.zeros(shape, np.int8)
    labels[membrane] = 1
    labels[particles] = 2
    labels[filament] = 3
    tomo = rng.normal(0.0, noise, shape).astype(np.float32)
    tomo -= 2.5 * (labels > 0)

    os.makedirs(out_dir, exist_ok=True)
    paths = {}
    for name, data in (("tomogram", tomo), ("membranes", membrane.astype(np.int8)),
                       ("particles", particles.astype(np.int8)),
                       ("filament", filament.astype(np.int8)), ("labels", labels)):
        paths[name] = os.path.join(out_dir, f"{name}.mrc")
        _write(paths[name], data, voxel)
    return paths
