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

"""Find what is already the same as a block: sets of free things that could be copies of it.

Every thing of the block must have its like: the same class, type, size and place among the others. Copies of other
blocks in it are looked for as copies of those blocks. Nothing is changed here.

The original of the block is what the others are held against, as it stands and seen in a mirror. What the mirror shows is
worked out as block/mirror.py would do it: a wall keeps its start and gets its layers on the other side, a door is turned
and is of the mirrored version of its type, if there is one in the project."""

from __future__ import annotations

import collections
import math
from dataclasses import dataclass, field

import bpy
import ifcopenshell.util.element
import numpy as np
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.apartment import core as apartments
from bonsai.bim.module.block import guard, mirrored_types, nested
from bonsai.bim.module.block import members as block_members
from bonsai.bim.module.block import mirror as block_mirror
from bonsai.bim.module.block import operator as block_operator
from bonsai.bim.module.block.copies import BlockError

from . import logic

BESIDE = 0.6  # m: a thing of the same class so near to where one is missing is that one, changed
FLIP_X, FLIP_Y = np.diag([-1.0, 1.0, 1.0, 1.0]), np.diag([1.0, -1.0, 1.0, 1.0])
HALF = np.diag([-1.0, -1.0, 1.0, 1.0])
BLOCK = "a block"  # as the class of a copy of a block in the block
PLAIN = {"IfcWallStandardCase": "IfcWall", "IfcSlabStandardCase": "IfcSlab", "IfcDoorStandardCase": "IfcDoor"}
PLAIN["IfcWindowStandardCase"] = "IfcWindow"
LONG = ("IfcWall", "IfcSlab", "IfcSpace", "IfcCovering", "IfcCurtainWall", "IfcVirtualElement")
CALLED = {
    "IfcWall": ("wall", "walls"),
    "IfcDoor": ("door", "doors"),
    "IfcWindow": ("window", "windows"),
    "IfcSpace": ("room", "rooms"),
    "IfcCovering": ("floor or ceiling", "floors or ceilings"),
    "IfcSlab": ("slab", "slabs"),
    "IfcFurnishingElement": ("piece of furniture", "pieces of furniture"),
    "IfcFurniture": ("piece of furniture", "pieces of furniture"),
    "IfcSystemFurnitureElement": ("piece of furniture", "pieces of furniture"),
    "IfcSanitaryTerminal": ("sanitary fitting", "sanitary fittings"),
    "IfcElectricAppliance": ("appliance", "appliances"),
    "IfcFlowTerminal": ("fitting", "fittings"),
    "IfcVirtualElement": ("room line", "room lines"),
    "IfcCurtainWall": ("glazed wall", "glazed walls"),
    "IfcColumn": ("column", "columns"),
    "IfcBeam": ("beam", "beams"),
    "IfcRailing": ("railing", "railings"),
    "IfcStair": ("stair", "stairs"),
    BLOCK: ("block", "blocks"),
}
OUTLINES = ("IfcSpace", "IfcSlab", "IfcCovering", "IfcVirtualElement")  # they are their shape, wherever their origin is
LOOSE = ("IfcFurnishingElement", "IfcFlowTerminal", "IfcBuildingElementProxy")  # what can stand in a flat as an extra


def called(ifc_class: str, count: int = 1) -> str:
    """a door, 2 doors"""
    one, many = CALLED.get(ifc_class) or ("thing", "things")
    return ("an " if one[0] in "aeiou" else "a ") + one if count == 1 else f"{count} {many}"


@dataclass(eq=False)
class Thing:
    obj: bpy.types.Object
    element: object  # None for a copy of a block
    ifc_class: str
    place: np.ndarray  # in the world; of a copy of a block: as if it was mirrored in X or not at all
    kind: tuple = ()
    low: np.ndarray | None = None  # of its shape, in its own axes
    high: np.ndarray | None = None
    side: tuple | None = None  # of a wall: which side its layers are on, and how far off its line
    other_y: bool = False  # the shape is the mirror image in Y of that of obj
    centre: np.ndarray | None = None  # in the world, of one that is only its outline
    in_block: str = ""  # the block it is part of, or that it is being edited

    @property
    def size(self) -> np.ndarray:
        return self.high - self.low

    @property
    def middle(self) -> np.ndarray:
        return (self.place @ np.append((self.low + self.high) / 2, 1.0))[:3]


