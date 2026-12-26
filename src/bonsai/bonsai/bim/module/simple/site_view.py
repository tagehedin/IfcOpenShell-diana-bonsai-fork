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

"""The whole site or town from above, or a part of it that one clicks out (fork, 2026-12-26). Unlike a plan of a storey
nothing is cut, and the scale is the largest one that fits a sheet: nobody should have to work that out."""

import itertools

import bpy
import numpy as np
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.cabinets import operator as cabinets
from bonsai.bim.module.drawing import view_framing

from . import menus, new_view, sheet_set

STEPS = (50, 100, 200, 400, 500, 1000, 2000, 5000, 10000, 20000, 50000)
ROOM = {"BEAst A1": (0.70, 0.50), "A1": (0.70, 0.50), "Competition A1": (0.80, 0.50)}  # m beside its title block


def best_scale(width: float, height: float) -> int:
    """The largest usual scale at which this many metres fit the paper that is used, or an A1."""
    wide, high = ROOM.get(sheet_set.paper(), ROOM["BEAst A1"])
    return next((n for n in STEPS if width / n <= wide * 1.01 and height / n <= high * 1.01), STEPS[-1])


def extent() -> tuple[np.ndarray, np.ndarray] | None:
    """Lowest and highest corner of all that is built or grows, with the ground."""
    boxes = []
    for obj in bpy.data.objects:
        element = tool.Ifc.get_entity(obj) if obj.type == "MESH" and obj.data.polygons else None
        if element is not None and element.is_a("IfcElement") and not element.is_a("IfcFeatureElement"):
            boxes.append(np.array(obj.bound_box) @ np.array(obj.matrix_world.to_3x3()).T + obj.matrix_world.translation)
    if not boxes:
        return None
    points = np.concatenate(boxes)
    return points.min(0), points.max(0)


def _name(wanted: str) -> str:
    taken = {name for _kind, name in new_view._views()}
    names = itertools.chain([wanted], (f"{wanted} {i}" for i in itertools.count(2)))
    return next(n for n in names if n not in taken)


def make(part: tuple | None = None):
    """A view from above of (x0, y0, x1, y1), or of everything."""
    low, high = extent()
    x0, y0, x1, y1 = part or (low[0], low[1], high[0], high[1])
    storeys = new_view._storeys()
    storey = min(storeys, key=lambda s: tool.Ifc.get_object(s).matrix_world.translation.z)
    props = tool.Drawing.get_document_props()
    before, scale = props.new_drawing_scale, best_scale(x1 - x0, y1 - y0)
    props.new_drawing_scale = f"1:{scale}|1/{scale}"
    try:
        made = new_view.add("PLAN_VIEW", storey.id(), _name("Del av situationsplan" if part else "Situationsplan"))
    finally:
        props.new_drawing_scale = before
    view_framing.remember_part(made, (x0, y0, x1, y1, float(low[2]) - 0.5, float(high[2]) + 1.0))
    view_framing.fit(made)
    camera = tool.Ifc.get_object(made)
    tool.Drawing.sync_object_placement(camera)
    bpy.ops.bim.update_representation(obj=camera.name, ifc_representation_class="")
    return made, scale


class SitePlan(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_site_plan"
    bl_label = "Site Plan"
    bl_description = "Everything from above, in the largest scale that fits an A1 sheet"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    @classmethod
    def poll(cls, context):
        return new_view.is_saved(cls)

    def _execute(self, context):
        if extent() is None or not new_view._storeys():
            self.report({"ERROR"}, "There is nothing to see from above yet")
            return {"CANCELLED"}
        made, scale = make()
        new_view.finish(made)
        self.report({"INFO"}, f"{made.Name}, 1:{scale}")
        return {"FINISHED"}


class PartOfPlan(bpy.types.Operator, cabinets.TwoClicks, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_part_of_plan"
    bl_label = "Part of the Site"
    bl_description = "Click two corners of the part that is drawn, in the largest scale that fits an A1 sheet"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    prompts = ("Click a Corner of the Part", "Click the Opposite Corner")

    @classmethod
    def poll(cls, context):
        return new_view.is_saved(cls) and super().poll(context)

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        cabinets.PolylineOperator.__init__(self)

    def build(self, context, a: Vector, b: Vector):
        x0, x1, y0, y1 = min(a.x, b.x), max(a.x, b.x), min(a.y, b.y), max(a.y, b.y)
        if min(x1 - x0, y1 - y0) < 1 or extent() is None or not new_view._storeys():
            self.report({"ERROR"}, "Click two opposite corners, at least 1 m apart")
            return {"CANCELLED"}
        made, scale = make((x0, y0, x1, y1))
        new_view.finish(made)
        self.report({"INFO"}, f"{made.Name}, 1:{scale}")
        return {"FINISHED"}


class TakePicture(bpy.types.Operator):
    bl_idname = "bim.fork_simple_picture"
    bl_label = "Picture from Here"
    bl_options = {"REGISTER", "INTERNAL"}

    look: bpy.props.StringProperty(options={"HIDDEN"})

    @classmethod
    def description(cls, context, properties):
        return "Save what you see as a picture for a sheet. It is put in the folder Views beside the project"

    @classmethod
    def poll(cls, context):
        return new_view.is_saved(cls)

    def execute(self, context):
        from . import modes

        modes.look_freely(context)
        context.window_manager.fork_painted_view.look = self.look
        return bpy.ops.bim.fork_paint_view("EXEC_DEFAULT")


class PictureMenu(bpy.types.Menu):
    bl_idname = "BIM_MT_fork_simple_picture"
    bl_label = "Picture from Here"

    def draw(self, context):
        for look in ("PAINTED", "COMPETITION", "ENGRAVED", "WHITE_MODEL"):
            self.layout.operator(TakePicture.bl_idname, text=look.replace("_", " ").title()).look = look
        self.layout.separator()
        for item in type(context.window_manager.fork_painted_view).bl_rna.properties["sun"].enum_items:
            self.layout.prop_enum(
                context.window_manager.fork_painted_view,
                "sun",
                item.identifier,
                text=f"Sun from {item.name.replace('The', 'the')}",
            )


def picture(context, operator) -> None:
    menus.show("DRAWINGS", "")
    bpy.ops.wm.call_menu(name=PictureMenu.bl_idname)


def site(context, operator) -> None:
    menus.show("DRAWINGS", "")
    bpy.ops.bim.fork_simple_site_plan("INVOKE_DEFAULT", True)


def part(context, operator) -> None:
    menus.show("DRAWINGS", "")
    bpy.ops.bim.fork_simple_part_of_plan("INVOKE_DEFAULT")
