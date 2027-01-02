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
"""Curtain wall / glasparti: from the grid (logic.py) to IFC and Blender (fork, 2026-12-22; one object 2026-12-23).

One IfcCurtainWall per storey with a body of its own: posts, rails, glass, solid panels, glass blocks and gratings, one
surface style per material. IFC allows a curtain wall its own body only when it has no aggregated parts, so doors and
opening windows are own IfcDoor/IfcWindow that fill an opening in it, exactly as in a wall: schedules, numbers and hands
work on them. The opening lies where the body already has a hole, so cutting it changes nothing.

The settings, the line and the special panels are kept in the wall's pset AS_Glasparti (JSON, millimetres, in the wall's
own frame, so the wall can be moved and turned freely). Doors and windows carry their key in the grid (pset
AS_GlaspartiDel): on an edit those that remain keep their GlobalId, psets and names.

Walls from before 2026-12-23 were assemblies of IfcMember, IfcPlate, IfcDoor and IfcWindow (is_old). `rebuild` turns
them into the new form, `convert` also divides them at the storeys. Parts added by hand (without a key) become free
elements on the storey."""

from __future__ import annotations

import json
import math

import bpy
import ifcopenshell.api.aggregate
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.style
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import ifcopenshell.util.unit
import numpy as np
from ifcopenshell.util.shape_builder import ShapeBuilder
from mathutils import Matrix

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.curtain_wall import logic
from bonsai.bim.module.layered_type.logic import colour as material_colour
from bonsai.bim.module.layered_type.logic import transparency as see_through
from bonsai.bim.module.material.material_styles import link_style

PSET = "AS_Glasparti"
PART_PSET = "AS_GlaspartiDel"
AMOUNTS = "AS_GlaspartiMängder"
OPENINGS = (*logic.DOORS, "WINDOW")  # the panels that are elements of their own

