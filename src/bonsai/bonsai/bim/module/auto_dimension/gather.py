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

"""The open plan as logic.py wants it: what is cut, what of it is partitions, and the rooms. In metres on the paper."""

from __future__ import annotations

from dataclasses import dataclass, field

import ifcopenshell.util.element
import ifcopenshell.util.unit
import numpy as np
import shapely
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.cad2 import strength
from bonsai.bim.module.draw_dimension import snap

from . import logic, way

STRUCTURE = 750  # a layer this strong carries: concrete, bricks, solid timber (cad2/strength.py)
LINING = 0.05  # m: a wall thinner than this is boards on something else
LEAST_ROOM = 0.5  # m2
WALLS = ("IfcWall", "IfcColumn", "IfcCurtainWall", "IfcPile", "IfcFooting")


class Cut(snap.Paper):
    """Without a window: nothing is pointed at."""

    def look(self) -> bool:
        return False


@dataclass
class Home:
    """Rooms that are dimensioned together: an apartment, or what lies outside them all."""

    name: str
    rooms: list[logic.Room] = field(default_factory=list)


@dataclass
class Plan:
    paper: snap.Paper
    bodies: list[logic.Body]
    filled: list[np.ndarray]
    fittings: list[np.ndarray]
    homes: list[Home]


def homes(drawing) -> dict[str, list]:
    """{apartment number, "" outside them: its rooms in this plan}"""
    from bonsai.bim.module.apartment import core
    from bonsai.bim.module.rooms import rooms_core

    out: dict[str, list] = {}
    for space in tool.Drawing.get_drawing_spaces(drawing):
        if not rooms_core.is_outdoor(space):
            zone = core.apartment_of(space)
            out.setdefault((zone.Name or "") if zone is not None else "", []).append(space)
    return dict(sorted(out.items()))


def read(context, camera, studs: bool, wanted: dict[str, list], also: np.ndarray | None = None) -> Plan:
    """wanted: as homes() gives it; also: points in the building whose surroundings are wanted too"""
    paper = Cut(context, camera)
    paper.studs = studs
    homes_ = [Home(name, _rooms(paper, spaces)) for name, spaces in wanted.items()]
    homes_ = [h for h in homes_ if h.rooms]
    all_rooms = [r.shape for h in homes_ for r in h.rooms]
    around = [*all_rooms, *(() if also is None else (shapely.multipoints(paper.flat(also)),))]
    near = shapely.union_all(around).buffer(1.0) if around else None
    depsgraph = context.evaluated_depsgraph_get()
    bodies, filled = [], _openings(paper)
    for (obj, matrix, element), box in zip(paper._things, paper._boxes):
        if near is None or not near.intersects(shapely.box(*box)):
            continue
        if element is not None and element.is_a("IfcCurtainWall"):
            filled.append(_outline_of(paper, obj, matrix))
        if element is not None and not any(element.is_a(c) for c in WALLS):
            continue
        raw = paper._cut(obj, matrix, depsgraph)
        if not len(raw[0]):
            continue
        partition = element is not None and _is_partition(paper, element, raw[0], all_rooms)
        faces = paper._to_studs(element, matrix, raw)[0] if partition else raw[0]
        lining = partition and _thickness(raw[0]) < LINING and paper._stud_faces(element) is None
        bodies.append(logic.Body((element, obj), not partition or lining, raw[0], faces, lining))
    return Plan(paper, bodies, filled, _fittings(paper, depsgraph), homes_)


def astray(plan: Plan) -> list:
    """Rooms that don't reach their walls: a wall has been moved since they were made."""
    rooms = [r for h in plan.homes for r in h.rooms]
    none = np.zeros((0, 2, 2))
    walls = np.concatenate([none, *(b.outline for b in plan.bodies)])
    shapes = np.array([r.shape for r in rooms])
    out = []
    for room in rooms:
        ring = room.shape.exterior
        points = shapely.get_coordinates(shapely.line_interpolate_point(ring, np.arange(0.05, ring.length, 0.2)))
        near = np.flatnonzero(shapely.dwithin(room.shape, shapes, 0.05))
        beside = [logic.ring_of(shapes[i]) for i in near if rooms[i] is not room]
        off = way.distances(points, walls)
        off[(way.distances(points, np.concatenate([none, *beside])) < 0.05) | (off < 0.02)] = np.inf
        # a wall that stands just as far from the room for most of a metre; at a wide opening it differs
        same = [0, *(np.abs(np.diff(off)) < 0.002), 0]  # inf - inf is no number, and not the same
        if max(len(run) for run in "".join("x" if s else " " for s in same).split(" ")) >= 3:
            out.append(room.key)
    return out


def _fittings(paper, depsgraph) -> list[np.ndarray]:
    """What stands fixed on the floor: cabinets, machines, sanitary ware. They are often flat symbols in a plan."""
    out = []
    for obj, matrix, element in (*paper._things, *paper._without_faces(depsgraph)):
        if element is not None and (
            element.is_a("IfcSanitaryTerminal")
            or element.is_a("IfcElectricAppliance")
            or element.is_a("IfcFurnishingElement")
            and ifcopenshell.util.element.get_pset(element, "AS_Skap")
        ):
            out.append(_outline_of(paper, obj, matrix))
    return out


