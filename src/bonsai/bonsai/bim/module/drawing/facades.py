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

"""The facades of the building, found in its walls and rooms (fork, Martin 2027-01-02): one for each way the outer walls
face, those around a courtyard too. An elevation is seen square to its facade also when that one is slanting, and is
named after the way it faces by the map.

The first half is plain geometry, in metres as in the 3D view: points (x, y), a facade's normal points away from it."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np

STREET, COURT = "STREET", "COURT"
ALIKE = math.radians(10)  # walls that face almost the same way are one facade
NEXT_TO = math.radians(45)  # a neighbour that faces almost the same way would be seen slanting: the view ends there
SHORTEST, PART = 3.0, {STREET: 0.08, COURT: 0.15}  # m, and of the longest: a smaller one is a nook or a bay window
FRONT = 0.2  # of the longest wall: a shorter one that stands further out is a corner, not the front
MOST = 8  # with more the building is round, and has no facades
GAP = 0.6  # m: what stands closer together than twice this has no facade between
COURT_AREA, COURT_WIDTH = 12.0, 3.0  # m2, m: smaller holes are shafts

ROUND = ("norr", "nordost", "öster", "sydost", "söder", "sydväst", "väster", "nordväst")
BETWEEN = {  # the sixteen winds: what lies between two of those
    1: "nordnordost", 3: "ostnordost", 5: "ostsydost", 7: "sydsydost",
    9: "sydsydväst", 11: "västsydväst", 13: "västnordväst", 15: "nordnordväst",
}  # fmt: skip
ENGLISH = {
    "norr": "North", "nordost": "Northeast", "öster": "East", "sydost": "Southeast", "söder": "South",
    "sydväst": "Southwest", "väster": "West", "nordväst": "Northwest", "nordnordost": "North-Northeast",
    "ostnordost": "East-Northeast", "ostsydost": "East-Southeast", "sydsydost": "South-Southeast",
    "sydsydväst": "South-Southwest", "västsydväst": "West-Southwest", "västnordväst": "West-Northwest",
    "nordnordväst": "North-Northwest",
}  # fmt: skip


@dataclass
class Facade:
    kind: str  # STREET or COURT
    normal: tuple[float, float]
    out: float  # how far along the normal the facade stands
    low: float  # its ends, to the left and to the right as one looks at it
    high: float
    length: float  # of its walls
    far: float = math.inf  # around a courtyard: how far along the normal the other side stands
    cut: tuple[bool, bool] = (False, False)  # the view ends at the left, at the right end
    court: int = 0  # which courtyard, from 1
    wind: str = ""  # the way it faces, in Swedish

    @property
    def right(self) -> tuple[float, float]:
        """To the right as one looks at it."""
        return -self.normal[1], self.normal[0]

    @property
    def name(self) -> str:
        """As the office writes it."""
        yard = f"Innergård{f' {self.court}' if self.court > 1 else ''} - " if self.kind == COURT else ""
        return f"{yard}Fasad mot {self.wind.capitalize()}"

    @property
    def title(self) -> str:
        """In the program."""
        return ENGLISH[self.wind] + (
            f", Yard{f' {self.court}' if self.court > 1 else ''}" if self.kind == COURT else ""
        )


def _edges(ring) -> list[tuple]:
    """(normal, length, start, end). Anticlockwise around the building, clockwise around a courtyard."""
    points = np.asarray(ring, float)
    out = []
    for a, b in zip(points[:-1], points[1:]):
        if (long := float(np.hypot(*(b - a)))) > 1e-6:
            out.append((((b - a)[1] / long, -(b - a)[0] / long), long, a, b))
    return out


def _between(a, b) -> float:
    return math.acos(max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1])))


def _of_rings(rings, kind: str, court: int) -> list[Facade]:
    """The long ones first: a short wall that faces almost the same way belongs to them."""
    groups: list[list] = []
    edges = sorted((e for ring in rings for e in _edges(ring)), key=lambda e: -e[1])
    straight: list[list] = []  # the same way exactly: a facade with many setbacks is long, though no wall of it is
    for e in edges:
        group = next((g for g in straight if _between(g[0][0], e[0]) < math.radians(1)), None)
        group.append(e) if group else straight.append([e])
    for some in sorted(straight, key=lambda g: -sum(e[1] for e in g)):
        group = next((g for g in groups if _between(g[0][0], some[0][0]) < ALIKE), None)
        group.extend(some) if group else groups.append(list(some))
    longest = max((sum(e[1] for e in g) for g in groups), default=0.0)
    out = []
    points = np.vstack([np.asarray(r, float) for r in rings]) if rings else np.zeros((0, 2))
    for group in groups:
        normal, length = group[0][0], sum(e[1] for e in group)
        if length < min(SHORTEST, 0.4 * longest) or length < PART[kind] * longest:
            continue
        n, r = np.array(normal), np.array((-normal[1], normal[0]))
        long_ones = [e for e in group if e[1] >= 1.0] or group
        ends = [float(p @ r) for e in long_ones for p in e[2:]]
        stands = max(float((e[2] + e[3]) @ n) / 2 for e in long_ones if e[1] >= FRONT * max(e[1] for e in long_ones))
        facade = Facade(kind, (float(n[0]), float(n[1])), stands, min(ends), max(ends), length, court=court)
        if kind == COURT:
            along = points @ r
            facade.low, facade.high, facade.cut = float(along.min()), float(along.max()), (True, True)
            facade.far = float((points @ n).max())
        out.append(facade)
    return out


def _wind(azimuth: float, sixteen: bool) -> str:
    if sixteen:
        i = round(azimuth / 22.5) % 16
        return BETWEEN[i] if i % 2 else ROUND[i // 2]
    return ROUND[round(azimuth / 45) % 8]


def _name(facades: list[Facade], north: float) -> None:
    """north: the way it points, radians anticlockwise from x. A building that stands aslant has its facades to the
    northeast, southeast and so on, all of them, as one says it; the wind between only where two would be called alike."""
    azimuth = lambda f: math.degrees(north - math.atan2(f.normal[1], f.normal[0])) % 360
    if not facades:
        return
    main = azimuth(max(facades, key=lambda f: f.length))
    aslant = round(main / 45) % 2  # 1: the building's own four winds are those between
    for f in facades:
        f.wind = ROUND[(2 * round((azimuth(f) / 45 - aslant) / 2) + aslant) % 8]
    for kind in {(f.kind, f.court) for f in facades}:
        same: dict[str, list[Facade]] = {}
        for f in facades:
            if (f.kind, f.court) == kind:
                same.setdefault(f.wind, []).append(f)
        for wind, several in same.items():
            middle = ROUND.index(wind) * 45
            several.sort(key=lambda f: abs((azimuth(f) - middle + 180) % 360 - 180))
            taken = {g.wind for g in facades if (g.kind, g.court) == kind}
            for f in several[1:]:
                a = azimuth(f)
                beside = (math.floor(a / 45) * 2 + 1) % 16 if min(a % 45, 45 - a % 45) > 1 else round(a / 22.5) % 16
                own = _wind(a, True) if _wind(a, True) not in taken else BETWEEN.get(beside, _wind(a, True))
                f.wind = own
                taken.add(own)


def find(outlines: list, courtyards: list, north: float = math.pi / 2) -> list[Facade]:
    """outlines: rings around the building's parts, anticlockwise; courtyards: rings, clockwise. Empty when the
    building is round."""
    street = _of_rings(outlines, STREET, 0)
    if len(street) > MOST:
        return []
    for f in street:
        r = np.array(f.right)
        near = [g for g in street if g is not f and _between(f.normal, g.normal) < NEXT_TO]
        beside = [float(np.array(g.normal) @ r) for g in near]
        f.cut = any(b < 0 for b in beside), any(b > 0 for b in beside)
    out = list(street)
    for i, ring in enumerate(courtyards):
        some = _of_rings([ring], COURT, i + 1)
        out += some if len(some) <= MOST else []
    _name(out, north)
    order = lambda f: (f.court, math.degrees(north - math.atan2(f.normal[1], f.normal[0])) % 360)
    return sorted(out, key=order)


# ---------------------------------------------------------------- the model

KINDS = {"IfcWall": "walls", "IfcCurtainWall": "glazed", "IfcSpace": "rooms"}


def _footprint(obj, matrix: np.ndarray):
    """What the object covers, seen from above."""
    import shapely

    mesh = obj.data
    if not len(mesh.polygons):
        return None
    mesh.calc_loop_triangles()
    co = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", co)
    index = np.empty(len(mesh.loop_triangles) * 3, np.int32)
    mesh.loop_triangles.foreach_get("vertices", index)
    flat = (co.reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3])[:, :2]
    corners = np.round(flat[index].reshape(-1, 3, 2), 4)
    a, b = corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0]
    corners = corners[np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) > 1e-5]
    return shapely.union_all(shapely.polygons(corners)) if len(corners) else None


def _polygons(shape) -> list:
    return [p for p in getattr(shape, "geoms", [shape]) if p.geom_type == "Polygon" and not p.is_empty]


def _closed(shapes: list):
    """One shape of all, the gaps between them filled."""
    import shapely

    how = {"join_style": "mitre", "mitre_limit": 2.0}
    return shapely.union_all(shapes).buffer(GAP, **how).buffer(-GAP, **how)


def _storeys() -> dict[int, dict[str, list]]:
    """{storey: {"walls", "outer", "glazed", "rooms": footprints}}"""
    import bpy
    import ifcopenshell.util.element as element_util

    import bonsai.tool as tool
    from bonsai.bim.module.drawing import view_framing
    from bonsai.bim.module.rooms import rooms_core

    out: dict[int, dict[str, list]] = {}
    for obj in bpy.data.objects:
        if obj.type != "MESH" or (element := tool.Ifc.get_entity(obj)) is None:
            continue
        kind = next((k for c, k in KINDS.items() if element.is_a(c)), None)
        if kind is None or (kind == "rooms" and rooms_core.is_outdoor(element)):
            continue
        shape = _footprint(obj, np.array(view_framing._world(obj)))
        if shape is None:
            continue
        home = element_util.get_container(element, ifc_class="IfcBuildingStorey") or element_util.get_aggregate(element)
        storey = out.setdefault(home.id() if home else 0, {"walls": [], "outer": [], "glazed": [], "rooms": []})
        storey[kind].append(shape)
        if kind == "walls" and element_util.get_pset(element, "Pset_WallCommon", "IsExternal"):
            storey["outer"].append(shape)
    for storey in out.values():
        _sort_glazing(storey)
    return out


def _sort_glazing(storey: dict) -> None:
    """A glazed wall is a facade where a room is behind it, and not around a balcony."""
    import shapely

    glazed = storey.pop("glazed")
    if glazed and storey["rooms"]:
        inside = shapely.union_all(storey["rooms"]).buffer(GAP)
        glazed = [g for g in glazed if g.intersection(inside).area > 0.5 * g.area]
    storey["walls"] += glazed
    storey["outer"] += glazed


def _courtyards(storey: dict, body) -> list:
    """The holes in a storey's plan that are open air: with outer walls around them, and building beyond those. Not a
    room nobody has made, nor one that is open to the storey below."""
    import shapely

    if not storey["outer"]:
        return []
    outer = shapely.union_all(storey["outer"]).buffer(0.3)
    street = shapely.union_all([p.exterior for p in _polygons(body)]).buffer(1.0)
    share = lambda hole, of: hole.exterior.intersection(of).length / hole.exterior.length
    out = []
    for hole in (h for part in _polygons(body) for h in _holes(part)):
        if hole.area < COURT_AREA or hole.buffer(-COURT_WIDTH / 2).is_empty:
            continue
        if share(hole, outer) < 0.5:  # a walkway along the walls, open to the yard, is a part of it
            beside = hole.buffer(GAP)
            along = [r for r in storey["rooms"] if r.boundary.intersection(beside).length > 0.25 * r.boundary.length]
            if along:
                hole = max(_polygons(_closed([hole, *along])), key=lambda p: p.area)
                hole = shapely.Polygon(hole.exterior)
        if share(hole, outer) >= 0.5 and (near := share(hole, street)) < 0.4:
            out.append((near, hole))
    yards = []
    for _near, hole in sorted(out, key=lambda o: (o[0], -o[1].area)):
        # a room nobody has made, between the yard and the street, has outer walls on two sides as well
        if all(share(hole, yard.buffer(1.0)) < 0.1 for yard in yards):
            yards.append(hole)
    return yards


def _holes(polygon) -> list:
    import shapely

    return [shapely.Polygon(ring) for ring in polygon.interiors]


def _north() -> float:
    from bonsai.bim.module.energy import read

    return read.north()[0]


def of(elevation, matrix=None) -> Facade | None:
    """The facade an elevation shows, as it stands now; None for one that was put up by hand. matrix: where the
    elevation is in the 3D view, when that is known."""
    import ifcopenshell.util.element as element_util

    import bonsai.tool as tool
    from bonsai.bim.module.drawing import view_framing

    kind = element_util.get_pset(elevation, view_framing.PART, "Facade")
    if kind not in (STREET, COURT):
        return None
    if matrix is None:
        if (obj := tool.Ifc.get_object(elevation)) is None:
            return None
        matrix = obj.matrix_world
    back, here = np.array(matrix)[:2, 2], np.array(matrix)[:2, 3]
    same = [f for f in facades() if f.kind == kind and _between(f.normal, back) < math.radians(3)]
    return min(same, key=lambda f: _beside(f, here), default=None)


def seen_by(matrix) -> Facade | None:
    """The facade towards the street that a view put up by hand looks straight at."""
    back = np.array(matrix)[:2, 2]
    return next((f for f in facades() if f.kind == STREET and _between(f.normal, back) < math.radians(3)), None)


def _beside(facade: Facade, here) -> float:
    """How far to the side of it, and how far from it: two yards have facades that face the same way."""
    along, before = float(here @ np.array(facade.right)), float(here @ np.array(facade.normal)) - facade.out
    return max(0.0, facade.low - along, along - facade.high) + (abs(before) if facade.kind == COURT else 0.0)


def _look() -> list[Facade]:
    import shapely

    bodies, yards = [], []
    for storey in _storeys().values():
        if not storey["walls"]:
            continue
        body = _closed(storey["walls"] + storey["rooms"])
        bodies.append(body)
        yards += _courtyards(storey, body)
    if not bodies:
        return []
    outlines = [shapely.Polygon(p.exterior) for p in _polygons(shapely.union_all(bodies))]
    largest = max(p.area for p in outlines)
    courts = []
    for yard in sorted(yards, key=lambda y: -y.area):  # a yard is there on many storeys: as wide as it is at the most
        if not any(c.intersection(yard).area > 0.5 * yard.area for c in courts):
            courts.append(yard)
    straight = lambda p: np.array(shapely.orient_polygons(p.simplify(0.05)).exterior.coords)
    rings = [straight(p) for p in outlines if p.area > 0.02 * largest]
    return find(rings, [straight(c)[::-1] for c in courts], _north())


def _model() -> tuple:
    """The same as long as no wall or room is made, moved, changed or taken away."""
    import bonsai.tool as tool

    file, out = tool.Ifc.get(), [_north()]
    for of_class in KINDS:
        elements = file.by_type(of_class)
        out.append(len(elements))
        for element in elements:
            if (obj := tool.Ifc.get_object(element)) is not None and obj.data is not None:
                place = obj.matrix_basis
                out.append((*place.translation, place[0][0], place[1][0], len(obj.data.vertices), *obj.dimensions))
    return id(file), hash(tuple(out))


_known: tuple = (None, 0.0, [])  # of which model, asked when, what


def facades() -> list[Facade]:
    """Each mark in a plan asks, and it takes a moment in a large model."""
    global _known
    import bonsai.tool as tool

    if tool.Ifc.get() is None:
        return []
    if _known[0] is None or _known[0][0] != id(tool.Ifc.get()) or time.monotonic() - _known[1] > 1.0:
        model = _model()
        _known = (model, time.monotonic(), _known[2] if model == _known[0] else _look())
    return _known[2]
