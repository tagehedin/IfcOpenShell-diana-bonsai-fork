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

"""Take a whole apartment as one block: its rooms, and what stands in them and between them.

What it shares with others - party walls, outer walls with their windows, the entrance door, the slab - is left out and
said. Nothing of a linked model is taken, but its walls count: a party wall in the structural engineer's file bounds the
rooms as any other."""

from __future__ import annotations

import collections
from dataclasses import dataclass, field

import bpy
import ifcopenshell.util.element
import numpy as np
import shapely

import bonsai.tool as tool
from bonsai.bim.module.apartment import core as apartments
from bonsai.bim.module.block import guard, nested
from bonsai.bim.module.block import members as block_members
from bonsai.bim.module.block.copies import BlockError
from bonsai.bim.module.rooms import rooms_core as rc

from . import find, flat_logic

WALLS = ("IfcWall", "IfcCurtainWall")
FLAT_THINGS = ("IfcCovering", "IfcSlab")  # by their area
BUILT = ("IfcColumn", "IfcBeam", "IfcMember", "IfcPlate", "IfcFooting", "IfcPile", "IfcRoof", "IfcTransportElement")
PIPES = ("IfcFlowSegment", "IfcFlowFitting")  # go on to the next flat
LOOK = 0.4  # m round the rooms: what is further away has nothing to do with the flat


@dataclass
class Flat:
    zone: object
    number: str = ""
    objects: list[bpy.types.Object] = field(default_factory=list)
    copies: list[bpy.types.Object] = field(default_factory=list)  # of other blocks, whole
    left: collections.Counter = field(default_factory=collections.Counter)  # class -> how many were left out
    linked: int = 0  # walls of linked models round it

    def taken(self) -> str:
        """4 rooms, 3 walls, 2 doors ..."""
        classes = (find.PLAIN.get(c, c) for o in self.objects if (c := tool.Ifc.get_entity(o).is_a()))
        words = collections.Counter(find.CALLED.get(c, ("thing", "things")) for c in classes)
        said = [f"{n} {names[n != 1]}" for names, n in words.most_common()]
        if self.copies:
            said.append(f"{len(self.copies)} cop{'y' if len(self.copies) == 1 else 'ies'} of other blocks")
        return ", ".join(said)

    def left_out(self) -> str:
        """6 walls, 3 windows, a door and 4 walls of linked models"""
        words = [find.called(c, n) for c, n in self.left.most_common()]
        if self.linked:
            words.append(f"{find.called('IfcWall', self.linked)} of linked models")
        return ", ".join(words)


def name_for(zone) -> str:
    """The type of the apartment, if no block is called that; else its number."""
    taken = {b.name for b in bpy.context.scene.BIMBlockProperties.block_definitions}
    of_type = ifcopenshell.util.element.get_pset(zone, apartments.PSET, "Typ") or ""
    number = apartments.number_of(zone)
    plain = f"Lägenhet {number}" if number else zone.Name or "Lägenhet"
    for name in (of_type, plain):
        if name and name not in taken:
            return name
    return next(f"{plain} {i}" for i in range(2, len(taken) + 3) if f"{plain} {i}" not in taken)


def apartment_of_rooms(rooms: list) -> object:
    """The one apartment of these rooms. BlockError says what is the matter when there is none."""
    zones = {apartments.apartment_of(r) for r in rooms}
    if zones == {None}:
        raise BlockError("The room is in no apartment yet. Make one first: New Apartment, or Apartments, Find")
    if None in zones or len(zones) > 1:
        raise BlockError("The selected rooms are not of one apartment. Select rooms of one")
    return zones.pop()


def block_of(zone) -> str:
    """The block the whole apartment is a copy of already."""
    around = None
    for room in apartments.rooms_of(zone):
        anchor = guard.copy_anchor(tool.Ifc.get_object(room))
        if anchor is None:
            return ""
        top = nested.top_of(anchor)
        if around not in (None, top):
            return ""
        around = top
    return around.get("bim_block") or "" if around is not None else ""


