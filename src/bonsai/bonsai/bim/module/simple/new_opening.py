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

"""Shape, size and frame of a door or window type, a part of the New Type and Edit window (fork).

The shapes are Bonsai's own parametric doors and windows, so everything that works on those works on these."""

from __future__ import annotations

import bpy
import ifcopenshell.api.root
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.layered_type import logic
from bonsai.bim.module.material import material_styles

PSETS = {"DOOR": "BBIM_Door", "WINDOW": "BBIM_Window"}
DOORS = (  # key, name, about, Bonsai's kinds: hinges or slide to the left and to the right
    ("HINGED", "Hinged", "One leaf. Swap Hinges on the door's card", "SINGLE_SWING_LEFT", "SINGLE_SWING_RIGHT"),
    ("DOUBLE", "Double", "Two leaves", "DOUBLE_DOOR_SINGLE_SWING", ""),
    ("SLIDING", "Sliding", "One leaf that slides", "SLIDING_TO_LEFT", "SLIDING_TO_RIGHT"),
    ("DOUBLE_SLIDING", "Double Sliding", "Two leaves that slide apart", "DOUBLE_DOOR_SLIDING", ""),
    ("BOTH_WAYS", "Both Ways", "One leaf that swings in and out", "DOUBLE_SWING_LEFT", "DOUBLE_SWING_RIGHT"),
)
WINDOWS = (
    ("SINGLE_PANEL", "One Pane", ""),
    ("DOUBLE_PANEL_VERTICAL", "Two Beside", "Two panes beside each other"),
    ("DOUBLE_PANEL_HORIZONTAL", "Two Above", "One pane above the other"),
    ("TRIPLE_PANEL_VERTICAL", "Three Beside", "Three panes beside each other"),
    ("TRIPLE_PANEL_HORIZONTAL", "Three Above", "Three panes above each other"),
    ("TRIPLE_PANEL_BOTTOM", "Wide Below", "Two panes above a wide one"),
    ("TRIPLE_PANEL_TOP", "Wide Above", "Two panes below a wide one"),
    ("TRIPLE_PANEL_LEFT", "High Left", "Two panes beside a high one on the left"),
    ("TRIPLE_PANEL_RIGHT", "High Right", "Two panes beside a high one on the right"),
)
LEAVES = (
    ("BOARD", "Board", "A leaf without glass"),
    ("ONE", "Glass", "One pane of glass in the leaf"),
    ("TWO", "Two Panes", "Glass above and below a rail"),
)
GLASS = ("glass_frame", "glass_below", "glass_rail", "cover_above")  # as in Bonsai's settings, there in metres
SIZES = {"DOOR": (900.0, 2100.0), "WINDOW": (1200.0, 1200.0)}
# where the posts and rails stand, as parts of the whole
HALVES, THIRDS = (0.5, 0.0), (1 / 3, 2 / 3)


def _material_names(self, context, text):  # not a lambda: Blender reads these lines as text and would not find tool
    return sorted({m.Name for m in tool.Ifc.get().by_type("IfcMaterial") if m.Name})


class ForkNewOpeningProps(bpy.types.PropertyGroup):
    has_size: bpy.props.BoolProperty()  # its shape is one of Bonsai's, which can be changed here
    door: bpy.props.EnumProperty(name="Kind", items=[d[:3] for d in DOORS])
    window: bpy.props.EnumProperty(name="Panes", items=WINDOWS)
    width: bpy.props.FloatProperty(name="Width (mm)", default=900, min=100, max=20000, precision=0, step=1000)
    height: bpy.props.FloatProperty(name="Height (mm)", default=2100, min=100, max=20000, precision=0, step=1000)
    depth: bpy.props.FloatProperty(
        name="Frame Depth (mm)", default=100, min=10, max=1000, precision=0, step=1000, description="Into the wall"
    )
    jamb: bpy.props.FloatProperty(
        name="Frame Width (mm)",
        default=50,
        min=5,
        max=1000,
        precision=1,
        step=500,
        description="Of the frame on each side, from the edge of the hole. The leaf fills what is between",
    )
    casing: bpy.props.FloatProperty(
        name="Casing (mm)",
        default=75,
        min=0,
        max=500,
        precision=0,
        step=1000,
        description="Width of the boards on the wall round the frame, when the frame is flush with the wall. 0: none",
    )
    leaf: bpy.props.EnumProperty(name="Leaf", items=LEAVES)
    glass_frame: bpy.props.FloatProperty(
        name="Around (mm)", default=100, min=1, max=2000, precision=0, step=1000, description="The leaf round its glass"
    )
    glass_below: bpy.props.FloatProperty(
        name="Below (mm)",
        default=0,
        min=0,
        max=3000,
        precision=0,
        step=1000,
        description="Height of the leaf below its glass. 0: as round the rest",
    )
    glass_rail: bpy.props.FloatProperty(
        name="Rail at (mm)",
        default=800,
        min=0,
        max=3000,
        precision=0,
        step=1000,
        description="Height of the rail between the panes, from the leaf's lower edge",
    )
    cover_above: bpy.props.FloatProperty(
        name="Plate Above (mm)",
        default=0,
        min=0,
        max=5000,
        precision=0,
        step=1000,
        description="A plate above the door's frame, where the hole is higher than the door. A part of the height",
    )
    arch: bpy.props.FloatProperty(
        name="Arched Top (mm)",
        default=0,
        min=0,
        max=10000,
        precision=0,
        step=1000,
        description="Height of the curved top, a part of the height. 0: straight. Half the width: a half circle",
    )
    frame: bpy.props.StringProperty(
        name="Frame",
        description="Material of the frame and the leaf. Empty: what the type's name says, else white paint",
        search=_material_names,
        search_options={"SUGGESTION"},
    )
    was: bpy.props.StringProperty()


