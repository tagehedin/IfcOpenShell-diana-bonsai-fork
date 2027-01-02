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

"""Draw lines and rectangles on the open sheet, and write texts straight onto it."""

from __future__ import annotations

import math

import bpy
from bpy_extras.view3d_utils import region_2d_to_location_3d
from mathutils import Vector

from bonsai.bim.module.model import fork_snap_switch

from . import display, marks, session

SNAP_PIXELS = 12
STRAIGHT = 3.0  # degrees: a line drawn nearly level or upright becomes so
_overlay: dict = {}  # what the running tool shows: points (paper mm), snap, caret
_PASS = {
    "MIDDLEMOUSE",
    "WHEELUPMOUSE",
    "WHEELDOWNMOUSE",
    "WHEELINMOUSE",
    "WHEELOUTMOUSE",
    "TRACKPADPAN",
    "TRACKPADZOOM",
}
_PASS |= {"HOME", "TIMER", "WINDOW_DEACTIVATE"}


class SheetDrawSettings(bpy.types.PropertyGroup):
    pen: bpy.props.FloatProperty(name="Pen", default=0.25)
    dash: bpy.props.StringProperty(name="Line Type", default="SOLID")
    arrow: bpy.props.BoolProperty(name="Arrow", default=False)
    height: bpy.props.FloatProperty(name="Text Height", default=2.5)


def settings():
    return bpy.context.window_manager.fork_sheet_draw


# --- where the mouse is ----------------------------------------------------------------------------------------


def paper_point(region, r3d, x: float, y: float) -> tuple[float, float]:
    return session.to_paper(region_2d_to_location_3d(region, r3d, (x, y), Vector((0, 0, 0))))


def mm_per_pixel(region, r3d) -> float:
    a, b = paper_point(region, r3d, 0, 0), paper_point(region, r3d, 100, 0)
    return max(abs(b[0] - a[0]) / 100, 1e-6)