CLASSES = {
    "POST": ("IfcMember", "MULLION", "Post"),
    "RAIL": ("IfcMember", "MULLION", "Regel"),
    "GLASS": ("IfcPlate", "CURTAIN_PANEL", "Glas"),
    "FROSTED": ("IfcPlate", "CURTAIN_PANEL", "Frostat glas"),
    "BLOCKS": ("IfcPlate", "CURTAIN_PANEL", "Glasblock"),
    "GRATING": ("IfcPlate", "CURTAIN_PANEL", "Gallerdurk"),
    "SOLID": ("IfcPlate", "CURTAIN_PANEL", "Fyllning"),
    "WINDOW": ("IfcWindow", "WINDOW", "Fönster"),
    "DOOR": ("IfcDoor", "DOOR", "Dörr"),
    "SOLID_DOOR": ("IfcDoor", "DOOR", "Tät dörr"),
    "DOUBLE_DOOR": ("IfcDoor", "DOOR", "Pardörr"),
}
PLATES = ("GLASS", "FROSTED", "SOLID", "BLOCKS", "GRATING")
# settings that change a panel of this kind without changing its outline
OWN_SETTINGS = {"BLOCKS": ("block_size", "block_joint"), "GRATING": ("grating_mesh", "grating_bar", "glass_thickness")}
# name: (colour, transparency); the names are the project's (Swedish), an existing material of that name is used
MATERIALS = {
    "Aluminium": ((0.42, 0.44, 0.46), 0.0),
    "Glas": ((0.55, 0.75, 0.80), 0.65),
    "Frostat glas": ((0.86, 0.89, 0.88), 0.2),
    "Fyllning": ((0.70, 0.70, 0.68), 0.0),
    "Glasblock": ((0.62, 0.78, 0.76), 0.45),
    "Galvaniserat stål": ((0.55, 0.57, 0.58), 0.0),
    "Fog": ((0.72, 0.73, 0.72), 0.0),
    "Vit lucka": ((0.88, 0.87, 0.84), 0.0),  # cabinets (bim/module/cabinets)
    "Rostfritt stål": ((0.60, 0.60, 0.60), 0.0),
    "Svart glas": ((0.03, 0.03, 0.04), 0.0),
    "Solcell": ((0.05, 0.07, 0.14), 0.0),
    "Grå textil": ((0.42, 0.42, 0.42), 0.0),  # furniture (bim/module/furniture)
    "Vit textil": ((0.85, 0.84, 0.80), 0.0),
    "Röd matta": ((0.45, 0.10, 0.09), 0.0),
    "Vitt läder": ((0.84, 0.82, 0.76), 0.0),
    "Ek": ((0.60, 0.43, 0.26), 0.0),
    "Varor": ((0.86, 0.42, 0.16), 0.0),
    "Björk": ((0.78, 0.65, 0.46), 0.0),
    "Svart stål": ((0.06, 0.06, 0.06), 0.0),
    "Vitt porslin": ((0.90, 0.90, 0.89), 0.0),
    "Rispapper": ((0.88, 0.82, 0.66), 0.0),
    "Vitt stål": ((0.82, 0.82, 0.80), 0.0),
    "Brunt läder": ((0.13, 0.06, 0.04), 0.0),
    "Fårskinn": ((0.78, 0.70, 0.58), 0.0),
    "Bladverk": ((0.20, 0.35, 0.14), 0.0),
    "Bark": ((0.28, 0.20, 0.14), 0.0),
    "Vitmålat": ((0.88, 0.87, 0.84), 0.0),  # doors and windows (bim/module/model/fill_materials.py)
    "Vitmålat trä": ((0.88, 0.87, 0.84), 0.0),
}
OTHER_MATERIAL = ((0.55, 0.55, 0.54), 0.0)  # a frame material the project doesn't have yet
FRAME = "Aluminium"  # stands for the wall's own frame material (setting frame_material)
SOLID = "Fyllning"  # stands for the wall's own material of solid panels (setting solid_material)
LEAF = "<leaf>"  # frames and leaves of doors and windows: the wall's frame material, unless that is mortar
MORTAR = "Fog"
MATERIALS_OF = {
    "GLASS": ("Glas",),
    "FROSTED": ("Frostat glas",),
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


def host_of(element):
    """The curtain wall (any) whose opening this door or window fills."""
    for rel in getattr(element, "FillsVoids", None) or ():
        for void in rel.RelatingOpeningElement.VoidsElements or ():
            if void.RelatingBuildingElement.is_a("IfcCurtainWall"):
                return void.RelatingBuildingElement
    return None


def wall_of(element):
    """The curtain wall (made by this tool) this element is, or is a door, window or (old walls) part of."""
    if element is None:
        return None
    if not element.is_a("IfcCurtainWall"):
        if not element.is_a("IfcElement"):
            return None
        element = host_of(element) or ifcopenshell.util.element.get_aggregate(element)
        if element is None or not element.is_a("IfcCurtainWall"):
            return None
    return element if ifcopenshell.util.element.get_pset(element, PSET, "Data") else None


def is_old(wall) -> bool:
    """Made before 2026-12-23: an assembly of loose parts."""
    return bool(ifcopenshell.util.element.get_parts(wall))


def key_of(element) -> str | None:
    return ifcopenshell.util.element.get_pset(element, PART_PSET, "Nyckel")


def is_own_filling(element) -> bool:
    """A door or window that stands in a curtain wall's grid: the grid decides its place and size."""
    host = host_of(element) if element is not None else None
    return host is not None and data_of(host) is not None and key_of(element) is not None


def _loose_parts(wall) -> dict:
    """key -> element of an old wall. When a part was copied by hand (same key twice) the older one is the grid's."""
    out = {}
    for part in sorted(ifcopenshell.util.element.get_parts(wall), key=lambda e: e.id()):
        if key := key_of(part):
            out.setdefault(key, part)
    return out


def parts_of(wall) -> dict:
    """key -> door or window in the wall's grid (old walls: every part)."""
    if is_old(wall):
        return _loose_parts(wall)
    out = {}
    for rel in sorted(wall.HasOpenings or (), key=lambda r: r.id()):
        for fill in rel.RelatedOpeningElement.HasFillings or ():
            if key := key_of(fill.RelatedBuildingElement):
                out.setdefault(key, fill.RelatedBuildingElement)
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
        (r, g, b), transparency = MATERIALS.get(name) or (material_colour(name), see_through(name) or OTHER_MATERIAL[1])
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
        self.directions: dict = {}
        self.plan = ifcopenshell.util.representation.get_context(ifc_file, "Plan", "Body", "PLAN_VIEW")

    def material_name(self, name):
        if name == SOLID:
            return self.settings["solid_material"].strip() or SOLID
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

    def placed(self, item, frame):
        """The item, made in a part's own frame, put where the part stands in the wall."""
        own = ifcopenshell.util.placement.get_axis2placement(item.Position) if item.Position else np.eye(4)
        matrix = np.array(frame)
        matrix[:3, 3] *= 1000 * self.mm  # metres -> project units
        matrix = matrix @ own
        left = item.Position
        item.Position = self.file.createIfcAxis2Placement3D(
            self.file.createIfcCartesianPoint([float(v) for v in matrix[:3, 3]]),
            self._direction(matrix[:3, 2]),
            self._direction(matrix[:3, 0]),
        )
        if left is not None and not self.file.get_total_inverses(left):
            ifcopenshell.util.element.remove_deep2(self.file, left)
        return item

    def _direction(self, vector):
        """One entity for all items that point the same way: a wall can have thousands of them."""
        key = tuple(round(float(v), 12) + 0.0 for v in vector)
        if key not in self.directions:
            self.directions[key] = self.file.createIfcDirection(key)
        return self.directions[key]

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
        return items

    def grating(self, w, h, d):
        """Upright bars in the back half of the panel, level ones in the front half: they touch and never overlap."""
        t = min(self.settings["glass_thickness"], d)
        y0, bar = (d - t) / 2, self.settings["grating_bar"]
        xs, zs = logic.grating_bars(w, h, self.settings["grating_mesh"], bar)
        items = [self.front((x, 0, x + bar, h), y0, y0 + t / 2) for x in xs]
        items += [self.front((0, z, w, z + bar), y0 + t / 2, y0 + t) for z in zs]
        return [(item, "Galvaniserat stål") for item in items]

    def wall_body(self, layout):
        """Everything but doors and windows, in the wall's own frame."""
        items = []
        for pane, outline in layout.unbroken():
            up = Matrix.Translation((0, 0, pane.z0 / 1000))
            items.append((self.placed(self.prism(outline, pane.z1 - pane.z0), up), MATERIALS_OF[pane.kind][0]))
        for part in layout.parts:
            if part.kind in (*OPENINGS, "OPEN", "GLASS", "FROSTED"):
                continue
            height = part.z1 - part.z0
            if part.kind in ("BLOCKS", "GRATING"):
                make = self.blocks if part.kind == "BLOCKS" else self.grating
                frame = _frame(layout, part)
                items += [(self.placed(i, frame), m) for i, m in make(part.s1 - part.s0, height, layout.d)]
                continue
            up = Matrix.Translation((0, 0, part.z0 / 1000))
            material = MATERIALS_OF.get(part.kind, (FRAME,))[0]
            items += [(self.placed(self.prism(o, height), up), material) for o in part.outlines]
        return self._represent(items)

    def hole(self, w, h, d):
        """The opening a door or window fills: its own outline, as deep as the frame."""
        return self.builder.get_representation(self.body, [self.front((0, 0, w, h), 0, d)])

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


def _representations(shapes, layout, part):
    """(body, plan or None) of a door or window"""
    height, w, d = part.z1 - part.z0, part.s1 - part.s0, layout.d
    if part.kind == "WINDOW":
        return shapes.window(w, height, d), None
    double, solid = part.kind == "DOUBLE_DOOR", part.kind == "SOLID_DOOR"
    return shapes.door(w, height, d, double, solid), shapes.door_plan(w, height, d, operation_type(part))


def _set_pset(ifc_file, element, name, properties, qto=False):
    found = ifcopenshell.util.element.get_pset(element, name)
    if qto:
        pset = ifc_file.by_id(found["id"]) if found else ifcopenshell.api.pset.add_qto(ifc_file, element, name)
        ifcopenshell.api.pset.edit_qto(ifc_file, qto=pset, properties=properties)
    else:
        pset = ifc_file.by_id(found["id"]) if found else ifcopenshell.api.pset.add_pset(ifc_file, element, name)
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=properties)


