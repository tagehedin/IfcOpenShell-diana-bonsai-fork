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

import bonsai.core.type
import bonsai.tool as tool
from bonsai.bim.module.layered_type import logic
from bonsai.bim.module.material import material_styles
from bonsai.bim.module.model import window_leaves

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
# where the posts and rails of a window stand: the middle of each, from its left end and its lower edge, seen from outside
POSTS, RAILS = ("post_1", "post_2"), ("rail_1", "rail_2")


OFFSETS = dict(
    zip(
        POSTS + RAILS,
        ("first_mullion_offset", "second_mullion_offset", "first_transom_offset", "second_transom_offset"),
    )
)  # in Bonsai's settings


def _material_names(self, context, text):  # not a lambda: Blender reads these lines as text and would not find tool
    return sorted({m.Name for m in tool.Ifc.get().by_type("IfcMaterial") if m.Name})


def _follow(self, context):
    """The lights below show what the choice means for the panes the window has."""
    if self.opens == "OUTER" and not window_leaves.has_two_sides(self.window):
        self.opens = "LEFT"  # one light beside no other can only hang on one of its sides; this comes back here
    elif self.opens != "EACH":
        for i, light in enumerate(window_leaves.preset(self.window, self.opens)):
            setattr(self, f"light_{i}", light)


def _even(p) -> dict[str, float]:
    """Where the posts and rails stand when all panes are alike: only those that this kind of window has."""
    wide, high = window_leaves.grid(p.window)
    at = {key: p.width * (i + 1) / wide for i, key in enumerate(POSTS[: wide - 1])}
    return at | {key: p.height * (i + 1) / high for i, key in enumerate(RAILS[: high - 1])}


def _share(self, context):
    """Panes that are alike stay alike in another size. What somebody has set in millimetres stays where it is."""
    for key, at in _even(self).items():
        if getattr(self, f"{key}_is_even"):
            setattr(self, key, at)


def _place(key: str):
    def update(self, context):
        now = getattr(self, key)
        setattr(self, f"{key}_is_even", abs(now - _even(self).get(key, now)) < 0.5)

    return update


def _kind(self, context):
    _follow(self, context)
    _make_even(self)


def _make_even(p) -> None:
    for key in POSTS + RAILS:
        setattr(p, f"{key}_is_even", True)
    _share(p, None)


def _post(name: str, key: str, start: str):
    return bpy.props.FloatProperty(
        name=name,
        min=1,
        max=20000,
        precision=0,
        step=1000,
        update=_place(key),
        description=f"Where its middle stands, in mm from the window's {start}",
    )


class ForkNewOpeningProps(bpy.types.PropertyGroup):
    has_size: bpy.props.BoolProperty()  # its shape is one of Bonsai's, which can be changed here
    door: bpy.props.EnumProperty(name="Kind", items=[d[:3] for d in DOORS])
    window: bpy.props.EnumProperty(name="Panes", items=WINDOWS, update=_kind)
    opens: bpy.props.EnumProperty(name="Opens", items=window_leaves.PRESETS, update=_follow)
    way: bpy.props.EnumProperty(name="Opens", items=window_leaves.WAYS)
    light_0: bpy.props.EnumProperty(name="First Light", items=[k[:3] for k in window_leaves.KINDS])
    light_1: bpy.props.EnumProperty(name="Second Light", items=[k[:3] for k in window_leaves.KINDS])
    light_2: bpy.props.EnumProperty(name="Third Light", items=[k[:3] for k in window_leaves.KINDS])
    opening_is_known: bpy.props.BoolProperty()  # an old window that nobody has said anything about stays so
    width: bpy.props.FloatProperty(
        name="Width (mm)", default=900, min=100, max=20000, precision=0, step=1000, update=_share
    )
    height: bpy.props.FloatProperty(
        name="Height (mm)", default=2100, min=100, max=20000, precision=0, step=1000, update=_share
    )
    post_1: _post("Post 1", "post_1", "left end, seen from outside")
    post_2: _post("Post 2", "post_2", "left end, seen from outside")
    rail_1: _post("Rail 1", "rail_1", "lower edge")
    rail_2: _post("Rail 2", "rail_2", "lower edge")
    post_1_is_even: bpy.props.BoolProperty(default=True)
    post_2_is_even: bpy.props.BoolProperty(default=True)
    rail_1_is_even: bpy.props.BoolProperty(default=True)
    rail_2_is_even: bpy.props.BoolProperty(default=True)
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


def _opening() -> window_leaves.Opening:
    p = props()
    lights = tuple(getattr(p, f"light_{i}") for i in range(window_leaves.count(p.window)))
    return window_leaves.Opening(lights, p.way == "OUT")