@dataclass(eq=False)
class Change:
    """One thing of the block that has its like there, but not the same."""

    thing: Thing
    words: str
    reversed: bool = False


@dataclass(eq=False)
class Alike:
    place: np.ndarray  # of the origin
    mirrored: bool
    pairs: dict = field(default_factory=dict)  # key in the block -> Thing
    changes: dict = field(default_factory=dict)  # key in the block -> Change: becomes as in the block
    missing: dict = field(default_factory=dict)  # key in the block -> Thing of the block: left out in this copy
    extra: list = field(default_factory=list)  # classes of what is there besides: it stays free
    other_data: int = 0  # things with other property sets than in the block
    name: str = ""
    storey: str = ""
    height: float = 0.0
    skipped: str = ""  # why it can't be linked

    @property
    def is_alike(self) -> bool:
        return not self.changes and not self.missing

    def differences(self) -> list[str]:
        """In words: what is not the same."""
        return self.differences_of_changes() + self.differences_of_missing()

    def differences_of_changes(self) -> list[str]:
        counted = collections.Counter(c.words for c in self.changes.values())
        return [_of_many(words, n) for words, n in counted.items()]

    def differences_of_missing(self) -> list[str]:
        by_name = {CALLED.get(t.ifc_class): t.ifc_class for t in self.missing.values()}
        counted = collections.Counter(CALLED.get(t.ifc_class) for t in self.missing.values())
        return [f"{called(by_name[name], n)} missing" for name, n in counted.items()]

    def remarks(self) -> list[str]:
        """What stays as it is, but is good to know."""
        out = [f"{called(c, n)} more, not linked" for c, n in collections.Counter(self.extra).items()]
        if self.other_data:
            out.append(f"other properties on {self.other_data}")
        return out


def _of_many(words: str, count: int) -> str:
    """ "a door is 50 mm wider", of two: "2 doors: 50 mm wider"."""
    if count == 1:
        return words
    for one, many in CALLED.values():
        for start in (f"a {one} is ", f"an {one} is "):
            if words.startswith(start):
                return f"{count} {many}: {words[len(start) :]}"
    return f"{words} ({count} of them)"


# ---------------------------------------------------------------------------------------------
# Reading the model
# ---------------------------------------------------------------------------------------------


def _types(ifc_file) -> dict[int, int]:
    """element -> its type. Read at once: one by one is slow in a large project."""
    found = {}
    for rel in ifc_file.by_type("IfcRelDefinesByType"):
        number = rel.RelatingType.id()
        for element in rel.RelatedObjects:
            found[element.id()] = number
    return found


def _layers(element) -> tuple:
    """Of a wall without a type: what it is made of."""
    material = ifcopenshell.util.element.get_material(element, should_inherit=False)
    if material is not None and material.is_a("IfcMaterialLayerSetUsage"):
        material = material.ForLayerSet
    if material is None:
        return ()
    if material.is_a("IfcMaterialLayerSet"):
        return tuple(
            (round(l.LayerThickness, 6), l.Material.id() if l.Material else 0) for l in material.MaterialLayers
        )
    return (material.id(),)


def _side(element) -> tuple | None:
    usage = ifcopenshell.util.element.get_material(element, should_inherit=False)
    if usage is None or not usage.is_a("IfcMaterialLayerSetUsage"):
        return None
    return usage.DirectionSense, round(float(usage.OffsetFromReferenceLine or 0.0), 3)


def _box(obj, known: dict | None = None) -> tuple[np.ndarray, np.ndarray]:
    """known: the boxes of meshes that were looked at. Most things of a type share one."""
    if obj.type != "MESH":
        return np.zeros(3), np.zeros(3)
    mesh = obj.data.as_pointer()
    if known is not None and mesh in known:
        return known[mesh]
    corners = np.array([tuple(corner) for corner in obj.bound_box], dtype=np.float64)
    box = corners.min(axis=0), corners.max(axis=0)
    if known is not None:
        known[mesh] = box
    return box


def _centre(obj) -> np.ndarray:
    """The middle of what a shape holds, in its own axes: the same however it is cut in faces."""
    mesh = obj.data
    mesh.calc_loop_triangles()
    co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3).astype(np.float64)
    corners = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", corners)
    if not len(co):
        return np.zeros(3)
    about = co.mean(axis=0)
    a, b, c = (co[corners.reshape(-1, 3)] - about).transpose(1, 0, 2)
    volumes = np.einsum("ij,ij->i", a, np.cross(b, c))
    if abs(volumes.sum()) < 1e-9:
        return about
    return about + (volumes[:, None] * (a + b + c)).sum(axis=0) / (4 * volumes.sum())


