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

"""The card beside the object that is clicked: what is done to it most with the tool that is in hand. With Explore it is
looked at, measured and hidden, with a tool that builds it is changed.

To add or take away a choice, change CARDS, or EXPLORING for Explore. A new kind of choice is one line in ITEMS and the functions it names.
"""

import ast
import math
import operator
import re
import time
from collections.abc import Callable
from typing import Any, NamedTuple, Optional

import bpy
import bpy_extras.view3d_utils
import ifcopenshell.util.element
import ifcopenshell.util.representation
import ifcopenshell.util.type
import ifcopenshell.util.unit
from mathutils import Vector

import bonsai.tool as tool

from . import build, explore_menu

NUMBER = "NUMBER"  # a length: a click opens it for typing
CHOICE = "CHOICE"  # a text: a click does something about it
FACT = "FACT"  # only shown
BUTTON = "BUTTON"


class Item(NamedTuple):
    label: str
    kind: str
    read: Optional[Callable[[bpy.types.Object, Any], Any]]  # metres or a text; None: not for this object
    do: Optional[Callable] = None  # NUMBER: (metres), the others: ()


# --- reading ---------------------------------------------------------------------------------------------------


def _unit() -> float:
    return ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())


def _extrusion(element):
    body = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
    return tool.Model.get_extrusion(body) if body else None


def _wall_length(obj, element) -> float | None:
    from bonsai.bim.module.model import curved_wall

    if tool.Model.get_usage_type(element) != "LAYER2" or curved_wall.is_curved(element):
        return None
    start, end = tool.Model.get_wall_axis(obj)["reference"]
    return (end - start).length


def _wall_height(obj, element) -> float | None:
    if tool.Model.get_usage_type(element) != "LAYER2" or not (extrusion := _extrusion(element)):
        return None
    _x, y, z = extrusion.ExtrudedDirection.DirectionRatios
    return abs(extrusion.Depth * _unit() * math.cos(math.atan2(y, z)))


def _profile_length(obj, element) -> float | None:
    if tool.Model.get_usage_type(element) != "PROFILE" or not (extrusion := _extrusion(element)):
        return None
    return extrusion.Depth * _unit()


def _thickness(obj, element) -> float | None:
    if tool.Model.get_usage_type(element) != "LAYER3":
        return None
    return tool.Model.get_material_layer_parameters(element)["thickness"] or None


def _size(obj, element) -> str | None:
    width, height = element.OverallWidth, element.OverallHeight
    return f"{width * _unit() * 1000:.0f} x {height * _unit() * 1000:.0f}" if width and height else None


def _in_curtain_wall(element) -> bool:
    from bonsai.bim.module.curtain_wall import builder

    return builder.is_own_filling(element)


def _type_name(obj, element) -> str | None:
    if _in_curtain_wall(element) or not _types_for(element):
        return None
    of_type = ifcopenshell.util.element.get_type(element)
    return (of_type.Name or "Unnamed") if of_type else "None"


def _types_for(element) -> list:
    if of_type := ifcopenshell.util.element.get_type(element):
        return tool.Ifc.get().by_type(of_type.is_a())
    found = {}
    for name in ifcopenshell.util.type.get_applicable_types(element.is_a(), tool.Ifc.get_schema()):
        found.update({t.id(): t for t in tool.Ifc.get().by_type(name)})
    return list(found.values())


def _fills(obj, element) -> bool | None:
    return bool(element.FillsVoids) or None


# --- doing -----------------------------------------------------------------------------------------------------
# Only the object of the card is selected when these run. True: an undo step of its own.


def _set_wall_length(metres: float) -> None:
    bpy.ops.bim.change_layer_length("EXEC_DEFAULT", True, length=metres)


def _set_wall_height(metres: float) -> None:
    bpy.ops.bim.change_extrusion_depth("EXEC_DEFAULT", True, depth=metres)


def _set_profile_length(metres: float) -> None:
    bpy.ops.bim.change_profile_depth("EXEC_DEFAULT", True, depth=metres)


def _choose_type() -> None:
    bpy.ops.bim.fork_simple_type("INVOKE_DEFAULT")


def _add_door() -> None:
    bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing="DOOR", again=False)


def _add_window() -> None:
    bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing="WINDOW", again=False)


def _flip() -> None:
    bpy.ops.bim.flip_fill("EXEC_DEFAULT", True)


def _hinges() -> None:
    bpy.ops.bim.fork_change_hinge_side("EXEC_DEFAULT", True)


