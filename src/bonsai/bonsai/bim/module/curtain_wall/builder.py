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
"""Curtain wall / glasparti: from the grid (logic.py) to IFC and Blender (fork, 2026-12-22).

One IfcCurtainWall (no body of its own, as IFC asks of an assembly) made of real parts: IfcMember (posts, rails),
IfcPlate (glass, solid panels), IfcDoor and IfcWindow. The settings, the line and the special panels are kept in the
wall's pset AS_Glasparti (JSON, millimetres, in the wall's own frame, so the wall can be moved and turned freely).
Every part carries its key in the grid (pset AS_GlaspartiDel): on an edit the parts that remain keep their GlobalId,
psets and names, and only parts whose shape changed get new geometry. Parts without a key (added by hand) are left
alone."""

from __future__ import annotations

import json
import math

import bpy
import ifcopenshell.api.aggregate
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.style
import ifcopenshell.util.element
import ifcopenshell.util.representation
import ifcopenshell.util.unit
from ifcopenshell.util.shape_builder import ShapeBuilder
from mathutils import Matrix

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.curtain_wall import logic
from bonsai.bim.module.material.material_styles import link_style

PSET = "AS_Glasparti"
PART_PSET = "AS_GlaspartiDel"

CLASSES = {
    "POST": ("IfcMember", "MULLION", "Post"),
    "RAIL": ("IfcMember", "MULLION", "Regel"),
    "GLASS": ("IfcPlate", "CURTAIN_PANEL", "Glas"),
    "BLOCKS": ("IfcPlate", "CURTAIN_PANEL", "Glasblock"),
    "GRATING": ("IfcPlate", "CURTAIN_PANEL", "Gallerdurk"),
    "SOLID": ("IfcPlate", "CURTAIN_PANEL", "Fyllning"),
    "WINDOW": ("IfcWindow", "WINDOW", "Fönster"),
    "DOOR": ("IfcDoor", "DOOR", "Dörr"),
    "SOLID_DOOR": ("IfcDoor", "DOOR", "Tät dörr"),
    "DOUBLE_DOOR": ("IfcDoor", "DOOR", "Pardörr"),
}
PLATES = ("GLASS", "SOLID", "BLOCKS", "GRATING")
# settings that change a panel of this kind without changing its outline
OWN_SETTINGS = {"BLOCKS": ("block_size", "block_joint"), "GRATING": ("grating_mesh", "grating_bar", "glass_thickness")}
# name: (colour, transparency); the names are the project's (Swedish), an existing material of that name is used
MATERIALS = {
    "Aluminium": ((0.42, 0.44, 0.46), 0.0),
    "Glas": ((0.55, 0.75, 0.80), 0.65),
    "Fyllning": ((0.70, 0.70, 0.68), 0.0),
    "Glasblock": ((0.62, 0.78, 0.76), 0.45),
    "Galvaniserat stål": ((0.55, 0.57, 0.58), 0.0),
    "Fog": ((0.72, 0.73, 0.72), 0.0),
    "Vit lucka": ((0.88, 0.87, 0.84), 0.0),  # cabinets (bim/module/cabinets)
    "Rostfritt stål": ((0.60, 0.60, 0.60), 0.0),
    "Svart glas": ((0.03, 0.03, 0.04), 0.0),
    "Grå textil": ((0.42, 0.42, 0.42), 0.0),  # furniture (bim/module/furniture)
    "Vit textil": ((0.85, 0.84, 0.80), 0.0),
    "Röd matta": ((0.45, 0.10, 0.09), 0.0),
    "Ek": ((0.60, 0.43, 0.26), 0.0),
    "Björk": ((0.78, 0.65, 0.46), 0.0),
    "Svart stål": ((0.06, 0.06, 0.06), 0.0),
    "Vitt porslin": ((0.90, 0.90, 0.89), 0.0),
    "Bladverk": ((0.20, 0.35, 0.14), 0.0),
    "Bark": ((0.28, 0.20, 0.14), 0.0),
}
OTHER_MATERIAL = ((0.55, 0.55, 0.54), 0.0)  # a frame material the project doesn't have yet
FRAME = "Aluminium"  # stands for the wall's own frame material (setting frame_material)
LEAF = "<leaf>"  # frames and leaves of doors and windows: the wall's frame material, unless that is mortar
MORTAR = "Fog"
MATERIALS_OF = {
    "GLASS": ("Glas",),
    "SOLID": ("Fyllning",),
    "BLOCKS": ("Glasblock", "Fog"),
    "GRATING": ("Galvaniserat stål",),
    "WINDOW": (LEAF, "Glas"),
    "DOOR": (LEAF, "Glas"),
    "SOLID_DOOR": (LEAF,),
    "DOUBLE_DOOR": (LEAF, "Glas"),
}
COMMON_PSET = {
    "IfcMember": "Pset_MemberCommon",
    "IfcPlate": "Pset_PlateCommon",
    "IfcDoor": "Pset_DoorCommon",
    "IfcWindow": "Pset_WindowCommon",
}