def _describe(ifc_file, shapes, part, element, new: bool):
    """A door's or window's attributes, sizes and quantities, which follow the grid."""
    mm = shapes.mm
    area = ifcopenshell.util.unit.calculate_unit_scale(ifc_file, "AREAUNIT")
    w, h = part.s1 - part.s0, part.z1 - part.z0
    element.OverallWidth, element.OverallHeight = w * mm, h * mm
    if part.kind in logic.DOORS and hasattr(element, "OperationType"):
        element.OperationType = operation_type(part)
    if part.kind == "WINDOW" and hasattr(element, "PartitioningType"):
        element.PartitioningType = "SINGLE_PANEL"
    qto = "Qto_DoorBaseQuantities" if part.kind in logic.DOORS else "Qto_WindowBaseQuantities"
    values = {"Width": w * mm, "Height": h * mm, "Area": round(w * h / 1e6 / area, 4)}
    _set_pset(ifc_file, element, qto, values, qto=True)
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
    assign_materials(ifc_file, shapes, MATERIALS_OF.get(kind, (FRAME,)), element)


def assign_materials(ifc_file, shapes, names, element):
    names = list(dict.fromkeys(shapes.material_name(n) for n in names))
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
    for rel in list(getattr(element, "FillsVoids", None) or ()):  # a door or window goes with its opening
        _remove_opening(ifc_file, rel.RelatingOpeningElement)
    obj = tool.Ifc.get_object(element)
    ifcopenshell.api.root.remove_product(ifc_file, product=element)
    if obj is not None:
        mesh = obj.data
        bpy.data.objects.remove(obj)
        if mesh is not None and not mesh.users:
            bpy.data.meshes.remove(mesh)


def _remove_opening(ifc_file, opening):
    obj = tool.Ifc.get_object(opening)
    if obj is not None:  # shown with Show Openings
        tool.Ifc.unlink(element=opening)
        bpy.data.objects.remove(obj)
    ifcopenshell.api.feature.remove_feature(ifc_file, feature=opening)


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
    pairs = []
    for key, element in existing.items():
        old = old_parts.get(key)
        if old is None or old.kind not in OPENINGS:
            continue
        for new_key, part in wanted.items():
            if part.kind not in OPENINGS or part.seg != old.seg or CLASSES[part.kind][0] != element.is_a():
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