def _clip() -> None:
    bpy.ops.bim.fork_simple_clip("EXEC_DEFAULT", True)


def _hide() -> None:
    bpy.ops.bim.fork_simple_hide("EXEC_DEFAULT", True)


def _hide_class() -> None:
    bpy.ops.bim.fork_simple_hide("EXEC_DEFAULT", True, whole_class=True)


def _show_only() -> None:
    bpy.ops.bim.fork_simple_hide("EXEC_DEFAULT", True, others=True)


def _show_only_class() -> None:
    bpy.ops.bim.fork_simple_hide("EXEC_DEFAULT", True, whole_class=True, others=True)


def _read() -> None:
    from bonsai.bim.module.project import hidden_list

    obj, element = subject(bpy.context)
    again = hidden_list.queried(bpy.context.scene) == element.GlobalId
    hidden_list.query(bpy.context, None if again else obj)
    tool.Blender.set_active_object(obj)  # the card stays


def _open_measuring() -> None:
    global measuring
    found = subject(bpy.context)
    measuring = "" if not found or measuring == found[1].GlobalId else found[1].GlobalId


def _measure(index: int) -> Callable:
    def do() -> None:
        found = subject(bpy.context)
        explore_menu.start(explore_menu.MEASURE, index)
        if found:  # some of the tools let go of it; the card is wanted again afterwards
            found[0].select_set(True)

    return do


def _delete() -> None:
    bpy.ops.bim.override_object_delete("EXEC_DEFAULT", True)


# --- the choices -----------------------------------------------------------------------------------------------


ITEMS = {
    "LENGTH": Item("Length", NUMBER, _wall_length, _set_wall_length),
    "HEIGHT": Item("Height", NUMBER, _wall_height, _set_wall_height),
    "COLUMN_HEIGHT": Item("Height", NUMBER, _profile_length, _set_profile_length),
    "BEAM_LENGTH": Item("Length", NUMBER, _profile_length, _set_profile_length),
    "THICKNESS": Item("Thickness", FACT, _thickness),
    "SIZE": Item("Size", FACT, _size),
    "TYPE": Item("Type", CHOICE, _type_name, _choose_type),
    "DOOR": Item("Add Door", BUTTON, None, _add_door),
    "WINDOW": Item("Add Window", BUTTON, None, _add_window),
    "FLIP": Item("Flip Side", BUTTON, _fills, _flip),
    "HINGES": Item("Hinge Side", BUTTON, None, _hinges),
    "ONLY": Item("Show Only This", BUTTON, None, _show_only),
    "ONLY_CLASS": Item("Show Only Class", BUTTON, None, _show_only_class),
    "READ": Item("Info", BUTTON, None, _read),
    "CLIP": Item("Clip Here", BUTTON, None, _clip),
    "HIDE": Item("Hide", BUTTON, None, _hide),
    "HIDE_CLASS": Item("Hide IFC Class", BUTTON, None, _hide_class),
    "MEASURE": Item("Measure", BUTTON, None, _open_measuring),
    "DELETE": Item("Delete", BUTTON, None, _delete),
}
# what Measure opens: the tools of that group in Explore
MEASURING = {
    f"MEASURE_{i}": Item(name, BUTTON, None, _measure(i))
    for i, (name, _do) in enumerate(explore_menu.MENU[explore_menu.MEASURE][2])
}
ITEMS.update(MEASURING)

# the first class that fits decides
CARDS = (
    (
        "IfcWall",
        "Wall",
        ("LENGTH", "HEIGHT", "TYPE", "DOOR", "WINDOW", "HIDE", "HIDE_CLASS", "CLIP", "DELETE", "MEASURE"),
    ),
    ("IfcDoor", "Door", ("SIZE", "TYPE", "FLIP", "HINGES", "HIDE", "HIDE_CLASS", "CLIP", "DELETE", "MEASURE")),
    ("IfcWindow", "Window", ("SIZE", "TYPE", "FLIP", "HIDE", "HIDE_CLASS", "CLIP", "DELETE", "MEASURE")),
    ("IfcSlab", "Floor", ("THICKNESS", "TYPE", "HIDE", "HIDE_CLASS", "CLIP", "DELETE", "MEASURE")),
    ("IfcColumn", "Column", ("COLUMN_HEIGHT", "TYPE", "HIDE", "HIDE_CLASS", "CLIP", "DELETE", "MEASURE")),
    ("IfcBeam", "Beam", ("BEAM_LENGTH", "TYPE", "HIDE", "HIDE_CLASS", "CLIP", "DELETE", "MEASURE")),
    ("IfcElement", "", ("TYPE", "HIDE", "HIDE_CLASS", "CLIP", "DELETE", "MEASURE")),
)

