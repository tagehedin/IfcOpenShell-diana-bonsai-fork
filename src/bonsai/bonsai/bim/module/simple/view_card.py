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

import math

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
from bpy_extras import view3d_utils
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.cad2 import drawing_standard, presentation, surface_colours, void_symbols
from bonsai.bim.module.drawing import view_framing

from .menus import Tile

LOOKS = {
    "LINES": ("Lines", "Black lines on white"),
    "COLOURS": ("Colours", "The materials' colours under the lines"),
    "SHADOWS": ("Colours and Shadows", "The materials' colours, with the sun from the side"),
    "PAINTED": ("Painted", "Sky, soft corners, trees with leaves"),
    "COMPETITION": ("Competition", "A pale model with black cuts"),
    "ENGRAVED": ("Engraved Map", "Hatching, water lines and thin washes on old paper"),
    "WHITE_MODEL": ("White Model", "A model in white card, cut open under a soft sky"),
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
        out.append(Tile("Crop", _run("fork_simple_crop_view"), "Draw a frame round the part that is wanted"))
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


BARS = 125  # px at the top and at the bottom, where Simple's own bars and lines are


def _smaller(view, part: float) -> None:
    """Blender's zoom z shows the frame (√2 + z/50)² / 4 large."""
    root = math.sqrt(2)
    view.view_camera_zoom = max(-30.0, ((root + view.view_camera_zoom / 50) * math.sqrt(part) - root) * 50)


def _clear_of_the_bars(region, view) -> None:
    """Smaller, so that nothing of the drawing is behind the bars."""
    high = region.height - 2 * BARS * bpy.context.preferences.system.ui_scale
    if high >= region.height / 2:
        _smaller(view, high / region.height)


LEVELS = 60  # px beside the frame, where the levels are written


def _sides(context, region, view) -> tuple[float, float]:
    """Where the frame begins and ends across the view, in pixels."""
    view.update()
    camera = context.scene.camera
    corners = [camera.matrix_world @ c for c in camera.data.view_frame(scene=context.scene)]
    across = [view3d_utils.location_3d_to_region_2d(region, view, c).x for c in corners]
    return min(across), max(across)


def _clear_of_the_tools(context, region, view) -> None:
    """The drawing to the left of the window with the tools for dimensions and notes, when it would reach in under it."""
    from . import notes

    unit = context.preferences.system.ui_scale
    limit = region.width - notes.WIDE * unit
    if not notes.is_open or context.scene.camera is None or limit < region.width / 2:
        return
    left, right = _sides(context, region, view)
    if right + LEVELS * unit <= limit:
        return
    margin = 20 * unit
    if (part := (limit - margin) / (right - left + LEVELS * unit)) < 1:
        _smaller(view, part)
        left, right = _sides(context, region, view)
    view.view_camera_offset[0] = 0.05
    moved = _sides(context, region, view)[0] - left  # pixels for that much
    wanted = margin + (limit - margin - (right - left + LEVELS * unit)) / 2 - left
    view.view_camera_offset[0] = 0.05 * wanted / moved if abs(moved) > 1e-3 else 0.0


def see_all_of_it(context) -> None:
    """The frame has another size now."""
    area = context.area
    region = area and next((r for r in area.regions if r.type == "WINDOW"), None)
    if region and area.type == "VIEW_3D" and area.spaces.active.region_3d.view_perspective == "CAMERA":
        with context.temp_override(area=area, region=region):
            bpy.ops.view3d.view_center_camera()
        _clear_of_the_bars(region, area.spaces.active.region_3d)
        _clear_of_the_tools(context, region, area.spaces.active.region_3d)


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
            surface_colours.set_shown(
                file, drawing, self.look != "LINES", self.look in ("SHADOWS", "ENGRAVED", "WHITE_MODEL")
            )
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

    draw_again: bpy.props.BoolProperty(default=True, options={"SKIP_SAVE", "HIDDEN"})

    def _execute(self, context):
        drawing = _open()
        view_framing.end_crop(drawing)
        view_framing.fit(drawing)
        camera = tool.Ifc.get_object(drawing)
        tool.Drawing.sync_object_placement(camera)
        bpy.ops.bim.update_representation(obj=camera.name, ifc_representation_class="")
        view_framing.sync_marks(drawing)
        if self.draw_again:
            _again(context, self, drawing)
        see_all_of_it(context)
        return {"FINISHED"}


class CropView(bpy.types.Operator, _OnOpenDrawing):
    bl_idname = "bim.fork_simple_crop_view"
    bl_label = "Crop the View"

    box: bpy.props.FloatVectorProperty(size=4, options={"HIDDEN", "SKIP_SAVE"})  # left, bottom, right, top; m

    def invoke(self, context, event):
        global _crop
        self.area = context.area
        self.region = next(r for r in context.area.regions if r.type == "WINDOW")
        self.view = context.space_data.region_3d
        if self.view.view_perspective != "CAMERA":
            self.view.view_perspective = "CAMERA"
        _crop = (self.region.as_pointer(), None, None)
        self.handle = bpy.types.SpaceView3D.draw_handler_add(_draw_crop, (), "WINDOW", "POST_PIXEL")
        context.window.cursor_modal_set("CROSSHAIR")
        context.window_manager.modal_handler_add(self)
        self._tell(context)
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def _tell(self, context) -> None:
        a, b = _crop[1], _crop[2]
        text = "Click a corner of the part that is wanted"
        if a and b:
            text = f"Click the opposite corner    {abs(b.x - a.x):.1f} x {abs(b.y - a.y):.1f} m"
        context.workspace.status_text_set(f"{text}    Esc: cancel")

    def _end(self, context) -> None:
        global _crop
        _crop = None
        bpy.types.SpaceView3D.draw_handler_remove(self.handle, "WINDOW")
        context.window.cursor_modal_restore()
        context.workspace.status_text_set(None)
        self.area.tag_redraw()

    def cancel(self, context):
        self._end(context)

    def modal(self, context, event):
        global _crop
        if event.type in {"ESC", "RIGHTMOUSE"} or _open() is None:
            self._end(context)
            return {"CANCELLED"}
        x, y = event.mouse_x - self.region.x, event.mouse_y - self.region.y
        inside = 0 <= x < self.region.width and 0 <= y < self.region.height
        if event.type not in {"MOUSEMOVE", "LEFTMOUSE"} or not inside:
            return {"PASS_THROUGH"}
        camera = tool.Ifc.get_object(_open())
        point = view3d_utils.region_2d_to_origin_3d(self.region, self.view, (x, y))
        at = camera.matrix_world.inverted() @ point
        first = _crop[1]
        if event.type == "LEFTMOUSE" and event.value == "PRESS" and first is None:
            first = at
            self.pressed = x, y
        elif event.type == "LEFTMOUSE" and first is not None:  # a second click, or let go after a drag
            dragged = max(abs(x - self.pressed[0]), abs(y - self.pressed[1])) > 8
            if dragged and min(abs(at.x - first.x), abs(at.y - first.y)) > 0.2:
                self.box = min(first.x, at.x), min(first.y, at.y), max(first.x, at.x), max(first.y, at.y)
                self._end(context)
                return self.execute(context)
        _crop = (_crop[0], first, at)
        self._tell(context)
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def _execute(self, context):
        import bonsai.core.drawing

        drawing = _open()
        view_framing.crop(drawing, *self.box)
        camera = tool.Ifc.get_object(drawing)
        tool.Drawing.sync_object_placement(camera)
        bpy.ops.bim.update_representation(obj=camera.name, ifc_representation_class="")
        bonsai.core.drawing.sync_references(tool.Ifc, tool.Collector, tool.Drawing, drawing=drawing)
        _again(context, self, drawing)
        see_all_of_it(context)
        return {"FINISHED"}


_crop = None  # while a frame is drawn: (the region, its first corner, the pointer), in the camera's own axes


def _draw_crop() -> None:
    import gpu
    from gpu_extras.batch import batch_for_shader

    region, drawing = bpy.context.region, _open()
    if _crop is None or _crop[1] is None or _crop[2] is None or region.as_pointer() != _crop[0] or drawing is None:
        return
    matrix, a, b = tool.Ifc.get_object(drawing).matrix_world, _crop[1], _crop[2]
    corners = [matrix @ Vector((x, y, a.z)) for x, y in ((a.x, a.y), (b.x, a.y), (b.x, b.y), (a.x, b.y))]
    seen = [view3d_utils.location_3d_to_region_2d(region, bpy.context.region_data, c) for c in corners]
    if None in seen:
        return
    shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    shader.bind()
    shader.uniform_float("viewportSize", (region.width, region.height))
    shader.uniform_float("lineWidth", 2.0)
    shader.uniform_float("color", (0.95, 0.31, 0.13, 1.0))
    line = [(p.x, p.y, 0.0) for p in (*seen, seen[0])]
    batch_for_shader(shader, "LINE_STRIP", {"pos": line}).draw(shader)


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
            see_all_of_it(context)
        else:
            tool.Drawing.get_document_props().active_drawing_id = 0
        for reference in tool.Drawing.get_sheet_references(drawing):
            tool.Drawing.remove_drawing_from_sheet(reference)
        import bonsai.core.drawing

        bonsai.core.drawing.remove_drawing(tool.Ifc, tool.Drawing, drawing=drawing)
        tool.Drawing.import_drawings()
        drawing_menu.look_again()
        return {"FINISHED"}


class DrawingShows(bpy.types.Operator, _OnOpenDrawing):
    bl_idname = "bim.fork_simple_drawing_shows"
    bl_label = "Show on the Drawing"

    what: bpy.props.EnumProperty(items=[("NOTES", "Notes", ""), ("VOIDS", "Voids", "")], options={"HIDDEN"})

    @classmethod
    def description(cls, context, properties):
        if properties.what == "NOTES":
            return "Dimensions, texts, tags and marks. They stay in the drawing when they are not shown"
        return "The crosses over openings in the floor, and what lies above dash-dotted"

    def _execute(self, context):
        drawing = _open()
        if self.what == "NOTES":
            pset = tool.Pset.get_element_pset(drawing, "EPset_Drawing")
            shown = not has_notes(drawing)
            ifcopenshell.api.pset.edit_pset(tool.Ifc.get(), pset=pset, properties={"HasAnnotation": shown})
            tool.Drawing.import_camera_props(drawing, tool.Ifc.get_object(drawing).data)
        else:
            void_symbols.set_shown(drawing, not void_symbols.is_shown(drawing))
        _again(context, self, drawing)
        return {"FINISHED"}


class DrawingDepth(bpy.types.Operator, _OnOpenDrawing):
    bl_idname = "bim.fork_simple_drawing_depth"
    bl_label = "How Far It Sees"
    bl_description = "How much is seen behind the cut, or below it in a plan"

    depth: bpy.props.FloatProperty(name="Depth (mm)", min=100, max=2000000, precision=0)

    def invoke(self, context, event):
        self.depth = tool.Ifc.get_object(_open()).data.clip_end * 1000
        return context.window_manager.invoke_props_dialog(self, width=320, confirm_text="Draw It")

    def draw(self, context):
        self.layout.prop(self, "depth")

    def _execute(self, context):
        drawing = _open()
        camera = tool.Ifc.get_object(drawing)
        tool.Drawing.get_camera_props(camera.data).depth = self.depth / 1000
        bpy.ops.bim.update_representation(obj=camera.name, ifc_representation_class="")
        _again(context, self, drawing)
        return {"FINISHED"}


def has_notes(drawing) -> bool:
    return bool(ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "HasAnnotation"))