def snapped(x: float, y: float, reach: float, own=()) -> tuple[float, float] | None:
    """The nearest corner within reach (mm): drawn lines, pictures, view frames, the paper, and the views' own lines."""
    points = list(own)
    for d in marks.placed():
        if "points" in d:
            points += [tuple(p) for p in d["points"]]
            ring = [*d["points"], d["points"][0]] if d.get("closed") else d["points"]
            points += [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) for a, b in zip(ring, ring[1:])]
    from . import pictures

    boxes = [(0.0, 0.0, *session.paper_size())]
    for obj in pictures.objects():
        (cx, cy), (w, h) = session.to_paper(obj.matrix_world.translation), pictures.size(obj)
        boxes.append((cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))
    for ref, (cx, cy) in session.centres().items():
        if entry := display._entries.get(ref):
            boxes.append((cx - entry.width / 2, cy - entry.height / 2, cx + entry.width / 2, cy + entry.height / 2))
    for x0, y0, x1, y1 in boxes:
        points += [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    near = min(points, key=lambda p: max(abs(p[0] - x), abs(p[1] - y)))
    if max(abs(near[0] - x), abs(near[1] - y)) <= reach:
        return near
    return display.nearest_end(x, y, reach)


def straightened(start, end) -> tuple[float, float]:
    dx, dy = end[0] - start[0], end[1] - start[1]
    if abs(dy) <= abs(dx) * math.tan(math.radians(STRAIGHT)):
        return end[0], start[1]
    if abs(dx) <= abs(dy) * math.tan(math.radians(STRAIGHT)):
        return start[0], end[1]
    return end


# --- shown while drawing ---------------------------------------------------------------------------------------


def draw_overlay(viewport, px_per_mm: float) -> None:
    """Called by display.draw, last of all."""
    if not _overlay:
        return
    points = [session.to_world(*p) for p in _overlay.get("points", ())]
    if len(points) > 1:
        ring = [*points, points[0]] if _overlay.get("closed") else points
        display._outline([p for pair in zip(ring, ring[1:]) for p in pair], display.SELECTED, 2.0, viewport)
    if snap := _overlay.get("snap"):
        r, p = 6 / px_per_mm * session.MM, session.to_world(*snap)
        c = [p + Vector(v) for v in ((-r, -r, 0), (r, -r, 0), (r, r, 0), (-r, r, 0))]
        display._outline([q for i in range(4) for q in (c[i], c[(i + 1) % 4])], (1.0, 0.45, 0.0, 1.0), 2.0, viewport)
    if caret := _overlay.get("caret"):
        display._outline([Vector(caret[0]), Vector(caret[1])], display.SELECTED, 2.0, viewport)


# --- lines -----------------------------------------------------------------------------------------------------


class SheetModal:
    """What the two tools share: they run in the 3D view that shows the sheet, also when started from the sidebar."""

    @classmethod
    def poll(cls, context):
        if session.sheet() is None or not session.shown_views():
            cls.poll_message_set("Open a sheet first")
            return False
        return True

    def begin(self, context) -> None:
        if context.object is not None and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        views = session.shown_views()
        found = next((v for v in views if v[1] == context.area), views[0])
        _window, self.area, self.region, self.space = found
        for obj in list(context.view_layer.objects.selected):
            if obj is not None:
                obj.select_set(False)

    def over_view(self, event) -> bool:
        """Over the sheet itself, not over a panel, a toolbar or another editor."""
        x, y = event.mouse_x, event.mouse_y
        inside = [r for r in self.area.regions if r.x <= x < r.x + r.width and r.y <= y < r.y + r.height]
        return bool(inside) and all(r.type == "WINDOW" for r in inside if r.width > 1)

    def mouse(self, event) -> tuple[float, float]:
        r3d = self.space.region_3d
        return paper_point(self.region, r3d, event.mouse_x - self.region.x, event.mouse_y - self.region.y)

    def switch(self, context, event) -> None:
        """Ctrl turns snapping on and off, as when drawing in the model."""
        fork_snap_switch.show(context)
        if fork_snap_switch.follow(event):
            self.area.tag_redraw()

    def finish(self, context) -> None:
        fork_snap_switch.hide(context)
        _overlay.clear()
        context.workspace.status_text_set(None)
        context.window.cursor_modal_restore()
        self.area.tag_redraw()

    def cancel(self, context):
        fork_snap_switch.hide(context)
        _overlay.clear()
        context.workspace.status_text_set(None)


class DrawOnSheet(SheetModal, bpy.types.Operator):
    bl_idname = "bim.fork_sheet_draw"
    bl_label = "Draw on Sheet"
    bl_description = (
        "Click the points. Ctrl turns snapping to corners and line ends on and off. Type a length in mm and press Enter. "
        "Right-click or Enter ends the line, a click on its first point closes it"
    )
    bl_options = {"REGISTER", "UNDO"}

    shape: bpy.props.EnumProperty(items=[("LINE", "Line", ""), ("RECTANGLE", "Rectangle", "")], options={"SKIP_SAVE"})

    def invoke(self, context, event):
        self.begin(context)
        self.points: list[tuple[float, float]] = []
        self.typed = ""
        self.at = (0.0, 0.0)
        context.window.cursor_modal_set("CROSSHAIR")
        context.window_manager.modal_handler_add(self)
        self._tell(context)
        return {"RUNNING_MODAL"}

    def _tell(self, context) -> None:
        if not self.points:
            text = "Click the first corner" if self.shape == "RECTANGLE" else "Click where the line begins"
        elif self.shape == "RECTANGLE":
            w, h = abs(self.at[0] - self.points[0][0]), abs(self.at[1] - self.points[0][1])
            text = f"Click the opposite corner    {w:.1f} x {h:.1f} mm"
            text += f"    Typed: {self.typed}   (width x height, Enter)" if self.typed else "    or type 60x40"
        else:
            length = math.dist(self.points[-1], self.at)
            text = f"Click the next point    {length:.1f} mm"
            text += (
                f"    Typed: {self.typed} mm (Enter)"
                if self.typed
                else "    Right-click or Enter: done    Backspace: undo"
            )
        context.workspace.status_text_set(f"{text}    Ctrl: snap on/off    Esc: cancel")

    def _follow(self, event) -> None:
        x, y = self.mouse(event)
        reach = SNAP_PIXELS * mm_per_pixel(self.region, self.space.region_3d)
        snap = snapped(x, y, reach, self.points) if fork_snap_switch.on else None
        first = self.points[0] if self.shape == "LINE" and len(self.points) > 2 else None
        if snap is None and first and max(abs(first[0] - x), abs(first[1] - y)) <= reach:
            snap = first
        self.at = snap or (float(round(x)), float(round(y)))
        if snap is None and self.points and self.shape == "LINE":
            self.at = straightened(self.points[-1], self.at)
        self._show(snap)

    def _show(self, snap=None) -> None:
        shown = [*self.points, self.at]
        if self.shape == "RECTANGLE" and self.points:
            shown = self._corners(self.points[0], self.at)
        _overlay.update(points=shown, closed=self.shape == "RECTANGLE", snap=snap)
        self.area.tag_redraw()

    @staticmethod
    def _corners(a, b) -> list[tuple[float, float]]:
        return [(a[0], a[1]), (b[0], a[1]), (b[0], b[1]), (a[0], b[1])]

    def _typed_point(self) -> tuple[float, float] | None:
        last = self.points[-1]
        dx, dy = self.at[0] - last[0], self.at[1] - last[1]
        try:
            numbers = [float(n.replace(",", ".")) for n in self.typed.lower().split("x")]
        except ValueError:
            return None
        if self.shape == "RECTANGLE":
            if len(numbers) != 2 or min(numbers) <= 0:
                return None
            return last[0] + math.copysign(numbers[0], dx or 1), last[1] + math.copysign(numbers[1], dy or 1)
        length = math.hypot(dx, dy)
        if len(numbers) != 1 or length < 1e-6:
            return None
        return last[0] + dx / length * numbers[0], last[1] + dy / length * numbers[0]

    def _place(self, context, point) -> bool:
        """True when the shape is complete."""
        self.typed = ""
        if self.points and math.dist(self.points[-1], point) < 0.05:
            return False
        if self.shape == "RECTANGLE" and self.points:
            if min(abs(point[0] - self.points[0][0]), abs(point[1] - self.points[0][1])) < 0.05:
                return False
            self.points = self._corners(self.points[0], point)
            return self._make(context, True)
        if self.shape == "LINE" and len(self.points) > 2 and math.dist(self.points[0], point) < 0.05:
            return self._make(context, True)
        self.points.append(point)
        return False

    def _make(self, context, closed: bool) -> bool:
        chosen = settings()
        obj = marks.add_line(self.points, closed, round(chosen.pen, 2), chosen.dash, chosen.arrow and not closed)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        return True

    def modal(self, context, event):
        if session.sheet() is None:
            self.finish(context)
            return {"CANCELLED"}
        self.switch(context, event)
        if event.type in _PASS:
            return {"PASS_THROUGH"}
        if event.type in {"MOUSEMOVE", "LEFT_CTRL", "RIGHT_CTRL"}:
            if not self.over_view(event):
                return {"PASS_THROUGH"}
            self._follow(event)
            self._tell(context)
            return {"RUNNING_MODAL"}
        if event.value != "PRESS":
            return {"RUNNING_MODAL"}
        done = False
        if event.type == "LEFTMOUSE":
            if not self.over_view(event):
                return {"PASS_THROUGH"}
            self._follow(event)
            done = self._place(context, self.at)
        elif event.type in {"RET", "NUMPAD_ENTER", "SPACE"} and self.typed:
            point = self._typed_point() if self.points else None
            if point is None:
                self.typed = ""
            else:
                done = self._place(context, point)
        elif event.type in {"RIGHTMOUSE", "RET", "NUMPAD_ENTER", "SPACE"}:
            if self.shape == "LINE" and len(self.points) > 1:
                done = self._make(context, False)
            elif self.shape == "RECTANGLE" and self.points and event.type != "RIGHTMOUSE":
                done = self._place(context, self.at)
            else:
                self.finish(context)
                return {"CANCELLED"}
        elif event.type == "ESC":
            self.finish(context)
            return {"CANCELLED"}
        elif event.type == "BACK_SPACE":
            if self.typed:
                self.typed = self.typed[:-1]
            elif self.points:
                self.points.pop()
        elif self.points and event.unicode and event.unicode in "0123456789.,xX":
            self.typed += event.unicode
        if done:
            self.finish(context)
            return {"FINISHED"}
        self._show()
        self._tell(context)
        return {"RUNNING_MODAL"}


# --- texts -----------------------------------------------------------------------------------------------------


class WriteOnSheet(SheetModal, bpy.types.Operator):
    bl_idname = "bim.fork_sheet_write"
    bl_label = "Write on Sheet"
    bl_description = "Click on the sheet and type, or drag a column first. Enter begins a new line, a click beside the text or Esc ends it"
    bl_options = {"REGISTER", "UNDO"}

    edit: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})  # name of the text object to change

    def invoke(self, context, event):
        self.begin(context)
        self.obj, self.new, self.before, self.pressed = None, True, "", None
        if self.edit and (obj := session.collection().objects.get(self.edit)) and obj.get(marks.KIND) == "text":
            self.new, self.before = False, str(obj[marks.TEXT])
            self._take(context, obj)
        context.window.cursor_modal_set("TEXT")
        context.window_manager.modal_handler_add(self)
        self._tell(context)
        return {"RUNNING_MODAL"}

    def _tell(self, context) -> None:
        text = "Click where the text begins, or drag as wide as its column    Esc: cancel" if self.obj is None else (
            "Type the text    Enter: new line    Ctrl+V: paste    Click beside it or Esc: done"
        )  # fmt: skip
        context.workspace.status_text_set(text)

    def _take(self, context, obj) -> None:
        self.obj, self.text = obj, str(obj[marks.TEXT])
        self.caret = len(self.text)
        obj.select_set(True)
        context.view_layer.objects.active = obj
        self._show()

    def _show(self) -> None:
        self.obj[marks.TEXT] = self.text
        marks.fit(self.obj)
        h, rows = (
            self.obj[marks.HEIGHT],
            marks.rows_of(self.text, self.obj[marks.HEIGHT], self.obj.get(marks.WIDTH, 0.0)),
        )
        row = max(i for i, (begins, _end) in enumerate(rows) if begins <= self.caret)
        before = self.text[rows[row][0] : self.caret]
        x = marks.text_size(before, h)[0] if before else 0.0
        y = -h * marks.SPACING * row
        m = session.MM
        _overlay["caret"] = [self.obj.matrix_world @ Vector((x * m, (y + dy) * m, 0)) for dy in (h * 0.25, -h * 1.3)]
        self.area.tag_redraw()

    def _insert(self, text: str) -> None:
        text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")
        text = "".join(c for c in text if c == "\n" or c.isprintable())
        self.text = self.text[: self.caret] + text + self.text[self.caret :]
        self.caret += len(text)

    def _end(self, context):
        self.finish(context)
        obj = self.obj
        if obj is None:
            return {"CANCELLED"}
        if not self.text.strip():
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(mesh)
            return {"CANCELLED"} if self.new else {"FINISHED"}
        return {"CANCELLED"} if self.text == self.before else {"FINISHED"}

    def modal(self, context, event):
        if session.sheet() is None:
            self.finish(context)
            return {"CANCELLED"}
        if self.obj is None:
            self.switch(context, event)
        else:
            fork_snap_switch.hide(context)  # the words are being typed
        if event.type in _PASS - {"HOME"} or event.type == "MOUSEMOVE":
            return {"PASS_THROUGH"}
        if event.type == "LEFTMOUSE" and event.value == "RELEASE" and self.pressed and self.obj is not None:
            width = self.mouse(event)[0] - self.pressed[0]  # let go after a drag: that is its column
            if width > 4 * self.obj[marks.HEIGHT] and not self.text:
                self.obj[marks.WIDTH] = float(round(width))
                self._show()
            self.pressed = None
        if event.value != "PRESS":
            return {"RUNNING_MODAL"}
        if self.obj is None:
            if event.type == "LEFTMOUSE":
                if not self.over_view(event):
                    return {"PASS_THROUGH"}
                x, y = self.mouse(event)
                reach = SNAP_PIXELS * mm_per_pixel(self.region, self.space.region_3d)
                at = (snapped(x, y, reach) if fork_snap_switch.on else None) or (float(round(x)), float(round(y)))
                height, self.pressed = round(settings().height, 2), at
                self._take(context, marks.add_text(at[0], at[1], "", height))
                self._tell(context)
            elif event.type in {"ESC", "RIGHTMOUSE"}:
                self.finish(context)
                return {"CANCELLED"}
            return {"RUNNING_MODAL"}
        if event.type in {"ESC", "LEFTMOUSE", "RIGHTMOUSE"}:
            return self._end(context)
        rows = self.text[: self.caret].split("\n")
        if event.type in {"RET", "NUMPAD_ENTER"}:
            if event.ctrl:
                return self._end(context)
            self._insert("\n")
        elif event.type == "BACK_SPACE":
            self.text = self.text[: max(self.caret - 1, 0)] + self.text[self.caret :]
            self.caret = max(self.caret - 1, 0)
        elif event.type == "DEL":
            self.text = self.text[: self.caret] + self.text[self.caret + 1 :]
        elif event.type == "LEFT_ARROW":
            self.caret = max(self.caret - 1, 0)
        elif event.type == "RIGHT_ARROW":
            self.caret = min(self.caret + 1, len(self.text))
        elif event.type == "HOME":
            self.caret -= len(rows[-1])
        elif event.type == "END":
            on = self.text.find("\n", self.caret)
            self.caret = len(self.text) if on < 0 else on
        elif event.type == "V" and (event.ctrl or event.oskey):
            self._insert(context.window_manager.clipboard)
        elif event.unicode and (not event.ctrl or event.alt) and not event.oskey:  # AltGr is Ctrl+Alt on Windows
            self._insert(event.unicode)
        self._show()
        return {"RUNNING_MODAL"}


