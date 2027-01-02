# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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
"""How a flight of stairs runs, read from its shape (fork, 2027-01-02): where each riser stands, how high each tread is,
how wide it is and which way it climbs. For the walking line in plans and the measures of stair sheets. Any flight will
do, also one from a linked file. No bpy. Metres."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SAME = 0.004  # m: treads closer than this in height are one
TURNS = 0.2  # m that the middle of a tread may lie beside the line of a straight flight


@dataclass
class Run:
    path: np.ndarray  # (n, 2) the walking line from the first riser to the last one
    levels: np.ndarray  # of the treads, the floor or landing it arrives at as the last
    foot: float  # where it starts
    rise: float
    axis: np.ndarray | None = None  # which way it climbs; None when it turns
    places: np.ndarray | None = None  # how far along the axis each riser stands, in the model
    sides: tuple[float, float] = (0.0, 0.0)  # its two sides, across the axis to the left
    arrives: bool = True  # its own shape has the last tread

    @property
    def risers(self) -> int:
        return len(self.levels)

    @property
    def top(self) -> float:
        return float(self.levels[-1])

    @property
    def across(self) -> np.ndarray:
        return np.array((-self.axis[1], self.axis[0]))

    def at(self, along: float, aside: float) -> np.ndarray:
        return self.axis * along + self.across * aside


def treads(verts: np.ndarray, tris: np.ndarray) -> list[tuple[float, np.ndarray]]:
    """[(height, (n, 3, 2) its triangles in plan)] from the lowest to the highest."""
    t = verts[tris]
    n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
    length = np.linalg.norm(n, axis=1)
    up = (n[:, 2] > 0.95 * np.maximum(length, 1e-12)) & (length > 1e-8)
    if not up.any():
        return []
    z, flat = t[up][:, :, 2].mean(axis=1), t[up][:, :, :2]
    order = np.argsort(z)
    z, flat = z[order], flat[order]
    parts = np.split(np.arange(len(z)), np.flatnonzero(np.diff(z) > SAME) + 1)
    return [(float(z[p].mean()), flat[p]) for p in parts]


def _middle(flat: np.ndarray) -> tuple[np.ndarray, float]:
    a, b = flat[:, 1] - flat[:, 0], flat[:, 2] - flat[:, 0]
    area = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / 2
    return (flat.mean(axis=1) * area[:, None]).sum(0) / max(float(area.sum()), 1e-12), float(area.sum())


def _straightened(axis: np.ndarray, flat: np.ndarray) -> np.ndarray:
    """The axis square to the front of a tread: the middles of treads with a notch for a post lie a little askew."""
    import shapely

    box = shapely.MultiPoint(flat.reshape(-1, 2)).minimum_rotated_rectangle
    if box.geom_type != "Polygon":
        return axis
    c = np.array(box.exterior.coords)
    best = max((d / np.linalg.norm(d) for d in np.diff(c, axis=0) if np.linalg.norm(d) > 1e-6), key=lambda d: d @ axis)
    return best if best @ axis > 0.97 else axis


def read(verts: np.ndarray, tris: np.ndarray, levels: list[float] = ()) -> Run | None:
    """levels: of the floors and landings it may arrive at. None when it has fewer than two treads."""
    if not len(verts) or not len(tris):
        return None
    found = treads(verts, tris)
    if len(found) < 2:
        return None
    areas = [_middle(f)[1] for _z, f in found]
    usual = float(np.median(areas))
    found = [one for one, area in zip(found, areas) if area > 0.15 * usual]  # not the edge of a plate
    if len(found) < 2:
        return None
    heights = np.array([z for z, _f in found])
    rise = float(np.median(np.diff(heights)))
    # a landing that is part of the shape lies much lower or higher than a step: what goes up evenly is the flight
    even = np.abs(np.diff(heights) - rise) < 0.25 * rise
    runs, start = [], 0
    for i, good in enumerate([*even, False]):
        if not good:
            runs.append((start, i + 1))
            start = i + 1
    a, b = max(runs, key=lambda r: r[1] - r[0])
    found, heights = found[a:b], heights[a:b]
    if len(found) < 2:
        return None
    rise = float(np.diff(heights).mean())
    middles = np.array([_middle(f)[0] for _z, f in found])
    reached = lambda z: any(abs(z - level) < 0.3 * rise for level in levels)
    arrives = not (reached(heights[-1] + rise) and not reached(heights[-1]))
    foot = float(heights[0] - rise)
    centre = middles.mean(0)
    _u, _s, vt = np.linalg.svd(middles - centre)
    axis = vt[0] if (middles[-1] - middles[0]) @ vt[0] > 0 else -vt[0]
    axis = _straightened(axis, found[len(found) // 2][1])
    across = np.array((-axis[1], axis[0]))
    off = (middles - centre) @ across
    along = (middles - centre) @ axis
    if np.abs(off[: len(off) - arrives or None]).max() > TURNS or (np.diff(along) <= 0).any():
        levels_ = heights if arrives else np.append(heights, heights[-1] + rise)
        return Run(middles, levels_, foot, rise, arrives=arrives)
    fronts = [float((f.reshape(-1, 2) @ axis).min()) for _z, f in found]
    sides = np.concatenate([f.reshape(-1, 2) @ across for _z, f in found[: len(found) - arrives or None]])
    low, high = float(sides.min()), float(sides.max())
    if not arrives:
        fronts.append(float((found[-1][1].reshape(-1, 2) @ axis).max()))
        heights = np.append(heights, heights[-1] + rise)
    middle = (low + high) / 2
    path = np.array([axis * fronts[0] + across * middle, axis * fronts[-1] + across * middle])
    return Run(path, heights, foot, rise, axis, np.array(fronts), (low, high), arrives)
