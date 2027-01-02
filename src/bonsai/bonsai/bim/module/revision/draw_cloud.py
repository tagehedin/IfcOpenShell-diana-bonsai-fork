# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2027 diana-bonsai-fork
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

"""Draw a revision cloud, in a drawing or straight on a sheet: two corners of a box, or point by point, then where the
triangle and its words go, then the words.

Steps knows how far one has come and nothing of Blender's windows, so the two tools are the same and can be tested."""

from __future__ import annotations

import math

import bpy
import ifcopenshell.api.pset
import numpy as np
from mathutils import Matrix

import bonsai.core.drawing
import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.draw_dimension import references
from bonsai.bim.module.draw_dimension.on_paper import OnPaper
from bonsai.bim.module.draw_dimension.operator import ORANGE
from bonsai.bim.module.sheet_view import display, draw_on_sheet, marks, pictures, session

from . import cloud, clouds, core

LEAST = 2.0  # mm on the paper: a smaller box is a click that was made twice
_job: dict = {}


class Steps:
    """Places are mm on the paper, y down. act() and click() answer MAKE when the cloud is complete, and DONE when one
    wants to stop."""

    def __init__(self, outline=()):
        self.given = [tuple(p) for p in outline]  # round what was selected: only the words are left
        self.points: list[tuple[float, float]] = []
        self.by_points = False
        self.outline = list(self.given)
        self.tip: tuple[float, float] | None = None
        self.words = ""
        self.stage = "NOTE" if self.given else "OUTLINE"

    # --- what is seen ---------------------------------------------------------------------------------------

    def corners(self, pointer) -> list[tuple[float, float]]:
        """The outline as it would be with the pointer where it is."""
        if self.stage != "OUTLINE" or not self.points:
            return self.outline
        if not self.by_points:
            return self._box(pointer)
        return [*self.points, self._straight(pointer)]

    def mark(self, pointer, height: float) -> dict | None:
        """The cloud as it is now, as the marks of a sheet are kept."""
        corners = self.corners(pointer)
        if len(corners) < 2 or max(math.dist(corners[0], p) for p in corners) < LEAST:
            return None
        out = {"cloud": corners, "h": height}
        if self.stage != "OUTLINE":
            out["tip"] = self.tip if self.stage == "WORDS" else tuple(pointer)
        if self.stage == "WORDS":
            out["note"] = self.words + "_"
        return out

    def figure(self, pointer, height: float) -> cloud.Figure:
        d = self.mark(pointer, height)
        return (
            cloud.figure(d["cloud"], None, d.get("tip"), d.get("note", ""), height) if d else cloud.Figure([], [], None)
        )

    def say(self) -> list[str]:
        """What to do now, and the keys."""
        if self.stage == "WORDS":
            return ["Type what has been changed", "Enter: done", "Esc: one step back"]
        if self.stage == "NOTE":
            return [
                "Click where the words go",
                "Enter: no words",
                "Esc: " + ("done" if self.given else "one step back"),
            ]
        if self.by_points:
            first = ("Click the first point", "Click the next point", "Click the next point")
            closes = ["Enter or C: close it"] if len(self.points) > 2 else []
            return [first[min(len(self.points), 2)], *closes, "P: a box", "Esc: " + self._back()]
        what = "Click the opposite corner" if self.points else "Click a corner of what has been changed"
        return [what, "P: point by point", "Esc: " + self._back()]

    def _back(self) -> str:
        return "one step back" if self.points else "done"

    def _box(self, pointer) -> list[tuple[float, float]]:
        (ax, ay), (bx, by) = self.points[0], pointer
        return [(ax, ay), (bx, ay), (bx, by), (ax, by)]

    def _straight(self, pointer) -> tuple[float, float]:
        return draw_on_sheet.straightened(self.points[-1], tuple(pointer))

    # --- what is done ---------------------------------------------------------------------------------------

    def click(self, at, near: float = 3.0) -> str:
        """near: how close to the first point a click closes the outline."""
        at = (float(at[0]), float(at[1]))
        if self.stage == "WORDS":
            return "MAKE"
        if self.stage == "NOTE":
            self.tip, self.stage = at, "WORDS"
            return ""
        if not self.points:
            self.points = [at]
        elif not self.by_points:
            box = self._box(at)
            if min(abs(at[0] - self.points[0][0]), abs(at[1] - self.points[0][1])) >= LEAST:
                self._close(box)
        elif len(self.points) > 2 and math.dist(at, self.points[0]) <= near:
            self._close(self.points)
        elif math.dist(at, self.points[-1]) > 0.5:
            self.points.append(self._straight(at))
        return ""

    def _close(self, outline) -> None:
        self.outline, self.stage = list(outline), "NOTE"

    def act(self, key: str, letter: str = "", ctrl: bool = False, paste: str = "") -> str:
        """key: as Blender calls it. letter: what it writes."""
        if self.stage == "WORDS":
            return self._write(key, letter, ctrl, paste)
        if key in {"ESC", "RIGHTMOUSE", "BACK_SPACE"}:
            return self._step_back()
        enter = key in {"RET", "NUMPAD_ENTER", "SPACE"}
        if self.stage == "NOTE":
            return "MAKE" if enter else ""
        if key == "P" and not ctrl:
            self.by_points = not self.by_points
            self.points = self.points[:1]
        elif enter or key == "C" and not ctrl:
            if not self.points:
                return "DONE" if enter else ""
            if self.by_points and len(self.points) > 2:
                self._close(self.points)
        return ""

    def _write(self, key: str, letter: str, ctrl: bool, paste: str) -> str:
        if key in {"RET", "NUMPAD_ENTER"}:
            return "MAKE"
        if key in {"ESC", "RIGHTMOUSE"}:
            self.stage, self.tip = "NOTE", None
        elif key == "BACK_SPACE":
            self.words = self.words[:-1]
        elif key == "V" and ctrl:
            self.words += cloud.clean(paste)
        elif letter and letter.isprintable() and not (ctrl and letter.isascii()):
            self.words += letter
        return ""

    def _step_back(self) -> str:
        if self.stage == "NOTE":
            if self.given:
                return "DONE"
            self.stage, self.outline = "OUTLINE", []
            if not self.by_points:
                return ""
        if not self.points:
            return "DONE"
        self.points.pop()
        return ""