class DoubleClickSheet(bpy.types.Operator):
    bl_idname = "bim.fork_sheet_double_click"
    bl_label = "Open What Is Under the Mouse"
    bl_description = "On a sheet: change a text, or go into a view"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        space = context.space_data
        if space is None or space.type != "VIEW_3D" or context.mode != "OBJECT":
            return False
        return session.collection() is not None and session.is_shown(space)

    def invoke(self, context, event):
        x, y = paper_point(context.region, context.region_data, event.mouse_region_x, event.mouse_region_y)
        point = session.to_world(x, y)
        for obj in marks.objects():
            if obj[marks.KIND] != "text" or not obj.data.vertices:
                continue
            at = obj.matrix_world.inverted() @ point
            xs, ys = [v.co.x for v in obj.data.vertices], [v.co.y for v in obj.data.vertices]
            if min(xs) <= at.x <= max(xs) and min(ys) <= at.y <= max(ys):
                bpy.ops.bim.fork_sheet_write("INVOKE_DEFAULT", edit=obj.name)
                return {"FINISHED"}
        for ref, (cx, cy) in session.centres().items():
            entry = display._entries.get(ref)
            if entry and entry.drawing and abs(x - cx) <= entry.width / 2 and abs(y - cy) <= entry.height / 2:
                bpy.ops.bim.fork_sheet_enter_view("INVOKE_DEFAULT", ref=ref)
                return {"FINISHED"}
        return {"PASS_THROUGH"}


