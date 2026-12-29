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
"""Snapping in a drawing: which cut outlines are near the pointer, and how far a snap reaches.

Upstream builds a mesh of every outline the drawing cuts for every movement of the mouse (about 9 ms for each wall on an
old laptop). Here all outlines are placed on the screen at once, and only those near the pointer are looked at. How far
a snap reaches came from the distance the free view was at before the drawing was opened; seen through the camera of a
drawing it is counted in pixels instead (fork)."""

import numpy as np

REACH_PX = 11.0  # as in the free view, where it is a hundredth of the distance
MARGIN_PX = 40.0
_kept: tuple = ((), None, None, None)  # the outlines, all their points, where each begins, whose they are


def _is_flat(rv3d) -> bool:
    return abs(rv3d.window_matrix[3][3] - 1.0) < 1e-6


def reach(area) -> float | None:
    """How far a snap reaches, in metres, seen through the camera of a drawing. None in any other view."""
    if area is None or area.type != "VIEW_3D":
        return None
    rv3d = area.spaces.active.region_3d
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    if rv3d is None or region is None or rv3d.view_perspective != "CAMERA" or not _is_flat(rv3d):
        return None
    return REACH_PX * 2.0 / (abs(rv3d.window_matrix[0][0]) * max(region.width, 1))


def _points(cache: dict):
    global _kept
    found = [(i, v[0]) for i, v in cache.items() if v[0] and v[1]]
    if len(found) != len(_kept[0]) or any(a[0] != b[0] or a[1] is not b[1] for a, b in zip(found, _kept[0])):
        if found:
            parts = [np.asarray(verts, dtype=float).reshape(-1, 3) for _i, verts in found]
            starts = np.cumsum([0, *(len(p) for p in parts[:-1])])
            _kept = (found, np.concatenate(parts), starts, np.array([i for i, _v in found]))
        else:
            _kept = ((), None, None, None)
    return _kept[1:]


def near(context, event, cache: dict, fills: dict, margin: float = MARGIN_PX) -> list[int]:
    """The ids of the elements whose outline is near the pointer; of all of them where that cannot be told."""
    others = [i for i in fills if fills[i] and (i not in cache or not cache[i][0] or not cache[i][1])]
    rv3d, region = context.region_data, context.region
    points, starts, ids = _points(cache)
    if points is None:
        return others
    if not _is_flat(rv3d):
        return [*(int(i) for i in ids), *others]
    matrix = np.array(rv3d.perspective_matrix)
    seen = points @ matrix[:2, :3].T + matrix[:2, 3]
    seen = (seen + 1.0) * 0.5 * (region.width, region.height)
    low, high = np.minimum.reduceat(seen, starts), np.maximum.reduceat(seen, starts)
    mouse = np.array((event.mouse_region_x, event.mouse_region_y), dtype=float)
    close = ((low - margin <= mouse) & (high + margin >= mouse)).all(axis=1)
    return [*(int(i) for i in ids[close]), *others]