# Door and window sections (mm)
LINING = 40.0  # karm
LEAF_FRAME = 80.0  # the leaf's stiles and top rail
LEAF_BOTTOM = 150.0
SASH = 50.0
LEAF_DEPTH = 50.0
LEAF_GLASS = 24.0
FLOOR_GAP = 5.0


# ---------------------------------------------------------------- finding and reading


def data_of(wall) -> dict | None:
    """The stored settings, path and cells of a curtain wall made by this tool, else None."""
    text = ifcopenshell.util.element.get_pset(wall, PSET, "Data")
    if not text:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("path") else None


def wall_of(element):
    """The curtain wall (made by this tool) this element is, or is part of."""
    if element is None:
        return None
    if not element.is_a("IfcCurtainWall"):
        element = ifcopenshell.util.element.get_aggregate(element) if element.is_a("IfcElement") else None
        if element is None or not element.is_a("IfcCurtainWall"):
            return None
    return element if ifcopenshell.util.element.get_pset(element, PSET, "Data") else None


def key_of(element) -> str | None:
    return ifcopenshell.util.element.get_pset(element, PART_PSET, "Nyckel")


def parts_of(wall) -> dict:
    """key -> element. When a part was copied by hand (same key twice) the older one is the grid's."""
    out = {}
    for part in sorted(ifcopenshell.util.element.get_parts(wall), key=lambda e: e.id()):
        if key := key_of(part):
            out.setdefault(key, part)
    return out


def layout_of(data: dict) -> logic.Layout:
    return logic.Layout(data["settings"], data["path"], bool(data.get("closed")), data.get("cells") or [])


# ---------------------------------------------------------------- materials


def _style_of(material):
    for definition in material.HasRepresentation or ():
        for representation in definition.Representations:
            for item in representation.Items:
                for style in item.Styles:
                    if style.is_a("IfcSurfaceStyle"):
                        return style
                    if style.is_a("IfcPresentationStyleAssignment"):  # IFC2X3
                        for inner in style.Styles:
                            if inner.is_a("IfcSurfaceStyle"):
                                return inner
    return None


class Materials:
    def __init__(self, ifc_file, body):
        self.file, self.body, self.cache = ifc_file, body, {}

    def get(self, name: str):
        """(material, surface style)"""
        if name not in self.cache:
            material = next((m for m in self.file.by_type("IfcMaterial") if m.Name == name), None)
            if material is None:
                material = ifcopenshell.api.material.add_material(self.file, name=name)
            style = _style_of(material)
            if style is None:
                style = self._add_style(material, name)
            link_style(style)
            self.cache[name] = material, style
        return self.cache[name]

    def _add_style(self, material, name):
        (r, g, b), transparency = MATERIALS.get(name, OTHER_MATERIAL)
        style = ifcopenshell.api.style.add_style(self.file, name=name)
        ifc2x3 = self.file.schema == "IFC2X3"  # shading has no transparency there
        attributes = {"SurfaceColour": {"Name": None, "Red": r, "Green": g, "Blue": b}, "Transparency": transparency}
        if ifc2x3:
            attributes["ReflectanceMethod"] = "NOTDEFINED"
        ifcopenshell.api.style.add_surface_style(
            self.file,
            style=style,
            ifc_class="IfcSurfaceStyleRendering" if ifc2x3 else "IfcSurfaceStyleShading",
            attributes=attributes,
        )
        ifcopenshell.api.style.assign_material_style(self.file, material=material, style=style, context=self.body)
        return style


# ---------------------------------------------------------------- shapes