# --- the looks -------------------------------------------------------------------------------------------------


def chosen(context, kind: str) -> list[bpy.types.Object]:
    return [o for o in marks.objects() if o[marks.KIND] == kind and o.select_get()]


class SheetMarkStyle(bpy.types.Operator):
    bl_idname = "bim.fork_sheet_mark_style"
    bl_label = "Change"
    bl_description = "For the selected ones, and for the next ones you draw"
    bl_options = {"REGISTER", "UNDO"}

    pen: bpy.props.FloatProperty(options={"SKIP_SAVE"})
    dash: bpy.props.StringProperty(options={"SKIP_SAVE"})
    arrow: bpy.props.IntProperty(default=-1, options={"SKIP_SAVE"})
    height: bpy.props.FloatProperty(options={"SKIP_SAVE"})
    width: bpy.props.FloatProperty(default=-1.0, options={"SKIP_SAVE"})  # 0: no column

    @classmethod
    def poll(cls, context):
        return session.sheet() is not None

    def execute(self, context):
        lines, texts, now = chosen(context, "line"), chosen(context, "text"), settings()
        if self.pen:
            now.pen = self.pen
            for obj in lines:
                obj[marks.PEN] = round(self.pen, 2)
        if self.dash:
            now.dash = self.dash
            for obj in lines:
                obj[marks.DASH] = self.dash
        if self.arrow >= 0:
            now.arrow = bool(self.arrow)
            for obj in lines:
                obj[marks.ARROW] = self.arrow
        if self.height:
            now.height = self.height
            for obj in texts:
                obj[marks.HEIGHT] = round(self.height, 2)
                marks.fit(obj)
        if self.width >= 0:
            for obj in texts:
                obj[marks.WIDTH] = round(self.width, 1)
                marks.fit(obj)
        display.redraw()
        return {"FINISHED"}