def _body_signature(layout) -> tuple:
    """What the wall's own body looks like: the same signature gives the same body."""
    settings = layout.settings
    kinds = {p.kind for p in layout.parts}
    own = [settings[k] for kind, keys in OWN_SETTINGS.items() if kind in kinds for k in keys]
    parts = [(p.key, p.signature()[:4]) for p in layout.parts if p.kind not in OPENINGS and p.kind != "OPEN"]
    return tuple(parts), tuple(own), settings["frame_material"], settings["solid_material"]


def _commit(obj) -> None:
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)


def _set_opening(ifc_file, shapes, layout, part, wall, element, obj, reshape: bool) -> None:
    """The door or window `element` fills an opening of its own outline in the wall."""
    rels = element.FillsVoids or ()
    opening = rels[0].RelatingOpeningElement if rels else None
    if opening is None:
        opening = ifcopenshell.api.root.create_entity(
            ifc_file, ifc_class="IfcOpeningElement", predefined_type="OPENING", name="Opening"
        )
        ifcopenshell.api.feature.add_feature(ifc_file, feature=opening, element=wall)
        reshape = True
    if reshape:
        for old in list(getattr(opening.Representation, "Representations", None) or ()):
            ifcopenshell.api.geometry.unassign_representation(ifc_file, product=opening, representation=old)
            ifcopenshell.api.geometry.remove_representation(ifc_file, representation=old)
        hole = shapes.hole(part.s1 - part.s0, part.z1 - part.z0, layout.d)
        ifcopenshell.api.geometry.assign_representation(ifc_file, product=opening, representation=hole)
    _place_opening(ifc_file, opening, obj)
    if not rels:
        ifcopenshell.api.feature.add_filling(ifc_file, opening=opening, element=element)
    _commit(obj)


def _place_opening(ifc_file, opening, obj) -> None:
    """The opening stands where its door or window does (which is committed after it, as its child)."""
    tool.Geometry.get_blender_offset_type(obj)
    matrix = tool.Surveyor.get_absolute_matrix(obj)
    ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=opening, matrix=matrix)


def _as_mesh_object(wall, obj):
    """An old wall is an Empty in Blender; an object with a body has to be a new, meshed one in its place."""
    if obj.type == "MESH":
        return obj
    active = bpy.context.view_layer.objects.active == obj
    selected = obj.select_get()
    new = bpy.data.objects.new(obj.name, bpy.data.meshes.new("IfcCurtainWall"))
    new.matrix_world = obj.matrix_world.copy()
    tool.Ifc.unlink(element=wall)
    bpy.data.objects.remove(obj)
    tool.Ifc.link(wall, new)
    tool.Root.set_object_name(new, wall)
    tool.Collector.assign(new, should_clean_users_collection=True)
    if bpy.context.view_layer.objects.get(new.name):
        new.select_set(selected)
        if active:
            bpy.context.view_layer.objects.active = new
    return new


def _release_parts(ifc_file, wall, container) -> dict:
    """Take an old wall's assembly apart. Returns its doors and windows by key; the posts, rails and panes are removed
    (they become the wall's own body), parts added by hand become free elements on the storey."""
    ours = _loose_parts(wall)
    parts = list(ifcopenshell.util.element.get_parts(wall))
    kept = {}
    for key, element in ours.items():
        if element.is_a("IfcDoor") or element.is_a("IfcWindow"):
            kept[key] = element
    gone = {e.id() for e in ours.values()} - {e.id() for e in kept.values()}
    for part in parts:
        if part.id() in gone:
            _remove(ifc_file, part)
    free = [p for p in parts if p.id() not in gone] if len(gone) < len(parts) else []
    if free:
        ifcopenshell.api.aggregate.unassign_object(ifc_file, products=free)
        if container is not None:
            ifcopenshell.api.spatial.assign_container(ifc_file, products=free, relating_structure=container)
    ids = {e.id() for e in kept.values()}
    for part in free:
        obj = tool.Ifc.get_object(part)
        if part.id() not in ids and (pset := ifcopenshell.util.element.get_pset(part, PART_PSET)):
            ifcopenshell.api.pset.remove_pset(ifc_file, product=part, pset=ifc_file.by_id(pset["id"]))
        if obj is not None:
            _commit(obj)
            tool.Collector.assign(obj, should_clean_users_collection=True)
    return kept


def _check_loaded(wall) -> None:
    elements = [wall, *parts_of(wall).values(), *ifcopenshell.util.element.get_parts(wall)]
    if any(tool.Ifc.get_object(e) is None for e in elements):
        raise logic.LayoutError(
            "Some parts of this curtain wall are not loaded in Blender. Load the whole model before changing it."
        )


