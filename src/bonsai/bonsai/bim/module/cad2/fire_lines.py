# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin / diana-bonsai-fork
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

"""Fire compartment boundaries (brandcellsgränser) drawn from the model (Martin 2026-12-11).

A wall that is part of a fire compartment boundary carries the requirement in its own data:
Pset_WallCommon.FireRating, e.g. "EI60" (set on the wall, or inherited from its type). A plan drawing then
draws a line along the middle of the cut wall, as Martin's Revit drawings do by hand: EI60 red with two dots,
EI30 cyan and EI15 yellow with one dot, 0.70 mm, on the layers "EI 60", "EI 30", "EI 15" of his Revit DXF.
Move the wall and the line follows; nobody draws or updates it.

The requirement is not the wall type's own rating: an EI90 partition can sit on an EI60 boundary.
"""

from __future__ import annotations

import re
from collections import Counter

import ifcopenshell.util.element
import numpy as np

STEM = "FIRE"  # layer key stem: "FIRE60-fire"
KIND = "fire"
WEIGHT = 0.70  # mm, as the Revit layers
# EI class -> (ACI, linetype name as in Martin's Revit DXF). Other classes (EI90, EI120) are drawn as EI60.
STYLES = {
    60: (1, "Brandcellsgräns EI60"),
    30: (4, "Brandcellsgräns EI30"),
    15: (2, "Brandcellsgräns EI15"),
}
# paper mm: dash 8.5, then one (EI30/EI15) or two (EI60) dots, 1 mm gaps
PATTERNS = {
    "Brandcellsgräns EI60": [8.5, -1.0, 0.0, -1.0, 0.0, -1.0],
    "Brandcellsgräns EI30": [8.5, -1.0, 0.0, -1.0],
    "Brandcellsgräns EI15": [8.5, -1.0, 0.0, -1.0],
}
SVG_DASHES = {
    "Brandcellsgräns EI60": "8.5,1,0.5,1,0.5,1",
    "Brandcellsgräns EI30": "8.5,1,0.5,1",
    "Brandcellsgräns EI15": "8.5,1,0.5,1",
}
_EI = re.compile(r"\bR?EI\s*(?:\d\s+)?(\d{2,3})\b", re.IGNORECASE)


def rating(entity) -> int | None:
    """The EI class a wall must have as part of a fire compartment boundary, or None."""
    if entity is None or not entity.is_a("IfcWall"):
        return None
    value = ifcopenshell.util.element.get_pset(entity, "Pset_WallCommon", "FireRating")
    if not value:
        return None
    match = _EI.search(str(value))
    return int(match.group(1)) if match else None


def style(ei: int) -> tuple[str, int, str]:
    """(DXF layer, ACI, linetype) of a boundary class."""
    key = ei if ei in STYLES else (60 if ei > 60 else 30 if ei > 15 else 15)
    aci, linetype = STYLES[key]
    return f"EI {key}", aci, linetype


def layer_key(ei: int) -> str:
    return f"{STEM}{style(ei)[0][3:]}-{KIND}"


def ei_of_key(name: str) -> int | None:
    match = re.fullmatch(rf"{STEM}(\d+)-{KIND}", name)
    return int(match.group(1)) if match else None


def centre_line(cut: np.ndarray, matrix: np.ndarray, arc=None) -> np.ndarray:
    """One segment (1,2,3) along the middle of a wall's cut outline: in the wall's own axes (x along, y across)
    from the outline's first to its last point, halfway across - so it runs on through door openings.
    arc: a curved wall's arc (model/curved_wall.arc_of); the line then follows it, as several segments."""
    pts = cut.reshape(-1, 3)
    if len(pts) < 2:
        return np.empty((0, 2, 3))
    inv = np.linalg.inv(matrix)
    local = pts @ inv[:3, :3].T + inv[:3, 3]
    if arc:
        local[:, :2] = arc.to_flat(local[:, :2])
    x0, x1 = local[:, 0].min(), local[:, 0].max()
    if x1 - x0 < 1e-3:
        return np.empty((0, 2, 3))
    y = (local[:, 1].min() + local[:, 1].max()) / 2
    z = local[:, 2].mean()
    if arc:
        from bonsai.bim.module.model.curved_wall import curve_line

        line = curve_line(arc, x0, x1, y).reshape(-1, 2)
        line = np.column_stack((line, np.full(len(line), z)))
        return (line @ matrix[:3, :3].T + matrix[:3, 3]).reshape(-1, 2, 3)
    ends = np.array([[x0, y, z], [x1, y, z]])
    return (ends @ matrix[:3, :3].T + matrix[:3, 3]).reshape(1, 2, 3)


