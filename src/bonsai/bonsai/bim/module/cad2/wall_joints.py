# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
#
# This file is part of Bonsai.
#
# Bonsai is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Bonsai is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Bonsai.  If not, see <http://www.gnu.org/licenses/>.

# This file was generated with the assistance of an AI coding tool.
"""No line between walls that are the same wall to the eye (fork, 2027-01-01).

A model has one wall per side of the house and per storey. Each gave its own outline, so a plan had a heavy diagonal in
every corner and a facade a line at every floor. Where two walls of the same type meet, the line between them goes:
- where a wall is cut: the part of its outline that lies against the other wall;
- seen from outside: an edge where the surface goes on, flush, in the other wall. A corner of the house stays.
Two walls lying in the same place (a copy left behind) are not a joint: both stay as they are."""

from __future__ import annotations

import numpy as np

NEAR = 0.0015  # m: walls this close meet
LEAST = 0.002  # m: shorter pieces are not worth a line
ALONG = 0.9995  # how parallel (about 2 degrees)


def signature(entity):
    """Walls with the same one are drawn as one. None: this wall is never joined."""
    import ifcopenshell.util.element

    element_type = ifcopenshell.util.element.get_type(entity)
    if element_type is not None:
        return element_type.id()
    material = ifcopenshell.util.element.get_material(entity, should_skip_usage=True)
    return material.id() if material is not None else None


def _pressed(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """a, b (P,1,3): the outward directions of the cut faces. Against each other: a joint."""
    return (a[:, 0] * b[:, 0]).sum(axis=1) < -ALONG


def _flush(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """a, b (P,2,3): the two faces at each edge. One pair lies against each other, the other pair is one surface."""
    hit = np.zeros(len(a), bool)
    for i in (0, 1):
        for j in (0, 1):
            against = (a[:, i] * b[:, j]).sum(axis=1) < -ALONG
            hit |= against & ((a[:, 1 - i] * b[:, 1 - j]).sum(axis=1) > ALONG)
    return hit


def without(
    seg: np.ndarray, faces: np.ndarray, wall: np.ndarray, kind: np.ndarray, axis_x: np.ndarray, axis_y: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """seg (S,2,3) without what lies in a joint, and which line each piece came from.

    faces: (S,1,3) the outward direction at a cut line, or (S,2,3) of the two faces at an edge (NaN: there is no face).
    wall: which wall each line is of. kind: a number per signature, -1 = never joined."""
    import shapely

    every = np.arange(len(seg))
    may = np.flatnonzero(kind >= 0)
    if len(np.unique(wall[may])) < 2:
        return seg, every
    a, b = seg[may, 0].astype(np.float64), seg[may, 1].astype(np.float64)
    length = np.linalg.norm(b - a, axis=1)
    way = (b - a) / np.maximum(length, 1e-12)[:, None]
    flat = shapely.linestrings(np.stack([np.column_stack((p @ axis_x, p @ axis_y)) for p in (a, b)], axis=1))
    i, j = shapely.STRtree(flat).query(shapely.buffer(shapely.envelope(flat), NEAR), predicate="intersects")
    of, k = wall[may], kind[may]
    keep = (of[i] != of[j]) & (k[i] == k[j]) & (length[i] > 0) & (length[j] > 0)
    i, j = i[keep], j[keep]
    keep = np.abs((way[i] * way[j]).sum(axis=1)) > ALONG
    i, j = i[keep], j[keep]
    # where line j begins and ends along line i, and how far it lies from it there
    ta, tb = (((p[j] - a[i]) * way[i]).sum(axis=1) for p in (a, b))
    t0, t1 = np.maximum(np.minimum(ta, tb), 0.0), np.minimum(np.maximum(ta, tb), length[i])
    middle = a[i] + way[i] * ((t0 + t1) / 2)[:, None]
    off = middle - a[j]
    off -= way[j] * (off * way[j]).sum(axis=1)[:, None]
    # a short piece counts when all of it lies there: triangles that meet near a layer cut the outline in such
    keep = (t1 - t0 > np.minimum(LEAST, length[i] / 2)) & (np.linalg.norm(off, axis=1) < NEAR)
    i, j, t0, t1 = i[keep], j[keep], t0[keep], t1[keep]
    f = faces[may]
    with np.errstate(invalid="ignore"):
        keep = (_pressed if f.shape[1] == 1 else _flush)(f[i], f[j])
    i, t0, t1 = i[keep], t0[keep], t1[keep]
    if not len(i):
        return seg, every
    pieces, source = [], []
    for n in np.unique(i):
        at = 0.0
        mine = i == n
        for s, e in sorted(zip(t0[mine], t1[mine])):
            if s - at > LEAST:
                pieces.append((a[n] + way[n] * at, a[n] + way[n] * s))
                source.append(may[n])
            at = max(at, e)
        if length[n] - at > LEAST:
            pieces.append((a[n] + way[n] * at, b[n]))
            source.append(may[n])
    whole = np.setdiff1d(every, may[np.unique(i)])
    if not pieces:
        return seg[whole], whole
    return np.concatenate((seg[whole], np.array(pieces, seg.dtype))), np.concatenate((whole, np.array(source, int)))