def rebuild(wall, data: dict, force: bool = False, adopt: dict | None = None) -> list[str]:
    """Make the wall match `data` (raises LayoutError before touching anything when it can't be built).
    adopt: key -> door or window of another wall that now belongs to this one. Returns what was dropped, for the user."""
    ifc_file = tool.Ifc.get()
    layout = layout_of(data)
    before, old_parts, old_layout = {}, {}, None
    old = data_of(wall)
    if old is not None:
        try:
            old_layout = layout_of(old)
            old_parts = {p.key: p for p in old_layout.parts}
            if not force:
                before = {k: p.signature() + (_flat(_frame(old_layout, p)),) for k, p in old_parts.items()}
        except (logic.LayoutError, KeyError, TypeError):
            before, old_parts, old_layout = {}, {}, None
    _check_loaded(wall)
    data = dict(data, cells=layout.stored_cells())
    body = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
    if body is None:
        raise logic.LayoutError("The project has no Model/Body/MODEL_VIEW context.")
    was_old = is_old(wall)
    wall_obj = tool.Ifc.get_object(wall)
    if was_old and wall_obj.get("bim_block_role"):
        raise logic.LayoutError("This curtain wall is in a block. Dissolve the block before changing the wall.")
    shapes = Shapes(ifc_file, Materials(ifc_file, body), body, layout.settings)
    new_frame = old_layout is not None and old_layout.settings["frame_material"] != layout.settings["frame_material"]
    container = ifcopenshell.util.element.get_container(wall)
    if tool.Ifc.is_moved(wall_obj):  # moved in the viewport, not yet written by Bonsai
        _commit(wall_obj)
    base = wall_obj.matrix_world.copy()

    existing = _release_parts(ifc_file, wall, container) if was_old else parts_of(wall)
    if was_old:
        wall_obj = _as_mesh_object(wall, wall_obj)
    existing.update(adopt or {})
    wanted = {p.key: p for p in layout.parts if p.kind in OPENINGS}
    kinds_before = {e.id(): old_parts[k].kind for k, e in existing.items() if k in old_parts}
    _follow_doors(ifc_file, existing, before, old_parts, wanted)
    for key, element in list(existing.items()):
        if key not in wanted or element.is_a() != CLASSES[wanted[key].kind][0]:
            _remove(ifc_file, element)
            del existing[key]

    plan_open = _is_plan_open(ifc_file)
    external = bool(layout.settings["is_external"])
    was_external = bool(((old or {}).get("settings") or {}).get("is_external"))
    for key, part in wanted.items():
        element, is_new = existing.get(key), key not in existing
        if is_new:
            ifc_class, predefined, name = CLASSES[part.kind]
            element = ifcopenshell.api.root.create_entity(ifc_file, ifc_class=ifc_class, name=name)
            if hasattr(element, "PredefinedType"):  # not in IFC2X3
                element.PredefinedType = predefined
            obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
            tool.Ifc.link(element, obj)
            tool.Root.set_object_name(obj, element)
            if container is not None:
                ifcopenshell.api.spatial.assign_container(ifc_file, products=[element], relating_structure=container)
        obj = tool.Ifc.get_object(element)
        frame = _frame(layout, part)
        remade = is_new or new_frame or before.get(key) != part.signature() + (_flat(frame),)
        if _place(obj, base @ frame) or remade or was_old or not element.FillsVoids or tool.Ifc.is_moved(obj):
            _set_opening(ifc_file, shapes, layout, part, wall, element, obj, remade)
        if is_new:
            tool.Collector.assign(obj, should_clean_users_collection=True)
        if is_new or external != was_external:
            _set_pset(ifc_file, element, COMMON_PSET[element.is_a()], {"IsExternal": external})
        if not remade:
            continue
        _describe(ifc_file, shapes, part, element, is_new)
        if not is_new and part.kind != "WINDOW":
            default = {c[2] for c in CLASSES.values()}
            if element.Name in default and element.Name != CLASSES[part.kind][2]:  # door <-> double door
                element.Name = CLASSES[part.kind][2]
                tool.Root.set_object_name(obj, element)
        if not is_new and (new_frame or kinds_before.get(element.id(), part.kind) != part.kind):
            _assign_materials(ifc_file, shapes, part.kind, element)
        body_rep, plan_rep = _representations(shapes, layout, part)
        own_shape(element)
        tool.Model.replace_object_ifc_representation(body, obj, body_rep)
        if plan_rep is not None:  # after the body: programs that take the first shape must get the 3D one
            _replace(ifc_file, element, shapes.plan, plan_rep)
            if plan_open:
                bonsai.core.geometry.switch_representation(tool.Ifc, tool.Geometry, obj=obj, representation=plan_rep)

    # The body last, when its openings stand where its holes will be
    signature = _body_signature(layout)
    if force or was_old or old_layout is None or signature != _body_signature(old_layout):
        names = [
            n for p in layout.parts if p.kind not in (*OPENINGS, "OPEN") for n in MATERIALS_OF.get(p.kind, (FRAME,))
        ]
        names = [shapes.material_name(n) for n in dict.fromkeys(names)]
        if force or was_old or names != _material_names(wall):
            assign_materials(ifc_file, shapes, names, wall)
        own_shape(wall)
        tool.Model.replace_object_ifc_representation(body, wall_obj, shapes.wall_body(layout))
    _store(ifc_file, wall, layout, data, shapes)
    return layout.dropped


def _material_names(wall) -> list:
    return [m.Name for m in ifcopenshell.util.element.get_materials(wall)]


