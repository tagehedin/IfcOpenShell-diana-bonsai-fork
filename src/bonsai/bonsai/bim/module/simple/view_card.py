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

"""What is done with the drawing that is open, on the line above the bar: its name and scale, how it looks, draw it
again, and so on. A change that shows on paper draws it again at once (fork)."""

import bpy
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.cad2 import presentation, surface_colours
from bonsai.bim.module.drawing import view_framing

from .menus import Tile

LOOKS = {
    "LINES": ("Lines", "Black lines on white"),
    "COLOURS": ("Colours", "The materials' colours under the lines"),
    "SHADOWS": ("Colours and Shadows", "The materials' colours, with the sun from the side"),
    "PAINTED": ("Painted", "Sky, soft corners, trees with leaves"),
    "COMPETITION": ("Competition", "A pale model with black cuts"),
    "ENGRAVED": ("Engraved Map", "Hatching, water lines and thin washes on old paper"),
}
SCALES = ("1:20", "1:50", "1:100", "1:200", "1:400", "1:500", "1:1000", "1:2000", "1:5000", "1:10000", "1:20000")


def _open():
    from . import drawing_menu

    now = drawing_menu.active()
    return tool.Ifc.get().by_id(now[0]) if now else None


def look_of(drawing) -> str:
    if presentation.is_shown(drawing):
        return presentation.NAMES[presentation.look_of(drawing)]
    if surface_colours.is_shown(drawing):
        return "SHADOWS" if surface_colours.has_shadows(drawing) else "COLOURS"
    return "LINES"


def _like(drawing) -> list:
    """The others that usually look the same: plans, or elevations and sections."""
    from . import drawing_menu

    plans = drawing_menu.GROUPS["PLANS"]
    is_plan = tool.Drawing.get_drawing_target_view(drawing) in plans
    found = [d for d in drawing_menu.drawings() if d[1] != "MODEL_VIEW" and (d[1] in plans) == is_plan]
    return [tool.Ifc.get().by_id(d[0]) for d in found if d[0] != drawing.id()]


def _run(name: str, **settings):
    return lambda context, operator: getattr(bpy.ops.bim, name)("INVOKE_DEFAULT", True, **settings)


def _menu(name: str):
    return lambda context, operator: bpy.ops.wm.call_menu(name=name)


def tiles() -> list[Tile]:
    from bonsai.bim.module.sheet_view import views

    drawing = _open()
    back = [Tile("Back to Sheet", _run("fork_sheet_back"), "The view is drawn again there if it has changed", True)]
    back = back if views.BackToSheet.poll(bpy.context) else []
    if drawing is None:
        return back
    scale = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "HumanScale") or "No Scale"
    flat = tool.Drawing.get_drawing_target_view(drawing) != "MODEL_VIEW"
    out = [
        *back,
        Tile(
            drawing.Name or "Unnamed", _run("fork_simple_drawing_details", only=drawing.id()), "Name, status and date"
        ),
    ]
    if flat:
        out += [
            Tile(scale, _menu(ScaleMenu.bl_idname), "Choose another scale"),
            Tile(LOOKS[look_of(drawing)][0], _menu(LookMenu.bl_idname), "Choose how it looks on paper"),
        ]
    out.append(
        Tile("Update", _run("fork_simple_update_drawings", every=False), "Draw it again from the model as it is now")
    )
    if flat:
        out.append(Tile("Fit", _run("fork_simple_fit_view"), "Frame it on the building again"))
    out.append(Tile("Copy", _run("fork_simple_copy_view"), "Another one like it, for another look or scale"))
    out.append(Tile("Delete", _run("fork_simple_delete_view"), "Take it away, also from its sheets"))
    return out


def _again(context, operator, drawing) -> None:
    from bonsai.bim.module.drawing_publish import publish

    from . import drawing_menu

    drawing_menu.look_again()
    if error := publish.rebuild_drawing(context, drawing):
        operator.report({"ERROR"}, f"{drawing.Name} could not be drawn: {error}")


class _OnOpenDrawing(tool.Ifc.Operator):
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and _open() is not None


class SetLook(bpy.types.Operator, _OnOpenDrawing):
    bl_idname = "bim.fork_simple_look"
    bl_label = "Look"

    look: bpy.props.StringProperty(options={"HIDDEN"})
    every: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})  # all that stand up, or all plans

    @classmethod
    def description(cls, context, properties):
        return "Draw them all again like this one. It takes a while" if properties.every else LOOKS[properties.look][1]

    def _execute(self, context):
        now, file = _open(), tool.Ifc.get()
        for drawing in [
            *(d for d in _like(now) if self.every and look_of(d) != self.look),
            now,
        ]:  # ends in the open one
            surface_colours.set_shown(file, drawing, self.look != "LINES", self.look in ("SHADOWS", "ENGRAVED"))
            painted = self.look in presentation.LOOKS
            presentation.set_shown(file, drawing, painted, self.look if painted else "PAINTED")
            _again(context, self, drawing)
        return {"FINISHED"}


