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

# This file was generated with the assistance of an AI coding tool.
"""Tag Drawing (diana-bonsai-fork, audit 2612 proposal 8).

Tags a whole drawing in one go: door/window littera, room name + number + area, wall type and
fire class. Every tag is an ordinary Bonsai TEXT annotation:

- it belongs to the drawing's group, so it prints in that drawing only;
- it is assigned to its element (IfcRelAssignsToProduct), and its text is a Bonsai literal such as
  ``{{type.Tag}}``, so the SVG/DXF and the viewport always show the element's current data
  (tool.Drawing.replace_text_literal_variables, upstream);
- its style comes from an annotation type ("Tagg littera", "Tagg rum", ...). Restyling that type
  (text size class, symbol) restyles every tag of the category.

Re-running is safe: one tag per element and category per drawing, tags whose element was deleted,
left the drawing or lost its data are removed, tags the user moved by hand stay where they are,
other tags follow their element. Elements that already carry a hand-made tag in the drawing (any
other TEXT annotation assigned to them) are left alone, so nothing is ever tagged twice.

Bookkeeping lives in a pset "EPset_AutoTag": on the style types (Category) and on each tag
(Category + Placement, the position the tool last gave it, to recognise a hand-moved tag). No
per-frame or depsgraph handler is involved.
"""

from __future__ import annotations

import base64
import hashlib
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from fractions import Fraction
from typing import Optional

import bpy
import ifcopenshell
import ifcopenshell.util.element
import ifcopenshell.util.unit
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.apartment import core as apartment_core
from bonsai.bim.module.drawing_tags import dot_leader, linked, spots, words
from bonsai.bim.module.littera.instances import is_own_mark
from bonsai.bim.module.rooms.rooms_core import is_outdoor

PSET = "EPset_AutoTag"

LITTERA, ROOM, WALL, FIRE, APARTMENT = "LITTERA", "ROOM", "WALL", "FIRE", "APARTMENT"
CATEGORIES = (LITTERA, ROOM, WALL, FIRE, APARTMENT)

# Category -> (annotation type name, EPset_Annotation Classes, EPset_Annotation Symbol)
STYLES = {
    LITTERA: ("Tagg littera", "small", None),
    ROOM: ("Tagg rum", "regular", None),
    WALL: ("Tagg väggtyp", "small", "rectangle-tag"),
    FIRE: ("Tagg brandklass", "small", None),
    APARTMENT: ("Tagg lägenhet", "regular", None),
}
# fork 2027-01-02: a category can be written in more than one way. The way is kept on the annotation type.
CLEARED = "Cleared"  # where we had put it before it was moved because it stood on another text (module readable)
LOOK, LARGE, LINES = "Look", "LARGE", "LINES"  # as the drawings of old; 2.5 mm; a line to a dot, not a box
SMALL = "SMALL"  # 1.8 mm: a balcony among rooms of 2.5 mm

# Paper sizes in mm (drawing/data.py FONT_SIZES; rectangle-tag is 12 x 5 mm in symbols.svg).
TEXT_HEIGHT_MM = {"small": 1.8, "regular": 2.5, "large": 3.5, "header": 5.0, "title": 7.0}
GAP_MM = 1.0  # clear distance between the element's face and the tag
MIN_WALL_RUN_MM = 8.0  # a wall run shorter than this on paper gets no wall-type tag
MOVED_TOLERANCE = 0.002  # m in the drawing plane: closer than this = still where the tool put it

FIRE_PSETS = (("IfcDoor", "Pset_DoorCommon"), ("IfcWindow", "Pset_WindowCommon"), ("IfcWall", "Pset_WallCommon"))

ROOM_AREA_QUANTITIES = ("NetFloorArea", "GrossFloorArea")


@dataclass
class Options:
    littera: bool = True
    rooms: bool = True
    walls: bool = True
    fire: bool = True
    fill_type_marks: bool = True
    calculate_room_areas: bool = True
    own_marks: bool = False
    take_away: bool = False  # fork: the kinds not wanted are removed from the drawing (simple/tags.py)
    # fork 2027-01-02, for working drawings:
    large: bool = False  # every text 2.5 mm
    hinge: bool = False  # D9-1:H
    fire_walls: bool = True
    numbers: str = "ALL"  # room numbers: ALL, STORAGE (with the apartment's: 1110F) or NONE
    decimals: bool = False  # 7,4 m2, not 7
    shared: bool = True  # rooms of no apartment too: the stairwell and the walkway of a storey of apartments
    apartments: bool = False  # number, type and living area, in the hall
    lines: bool = False  # wall types with a line to a dot, not in a box
    without: tuple = ()  # wall type marks that are not written
    linked: bool = True  # walls, doors and windows of linked models too
    without_linked: tuple = ()  # (file, name of a type): types of linked models that are not marked
    # fork: what has had its tag in this drawing before (signs). Without one now: somebody has deleted it, and it stays so
    known: Optional[frozenset] = None
    look_only: bool = False  # nothing in the file is changed

    def look(self, category: str, product=None) -> str:
        if category == ROOM and self.large and product is not None and is_outdoor(product):
            return SMALL
        words = [LARGE] if self.large and category not in (ROOM, APARTMENT) else []
        return " ".join(words + ([LINES] if self.lines and category == WALL else []))


@dataclass
class Target:
    product: ifcopenshell.entity_instance
    category: str
    literals: list[str]
    xy: tuple[float, float]  # drawing-plane (camera) coordinates, metres
    angle: float  # radians, in the drawing plane
    line: list = field(default_factory=list)  # fork: a line from the text to this, seen from xy
    align: str = "center"
    size: float = 2.5  # mm, of a text that is put where there is room for it


@dataclass
class Report:
    created: dict = field(default_factory=lambda: {c: 0 for c in CATEGORIES})
    updated_text: int = 0
    moved: int = 0
    kept_hand_moved: int = 0
    removed: int = 0
    taken_away: int = 0
    skipped_hand_tagged: int = 0
    no_littera: list = field(default_factory=list)
    filled_type_marks: list = field(default_factory=list)
    rooms_without_area: int = 0
    short_wall_runs: int = 0
    walls_without_mark: int = 0
    calculated_areas: int = 0
    notes: list = field(default_factory=list)
    signs: frozenset = frozenset()  # fork: of everything that is to have a tag
    unseen: bool = False  # fork: something of a linked model can't be seen now, so what was known of it still holds
    linked_hidden: int = 0
    linked_without_mark: int = 0

    def message(self) -> str:
        made = sum(self.created.values())
        parts = []
        if made:
            names = {
                LITTERA: "type mark", ROOM: "room", WALL: "wall type", FIRE: "fire class", APARTMENT: "apartment"
            }  # fmt: skip
            detail = ", ".join(f"{n} {names[c]}" for c, n in self.created.items() if n)
            parts.append(f"Added {made} tags ({detail}).")
        elif not self.taken_away:
            parts.append("No new tags were needed.")
        if self.taken_away:
            parts.append(f"Took {self.taken_away} tags away.")
        if self.updated_text:
            parts.append(f"Updated the text rule of {self.updated_text} tags.")
        if self.moved:
            parts.append(f"Moved {self.moved} tags to follow their element.")
        if self.kept_hand_moved:
            parts.append(f"Left {self.kept_hand_moved} hand-placed tags where they are.")
        if self.removed:
            parts.append(f"Removed {self.removed} tags whose element was deleted, left the drawing or lost its data.")
        if self.skipped_hand_tagged:
            parts.append(f"Skipped {self.skipped_hand_tagged} elements that already have a hand-made tag here.")
        if self.filled_type_marks:
            shown = ", ".join(self.filled_type_marks[:6]) + (" ..." if len(self.filled_type_marks) > 6 else "")
            parts.append(
                f"Set the type mark of {len(self.filled_type_marks)} types from the first word of their name ({shown})."
            )
        if self.calculated_areas:
            parts.append(f"Calculated the floor area of {self.calculated_areas} rooms.")
        if self.no_littera:
            parts.append(
                f"{len(self.no_littera)} doors/windows got no type mark tag because their type has no type mark; "
                "set the Tag of their type and run Tag Drawing again."
            )
        if self.walls_without_mark:
            parts.append(
                f"{self.walls_without_mark} walls got no wall-type tag because their type has no type mark "
                '(a name like "Gyproc ..." is not used as one); set the Tag of their type.'
            )
        if self.rooms_without_area:
            parts.append(f"{self.rooms_without_area} rooms have no floor area, so their tag shows no area.")
        if self.linked_without_mark:
            parts.append(f"{self.linked_without_mark} elements of linked models got no mark: their type has no name.")
        if self.linked_hidden:
            parts.append(f"{self.linked_hidden} hidden elements of linked models got no new mark.")
        parts.extend(self.notes)
        return " ".join(parts)