def reseat_fillings(wall) -> bool:
    """Put the wall's doors and windows, and their openings, where the grid has them. True when one had to move
    relative to the wall. For moves made outside this tool: the wall takes them along, they never move on their own."""
    ifc_file, wall_obj, data = tool.Ifc.get(), tool.Ifc.get_object(wall), data_of(wall)
    if wall_obj is None or data is None or is_old(wall):
        return False
    layout = layout_of(data)
    parts = {p.key: p for p in layout.parts}
    if tool.Ifc.is_moved(wall_obj):
        _commit(wall_obj)
    base, moved = wall_obj.matrix_world.copy(), False
    for key, element in parts_of(wall).items():
        obj = tool.Ifc.get_object(element)
        if obj is None or key not in parts:
            continue
        place = base @ _frame(layout, parts[key])
        moved |= max(abs(a - b) for ra, rb in zip(obj.matrix_world, place) for a, b in zip(ra, rb)) > 1e-3
        _place(obj, place)
        _place_opening(ifc_file, element.FillsVoids[0].RelatingOpeningElement, obj)
        _commit(obj)
    return moved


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
    gross = length * layout.h
    panels = {}
    profile = 0.0
    for part in layout.parts:
        if part.key.startswith("cell:"):
            panels.setdefault(part.kind, []).append((part.s1 - part.s0) * (part.z1 - part.z0))
        elif part.kind == "POST":
            profile += part.z1 - part.z0
        else:
            profile += sum(math.dist(o[0], o[1]) for o in part.outlines)
    values = {
        "Length": round(length * shapes.mm, 4),
        "Height": layout.h * shapes.mm,
        "Width": layout.d * shapes.mm,
        "GrossSideArea": round(gross / 1e6 / area, 4),
        "NetSideArea": round((gross - sum(panels.get("OPEN", ()))) / 1e6 / area, 4),
    }
    _set_pset(ifc_file, wall, "Qto_CurtainWallQuantities", values, qto=True)
    # What the wall is made of, for schedules: the wall is one element, so its panes can't be counted as elements
    amounts = {"Profillängd (m)": round(profile / 1000, 3)}
    for kind in ("GLASS", *(k for k in PLATES if k != "GLASS")):
        found = panels.get(kind, ())
        name = CLASSES[kind][2]
        amounts[f"{name} antal"] = len(found)
        amounts[f"{name} area (m2)"] = round(sum(found) / 1e6, 3)
    _set_pset(ifc_file, wall, AMOUNTS, amounts)


def keep_in_grid(objects, stats: dict | None = None, messages: list | None = None) -> list:
    """Bonsai's window and door rules (fill_autoregen, Regen) for objects standing in a curtain wall's grid: they follow
    their wall and are put back when moved on their own. Returns the other objects."""
    rest, walls, moved = [], {}, {}
    for obj in objects:
        element = tool.Ifc.get_entity(obj)
        if element is not None and is_own_filling(element):
            host = host_of(element)
            walls[host.id()] = host
            moved.setdefault(host.id(), obj.name)
        else:
            rest.append(obj)
    for host in walls.values():
        if reseat_fillings(host):
            if stats is not None:
                stats["kept in host"] = stats.get("kept in host", 0) + 1
            if messages is not None:
                messages.append(f"{moved[host.id()]} stands in a curtain wall: change the bay sizes to move it")
    return rest


# ---------------------------------------------------------------- one object per storey

MIN_PIECE = 300.0  # mm: a wall ending this close to a level isn't cut there (a parapet, a wall down past the slab)


def storey_pieces(container, z_m: float, height: float) -> list[tuple]:
    """[(storey, from, to)], mm above the wall's base: where a wall standing on this storey is divided."""
    whole = [(container, 0.0, height)]
    if container is None or not container.is_a("IfcBuildingStorey"):
        return whole
    own = tool.Ifc.get_object(container)
    building = ifcopenshell.util.element.get_aggregate(container)
    if own is None or building is None:
        return whole
    levels = []
    for storey in ifcopenshell.util.element.get_parts(building):
        obj = tool.Ifc.get_object(storey) if storey.is_a("IfcBuildingStorey") else None
        if obj is None or obj.matrix_world.translation.z <= own.matrix_world.translation.z + 0.001:
            continue
        level = round((obj.matrix_world.translation.z - z_m) * 1000, 2)
        if MIN_PIECE <= level <= height - MIN_PIECE:
            levels.append((level, storey.id(), storey))
    pieces, start, current = [], 0.0, container
    for level, _, storey in sorted(levels, key=lambda v: v[:2]):
        if level - start < MIN_PIECE:
            continue
        pieces.append((current, start, level))
        start, current = level, storey
    return [*pieces, (current, start, height)]