def job(steps: Steps, on: str) -> dict:
    return {"on": on, "outline": steps.outline, "tip": steps.tip, "words": steps.words.strip() if steps.tip else ""}


# --- what is made ----------------------------------------------------------------------------------------------


def paper_scale(camera) -> float:
    """mm on the paper for a metre"""
    return 1000 * tool.Drawing.get_scale_ratio(tool.Drawing.get_diagram_scale(camera)["Scale"])


def _memo_to_use(ifc_file) -> tuple:
    """(the open change memo, what to tell). The first cloud starts one."""
    if not core.supported(ifc_file):
        return None, "This project is IFC2X3, which has no change memos: the cloud is there, but belongs to none"
    if memo := core.open_memo(ifc_file):
        return memo, ""
    memo = core.add_memo(ifc_file)
    return (
        memo,
        f"{core.label(memo)} has been started, and the cloud belongs to it. Give it a title under Changes in Sheets",
    )


class MakeCloud(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_make_cloud"
    bl_label = "Revision Cloud"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        memo, note = _memo_to_use(ifc_file)
        outline, tip, words = _job["outline"], _job["tip"], _job["words"]
        if _job["on"] == "SHEET":
            number = str(core.number_of(memo)) if memo else ""
            obj = marks.add_cloud(outline, tip, words, number, clouds.ON_SHEET)
            session.store()
        else:
            obj = self._in_drawing(context, ifc_file, outline, tip, words, memo)
        clouds.follow()
        _job["made"] = obj
        if note:
            self.report({"INFO"}, note)

    def _in_drawing(self, context, ifc_file, outline, tip, words, memo):
        camera = references.active_camera()
        obj = bonsai.core.drawing.add_annotation(
            tool.Ifc,
            tool.Collector,
            tool.Drawing,
            drawing=tool.Ifc.get_entity(camera),
            object_type=clouds.TYPE,
            relating_type=None,
            enable_editing=False,
        )
        context.view_layer.update()
        depth = (camera.matrix_world.inverted() @ obj.matrix_world.translation).z
        points, edges = list(outline), [(i, (i + 1) % len(outline)) for i in range(len(outline))]
        if tip:
            edges.append((len(points), len(points) + 1))
            points += [cloud.start_of_line(outline, tip), tip]
        flat = np.array(points, float) * (1, -1) / paper_scale(camera)
        middle = (flat[: len(outline)].min(axis=0) + flat[: len(outline)].max(axis=0)) / 2
        obj.matrix_world = camera.matrix_world @ Matrix.Translation((*middle, depth))
        obj.data.clear_geometry()
        obj.data.from_pydata([(*p, 0.0) for p in flat - middle], edges, [])
        obj.data.update()
        context.view_layer.update()
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        tool.Geometry.run_geometry_update_representation(obj=obj)
        element = tool.Ifc.get_entity(obj)
        element.Name, element.Description = "Revisionsmoln", words or None
        pset = ifcopenshell.api.pset.add_pset(ifc_file, product=element, name="EPset_Annotation")
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"Classes": clouds.CLASS})
        if memo:
            clouds.give(ifc_file, element, memo)
        return obj