class Shapes:
    """Representations of the parts, in the part's own frame. Lengths come in as mm."""

    def __init__(self, ifc_file, materials, body, settings=None):
        self.file, self.materials, self.body = ifc_file, materials, body
        self.settings = dict(logic.DEFAULTS, **(settings or {}))
        self.mm = 0.001 / ifcopenshell.util.unit.calculate_unit_scale(ifc_file)  # project units per mm
        self.builder = ShapeBuilder(ifc_file)
        self.plan = ifcopenshell.util.representation.get_context(ifc_file, "Plan", "Body", "PLAN_VIEW")

    def material_name(self, name):
        if name not in (FRAME, LEAF):
            return name
        frame = self.settings["frame_material"].strip() or FRAME
        # a glass block wall has mortar joints as its frame; nobody builds a window frame of that
        return FRAME if name == LEAF and frame == MORTAR else frame

    def _curve(self, points):
        return self.builder.polyline([(x * self.mm, y * self.mm) for x, y in points], closed=True)

    def prism(self, outline, height):
        """An outline seen from above, extruded up."""
        return self.builder.extrude(self.builder.profile(self._curve(outline)), magnitude=height * self.mm)

    def front(self, outer, y0, y1, hole=None):
        """A shape seen from the front (x0, z0, x1, z1), optionally with a hole, from depth y0 to y1."""

        def box(b):
            return [(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])]

        profile = self.builder.profile(self._curve(box(outer)), inner_curves=[self._curve(box(hole))] if hole else [])
        kwargs = self.builder.extrude_kwargs("Y")
        return self.builder.extrude(profile, (y1 - y0) * self.mm, position=(0.0, y0 * self.mm, 0.0), **kwargs)

    def _represent(self, items):
        """Items as (item, material name)"""
        for item, name in items:
            style = self.materials.get(self.material_name(name))[1]
            ifcopenshell.api.style.assign_item_style(self.file, item=item, style=style)
        return self.builder.get_representation(self.body, [item for item, _ in items])

    def simple(self, outlines, height, material):
        return self._represent([(self.prism(o, height), material) for o in outlines])

    def blocks(self, w, h, d):
        """Glass blocks in one plate: the joints as one grid with holes, and a glass body in every hole."""

        def box(b):
            return self._curve([(b[0], b[1]), (b[2], b[1]), (b[2], b[3]), (b[0], b[3])])

        joint = self.settings["block_joint"]
        grid = logic.block_grid(w, h, self.settings["block_size"], joint)
        kwargs = self.builder.extrude_kwargs("Y")
        items = []
        if len(grid) > 1:
            # the joints are drawn 5 mm behind the glass on both sides, as strips that never overlap
            xs, zs = sorted({b[0] for b in grid}), sorted({b[1] for b in grid})
            bw, bh = grid[0][2] - grid[0][0], grid[0][3] - grid[0][1]
            y0, y1 = min(5.0, d / 4), d - min(5.0, d / 4)
            items += [(self.front((0, z + bh, w, z + bh + joint), y0, y1), "Fog") for z in zs[:-1]]
            items += [(self.front((x + bw, z, x + bw + joint, z + bh), y0, y1), "Fog") for x in xs[:-1] for z in zs]
        for b in grid:
            profile = self.builder.profile(box(b))
            items.append((self.builder.extrude(profile, d * self.mm, **kwargs), "Glasblock"))
        return self._represent(items)

    def grating(self, w, h, d):
        """Upright bars in the back half of the panel, level ones in the front half: they touch and never overlap."""
        t = min(self.settings["glass_thickness"], d)
        y0, bar = (d - t) / 2, self.settings["grating_bar"]
        xs, zs = logic.grating_bars(w, h, self.settings["grating_mesh"], bar)
        items = [self.front((x, 0, x + bar, h), y0, y0 + t / 2) for x in xs]
        items += [self.front((0, z, w, z + bar), y0 + t / 2, y0 + t) for z in zs]
        return self._represent([(item, "Galvaniserat stål") for item in items])

    def _leaf(self, x0, z0, x1, z1, y0, y1, frame, bottom):
        bottom = min(bottom, (z1 - z0) / 4)
        frame = min(frame, (x1 - x0) / 4)
        hole = (x0 + frame, z0 + bottom, x1 - frame, z1 - frame)
        mid, half = (y0 + y1) / 2, min(LEAF_GLASS, y1 - y0) / 2
        return [
            (self.front((x0, z0, x1, z1), y0, y1, hole), LEAF),
            (self.front(hole, mid - half, mid + half), "Glas"),
        ]

    def door(self, w, h, d, double, solid=False):
        lining = min(LINING, w / 6)
        leaf = min(LEAF_DEPTH, d)
        items = [
            (self.front((0, 0, lining, h), 0, d), LEAF),
            (self.front((w - lining, 0, w, h), 0, d), LEAF),
            (self.front((lining, h - lining, w - lining, h), 0, d), LEAF),
        ]
        edges = [lining, w / 2, w - lining] if double else [lining, w - lining]
        for x0, x1 in zip(edges, edges[1:]):  # the leaf sits flush with the side it opens to (+Y)
            if solid:
                items.append((self.front((x0, FLOOR_GAP, x1, h - lining), d - leaf, d), LEAF))
                continue
            items += self._leaf(x0, FLOOR_GAP, x1, h - lining, d - leaf, d, LEAF_FRAME, LEAF_BOTTOM)
        return self._represent(items)

    def door_plan(self, w, h, d, operation):
        """The door in plan with its swing, drawn by the same function as Bonsai's own doors."""
        if self.plan is None:
            return None
        lining, leaf, mm = min(LINING, w / 6), min(LEAF_DEPTH, d), self.mm
        return ifcopenshell.api.geometry.add_door_representation(
            self.file,
            context=self.plan,
            operation_type=operation,
            overall_width=w * mm,
            overall_height=h * mm,
            lining_properties={
                "LiningDepth": d * mm,
                "LiningThickness": lining * mm,
                "LiningOffset": 0.0,
                "LiningToPanelOffsetX": lining * mm,
                "LiningToPanelOffsetY": (d - leaf) * mm,
                "TransomThickness": 0.0,
                "TransomOffset": 0.0,
                "CasingThickness": 0.0,
                "CasingDepth": 0.0,
                "ThresholdThickness": 0.0,
                "ThresholdDepth": 0.0,
                "ThresholdOffset": 0.0,
            },
            panel_properties={
                "PanelDepth": leaf * mm,
                "PanelWidth": 1.0,
                "FrameDepth": leaf * mm,
                "FrameThickness": lining * mm,
            },
        )

    def window(self, w, h, d):
        lining = min(LINING, w / 6, h / 6)
        sash = min(LEAF_DEPTH, d)
        items = [(self.front((0, 0, w, h), 0, d, (lining, lining, w - lining, h - lining)), LEAF)]
        frame = min(SASH, (h - 2 * lining) / 4)
        items += self._leaf(lining, lining, w - lining, h - lining, d - sash, d, frame, frame)
        return self._represent(items)