def points_of(thing: Thing) -> np.ndarray:
    mesh = thing.obj.data if thing.obj.type == "MESH" else None
    if mesh is None or not len(mesh.vertices):
        return np.zeros((1, 3))
    co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3).astype(np.float64)
    return co * (1.0, -1.0, 1.0) if thing.other_y else co


def _thing(obj, element, types: dict, boxes: dict) -> Thing:
    ifc_class = PLAIN.get(element.is_a(), element.is_a())
    low, high = _box(obj, boxes)
    of_type = types.get(element.id(), 0)
    kind = (ifc_class, of_type) if of_type else (ifc_class, 0, _layers(element))
    side = _side(element) if ifc_class == "IfcWall" else None
    thing = Thing(obj, element, ifc_class, _matrix(obj), kind, low, high, side)
    if ifc_class in OUTLINES and obj.type == "MESH" and not block_mirror._maps_type(element):
        thing.kind = (*kind, "outline")
        thing.centre = (thing.place @ np.append(_centre(obj), 1.0))[:3]
    return thing


def _matrix(obj) -> np.ndarray:
    return np.array([tuple(row) for row in obj.matrix_world], dtype=np.float64)


def _copy_thing(anchor) -> Thing:
    """A copy of a block. Mirrored in Y is the same as mirrored in X and turned half round."""
    axes = block_mirror.mirror_axes(anchor)
    place = np.array(anchor.matrix_world.normalized(), dtype=np.float64)
    place = place @ HALF if "y" in axes else place
    kind = (BLOCK, anchor.get("bim_block") or "", len(axes) == 1)
    return Thing(anchor, None, BLOCK, place, kind, np.zeros(3), np.zeros(3))


def _edited_words() -> str:
    return "being edited"


class Everything:
    """What the block can be looked for among: everything of the same classes that is in no copy of it."""

    def __init__(self, tree: nested.Tree, name: str, classes: set[str], types: dict, storeys: set | None = None):
        ifc_file = tool.Ifc.get()
        own = set()
        for anchor in tree.copies(name):
            own.update(o.as_pointer() for o in (anchor, *tree.all_elements(anchor), *tree.all_inner(anchor)))
        self.by_class: dict[str, list[Thing]] = collections.defaultdict(list)
        boxes: dict = {}
        for ifc_class in classes - {BLOCK}:
            for exact in (ifc_class, *(k for k, v in PLAIN.items() if v == ifc_class)):
                try:
                    elements = ifc_file.by_type(exact, include_subtypes=False)
                except RuntimeError:  # not in this schema
                    continue
                for element in elements:
                    obj = tool.Ifc.get_object(element)
                    if not isinstance(obj, bpy.types.Object) or obj.library is not None or obj.as_pointer() in own:
                        continue
                    if storeys is not None and block_members.get_storey(element) not in storeys:
                        continue
                    thing = _thing(obj, element, types, boxes)
                    thing.in_block = self._block_of(obj)
                    self.by_class[ifc_class].append(thing)
        if BLOCK in classes:
            for anchor in tree.anchors:
                if anchor.as_pointer() in own or anchor.get("bim_block_role") not in guard.ANCHOR_ROLES:
                    continue
                if storeys is not None and not self._stands_on(tree, anchor, storeys):
                    continue
                thing = _copy_thing(anchor)
                if guard.is_being_edited(anchor):
                    thing.in_block = _edited_words()
                elif (outer := nested.outer_of(anchor)) is not None:
                    thing.in_block = nested.top_of(outer).get("bim_block") or "a block"
                self.by_class[BLOCK].append(thing)
        by_kind = collections.defaultdict(list)
        for things in self.by_class.values():
            for thing in things:
                by_kind[thing.kind].append(thing)
        self.by_kind = {}
        for kind, things in by_kind.items():
            middles = [t.centre for t in things] if kind[-1] == "outline" else None
            self.by_kind[kind] = logic.Pool.of(things, [t.place for t in things], middles)

    @staticmethod
    def _block_of(obj) -> str:
        if obj.get("bim_block_role") not in guard.ELEMENT_ROLES:
            return ""
        anchor = guard.copy_anchor(obj)
        return _edited_words() if anchor is None else nested.top_of(anchor).get("bim_block") or "a block"

    @staticmethod
    def _stands_on(tree, anchor, storeys) -> bool:
        found = (tool.Ifc.get_entity(o) for o in tree.all_elements(anchor))
        return any(block_members.get_storey(e) in storeys for e in found if e is not None)