class SetScale(bpy.types.Operator, _OnOpenDrawing):
    bl_idname = "bim.fork_simple_scale"
    bl_label = "Scale"
    bl_description = "Draw it in this scale"

    scale: bpy.props.StringProperty(options={"HIDDEN"})

    def _execute(self, context):
        drawing = _open()
        view_framing.set_scale(drawing, f"{self.scale}|{self.scale.replace(':', '/')}")
        _again(context, self, drawing)
        return {"FINISHED"}


class FitView(bpy.types.Operator, _OnOpenDrawing):
    bl_idname = "bim.fork_simple_fit_view"
    bl_label = "Fit to the Building"

    def _execute(self, context):
        import bonsai.core.drawing

        drawing = _open()
        view_framing.fit(drawing)
        camera = tool.Ifc.get_object(drawing)
        tool.Drawing.sync_object_placement(camera)
        bpy.ops.bim.update_representation(obj=camera.name, ifc_representation_class="")
        bonsai.core.drawing.sync_references(tool.Ifc, tool.Collector, tool.Drawing, drawing=drawing)
        _again(context, self, drawing)
        return {"FINISHED"}


class CopyView(bpy.types.Operator, _OnOpenDrawing):
    bl_idname = "bim.fork_simple_copy_view"
    bl_label = "Copy the View"

    def _execute(self, context):
        from . import new_view

        before = {a.id() for a in tool.Ifc.get().by_type("IfcAnnotation")}
        bpy.ops.bim.duplicate_drawing("EXEC_DEFAULT", drawing=_open().id(), should_duplicate_annotations=True)
        found = tool.Ifc.get().by_type("IfcAnnotation")
        new_view.finish(next(a for a in found if a.id() not in before and a.ObjectType == "DRAWING"))
        return {"FINISHED"}


class DeleteView(bpy.types.Operator, _OnOpenDrawing):
    bl_idname = "bim.fork_simple_delete_view"
    bl_label = "Delete the Drawing"

    def invoke(self, context, event):
        from . import drawing_menu

        drawing = _open()
        on = len(drawing_menu.sheets_of(drawing))
        where = f" It is on {on} sheet{'' if on == 1 else 's'} too." if on else ""
        return context.window_manager.invoke_confirm(
            self,
            event,
            title=f"Delete {drawing.Name}?",
            message=f"The drawing and its notes go away.{where}",
            confirm_text="Delete",
        )

    def _execute(self, context):
        from . import drawing_menu

        drawing = _open()
        others = [d for d in drawing_menu.drawings() if d[0] != drawing.id()]
        nearest = next(
            (d for d in others if d[1] == tool.Drawing.get_drawing_target_view(drawing)), others[0] if others else None
        )
        if nearest:  # Bonsai can't take away the camera it looks through
            bpy.ops.bim.activate_drawing("EXEC_DEFAULT", True, drawing=nearest[0])
        else:
            tool.Drawing.get_document_props().active_drawing_id = 0
        for reference in tool.Drawing.get_sheet_references(drawing):
            tool.Drawing.remove_drawing_from_sheet(reference)
        import bonsai.core.drawing

        bonsai.core.drawing.remove_drawing(tool.Ifc, tool.Drawing, drawing=drawing)
        tool.Drawing.import_drawings()
        drawing_menu.look_again()
        return {"FINISHED"}


class LookMenu(bpy.types.Menu):
    bl_idname = "BIM_MT_fork_simple_look"
    bl_label = "Look"

    def draw(self, context):
        now = look_of(_open())
        for key, (name, _about) in LOOKS.items():
            self.layout.operator(SetLook.bl_idname, text=name, icon="CHECKMARK" if key == now else "BLANK1").look = key
        if _like(_open()):
            self.layout.separator()
            plan = tool.Drawing.get_drawing_target_view(_open()) in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW")
            what = "Plans" if plan else "Elevations and Sections"
            op = self.layout.operator(SetLook.bl_idname, text=f"Same Look for All {what}", icon="BLANK1")
            op.look, op.every = now, True


class ScaleMenu(bpy.types.Menu):
    bl_idname = "BIM_MT_fork_simple_scale"
    bl_label = "Scale"

    def draw(self, context):
        now = ifcopenshell.util.element.get_pset(_open(), "EPset_Drawing", "HumanScale")
        for scale in SCALES:
            icon = "CHECKMARK" if scale == now else "BLANK1"
            self.layout.operator(SetScale.bl_idname, text=scale, icon=icon).scale = scale


CLASSES = (SetLook, SetScale, FitView, CopyView, DeleteView, LookMenu, ScaleMenu)
