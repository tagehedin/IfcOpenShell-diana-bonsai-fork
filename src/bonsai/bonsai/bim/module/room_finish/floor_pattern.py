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

"""Floor patterns in plans (fork, 2026-12-23): the joints of tiles and decking boards, as thin grey lines.

A module size is stored on the floor's type (or on the floor itself when it has no type): AS_Golvmönster Bredd,
Längd (mm, 0 = boards without cross joints) and Tvärs (boards across the floor's longest side). The lines are worked
out from the floor's shape each time a plan is created, and left out under everything that stands on the floor. Nothing
is modelled: the 3D model stays light. The tile layout starts in a corner of the floor; it is a picture of the material,
not a setting-out plan."""

from __future__ import annotations

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
import numpy as np
from lxml import etree

import bonsai.tool as tool

SVG_NS = "http://www.w3.org/2000/svg"
PSET = "AS_Golvmönster"
STROKE, COLOUR = 0.13, "#808080"  # ACI 8 in the office CTB, like furniture
SMALLEST = 0.7  # mm on paper: closer lines only make a grey area, so the pattern is left out
FLOOR_CLASSES = ("IfcSlab", "IfcCovering")
NOT_STANDING = (
    "IfcSpace",
    "IfcOpeningElement",
    "IfcAnnotation",
    "IfcGrid",
    "IfcSpatialStructureElement",
    "IfcDoor",
    "IfcWindow",
)


def carrier(element):
    """Where the pattern is stored: the type, so that all floors of the same material follow."""
    return ifcopenshell.util.element.get_type(element) or element


def get(element) -> tuple[float, float, bool] | None:
    """(width, length, across) in mm, or None."""
    values = ifcopenshell.util.element.get_pset(element, PSET)  # the type's values are included
    if not values or not values.get("Bredd"):
        return None
    return float(values["Bredd"]), float(values.get("Längd") or 0), bool(values.get("Tvärs"))


def set_pattern(element, width: float, length: float, across: bool) -> None:
    file, owner = element.file, carrier(element)
    pset = ifcopenshell.util.element.get_pset(owner, PSET, should_inherit=False)
    if width <= 0:
        if pset:
            ifcopenshell.api.pset.remove_pset(file, product=owner, pset=file.by_id(pset["id"]))
        return
    pset = file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(file, product=owner, name=PSET)
    values = {"Bredd": float(width), "Längd": float(length), "Tvärs": bool(across)}
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties=values)


def joints(floor, visible, width: float, length: float, across: bool) -> list[np.ndarray]:
    """Joint lines (metres, plan) of a floor polygon, cut to its visible part."""
    import shapely

    c = np.array(floor.minimum_rotated_rectangle.exterior.coords)[:4]
    a, b = c[1] - c[0], c[3] - c[0]
    if np.linalg.norm(a) < np.linalg.norm(b):
        a, b = b, a
    if across:
        a, b = b, a
    la, lb = np.linalg.norm(a), np.linalg.norm(b)
    ua, ub = a / la, b / lb
    lines = [(c[0] + ub * d, c[0] + ub * d + a) for d in np.arange(width, lb - 1e-6, width)]
    if length > 0:
        lines += [(c[0] + ua * d, c[0] + ua * d + b) for d in np.arange(length, la - 1e-6, length)]
    if not lines or visible.is_empty:
        return []
    shapely.prepare(visible)
    parts = shapely.get_parts(shapely.intersection(shapely.linestrings(np.array(lines)), visible))
    return [np.array(p.coords) for p in parts if p.geom_type == "LineString" and p.length > 0.005]


def _standing(obj):
    """Plan area an object takes: its faces, or the outline of a plan symbol without faces."""
    import shapely

    from bonsai.bim.module.cad2 import void_symbols

    from .operator import _world_mesh

    if len(obj.data.polygons):
        shape = _world_mesh(obj)
        return void_symbols.footprint(shape) if shape else shapely.Polygon()
    m = np.array(obj.matrix_world)
    co = np.array([v.co[:] for v in obj.data.vertices]).reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
    return shapely.MultiPoint(co[:, :2]).convex_hull if len(co) > 2 else shapely.Polygon()