# --- round what is selected ------------------------------------------------------------------------------------


def round_selected_in_drawing(context) -> list:
    camera = references.active_camera()
    scale, inverse = paper_scale(camera), np.array(camera.matrix_world.inverted())
    groups = []
    for obj in context.selected_objects:
        element = tool.Ifc.get_entity(obj)
        if obj.type == "CAMERA" or element is None or clouds.is_ours(element):
            continue
        corners = np.array(obj.bound_box, float) @ np.array(obj.matrix_world)[:3, :3].T + obj.matrix_world.translation
        flat = (corners @ inverse[:3, :3].T + inverse[:3, 3])[:, :2] * scale * (1, -1)
        if element.is_a("IfcAnnotation") and np.ptp(flat, axis=0).max() < 1.0:  # a text: as large as its words
            flat = _of_words(element, flat[0])
        groups.append([tuple(p) for p in flat])
    return cloud.around(groups)


def _of_words(element, at) -> np.ndarray:
    from bonsai.bim.module.drawing_tags import white

    literals = tool.Drawing.get_text_literal(tool.Ifc.get_object(element), return_list=True) or []
    rows = [row for literal in literals for row in (literal.Literal or "").replace("\\n", "\n").split("\n")]
    wide, high = max((white.text_width(row) for row in rows), default=5.0) / 2, max(len(rows), 1) * 2.0
    return at + np.array([(-wide, -high), (wide, -high), (wide, high), (-wide, high)])


def round_selected_on_sheet() -> list:
    groups = []
    for d, obj in (
        (d, o) for o in marks.objects() if o.select_get() and o[marks.KIND] != "cloud" for d in marks.as_data(o)
    ):
        x0, y0, x1, y1 = marks.box(d)
        room = d["h"] if "text" in d else 5.0  # box() leaves that much round it
        groups.append([(x0 + room, y0 + room), (x1 - room, y0 + room), (x1 - room, y1 - room), (x0 + room, y1 - room)])
    for obj in pictures.objects():
        if obj.select_get():
            groups.append(_rectangle(session.to_paper(obj.matrix_world.translation), pictures.size(obj)))
    for ref, obj in session.view_objects().items():
        if obj.select_get() and (entry := display._entries.get(ref)):
            groups.append(_rectangle(session.to_paper(obj.matrix_world.translation), (entry.width, entry.height)))
    return cloud.around(groups)


def _rectangle(middle, size) -> list:
    (x, y), (w, h) = middle, (size[0] / 2, size[1] / 2)
    return [(x - w, y - h), (x + w, y - h), (x + w, y + h), (x - w, y + h)]


# --- the tools -------------------------------------------------------------------------------------------------