def _state() -> str:
    p = props()
    sizes = [round(getattr(p, key), 2) for key in ("width", "height", "depth", "arch", "jamb", "casing", *GLASS)]
    places = [round(getattr(p, key), 1) for key in _even(p)]
    return repr((p.door, p.window, _opening(), p.leaf, sizes, places, p.frame.strip()))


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
    p.opens, p.way, p.opening_is_known = "FIXED", "IN", is_new
    _make_even(p)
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
            for key in _even(p):
                setattr(p, key, getattr(now, OFFSETS[key]) * 1000)
            if opening := window_leaves.of(now):
                p.opens, p.way = window_leaves.preset_of(p.window, opening.lights), now.opens
                for i, light in enumerate(opening.lights):
                    setattr(p, f"light_{i}", light)
                p.opening_is_known = True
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
        row = box.row(align=True)  # always there, greyed when the window has no such post
        has = _even(p)
        for key in POSTS + RAILS:
            part = row.row(align=True)
            part.enabled = key in has
            part.prop(p, key)
        box.prop(p, "arch")
        _draw_opening(box, p)
    if tool.Ifc.get_schema() != "IFC2X3":  # has no material for each part
        row = box.row(align=True)
        row.prop(p, "frame", icon="MATERIAL", placeholder="White paint, or what the name says")
        if (name := p.frame.strip()) and name not in _material_names(None, None, ""):
            new = row.row()  # Enter in the list keeps what is typed, be it half a name
            new.ui_units_x = 6
            new.label(text="A new material", icon="ADD")


def _draw_opening(box, p) -> None:
    """How the window opens. The rows are always there, so that nothing moves under the mouse."""
    box.label(text="Opens, seen from outside")
    row = box.row(align=True)
    for name, *_ in window_leaves.PRESETS:
        part = row.row(align=True)
        part.enabled = name != "OUTER" or window_leaves.has_two_sides(p.window)
        part.prop_enum(p, "opens", name)
    row = box.row(align=True)
    row.enabled = p.opens == "EACH"
    for i, name in enumerate(window_leaves.light_names(p.window)):
        part = row.column(align=True)
        part.label(text=name)
        part.prop(p, f"light_{i}", text="")
    row = box.row(align=True)
    row.enabled = _opening().opens
    row.prop(p, "way", expand=True)


def _places(p, is_twin: bool) -> dict[str, float]:
    """Where the posts and rails stand, in order. In the mirror twin the posts count from the other end."""
    places = {}
    for keys, whole in ((POSTS, p.width), (RAILS, p.height)):
        here = sorted(min(max(getattr(p, key), 1), whole - 1) for key in keys if key in _even(p))
        if is_twin and keys is POSTS:
            here = [whole - at for at in reversed(here)]
        places |= zip(keys, here)
    return places


def _divide(now, p, is_twin: bool) -> None:
    for key, at in _places(p, is_twin).items():
        if abs(getattr(now, OFFSETS[key]) * 1000 - at) > 0.05:
            setattr(now, OFFSETS[key], at / 1000)


def twin_of(thing: str, element_type):
    """The same door or window hung on its other side is a type of its own in the file, but for the user it is the same
    one."""
    from bonsai.bim.module.model import door_hinge

    return door_hinge.find_twin(element_type) if thing in PSETS else None


def write_twin(thing: str, element_type, twin, context) -> None:
    """What was written to the type, in a mirror. A window that is alike on both sides now, fixed or opening from both,
    needs no twin: the twin's windows get the type itself. The Edit window has promised that they change too."""
    if write(thing, twin, context, is_twin=True) or thing != "WINDOW":
        return
    active, selected = context.view_layer.objects.active, list(context.selected_objects)
    for element in ifcopenshell.util.element.get_types(twin):
        bonsai.core.type.assign_type(tool.Ifc, tool.Model, tool.Type, element=element, type=element_type)
    for obj in context.selected_objects:
        obj.select_set(False)
    for obj in selected:
        obj.select_set(True)
    context.view_layer.objects.active = active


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
        else:
            kind, opening = p.window, _opening()
            if is_twin:
                kind, lights = window_leaves.mirrored_lights(p.window, opening.lights)
                here, there = _places(p, False), _places(p, True)
                if (kind, lights) == (p.window, opening.lights) and all(abs(here[k] - there[k]) < 0.5 for k in here):
                    return False  # alike on both sides now: see write_twin
                opening = opening._replace(lights=lights)
            if now.window_type != kind:
                now.window_type = kind
            if p.opening_is_known or opening.opens:
                window_leaves.give(now, opening)
        if thing == "WINDOW":
            now.arch_rise = min(p.arch, p.width / 2, p.height) / 1000
        now.overall_width, now.overall_height, now.lining_depth = width, height, p.depth / 1000
        if thing == "WINDOW":
            _divide(now, p, is_twin)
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