# ---------------------------------------------------------------- parts


def operation_type(part: logic.Part) -> str:
    if part.kind == "DOUBLE_DOOR":
        return "DOUBLE_DOOR_SINGLE_SWING"
    # Swedish H is IFC's LEFT (see rooms/door_core.py)
    return "SINGLE_SWING_LEFT" if (part.cell or {}).get("hand", "H") == "H" else "SINGLE_SWING_RIGHT"


def _frame(layout, part) -> Matrix:
    """The part's own frame inside the wall, in metres: along its segment, at its lower corner. A door or window that
    opens to the right of the line is turned half a turn, so its +Y is the side it opens to."""
    dx, dy = layout.dirs[part.seg]
    x, y = part.outlines[0][0]
    if part.kind in (*logic.DOORS, "WINDOW") and part.cell.get("side", "RIGHT") == "RIGHT":
        x, y = part.outlines[0][2]
        dx, dy = -dx, -dy
    angle = math.atan2(dy, dx)
    return Matrix.Translation((x / 1000, y / 1000, part.z0 / 1000)) @ Matrix.Rotation(angle, 4, "Z")


def _local(outline, frame):
    inverse = frame.inverted()
    pts = [inverse @ Matrix.Translation((x / 1000, y / 1000, 0.0)).translation for x, y in outline]
    return [(p.x * 1000, p.y * 1000) for p in pts]