def cut_data(data: dict, z0: float, z1: float) -> dict:
    """The settings of the piece z0..z1 of a wall, with the same rows and panels as the whole wall had there."""
    layout = layout_of(data)
    margin = layout.w + logic.MIN_CLEAR
    lines = [z0, *(r for r in layout.rows[1:-1] if z0 + margin < r < z1 - margin)]
    sizes = ", ".join(f"{b - a:.3f}".rstrip("0").rstrip(".") for a, b in zip(lines, lines[1:]))
    settings = dict(layout.settings, height=z1 - z0, rows="LIST", row_list=sizes)
    cells = []
    for cell in layout.stored_cells():
        low, high = max(cell["z"][0], z0), min(cell["z"][1], z1)
        if high - low < logic.MIN_CLEAR or cell["kind"] in logic.DOORS and cell["z"][0] < z0 - 1:
            continue
        cells.append(dict(cell, z=[low - z0, high - z0]))
    return dict(data, settings=settings, cells=cells)


def _same_place(wall, matrix, data) -> bool:
    """Does another curtain wall already stand on this line at this height?"""
    obj, other = tool.Ifc.get_object(wall), data_of(wall)
    if obj is None or other is None or len(other["path"]) != len(data["path"]):
        return False
    if any(abs(a - b) > 0.002 for ra, rb in zip(obj.matrix_world, matrix) for a, b in zip(ra, rb)):
        return False
    return all(math.dist(a, b) < 2 for a, b in zip(other["path"], data["path"]))


def _add_wall(ifc_file, name, matrix, container):
    wall = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcCurtainWall", name=name or "Glasparti")
    obj = bpy.data.objects.new("IfcCurtainWall", bpy.data.meshes.new("IfcCurtainWall"))
    obj.matrix_world = matrix
    tool.Ifc.link(wall, obj)
    tool.Root.set_object_name(obj, wall)
    if container is not None:
        ifcopenshell.api.spatial.assign_container(ifc_file, products=[wall], relating_structure=container)
    _commit(obj)
    tool.Collector.assign(obj, should_clean_users_collection=True)
    return wall


def create(points_m, z_m: float, name: str, settings: dict, container=None, split: bool = True):
    """Curtain walls along world points (metres, Blender), one per storey the height reaches. Returns (walls, dropped)."""
    ifc_file = tool.Ifc.get()
    pts, closed = logic.clean_path([(x * 1000, y * 1000) for x, y in points_m], False)
    angle = math.atan2(pts[1][1] - pts[0][1], pts[1][0] - pts[0][0])
    base = Matrix.Translation((pts[0][0] / 1000, pts[0][1] / 1000, z_m)) @ Matrix.Rotation(angle, 4, "Z")
    c, s = math.cos(angle), math.sin(angle)
    local = []
    for x, y in pts:
        dx, dy = x - pts[0][0], y - pts[0][1]
        local.append([round(dx * c + dy * s, 3), round(-dx * s + dy * c, 3)])
    data = {"version": 2, "settings": settings, "path": local, "closed": closed, "cells": [], "split": split}
    layout_of(data)  # raises before anything is made
    container = container or tool.Root.get_default_container()
    height = float(settings["height"])
    pieces = storey_pieces(container, z_m, height) if split else [(container, 0.0, height)]
    plans = []
    for storey, z0, z1 in pieces:  # every storey gets the same rows, from its own floor up
        piece = dict(data, settings=dict(settings, height=z1 - z0))
        layout_of(piece)
        plans.append((storey, Matrix.Translation((0, 0, z0 / 1000)) @ base, piece))
    walls, dropped = [], []
    for storey, matrix, piece in plans:
        walls.append(_add_wall(ifc_file, name, matrix, storey))
        dropped += rebuild(walls[-1], piece)
    return walls, dropped


def resize(wall, data: dict) -> tuple[list, list[str], list[str]]:
    """`rebuild` for new settings that may reach the next storey: what stands above its level becomes a wall of its own
    there. Returns (the new walls, dropped, notes for the user)."""
    height = float(data["settings"]["height"])
    base = tool.Ifc.get_object(wall).matrix_world.copy()
    container = ifcopenshell.util.element.get_container(wall)
    pieces = [(container, 0.0, height)]
    if data.get("split", True):
        pieces = storey_pieces(container, base.translation.z, height)
    if len(pieces) == 1:
        return [], rebuild(wall, data), []
    first = dict(data, settings=dict(data["settings"], height=pieces[0][2]))
    plans, notes = [], []
    others = [w for w in tool.Ifc.get().by_type("IfcCurtainWall") if w != wall]
    for storey, z0, z1 in pieces[1:]:
        matrix = Matrix.Translation((0, 0, z0 / 1000)) @ base
        piece = dict(data, settings=dict(data["settings"], height=z1 - z0), cells=[])
        layout_of(piece)
        if any(_same_place(w, matrix, piece) for w in others):
            notes.append(f"A curtain wall already stands above it on {storey.Name}; that one is unchanged")
            break
        plans.append((storey, matrix, piece))
    dropped = rebuild(wall, first)
    new = []
    for storey, matrix, piece in plans:
        new.append(_add_wall(tool.Ifc.get(), wall.Name, matrix, storey))
        rebuild(new[-1], piece)
    return new, dropped, notes