# ---------------------------------------------------------------------------------------------
# The block, and the block in a mirror
# ---------------------------------------------------------------------------------------------


def _mirrored_type(element_type, obj) -> int:
    """The id of the mirrored version of a type, if there is one; of the type itself when it is alike on both sides; 0
    when there is none yet. block/mirrored_types.twin_of makes one: nothing may be made here."""
    from bonsai.bim.module.model import door_hinge, window_leaves

    data = door_hinge.data_of(element_type) if element_type.is_a("IfcTypeProduct") else None
    if data and data.get("door_type"):
        wanted = mirrored_types.mirrored_door(data)
        twin = element_type if door_hinge._same(data, wanted) else mirrored_types._find_door(element_type, wanted)
        return twin.id() if twin else 0
    opening = window_leaves.opening_of(element_type) if "Window" in element_type.is_a() else None
    if opening and (data := window_leaves.data_of(element_type)):
        wanted = window_leaves.mirrored(data)
        twin = element_type if door_hinge._same(data, wanted) else door_hinge.find_twin(element_type, wanted)
        return twin.id() if twin else 0
    swings = mirrored_types._other(getattr(element_type, "OperationType", None) or "")
    one_handed = bool(swings) and swings != element_type.OperationType
    one_handed = one_handed or bool(opening and window_leaves.OTHER_SIDE.keys() & set(opening.lights))
    if not one_handed and not mirrored_types.is_handed(obj, element_type):
        return element_type.id()
    twin, _made_from_this = mirrored_types._pair(element_type)
    if twin is None and mirrored_types._points(obj) is not None and mirrored_types._drawn_is_alike(obj, element_type):
        twin = mirrored_types._find_shape(element_type, obj)
    return twin.id() if twin else 0


class Pattern:
    """A block as the matching sees it."""

    def __init__(self, tree: nested.Tree, name: str, types: dict):
        original = tree.original(name)
        if original is None:
            raise BlockError(f"Block '{name}' has no original (its origin was not found).")
        self.name, self.original = name, original
        self.origin = np.array(original.matrix_world.normalized(), dtype=np.float64)
        self.keys: list[str] = []
        boxes: dict = {}
        self.things: list[Thing] = []
        for obj in tree.elements(original):
            element = tool.Ifc.get_entity(obj)
            if element is not None and element.is_a("IfcProduct"):
                self.keys.append(block_operator._source_key(obj))
                self.things.append(_thing(obj, element, types, boxes))
        for one in tree.inner(original):
            self.keys.append(nested.key_of(one))
            self.things.append(_copy_thing(one))
        self.classes = {t.ifc_class for t in self.things}
        number = {t.element.id(): i for i, t in enumerate(self.things) if t.element is not None}
        self.hosts = {}
        for i, thing in enumerate(self.things):
            host = block_members.get_host(thing.element) if thing.element is not None else None
            if host is not None and host.id() in number:
                self.hosts[i] = number[host.id()]
        from bonsai.bim.module.curtain_wall import mirrored

        # Glazed walls, turning stairs and railings are built anew in a mirror: theirs can't be told beforehand
        self.can_mirror = not mirrored.places([t.obj for t in self.things if t.element is not None])

    def in_mirror(self) -> list[Thing]:
        """Its things as they stand when it is mirrored in the X of its origin."""
        reflection = self.origin @ FLIP_X @ np.linalg.inv(self.origin)
        ifc_file, twins, out = tool.Ifc.get(), {}, []
        for thing in self.things:
            kind, low, high, side, other = thing.kind, thing.low, thing.high, thing.side, False
            centre = None if thing.centre is None else (reflection @ np.append(thing.centre, 1.0))[:3]
            if thing.element is None:
                place = reflection @ thing.place @ FLIP_X
                kind = (BLOCK, kind[1], not kind[2])
            elif (how := block_mirror.classify(thing.element)) == "turn" and centre is None:
                middle = FLIP_X.copy()
                middle[0, 3] = low[0] + high[0]
                place = reflection @ thing.place @ middle
                if len(kind) == 2 and kind[1]:
                    if kind[1] not in twins:
                        twins[kind[1]] = self._twin(ifc_file.by_id(kind[1]), thing.obj)
                    kind = (kind[0], twins[kind[1]] or -kind[1])
            else:
                place, other = reflection @ thing.place @ FLIP_Y, True
                low, high = low * (1, -1, 1), high * (1, -1, 1)
                low, high = np.minimum(low, high), np.maximum(low, high)
                if how == "wall" and side is not None:
                    side = ("NEGATIVE" if side[0] == "POSITIVE" else "POSITIVE", -side[1] + 0.0)
            out.append(Thing(thing.obj, thing.element, thing.ifc_class, place, kind, low, high, side, other, centre))
        return out

    @staticmethod
    def _twin(element_type, obj) -> int:
        return (
            _mirrored_type(element_type, obj)
            if getattr(element_type, "RepresentationMaps", None)
            else (element_type.id())
        )


