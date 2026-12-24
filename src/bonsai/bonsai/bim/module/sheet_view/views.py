# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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

"""The views on the open sheet: go into one and back, crop it, line it up with another, create it again."""

from __future__ import annotations

import os

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np
from mathutils import Vector

import bonsai.tool as tool

from . import display, draw_on_sheet, placement, session, up_to_date

OVERLAP = 2.0  # mm: views may touch
_came_from: dict = {}  # {"sheet": id, "drawing": id, "file": the IFC file object}


def drawing_of(ref: int):
    entry = display._entries.get(ref)
    if entry is None or not entry.drawing:
        return None
    try:
        return tool.Ifc.get().by_guid(entry.drawing)
    except RuntimeError:
        return None


def selected() -> list[int]:
    return [ref for ref, obj in session.view_objects().items() if obj.select_get() and drawing_of(ref)]


def came_from():
    """The sheet the user went into a view from, while they are still away from it."""
    if not _came_from or _came_from["file"] != tool.Ifc.get() or session.collection() is not None:
        return None
    try:
        found = tool.Ifc.get().by_id(_came_from["sheet"])
    except RuntimeError:
        return None
    return found if found.is_a("IfcDocumentInformation") else None


# --- creating again --------------------------------------------------------------------------------------------


def _open(context, sheet) -> None:
    n, _differs = session.build(sheet)
    display.load()
    session.show(context)
    display.start()


def _follow_size(sheet) -> None:
    from bonsai.bim.module.drawing import sheeter

    sheeter.SheetBuilder().update_sheet_drawing_sizes(sheet)


def create_again(context, drawings: list, centres: dict | None = None) -> list[str]:
    """Create these drawings and show the sheet again. centres: new places on the sheet, mm. Returns what failed."""
    from bonsai.bim.module.drawing_publish import publish

    sheet = session.sheet()
    session.store()
    all_centres = {**session.centres(), **(centres or {})}
    camera = context.scene.camera
    before = tool.Ifc.get_entity(camera) if camera else None
    session.close()
    problems = []
    try:
        for drawing in drawings:
            if error := publish.rebuild_drawing(context, drawing):
                problems.append(f"{drawing.Name}: {error}")
        if before is not None and before not in drawings[-1:]:
            bpy.ops.bim.activate_drawing(drawing=before.id(), should_view_from_camera=False)
    finally:
        _follow_size(sheet)
        placement.store(sheet, all_centres)
        _open(context, sheet)
    return problems


