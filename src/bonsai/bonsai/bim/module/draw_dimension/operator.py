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

"""Click a dimension: two places, then where its line goes."""

from __future__ import annotations

import blf
import bpy
import gpu
import ifcopenshell.util.element
import numpy as np
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

import bonsai.core.drawing
import bonsai.tool as tool
from bonsai.bim.module.drawing.helper import HALF_MM

from . import references
from .snap import Paper, Place

ORANGE, WHITE, SHADE = (0.95, 0.31, 0.12, 1.0), (0.93, 0.94, 0.93, 1.0), (0.13, 0.14, 0.15, 0.94)
ON_LINE_PX = 9.0  # this close to the line of another dimension it goes on that line
SQUARE = 0.01  # sine: this little off, the two places are straight across from each other
_job: dict = {}
_to_studs = False  # as the tool was left


def direction(places: list[Place], mouse, square: bool = False) -> np.ndarray:
    """Which way is measured. From a face: straight across it. Between corners: along the paper, and slanting only while
    the pointer is between them. square: never slanting."""
    way = None
    for place in places:
        if place.along is not None:
            way = np.array((-place.along[1], place.along[0]))
            break
    if way is None:
        a, b = np.array(places[0].at), np.array(places[-1].at)
        way = b - a
        far = np.linalg.norm(way)
        if far < 1e-6:
            return np.array((1.0, 0.0))
        way = way / far
        if abs(way[0]) > SQUARE and abs(way[1]) > SQUARE:
            low, high = np.minimum(a, b), np.maximum(a, b)
            out = np.maximum(low - mouse, mouse - high)
            if max(out) > 0:
                way = np.array((0.0, 1.0)) if out[0] > out[1] else np.array((1.0, 0.0))
    if square:
        way = np.array((0.0, 1.0)) if abs(way[1]) > abs(way[0]) else np.array((1.0, 0.0))
    # read from below or from the right, as on any drawing
    return -way if way[0] < -1e-6 or (abs(way[0]) <= 1e-6 and way[1] < 0) else way


def laid_out(
    places: list[Place], mouse, others=(), near: float = 0.0, square: bool = False
) -> tuple[list[Place], np.ndarray]:
    """The places in order, and the points of the dimension through the pointer."""
    mouse = np.asarray(mouse, float)
    way = direction(places, mouse, square)
    across = np.array((-way[1], way[0]))
    height = float(mouse @ across)
    beside = [float(p @ across) for p, w in others if abs(w[0] * way[1] - w[1] * way[0]) < SQUARE]
    if beside and abs((nearest := min(beside, key=lambda h: abs(h - height))) - height) < near:
        height = nearest
    order = sorted(places, key=lambda p: float(np.array(p.at) @ way))
    kept, points = [], []
    for place in order:
        along = float(np.array(place.at) @ way)
        if points and along - float(points[-1] @ way) < 1e-3:
            continue  # the same place once more
        kept.append(place)
        points.append(way * along + across * height)
    return kept, np.array(points).reshape(-1, 2)


def add_dimension(context, camera, world, measures: list | None) -> bpy.types.Object:
    """A dimension through these places in the building. Must run inside an IFC operator."""
    obj = bonsai.core.drawing.add_annotation(
        tool.Ifc,
        tool.Collector,
        tool.Drawing,
        drawing=tool.Ifc.get_entity(camera),
        object_type="DIMENSION",
        relating_type=None,
        enable_editing=False,
    )
    context.view_layer.update()
    inverse = camera.matrix_world.inverted()
    depth = (inverse @ obj.matrix_world.translation).z  # where Bonsai lays annotations: in front of the building
    references.draw_line(obj, [camera.matrix_world @ Vector((*(inverse @ p).xy, depth)) for p in world])
    if measures is not None:
        references.write(tool.Ifc.get_entity(obj), measures)
    references.forget()
    return obj


MIDDLE = "M: the middle of what you point at"


