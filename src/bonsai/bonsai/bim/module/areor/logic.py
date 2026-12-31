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
"""Areor: areas per storey after SS 21054, from the model's geometry (fork, larger items, 2026-12-22). No bpy.

What v1 measures (plan polygons in metres, one storey at a time):
- BTA: the outline of the storey's walls, columns, curtain walls and rooms, closed over gaps up to 0.4 m and with its
  holes filled (an open courtyard is counted: v1 cannot tell it from an unroomed area). Measured to the outer face.
- BRA: BTA minus the exterior walls (the walls that touch the outline), i.e. to the inside of the enclosing walls.
- BOA: per apartment (IfcZone 'Lägenhet') its rooms, closed over the walls between them (up to 0.3 m), inside BRA.
  Walls between an apartment and something else are not BOA (SS 21054 measures to their centre: v1 does not).
- BIA: BRA minus BOA.
- OPA: floor slabs at the storey's floor outside BTA that touch it (balconies, access decks, terraces; an uncovered
  roof terrace counts too: v1 cannot tell), pieces from 0.5 m².
- BYA: the union of the outlines of the storeys above ground.
- A_temp: BRA of the storeys marked heated (every storey unless set otherwise).
- Open air above a room below (double height, a hole over 5 m² in the floor) is in none of them. Smaller holes are taken
  for stairs, lifts and shafts, which count.
Not applied: the 1.90 m height rule, sloping ceilings, shafts over 0.30 m, stairwells counted once.
"""

from __future__ import annotations

import re

import ifcopenshell.util.element as ue
import numpy as np
from shapely.geometry import MultiLineString, Polygon
from shapely.ops import unary_union

CLOSE_BTA = 0.2  # half the largest gap that is closed (0.4 m)
CLOSE_BOA = 0.15
MIN_PIECE = 0.5
VOID = 5.0  # m²: a larger hole in a floor is open air above the room below
TOUCH = 0.03
TYPES = ("BTA", "BRA", "BOA", "BIA", "OPA")
COLOURS = {"BTA": "#d9d9d9", "BRA": "#c6dbef", "BOA": "#fdd0a2", "BIA": "#c7e9c0", "OPA": "#dadaeb", "BYA": "#fcbba1"}


def _clean(geom, min_area=MIN_PIECE) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    geoms = geom.geoms if hasattr(geom, "geoms") else [geom]
    out = []
    for g in geoms:
        if isinstance(g, Polygon) and g.area >= min_area:
            out.append(g)
        elif hasattr(g, "geoms"):
            out.extend(_clean(g, min_area))
    return out


def _close(geom, r):
    return geom.buffer(r, join_style="mitre", mitre_limit=3).buffer(-r, join_style="mitre", mitre_limit=3)


def _fill(polys) -> list[Polygon]:
    return [Polygon(p.exterior) for p in polys]


def storey_areas(walls: list, others: list, rooms: list, apartments: list[list], slabs: list) -> dict:
    """Plan polygons per area type for one storey. walls/others/rooms/slabs: shapely polygons; apartments: lists of
    room polygons, one list per apartment. Returns {type: [Polygon]}."""
    parts = [g for g in walls + others + rooms if g is not None and not g.is_empty]
    if not parts:
        return {t: [] for t in TYPES}
    bta = _fill(_clean(_close(unary_union(parts), CLOSE_BTA)))
    bta_u = unary_union(bta)
    edge = bta_u.boundary.buffer(TOUCH)
    exterior = [w for w in walls if w is not None and w.intersects(edge)]
    bra_u = bta_u.difference(_close(unary_union(exterior), CLOSE_BTA)) if exterior else bta_u  # door reveals are wall
    bra_u = bra_u.buffer(-0.005).buffer(0.005)
    bra = _clean(bra_u)
    boa = []
    for rooms_of in apartments:
        rooms_of = [r for r in rooms_of if r is not None and not r.is_empty]
        if rooms_of:
            boa.extend(_clean(_close(unary_union(rooms_of), CLOSE_BOA).intersection(bra_u)))
    boa_u = unary_union(boa) if boa else Polygon()
    bia = _clean(bra_u.difference(boa_u).buffer(-0.005).buffer(0.005)) if boa else list(bra)
    opa = []
    if slabs:  # floor slab outside the outline, the pieces attached to it (balconies, access decks, terraces)
        touch = bta_u.buffer(0.1)
        opa = [
            p
            for p in _clean(unary_union([s for s in slabs if s is not None]).difference(bta_u.buffer(0.01)))
            if p.intersects(touch)
        ]
    return {"BTA": bta, "BRA": bra, "BOA": boa, "BIA": bia, "OPA": opa}


