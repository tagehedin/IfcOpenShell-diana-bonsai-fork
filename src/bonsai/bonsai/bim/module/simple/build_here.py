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
"""Building in an open drawing: Build in Drawings puts the bar of Model at its place, with the same tools, types and
keys, while the drawing stays open. What is drawn stands on the drawing's storey. Esc with nothing in hand, or Done,
gives the bar of Drawings back (fork)."""

import bpy

import bonsai.tool as tool

from . import modes

is_on = False
is_list_open = False  # the other drawings, below the name of this one


def drawing():
    """The drawing that is open."""
    found = tool.Drawing.get_document_props().active_drawing_id if tool.Ifc.get() else 0
    return tool.Ifc.get_entity_by_id(found) if found else None


def now(context) -> bool:
    """Is one building in a drawing?"""
    return (
        is_on
        and context.mode == "OBJECT"
        and modes.mode_of(context.workspace) == "DRAWINGS"
        and bool(tool.Ifc.get() and tool.Drawing.get_document_props().active_drawing_id)
    )


def can_build(context) -> bool:
    """Can the tools that build be used here: in Model, or in a drawing one builds in?"""
    return modes.mode_of(context.workspace) == "MODEL" or now(context)


def storey_of(element):
    """The storey a plan shows: the highest one below its cut. None for a section or an elevation."""
    if tool.Drawing.get_drawing_target_view(element) not in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW"):
        return None
    camera = tool.Ifc.get_object(element)
    if camera is None:
        return None
    levels = []
    for storey in tool.Ifc.get().by_type("IfcBuildingStorey"):
        if obj := tool.Ifc.get_object(storey):
            levels.append((obj.matrix_world.translation.z, storey))
    below = [s for s in levels if s[0] <= camera.matrix_world.translation.z + 0.001]
    return max(below, key=lambda s: s[0])[1] if below else None


def start(context) -> None:
    global is_on
    is_on = True
    if (element := drawing()) and (storey := storey_of(element)):
        tool.Spatial.set_default_container(storey)


def go_to(context, operator, drawing_id: int) -> None:
    """Build on in another drawing, with the same tool and type in hand."""
    global is_list_open
    from . import build, drawing_menu

    is_list_open = False
    if (element := drawing()) and element.id() == drawing_id:
        return
    thing, wanted = build.current, build.chosen_type()
    in_hand = bool(thing) and build.is_chosen(context, thing)
    drawing_menu.open_drawing(context, drawing_id)
    if not (element := drawing()) or element.id() != drawing_id:
        operator.report({"WARNING"}, "That drawing could not be opened")
        return
    start(context)
    if in_hand and not build.is_chosen(context, thing):
        bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing=thing, again=False)
    if in_hand and wanted and wanted in [i for i, _name in build.all_types(thing)] and build.chosen_type() != wanted:
        tool.Model.get_model_props().relating_type_id = str(wanted)


def stop() -> None:
    global is_on, is_list_open
    from . import build

    if is_on:
        build.put_down()
    is_on = is_list_open = False