class CreateViewsAgain(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_sheet_views_update"
    bl_label = "Update Views"
    bl_description = "Create the views on this sheet that no longer match the model again"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return session.sheet() is not None

    def _execute(self, context):
        up_to_date.finish()
        found = [d for ref in sorted(up_to_date.stale) if (d := drawing_of(ref)) is not None]
        if not found:
            self.report({"INFO"}, "All views match the model")
            return {"FINISHED"}
        problems = create_again(context, found)
        if problems:
            self.report({"ERROR"}, problems[0])
        else:
            self.report({"INFO"}, f"{len(found)} view{'' if len(found) == 1 else 's'} created again")
        return {"FINISHED"}


# --- into a view and back --------------------------------------------------------------------------------------


class EnterView(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_sheet_enter_view"
    bl_label = "Go Into View"
    bl_description = "Open this view to work in it, as with a double-click on it. Back to Sheet takes you back"
    bl_options = {"REGISTER", "UNDO"}

    ref: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return session.sheet() is not None

    def _execute(self, context):
        ref = self.ref or next(iter(selected()), 0)
        drawing = drawing_of(ref)
        if drawing is None:
            self.report({"ERROR"}, "Click a drawing on the sheet first")
            return {"CANCELLED"}
        sheet = session.sheet()
        session.store()
        session.close()
        _came_from.update(sheet=sheet.id(), drawing=drawing.id(), file=tool.Ifc.get())
        bpy.ops.bim.activate_drawing(drawing=drawing.id())
        _fill_window()
        self.report({"INFO"}, f"{drawing.Name}. Back to Sheet is at the top of the 3D view")
        return {"FINISHED"}


def _fill_window() -> None:
    for window, area, region, space in session._views():
        if space.region_3d.view_perspective == "CAMERA":
            with bpy.context.temp_override(window=window, screen=area.id_data, area=area, region=region):
                bpy.ops.view3d.view_center_camera()


class BackToSheet(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_sheet_back"
    bl_label = "Back to Sheet"
    bl_description = "Show the sheet again. The view is created again first if you have changed anything in it"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return came_from() is not None

    def _execute(self, context):
        from bonsai.bim.module.drawing_publish import publish

        if context.object is not None and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        sheet, error = came_from(), None
        try:
            drawing = tool.Ifc.get().by_id(_came_from["drawing"])
        except RuntimeError:
            drawing = None  # removed meanwhile
        if drawing is not None:
            path = str(publish.drawing_svg(drawing) or "")
            camera = tool.Ifc.get_object(drawing)
            moved = camera is not None and tool.Ifc.is_moved(camera)
            if not up_to_date.signature(path) or moved or up_to_date.is_stale(drawing, path):
                error = publish.rebuild_drawing(context, drawing)
                _follow_size(sheet)
        _came_from.clear()
        _open(context, sheet)
        if error:
            self.report({"ERROR"}, f"{drawing.Name} could not be created: {error}")
        return {"FINISHED"}


def draw_header(self, context) -> None:
    if (sheet := came_from()) is not None:
        number = tool.Drawing.get_sheet_identification(sheet) or sheet.Name or ""
        self.layout.operator("bim.fork_sheet_back", text=f"Back to Sheet {number}", icon="LOOP_BACK")


# --- crop ------------------------------------------------------------------------------------------------------


def _ratio(entry, drawing) -> float:
    """Model metres per paper millimetre."""
    pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing") or {}
    scale = pset.get("Scale") or ""
    try:
        return 0.001 / tool.Drawing.get_scale_ratio(scale)
    except Exception:
        return 0.0


def crop(context, ref: int, box: tuple[float, float, float, float]) -> list[str]:
    """box: left, top, right, bottom on the paper, mm. What is inside stays where it is on the sheet."""
    drawing, entry = drawing_of(ref), display._entries[ref]
    metres = _ratio(entry, drawing)
    cx, cy = session.centres()[ref]
    middle = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    camera = tool.Ifc.get_object(drawing) or tool.Drawing.import_drawing(drawing)
    matrix = camera.matrix_world.copy()
    matrix.translation = matrix @ Vector(((middle[0] - cx) * metres, (cy - middle[1]) * metres, 0.0))
    camera.matrix_world = matrix
    props = tool.Drawing.get_camera_props(camera.data)
    props.width, props.height = (box[2] - box[0]) * metres, (box[3] - box[1]) * metres
    pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing")
    size = {"Width": props.width, "Height": props.height}
    ifcopenshell.api.pset.edit_pset(tool.Ifc.get(), pset=tool.Ifc.get().by_id(pset["id"]), properties=size)
    tool.Drawing.sync_object_placement(camera)
    bpy.ops.bim.update_representation(obj=camera.name, ifc_representation_class="")
    return create_again(context, [drawing], {ref: middle})


class CropView(draw_on_sheet.SheetModal, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_sheet_crop"
    bl_label = "Crop View"
    bl_description = (
        "Draw a rectangle over the selected view: that part stays, in the same place on the sheet. "
        "The rectangle can also be larger than the view, to show more"
    )
    bl_options = {"REGISTER", "UNDO"}

    box: bpy.props.FloatVectorProperty(size=4, options={"HIDDEN", "SKIP_SAVE"})
    ref: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        if session.sheet() is None or len(selected()) != 1:
            cls.poll_message_set("Click one drawing on the sheet first")
            return False
        return True

    def invoke(self, context, event):
        self.ref = selected()[0]
        if not _ratio(display._entries[self.ref], drawing_of(self.ref)):
            self.report({"ERROR"}, "This view has no scale, so it can't be cropped here")
            return {"CANCELLED"}
        ref = self.ref
        self.begin(context)
        session.view_objects()[ref].select_set(True)
        self.first = None
        context.window.cursor_modal_set("CROSSHAIR")
        context.window_manager.modal_handler_add(self)
        self._tell(context, None)
        return {"RUNNING_MODAL"}

    def _tell(self, context, at) -> None:
        text = "Click the first corner of what shall be seen"
        if self.first and at:
            text = (
                f"Click the opposite corner    {abs(at[0] - self.first[0]):.0f} x {abs(at[1] - self.first[1]):.0f} mm"
            )
        context.workspace.status_text_set(f"{text}    Ctrl: snap    Esc: cancel")

    def modal(self, context, event):
        if session.sheet() is None or event.type in {"ESC", "RIGHTMOUSE"}:
            self.finish(context)
            return {"CANCELLED"}
        if event.type in draw_on_sheet._PASS or not self.over_view(event):
            return {"PASS_THROUGH"}
        x, y = self.mouse(event)
        reach = draw_on_sheet.SNAP_PIXELS * draw_on_sheet.mm_per_pixel(self.region, self.space.region_3d)
        snap = draw_on_sheet.snapped(x, y, reach) if event.ctrl else None
        at = snap or (x, y)
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            if self.first is None:
                self.first = at
            elif min(abs(at[0] - self.first[0]), abs(at[1] - self.first[1])) >= 10:
                a, b = self.first, at
                self.box = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
                self.finish(context)
                return self.execute(context)
        corners = draw_on_sheet.DrawOnSheet._corners(self.first, at) if self.first else []
        draw_on_sheet._overlay.update(points=corners, closed=True, snap=snap)
        self._tell(context, at)
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def _execute(self, context):
        if problems := crop(context, self.ref, tuple(self.box)):
            self.report({"ERROR"}, problems[0])
        return {"FINISHED"}


# --- line up ---------------------------------------------------------------------------------------------------


def _axes(ref: int):
    """(right, up, place, metres per mm) of a view in the model, or None for a view without a scale."""
    if (drawing := drawing_of(ref)) is None or not (metres := _ratio(display._entries[ref], drawing)):
        return None
    unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    m = ifcopenshell.util.placement.get_local_placement(drawing.ObjectPlacement)
    return m[:3, 0], m[:3, 1], m[:3, 3] * unit, metres


def lined_up(ref: int, to: int, axis: int, centre: float) -> tuple[float, bool]:
    """Where the view's centre goes (x for axis 0, y for axis 1), so that the same part of the building stands over
    or beside itself. When the two don't show the building from comparable sides: centre to centre, and False."""
    mine, other = _axes(ref), _axes(to)
    if mine and other and abs(mine[3] - other[3]) < 1e-9 and np.dot(mine[axis], other[axis]) > 0.9999:
        shift = float(np.dot(mine[2] - other[2], other[axis])) / other[3]
        return centre + (shift if axis == 0 else -shift), True
    return centre, False


class AlignViews(bpy.types.Operator):
    bl_idname = "bim.fork_sheet_align"
    bl_label = "Line Up Views"
    bl_description = (
        "Move the selected views so that the building lines up with the view you clicked last: walls over walls, "
        "floors beside floors. Views in different scales or directions line up by their middle"
    )
    bl_options = {"REGISTER", "UNDO"}

    axis: bpy.props.EnumProperty(items=[("0", "Above Each Other", ""), ("1", "Side by Side", "")])

    @classmethod
    def poll(cls, context):
        if session.sheet() is None or len(selected()) < 2:
            cls.poll_message_set("Select two or more drawings on the sheet. The one clicked last stays")
            return False
        return True

    def execute(self, context):
        refs, objects = selected(), session.view_objects()
        to = next((r for r in refs if objects[r] == context.view_layer.objects.active), refs[0])
        axis, by_middle = int(self.axis), 0
        for ref in refs:
            if ref == to:
                continue
            at = list(session.to_paper(objects[ref].matrix_world.translation))
            fixed = session.to_paper(objects[to].matrix_world.translation)
            at[axis], same = lined_up(ref, to, axis, fixed[axis])
            by_middle += not same
            objects[ref].location = session.to_world(*at)
        if by_middle:
            self.report({"INFO"}, f"{by_middle} lined up by the middle: another scale or direction")
        return {"FINISHED"}


# --- what to warn about ----------------------------------------------------------------------------------------


def _drawn_box(ref: int) -> tuple[float, float, float, float] | None:
    """Around the lines of a view, on the paper. Its frame is often far larger, and frames may well overlap."""
    entry, picture = display._entries.get(ref), display._pictures.get(f"view{ref}")
    centre = session.centres().get(ref)
    if entry is None or centre is None:
        return None
    left, top = centre[0] - entry.width / 2, centre[1] - entry.height / 2
    if picture is None or not len(picture.ends):
        return left, top, left + entry.width, top + entry.height
    (x0, y0), (x1, y1) = picture.ends.min(0), picture.ends.max(0)
    return left + float(x0), top + float(y0), left + float(x1), top + float(y1)


def warnings() -> list[str]:
    out = []
    boxes = {ref: box for ref in session.view_objects() if (box := _drawn_box(ref))}
    refs = sorted(boxes)
    for i, a in enumerate(refs):
        for b in refs[i + 1 :]:
            (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = boxes[a], boxes[b]
            if min(ax1, bx1) - max(ax0, bx0) > OVERLAP and min(ay1, by1) - max(ay0, by0) > OVERLAP:
                out.append(f"{session.view_name(a)} and {session.view_name(b)} overlap")
    width, height = session.paper_size()
    for ref, (x0, y0, x1, y1) in boxes.items():
        if min(x0, y0) < -OVERLAP or x1 > width + OVERLAP or y1 > height + OVERLAP:
            out.append(f"{session.view_name(ref)} goes outside the paper")
    return out


def check() -> None:
    """Called when the sheet has been read: compare its views with the model."""
    found = []
    for ref, entry in display._entries.items():
        if (drawing := drawing_of(ref)) is not None and os.path.exists(entry.path):
            found.append((ref, drawing, entry.path))
    up_to_date.start(found)


def draw_warnings(layout) -> None:
    for text in warnings():
        layout.label(text=text, icon="ERROR")
    if stale := [r for r in session.view_objects() if r in up_to_date.stale]:
        col = layout.column(align=True)
        for ref in stale:
            col.label(text=f"{session.view_name(ref)}: the model has changed", icon="ERROR")
        col.operator("bim.fork_sheet_views_update", icon="FILE_REFRESH")


def draw_align(layout) -> None:
    if len(selected()) > 1:
        row = layout.row(align=True)
        row.label(text="Line Up")
        row.operator("bim.fork_sheet_align", text="Above").axis = "0"
        row.operator("bim.fork_sheet_align", text="Beside").axis = "1"


classes = (CreateViewsAgain, EnterView, BackToSheet, CropView, AlignViews)


def register() -> None:
    bpy.types.VIEW3D_MT_editor_menus.append(draw_header)


def unregister() -> None:
    bpy.types.VIEW3D_MT_editor_menus.remove(draw_header)
