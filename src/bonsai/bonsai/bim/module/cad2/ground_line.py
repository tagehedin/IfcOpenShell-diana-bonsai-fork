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
"""The ground line of a section or an elevation (fork, 2027-01-01).

A terrain is a closed block: cut, it also gives a line along its underside, down its ends and round the hole for the
building's floors. On a drawing only the surface of the ground is a line, and a heavy one, on a layer of its own so
that it does not get the thin grey pen of trees and plants.
"""

from __future__ import annotations

import json

import numpy as np
import shapely

UPWARD = 1e-3  # of the normal: less is the underside or an end of the block
BESIDE = 15.0  # mm round a building's floor: the upright edge of the ground stands there


def data_of(entity) -> dict:
    """What the terrain was made from (bim/module/terrain), {} if it can not be read."""
    import ifcopenshell.util.element

    try:
        data = json.loads(ifcopenshell.util.element.get_pset(entity, "AS_Terrain", "Data") or "{}")
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _under_building(data: dict):
    shapes = []
    for cut in data.get("cuts") or []:
        try:
            shapes.append(shapely.Polygon(cut["points"], cut.get("holes")).buffer(BESIDE, join_style="mitre"))
        except (ValueError, TypeError, KeyError):
            continue
    return shapely.union_all(shapes, grid_size=0.1) if shapes else None


def surface(segments: np.ndarray, corners: np.ndarray, data: dict | None = None, matrix=None) -> np.ndarray:
    """The cut lines (N,2,3) of a terrain that lie on its surface, in the open.

    corners: the triangle (3,3) each line came from. data and matrix: the terrain's own, to leave out what lies under
    the building. Without them (a linked model) the line goes on there, just below the floor."""
    normal = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    up = normal[:, 2] > np.linalg.norm(normal, axis=1) * UPWARD
    segments = np.asarray(segments, np.float64)[up]
    under = _under_building(data) if data and matrix is not None else None
    if under is None or not len(segments):
        return segments.astype(np.float32)
    inverse = np.linalg.inv(np.array(matrix, np.float64))
    local = (segments @ inverse[:3, :3].T + inverse[:3, 3]) * 1000
    shapely.prepare(under)
    out = []
    for world, flat in zip(segments, local[:, :, :2]):
        long = float(np.linalg.norm(flat[1] - flat[0]))
        if long < 1.0:  # upright
            if not under.intersects(shapely.Point(flat.mean(axis=0))):
                out.append(world)
            continue
        for part in shapely.get_parts(shapely.LineString(flat).difference(under)):
            ends = shapely.get_coordinates(part)
            if len(ends) < 2:
                continue
            t = np.linalg.norm(ends[[0, -1]] - flat[0], axis=1) / long
            out.append(world[0] + (world[1] - world[0]) * t[:, None])
    return np.array(out, np.float32).reshape(-1, 2, 3)


DEEP = 100.0  # m: how far down the earth goes


def earth(data: dict, matrix, point, axis_x, half: float):
    """The earth in an upright view as a shape (metres along the view, height), None where the ground is not in it.

    As the ground was before a floor or a paving was let into it."""
    from bonsai.bim.module.terrain import logic

    if not data.get("size"):
        return None
    ground = logic.Ground({**logic.DEFAULTS, **data, "cuts": []})
    inverse = np.linalg.inv(np.array(matrix, np.float64))
    along = np.linspace(-half, half, max(2, min(2000, round(half * 8))) + 1)
    world = np.asarray(point, np.float64) + along[:, None] * np.asarray(axis_x, np.float64)
    flat = (world @ inverse[:3, :3].T + inverse[:3, 3])[:, :2] * 1000
    inside = ((flat >= 0) & (flat <= ground.data["size"])).all(axis=1)
    if inside.sum() < 2:
        return None
    along, flat = along[inside], flat[inside]
    top = np.column_stack((along, ground.heights(flat) / 1000 + float(np.array(matrix)[2][3])))
    low = float(top[:, 1].min()) - DEEP
    return shapely.Polygon(np.vstack((top, [(along[-1], low), (along[0], low)])))


def outline(earths, point, axis_x) -> np.ndarray:
    """The border of the earth as lines (N,2,3) in the view's plane."""
    ring = shapely.get_coordinates(earths.exterior)
    world = np.asarray(point, np.float64) + ring[:, :1] * np.asarray(axis_x, np.float64)
    world[:, 2] = ring[:, 1]
    return np.stack((world[:-1], world[1:]), axis=1)


def in_the_open(segments: np.ndarray, earths, point, axis_x) -> np.ndarray:
    """The lines (N,2,3) of an elevation without what lies in the earth: a paving shows the edge that stands up."""
    point, axis_x = np.asarray(point, np.float64), np.asarray(axis_x, np.float64)
    segments = np.asarray(segments, np.float64).reshape(-1, 2, 3)
    if not len(segments) or earths is None or earths.is_empty:
        return segments.astype(np.float32)
    flat = np.stack(((segments - point) @ axis_x, segments[:, :, 2]), axis=2)
    shapely.prepare(earths)
    lines = shapely.linestrings(flat)
    hit = shapely.intersects(earths, lines)
    out = [segments[~hit]]
    for world, line in zip(segments[hit], lines[hit]):
        ends = shapely.get_coordinates(line)
        long = float(np.linalg.norm(ends[1] - ends[0]))
        if long < 1e-6:
            continue
        for part in shapely.get_parts(line.difference(earths)):
            of = shapely.get_coordinates(part)
            if len(of) > 1 and part.length > 1e-4:
                t = np.linalg.norm(of[[0, -1]] - ends[0], axis=1) / long
                out.append((world[0] + (world[1] - world[0]) * t[:, None])[None])
    return np.concatenate(out).astype(np.float32)