# ---------------------------------------------------------------------------------------------
# Holding one thing against another
# ---------------------------------------------------------------------------------------------


def _has_holes(thing: Thing) -> bool:
    return bool(getattr(thing.element, "HasOpenings", None))


def _same_outline(own: Thing, move: np.ndarray, there: Thing) -> bool:
    """Floors, rooms: what they fill, not how they were drawn."""
    place = move @ own.place
    a = points_of(own) @ place[:3, :3].T + place[:3, 3]
    b = points_of(there) @ there.place[:3, :3].T + there.place[:3, 3]
    if (
        np.abs(a.min(axis=0) - b.min(axis=0)).max() > logic.NEAR
        or np.abs(a.max(axis=0) - b.max(axis=0)).max() > logic.NEAR
    ):
        return False
    if mirrored_types.same_points(a, b):
        return True
    # One can have a corner more in the middle of a straight side
    shapes = [_from_above(t.obj, points) for t, points in ((own, a), (there, b))]
    if shapes[0].is_empty or shapes[1].is_empty:
        return False
    return shapes[0].symmetric_difference(shapes[1]).area < 0.5 * logic.NEAR * shapes[0].length


def _from_above(obj, points: np.ndarray):
    import shapely

    obj.data.calc_loop_triangles()
    corners = np.empty(len(obj.data.loop_triangles) * 3, dtype=np.int32)
    obj.data.loop_triangles.foreach_get("vertices", corners)
    triangles = shapely.polygons(points[corners.reshape(-1, 3)][:, :, :2])
    return shapely.union_all(triangles[shapely.area(triangles) > 1e-7])


def same_size(own: Thing, there: Thing, move: np.ndarray) -> bool:
    """They are of one kind. Things of a type have its shape; what has a shape of its own is held against the other."""
    if own.element is None:
        return True
    if own.centre is not None:
        return _same_outline(own, move, there)
    if own.side is None and own.obj.data is there.obj.data and not own.other_y:
        return True  # the shape of their type
    near = logic.NEAR
    if np.abs(own.low - there.low).max() > near or np.abs(own.high - there.high).max() > near:
        return False
    if own.side is not None and there.side is not None:
        if own.side[0] != there.side[0] or abs(own.side[1] - there.side[1]) * tool_scale() > near:
            return False
    if own.ifc_class == "IfcWall" and (_has_holes(own) or _has_holes(there)):
        return _open_holes(own) == _open_holes(there)  # the doors are held against each other by themselves
    if own.obj.data is there.obj.data or (own.kind[1] and block_mirror._maps_type(own.element)):
        return True
    return mirrored_types.same_points(points_of(own), points_of(there))


def tool_scale() -> float:
    import ifcopenshell.util.unit

    return ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())


def _open_holes(thing: Thing) -> int:
    """Holes of a wall with nothing in them."""
    return sum(not rel.RelatedOpeningElement.HasFillings for rel in getattr(thing.element, "HasOpenings", None) or [])


def _mm(length: float) -> str:
    return f"{round(abs(length) * 1000)} mm"