def _openings(paper) -> list[np.ndarray]:
    """Where the doors and windows are that the plan goes through. In a plan they are often flat symbols on the floor, so
    their heights come from the file."""
    unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    out = []
    for element in (*tool.Ifc.get().by_type("IfcDoor"), *tool.Ifc.get().by_type("IfcWindow")):
        obj = tool.Ifc.get_object(element)
        if obj is None or obj.data is None:
            continue
        foot = obj.matrix_world.translation.z
        top = max((obj.matrix_world @ Vector(c)).z for c in obj.bound_box)
        top = max(top, foot + (element.OverallHeight or 0.0) * unit)
        if foot - 0.01 <= paper.point[2] <= top + 0.01:
            out.append(_outline_of(paper, obj, obj.matrix_world))
    return out


def _outline_of(paper, obj, matrix) -> np.ndarray:
    """Where a door or a window stands, seen from above."""
    corners = np.array(obj.bound_box)
    low, high = corners.min(axis=0), corners.max(axis=0)
    ring = np.array([(low[0], low[1]), (high[0], low[1]), (high[0], high[1]), (low[0], high[1])])
    m = np.array(matrix)
    flat = paper.flat(np.column_stack((ring, np.full(4, low[2]))) @ m[:3, :3].T + m[:3, 3])
    return np.stack((flat, np.roll(flat, -1, axis=0)), axis=1)


def _rooms(paper, spaces: list) -> list[logic.Room]:
    from bonsai.bim.module.dim_chain.logic import footprint_all
    from bonsai.bim.module.rooms import rooms_core
    from bonsai.bim.module.rooms.operator import ifc_to_blender

    out = []
    shapes = rooms_core.build_shapes(tool.Ifc.get(), set(spaces))
    for space in spaces:
        if (shape := shapes.get(space.id())) is None or (outline := footprint_all(shape)) is None:
            continue
        outline = max(shapely.get_parts(outline), key=lambda p: p.area)
        ring = [ifc_to_blender(x, y, shape["bottom_z"]) for x, y in np.array(outline.exterior.coords)[:, :2]]
        outline = shapely.make_valid(shapely.Polygon(paper.flat(ring)))
        outline = max(shapely.get_parts(outline), key=lambda p: p.area)
        if outline.geom_type == "Polygon" and outline.area > LEAST_ROOM:
            out.append(logic.Room(space, shapely.simplify(outline, 0.001), space.LongName or space.Name or ""))
    return out


def _thickness(pieces: np.ndarray) -> float:
    step = pieces[:, 1] - pieces[:, 0]
    way = step[np.argmax(np.linalg.norm(step, axis=1))]
    way = way / np.linalg.norm(way)
    across = pieces.reshape(-1, 2) @ np.array((-way[1], way[0]))
    return float(across.max() - across.min())


def _is_partition(paper, element, pieces: np.ndarray, rooms: list) -> bool:
    """A wall that is set out from the building's structure. The others are what it is set out from."""
    if not element.is_a("IfcWall"):
        return False
    common = ifcopenshell.util.element.get_pset(element, "Pset_WallCommon") or {}
    if common.get("IsExternal") or common.get("LoadBearing"):
        return False
    if paper._stud_faces(element) is not None:
        return True
    if _strongest(element) >= STRUCTURE:
        return False
    if common.get("IsExternal") is None and not _between_rooms(pieces, rooms):
        return False
    return True


def _strongest(element) -> int:
    material = ifcopenshell.util.element.get_material(element, should_skip_usage=True)
    if material is None:
        return 0
    if material.is_a("IfcMaterialLayerSet"):
        found = [layer.Material for layer in material.MaterialLayers if layer.Material]
    elif material.is_a("IfcMaterialConstituentSet"):
        found = [c.Material for c in material.MaterialConstituents or () if c.Material]
    elif material.is_a("IfcMaterialList"):
        found = list(material.Materials)
    else:
        found = [material] if material.is_a("IfcMaterial") else []
    return max((strength.of(m) for m in found), default=0)


def _between_rooms(pieces: np.ndarray, rooms: list) -> bool:
    """Rooms on both sides of it: nobody has said whether it is an outer wall."""
    step = pieces[:, 1] - pieces[:, 0]
    longest = int(np.argmax(np.linalg.norm(step, axis=1)))
    way = step[longest] / np.linalg.norm(step[longest])
    side = np.array((-way[1], way[0]))
    points = pieces.reshape(-1, 2)
    low, high = (points @ side).min(), (points @ side).max()
    s0, s1 = (points @ way).min(), (points @ way).max()
    for c in (low - 0.15, high + 0.15):
        places = shapely.points([way * s + side * c for s in np.linspace(s0 + 0.05, s1 - 0.05, 9)])
        if not any(shapely.contains(room, places).any() for room in rooms):
            return False
    return True
