# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 diana-bonsai-fork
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
"""The sides of a roof with the same slope everywhere, in plan. Metres."""

from __future__ import annotations

import math

import shapely
from mathutils import Matrix, Vector


class RoofError(Exception):
    pass


def sides(outline: list[tuple[float, float]], slope: float, holes: list | None = None, top: float = 0.0) -> list[dict]:
    """One dict per side: the eaves edge's start and direction, and its polygons in plan (more than one when a hole
    splits the side). top: width of a square opening at the highest place, 0 for none."""
    from bpypolyskel import bpypolyskel

    polygon = shapely.Polygon(outline)
    if not polygon.is_valid or polygon.area < 0.01:
        raise RoofError("The outline crosses itself")
    polygon = shapely.geometry.polygon.orient(shapely.simplify(polygon, 0.0005))  # no corners on a straight eave
    points = [Vector((x, y, 0.0)) for x, y in polygon.exterior.coords[:-1]]
    count = len(points)
    eaves = [p.copy() for p in points]
    faces = bpypolyskel.polygonize(points, 0, count, None, 0.0, math.tan(slope), None, None)
    cut = [shapely.Polygon(h) for h in holes or []]
    if top:
        ridge = max(points, key=lambda p: p.z)
        highest = [p for p in points if ridge.z - p.z < 0.001]
        middle = sum(highest, Vector()) / len(highest)
        cut.append(shapely.box(middle.x - top / 2, middle.y - top / 2, middle.x + top / 2, middle.y + top / 2))
    cut = shapely.unary_union(cut) if cut else None
    out = []
    for face in faces:
        edges = [(a, b) for a, b in zip(face, face[1:] + face[:1]) if a < count and b == (a + 1) % count]
        if len(edges) != 1:
            raise RoofError("This outline is too complicated for one slope")
        start, end = (eaves[i] for i in edges[0])
        area = shapely.Polygon([(points[i].x, points[i].y) for i in face])
        if cut is not None:
            area = area.difference(cut)
        parts = [p for p in getattr(area, "geoms", [area]) if p.geom_type == "Polygon" and p.area > 1e-6]
        out.append({"start": start.to_2d(), "direction": (end - start).to_2d().normalized(), "parts": parts})
    covered = sum(p.area for side in out for p in side["parts"])
    wanted = polygon.area if cut is None else polygon.difference(cut).area
    if abs(covered - wanted) > 0.001 * max(wanted, 1.0):
        raise RoofError("This outline is too complicated for one slope")
    return out


def placement(side: dict, level: float, slope: float) -> tuple[Matrix, Matrix]:
    """(the side laid flat, the side sloped): X along the eaves, Y up the slope, so its top starts at the level."""
    along = side["direction"]
    flat = Matrix.Translation((*side["start"], level)) @ Matrix.Rotation(math.atan2(along.y, along.x), 4, "Z")
    return flat, flat @ Matrix.Rotation(slope, 4, "X")


def local_outline(part: shapely.Polygon, flat: Matrix) -> tuple[list[tuple[float, float]], list]:
    """The outline and the holes in the plane of the flat placement, closed, starting nearest the eaves' start."""
    inverse = flat.inverted()

    def ring(coords) -> list[tuple[float, float]]:
        points = [(inverse @ Vector((x, y, flat.translation.z))).to_2d() for x, y in list(coords)[:-1]]
        points = [(round(p.x, 6) + 0.0, round(p.y, 6) + 0.0) for p in points]
        first = min(range(len(points)), key=lambda i: math.hypot(*points[i]))
        points = points[first:] + points[:first]
        return points + points[:1]

    part = shapely.geometry.polygon.orient(part)
    return ring(part.exterior.coords), [ring(r.coords) for r in part.interiors]