def _representations(shapes, layout, part, frame):
    """(body, plan or None)"""
    height, w, d = part.z1 - part.z0, part.s1 - part.s0, layout.d
    if part.kind in logic.DOORS:
        double = part.kind == "DOUBLE_DOOR"
        solid = part.kind == "SOLID_DOOR"
        return shapes.door(w, height, d, double, solid), shapes.door_plan(w, height, d, operation_type(part))
    if part.kind == "WINDOW":
        return shapes.window(w, height, d), None
    if part.kind == "BLOCKS":
        return shapes.blocks(w, height, d), None
    if part.kind == "GRATING":
        return shapes.grating(w, height, d), None
    outlines = [_local(o, frame) for o in part.outlines]
    return shapes.simple(outlines, height, MATERIALS_OF.get(part.kind, (FRAME,))[0]), None


def _set_pset(ifc_file, element, name, properties, qto=False):
    found = ifcopenshell.util.element.get_pset(element, name)
    if qto:
        pset = ifc_file.by_id(found["id"]) if found else ifcopenshell.api.pset.add_qto(ifc_file, element, name)
        ifcopenshell.api.pset.edit_qto(ifc_file, qto=pset, properties=properties)
    else:
        pset = ifc_file.by_id(found["id"]) if found else ifcopenshell.api.pset.add_pset(ifc_file, element, name)
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=properties)


def _describe(ifc_file, shapes, layout, part, element, new: bool):
    """Attributes, sizes and quantities that follow the grid."""
    mm = shapes.mm
    area = ifcopenshell.util.unit.calculate_unit_scale(ifc_file, "AREAUNIT")
    w, h = part.s1 - part.s0, part.z1 - part.z0
    if part.kind in (*logic.DOORS, "WINDOW"):
        element.OverallWidth, element.OverallHeight = w * mm, h * mm
        if part.kind in logic.DOORS and hasattr(element, "OperationType"):
            element.OperationType = operation_type(part)
        if part.kind == "WINDOW" and hasattr(element, "PartitioningType"):
            element.PartitioningType = "SINGLE_PANEL"
        qto = "Qto_DoorBaseQuantities" if part.kind in logic.DOORS else "Qto_WindowBaseQuantities"
        _set_pset(
            ifc_file, element, qto, {"Width": w * mm, "Height": h * mm, "Area": round(w * h / 1e6 / area, 4)}, qto=True
        )
    elif part.kind in PLATES:
        depth = layout.d if part.kind == "BLOCKS" else layout.settings["glass_thickness"]
        net = w * h
        if part.kind == "GRATING":  # the bars only, as seen from the front
            bar = layout.settings["grating_bar"]
            xs, zs = logic.grating_bars(w, h, layout.settings["grating_mesh"], bar)
            net -= (w - len(xs) * bar) * (h - len(zs) * bar)
        values = {
            "Width": depth * mm,  # Width is a plate's thickness in IFC
            "GrossArea": round(w * h / 1e6 / area, 4),
            "NetArea": round(net / 1e6 / area, 4),
        }
        _set_pset(ifc_file, element, "Qto_PlateBaseQuantities", values, qto=True)
    if new:
        _set_pset(ifc_file, element, PART_PSET, {"Nyckel": part.key})
        _assign_materials(ifc_file, shapes, part.kind, element)


def constituent_set(ifc_file, names, materials):
    """The set of these materials, made if the project has none. One of the user's with the same name but other
    contents is left alone."""
    title, wanted = " + ".join(names), {m.id() for m in materials}
    for found in ifc_file.by_type("IfcMaterialConstituentSet"):
        if found.Name == title and {c.Material.id() for c in found.MaterialConstituents or ()} == wanted:
            return found
    container = ifcopenshell.api.material.add_material_set(ifc_file, name=title, set_type="IfcMaterialConstituentSet")
    for name, material in zip(names, materials):
        ifcopenshell.api.material.add_constituent(ifc_file, constituent_set=container, material=material, name=name)
    return container


def free_name(ifc_file, ifc_class: str, title: str) -> str:
    """The title, with a number when another type of the class already has it."""
    taken, name, number = {t.Name for t in ifc_file.by_type(ifc_class)}, title, 2
    while name in taken:
        name, number = f"{title} ({number})", number + 1
    return name


def _assign_materials(ifc_file, shapes, kind, element):
    """One material, or a constituent set (IFC2X3: a list) for a part made of several, such as a glazed door."""
    names = [shapes.material_name(n) for n in MATERIALS_OF.get(kind, (FRAME,))]
    materials = [shapes.materials.get(n)[0] for n in names]
    if len(materials) == 1:
        ifcopenshell.api.material.assign_material(ifc_file, products=[element], material=materials[0])
        return
    ifc2x3 = ifc_file.schema == "IFC2X3"
    if ifc2x3:
        container = ifc_file.create_entity("IfcMaterialList", Materials=materials)
        ifcopenshell.api.material.assign_material(
            ifc_file, products=[element], type="IfcMaterialList", material=container
        )
        return
    container = constituent_set(ifc_file, names, materials)
    ifcopenshell.api.material.assign_material(
        ifc_file, products=[element], type="IfcMaterialConstituentSet", material=container
    )