class MakeDimension(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_make_dimension"
    bl_label = "Dimension"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def _execute(self, context):
        obj = add_dimension(context, references.active_camera(), _job["points"], _job["measures"])
        _job["made"] = obj.name


class DrawDimension(bpy.types.Operator):
    bl_idname = "bim.fork_draw_dimension"
    bl_label = "Dimension"
    bl_description = (
        "Click two corners or faces, then where the line goes. Ctrl click adds more places to the same line. "
        "M: to the middle of a window, a column or a basin. S: measure partitions to their studs"
    )

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or references.active_camera() is None:
            cls.poll_message_set("Open the drawing to write on first")
            return False
        return context.area is not None and context.area.type == "VIEW_3D" and context.mode == "OBJECT"

    def invoke(self, context, event):
        self.area, self.region = context.area, context.region
        context.region_data.view_perspective = "CAMERA"
        self.paper = Paper(context, references.active_camera())
        self.paper.studs = _to_studs
        self.places: list[Place] = []
        self.hover: Place | None = None
        self.mouse = (event.mouse_region_x, event.mouse_region_y)
        self.adding = self.square = False
        self.others = self._others()
        self.handle = bpy.types.SpaceView3D.draw_handler_add(self.show, (), "WINDOW", "POST_PIXEL")
        context.window.cursor_modal_set("CROSSHAIR")
        self.timer = context.window_manager.event_timer_add(0.15, window=context.window)
        self.rested = True
        context.window_manager.modal_handler_add(self)
        self.tell(context)
        return {"RUNNING_MODAL"}

    def _others(self) -> list[tuple]:
        """The lines of the dimensions there are: (a point, the direction) on the paper."""
        out = []
        group = tool.Drawing.get_drawing_group(tool.Ifc.get_entity(self.paper.camera))
        for element in tool.Drawing.get_group_elements(group) if group else ():
            if element.is_a("IfcAnnotation") and ifcopenshell.util.element.get_predefined_type(element) == "DIMENSION":
                if there := references.line(element.id()):
                    ends = self.paper.flat(there[1])[[0, -1]]
                    if (long := np.linalg.norm(ends[1] - ends[0])) > 1e-6:
                        out.append((ends[0], (ends[1] - ends[0]) / long))
        return out

    def end(self, context) -> None:
        if self.handle is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.handle, "WINDOW")
            self.handle = None
            context.window_manager.event_timer_remove(self.timer)
            if context.window:  # none when another file is being opened
                context.window.cursor_modal_restore()
            context.workspace.status_text_set(None)
            self.area.tag_redraw()

    def cancel(self, context):
        self.end(context)

    def tell(self, context) -> None:
        context.workspace.status_text_set("   |   ".join(self.words()))

    def words(self) -> list[str]:
        if len(self.places) < 2:
            first = "Click the first corner or face" if not self.places else "Click the second"
            studs = "S: to the finished walls" if self.paper.studs else "S: to the studs of partitions"
            return [first, MIDDLE, studs, *(("Backspace: one back",) if self.places else ()), "Esc: done"]
        if self.adding:
            return ["Click one more place for the same line", MIDDLE]
        slants = all(p.along is None for p in self.places)
        straight = ("Shift: straight, also between the corners",) if slants else ()
        return [
            "Click where the line goes",
            "Ctrl click: one more place",
            *straight,
            "Backspace: one back",
            "Esc: start again",
        ]

    def modal(self, context, event):
        try:
            return self._modal(context, event)
        except Exception:
            self.end(context)
            raise

    def _modal(self, context, event):
        if references.active_camera() is not self.paper.camera or context.area != self.area:
            self.end(context)
            return {"CANCELLED"}
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN", "TRACKPADZOOM"}:
            return {"PASS_THROUGH"}
        if event.type == "TIMER":
            self.rest(context)
            return {"PASS_THROUGH"}
        if event.type == "INBETWEEN_MOUSEMOVE":
            return {"RUNNING_MODAL"}
        self.mouse = (event.mouse_region_x, event.mouse_region_y)
        inside = 0 <= self.mouse[0] < self.region.width and 0 <= self.mouse[1] < self.region.height
        self.adding = len(self.places) >= 2 and event.ctrl
        self.square = event.shift
        if not self.paper.look():
            return {"PASS_THROUGH"}
        if event.type == "LEFTMOUSE" and event.value in {"PRESS", "DOUBLE_CLICK"}:
            if not inside:
                self.end(context)
                return {"FINISHED", "PASS_THROUGH"}
            if len(self.places) < 2 or self.adding:
                place = self.paper.place(context, self.mouse)
                self.paper.middle = False
                if not self.places or np.linalg.norm(np.array(place.at) - np.array(self.places[-1].at)) > 1e-3:
                    self.places.append(place)
            else:
                self.make(context)
        elif event.value == "PRESS" and event.type in {"ESC", "RIGHTMOUSE", "RET", "NUMPAD_ENTER", "SPACE"}:
            if not self.places:
                self.end(context)
                return {"FINISHED"}
            self.places = []
        elif event.value == "PRESS" and event.type == "S" and not (event.ctrl or event.alt):
            global _to_studs
            self.paper.studs = _to_studs = not self.paper.studs
        elif event.value == "PRESS" and event.type == "M" and not (event.ctrl and not self.adding or event.alt):
            self.paper.middle = not self.paper.middle
        elif event.value == "PRESS" and event.type == "BACK_SPACE":
            self.places = self.places[:-1]
        elif event.type == "Z" and event.ctrl and event.value == "PRESS":
            self.end(context)  # undo takes back the last dimension, and the tool with it
            return {"FINISHED", "PASS_THROUGH"}
        looking = inside and (len(self.places) < 2 or self.adding)
        self.hover = self.paper.place(context, self.mouse, moving=True) if looking else None
        self.rested = not looking or self.hover.found
        self.tell(context)
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}

    def rest(self, context) -> None:
        """The pointer has stopped: time to look for what lies below the cut."""
        if self.rested or not self.paper.slow or not self.paper.look():
            return
        self.rested = True
        self.hover = self.paper.place(context, self.mouse)
        self.area.tag_redraw()

    def make(self, context) -> None:
        pointer = self.paper.on_paper(self.mouse)
        places, points = laid_out(self.places, pointer, self.others, ON_LINE_PX / self.paper.px, self.square)
        self.places, self.paper.middle = [], False
        if len(points) < 2:
            self.report({"WARNING"}, "The two places are in line with each other: there is nothing to measure that way")
            return
        measures = [references.note(p.element, self.paper.world(p.at)) for p in places]
        _job.clear()
        _job.update(points=[Vector(self.paper.world(p)) for p in points], measures=measures)
        bpy.ops.bim.fork_make_dimension("EXEC_DEFAULT", True)  # its own step: Ctrl Z takes one dimension at a time
        way = points[-1] - points[0]
        self.others.append((points[0], way / np.linalg.norm(way)))

    # --- what is shown meanwhile -----------------------------------------------------------------------------

    def show(self) -> None:
        try:
            if bpy.context.area != self.area or bpy.context.region != self.region or not self.paper.look():
                return
            self._show()
        except ReferenceError:  # the tool is gone, its drawing not yet
            return

    def _show(self) -> None:
        u = bpy.context.preferences.system.ui_scale
        screen, lines = self.paper.on_screen, []
        for place in [*self.places, *([self.hover] if self.hover and self.hover.found else [])]:
            x, y = screen(place.at)
            if place.along is not None:  # a face: a piece of it
                w = self.paper.to_px @ np.array(place.along)
                w = w / np.linalg.norm(w) * 16 * u
                lines += [(x - w[0], y - w[1]), (x + w[0], y + w[1])]
            else:
                r = 6 * u
                q = [(x - r, y - r), (x + r, y - r), (x + r, y + r), (x - r, y + r)]
                lines += [p for i in range(4) for p in (q[i], q[(i + 1) % 4])]
        shown = [*self.places, *([self.hover] if self.hover and (self.adding or len(self.places) == 1) else [])]
        labels = []
        if len(shown) >= 2:
            pointer = self.paper.on_paper(self.mouse)
            if len(self.places) == 1:  # the line is not placed yet: as it is measured, from place to place
                pointer = np.array(shown[0].at)
            _kept, points = laid_out(shown, pointer, self.others, ON_LINE_PX / self.paper.px, self.square)
            ends = [screen(p) for p in points]
            for place, end in zip(_kept, ends):
                lines += [tuple(screen(place.at)), tuple(end)]
            for (a, b), (p, q) in zip(zip(ends, ends[1:]), zip(points, points[1:])):
                lines += [tuple(a), tuple(b)]
                labels.append(((a + b) / 2, f"{np.linalg.norm(q - p) * 1000 - HALF_MM:.0f}"))
        gpu.state.blend_set("ALPHA")
        if lines:
            shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
            shader.uniform_float("viewportSize", (self.region.width, self.region.height))
            shader.uniform_float("lineWidth", 2 * u)
            shader.uniform_float("color", ORANGE)
            batch_for_shader(shader, "LINES", {"pos": [(float(x), float(y), 0.0) for x, y in lines]}).draw(shader)
        for (x, y), text in labels:
            _label(x, y, text, u)
        how = " (middle)" if self.paper.middle else " (studs)" if self.paper.studs else ""
        _label(self.mouse[0], self.mouse[1] - 34 * u, self.words()[0] + how, u)
        gpu.state.blend_set("NONE")


def _label(x: float, y: float, text: str, u: float) -> None:
    blf.size(0, 12 * u)
    wide, high = blf.dimensions(0, text)[0], 12 * u
    x0, y0, x1, y1 = x - wide / 2 - 6 * u, y - high / 2 - 3 * u, x + wide / 2 + 6 * u, y + high / 2 + 4 * u
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    shader.uniform_float("color", SHADE)
    batch_for_shader(shader, "TRI_FAN", {"pos": [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]}).draw(shader)
    blf.color(0, *WHITE)
    blf.position(0, x - wide / 2, y - high / 2 + 1 * u, 0)
    blf.draw(0, text)


class FollowMoved(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_dimensions_follow"
    bl_label = "Dimensions Follow"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        references.follow()