def extend_through_walls(
    fire: np.ndarray,
    wall_cuts: np.ndarray,
    point: np.ndarray,
    normal: np.ndarray,
    axis_x: np.ndarray,
    axis_y: np.ndarray,
) -> np.ndarray:
    """Boundary lines (N,2,3) run on through the walls they meet, to the far face: a boundary between two
    flats ends on the facade's outside, as in the Revit drawings, not at the facade wall's inner face.
    wall_cuts: every cut segment of the drawing's walls (M,2,3)."""
    if not len(fire) or not len(wall_cuts):
        return fire
    import shapely

    def to2d(p):
        d = p - point
        return np.column_stack((d @ axis_x, d @ axis_y))

    cut2 = to2d(wall_cuts.reshape(-1, 3)).reshape(-1, 2, 2)
    lines = shapely.set_precision(shapely.linestrings(cut2), 1e-5)
    polys = [shapely.make_valid(g) for g in shapely.polygonize(lines).geoms]
    try:
        walls = shapely.unary_union(polys).buffer(1e-4)
    except shapely.errors.GEOSException:  # a bad outline must not stop the drawing: grow the pieces instead
        walls = shapely.unary_union([g.buffer(1e-4) for g in polys])
    if walls.is_empty:
        return fire
    flat = [to2d(np.array(seg)) for seg in fire]
    others = [shapely.LineString(f) for f in flat]
    out = fire.copy()
    # an end that another segment goes on from is no end of the boundary: the pieces of a curve, or a wall in line
    cells = [tuple(c) for c in np.round(np.concatenate(flat) / 1e-3).astype(np.int64).tolist()]
    count = Counter(cells)
    joined = [sum(count[(x + i, y + j)] for i in (-1, 0, 1) for j in (-1, 0, 1)) > 1 for x, y in cells]
    for i, (a, b) in enumerate(fire):
        a2, b2 = to2d(np.array([a, b]))
        length = np.linalg.norm(b2 - a2)
        if length < 1e-6:
            continue
        d = (b2 - a2) / length
        for end, sign in ((1, 1.0), (0, -1.0)):
            p = b2 if end == 1 else a2
            if joined[2 * i + end]:
                continue
            reach = 0.0
            for _ in range(4):  # at most a few walls in a row
                probe = p + sign * d * (reach + 0.002)
                if not walls.contains(shapely.Point(probe)):
                    break
                ray = shapely.LineString([p + sign * d * reach, p + sign * d * (reach + 1.0)])
                inside = ray.intersection(walls)
                first = min(
                    (g for g in getattr(inside, "geoms", [inside]) if g.length > 0),
                    key=lambda g: g.distance(shapely.Point(probe)),
                    default=None,
                )
                if first is None:
                    break
                far = max(np.linalg.norm(np.array(c) - p) for c in first.coords)
                if far <= reach + 1e-4:
                    break
                reach = far
            if reach > 0:
                # stop where it meets another boundary line (a T junction of two boundaries)
                ray = shapely.LineString([p + sign * d * 0.002, p + sign * d * reach])
                for j, other in enumerate(others):
                    if j != i and ray.intersects(other):
                        hit = ray.intersection(other)
                        reach = min(reach, 0.002 + shapely.Point(p + sign * d * 0.002).distance(hit))
                shift = sign * d * reach
                out[i, end] = out[i, end] + shift[0] * axis_x + shift[1] * axis_y
    return out