def _remove(ifc_file, element):
    obj = tool.Ifc.get_object(element)
    ifcopenshell.api.root.remove_product(ifc_file, product=element)
    if obj is not None:
        mesh = obj.data
        bpy.data.objects.remove(obj)
        if mesh is not None and not mesh.users:
            bpy.data.meshes.remove(mesh)


def _place(obj, matrix) -> bool:
    if all(abs(a - b) < 1e-6 for ra, rb in zip(obj.matrix_world, matrix) for a, b in zip(ra, rb)):
        return False
    obj.matrix_world = matrix
    return True


def _is_plan_open(ifc_file) -> bool:
    """A plan drawing is active: Bonsai then shows doors as their plan symbol, and the drawing draws what is shown."""
    drawing_id = tool.Drawing.get_document_props().active_drawing_id
    if not drawing_id:
        return False
    try:
        drawing = ifc_file.by_id(drawing_id)
    except RuntimeError:
        return False
    return drawing.is_a("IfcAnnotation") and tool.Drawing.get_drawing_target_view(drawing) == "PLAN_VIEW"


def own_shape(element) -> None:
    """A part that got a type shares the type's shape: changing it would change every other object of the type."""
    for rep in getattr(element.Representation, "Representations", None) or ():
        if rep.RepresentationType == "MappedRepresentation":
            shared = element.Representation
            tool.Geometry.detach_representation(element)
            if not tool.Ifc.get().get_total_inverses(shared):
                ifcopenshell.util.element.remove_deep2(tool.Ifc.get(), shared)
            for own in element.Representation.Representations:  # the shape itself, not a copy of the type's map
                if own.RepresentationType == "MappedRepresentation":
                    resolved = tool.Geometry.resolve_mapped_representation(own)
                    ifcopenshell.util.element.replace_attribute(element.Representation, own, resolved)
                    ifcopenshell.util.element.remove_deep2(tool.Ifc.get(), own)
            return


def _follow_doors(ifc_file, existing: dict, before: dict, old_parts: dict, wanted: dict) -> None:
    """Parts are known by their column number, and doors and windows by their place. When the number of a door's column
    changes, the door goes along to its new number: it is the same door, with its name, data, type and room."""
    openings = (*logic.DOORS, "WINDOW")
    pairs = []
    for key, element in existing.items():
        old = old_parts.get(key)
        if old is None or old.kind not in openings:
            continue
        for new_key, part in wanted.items():
            if part.kind not in openings or part.seg != old.seg or CLASSES[part.kind][0] != element.is_a():
                continue
            across = min(old.s1, part.s1) - max(old.s0, part.s0)
            up = min(old.z1, part.z1) - max(old.z0, part.z0)
            if across > 0 and up > 0:
                pairs.append((across * up, key == new_key, key, new_key))
    moved: dict = {}
    for _, _, key, new_key in sorted(pairs, reverse=True):
        if key not in moved and new_key not in moved.values():
            moved[key] = new_key
    moved = {k: n for k, n in moved.items() if k != n}
    elements = {n: existing.pop(k) for k, n in moved.items()}
    signatures = {n: before.pop(k, None) for k, n in moved.items()}
    for new_key, element in elements.items():
        if new_key in existing:  # a plain pane stood there, or a door that is gone
            _remove(ifc_file, existing.pop(new_key))
        existing[new_key] = element
        before.pop(new_key, None)
        if signatures[new_key] is not None:
            before[new_key] = signatures[new_key]
        _set_pset(ifc_file, element, PART_PSET, {"Nyckel": new_key})