class LookMenu(bpy.types.Menu):
    bl_idname = "BIM_MT_fork_simple_look"
    bl_label = "Look"

    def draw(self, context):
        now = look_of(_open())
        for key, (name, _about) in LOOKS.items():
            self.layout.operator(SetLook.bl_idname, text=name, icon="CHECKMARK" if key == now else "BLANK1").look = key
        self.layout.separator()
        drawing = _open()
        plan = tool.Drawing.get_drawing_target_view(drawing) == "PLAN_VIEW"
        shows = [("NOTES", "Notes and Dimensions", has_notes(drawing))]
        shows += [("VOIDS", "Crosses over Openings", void_symbols.is_shown(drawing))] if plan else []
        for what, name, on in shows:
            icon = "CHECKBOX_HLT" if on else "CHECKBOX_DEHLT"
            self.layout.operator(DrawingShows.bl_idname, text=name, icon=icon).what = what
        standard = "CHECKMARK" if drawing_standard.is_as_said(tool.Ifc.get()) else "BLANK1"
        self.layout.operator(drawing_standard.StandardLook.bl_idname, text="Standard Look", icon=standard)
        self.layout.operator_context = "INVOKE_DEFAULT"
        self.layout.operator("bim.fork_line_weights", text="Lines and Dimensions", icon="BLANK1")
        self.layout.operator("bim.fork_layer_colours", text="Layer Colours and Strength", icon="BLANK1")
        self.layout.operator(DrawingDepth.bl_idname, text="How Far It Sees", icon="BLANK1")
        self.layout.operator_context = "EXEC_DEFAULT"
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


CLASSES = (DrawingShows, DrawingDepth, SetLook, SetScale, FitView, CropView, CopyView, DeleteView, LookMenu, ScaleMenu)