def _points(obj) -> np.ndarray:
    mesh = obj.data
    co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    world = np.array(obj.matrix_world, dtype=np.float64)
    return co.reshape(-1, 3).astype(np.float64) @ world[:3, :3].T + world[:3, 3]


def _box(obj) -> tuple[np.ndarray, np.ndarray]:
    world = np.array(obj.matrix_world, dtype=np.float64)
    corners = np.array(obj.bound_box, dtype=np.float64) if obj.type == "MESH" else np.zeros((1, 3))
    corners = corners @ world[:3, :3].T + world[:3, 3]
    return corners.min(axis=0), corners.max(axis=0)


def _outline(obj) -> shapely.Geometry:
    """Seen from above."""
    return find._from_above(obj, _points(obj)) if obj.type == "MESH" and len(obj.data.vertices) else shapely.Polygon()


def _object(element) -> bpy.types.Object | None:
    obj = tool.Ifc.get_object(element)
    return obj if isinstance(obj, bpy.types.Object) and obj.library is None else None


def _linked_walls(storey, plan_box) -> list:
    """Outlines of the walls in linked models that stand on this storey round the flat."""
    from bonsai.bim.module.rooms import linked
    from bonsai.bim.module.rooms import operator as rooms_operator

    floor = rc.storey_z(tool.Ifc.get(), storey)
    found = []
    for data in linked.shapes(floor, ("IfcWall", "IfcCurtainWall")).values():
        if data["bottom_z"] > floor + 1.0 or data["top_z"] < floor + 1.0:
            continue
        points = np.array([rooms_operator.ifc_to_blender(*map(float, p)) for p in data["verts"]])
        triangles = shapely.polygons(points[data["faces"]][:, :, :2])
        outline = shapely.union_all(triangles[shapely.area(triangles) > 1e-7])
        if outline.intersects(plan_box):
            found.append(outline)
    return found


def _is_outer(element) -> bool:
    return bool(ifcopenshell.util.element.get_pset(element, "Pset_WallCommon", "IsExternal"))


def _plans(zone) -> dict:
    """storey -> the flat on it"""
    by_storey = collections.defaultdict(list)
    for room in apartments.rooms_of(zone):
        if (obj := _object(room)) is not None and (storey := rc.get_storey(room)) is not None:
            by_storey[storey].append((room, obj))
    own = {r.id() for rooms in by_storey.values() for r, _o in rooms}
    plans = {}
    for storey, rooms in by_storey.items():
        indoors = [(r, o) for r, o in rooms if not rc.is_outdoor(r)] or rooms
        outdoors = [o for r, o in rooms if rc.is_outdoor(r) and (r, o) not in indoors]
        others = [o for r in rc.storey_spaces(storey, True) if r.id() not in own and (o := _object(r)) is not None]
        boxes = [_box(o) for _r, o in indoors]
        plan = flat_logic.Plan(
            shapely.union_all([_outline(o) for _r, o in indoors]),
            shapely.union_all([_outline(o) for o in outdoors]),
            shapely.union_all([_outline(o) for o in others]),
            min(float(low[2]) for low, _high in boxes),
            max(float(high[2]) for _low, high in boxes),
        )
        if not plan.rooms.is_empty:
            plans[storey] = plan
    if not plans:
        raise BlockError(f"The rooms of {zone.Name or 'the apartment'} are not loaded or have no shape")
    return plans


def gather(zone) -> Flat:
    """What belongs to an apartment. Nothing is changed."""
    bpy.context.view_layer.update()
    flat = Flat(zone, apartments.number_of(zone) or zone.Name or "")
    plans, tree = _plans(zone), nested.Tree()
    flat.objects = [
        o for r in apartments.rooms_of(zone) if (o := _object(r)) is not None and guard.copy_anchor(o) is None
    ]
    tops: dict[bpy.types.Object, None] = {}
    for storey, plan in plans.items():
        _gather_storey(flat, storey, plan, tops)
    for top in tops:  # a copy of a block goes whole, or not at all
        boxes = [_box(o) for o in tree.all_elements(top)]
        middles = [shapely.Point(*((low + high) / 2)[:2]) for low, high in boxes]
        on = [
            any(p.all.intersects(at) and p.reaches(b[0][2], b[1][2]) for p in plans.values())
            for at, b in zip(middles, boxes)
        ]
        if sum(on) >= flat_logic.WITHIN * len(on):
            flat.copies.append(top)
        elif sum(on) > 0.1 * len(on):
            flat.left[find.BLOCK] += 1
    return flat