# --------------------------------------------------------------------------------------------
# Drawing geometry helpers
# --------------------------------------------------------------------------------------------


LOW_WALL = 0.2  # m: lower than this above the floor it is a kerb, not a wall


class Frame:
    """The drawing's camera frame: camera-local x/y is the paper plane, -z is the view direction."""

    def __init__(self, camera: bpy.types.Object, drawing: ifcopenshell.entity_instance):
        self.camera = camera
        self.matrix = tool.Drawing.get_camera_matrix(camera)
        self.inverse = self.matrix.inverted()
        self.rotation_inverse = self.inverse.to_3x3()
        self.clip_start = camera.data.clip_start
        self.target_view = tool.Drawing.get_drawing_target_view(drawing)
        pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing") or {}
        try:
            self.scale = float(Fraction(pset.get("Scale") or "1/100"))
        except (ValueError, ZeroDivisionError):
            self.scale = 0.01
        if self.scale <= 0:
            self.scale = 0.01
        self.unit_scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
        self.outlines: dict = {}  # of rooms, by the name of the object
        from bonsai.bim.module.drawing import titleblock_data

        storey = titleblock_data.storey_of_view(drawing) if self.target_view == "PLAN_VIEW" else None
        level = tool.Misc.get_storey_elevation_in_si(storey) if storey is not None else None
        # from the camera; without a storey nothing counts as standing on it
        self.floor = level - self.matrix.translation.z if level is not None else 0.0

    def paper(self, mm: float) -> float:
        """Paper millimetres -> model metres at the drawing's scale."""
        return mm / 1000.0 / self.scale

    def corners(self, obj: bpy.types.Object) -> list[Vector]:
        m = self.inverse @ obj.matrix_world
        return [m @ Vector(c) for c in obj.bound_box]

    def crosses_cut(self, obj: bpy.types.Object) -> bool:
        zs = [c.z for c in self.corners(obj)]
        cut = -self.clip_start
        return min(zs) < cut < max(zs)

    def seen_from_above(self, obj: bpy.types.Object) -> bool:
        """It stands on this storey and is lower than the cut: a parapet, the low wall under a roof."""
        top = max(c.z for c in self.corners(obj))
        return self.floor + LOW_WALL < top <= -self.clip_start

    def direction(self, obj: bpy.types.Object, axis: int) -> Optional[Vector]:
        d = self.rotation_inverse @ obj.matrix_world.to_3x3().col[axis]
        d2 = Vector((d.x, d.y))
        if d2.length < 1e-6:
            return None
        return d2.normalized()

    def to_plane(self, world: Vector) -> Vector:
        p = self.inverse @ world
        return Vector((p.x, p.y))

    def tag_matrix(self, xy: tuple[float, float], angle: float) -> Matrix:
        # Same depth as tool.Drawing.ensure_annotation_in_drawing_plane: just in front of the camera.
        z = -self.clip_start - 0.05
        return self.matrix @ Matrix.Translation((xy[0], xy[1], z)) @ Matrix.Rotation(angle, 4, "Z")

    def plane_xy_angle(self, obj: bpy.types.Object) -> tuple[float, float, float]:
        """An object's position and text angle in the drawing plane (used by the tests)."""
        m = self.inverse @ obj.matrix_world
        x_axis = m.to_3x3().col[0]
        return m.translation.x, m.translation.y, math.atan2(x_axis.y, x_axis.x)


def readable_angle(direction: Optional[Vector]) -> float:
    """Text along a direction, turned so it reads from the bottom or the right (drafting rule)."""
    if direction is None:
        return 0.0
    a = math.atan2(direction.y, direction.x)
    if a > math.pi / 2 + 1e-3:
        a -= math.pi
    elif a <= -math.pi / 2 + 1e-3:  # a wall that stands upright all but a hair reads from the right too
        a += math.pi
    return a


def local_bbox(obj: bpy.types.Object) -> tuple[Vector, Vector]:
    xs, ys, zs = zip(*[tuple(c) for c in obj.bound_box])
    return Vector((min(xs), min(ys), min(zs))), Vector((max(xs), max(ys), max(zs)))


def room_polygon(frame: Frame, obj: bpy.types.Object):
    """The room's outline in the drawing plane (union of its faces that face the camera)."""
    if obj.name not in frame.outlines:
        frame.outlines[obj.name] = _room_polygon(frame, obj)
    return frame.outlines[obj.name]


def _room_polygon(frame: Frame, obj: bpy.types.Object):
    import shapely
    import shapely.ops

    if obj.type != "MESH" or not obj.data.polygons:
        return None
    m = frame.inverse @ obj.matrix_world
    normal_m = m.to_3x3().inverted().transposed()
    verts = [m @ v.co for v in obj.data.vertices]
    polys, seen = [], set()
    for poly in obj.data.polygons:
        n = normal_m @ poly.normal
        if n.length == 0 or abs(n.normalized().z) < 0.9:
            continue
        pts = [(verts[i].x, verts[i].y) for i in poly.vertices]
        same = frozenset((round(x, 4), round(y, 4)) for x, y in pts)
        if len(pts) < 3 or same in seen:  # the floor of the room says the same as its top
            continue
        seen.add(same)
        p = shapely.Polygon(pts)
        if not p.is_valid:
            p = shapely.make_valid(p)
        if p.area > 1e-6:
            polys.append(p)
    if not polys:
        return None
    shape = shapely.ops.unary_union(polys)
    if shape.geom_type != "Polygon":
        parts = [g for g in getattr(shape, "geoms", []) if g.geom_type == "Polygon"]
        if not parts:
            return None
        shape = max(parts, key=lambda g: g.area)
    return shape