OPEN = re.compile(r"galler|grating|räcke|railing|guard|skärm|screen|spalj|trellis|jalusi|louvre", re.I)


def lets_air_through(wall) -> bool:
    """A curtain wall that shuts nobody in: a grating or a guard around a terrace. By the names of the wall, its type and its
    materials."""
    kind = ue.get_type(wall)
    names = [wall.Name, getattr(kind, "Name", None), *(m.Name for m in ue.get_materials(wall) if hasattr(m, "Name"))]
    return any(OPEN.search(n) for n in names if n)


def outline_of_glass(meshes: list):
    """The outline of a glazed wall. Its lowest faces are often only a sill, so all of its edges are seen from above.
    meshes: [(points, triangles)] in metres."""
    lines = []
    for points, faces in meshes:
        points, faces = np.round(np.asarray(points, float)[:, :2], 2), np.asarray(faces, int)
        if len(faces):
            ends = points[np.concatenate((faces[:, :2], faces[:, 1:], faces[:, ::2]))].reshape(-1, 4)
            lines.append(np.unique(ends, axis=0))
    if not lines:
        return None
    ends = np.unique(np.concatenate(lines), axis=0).reshape(-1, 2, 2)
    return unary_union(MultiLineString(list(ends)).buffer(0.02, join_style="mitre"))


def open_air(inside: list, below: list, floors: list) -> list[Polygon]:
    """Where a storey has no floor, but what is below reaches up through it. inside: BRA of the storey, below: BRA and slabs of
    the storeys under it, floors: the slabs at its level. Nothing when no floor is drawn, or almost none (it is in another
    file)."""
    floors = [f for f in floors if f is not None and not f.is_empty]
    if not inside or not below or not floors:
        return []
    over = unary_union(inside).intersection(unary_union(below))
    if over.is_empty:
        return []
    grown = unary_union(floors).buffer(0.3, join_style="mitre")  # to the walls, whose inner leaf may stand on the slab
    holes = _clean(over.difference(grown).buffer(-0.1).buffer(0.1, join_style="mitre"))
    real = [h.buffer(0.3, join_style="mitre").intersection(over) for h in holes]  # as large as it was before that
    out = [p for h in real for p in _clean(h) if h.area > VOID]
    return out if area(out) <= 0.75 * over.area else []


def without(areas: dict, holes: list[Polygon]) -> dict:
    """The areas of a storey without the open air in it."""
    if not holes:
        return areas
    gone = unary_union(holes)
    return {k: v if k == "OPA" else _clean(unary_union(v).difference(gone)) if v else v for k, v in areas.items()}


def area(polys) -> float:
    return float(sum(p.area for p in polys))


def bya(outlines: list[list[Polygon]]) -> list[Polygon]:
    polys = [p for ps in outlines for p in ps]
    return _clean(unary_union(polys)) if polys else []


def to_json(polys: list[Polygon], ndigits=3) -> list:
    """[[outer ring], [hole], ...] per polygon, rounded to mm."""
    out = []
    for p in polys:
        p = p.simplify(0.0005)
        rings = [p.exterior] + list(p.interiors)
        out.append([[[round(x, ndigits), round(y, ndigits)] for x, y in list(r.coords)[:-1]] for r in rings])
    return out


def from_json(data) -> list[Polygon]:
    out = []
    for rings in data or []:
        if rings and len(rings[0]) >= 3:
            out.append(Polygon(rings[0], [r for r in rings[1:] if len(r) >= 3]))
    return out


def fmt(m2: float) -> str:
    return f"{m2:.1f}".replace(".", ",") + " m²"