def _gather_storey(flat: Flat, storey, plan: flat_logic.Plan, tops: dict) -> None:
    around = plan.rooms.union(plan.outdoors).buffer(LOOK)
    x0, y0, x1, y1 = around.bounds
    near = []
    for element in ifcopenshell.util.element.get_decomposition(storey):
        if not element.is_a("IfcElement") or element.is_a("IfcFeatureElement"):
            continue
        if (obj := _object(element)) is None:
            continue
        low, high = _box(obj)
        if low[0] > x1 or high[0] < x0 or low[1] > y1 or high[1] < y0:
            continue
        near.append((element, obj, low, high))
    walls = {e.id(): _outline(o) for e, o, _l, _h in near if any(e.is_a(c) for c in WALLS) and o.type == "MESH"}
    linked = _linked_walls(storey, around)
    flat.linked += sum(plan.touches(w) for w in linked)
    inside, doors = set(), []
    for element, obj, low, high in near:
        anchor = guard.copy_anchor(obj)
        if anchor is not None:
            tops[nested.top_of(anchor)] = None
            continue
        if obj.get("bim_block_role"):
            continue
        whole = ifcopenshell.util.element.get_aggregate(element)
        if whole is not None and whole.is_a("IfcElement"):
            continue  # goes with what it is part of
        if element.is_a("IfcDoor") or element.is_a("IfcWindow"):
            doors.append((element, obj, low, high))
            continue
        belongs = _belongs(element, obj, low, high, plan, walls, linked)
        if belongs:
            flat.objects.append(obj)
            inside.add(element.id())
        elif belongs is not None:
            flat.left[find.PLAIN.get(element.is_a(), element.is_a())] += 1
    for element, obj, low, high in doors:
        host = block_members.get_host(element)
        outline = shapely.box(low[0], low[1], high[0], high[1])
        if host is not None and host.id() in inside:
            flat.objects.append(obj)
        elif host is None and plan.share(outline) >= flat_logic.WITHIN and element.is_a("IfcDoor"):
            flat.objects.append(obj)  # its wall is in a linked model, and stands between rooms of the flat
        elif plan.touches(outline, 0.35) and plan.reaches(low[2], high[2]):
            flat.left[find.PLAIN.get(element.is_a(), element.is_a())] += 1


def _belongs(element, obj, low, high, plan: flat_logic.Plan, walls: dict, linked: list) -> bool | None:
    """None: it has nothing to do with the flat, so nothing has to be said."""
    if not plan.reaches(low[2], high[2]) and not element.is_a("IfcSlab"):
        return None
    if any(element.is_a(c) for c in WALLS):
        outline = walls.get(element.id()) or shapely.box(low[0], low[1], high[0], high[1])
        others = [w for i, w in walls.items() if i != element.id()] + linked
        place = flat_logic.place_of_wall(outline, plan, [w for w in others if w.distance(outline) < 0.2])
        if place == flat_logic.AWAY:
            return None
        return place == flat_logic.INSIDE and not _is_outer(element)
    if any(element.is_a(c) for c in FLAT_THINGS) or element.is_a("IfcVirtualElement"):
        outline = _outline(obj)
        share = plan.share(outline, outdoors=True)
        if share >= (
            flat_logic.MOSTLY if element.is_a("IfcSlab") or element.is_a("IfcCovering") else flat_logic.WITHIN
        ):
            return True if not element.is_a("IfcSlab") or plan.reaches(low[2], high[2]) else False
        return False if outline.intersection(plan.rooms).area > 0.05 else None
    middle = shapely.Point(*((low + high) / 2)[:2])
    if not plan.all.intersects(middle):
        return None
    return not any(element.is_a(c) for c in (*BUILT, *PIPES))