def difference(own: Thing, place: np.ndarray, there: Thing) -> Change | None:
    """What is not the same about a thing that stands about where that of the block should. None: it is another thing."""
    name = called(own.ifc_class)
    away = own_middle(own, place) - there.middle
    size, size_there = own.size, there.size
    near = max(BESIDE, 0.5 * float(size[:2].max())) if own.ifc_class in LONG else BESIDE
    if np.linalg.norm(away[:2]) > near or abs(away[2]) > BESIDE:
        return None
    turned = logic.turn(place[:3, :3], there.place[:3, :3])
    flipped = abs(turned - math.pi) < logic.TURNED * 5
    if own.ifc_class == "IfcWall":
        if turned > math.radians(5) and abs(turned - math.pi) > math.radians(5):
            return None  # it goes another way
        if flipped and own.kind == there.kind and _same_from_the_other_end(own, place, there):
            return Change(there, f"{name} is drawn from its other end", reversed=True)
    wider, deeper, higher = (float(v) for v in size_there - size)
    words = ""
    if own.centre is not None:
        if own.kind != there.kind and abs(higher) > logic.NEAR:
            return Change(there, f"{name} is of another type")
        a, b = (
            _from_above(t.obj, points_of(t) @ at[:3, :3].T + at[:3, 3])
            for t, at in ((own, place), (there, there.place))
        )
        if a.intersection(b).area < 0.5 * max(a.area, b.area):
            return None
        if a.symmetric_difference(b).area > 0.5 * logic.NEAR * a.length:
            return Change(there, f"{name} has another outline")
        words = "is of another type" if own.kind != there.kind else "has another height"
        return Change(there, f"{name} {words}")
    if own.ifc_class == "IfcWall":
        if abs(wider) > logic.NEAR:
            words = f"is {_mm(wider)} {'longer' if wider > 0 else 'shorter'}"
        elif abs(higher) > logic.NEAR:
            words = f"is {_mm(higher)} {'higher' if higher > 0 else 'lower'}"
        elif own.kind != there.kind:
            words = "is of another type"
        elif own.side != there.side:
            words = "has its layers on the other side"
    else:
        if abs(wider) > logic.NEAR:
            words = f"is {_mm(wider)} {'wider' if wider > 0 else 'narrower'}"
        elif abs(higher) > logic.NEAR:
            words = f"is {_mm(higher)} {'higher' if higher > 0 else 'lower'}"
        elif abs(deeper) > logic.NEAR and own.ifc_class not in ("IfcDoor", "IfcWindow"):
            words = f"is {_mm(deeper)} {'deeper' if deeper > 0 else 'less deep'}"
        elif own.kind != there.kind:
            words = "is of another type"
    if not words and turned > logic.TURNED:
        words = f"is turned {math.degrees(turned):.0f}°" if turned > math.radians(0.5) else "is turned a little"
    if not words and (off := float(np.linalg.norm(place[:3, 3] - there.place[:3, 3]))) > logic.NEAR:
        words = f"stands {_mm(off)} away"
    return Change(there, f"{name} {words or 'has another shape'}")


def own_middle(own: Thing, place: np.ndarray) -> np.ndarray:
    return (place @ np.append((own.low + own.high) / 2, 1.0))[:3]


def _same_from_the_other_end(own: Thing, place: np.ndarray, there: Thing) -> bool:
    if np.abs(own.size - there.size).max() > logic.NEAR:
        return False
    if np.linalg.norm(own_middle(own, place) - there.middle) > logic.NEAR:
        return False
    return own.side is None or there.side is None or own.side[0] != there.side[0]


def data_of(element) -> dict:
    """What a block keeps the same in all its copies of the property sets of a thing."""
    if not getattr(element, "IsDefinedBy", None):
        return {}
    return {
        (name, p.Name): value
        for name, pset in block_operator._own_property_sets(element).items()
        for p in pset.HasProperties or []
        if (value := block_operator._property_value(p)) is not None
        and not block_operator.block_varying.is_varying_property(p.Name)
    }


# ---------------------------------------------------------------------------------------------
# Finding
# ---------------------------------------------------------------------------------------------


