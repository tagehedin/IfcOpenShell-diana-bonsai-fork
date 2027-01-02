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
"""The balconies of the open file, found from their railings and from the rooms they have (fork, 2027-01-02).

A railing that goes out from the house and back again says by itself how large the balcony is: the line it was drawn
along is the edge. One that ends at walls that stand out on its sides, or that only closes the front, goes round together
with them. What lies indoors, or has no door, is none."""

from __future__ import annotations

import ifcopenshell.util.element as ue
import numpy as np
import shapely

import bonsai.tool as tool
from bonsai.bim.module.balcony_sheets import logic
from bonsai.bim.module.fire_check import compartments
from bonsai.bim.module.rooms import rooms_core as rc

PSET = "AS_Balkong"
LEAST, MOST = 0.6, 80.0  # m² that a balcony has
LEVEL = 0.05  # metres between the lowest and the highest point of its railing's line
NEAR = 0.7  # metres from the side at the house to the middle of a door out to it


def _box(obj) -> np.ndarray:
    m = np.array(obj.matrix_world)
    return np.array([tuple(c) for c in obj.bound_box]) @ m[:3, :3].T + m[:3, 3]


def _lines() -> list[tuple]:
    """[(the line in the 3D view (N, 3), how the railing is called, the railing, it is the edge)] of level guards"""
    from bonsai.bim.module.railing import builder
    from bonsai.bim.module.railing import logic as railings

    out = []
    for e in tool.Ifc.get().by_type("IfcRailing"):
        obj = tool.Ifc.get_object(e)
        if obj is None or obj.type != "MESH" or not len(obj.data.vertices) or ue.get_predefined_type(e) == "HANDRAIL":
            continue
        kind = ue.get_type(e)
        name = (kind.Name if kind is not None else None) or ""
        line = builder.line_of(e)
        if line is not None:
            design = builder.design_of(kind) or {}
            if design and not design["posts"]["on"] and design["infill"]["kind"] == "NONE":
                continue  # a handrail
            if line["closed"] or any(line["steps"] or ()):
                continue
            try:
                path = railings.drawn_path(line)["path"]
            except railings.RailingError:
                continue
            m = np.array(obj.matrix_world)
            points = np.array([(*p, 0.0)[:3] for p in path], float) / 1000 @ m[:3, :3].T + m[:3, 3]
            if len(points) > 1 and np.ptp(points[:, 2]) < LEVEL:
                out.append((points, name, e, True))
        elif kind is not None or not builder.extension_of(e) and not builder.gate_of(e):
            box = _box(obj)
            if np.ptp(box[:, 2]) > 1.6 or len(obj.data.vertices) > 200000:  # one along a stair
                continue
            m = np.array(obj.matrix_world)
            points = np.empty(len(obj.data.vertices) * 3, np.float32)
            obj.data.vertices.foreach_get("co", points)
            hull = shapely.MultiPoint((points.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3])[:, :2]).convex_hull
            if hull.geom_type == "Polygon" and LEAST < hull.area < MOST:
                ring = np.array(hull.simplify(0.02).exterior.coords)[:-1]
                out.append((np.column_stack((ring, np.full(len(ring), box[:, 2].min()))), name, e, False))
    return out


def _clean(points: np.ndarray):
    poly = shapely.Polygon(points[:, :2])
    if not poly.is_valid:
        return None
    return poly.simplify(0.003)


class _Walls:
    """The walls of a storey as lines, for balconies that they close."""

    def __init__(self):
        self.found: dict[int, tuple] = {}

    def closing(self, line: np.ndarray, storey, indoors: list):
        """The smallest area that the railing closes together with the walls."""
        from bonsai.bim.module.rooms import operator

        if storey.id() not in self.found:
            regions = operator.StoreyGeometry(storey).regions
            lines = []
            for _low, _high, segments in regions.sections:
                for a, b in np.asarray(segments, float)[:, :, :2]:
                    if (long := np.linalg.norm(b - a)) > 1e-6:
                        over = (b - a) / long * 0.05
                        lines.append(shapely.LineString([_in_view(a - over), _in_view(b + over)]))
            self.found[storey.id()] = shapely.union_all(lines), regions.sections
        walls, sections = self.found[storey.id()]
        points = line[:, :2].copy()
        for i, j in ((0, 1), (-1, -2)):  # a little into the walls
            way = points[i] - points[j]
            points[i] = points[i] + way / max(np.linalg.norm(way), 1e-9) * 0.15
        rail = shapely.LineString(points)
        reach = rail.buffer(12.0)
        every = shapely.union_all([shapely.intersection(walls, reach), rail])
        found = []
        for area in shapely.get_parts(shapely.polygonize(shapely.get_parts(every))):
            if (
                not LEAST < area.area < MOST
                or area.boundary.intersection(rail.buffer(0.002)).length < 0.5 * rail.length
            ):
                continue
            inside = area.representative_point()
            if rc._inside_sections(*_in_project(inside.x, inside.y), sections) or any(
                i.contains(inside) for i in indoors
            ):
                continue
            straight = area.buffer(-0.2, join_style="mitre").buffer(0.2, join_style="mitre")  # without window niches
            if straight.geom_type == "Polygon" and straight.area > LEAST:
                found.append(straight.simplify(0.003))
        return min(found, key=lambda a: a.area) if found else None