def rebuild(wall, data: dict, force: bool = False) -> list[str]:
    """Make the wall's parts match `data` (raises LayoutError before touching anything when it can't be built).
    Returns what was dropped, for the user."""
    ifc_file = tool.Ifc.get()
    layout = layout_of(data)
    before, old_parts = {}, {}
    old = data_of(wall)
    if old is not None:
        try:
            old_layout = layout_of(old)
            old_parts = {p.key: p for p in old_layout.parts}
            if not force:
                before = {k: p.signature() + (_flat(_frame(old_layout, p)),) for k, p in old_parts.items()}
        except (logic.LayoutError, KeyError, TypeError):
            before, old_parts = {}, {}
    if any(tool.Ifc.get_object(e) is None for e in parts_of(wall).values()):
        raise logic.LayoutError(
            "Some parts of this curtain wall are not loaded in Blender. Load the whole model before changing it."
        )
    data = dict(data, cells=layout.stored_cells())
    body = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
    if body is None:
        raise logic.LayoutError("The project has no Model/Body/MODEL_VIEW context.")
    materials = Materials(ifc_file, body)
    shapes = Shapes(ifc_file, materials, body, layout.settings)
    # settings that change parts without moving them
    old_settings = dict(logic.DEFAULTS, **((old or {}).get("settings") or {}))
    new_frame = old_settings["frame_material"] != layout.settings["frame_material"]
    changed = {k for k in logic.DEFAULTS if old_settings[k] != layout.settings[k]}
    wall_obj = tool.Ifc.get_object(wall)
    base = wall_obj.matrix_world.copy()
    if tool.Ifc.is_moved(wall_obj):  # moved in the viewport, not yet written by Bonsai
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=wall_obj)

    existing = parts_of(wall)
    ours = {e.id() for e in existing.values()}
    for extra in ifcopenshell.util.element.get_parts(wall):  # a panel copied by hand is the user's own part
        if extra.id() not in ours and (pset := ifcopenshell.util.element.get_pset(extra, PART_PSET)):
            ifcopenshell.api.pset.remove_pset(ifc_file, product=extra, pset=ifc_file.by_id(pset["id"]))
    wanted = {p.key: p for p in layout.parts if p.kind != "OPEN"}
    kinds_before = {e.id(): old_parts[k].kind for k, e in existing.items() if k in old_parts}
    _follow_doors(ifc_file, existing, before, old_parts, wanted)
    for key, element in list(existing.items()):
        if key not in wanted or element.is_a() != CLASSES[wanted[key].kind][0]:
            _remove(ifc_file, element)
            del existing[key]

    plan_open = _is_plan_open(ifc_file)
    new = {}
    for key, part in wanted.items():
        if key in existing:
            continue
        ifc_class, predefined, name = CLASSES[part.kind]
        element = ifcopenshell.api.root.create_entity(ifc_file, ifc_class=ifc_class, name=name)
        if hasattr(element, "PredefinedType"):  # not in IFC2X3
            element.PredefinedType = predefined
        obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
        tool.Ifc.link(element, obj)
        tool.Root.set_object_name(obj, element)
        new[key] = element
    if new:
        ifcopenshell.api.aggregate.assign_object(ifc_file, products=list(new.values()), relating_object=wall)

    external = bool(layout.settings["is_external"])
    was_external = bool(((old or {}).get("settings") or {}).get("is_external"))
    for key, part in wanted.items():
        is_new = key in new
        element = new[key] if is_new else existing[key]
        obj = tool.Ifc.get_object(element)
        if obj is None:
            continue
        frame = _frame(layout, part)
        if _place(obj, base @ frame) or is_new or tool.Ifc.is_moved(obj):
            bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        if is_new:
            tool.Collector.assign(obj, should_clean_users_collection=True)
        if is_new or external != was_external:
            _set_pset(ifc_file, element, COMMON_PSET[element.is_a()], {"IsExternal": external})
        remade = new_frame and part.kind not in PLATES or bool(changed.intersection(OWN_SETTINGS.get(part.kind, ())))
        if not is_new and not remade and before.get(key) == part.signature() + (_flat(frame),):
            continue
        _describe(ifc_file, shapes, layout, part, element, is_new)
        if not is_new and part.kind != "WINDOW":
            default = {c[2] for c in CLASSES.values()}
            if element.Name in default and element.Name != CLASSES[part.kind][2]:  # glass <-> solid, door <-> double
                element.Name = CLASSES[part.kind][2]
                tool.Root.set_object_name(obj, element)
        kind_before = kinds_before.get(element.id())
        if not is_new and (new_frame and remade or kind_before != part.kind):
            _assign_materials(ifc_file, shapes, part.kind, element)
        body_rep, plan_rep = _representations(shapes, layout, part, frame)
        own_shape(element)
        tool.Model.replace_object_ifc_representation(body, obj, body_rep)
        if plan_rep is not None:  # after the body: programs that take the first shape must get the 3D one
            _replace(ifc_file, element, shapes.plan, plan_rep)
            if plan_open:
                bonsai.core.geometry.switch_representation(tool.Ifc, tool.Geometry, obj=obj, representation=plan_rep)

    _store(ifc_file, wall, layout, data, shapes)
    return layout.dropped