class DrawCloud(OnPaper, bpy.types.Operator):
    bl_idname = "bim.fork_draw_cloud"
    bl_label = "Revision Cloud"
    bl_description = (
        "Round what has been changed. Click two corners, or press P and click point by point. Then click where the "
        "words go, and type them. It belongs to the change memo (PM) that is open"
    )

    around: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})  # round what is selected

    snaps = False

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or references.active_camera() is None:
            cls.poll_message_set("Open the drawing to write on first")
            return False
        if references.active_camera().data.type != "ORTHO":
            cls.poll_message_set("In a perspective there is no scale for it: draw the cloud on the sheet instead")
            return False
        return context.area is not None and context.area.type == "VIEW_3D" and context.mode == "OBJECT"

    def invoke(self, context, event):
        self.outline = round_selected_in_drawing(context) if self.around else []
        if self.around and not self.outline:
            self.report({"WARNING"}, "Select what has been changed first")
            return {"CANCELLED"}
        return super().invoke(context, event)

    def ready(self, context) -> None:
        self.steps, self.scale = Steps(self.outline), paper_scale(references.active_camera())

    def words(self) -> list[str]:
        return self.steps.say()

    def takes_figures(self) -> bool:
        return False

    @property
    def writes(self) -> bool:
        return True  # Backspace takes back a letter or a point

    def pointer(self) -> tuple[float, float]:
        x, y = self.paper.on_paper(self.mouse) * self.scale
        return float(x), float(-y)

    def act(self, context, event):
        if event.type == "LEFTMOUSE":
            answer = self.steps.click(self.pointer(), 12 / self.paper.px * self.scale)
        else:
            held = (event.ctrl or event.oskey) and not event.alt
            answer = self.steps.act(event.type, event.unicode, held, context.window_manager.clipboard)
        if answer == "MAKE":
            _job.clear()
            _job.update(job(self.steps, "DRAWING"))
            bpy.ops.bim.fork_make_cloud("EXEC_DEFAULT", True)
            if self.steps.given:
                return "DONE"
            by_points = self.steps.by_points
            self.steps = Steps()
            self.steps.by_points = by_points
        return answer

    def draw(self, u):
        figure = self.steps.figure(self.pointer(), clouds.IN_DRAWING)

        def seen(p):
            return self.paper.on_screen((p[0] / self.scale, -p[1] / self.scale))

        lines = []
        for points, closed in figure.lines:
            line = [seen(p) for p in ([*points, points[0]] if closed else points)]
            lines += [p for pair in zip(line, line[1:]) for p in pair]
        if self.steps.by_points and len(self.steps.points) == 1 and not lines:
            lines = [seen(self.steps.points[0]), np.array(self.mouse, float)]
        if figure.words:
            write(figure.words, seen(figure.words.at), self.paper.px / self.scale)
        what = self.steps.say()[0]
        if self.steps.stage != "OUTLINE" and self._is_outside(figure.words):
            what += ". Outside the drawing it is not printed"
        return lines, ORANGE, None, what

    def _is_outside(self, words: cloud.Words | None) -> bool:
        """Do the words end outside the frame of the drawing?"""
        props = tool.Drawing.get_camera_props(references.active_camera())
        ends = [self.steps.tip or self.pointer()]
        if words:
            long = len(words.text) * words.height * (-0.7 if words.anchor == "end" else 0.7)
            turn = math.radians(words.turn)
            ends.append((words.at[0] + math.cos(turn) * long, words.at[1] + math.sin(turn) * long))
        return any(abs(x) > props.width * self.scale / 2 or abs(y) > props.height * self.scale / 2 for x, y in ends)


def write(words: cloud.Words, at, px: float) -> None:
    """In the direction of the line, as it will stand. px: pixels for a mm."""
    import blf

    turn = math.radians(-words.turn)
    blf.size(0, max(words.height * px / 0.72, 1.0))
    if words.anchor == "end":
        long = blf.dimensions(0, words.text)[0]
        at = at - np.array((math.cos(turn), math.sin(turn))) * long
    blf.enable(0, blf.ROTATION)
    blf.rotation(0, turn)
    blf.color(0, *ORANGE)
    blf.position(0, float(at[0]), float(at[1]), 0)
    blf.draw(0, words.text)
    blf.disable(0, blf.ROTATION)