def find(name: str, storeys: set | None = None, nearly: bool = True) -> list[Alike]:
    """Sets that are the same as block name, or nearly. storeys: only on these. Those that can't be linked as they are
    part of something else say so (skipped)."""
    bpy.context.view_layer.update()
    tree = nested.Tree()
    types = _types(tool.Ifc.get())
    pattern = Pattern(tree, name, types)
    if not pattern.things:
        raise BlockError(f"Block '{name}' is empty.")
    every = Everything(tree, name, pattern.classes, types, storeys)
    count = len(pattern.things)
    versions = [(False, pattern.things)]
    if pattern.can_mirror:
        versions.append((True, pattern.in_mirror()))
    guesses = []
    for mirrored, things in versions:
        kinds, places = [t.kind for t in things], np.array([t.place for t in things])
        middles = np.array([np.zeros(3) if t.centre is None else t.centre for t in things])

        def same(number: int, thing: Thing, move: np.ndarray, things=things) -> bool:
            return same_size(things[number], thing, move)

        for move in logic.moves(kinds, places, every.by_kind):
            found = logic.settle(kinds, places, middles, every.by_kind, move, same)
            if logic.enough(len(found.pairs), count):
                guesses.append((len(found.pairs), not mirrored, found, things, places))
    guesses.sort(key=lambda g: (-g[0], not g[1]))
    taken: set[int] = set()
    data: dict[int, dict] = {}
    result = []
    for alike, unmirrored, found, things, places in guesses:
        if any(id(t) in taken for t in found.pairs.values()):
            continue  # the same set seen in another way, or one that shares something with a better one
        busy = collections.Counter(t.in_block for t in found.pairs.values() if t.in_block)
        one = Alike(found.move @ pattern.origin, not unmirrored)
        if busy and sum(busy.values()) * 2 >= alike:
            one.pairs = {pattern.keys[i]: t for i, t in found.pairs.items()}
            one.skipped = busy.most_common(1)[0][0]
            taken.update(id(t) for t in found.pairs.values())
            _name(one, pattern)
            result.append(one)
            continue
        pairs = {i: t for i, t in found.pairs.items() if not t.in_block}
        pairs = {i: t for i, t in pairs.items() if _in_the_same_wall(pattern, pairs, i, t)}
        if not logic.enough(len(pairs), count) or (not nearly and len(pairs) < count):
            continue
        one.pairs = {pattern.keys[i]: t for i, t in pairs.items()}
        here = {id(t) for t in pairs.values()}
        for i in set(range(count)) - set(pairs):
            change = _changed(things[i], found.move @ places[i], every, taken | here)
            if change is None:
                one.missing[pattern.keys[i]] = pattern.things[i]
            else:
                one.changes[pattern.keys[i]] = change
                here.add(id(change.thing))
        taken |= here
        _leave_out_with_their_walls(one, pattern)
        for i, thing in pairs.items():
            if thing.element is not None:
                if i not in data:
                    data[i] = data_of(pattern.things[i].element)
                one.other_data += data[i] != data_of(thing.element)
        _name(one, pattern)
        result.append(one)
    _extras([r for r in result if not r.skipped])
    return sorted(result, key=lambda r: (not r.is_alike, r.height, r.name))


def _in_the_same_wall(pattern: Pattern, pairs: dict, number: int, thing: Thing) -> bool:
    """A door counts only when it sits in the wall that stands for the wall of the block's door."""
    if number not in pattern.hosts:
        return True
    wall = pairs.get(pattern.hosts[number])
    host = block_members.get_host(thing.element)
    return wall is None or (host is not None and host == wall.element)


def _leave_out_with_their_walls(one: Alike, pattern: Pattern) -> None:
    """A door of a wall that is not there can't be brought there."""
    for number, host in pattern.hosts.items():
        key = pattern.keys[number]
        if pattern.keys[host] in one.missing and key in one.changes:
            del one.changes[key]
            one.missing[key] = pattern.things[number]


def _changed(own: Thing, place: np.ndarray, every: Everything, taken: set[int]) -> Change | None:
    """The thing that stands for one of the block that has no like, if there is one."""
    if own.element is None:
        return None
    middle = own_middle(own, place)
    best = None
    for thing in every.by_class[own.ifc_class]:
        if id(thing) in taken or thing.in_block:
            continue
        if np.abs(thing.place[:3, 3] - place[:3, 3]).max() > 20.0:
            continue
        if (change := difference(own, place, thing)) is None:
            continue
        rank = float(np.linalg.norm(thing.middle - middle)) + 0.3 * (thing.kind != own.kind)
        if best is None or rank < best[0]:
            best = rank, change
    return best[1] if best else None