def _named_row(col, name: str):
    split = col.split(factor=0.16, align=True)
    split.label(text=name)
    return split.row(align=True)


def draw_buttons(layout, context) -> None:
    now = settings()
    col = layout.column(align=True)
    row = col.row(align=True)
    row.operator("bim.fork_sheet_draw", text="Line", icon="IPO_LINEAR").shape = "LINE"
    row.operator("bim.fork_sheet_draw", text="Rectangle", icon="MESH_PLANE").shape = "RECTANGLE"
    row.operator("bim.fork_sheet_write", text="Text", icon="FONT_DATA")
    row.operator("bim.fork_sheet_draw_cloud", text="Cloud", icon="OUTLINER_DATA_VOLUME")
    lines, texts = chosen(context, "line"), chosen(context, "text")
    if lines or not texts:
        first = lines[0] if lines else None
        pen = first[marks.PEN] if first else now.pen
        dash = first.get(marks.DASH, "SOLID") if first else now.dash
        arrow = bool(first.get(marks.ARROW)) if first else now.arrow
        row = _named_row(col, "Pen")
        for value in marks.PENS:
            row.operator("bim.fork_sheet_mark_style", text=f"{value:g}", depress=abs(pen - value) < 0.005).pen = value
        row = col.row(align=True)
        for key, name in (("SOLID", "Solid"), ("DASHED", "Dashed"), ("DASHDOT", "Dash-dot")):
            row.operator("bim.fork_sheet_mark_style", text=name, depress=dash == key).dash = key
        row.operator("bim.fork_sheet_mark_style", text="Arrow", depress=arrow).arrow = int(not arrow)
    if texts or not lines:
        height = texts[0][marks.HEIGHT] if texts else now.height
        row = _named_row(col, "Text")
        for value in (1.8, 2.5, 3.5, 5.0, 7.0):
            on = abs(height - value) < 0.005
            row.operator("bim.fork_sheet_mark_style", text=f"{value:g}", depress=on).height = value


classes = (SheetDrawSettings, DrawOnSheet, WriteOnSheet, DoubleClickSheet, SheetMarkStyle)
_keymaps: list = []


def register() -> None:
    bpy.types.WindowManager.fork_sheet_draw = bpy.props.PointerProperty(type=SheetDrawSettings)
    if (keys := bpy.context.window_manager.keyconfigs.addon) is not None:
        keymap = keys.keymaps.new(name="3D View", space_type="VIEW_3D")
        item = keymap.keymap_items.new("bim.fork_sheet_double_click", "LEFTMOUSE", "DOUBLE_CLICK")
        _keymaps.append((keymap, item))


def unregister() -> None:
    for keymap, item in _keymaps:
        keymap.keymap_items.remove(item)
    _keymaps.clear()
    del bpy.types.WindowManager.fork_sheet_draw