def _flat(matrix):
    return tuple(round(v, 5) for row in matrix for v in row)


def _replace(ifc_file, element, context, representation):
    old = ifcopenshell.util.representation.get_representation(
        element, context.ContextType, context.ContextIdentifier, context.TargetView
    )
    if old is not None:
        ifcopenshell.api.geometry.unassign_representation(ifc_file, product=element, representation=old)
        ifcopenshell.api.geometry.remove_representation(ifc_file, representation=old)
    ifcopenshell.api.geometry.assign_representation(ifc_file, product=element, representation=representation)


def _store(ifc_file, wall, layout, data, shapes):
    _set_pset(ifc_file, wall, PSET, {"Data": ifc_file.createIfcText(json.dumps(data))})
    _set_pset(ifc_file, wall, "Pset_CurtainWallCommon", {"IsExternal": bool(layout.settings["is_external"])})
    length = sum(cols[-1] for cols in layout.cols)
    area = ifcopenshell.util.unit.calculate_unit_scale(ifc_file, "AREAUNIT")
    values = {
        "Length": round(length * shapes.mm, 4),
        "Height": layout.h * shapes.mm,
        "Width": layout.d * shapes.mm,
        "GrossSideArea": round(length * layout.h / 1e6 / area, 4),
    }
    _set_pset(ifc_file, wall, "Qto_CurtainWallQuantities", values, qto=True)


# ---------------------------------------------------------------- whole walls


def create(points_m, z_m: float, name: str, settings: dict, container=None):
    """A curtain wall along world points (metres, Blender). Returns (wall, dropped)."""
    ifc_file = tool.Ifc.get()
    pts, closed = logic.clean_path([(x * 1000, y * 1000) for x, y in points_m], False)
    angle = math.atan2(pts[1][1] - pts[0][1], pts[1][0] - pts[0][0])
    base = Matrix.Translation((pts[0][0] / 1000, pts[0][1] / 1000, z_m)) @ Matrix.Rotation(angle, 4, "Z")
    c, s = math.cos(angle), math.sin(angle)
    local = []
    for x, y in pts:
        dx, dy = x - pts[0][0], y - pts[0][1]
        local.append([round(dx * c + dy * s, 3), round(-dx * s + dy * c, 3)])
    data = {"version": 1, "settings": settings, "path": local, "closed": closed, "cells": []}
    layout_of(data)  # raises before anything is made

    wall = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcCurtainWall", name=name or "Glasparti")
    obj = bpy.data.objects.new("IfcCurtainWall", None)
    obj.matrix_world = base
    tool.Ifc.link(wall, obj)
    tool.Root.set_object_name(obj, wall)
    container = container or tool.Root.get_default_container()
    if container is not None:
        ifcopenshell.api.spatial.assign_container(ifc_file, products=[wall], relating_structure=container)
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    tool.Collector.assign(obj, should_clean_users_collection=True)
    return wall, rebuild(wall, data)


def with_parts(objects) -> list:
    """The objects, plus every part of the curtain walls (made by this tool) among them. For Bonsai's Delete."""
    out = list(objects)
    seen = {o.name for o in out}
    for obj in list(out):
        element = tool.Ifc.get_entity(obj)
        if element is None or not element.is_a("IfcCurtainWall") or data_of(element) is None:
            continue
        for part in ifcopenshell.util.element.get_parts(element):
            part_obj = tool.Ifc.get_object(part)
            if part_obj is not None and part_obj.name not in seen:
                seen.add(part_obj.name)
                out.append(part_obj)
    return out


def remove(wall):
    ifc_file = tool.Ifc.get()
    for part in list(ifcopenshell.util.element.get_parts(wall)):
        if key_of(part):
            _remove(ifc_file, part)
    if not ifcopenshell.util.element.get_parts(wall):  # parts added by hand keep the assembly
        _remove(ifc_file, wall)
        return True
    return False