def convert(wall) -> tuple[list, list[str]]:
    """An old wall of loose parts becomes one object per storey, with the same grid, panels, doors and windows (which
    keep their GlobalId). Returns (all its walls, dropped)."""
    data = data_of(wall)
    if data is None:
        raise logic.LayoutError("This curtain wall's settings can't be read.")
    _check_loaded(wall)
    layout = layout_of(data)
    obj = tool.Ifc.get_object(wall)
    if obj.get("bim_block_role"):
        raise logic.LayoutError("This curtain wall is in a block. Dissolve the block before converting the wall.")
    base = obj.matrix_world.copy()
    pieces = storey_pieces(ifcopenshell.util.element.get_container(wall), base.translation.z, layout.h)
    if len(pieces) == 1:
        return [wall], rebuild(wall, data, force=True)
    plans = [cut_data(data, z0, z1) for _, z0, z1 in pieces]
    layouts = [layout_of(p) for p in plans]
    ifc_file = tool.Ifc.get()
    old_parts = {p.key: p for p in layout.parts}
    elements = _release_parts(ifc_file, wall, ifcopenshell.util.element.get_container(wall))
    _as_mesh_object(wall, obj)
    # Doors and windows follow to the piece they now stand in
    adopt = [{} for _ in pieces]
    for key, element in elements.items():
        old = old_parts.get(key)
        for index, ((_, z0, _z1), piece) in enumerate(zip(pieces, layouts)):
            for part in piece.parts if old is not None else ():
                if (
                    part.kind == old.kind
                    and part.kind in OPENINGS
                    and part.seg == old.seg
                    and part.s0 < (old.s0 + old.s1) / 2 < part.s1
                    and part.z0 + z0 < (old.z0 + old.z1) / 2 < part.z1 + z0
                ):
                    adopt[index][part.key] = element
    taken = {e.id() for found in adopt for e in found.values()}
    for element in elements.values():
        if element.id() not in taken:
            _remove(ifc_file, element)
    walls, dropped = [wall], []
    for (storey, z0, _), piece, found in zip(pieces, plans, adopt):
        target = wall
        if z0:
            target = _add_wall(ifc_file, wall.Name, Matrix.Translation((0, 0, z0 / 1000)) @ base, storey)
            walls.append(target)
        if found and storey is not None:
            ifcopenshell.api.spatial.assign_container(
                ifc_file, products=list(found.values()), relating_structure=storey
            )
        for key, element in found.items():
            _set_pset(ifc_file, element, PART_PSET, {"Nyckel": key})
        dropped += rebuild(target, piece, force=True, adopt=found)
        for element in found.values():
            tool.Collector.assign(tool.Ifc.get_object(element), should_clean_users_collection=True)
    return walls, dropped


# ---------------------------------------------------------------- whole walls


def with_parts(objects) -> list:
    """The objects, plus the doors and windows (old walls: every part) of the curtain walls (made by this tool) among
    them. For Bonsai's Delete and Blocks."""
    out = list(objects)
    seen = {o.name for o in out}
    for obj in list(out):
        element = tool.Ifc.get_entity(obj)
        if element is None or not element.is_a("IfcCurtainWall") or data_of(element) is None:
            continue
        for part in [*parts_of(element).values(), *ifcopenshell.util.element.get_parts(element)]:
            part_obj = tool.Ifc.get_object(part)
            if part_obj is not None and part_obj.name not in seen:
                seen.add(part_obj.name)
                out.append(part_obj)
    return out


def before_delete(objects) -> list:
    """What Bonsai's Delete is to remove. A door or window deleted on its own leaves its panel as glass; without this
    the wall would keep a hole, and the door would be back at the next change."""
    objects = with_parts(objects)
    order = [o.name for o in objects]
    names = set(order)
    walls: dict = {}
    for obj in objects:
        element = tool.Ifc.get_entity(obj)
        host = host_of(element) if element is not None and is_own_filling(element) else None
        host_obj = tool.Ifc.get_object(host) if host is not None else None
        if host_obj is not None and host_obj.name not in names and not host_obj.get("bim_block_role"):
            walls.setdefault(host.id(), (host, {}))[1][key_of(element)] = obj.name
    for host, keys in walls.values():
        try:
            data = data_of(host)
            cells = layout_of(data).with_kind(list(keys), "GLASS")
            rebuild(host, dict(data, cells=cells))
        except logic.LayoutError as error:
            print(f"{host.Name}: {error}")
            continue
        order = [n for n in order if n not in keys.values()]
    return [bpy.data.objects[n] for n in order if n in bpy.data.objects]


def remove(wall) -> bool:
    ifc_file = tool.Ifc.get()
    for part in list(parts_of(wall).values()):
        _remove(ifc_file, part)
    if ifcopenshell.util.element.get_parts(wall):  # parts added by hand keep an old wall's assembly
        return False
    for rel in list(wall.HasOpenings or ()):  # openings made by hand; what fills them stays as a free element
        _remove_opening(ifc_file, rel.RelatedOpeningElement)
    _remove(ifc_file, wall)
    return True