# With Explore in hand: the numbers and texts of CARDS, only to read, and these
EXPLORING = ("READ", "CLIP", "HIDE", "HIDE_CLASS", "ONLY", "ONLY_CLASS", *MEASURING)
LOOKING = ("HIDE", "HIDE_CLASS", "CLIP", "MEASURE")  # not with a tool that builds
ONLY_WITH = {"DOOR": ("WALL", "DOOR"), "WINDOW": ("WALL", "WINDOW")}  # with other tools that build these are left out

measuring: str = ""  # GlobalId of the object whose card shows the measuring tools
typing: str = ""  # the NUMBER that is open for typing
text: str = ""  # what has been typed in it
wrong: bool = False
_seen: tuple = (None, 0.0, None)


def subject(context) -> tuple[bpy.types.Object, Any] | None:
    """The one object that is selected, when it is part of the building."""
    selected = context.selected_objects
    if context.mode != "OBJECT" or len(selected) != 1 or context.active_object != selected[0]:
        return None
    element = tool.Ifc.get_entity(selected[0])
    if element is None or not element.is_a("IfcElement") or element.is_a("IfcFeatureElement"):
        return None
    return selected[0], element


def in_hand(context) -> str:
    """The thing on the bar whose tool is in hand, also when it was not taken with the bar; "" for any other tool."""
    if build.is_chosen(context, build.current):
        return build.current
    now = context.workspace.tools.from_space_view3d_mode("OBJECT", create=False)
    if now is None or now.idname.startswith("builtin."):
        return ""
    return next((thing for thing, about in build.ALL.items() if about[1] == now.idname), "")


def choices(keys: tuple, thing: str, element) -> list[tuple[str, Item]]:
    """What the card has room for with this tool in hand."""
    if thing == "EXPLORE":
        read = [(k, ITEMS[k]._replace(kind=FACT)) for k in keys if ITEMS[k].kind != BUTTON]
        return read + [(k, ITEMS[k]) for k in EXPLORING]
    if thing:
        keys = [k for k in keys if k not in LOOKING and thing in ONLY_WITH.get(k, (thing,))]
    elif measuring == element.GlobalId:
        keys = (*keys, *MEASURING)
    return [(k, ITEMS[k]) for k in keys]


def rows(obj: bpy.types.Object, element) -> tuple[str, list[tuple[str, Item, Any]]]:
    """(title, [(key, item, value)]) for the card. Read again at most five times a second while the view is turned."""
    global _seen
    thing = in_hand(bpy.context)
    what = (thing, tool.Ifc.get(), element.id(), obj.data and obj.data.name, tuple(map(tuple, obj.matrix_world)))
    if _seen[0] == what and time.monotonic() - _seen[1] < 0.2:
        return _seen[2]
    title, keys = next((title, keys) for of_class, title, keys in CARDS if element.is_a(of_class))
    found = []
    for key, item in choices(keys, thing, element):
        try:
            value = item.read(obj, element) if item.read else True
        except Exception as error:  # an unusual object: the rest of the card still works
            print(f"Simple: {item.label} of {element} can't be read: {error!r}")
            value = None
        if value is not None:
            found.append((key, item, value))
    result = (title or element.is_a()[3:], found)
    _seen = (what, time.monotonic(), result)
    return result


def forget() -> None:
    global typing, text, wrong, _seen
    typing, text, wrong, _seen = "", "", False, (None, 0.0, None)


def beside(context, obj) -> tuple[float, float] | None:
    """Where the object ends to the right on the screen, and its middle height; None when it is out of sight."""
    region, view = context.region, context.region_data
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    seen = [bpy_extras.view3d_utils.location_3d_to_region_2d(region, view, c) for c in corners]
    seen = [p for p in seen if p]
    if not seen:
        return None
    x0, x1 = min(p.x for p in seen), max(p.x for p in seen)
    y0, y1 = min(p.y for p in seen), max(p.y for p in seen)
    if x1 < 0 or x0 > region.width or y1 < 0 or y0 > region.height:
        return None
    return x1, (max(y0, 0) + min(y1, region.height)) / 2