def room_label_point(frame: Frame, obj: bpy.types.Object) -> tuple[Optional[tuple[float, float]], object]:
    import shapely.ops

    polygon = None
    if frame.target_view in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW"):
        try:
            polygon = room_polygon(frame, obj)
        except Exception:
            polygon = None
    if polygon is not None:
        try:
            p = shapely.ops.polylabel(polygon, tolerance=0.02)
            return (p.x, p.y), polygon
        except Exception:
            c = polygon.representative_point()
            return (c.x, c.y), polygon
    corners = frame.corners(obj)
    xs = [c.x for c in corners]
    ys = [c.y for c in corners]
    return ((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2), None


# --------------------------------------------------------------------------------------------
# Data rules (what a tag says)
# --------------------------------------------------------------------------------------------


# A type mark: 1-5 capital letters, a digit, then letters/digits/dashes (Martin's littera style).
LITTERA_PATTERN = re.compile(r"^[A-ZÅÄÖ]{1,5}[0-9][0-9A-Za-zÅÄÖåäö\-]*$")


def is_revit_id(tag: str) -> bool:
    return tag.strip().isdigit()


def littera_literal(product: ifcopenshell.entity_instance, options: Options, report: Report) -> Optional[str]:
    if linked.is_linked(product):  # which way a linked door is hung is not known
        if options.own_marks and product.own:
            return linked.OWN
        return linked.MARK if product.mark else None
    literal = _littera_literal(product, options, report)
    hung = product.is_a("IfcDoor") or product.is_a("IfcWindow")  # the word is empty where there is no hinge side
    return f"{literal}{{{{fork.hinge}}}}" if literal and options.hinge and hung else literal


def _littera_literal(product: ifcopenshell.entity_instance, options: Options, report: Report) -> Optional[str]:
    """The literal for a door/window/wall type mark, or None when there is no usable type mark."""
    if options.own_marks and is_own_mark(getattr(product, "Tag", None)):
        return "{{Tag}}"
    element_type = ifcopenshell.util.element.get_type(product)
    if element_type is not None and element_type.Tag and not is_revit_id(element_type.Tag):
        return "{{type.Tag}}"
    if ifcopenshell.util.element.get_pset(product, "BIP", "TypeID"):
        return "{{BIP.TypeID}}"
    if element_type is not None and options.fill_type_marks and not element_type.Tag and element_type.Name:
        mark = element_type.Name.strip().split()[0] if element_type.Name.strip() else ""
        if LITTERA_PATTERN.match(mark):  # "DT10-12", "F2", "YV101b"; not "Gyproc" or "Lägenhetsskiljande"
            if options.look_only:
                return "{{type.Tag}}"
            tool.Ifc.run("attribute.edit_attributes", product=element_type, attributes={"Tag": mark})
            report.filled_type_marks.append(mark)
            return "{{type.Tag}}"
    return None


def fire_pset_name(product: ifcopenshell.entity_instance) -> Optional[str]:
    for ifc_class, pset in FIRE_PSETS:
        if product.is_a(ifc_class):
            return pset
    return None


def fire_literal(product: ifcopenshell.entity_instance) -> Optional[str]:
    if linked.is_linked(product):
        return linked.FIRE if product.fire else None
    pset = fire_pset_name(product)
    if not pset:
        return None
    value = ifcopenshell.util.element.get_pset(product, pset, "FireRating")
    drive = "{{fork.drive}}" if product.is_a("IfcDoor") else ""
    if value is None or not str(value).strip():
        return drive if words.has_drive(product) else None
    return drive + "{{" + pset + ".FireRating}}"


def room_area_quantity(space: ifcopenshell.entity_instance) -> Optional[str]:
    qto = ifcopenshell.util.element.get_pset(space, "Qto_SpaceBaseQuantities") or {}
    for name in ROOM_AREA_QUANTITIES:
        if qto.get(name):
            return name
    return None


def room_literals(
    space: ifcopenshell.entity_instance, area_quantity: Optional[str], options: Optional[Options] = None
) -> list[str]:
    lines = []
    options = options or Options()
    if options.numbers == "STORAGE" and _is_storage(space):
        lines.append("{{fork.apartment}}F")
    if space.LongName:
        lines.append("{{LongName}}")
    if space.Name and options.numbers == "ALL":
        lines.append("{{Name}}")
    if area_quantity and options.decimals:
        lines.append("{{fork.area}}")
    elif area_quantity:
        # Whole square metres with the Swedish unit style, as on Martin's A-40 plans ("13 m²").
        lines.append(f'``concat(round({{{{Qto_SpaceBaseQuantities.{area_quantity}}}}}, 1), " m²")``')
    return lines


def _is_storage(space: ifcopenshell.entity_instance) -> bool:
    from bonsai.bim.module.apartment import core

    return core.room_function(space) == "Förråd" and core.apartment_of(space) is not None


def calculate_room_areas(spaces: list[ifcopenshell.entity_instance]) -> int:
    """Upstream quantity take-off (ifc5d) for rooms without a floor area."""
    import ifc5d.qto

    ifc_file = tool.Ifc.get()
    # The IfcOpenShell calculator, not the Blender one: same quantities, but no temporary Blender
    # objects (the Blender rule took ~15 s for Plan 11's 71 rooms).
    rule_name = "IFC4X3QtoBaseQuantities" if ifc_file.schema == "IFC4X3" else "IFC4QtoBaseQuantities"
    rules = ifc5d.qto.rules.get(rule_name)
    if not rules or not spaces:
        return 0
    results = ifc5d.qto.quantify(ifc_file, set(spaces), rules)
    ifc5d.qto.edit_qtos(ifc_file, results, target_units=tool.Qto.get_target_units(), rules=rules)
    return sum(1 for s in spaces if room_area_quantity(s))


# --------------------------------------------------------------------------------------------
# Where a tag goes
# --------------------------------------------------------------------------------------------


def host_object(element):
    """The Blender object of the wall a door or window stands in; the linked.Shape of it in a linked model."""
    if linked.is_linked(element):
        return element.host
    host = host_wall(element)
    return tool.Ifc.get_object(host) if host else None


def host_wall(element: ifcopenshell.entity_instance) -> Optional[ifcopenshell.entity_instance]:
    for rel in getattr(element, "FillsVoids", None) or []:
        for void in getattr(rel.RelatingOpeningElement, "VoidsElements", None) or []:
            return void.RelatingBuildingElement
    return None


def filling_crosses_plan_cut(frame: Frame, element: ifcopenshell.entity_instance, obj: bpy.types.Object) -> bool:
    """Is a door/window cut by a plan's cut plane? In a plan Bonsai shows doors and windows with
    their flat 2D plan symbol, so the Blender object has no height: use the IFC height instead."""
    if linked.is_linked(element):
        return frame.crosses_cut(obj)
    cut_z = (frame.matrix @ Vector((0.0, 0.0, -frame.clip_start))).z
    z0 = obj.matrix_world.translation.z
    height = getattr(element, "OverallHeight", None)
    if height:
        return z0 - 1e-4 < cut_z < z0 + height * frame.unit_scale
    host = host_wall(element)
    host_obj = tool.Ifc.get_object(host) if host else None
    if isinstance(host_obj, bpy.types.Object):
        return z0 < cut_z and frame.crosses_cut(host_obj)
    return frame.crosses_cut(obj)


def opening_spot_plan(
    frame: Frame,
    element: ifcopenshell.entity_instance,
    obj: bpy.types.Object,
    half_height: float,
    step: int = 0,
    large: bool = False,
    rooms: Iterable = (),
    homes: Iterable = frozenset(),
    lines: int = 1,
):
    """Door/window in a plan: just beyond the wall face on the element's local +Y side (the side
    Martin's A-40 tags sit on: 59 of 59 doors and 8 of 8 windows), centred on the opening, text
    along the wall."""
    lo, hi = local_bbox(obj)
    x_dir = frame.direction(obj, 0)
    y_dir = frame.direction(obj, 1)
    if x_dir is None or y_dir is None:
        return None
    face_y, back_y, thickness = hi.y, lo.y, 1.0
    # The plan symbol includes the door swing, so take the wall face from the host wall.
    host_obj = host_object(element)
    if isinstance(host_obj, (bpy.types.Object, linked.Shape)):
        to_local = obj.matrix_world.inverted() @ host_obj.matrix_world
        ys = [(to_local @ Vector(c)).y for c in host_obj.bound_box]
        if max(ys) - min(ys) < 2.0:  # a sane wall thickness in the element's frame
            face_y, back_y, thickness = max(ys), min(ys), max(ys) - min(ys)
    face = frame.to_plane(obj.matrix_world @ Vector(((lo.x + hi.x) / 2, face_y, 0.0)))
    inner = frame.to_plane(obj.matrix_world @ Vector(((lo.x + hi.x) / 2, back_y, 0.0)))
    outward = face - inner
    if large and element.is_a("IfcWindow") and outward.length > 1e-9:  # fork: outside the building
        import shapely

        way = outward.normalized() * 0.3
        there, here = (
            [i for i, r in enumerate(rooms) if r.contains(shapely.Point(at))] for at in (face + way, inner - way)
        )
        if there and here:  # rooms on both sides: out of the apartment, or else the side that our own windows look to
            lived_in, other = (bool(homes.intersection(side)) for side in (there, here))
            own = not linked.is_linked(element) and (
                ifcopenshell.util.element.get_pset(element, "BBIM_Window")
                or ifcopenshell.util.element.get_pset(
                    ifcopenshell.util.element.get_type(element) or element, "BBIM_Window"
                )
            )
            turn = lived_in if lived_in != other else bool(own)
        else:
            turn = bool(there)
        if turn:
            face, outward = inner, -outward
    if outward.length > 1e-9:
        y_dir = outward.normalized()  # follows mirrored elements too
    gap, apart = GAP_MM, 1.4
    if large:  # fork: outside the casing of a door in a thin wall, and room between two lines
        gap, apart = 3.75 if element.is_a("IfcDoor") and thickness < 0.15 else 1.5, 1.95
        angle = readable_angle(x_dir)
        if (
            y_dir.x * -math.sin(angle) + y_dir.y * math.cos(angle) > 0
        ):  # above the wall: the mark is read first there too
            step = lines - 1 - step
    distance = frame.paper(gap) + half_height + step * 2 * half_height * apart
    p = face + y_dir * distance
    return (p.x, p.y), readable_angle(x_dir)


def above_spot(frame: Frame, obj: bpy.types.Object, half_height: float, step: int = 0):
    """Sections and elevations: centred above the element's outline, horizontal text."""
    corners = frame.corners(obj)
    xs = [c.x for c in corners]
    ys = [c.y for c in corners]
    y = max(ys) + frame.paper(GAP_MM) + half_height + step * 2 * half_height * 1.4
    return ((min(xs) + max(xs)) / 2, y), 0.0


def free_stretches(obj: bpy.types.Object, wall: ifcopenshell.entity_instance, axis: int, margin: float) -> list:
    """Where along a wall, in its own axes, there is no door, window or hole."""
    lo, hi = local_bbox(obj)
    blocked = []
    inv = obj.matrix_world.inverted()
    if linked.is_linked(wall):  # its holes are known from its shape
        ends = [lo[axis], *(v for stretch in obj.stretches for v in stretch), hi[axis]]
        blocked = [(a, b) for a, b in zip(ends[::2], ends[1::2]) if b - a > 0.02]
    for rel in getattr(wall, "HasOpenings", []) or []:
        opening = rel.RelatedOpeningElement
        objs = [tool.Ifc.get_object(f.RelatedBuildingElement) for f in getattr(opening, "HasFillings", []) or []]
        objs.append(tool.Ifc.get_object(opening))
        for o in objs:
            if not isinstance(o, bpy.types.Object):
                continue
            vals = [(inv @ (o.matrix_world @ Vector(c)))[axis] for c in o.bound_box]
            blocked.append((min(vals), max(vals)))
    segments = [(lo[axis], hi[axis])]
    for b0, b1 in sorted(blocked):
        b0, b1 = b0 - margin, b1 + margin
        new = []
        for s0, s1 in segments:
            if b1 <= s0 or b0 >= s1:
                new.append((s0, s1))
                continue
            if b0 > s0:
                new.append((s0, b0))
            if b1 < s1:
                new.append((b1, s1))
        segments = new
    return segments


def wall_spot_plan(
    frame: Frame,
    obj: bpy.types.Object,
    wall: ifcopenshell.entity_instance,
    half_height: float,
    half_width: float,
    rooms: list,
    step: int = 0,
):
    """Wall in a plan: in the middle of the longest stretch without doors/windows, beside the wall
    on the room side (local +Y if both or neither side is a room), text along the wall."""
    lo, hi = local_bbox(obj)
    axis = 0 if (hi.x - lo.x) >= (hi.y - lo.y) else 1
    across = 1 - axis
    segments = free_stretches(obj, wall, axis, frame.paper(0.5) + half_width)
    if segments:
        s0, s1 = max(segments, key=lambda s: s[1] - s[0])
        along = (s0 + s1) / 2
    else:
        along = (lo[axis] + hi[axis]) / 2
    along_dir = frame.direction(obj, axis)
    across_dir = frame.direction(obj, across)
    if along_dir is None or across_dir is None:
        return None
    mid = [(lo[i] + hi[i]) / 2 for i in range(3)]

    def face_point(sign: int) -> Vector:
        co = list(mid)
        co[axis] = along
        co[across] = hi[across] if sign > 0 else lo[across]
        return frame.to_plane(obj.matrix_world @ Vector(co))

    distance = frame.paper(GAP_MM) + half_height + step * 2 * half_height * 1.4
    spots = {}
    for sign in (1, -1):
        face = face_point(sign)
        other = face_point(-sign)
        outward = face - other
        d = outward.normalized() if outward.length > 1e-9 else across_dir * sign
        spots[sign] = face + d * distance
    side = 1
    if rooms:
        import shapely

        def in_room(p: Vector) -> bool:
            pt = shapely.Point(p.x, p.y)
            return any(r.contains(pt) for r in rooms)

        if not in_room(spots[1]) and in_room(spots[-1]):
            side = -1
    p = spots[side]
    return (p.x, p.y), readable_angle(along_dir)


def wall_run_representatives(frame: Frame, walls: list, objs: dict, tagged: Iterable[int] = ()) -> tuple[list, int]:
    """One tag per wall run: walls of the same type (and fire rating) that continue each other in a
    straight line are one wall to the reader, so only the longest piece is tagged - or the one that has the tag already
    (ids in tagged), so that it stays where it is when a piece is added. Runs shorter
    than MIN_WALL_RUN_MM on paper get no tag (too short to carry a 12 mm tag box)."""
    tagged = set(tagged)
    infos = []
    for w in walls:
        o = objs[w]
        lo, hi = local_bbox(o)
        axis = 0 if (hi.x - lo.x) >= (hi.y - lo.y) else 1
        across = 1 - axis
        mid = [(lo[i] + hi[i]) / 2 for i in range(3)]
        a, b = list(mid), list(mid)
        a[axis], b[axis] = lo[axis], hi[axis]
        p0 = frame.to_plane(o.matrix_world @ Vector(a))
        p1 = frame.to_plane(o.matrix_world @ Vector(b))
        d = p1 - p0
        if d.length < 1e-6:
            continue
        thickness = abs(hi[across] - lo[across]) * o.matrix_world.to_3x3().col[across].length
        whole = d.length
        if linked.is_linked(w):
            key, whole = (w.source.reference, w.type_name or w.id(), w.fire), max(whole, o.length)
        else:
            element_type = ifcopenshell.util.element.get_type(w)
            fire = ifcopenshell.util.element.get_pset(w, "Pset_WallCommon", "FireRating")
            key = (element_type.id() if element_type else -w.id(), str(fire or ""))
        infos.append({"wall": w, "p0": p0, "dir": d.normalized(), "length": d.length, "t": thickness, "key": key, "whole": whole})  # fmt: skip

    parent = list(range(len(infos)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(infos):
        for j in range(i + 1, len(infos)):
            b = infos[j]
            if a["key"] != b["key"] or abs(a["dir"].cross(b["dir"])) > 0.02:
                continue
            offset = b["p0"] - a["p0"]
            if abs(a["dir"].cross(offset)) > max(a["t"], b["t"]) / 2 + 0.01:
                continue  # parallel but not on one line
            s0, s1 = 0.0, a["length"]
            t0 = offset.dot(a["dir"])
            t1 = t0 + b["dir"].dot(a["dir"]) * b["length"]
            t0, t1 = min(t0, t1), max(t0, t1)
            if t0 > s1 + 0.05 or t1 < s0 - 0.05:
                continue  # a gap between them
            parent[find(j)] = find(i)

    runs: dict[int, list] = {}
    for i in range(len(infos)):
        runs.setdefault(find(i), []).append(infos[i])
    chosen, too_short = [], 0
    for members in runs.values():
        total = sum(m["whole"] for m in members)
        if total < frame.paper(MIN_WALL_RUN_MM):
            too_short += 1
            continue
        chosen.append(max(members, key=lambda m: (m["wall"].id() in tagged, m["whole"]))["wall"])
    return chosen, too_short


# --------------------------------------------------------------------------------------------
# IFC bookkeeping
# --------------------------------------------------------------------------------------------


def get_style_type(category: str, create: bool = True, look: str = "") -> Optional[ifcopenshell.entity_instance]:
    ifc_file = tool.Ifc.get()
    kind = "IfcAnnotation/TEXT_LEADER" if LINES in look else "IfcAnnotation/TEXT"
    for t in ifc_file.by_type("IfcTypeProduct"):
        if (t.ApplicableOccurrence or "") != kind:
            continue
        pset = ifcopenshell.util.element.get_pset(t, PSET) or {}
        if pset.get("Category") == category and (pset.get(LOOK) or "") == look:
            return t
    if not create:
        return None
    name, classes, symbol = STYLES[category]
    if LARGE in look:
        name, classes = f"{name} 2,5", "regular"
    if SMALL in look:
        name, classes = f"{name} 1,8", "small"
    if LINES in look:
        name, classes, symbol = f"{name} med linje", f"{classes} {dot_leader.CLASS}", None
    t = tool.Ifc.run("root.create_entity", ifc_class="IfcTypeProduct", name=name)
    t.ApplicableOccurrence = kind
    pset = tool.Ifc.run("pset.add_pset", product=t, name="EPset_Annotation")
    props = {"Classes": classes}
    if symbol:
        props["Symbol"] = symbol
    tool.Ifc.run("pset.edit_pset", pset=pset, properties=props)
    pset = tool.Ifc.run("pset.add_pset", product=t, name=PSET)
    tool.Ifc.run("pset.edit_pset", pset=pset, properties={"Category": category} | ({LOOK: look} if look else {}))
    return t


def style_half_height(frame: Frame, style_type: Optional[ifcopenshell.entity_instance], category: str) -> float:
    pset = ifcopenshell.util.element.get_pset(style_type, "EPset_Annotation") if style_type else None
    pset = pset or {}
    if pset.get("Symbol") == "rectangle-tag":
        return frame.paper(2.5)
    classes = (pset.get("Classes") or STYLES[category][1]).split()
    size = next((TEXT_HEIGHT_MM[c] for c in classes if c in TEXT_HEIGHT_MM), TEXT_HEIGHT_MM["regular"])
    return frame.paper(size / 2)


def tag_category(annotation: ifcopenshell.entity_instance) -> Optional[str]:
    """The tag category of an annotation made by Tag Drawing (read from its style type)."""
    element_type = ifcopenshell.util.element.get_type(annotation)
    if element_type is None:
        return None
    category = ifcopenshell.util.element.get_pset(element_type, PSET, "Category")
    return category if category in CATEGORIES else None


def stored_placement(
    annotation: ifcopenshell.entity_instance, frame: Frame, name: str = "Placement"
) -> Optional[Matrix]:
    """Where the tool last put the tag, as a world matrix. Stored in world coordinates ("x y z ax ay az": origin
    and text direction), so re-framing the drawing (moving or turning its camera) does not make every tag look
    hand-moved. An older record in drawing-plane coordinates ("x y angle") is read in the current frame."""
    value = ifcopenshell.util.element.get_pset(annotation, PSET, name, should_inherit=False)
    if not value:
        return None
    try:
        numbers = [float(v) for v in str(value).split()]
    except ValueError:
        return None
    if len(numbers) == 3:
        return frame.tag_matrix((numbers[0], numbers[1]), numbers[2])
    if len(numbers) != 6:
        return None
    origin, x_axis = Vector(numbers[:3]), Vector(numbers[3:])
    if x_axis.length < 1e-9:
        return None
    m = Matrix.Identity(4)
    m.col[0][:3] = x_axis.normalized()
    m.col[3][:3] = origin
    return m


def pset_of(element: ifcopenshell.entity_instance) -> ifcopenshell.entity_instance:
    found = ifcopenshell.util.element.get_pset(element, PSET, should_inherit=False)
    return tool.Ifc.get().by_id(found["id"]) if found else tool.Ifc.run("pset.add_pset", product=element, name=PSET)


def write_placement(annotation: ifcopenshell.entity_instance, matrix: Matrix, **others) -> None:
    """others: further places to remember, by name."""
    values = {}
    for name, m in {"Placement": matrix, **others}.items():
        o, x = m.translation, m.to_3x3().col[0].normalized()
        values[name] = f"{o.x:.4f} {o.y:.4f} {o.z:.4f} {x.x:.6f} {x.y:.6f} {x.z:.6f}"
    tool.Ifc.run("pset.edit_pset", pset=pset_of(annotation), properties=values)


def placements_differ(frame: Frame, a: Matrix, b: Matrix) -> bool:
    """Do two tag placements differ in the drawing? The distance along the view direction is ignored: Bonsai
    may push annotations to the camera's depth, and that is not a move the reader sees."""
    view = (frame.matrix.to_3x3().col[2]).normalized()
    delta = a.translation - b.translation
    delta -= view * delta.dot(view)
    if delta.length > MOVED_TOLERANCE:
        return True
    xa, xb = a.to_3x3().col[0].normalized(), b.to_3x3().col[0].normalized()
    return xa.angle(xb, 0.0) > math.radians(0.5)


def is_hand_moved(frame: Frame, obj: bpy.types.Object, annotation: ifcopenshell.entity_instance) -> bool:
    stored = stored_placement(annotation, frame)
    if stored is None:
        return True  # never placed by the tool (or the record was removed): treat as the user's
    return placements_differ(frame, obj.matrix_world, stored)


def current_literals(annotation: ifcopenshell.entity_instance) -> list[str]:
    rep = tool.Drawing.get_annotation_representation(annotation)
    if not rep:
        return []
    return [i.Literal for i in rep.Items if i.is_a("IfcTextLiteral")]


def current_alignment(annotation: ifcopenshell.entity_instance) -> str:
    rep = tool.Drawing.get_annotation_representation(annotation)
    items = [i for i in rep.Items if i.is_a("IfcTextLiteralWithExtent")] if rep else []
    return items[0].BoxAlignment if items else "center"


def remove_tag(annotation: ifcopenshell.entity_instance) -> None:
    obj = tool.Ifc.get_object(annotation)
    if isinstance(obj, bpy.types.Object):
        tool.Geometry.delete_ifc_object(obj)
        try:
            bpy.data.objects.remove(obj)
        except ReferenceError:
            pass
    else:
        tool.Ifc.run("root.remove_product", product=annotation)


def set_tag_literals(obj: bpy.types.Object, literals: list[str], align: str = "center") -> None:
    tool.Drawing.edit_text_literals(obj, [{"Literal": text, "BoxAlignment": align} for text in literals])


def refresh_text_display(obj: bpy.types.Object) -> None:
    """Drop the viewport's cached text so it redraws from the IFC. (Not import_text_attributes: that
    evaluates every literal and is only needed when the user opens the text for editing, which
    upstream does itself; it cost ~10 ms per literal, 4 s on Plan 11.)"""
    from bonsai.bim.module.drawing.data import DecoratorData

    DecoratorData.data.pop(obj.name, None)


def show_new_marks() -> None:
    """A type of a linked model is called something else now, in every drawing that is open in Blender."""
    from bonsai.bim.module.drawing.data import DecoratorData

    for name in list(DecoratorData.data):
        obj = bpy.data.objects.get(name) if isinstance(name, str) else None
        element = tool.Ifc.get_entity(obj) if obj is not None else None
        if element is not None and element.is_a("IfcAnnotation") and linked.said_by(element):
            DecoratorData.data.pop(name)


def leader_curve(frame: Frame, target: Target) -> bpy.types.Curve:
    """The line of a tag in the tag's own axes: from its text to what it is about."""
    curve = bpy.data.curves.new("TEXT_LEADER", "CURVE")
    curve.dimensions = "3D"
    c, s = math.cos(target.angle), math.sin(target.angle)
    spline = curve.splines.new("POLY")
    spline.points.add(len(target.line))
    for p, (x, y) in zip(spline.points, [target.xy, *target.line]):
        x, y = x - target.xy[0], y - target.xy[1]
        p.co = (x * c + y * s, y * c - x * s, 0.0, 1.0)
    return curve


def create_tag(
    frame: Frame,
    drawing: ifcopenshell.entity_instance,
    context: ifcopenshell.entity_instance,
    style_type: ifcopenshell.entity_instance,
    target: Target,
) -> ifcopenshell.entity_instance:
    ifc_file = tool.Ifc.get()
    kind, curve = ("TEXT_LEADER", leader_curve(frame, target)) if target.line else ("TEXT", None)
    obj = bpy.data.objects.new(kind, curve)
    obj.matrix_world = frame.tag_matrix(target.xy, target.angle)
    collection = tool.Blender.get_object_bim_props(frame.camera).collection
    (collection or bpy.context.scene.collection).objects.link(obj)

    element = tool.Ifc.run("root.create_entity", ifc_class="IfcAnnotation", predefined_type=kind, name=kind)
    tool.Root.set_object_name(obj, element)
    tool.Ifc.link(element, obj)
    items = [tool.Drawing.add_literal(Literal=text, BoxAlignment=target.align) for text in target.literals]
    if curve:
        places = [tuple(c / frame.unit_scale for c in p.co[:2]) for p in curve.splines[0].points]
        polyline = ifc_file.createIfcPolyline([ifc_file.createIfcCartesianPoint(p) for p in places])
        items.insert(0, ifc_file.createIfcGeometricCurveSet([polyline]))
    # Same shape as upstream's IfcTextLiteral representation (api/geometry/add_representation).
    representation = ifc_file.createIfcShapeRepresentation(context, context.ContextIdentifier, "Annotation3D", items)
    tool.Ifc.run("geometry.assign_representation", product=element, representation=representation)
    if curve:
        curve.name = tool.Loader.get_mesh_name(representation)
        tool.Ifc.link(representation, curve)
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    if style_type is not None:
        tool.Ifc.run("type.assign_type", related_objects=[element], relating_type=style_type)
    if linked.is_linked(target.product):
        linked.write_said(element, target.product)
    elif target.product is not None:
        tool.Ifc.run("drawing.assign_product", relating_product=target.product, related_object=element)
    if target.category:  # a text that somebody has written has none
        write_placement(element, obj.matrix_world)
    refresh_text_display(obj)
    return element


def show_in_drawing(camera: bpy.types.Object, tags: list) -> None:
    """Into the drawing's collection: it is found by the group, so the tags must be in that first. Before 2027-01-01
    they came in the hidden "Unsorted" and were seen on paper only."""
    home = tool.Blender.get_object_bim_props(camera).collection
    for tag in tags:
        obj = tool.Ifc.get_object(tag)
        if isinstance(obj, bpy.types.Object) and (home is None or obj.name not in home.objects):
            tool.Collector.assign(obj, should_clean_users_collection=True)


# --------------------------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------------------------


def collect_targets(
    frame: Frame,
    drawing: ifcopenshell.entity_instance,
    options: Options,
    report: Report,
    styles: dict,
    hand_tagged: set[int],
    tagged_walls: Iterable[int] = (),
    scene: Optional[linked.Scene] = None,
) -> list[Target]:
    view = frame.target_view
    is_plan = view == "PLAN_VIEW"
    is_rcp = view == "REFLECTED_PLAN_VIEW"
    is_section = view == "SECTION_VIEW"
    is_elevation = view == "ELEVATION_VIEW"

    elements = tool.Drawing.get_drawing_elements(drawing)
    objs = {}
    skipped = set()
    for e in elements:
        if e.is_a("IfcAnnotation") or not e.is_a("IfcElement"):
            continue
        if e.id() in hand_tagged:
            skipped.add(e.id())
            continue
        o = tool.Ifc.get_object(e)
        if isinstance(o, bpy.types.Object):
            objs[e] = o
    if scene is not None and options.linked:
        for e in scene.elements.values():
            if e.id() in hand_tagged:
                skipped.add(e.id())
            elif e.type_key not in options.without_linked:
                objs[e] = e.shape

    def cut(e) -> bool:
        return frame.crosses_cut(objs[e])

    doors_windows = [e for e in objs if e.is_a("IfcDoor") or e.is_a("IfcWindow")]
    walls = [e for e in objs if e.is_a("IfcWall")]
    if is_plan:
        doors_windows = [e for e in doors_windows if filling_crosses_plan_cut(frame, e, objs[e])]
        walls = [e for e in walls if cut(e) or frame.seen_from_above(objs[e])]
    elif is_section:
        doors_windows = [e for e in doors_windows if cut(e)]
    elif is_elevation:
        # Only openings that face the viewer (their local Y runs along the view direction).
        facing = []
        for e in doors_windows:
            d = frame.rotation_inverse @ objs[e].matrix_world.to_3x3().col[1]
            if d.length > 0 and abs(d.normalized().z) > 0.7:
                facing.append(e)
        doors_windows = facing
        walls = []
    else:  # reflected ceiling plan: rooms only
        doors_windows, walls = [], []
    if is_section:
        walls = []  # wall-type tags in sections are rare and would sit in the hatch; not done
    if scene is not None:  # what is hidden now keeps its mark, but gets no new one
        unseen = {e for e in (*doors_windows, *walls) if linked.is_linked(e) and e.is_hidden and e.id() not in scene.tagged}  # fmt: skip
        doors_windows, walls = ([e for e in some if e not in unseen] for some in (doors_windows, walls))
        report.linked_hidden = len(unseen)
    walls, short_runs = wall_run_representatives(frame, walls, objs, tagged_walls) if walls else ([], 0)

    spaces = []
    rooms_polygons, homes = [], set()  # homes: which of them belong to an apartment; a walkway outside does not
    if options.rooms or (options.walls and walls):
        space_objs = {}
        for s in tool.Drawing.get_drawing_spaces(drawing):
            o = tool.Ifc.get_object(s)
            if isinstance(o, bpy.types.Object) and (is_rcp or is_elevation or frame.crosses_cut(o)):
                space_objs[s] = o
        if is_elevation:
            space_objs = {}
        spaces = list(space_objs)
    # A room with a hand-made tag still bounds the wall tags, but gets no tag of ours.
    tag_spaces = [s for s in spaces if s.id() not in hand_tagged]
    skipped.update(s.id() for s in spaces if s.id() in hand_tagged)

    targets: list[Target] = []
    walls = [w for w in walls if linked.is_linked(w) or not options.without or wall_mark(w) not in options.without]
    half = {c: style_half_height(frame, styles.get(c), c) for c in CATEGORIES}

    room_points = {}
    for s in spaces:
        point, polygon = room_label_point(frame, tool.Ifc.get_object(s))
        room_points[s] = point
        if polygon is not None and not is_outdoor(s):  # a balcony is no room that a door or a wall belongs to
            if apartment_core.apartment_of(s) is not None:
                homes.add(len(rooms_polygons))
            rooms_polygons.append(polygon)

    def opening_spot(e, cat, step):
        if is_plan:
            lines = (
                2 if options.littera and options.fire and fire_literal(e) and littera_literal(e, options, report) else 1
            )
            return opening_spot_plan(frame, e, objs[e], half[cat], step, options.large, rooms_polygons, homes, lines)
        return above_spot(frame, objs[e], half[cat], step)

    if options.littera:
        for e in doors_windows:
            literal = littera_literal(e, options, report)
            if not literal:
                if linked.is_linked(e):
                    report.linked_without_mark += 1
                else:
                    report.no_littera.append(e)
                continue
            spot = opening_spot(e, LITTERA, 0)
            if spot:
                targets.append(Target(e, LITTERA, [literal], *spot))

    if options.walls:
        for w in walls:
            literal = littera_literal(w, options, report)
            if not literal:
                if linked.is_linked(w):
                    report.linked_without_mark += 1
                else:
                    report.walls_without_mark += 1
                continue
            if options.lines:
                targets.append(Target(w, WALL, [literal], (0.0, 0.0), 0.0, line=[(0.0, 0.0)]))  # placed by spots.py
                continue
            half_width = frame.paper(6.0)  # rectangle-tag is 12 mm wide
            spot = wall_spot_plan(frame, objs[w], w, half[WALL], half_width, rooms_polygons, 0)
            if spot:
                targets.append(Target(w, WALL, [literal], *spot))

    if options.fire and (is_plan or is_section):
        for e in doors_windows + (walls if options.fire_walls else []):
            literal = fire_literal(e)
            if not literal:
                continue
            if e.is_a("IfcWall"):
                # below the wall-type box when there is one, else in its place
                has_box = options.walls and any(t.product == e and t.category == WALL for t in targets)
                if has_box:
                    box = next(t for t in targets if t.product == e and t.category == WALL)
                    spot = shifted(frame, box, half[WALL] + frame.paper(GAP_MM) + half[FIRE])
                else:
                    spot = wall_spot_plan(frame, objs[e], e, half[FIRE], frame.paper(5.0), rooms_polygons, 0)
            else:
                has_littera = options.littera and any(t.product == e and t.category == LITTERA for t in targets)
                spot = opening_spot(e, FIRE, 1 if has_littera else 0)
            if spot:
                targets.append(Target(e, FIRE, [literal], *spot))

    if not options.shared:
        tag_spaces = [s for s in tag_spaces if is_outdoor(s) or apartment_core.apartment_of(s) is not None]
    if options.rooms and tag_spaces:
        missing = [s for s in tag_spaces if not room_area_quantity(s)]
        if missing and options.calculate_room_areas and not options.look_only:
            try:
                report.calculated_areas = calculate_room_areas(missing)
            except Exception as exc:  # quantity take-off failing must not stop the tagging
                report.notes.append(f"Room areas could not be calculated ({exc}).")
        for s in tag_spaces:
            area = room_area_quantity(s)
            if not area:
                report.rooms_without_area += 1
            literals = room_literals(s, area, options)
            if not literals or room_points.get(s) is None:
                continue
            x, y = room_points[s]
            # centre the block of lines on the label point (lines run downwards, 1 em apart)
            y += (len(literals) - 1) * half[ROOM]
            targets.append(Target(s, ROOM, literals, (x, y), 0.0))
    if options.apartments and is_plan:
        for s in apartment_rooms([s for s in spaces if room_points.get(s) is not None]):
            lines = ["{{fork.apartment}}", "{{fork.apartment_type}}", "{{fork.apartment_area}}"]
            targets.append(Target(s, APARTMENT, lines, room_points[s], 0.0))
    if options.fire and not (is_plan or is_section):
        report.notes.append("Fire classes are tagged in plans and sections only.")
    report.skipped_hand_tagged = len(skipped)
    report.short_wall_runs = short_runs
    return targets


def wall_mark(wall: ifcopenshell.entity_instance) -> str:
    if linked.is_linked(wall):
        return wall.mark
    element_type = ifcopenshell.util.element.get_type(wall)
    return (element_type.Tag or element_type.Name or "") if element_type is not None else ""


def apartment_rooms(spaces: list) -> list:
    """The room where an apartment's number is written: its hall, else its largest room."""
    from bonsai.bim.module.apartment import core

    homes: dict = {}
    for space in spaces:
        if (zone := core.apartment_of(space)) is not None:
            homes.setdefault(zone, []).append(space)

    def rank(space) -> tuple:
        name = room_area_quantity(space)
        area = ifcopenshell.util.element.get_pset(space, "Qto_SpaceBaseQuantities", name) if name else 0.0
        return core.room_function(space) in ("Hall", "Entré"), area or 0.0

    return [max(rooms, key=rank) for rooms in homes.values()]


def shifted(frame: Frame, target: Target, distance: float):
    """A spot `distance` further from the element than `target`, perpendicular to the text."""
    a = target.angle
    normal = Vector((-math.sin(a), math.cos(a)))
    # move away from the element: the side the target already sits on
    obj = linked.object_of(target.product)
    if isinstance(obj, (bpy.types.Object, linked.Shape)):
        centre = Vector((0.0, 0.0))
        corners = frame.corners(obj)
        centre = Vector((sum(c.x for c in corners) / 8, sum(c.y for c in corners) / 8))
        if (Vector(target.xy) - centre).dot(normal) < 0:
            normal = -normal
    p = Vector(target.xy) + normal * distance
    return (p.x, p.y), a


def measure_apartments(rooms: list) -> None:
    """Their living area, as the apartments are now."""
    from bonsai.bim.module.apartment import core
    from bonsai.bim.module.rooms import rooms_core

    ifc_file = tool.Ifc.get()
    zones = [core.apartment_of(r) for r in rooms]
    shapes = rooms_core.build_shapes(ifc_file, [r for z in zones for r in core.rooms_of(z)])
    core.measure_living_areas(ifc_file, zones, {k: rooms_core.footprint(v)[0] for k, v in shapes.items()})


def _is_cleared(frame: Frame, target: Target, annotation: ifcopenshell.entity_instance) -> bool:
    """Whether a tag has been moved because it stood on another, from where it would be put now too."""
    if target.category in (ROOM, APARTMENT):
        from . import spots

        return spots.points_into(frame, target, annotation)
    if target.category not in (LITTERA, FIRE):
        return False
    before = stored_placement(annotation, frame, CLEARED)
    return before is not None and not placements_differ(frame, before, frame.tag_matrix(target.xy, target.angle))


def look_of(annotation: ifcopenshell.entity_instance, look: str) -> str:
    """The look of its kind, with a line when this one has a line."""
    words = [w for w in look.split() if w != LINES]
    is_leader = ifcopenshell.util.element.get_predefined_type(annotation) == "TEXT_LEADER"
    return " ".join(words + [LINES] * is_leader)


def tags_in(group: ifcopenshell.entity_instance, scene: Optional[linked.Scene] = None) -> tuple[dict, list, set[int]]:
    """What a drawing already has: {(element, category): its tags}, tags whose element was deleted, and elements with a
    hand-made tag. With a scene also those of linked models; the ones whose link can't be seen now are kept apart in
    scene.waiting."""
    ours: dict[tuple[int, str], list] = {}
    lost, hand_tagged = [], set()
    for annotation in tool.Drawing.get_group_elements(group) or ():
        if not annotation.is_a("IfcAnnotation") or ifcopenshell.util.element.get_predefined_type(annotation) not in (
            "TEXT",
            "TEXT_LEADER",
        ):
            continue
        category = tag_category(annotation)
        if said := linked.said_by(annotation):
            if scene is None:
                continue
            if (source := scene.source_of(said)) is None:
                lost.append(annotation)
            elif source.why_not:
                scene.waiting.append((annotation, source))
            else:
                guid = f"{source.reference}:{said.get('Element')}"
                if category is None:
                    hand_tagged.add(guid)
                else:
                    scene.tagged.add(guid)
                    ours.setdefault((guid, category), []).append(annotation)
            continue
        product = tool.Drawing.get_assigned_product(annotation)
        if category is None:
            if product is not None:
                hand_tagged.add(product.id())
        elif product is None:
            lost.append(annotation)
        else:
            ours.setdefault((product.id(), category), []).append(annotation)
    return ours, lost, hand_tagged


def sign_of(target: Target) -> str:
    """Eight letters for an element and the kind of its tag."""
    about = target.product.sign if linked.is_linked(target.product) else target.product.GlobalId
    name = f"{about} {target.category}".encode()
    return base64.urlsafe_b64encode(hashlib.blake2b(name, digest_size=6).digest()).decode()


def is_behind(drawing: ifcopenshell.entity_instance, options: Options) -> bool:
    """Whether the model has changed so that tag_drawing would change the drawing's tags. Changes nothing."""
    camera, group = tool.Ifc.get_object(drawing), tool.Drawing.get_drawing_group(drawing)
    if camera is None or group is None:
        return False
    frame, options = Frame(camera, drawing), replace(options, look_only=True)
    scene = linked.Scene(frame)
    if scene.adopt(tool.Drawing.get_group_elements(group), only_look=True):
        return True
    ours, lost, hand_tagged = tags_in(group, scene)
    if lost or any(len(annotations) > 1 for annotations in ours.values()):
        return True
    wanted = _wanted(options)
    styles = {c: get_style_type(c, False, options.look(c)) for c in CATEGORIES}
    targets = collect_targets(frame, drawing, options, Report(), styles, hand_tagged, _walls_of(ours), scene)
    if {k for k in ours if _is_kept_up(k, wanted, options)} - {(t.product.id(), t.category) for t in targets}:
        return True
    known = options.known or frozenset()
    for target in targets:
        found = ours.get((target.product.id(), target.category))
        if found is None:
            if sign_of(target) not in known:
                return True
            continue
        tag = found[0]
        if linked.is_linked(target.product):
            _keep_words(target, tag)
            if not linked.is_current(tag, target.product):
                return True
        if current_literals(tag) != target.literals:
            return True
        if spots.is_free(target, options):
            if not spots.stands(frame, target, tag):
                return True
        elif not _is_cleared(frame, target, tag) and not is_hand_moved(frame, tool.Ifc.get_object(tag), tag):
            if placements_differ(
                frame, tool.Ifc.get_object(tag).matrix_world, frame.tag_matrix(target.xy, target.angle)
            ):
                return True
    return False


def _is_kept_up(key: tuple, wanted: dict, options: Options) -> bool:
    """Whether tags of this kind are wanted in the drawing. key: as in tags_in"""
    return wanted[key[1]] and (options.linked or not isinstance(key[0], str))


def _keep_words(target: Target, annotation: ifcopenshell.entity_instance) -> None:
    """What somebody has written by hand on the tag of a linked element stays: one type there can be two of ours."""
    if linked.is_by_hand(literals := current_literals(annotation)):
        target.literals = literals


def _walls_of(ours: dict) -> set[int]:
    return {element for element, category in ours if category == WALL}


def _wanted(options: Options) -> dict[str, bool]:
    return {
        LITTERA: options.littera, ROOM: options.rooms, WALL: options.walls, FIRE: options.fire,
        APARTMENT: options.apartments,
    }  # fmt: skip


def tag_drawing(drawing: ifcopenshell.entity_instance, options: Options) -> Report:
    report = Report()
    camera = tool.Ifc.get_object(drawing)
    frame = Frame(camera, drawing)
    group = tool.Drawing.get_drawing_group(drawing)
    if group is None:
        report.notes.append("This drawing has no annotation group; nothing was tagged.")
        return report

    wanted = _wanted(options)
    styles = {c: get_style_type(c, wanted[c], options.look(c)) for c in CATEGORIES}

    def style_of(target: Target):
        look = options.look(target.category, target.product)
        return get_style_type(target.category, True, look) if look == SMALL else styles[target.category]

    scene = linked.Scene(frame)
    scene.adopt(tool.Drawing.get_group_elements(group))
    ours, lost, hand_tagged = tags_in(group, scene)
    for annotation in lost:  # its element was deleted
        remove_tag(annotation)
        report.removed += 1

    targets = collect_targets(frame, drawing, options, report, styles, hand_tagged, _walls_of(ours), scene)
    report.unseen = bool(report.linked_hidden) or len(scene.seen) < len(scene.sources)
    report.signs = frozenset(sign_of(t) for t in targets)
    if options.known:
        targets = [t for t in targets if (t.product.id(), t.category) in ours or sign_of(t) not in options.known]
    by_key = {(t.product.id(), t.category): t for t in targets}
    for target in targets:
        if linked.is_linked(target.product):
            for annotation in ours.get((target.product.id(), target.category), ()):
                _keep_words(target, annotation)
                if linked.write_said(annotation, target.product):
                    refresh_text_display(tool.Ifc.get_object(annotation))
        if options.look(target.category, target.product) == SMALL:
            target.size = TEXT_HEIGHT_MM["small"]
    if options.apartments:
        measure_apartments([t.product for t in targets if t.category == APARTMENT])
    remade: set = set()
    settled = spots.settle(frame, drawing, [t for t in targets if spots.is_free(t, options)], ours, options)

    for key, annotations in ours.items():
        target = by_key.get(key)
        if target is None:
            # A category switched off this run is left alone; one that no longer applies goes.
            is_kept_up = _is_kept_up(key, wanted, options)
            if is_kept_up or options.take_away:
                for annotation in annotations:
                    remove_tag(annotation)
                    if is_kept_up:
                        report.removed += 1
                    else:
                        report.taken_away += 1
            continue
        if _is_cleared(frame, target, annotations[0]):  # it stood on another text and has got a better place
            obj = tool.Ifc.get_object(annotations[0])
            if current_literals(annotations[0]) != target.literals:
                set_tag_literals(obj, target.literals, current_alignment(annotations[0]))
                refresh_text_display(obj)
                report.updated_text += 1
            for annotation in annotations[1:]:
                remove_tag(annotation)
                report.removed += 1
            style = get_style_type(key[1], True, look_of(annotations[0], options.look(key[1], target.product)))
            if ifcopenshell.util.element.get_type(annotations[0]) != style:
                tool.Ifc.run("type.assign_type", related_objects=[annotations[0]], relating_type=style)
                refresh_text_display(obj)
            del by_key[key]
            continue
        if target.line and annotations[0].ObjectType != "TEXT_LEADER" or not target.line and annotations[0].ObjectType == "TEXT_LEADER":  # fmt: skip
            for annotation in annotations:  # from a box to a line, or back
                remove_tag(annotation)
            continue
        if target.line and key not in settled and not is_hand_moved(frame, tool.Ifc.get_object(annotations[0]), annotations[0]):  # fmt: skip
            for annotation in annotations:  # what it points at has moved, and its line is part of its shape: made anew
                remove_tag(annotation)
            remade.add(key)
            continue
        keep, extra = annotations[0], annotations[1:]
        for annotation in extra:  # never two tags of one kind for one element
            remove_tag(annotation)
            report.removed += 1
        obj = tool.Ifc.get_object(keep)
        if not isinstance(obj, bpy.types.Object):
            continue
        if ifcopenshell.util.element.get_type(keep) != (style := style_of(target)):
            tool.Ifc.run("type.assign_type", related_objects=[keep], relating_type=style)
            refresh_text_display(obj)
        if key in settled:  # it stands where there was room for it
            del by_key[key]
            if current_literals(keep) != target.literals:
                set_tag_literals(obj, target.literals, target.align)
                refresh_text_display(obj)
                report.updated_text += 1
            continue
        if current_literals(keep) != target.literals:
            set_tag_literals(obj, target.literals, target.align)
            refresh_text_display(obj)
            report.updated_text += 1
        if is_hand_moved(frame, obj, keep):
            report.kept_hand_moved += 1
        else:
            stored = stored_placement(keep, frame)
            wanted_matrix = frame.tag_matrix(target.xy, target.angle)
            # fork review: also re-place a tag that only sits at an old depth (camera cut height changed)
            if stored is not None and (
                placements_differ(frame, stored, wanted_matrix)
                or abs((stored.translation - wanted_matrix.translation).length) > MOVED_TOLERANCE
            ):
                obj.matrix_world = wanted_matrix
                bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
                write_placement(keep, obj.matrix_world)
                report.moved += 1
        del by_key[key]

    context = tool.Drawing.get_annotation_context(frame.target_view, "TEXT")
    if not context:
        context = tool.Drawing.create_annotation_context(frame.target_view, "TEXT")

    new_elements, of_style = [], {}
    for target in by_key.values():
        new_elements.append(create_tag(frame, drawing, context, None, target))
        of_style.setdefault(style_of(target), []).append(new_elements[-1])
        if (target.product.id(), target.category) in remade:
            report.moved += 1
        else:
            report.created[target.category] += 1
    for style, those in of_style.items():  # all at once: one by one each takes longer than the one before
        tool.Ifc.run("type.assign_type", related_objects=those, relating_type=style)
    if new_elements:
        tool.Ifc.run("group.assign_group", group=group, products=new_elements)
    show_in_drawing(
        camera, [e for e in tool.Drawing.get_group_elements(group) if e.is_a("IfcAnnotation") and tag_category(e)]
    )
    waiting = {source: None for _tag, source in scene.waiting}
    report.notes += [f"{source.name} {source.why_not}, its marks were left as they are." for source in waiting]
    if options.linked and (options.walls or options.littera):
        unread = [s.name for s in scene.sources if s.why_not and s.handle is None and s not in waiting]
        report.notes += [f"{name} is not loaded, so nothing in it was marked." for name in dict.fromkeys(unread)]
    if options.rooms and (names := linked.with_rooms(scene)):
        report.notes.append(f"Rooms in linked models ({', '.join(names)}) were not tagged.")
    return report