def props() -> ForkNewOpeningProps:
    return bpy.context.window_manager.fork_new_opening


def _state() -> str:
    p = props()
    sizes = [round(getattr(p, key), 2) for key in ("width", "height", "depth", "arch", "jamb", "casing", *GLASS)]
    return repr((p.door, p.window, p.leaf, sizes, p.frame.strip()))


def _settings(thing: str, obj):
    return tool.Model.get_door_props(obj) if thing == "DOOR" else tool.Model.get_window_props(obj)


def _mixin(thing: str):
    from bonsai.bim.module.model import door, window

    return door._DoorEditMixin if thing == "DOOR" else window._WindowEditMixin


def _read(thing: str, element_type, obj):
    """Bonsai's settings of the type, up to date with the file and without the live preview."""
    found = _settings(thing, obj)
    _mixin(thing)._enable_one(obj)
    found.is_editing = False
    return found


def start(thing: str, element_type, is_new: bool) -> None:
    """Show what the type has, or for a new one what the chosen type has."""
    p = props()
    p.width, p.height, p.depth, p.arch, p.frame = *SIZES[thing], 100.0, 0.0, ""
    p.leaf, p.jamb, p.casing = "BOARD", 50.0, 75.0
    p.glass_frame, p.glass_below, p.glass_rail, p.cover_above = 100.0, 0.0, 800.0, 0.0
    p.has_size = is_new
    obj = tool.Ifc.get_object(element_type) if element_type is not None else None
    if obj is not None and ifcopenshell.util.element.get_pset(element_type, PSETS[thing], "Data"):
        with bpy.context.temp_override(active_object=obj):
            now = _read(thing, element_type, obj)
        p.has_size = True
        p.width, p.height, p.depth = now.overall_width * 1000, now.overall_height * 1000, now.lining_depth * 1000
        if thing == "DOOR":
            p.door = next(d[0] for d in DOORS if now.door_type in d[3:])
            p.jamb, p.cover_above = now.lining_thickness * 1000, now.cover_above * 1000
            p.casing = now.casing_thickness * 1000
            if now.glass_frame > 0:
                p.leaf = "TWO" if now.glass_rail > 0 else "ONE"
                p.glass_frame, p.glass_below = now.glass_frame * 1000, now.glass_below * 1000
                p.glass_rail = now.glass_rail * 1000 or p.glass_rail
        else:
            p.window, p.arch = now.window_type, now.arch_rise * 1000
        if now.framing_material not in ("", "0"):
            p.frame = tool.Ifc.get().by_id(int(now.framing_material)).Name or ""
    p.was = _state()


def size_text() -> str:
    """9x21, as the marks count: in modules of 100 mm. The hole for a 9 is 910: a module and 10 mm to work with."""
    p = props()
    modules = [round(mm / 100) if 0 <= mm - 100 * round(mm / 100) <= 10 else mm / 100 for mm in (p.width, p.height)]
    return f"{modules[0]:g}x{modules[1]:g}"


def draw(layout, thing: str) -> None:
    p = props()
    if not p.has_size:
        layout.label(text="This type has a shape of its own: its size can't be changed here")
        return
    box = layout.box().column()
    columns = 5 if thing == "DOOR" else 3
    grid = box.grid_flow(row_major=True, columns=columns, even_columns=True, align=True)
    grid.prop(p, "door" if thing == "DOOR" else "window", expand=True)
    row = box.row(align=True)
    for key in ("width", "height", "depth"):
        row.prop(p, key)
    if thing == "DOOR":
        row = box.row(align=True)
        row.prop(p, "jamb")
        row.prop(p, "casing")
        row.prop(p, "cover_above")
        row = box.row(align=True)
        row.prop(p, "leaf", expand=True)
        row = box.row(align=True)  # always there: a window that grows moves the other fields from under the mouse
        for key, kinds in (("glass_frame", "ONE TWO"), ("glass_below", "ONE TWO"), ("glass_rail", "TWO")):
            part = row.row(align=True)
            part.enabled = p.leaf in kinds.split()
            part.prop(p, key)
    if thing == "WINDOW":
        box.prop(p, "arch")
    if tool.Ifc.get_schema() != "IFC2X3":  # has no material for each part
        row = box.row(align=True)
        row.prop(p, "frame", icon="MATERIAL", placeholder="White paint, or what the name says")
        if (name := p.frame.strip()) and name not in _material_names(None, None, ""):
            new = row.row()  # Enter in the list keeps what is typed, be it half a name
            new.ui_units_x = 6
            new.label(text="A new material", icon="ADD")