def do(context, key: str) -> None:
    global _seen
    item = ITEMS[key]
    if item.kind == NUMBER:
        bpy.ops.bim.fork_simple_number("INVOKE_DEFAULT", key=key)
    elif item.do:
        item.do()
    _seen = (None, 0.0, None)


# --- operators -------------------------------------------------------------------------------------------------


def metres(written: str, least: float = 0.001) -> float | None:
    """1200, 1,2 m or 2400/2: millimetres when nothing else is said."""

    def value(node) -> float:
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return -value(node.operand) if isinstance(node.op, ast.USub) else value(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _MATHS:
            return _MATHS[type(node.op)](value(node.left), value(node.right))
        raise ValueError

    written = re.sub(r"(?<=\d)\s+(?=\d)", "", written)  # 3 500
    millimetres = re.sub(
        r"(\d*\.?\d+|\d+\.)\s*(mm|m)", lambda m: m[1] if m[2] == "mm" else f"({m[1]}*1000)", written.replace(",", ".")
    )
    try:
        found = value(ast.parse(millimetres.strip(), mode="eval").body) / 1000
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, RecursionError):
        return None
    return found if least <= found <= 10000 else None


_MATHS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


class Number(bpy.types.Operator):
    bl_idname = "bim.fork_simple_number"
    bl_label = "Type a Length"
    bl_options = {"INTERNAL"}

    key: bpy.props.StringProperty(options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == "VIEW_3D" and subject(context) is not None

    def invoke(self, context, event):
        self.area = context.area
        self.guid = subject(context)[1].GlobalId
        self.open(self.key)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def open(self, key: str) -> None:
        global typing, text, wrong
        typing, text, wrong = key, "", False
        self.area.tag_redraw()

    def apply(self) -> bool:
        """What was typed is used. Nothing typed: nothing changes."""
        global wrong
        if text:
            typed = metres(text)
            wrong = typed is None
            if wrong:
                return False
            ITEMS[typing].do(typed)
            _forget_values()
        return True

    def end(self, context):
        forget()
        self.area.tag_redraw()
        return {"FINISHED"}

    def cancel(self, context):  # Blender ends it: another file, the window closed
        forget()

    def modal(self, context, event):
        global text, wrong
        now = subject(context)
        if now is None or now[1].GlobalId != self.guid:
            return self.end(context)
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TIMER", "MOUSEMOVE"}:
            return {"PASS_THROUGH"}
        if event.value != "PRESS":
            return {"RUNNING_MODAL"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            return self.end(context)
        if event.type in {"RET", "NUMPAD_ENTER", "LEFTMOUSE"}:
            if not self.apply():
                return {"RUNNING_MODAL"}
            from . import overlay

            action = overlay.action_at(context, event) if event.type == "LEFTMOUSE" else None
            if action and action[0] == "card" and ITEMS[action[1]].kind == NUMBER:
                self.open(action[1])  # a click on another number goes on there
                return {"RUNNING_MODAL"}
            return self.end(context)
        if event.type == "TAB":
            if self.apply() and (after := subject(context)):
                numbers = [key for key, item, _value in rows(*after)[1] if item.kind == NUMBER]
                if typing in numbers:
                    self.open(numbers[(numbers.index(typing) + (-1 if event.shift else 1)) % len(numbers)])
        elif event.type == "BACK_SPACE":
            text, wrong = text[:-1], False
        elif event.ascii and (event.ascii in "0123456789.,+-*/() m"):
            text, wrong = text + event.ascii, False
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}


def _forget_values() -> None:
    global _seen
    _seen = (None, 0.0, None)


_choices: list[tuple[str, str, str]] = []  # Blender needs the texts of a list to stay in memory


def _type_choices(self, context):
    global _choices
    found = subject(context)
    types = _types_for(found[1]) if found else []
    _choices = [(str(t.id()), t.Name or "Unnamed", "") for t in sorted(types, key=lambda t: (t.Name or "").lower())]
    return _choices


class ChangeType(bpy.types.Operator):
    bl_idname = "bim.fork_simple_type"
    bl_label = "Change Type"
    bl_description = "Give this object another type"
    bl_options = {"INTERNAL"}
    bl_property = "type_id"

    type_id: bpy.props.EnumProperty(name="Type", items=_type_choices, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return subject(context) is not None

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"FINISHED"}

    def execute(self, context):
        obj, element = subject(context)
        now = ifcopenshell.util.element.get_type(element)
        if now is None or str(now.id()) != self.type_id:
            bpy.ops.bim.assign_type("EXEC_DEFAULT", True, relating_type=int(self.type_id), related_object=obj.name)
        _forget_values()
        return {"FINISHED"}


class Hide(bpy.types.Operator):
    bl_idname = "bim.fork_simple_hide"
    bl_label = "Hide"
    bl_description = "Hide this object, or every object of its IFC class. The cross at the bottom right shows it again"
    bl_options = {"REGISTER", "UNDO"}

    whole_class: bpy.props.BoolProperty(name="Whole IFC Class", options={"SKIP_SAVE"})
    others: bpy.props.BoolProperty(name="Hide the Others Instead", options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return subject(context) is not None

    def execute(self, context):
        from bonsai.bim.module.project import hidden_list

        element = subject(context)[1]
        if self.others:
            of_class, name = element.is_a(), element.Name or element.GlobalId
            keep = tool.Ifc.get().by_type(of_class, include_subtypes=False) if self.whole_class else [element]
            what = f"{of_class} (all {len(keep)})" if self.whole_class else f"{of_class} {name}"
            hidden_list.isolate(context, keep, what)
        elif self.whole_class:
            hidden_list.hide_class(context, element.is_a())
        else:
            hidden_list.hide_element(context, element)
        return {"FINISHED"}


class ClipHere(bpy.types.Operator):
    bl_idname = "bim.fork_simple_clip"
    bl_label = "Clip Here"
    bl_description = (
        "Cut the view open at this object: it and what is in front of it are hidden. The plane can be moved"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.region_data is not None and subject(context) is not None

    def execute(self, context):
        from bonsai.bim.module.project import operator as project

        planes = tool.Project.get_project_props().clipping_planes
        for i in reversed(range(len(planes))):
            if not planes[i].obj or planes[i].obj.name not in context.scene.objects:
                planes.remove(i)
        if len(planes) >= 6:
            self.report({"WARNING"}, "Blender can show six clipping planes at most. Remove one first")
            return {"CANCELLED"}
        obj = subject(context)[0]
        place, normal = clip_place(context, obj)
        half = 0.5
        mesh = bpy.data.meshes.new("ClippingPlane")
        mesh.from_pydata([(-half, -half, 0), (half, -half, 0), (half, half, 0), (-half, half, 0)], [], [(0, 1, 2, 3)])
        plane = bpy.data.objects.new("ClippingPlane", mesh)
        plane.show_in_front, plane.display_type = True, "WIRE"
        project._get_clipping_plane_collection(context).objects.link(plane)
        plane.matrix_world = Vector((0, 0, 1)).rotation_difference(normal).to_matrix().to_4x4()
        plane.matrix_world.translation = place
        planes.add().obj = plane
        obj.select_set(False)
        tool.Blender.set_active_object(plane)
        project.ClippingPlaneDecorator.install(context)
        if not project.RefreshClippingPlanes.is_running:
            bpy.ops.bim.refresh_clipping_planes("INVOKE_DEFAULT")
        return {"FINISHED"}


def clip_place(context, obj) -> tuple[Vector, Vector]:
    """(point, normal towards the viewer) of the far side of the object: walls and floors through their thickness,
    other things through the side that faces the viewer most."""
    corners = [Vector(c) for c in obj.bound_box]
    low = Vector([min(c[i] for c in corners) for i in range(3)])
    high = Vector([max(c[i] for c in corners) for i in range(3)])
    middle = (low + high) / 2
    turn = obj.matrix_world.to_3x3()
    axes = [(turn @ Vector([float(i == k) for k in range(3)])).normalized() for i in range(3)]
    view = context.region_data
    towards = view.view_rotation @ Vector((0, 0, 1))
    if view.is_perspective:
        towards = (view.view_matrix.inverted().translation - obj.matrix_world @ middle).normalized()
    usage = tool.Model.get_usage_type(tool.Ifc.get_entity(obj))
    axis = {"LAYER2": 1, "LAYER3": 2}.get(usage)
    if axis is None:
        axis = max(range(3), key=lambda i: abs(axes[i].dot(towards)))
    normal = axes[axis] if axes[axis].dot(towards) >= 0 else -axes[axis]
    place = max(
        (obj.matrix_world @ Vector([end[i] if i == axis else middle[i] for i in range(3)]) for end in (low, high)),
        key=lambda p: -p.dot(normal),
    )
    return place - normal * 0.011, normal  # what is up to 1 cm in front of a clipping plane still shows