def _in_view(p) -> tuple[float, float]:
    from bonsai.bim.module.rooms.operator import ifc_to_blender

    return ifc_to_blender(float(p[0]), float(p[1]), 0.0)[:2]


def _in_project(x: float, y: float, z: float = 0.0) -> tuple[float, float]:
    from bonsai.bim.module.provision.operator import _to_project

    m = np.eye(4)
    m[:3, 3] = x, y, z
    return tuple(float(v) for v in _to_project(m)[:2, 3])


def in_project(outline, z: float):
    """(the outline in the project's own coordinates, its height there)"""
    from bonsai.bim.module.provision.operator import _to_project

    points = []
    for x, y in outline:
        m = np.eye(4)
        m[:3, 3] = x, y, z
        points.append(_to_project(m)[:3, 3])
    points = np.array(points)
    return shapely.Polygon(points[:, :2]), float(points[0, 2])


def _rooms() -> tuple[list, list]:
    """([(outline, floor, space)] of balconies, and of rooms indoors)"""
    from bonsai.bim.module.dim_chain.logic import footprint_all
    from bonsai.bim.module.rumsuppstallning import rooms

    out, indoors = [], []
    for space in tool.Ifc.get().by_type("IfcSpace"):
        shape = rooms._shape(rooms.Room(space.GlobalId, space, tool.Ifc.get(), "", None))
        poly = footprint_all(shape) if shape is not None else None
        if poly is None or poly.is_empty:
            continue
        if poly.geom_type == "MultiPolygon":
            poly = max(poly.geoms, key=lambda p: p.area)
        text = compartments.plain(f"{space.Name or ''} {getattr(space, 'LongName', None) or ''}")
        is_ours = rc.is_outdoor(space) and not compartments.ROUTE_WORDS.search(text)
        (out if is_ours else indoors).append((poly.simplify(0.003), shape["bottom_z"], space))
    return out, indoors


def _has_door(one: logic.Balcony, doors: list) -> bool:
    side = shapely.LineString(one.facade)
    return any(
        -0.35 < d.matrix[2, 3] - one.floor < 0.6
        and side.distance(shapely.Point(d.matrix[:2, 3] + d.matrix[:2, 0] * d.width / 2)) < NEAR
        for d in doors
    )


def find() -> tuple[list[logic.Balcony], list[str]]:
    """(the balconies, from below and each storey from the left, what could not be worked out)"""
    from bonsai.bim.module.rumsuppstallning import equipment, rooms

    own = rooms.own_storeys()
    if not own:
        return [], []
    there, indoors = _rooms()
    lines, walls = _lines(), _Walls()
    chains = logic.joined([points for points, *_rest in lines if _rest[2]])
    edges = [line for line in lines if line[3]]
    wanted = [(points, [edges[n] for n in mine]) for points, mine in chains]
    wanted += [(line[0], [line]) for line in lines if not line[3]]
    out, told = [], []
    for points, mine in wanted:
        floor = float(points[0, 2])
        storey = next((s for z, s in reversed(own) if z <= floor + 0.5), own[0][1])
        inside = [poly for poly, z, _s in indoors if abs(z - floor) < 0.6]
        poly = _clean(points) if len(points) > 3 else None
        if poly is not None and not LEAST < poly.area < MOST:
            continue
        ends = np.linalg.norm(points[-1, :2] - points[0, :2])
        if poly is None or mine[0][3] and ends < 0.3:
            poly = walls.closing(points, storey, inside)
        if poly is None or any(poly.intersection(i).area > 0.2 * poly.area for i in inside):
            continue
        outline = np.array(poly.exterior.coords)[:-1]
        facade = logic.house_side(outline, [m[0] for m in mine] if mine[0][3] else [])
        name = next((m[1] for m in mine if m[1]), "")
        out.append(logic.Balcony(outline, facade, floor, name, rails=[m[2] for m in mine], storey=storey))
    if out:
        found = equipment.doors([(*b.outline.min(0), *b.outline.max(0)) for b in out], True)
    taken = set()
    for one in out:
        poly = shapely.Polygon(one.outline)
        for n, (room, z, space) in enumerate(there):
            if n not in taken and abs(z - one.floor) < 0.3 and room.intersection(poly).area > 0.5 * min(room.area, poly.area):  # fmt: skip
                taken.add(n)
                _with_room(one, room, space)
                break
    out = [one for one in out if one.space is not None or _has_door(one, found)]
    for n, (room, z, space) in enumerate(there):
        if n in taken:
            continue
        outline = np.array(room.exterior.coords)[:-1]
        near = [line for line in lines if abs(line[0][0, 2] - z) < 0.3 and shapely.LineString(line[0][:, :2]).distance(room) < 0.3]  # fmt: skip
        storey = rc.get_storey(space) or next((s for h, s in reversed(own) if h <= z + 0.5), own[0][1])
        one = logic.Balcony(outline, logic.house_side(outline, [line[0] for line in near]), z, next((line[1] for line in near), ""), rails=[line[2] for line in near], storey=storey)  # fmt: skip
        one.space, one.name = space, _name_of(space)
        out.append(one)
    return sorted(out, key=lambda b: (round(b.floor, 1), round(b.corner[0]), b.corner[1])), told