class DrawCloudOnSheet(draw_on_sheet.SheetModal, bpy.types.Operator):
    bl_idname = "bim.fork_sheet_draw_cloud"
    bl_label = "Revision Cloud on Sheet"
    bl_description = (
        "Round what has been changed, for instance a row in a table. Click two corners, or press P and click point by "
        "point. Then click where the words go, and type them. What belongs to a drawing is better drawn in the drawing"
    )

    around: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})

    def invoke(self, context, event):
        outline = round_selected_on_sheet() if self.around else []
        if self.around and not outline:
            self.report({"WARNING"}, "Select what has been changed on the sheet first")
            return {"CANCELLED"}
        self.begin(context)
        self.steps, self.at = Steps(outline), (0.0, 0.0)
        context.window.cursor_modal_set("CROSSHAIR")
        context.window_manager.modal_handler_add(self)
        self.tell(context)
        return {"RUNNING_MODAL"}

    def tell(self, context) -> None:
        context.workspace.status_text_set("   |   ".join(self.steps.say()))
        draw_on_sheet._overlay["mark"] = self.steps.mark(self.at, clouds.ON_SHEET)
        self.area.tag_redraw()

    def modal(self, context, event):
        try:
            return self._modal(context, event)
        except Exception:
            self.finish(context)
            raise

    def _modal(self, context, event):
        if session.sheet() is None:
            self.finish(context)
            return {"CANCELLED"}
        writing = self.steps.stage == "WORDS"
        if event.type in draw_on_sheet._PASS - ({"HOME"} if writing else set()):
            return {"PASS_THROUGH"}
        over = self.over_view(event)
        if event.type == "MOUSEMOVE":
            if over:
                self.at = self.mouse(event)
                self.tell(context)
            return {"RUNNING_MODAL"} if over else {"PASS_THROUGH"}
        if event.value not in {"PRESS", "DOUBLE_CLICK"} or event.type == "INBETWEEN_MOUSEMOVE":
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE" and not over or event.type == "Z" and event.ctrl:
            self.finish(context)
            return {"FINISHED", "PASS_THROUGH"}
        if event.type == "LEFTMOUSE":
            self.at = self.mouse(event)
            reach = draw_on_sheet.SNAP_PIXELS * draw_on_sheet.mm_per_pixel(self.region, self.space.region_3d)
            answer = self.steps.click(self.at, reach)
        else:
            held = (event.ctrl or event.oskey) and not event.alt
            answer = self.steps.act(event.type, event.unicode, held, context.window_manager.clipboard)
        if answer == "MAKE":
            _job.clear()
            _job.update(job(self.steps, "SHEET"))
            bpy.ops.bim.fork_make_cloud("EXEC_DEFAULT", True)
            if not self.steps.given:
                by_points = self.steps.by_points
                self.steps = Steps()
                self.steps.by_points = by_points
        if answer == "DONE" or answer and self.steps.given:
            self.finish(context)
            return {"FINISHED"}
        self.tell(context)
        return {"RUNNING_MODAL"}


# --- the words of one that is there ----------------------------------------------------------------------------


def chosen_cloud(context):
    """(the object, its words) of the cloud that is selected, in a drawing or on the open sheet."""
    obj = context.view_layer.objects.active
    if obj is None or not obj.select_get():
        return None
    if obj.get(marks.KIND) == "cloud":
        return obj, str(obj.get(marks.TEXT, ""))
    element = tool.Ifc.get_entity(obj) if tool.Ifc.get() else None
    return (obj, clouds.words_of(element)) if clouds.is_ours(element) else None


class CloudWords(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_cloud_words"
    bl_label = "What Has Been Changed"
    bl_description = "The words of the revision cloud. They also stand in the change memo"
    bl_options = {"REGISTER", "UNDO"}

    words: bpy.props.StringProperty(name="Words")

    @classmethod
    def poll(cls, context):
        if chosen_cloud(context) is None:
            cls.poll_message_set("Select a revision cloud first")
            return False
        if context.mode != "OBJECT":
            cls.poll_message_set("Leave Edit Mode first (Tab)")
            return False
        return True

    def invoke(self, context, event):
        self.words = chosen_cloud(context)[1]
        return context.window_manager.invoke_props_dialog(self, width=460, confirm_text="Done")

    def draw(self, context):
        row = self.layout.row()
        row.activate_init = True
        row.prop(self, "words", text="")

    def _execute(self, context):
        obj, _now = chosen_cloud(context)
        words = cloud.clean(self.words)
        if obj.get(marks.KIND) == "cloud":
            obj[marks.TEXT] = words
            _without_line_gets_one(obj, words)
            session.store()
        else:
            tool.Ifc.get_entity(obj).Description = words or None
            if _without_line_gets_one(obj, words):
                tool.Geometry.run_geometry_update_representation(obj=obj)
        clouds.follow()


def _without_line_gets_one(obj, words: str) -> bool:
    """A cloud that was made without words has nowhere to put them: the triangle then stands to the right of it."""
    chains = marks.lines_of(obj)
    if not words or len(chains) != 1:
        return False
    vertices = [v.co.copy() for v in obj.data.vertices]
    edges = [tuple(e.vertices) for e in obj.data.edges]
    right, top = max(v.x for v in vertices), max(v.y for v in vertices)
    sheet = obj.get(marks.KIND) == "cloud"
    mm = session.MM if sheet else 1 / paper_scale(references.active_camera())
    corner = max((v for v in vertices if v.x > right - 1e-6), key=lambda v: v.y)
    tip = corner.copy()
    tip.x, tip.y = right + 15 * mm, top + 5 * mm
    n = len(vertices)
    obj.data.clear_geometry()
    obj.data.from_pydata([*vertices, corner, tip], [*edges, (n, n + 1)], [])
    obj.data.update()
    return True
