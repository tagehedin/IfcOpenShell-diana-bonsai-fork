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

"""Explore on the bar opens a row of groups, and a group opens a row with its tools. The keys 1, 2, 3 ... always mean the
row that was opened last; Esc puts Explore down, and they mean the bar again.

The groups are those of the Explore Tool's header, in the same order and with the same colours. To add a tool, add a line."""

import bpy

import bonsai.tool as tool

from . import menus

CLOSED, GROUPS = -2, -1
level = CLOSED  # or the number of the group whose tools are shown


def _hotkey(hotkey: str) -> None:
    bpy.ops.bim.explore_hotkey("INVOKE_DEFAULT", hotkey=hotkey)


def _measure(kind: str) -> None:
    tool.Project.get_measure_tool_settings().measurement_type = kind
    _hotkey("S_M")


def _clear_measurements() -> None:
    for clear in (bpy.ops.bim.clear_measurement, bpy.ops.bim.all_widgets_off):
        if clear.poll():  # each has its own kind of measurements
            clear()


def _pick(what: str) -> None:
    bpy.ops.bim.fork_simple_pick("INVOKE_DEFAULT", what=what)


MEASURE = 0  # its place in MENU
# (name, the strip colour of its icons in the Explore Tool, tools: (name, what it does))
MENU = (
    ("Measure", 3, (
        ("Length", lambda: _measure("POLYLINE")),
        ("Area", lambda: _measure("POLY_AREA")),
        ("Face Area", lambda: _measure("FACE_AREA")),
        ("Laser", lambda: _hotkey("S_L")),
        ("Measure XYZ", lambda: _hotkey("S_B")),
        ("Aligned Dimension", lambda: _hotkey("S_D")),
        ("XYZ Point", lambda: _hotkey("S_X")),
        ("Elevation", lambda: _hotkey("S_Z")),
        ("Clear All", _clear_measurements),
    )),
    ("Query and Hide", 2, (
        ("Query Object", lambda: _pick("QUERY")),
        ("Hide", lambda: _hotkey("H")),
        ("Hide All Except", lambda: _hotkey("S_H")),
        ("Hide IFC Class", lambda: bpy.ops.bim.hide_queried_element_ifc_class("EXEC_DEFAULT", True)),
        ("Isolate IFC Class", lambda: bpy.ops.bim.isolate_queried_element_ifc_class("EXEC_DEFAULT", True)),
        ("Unhide All", lambda: _hotkey("A_H")),
        ("Info Fields", lambda: bpy.ops.bim.edit_query_info_fields("INVOKE_DEFAULT")),
    )),
    ("Navigate", 4, (
        ("Walk Mode", lambda: _hotkey("S_W")),
        ("Set Orbit Center", lambda: _pick("CENTER")),
        ("Culling On/Off", lambda: _hotkey("A_C")),
    )),
    ("Clip", 5, (
        ("Add Clipping Plane", lambda: _hotkey("S_C")),
        ("Flip Clipping Plane", lambda: _hotkey("S_F")),
        ("Clipping Plane Fill", lambda: bpy.ops.bim.toggle_clipping_plane_fill("INVOKE_DEFAULT")),
        ("Add Clip Box", lambda: bpy.ops.bim.add_clip_box("INVOKE_DEFAULT")),
        ("Deactivate Clip Box", lambda: bpy.ops.bim.remove_clip_box("INVOKE_DEFAULT")),
    )),
    ("Other", 9, (
        ("Image Scaling", lambda: _hotkey("S_S")),
        ("Generate UV Map", lambda: bpy.ops.bim.generate_uv_map("INVOKE_DEFAULT")),
    )),
)  # fmt: skip


def is_open(context) -> bool:
    from . import build, build_here

    return level != CLOSED and build_here.can_build(context) and build.is_chosen(context, "EXPLORE")


def close(context) -> bool:
    """Esc puts Explore down and closes its rows. False when something is left to do: to clear what was asked about."""
    from bonsai.bim.module.project import hidden_list

    from . import build, build_here

    if not build_here.can_build(context):
        return False
    build.put_down()
    return not hidden_list.queried(context.scene) and not tool.Project.get_project_props().queried_obj


def show(new: int) -> None:
    global level
    level = new


def press(number: int, operator=None) -> None:
    """The key 1, 2, 3 ... while a row is open. A number that is not on the row does nothing."""
    if level == GROUPS:
        if number <= len(MENU):
            show(number - 1)
    elif number <= len(MENU[level][2]):
        start(level, number - 1, operator)


def start(group: int, index: int, operator=None) -> None:
    name, do = MENU[group][2][index]
    try:
        do()
    except RuntimeError as error:  # it can't be used now; Blender says why
        text = str(error).strip().removeprefix("Error:").strip().splitlines()
        if operator:
            operator.report({"WARNING"}, f"{name}: {text[-1] if text else 'not possible now'}")


class Key(bpy.types.Operator):
    bl_idname = "bim.fork_simple_key"
    bl_label = "Simple: Number on the Bar"
    bl_description = "The number of a tool on the bar, or on the row above it that was opened last"
    bl_options = {"INTERNAL"}

    number: bpy.props.IntProperty()

    @classmethod
    def poll(cls, context):
        from . import build

        return build.Build.poll(context) or bool(menus.mode(context))

    def invoke(self, context, event):
        from . import build, palette

        if menus.mode(context):
            menus.press_number(context, self.number, self)
        elif palette.is_open:  # the number of a row, which comes to the bar; 9 closes as it opened
            if self.number == 9:
                palette.close()
            elif not palette.editing:
                palette.show_row(self.number - 1)
        elif is_open(context):
            press(self.number, self)
        else:
            things = [*build.on_bar(), *[""] * build.ON_A_PAGE][: build.ON_A_PAGE] + ["OTHER"]
            if thing := things[self.number - 1]:
                bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing=thing)
        context.area.tag_redraw()
        return {"FINISHED"}


class Pick(bpy.types.Operator):
    bl_idname = "bim.fork_simple_pick"
    bl_label = "Click on the Building"
    bl_options = {"INTERNAL"}

    what: bpy.props.EnumProperty(items=[("QUERY", "Query Object", ""), ("CENTER", "Set Orbit Center", "")])

    def invoke(self, context, event):
        text = "Click an object to read about it" if self.what == "QUERY" else "Click the point to turn the view around"
        context.workspace.status_text_set(f"{text}   |   Esc / RMB: Cancel")
        context.window.cursor_modal_set("EYEDROPPER")
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def cancel(self, context):
        context.workspace.status_text_set(None)
        context.window.cursor_modal_restore()

    def modal(self, context, event):
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            self.cancel(context)
            return {"CANCELLED"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            self.cancel(context)
            if self.what == "QUERY":
                bpy.ops.bim.query_linked_element("INVOKE_DEFAULT", True)
            else:
                bpy.ops.view3d.view_center_pick("INVOKE_DEFAULT")
            return {"FINISHED"}
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "MOUSEMOVE"}:
            return {"PASS_THROUGH"}
        return {"RUNNING_MODAL"}