def write(drawing_operator, root, group, to_paper, svg_scale: float) -> int:
    """Add the joints of every floor with a pattern to the plan's SVG. Returns the number of floors."""
    import shapely

    from bonsai.bim.module.cad2 import void_symbols

    from .operator import _world_mesh

    m = np.array(drawing_operator.camera.matrix_world)
    if m[2, 2] < 0.99:
        return 0
    ifc_file = tool.Ifc.get()
    floors = [e for c in FLOOR_CLASSES for e in ifc_file.by_type(c) if get(e)]
    if not floors:
        return 0
    cut_z = float(m[2, 3])
    lowest = cut_z - drawing_operator.camera.data.clip_end
    raw_w, raw_h = drawing_operator.get_camera_dimensions()
    corners = np.array([(-1, -1), (1, -1), (1, 1), (-1, 1)]) * (raw_w / 2, raw_h / 2)
    frame = shapely.Polygon(corners @ m[:2, :2].T + m[:2, 3])

    boxes = []
    for element in ifc_file.by_type("IfcProduct"):
        obj = tool.Ifc.get_object(element)
        if obj is None or obj.type != "MESH" or any(element.is_a(c) for c in NOT_STANDING):
            continue
        w = np.array(obj.matrix_world)
        c = np.array([tuple(p) for p in obj.bound_box]) @ w[:3, :3].T + w[:3, 3]
        boxes.append((element, obj, c.min(0), c.max(0)))

    g = etree.Element(f"{{{SVG_NS}}}g")
    g.set("class", "annotation PredefinedType-FLOORPATTERN")
    cache, n = {}, 0
    for element, obj, lo, hi in [b for b in boxes if b[0] in floors]:
        width, length, across = get(element)
        if min(v for v in (width, length) if v) * svg_scale / 1000 < SMALLEST:
            continue
        if not lowest < hi[2] < cut_z or (shape := _world_mesh(obj)) is None:
            continue
        floor = void_symbols.footprint(shape, hi[2] - 0.02, hi[2] + 0.01)
        visible = floor.intersection(frame)
        cover = []
        for other, o, a, b in boxes:
            if other == element or b[2] < hi[2] + 0.005 or a[2] > cut_z:
                continue
            if a[0] > hi[0] or b[0] < lo[0] or a[1] > hi[1] or b[1] < lo[1]:
                continue
            if other not in cache:
                cache[other] = _standing(o)
            cover.append(cache[other])
        visible = visible.difference(shapely.union_all(cover, grid_size=1e-4)) if cover else visible
        lines = [
            line
            for part in getattr(floor, "geoms", [floor])
            if part.geom_type == "Polygon"
            for line in joints(part, visible.intersection(part), width / 1000, length / 1000, across)
        ]
        if not lines:
            continue
        paper = [to_paper(np.column_stack((line, np.full(len(line), cut_z)))) for line in lines]
        path = etree.SubElement(g, f"{{{SVG_NS}}}path")
        path.set("d", " ".join("M" + " L".join(f"{x:.3f},{y:.3f}" for x, y in p) for p in paper))
        path.set("style", f"fill: none; stroke: {COLOUR}; stroke-width: {STROKE}; stroke-dasharray: none")
        n += 1
    if n:
        root.append(g)
    return n


def _floors(context) -> list:
    """The selected floors; a selected room stands for its floor finish."""
    from .operator import coverings_of

    out = []
    for element in filter(None, map(tool.Ifc.get_entity, context.selected_objects)):
        if element.is_a("IfcSpace"):
            out += coverings_of(element, "FLOORING")
        elif any(element.is_a(c) for c in FLOOR_CLASSES):
            out.append(element)
    return out


class SetFloorPattern(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_floor_pattern"
    bl_label = "Floor Pattern in Plans"
    bl_description = (
        "Show the joints of the selected floors (slabs, or the floor finish of rooms) in plan drawings: tiles, or decking boards. "
        "All floors of the same type follow. The 3D model does not change"
    )
    bl_options = {"REGISTER", "UNDO"}

    kind: bpy.props.EnumProperty(
        name="Pattern",
        items=[("TILES", "Tiles", ""), ("BOARDS", "Boards", ""), ("NONE", "None", "Take the pattern away")],
    )
    width_mm: bpy.props.FloatProperty(name="Width (mm)", default=100, min=10, max=5000, precision=0)
    length_mm: bpy.props.FloatProperty(name="Length (mm)", default=100, min=10, max=5000, precision=0)
    across: bpy.props.BoolProperty(
        name="Across the Floor", description="Run the boards across the longest side instead of along it"
    )

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not _floors(context):
            cls.poll_message_set("Select one or more slabs, or rooms with a floor finish, first")
            return False
        return True

    def invoke(self, context, event):
        if now := get(_floors(context)[0]):
            self.width_mm, self.across, self.kind = now[0], now[2], "TILES" if now[1] else "BOARDS"
            self.length_mm = now[1] or self.length_mm
        return context.window_manager.invoke_props_dialog(self, width=300)

    def draw(self, context):
        self.layout.prop(self, "kind", expand=True)
        if self.kind == "NONE":
            return
        self.layout.prop(self, "width_mm")
        self.layout.prop(self, "length_mm" if self.kind == "TILES" else "across")

    def _execute(self, context):
        floors = _floors(context)
        width = 0 if self.kind == "NONE" else self.width_mm
        owners = {carrier(e): e for e in floors}
        for element in owners.values():
            set_pattern(element, width, self.length_mm if self.kind == "TILES" else 0, self.across)
        self.report(
            {"INFO"}, f"Pattern {'removed from' if not width else 'set on'} {len(floors)} floors: see it in plans"
        )