def _name_of(space) -> str:
    return (getattr(space, "LongName", None) or space.Name or "").strip()


def _with_room(one: logic.Balcony, room, space) -> None:
    """The room decides, when somebody has given it another shape than it was given here."""
    one.space, one.name = space, _name_of(space)
    laid = ue.get_pset(space, PSET, "Kontur")
    now = text_of(np.array(room.exterior.coords)[:-1])
    if laid is not None and laid == now:
        one.laid = text_of(one.outline) == now
        return
    edge = shapely.Polygon(one.outline)
    if laid is not None or edge.symmetric_difference(room).area > 0.05:
        outline = np.array(room.exterior.coords)[:-1]
        facade = logic.house_side(outline, [_edge_of(one)])
        one.outline, one.facade = outline, facade
        one.__post_init__()


def _edge_of(one: logic.Balcony) -> np.ndarray:
    """The sides of its outline that a railing stands at."""
    a = next(n for n, p in enumerate(one.outline) if np.allclose(p, one.facade[1]) or np.allclose(p, one.facade[0]))
    ring = np.roll(one.outline, -a, axis=0)
    other = one.facade[0] if np.allclose(ring[0], one.facade[1]) else one.facade[1]
    if np.allclose(ring[1], other):
        ring = np.roll(ring, -1, axis=0)
    return ring


def text_of(outline) -> str:
    """The corners in centimetres, wherever the outline begins and whichever way it goes."""
    return " ".join(sorted(f"{x:.2f},{y:.2f}" for x, y in np.asarray(outline)[:, :2] + 0.0))


def reach_of(one: logic.Balcony) -> tuple[float, float]:
    """(how far its railing stands out from the edge, how high it is over the floor)"""
    out, high = 0.0, 0.0
    for e in one.rails:
        obj = tool.Ifc.get_object(e)
        points = _points(obj)
        own = (points[:, :2] - one.corner) @ np.stack((one.u, one.v), axis=1)
        out = max(out, float(own[:, 1].max()) - one.depth, -float(own[:, 0].min()), float(own[:, 0].max()) - one.length)
        high = max(high, float(points[:, 2].max()) - one.floor)
    return min(max(out, 0.0), logic.AROUND - 0.02), high


def front(one: logic.Balcony) -> tuple[float | None, float, float]:
    """(from the edge in front to the inside of its railing there, to its outside, how high it is), metres"""
    inner, outer, high = None, 0.0, 0.0
    axes = np.stack((one.u, one.v), axis=1)
    for e in one.rails:
        mesh = tool.Ifc.get_object(e).data
        points = _points(tool.Ifc.get_object(e))
        own = np.column_stack(((points[:, :2] - one.corner) @ axes - (0.0, one.depth), points[:, 2] - one.floor))
        edges = np.empty(len(mesh.edges) * 2, np.int32)
        mesh.edges.foreach_get("vertices", edges)
        a, b = own[edges[::2]], own[edges[1::2]]
        middle = _cut(a, b, 0, one.length / 2)  # as the section cuts it: its rails
        if len(middle := middle[middle[:, 1] > -0.5]):
            outer, high = max(outer, float(middle[:, 1].max())), max(high, float(middle[:, 2].max()))
        level = _cut(a, b, 2, 0.5)  # and half a metre up: its posts and its filling
        level = level[(level[:, 1] > -0.5) & (level[:, 0] > 0.15 * one.length) & (level[:, 0] < 0.85 * one.length)]
        if len(level):
            inner = min(float(level[:, 1].min()), np.inf if inner is None else inner)
            outer = max(outer, float(level[:, 1].max()))
    return inner, outer, high


def _cut(a: np.ndarray, b: np.ndarray, axis: int, at: float) -> np.ndarray:
    """Where the lines a-b go through a plane across an axis."""
    through = (a[:, axis] - at) * (b[:, axis] - at) < 0
    a, b = a[through], b[through]
    return a + (b - a) * ((at - a[:, axis]) / (b[:, axis] - a[:, axis]))[:, None]


def _points(obj) -> np.ndarray:
    points = np.empty(len(obj.data.vertices) * 3, np.float32)
    obj.data.vertices.foreach_get("co", points)
    m = np.array(obj.matrix_world)
    return points.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