def _divide(now, width: float, height: float) -> None:
    """Panes of equal size: Bonsai's own places are for one certain window."""
    kind = now.window_type
    beside = THIRDS if kind == "TRIPLE_PANEL_VERTICAL" else HALVES
    above = THIRDS if kind == "TRIPLE_PANEL_HORIZONTAL" else HALVES
    if kind not in ("SINGLE_PANEL", "DOUBLE_PANEL_HORIZONTAL", "TRIPLE_PANEL_HORIZONTAL"):
        now.first_mullion_offset, now.second_mullion_offset = (part * width for part in beside)
    if kind not in ("SINGLE_PANEL", "DOUBLE_PANEL_VERTICAL", "TRIPLE_PANEL_VERTICAL"):
        now.first_transom_offset, now.second_transom_offset = (part * height for part in above)


def twin_of(thing: str, element_type):
    """The same door hung on its other side is a type of its own in the file, but for the user it is the same door."""
    from bonsai.bim.module.model import door_hinge

    data = door_hinge.data_of(element_type) if thing == "DOOR" else None
    return door_hinge.find_twin(element_type) if data and door_hinge.other_side(data["door_type"]) else None


def write(thing: str, element_type, context, is_twin: bool = False) -> bool:
    """The type and all that have it get the size and shape in the window."""
    from bonsai.bim.module.model.data import AuthoringData

    p, obj = props(), tool.Ifc.get_object(element_type)
    if not p.has_size or obj is None or _state() == p.was:
        return False
    ifc_file = tool.Ifc.get()
    with context.temp_override(active_object=obj, selected_objects=[obj]):
        now = _read(thing, element_type, obj)
        width, height = p.width / 1000, p.height / 1000
        resized = abs(now.overall_width - width) > 1e-6 or abs(now.overall_height - height) > 1e-6
        if thing == "DOOR":
            kinds = next(d[3:] for d in DOORS if d[0] == p.door)
            if is_twin:
                if not kinds[1]:  # nothing to the left or right any more: the twin stays what it was
                    return False
                kinds = kinds[::-1]
            if now.door_type not in kinds:
                now.door_type = kinds[0]
            if abs(now.lining_thickness - p.jamb / 1000) > 1e-5:  # the leaf stands inside the frame asked for
                now.lining_thickness = now.lining_to_panel_offset_x = p.jamb / 1000
            now.casing_thickness = p.casing / 1000
            now.cover_above = min(p.cover_above, p.height / 2) / 1000
            glass = p.leaf != "BOARD"
            now.glass_frame, now.glass_below = (p.glass_frame / 1000, p.glass_below / 1000) if glass else (0.0, 0.0)
            now.glass_rail = p.glass_rail / 1000 if p.leaf == "TWO" else 0.0
        elif now.window_type != p.window or resized:
            if now.window_type != p.window:
                now.window_type = p.window
            _divide(now, width, height)
        if thing == "WINDOW":
            now.arch_rise = min(p.arch, p.width / 2, p.height) / 1000
        now.overall_width, now.overall_height, now.lining_depth = width, height, p.depth / 1000
        if (name := p.frame.strip()) and ifc_file.schema != "IFC2X3":
            material = logic.get_material(ifc_file, name)
            material_styles.ensure_style(ifc_file, material)
            AuthoringData.is_loaded = False  # the list of materials to choose from
            now.lining_material = now.framing_material = str(material.id())
        _mixin(thing)._finish_one(obj, context)
    return True


def make(thing: str, name: str, context):
    """A new type of the window's size."""
    from . import build

    ifc_file, of_class = tool.Ifc.get(), build.class_of(thing)
    predefined = thing if ifc_file.schema != "IFC2X3" else None
    element_type = ifcopenshell.api.root.create_entity(
        ifc_file, ifc_class=of_class, name=name, predefined_type=predefined
    )
    obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    tool.Ifc.link(element_type, obj)
    tool.Collector.assign(obj)
    tool.Root.set_object_name(obj, element_type)
    with context.temp_override(active_object=obj, selected_objects=[obj]):
        (bpy.ops.bim.add_door if thing == "DOOR" else bpy.ops.bim.add_window)()
    props().was = ""
    write(thing, element_type, context)
    return element_type


def register() -> None:
    bpy.types.WindowManager.fork_new_opening = bpy.props.PointerProperty(type=ForkNewOpeningProps)


def unregister() -> None:
    del bpy.types.WindowManager.fork_new_opening