def _name(one: Alike, pattern: Pattern) -> None:
    """What to call it: the number of its apartment, or its rooms, or where it is."""
    from bonsai.bim.module.copy_storey import copier

    elements = [t.element for t in (*one.pairs.values(), *(c.thing for c in one.changes.values())) if t.element]
    rooms = [e for e in elements if e.is_a("IfcSpace")]
    tree = None
    for thing in one.pairs.values():
        if thing.element is None:
            tree = tree or nested.Tree()
            inner = [e for o in tree.all_elements(thing.obj) if (e := tool.Ifc.get_entity(o)) is not None]
            rooms += [e for e in inner if e.is_a("IfcSpace")]
            elements += inner
    storeys = collections.Counter(s for e in elements if (s := block_members.get_storey(e)) is not None)
    zones = collections.Counter(z for r in rooms if (z := apartments.apartment_of(r)) is not None)
    if storeys:
        storey = storeys.most_common(1)[0][0]
        one.storey, one.height = storey.Name or "", copier.elevation(storey)
    if zones:
        zone = zones.most_common(1)[0][0]
        one.name = apartments.number_of(zone) or zone.Name or ""
    if not one.name and rooms:
        names = sorted({" ".join(filter(None, (r.Name, r.LongName))) for r in rooms})
        one.name = logic.listed([n for n in names if n], 2)
    if not one.name:
        x, y = one.place[:2, 3]
        one.name = f"at {x:.1f}, {y:.1f}"


def _extras(found: list[Alike]) -> None:
    """Doors in the walls and furniture in the rooms of a set that the block does not have."""
    known = {
        t.element.id()
        for one in found
        for t in (*one.pairs.values(), *(c.thing for c in one.changes.values()))
        if t.element is not None
    }
    shapes, whose = [], []
    import shapely

    from bonsai.bim.module.block import rooms as block_rooms

    for one in found:
        for thing in (*one.pairs.values(), *(c.thing for c in one.changes.values())):
            if thing.element is None:
                continue
            for filling in block_members.hosted_fillings(thing.element):
                if filling.id() not in known:
                    known.add(filling.id())
                    one.extra.append(PLAIN.get(filling.is_a(), filling.is_a()))
            if thing.element.is_a("IfcSpace") and (edges := block_rooms.outline(thing.obj)):
                lines = shapely.MultiLineString([[a.xy, b.xy] for a, b in edges])
                shape = shapely.union_all(shapely.get_parts(shapely.polygonize([lines])))
                shapes.append(shape)
                whose.append(
                    (one, edges[0][0].z, max((thing.obj.matrix_world @ v.co).z for v in thing.obj.data.vertices))
                )
    if not shapes:
        return
    loose, boxes = [], {}
    for ifc_class in LOOSE:
        for element in tool.Ifc.get().by_type(ifc_class):
            if element.id() in known:
                continue
            obj = tool.Ifc.get_object(element)
            if not isinstance(obj, bpy.types.Object) or obj.library is not None or obj.get("bim_block_role"):
                continue
            low, high = _box(obj, boxes)
            loose.append((element, tuple(obj.matrix_world @ Vector(((low + high) / 2).tolist()))))
    if not loose:
        return
    at = np.array([middle for _element, middle in loose])
    seen = set()
    for number, room in zip(*shapely.STRtree(shapes).query(shapely.points(at[:, :2]), predicate="within")):
        one, floor, top = whose[room]
        if number not in seen and floor - 0.1 <= at[number, 2] <= top:
            seen.add(number)
            ifc_class = loose[number][0].is_a()
            one.extra.append(PLAIN.get(ifc_class, ifc_class))


def text(found: list[Alike]) -> str:
    """ "4 alike: 1203, 1303 (PLAN 12, 13). 1 nearly alike: 1003 (a door is 50 mm wider)"."""
    alike, nearly = (
        [f for f in found if f.is_alike and not f.skipped],
        [f for f in found if not f.is_alike and not f.skipped],
    )
    out = []
    if alike:
        storeys = list(dict.fromkeys(f.storey for f in alike if f.storey))
        out.append(
            f"{len(alike)} alike: {', '.join(f.name for f in alike)}" + (f" ({', '.join(storeys)})" if storeys else "")
        )
    if nearly:
        out.append(
            f"{len(nearly)} nearly alike: " + ", ".join(f"{f.name} ({logic.listed(f.differences())})" for f in nearly)
        )
    for one in (f for f in found if f.skipped):
        out.append(f"{one.name} is {_why(one)}")
    return ". ".join(out)


def _why(one: Alike) -> str:
    return "being edited" if one.skipped == _edited_words() else f"part of block '{one.skipped}'"
