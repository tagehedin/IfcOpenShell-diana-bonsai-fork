# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 diana-bonsai-fork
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

"""The notes of an open drawing, worked out once and drawn many times (fork, 2027-01-02).

A working drawing has more than a thousand dimensions and marks. decoration.py works out every line and letter of them
in Python each time the view is drawn, which takes most of half a second on a laptop, also when only the mouse moved.

Everything it draws goes through draw_lines, draw_batch and draw_label. While _recorder is set on BaseDecorator they
write down what they would have drawn instead, here, as on paper: PX pixels to the millimetre, from the corner of the
camera's frame. Panning and zooming in a camera view only moves and scales that, so the graphics card can do it.

A note is worked out anew when its object changes (the depsgraph says so), all of them when the IFC, the camera or a
setting has changed."""

from __future__ import annotations

import math
import traceback

import blf
import bpy
import gpu
import numpy as np
from bpy.app.handlers import persistent
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.fork_halo import halo

PX = 20.0  # pixels to a millimetre of paper in what is written down
MEASURE = 50.0  # the size letters are measured at; their width follows the size
MANY = 200  # so many changed objects, and all of them are worked out anew
KINDS = ("text", "dimension", "fall", "symbol")  # of DecoratorData

on = True  # off: every note is worked out at every redraw, as before


class Note:
    """What one object draws: [(verts (N,2), pairs (M,2), colour, width)], [(verts, triangles, colour)] and
    [(font, size, x, y, angle, colour, text)]."""

    __slots__ = ("data", "decorator", "editing", "labels", "lines", "obj", "tris")

    def __init__(self, obj, decorator, data):
        self.obj, self.decorator, self.data = obj, decorator, data
        self.lines, self.tris, self.labels = [], [], []
        self.editing = False


class Recorder:
    """Stands in for the graphics card while a note is worked out."""

    def __init__(self):
        self.note: Note | None = None
        self.origin = (0.0, 0.0)

    def _flat(self, verts) -> np.ndarray:
        return np.array([(v[0], v[1]) for v in verts], np.float64) - self.origin

    def shapes(self, kind: str, verts, colour, indices, width: float = 1.0) -> None:
        if not len(verts) or (indices is not None and not len(indices)):
            return
        flat = self._flat(verts)
        if not np.isfinite(flat).all():
            return
        if kind == "TRIS":
            indices = np.arange(len(flat)).reshape(-1, 3) if indices is None else np.array(indices)
            self.note.tris.append((flat, indices, tuple(colour)))
        else:
            indices = np.arange(len(flat)).reshape(-1, 2) if indices is None else np.array(indices)
            self.note.lines.append((flat, indices, tuple(colour), width))

    def label(self, font: int, size: float, pos, angle: float, colour, text: str) -> None:
        if text and math.isfinite(pos[0]) and math.isfinite(pos[1]):
            x, y = pos[0] - self.origin[0], pos[1] - self.origin[1]
            self.note.labels.append((font, size, x, y, angle, tuple(colour), text))


_widths: dict[tuple[int, str], tuple[float, float]] = {}


def dimensions(font: int, size: float, text: str) -> tuple[float, float]:
    """Width and height of a text, not rounded to whole pixels."""
    found = _widths.get((font, text))
    if found is None:
        if len(_widths) > 20000:
            _widths.clear()
        blf.size(font, MEASURE)
        found = _widths[(font, text)] = blf.dimensions(font, text)
    return found[0] * size / MEASURE, found[1] * size / MEASURE


class Group:
    """Some notes, as the graphics card has them."""

    def __init__(self, notes):
        lines, tris, self.labels = {}, {}, []
        for note in notes:
            for flat, pairs, colour, width in note.lines:
                lines.setdefault((colour, width), []).append((flat, pairs))
            for flat, three, colour in note.tris:
                tris.setdefault(colour, []).append((flat, three))
            self.labels += note.labels
        self.lines = {key: self._batch("LINES", found) for key, found in lines.items()}
        self.tris = {key: self._batch("TRIS", found) for key, found in tris.items()}

    @staticmethod
    def _batch(kind: str, found):
        counts = np.cumsum([0, *(len(flat) for flat, _ in found)])
        verts = np.zeros((counts[-1], 3), np.float32)
        verts[:, :2] = np.concatenate([flat for flat, _ in found])
        indices = np.concatenate([part + first for (_, part), first in zip(found, counts)]).astype(np.int32)
        name = "POLYLINE_UNIFORM_COLOR" if kind == "LINES" else "UNIFORM_COLOR"
        return batch_for_shader(gpu.shader.from_builtin(name), kind, {"pos": verts}, indices=indices)

    def draw_shapes(self, region) -> None:
        gpu.state.blend_set("ALPHA")
        if self.tris:
            shader = gpu.shader.from_builtin("UNIFORM_COLOR")
            shader.bind()
            for colour, batch in self.tris.items():
                shader.uniform_float("color", colour)
                batch.draw(shader)
        if self.lines:
            shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
            shader.bind()
            shader.uniform_float("viewportSize", (region.width, region.height))
            for (colour, width), batch in self.lines.items():
                shader.uniform_float("lineWidth", width)
                shader.uniform_float("color", colour)
                batch.draw(shader)

    def draw_labels(self, region, origin, scale: float) -> None:
        if not self.labels:
            return
        width, height, light = region.width, region.height, halo()
        fonts = {label[0] for label in self.labels}
        for font in fonts:
            blf.enable(font, blf.ROTATION)
            blf.enable(font, blf.SHADOW)
            blf.shadow(font, 6, *light)
        now = None
        for font, size, x, y, angle, colour, text in self.labels:
            size *= scale
            x, y = origin[0] + x * scale, origin[1] + y * scale
            far = size * (len(text) + 1)  # no letter is wider than it is high
            if x < -far or y < -far or x > width + far or y > height + far:
                continue
            size = max(round(size * 2) / 2 if size > 8 else round(size * 4) / 4, 1.0)  # not new letters at every step
            if now != (font, size, colour):
                blf.size(font, size)
                blf.color(font, *colour)
                now = (font, size, colour)
            blf.position(font, x, y, 0)
            blf.rotation(font, angle)
            blf.draw(font, text)
        for font in fonts:
            blf.disable(font, blf.ROTATION)
            blf.disable(font, blf.SHADOW)


class Notes:
    """All the notes of the open drawing."""

    def __init__(self):
        self.key = self.data = self.stamp = None
        self.width = 0.0  # mm on paper that the camera's frame is wide
        self.changed: set[str] = set()  # names of objects that have changed since they were worked out
        self.notes: dict[str, Note] = {}
        self.still: Group | None = None  # those that have not changed for a while
        self.lately: dict[str, Note] = {}  # those that have, so that not all are put together at every step of a move
        self.moving: Group | None = None

    def draw(self, context, pairs, data) -> bool:
        """pairs: [(object, its decorator)] of DecoratorData. Returns whether it could."""
        region = context.region
        frame = _frame_of(context, region)
        if frame is None:
            return False
        width, key, stamp = _paper_width(context), _settings(context), _ifc_stamp()
        if (
            key != self.key
            or abs(width - self.width) > 1e-3 * width  # the region has another shape
            or len(self.changed) > MANY
            or (data is not self.data and stamp != self.stamp)
        ):
            self.notes, self.lately, self.still, self.moving = {}, {}, None, None
            self.width = width
        elif data is not self.data:
            self._keep_same(pairs, data)
        self.key, self.data, self.stamp = key, data, stamp
        todo = [(obj, d) for obj, d in pairs if (n := self.notes.get(obj.name)) is None or self._is_old(n, data)]
        self.changed.clear()
        if todo:
            self._work_out(todo, context, data)
        if self.still is None:
            self.still = Group(n for name, n in self.notes.items() if name not in self.lately)
        if self.lately and self.moving is None:
            self.moving = Group(self.lately.values())
        self._show(region, frame)
        return True

    def _is_old(self, note: Note, data) -> bool:
        name = note.obj.name
        if name in self.changed or note.editing or note.obj.mode != "OBJECT":
            return True
        return any(data.get(kind, {}).get(name) is not note.data[i] for i, kind in enumerate(KINDS))

    def _keep_same(self, pairs, data) -> None:
        """The notes' data has been read again though nothing in the IFC changed, as when something is selected."""
        there = {}
        for obj, decorator in pairs:
            note = self.notes.get(name := obj.name)
            if note is None or note.obj != obj or note.decorator is not decorator:
                continue
            new = tuple(data.get(kind, {}).get(name) for kind in KINDS)
            if new == note.data:
                note.data = new
                there[name] = note
        if len(there) != len(self.notes):
            self.notes, self.still = there, None
            self.lately = {name: note for name, note in self.lately.items() if name in there}
            self.moving = None

    def _work_out(self, todo, context, data) -> None:
        from bonsai.bim.module.drawing.decoration import BaseDecorator

        paper, origin = _on_paper(context, self.width)
        recorder = Recorder()
        recorder.origin = origin
        few = bool(self.notes) and len(todo) <= MANY
        BaseDecorator._frame, BaseDecorator._recorder = {}, recorder
        try:
            for obj, decorator in todo:
                name = obj.name
                note = Note(obj, decorator, tuple(data.get(kind, {}).get(name) for kind in KINDS))
                note.editing = note.data[0] is not None and bool(tool.Drawing.get_text_props(obj).is_editing)
                recorder.note = note
                try:
                    decorator.decorate(paper, obj)
                except Exception:
                    _tell(obj)
                if few:
                    if name in self.notes and name not in self.lately:
                        self.still = None  # it has the old one
                    self.lately[name] = note
                self.notes[name] = note
        finally:
            BaseDecorator._frame = BaseDecorator._recorder = None
        self.moving = None
        if not few or len(self.lately) > MANY:
            self.still, self.lately = None, {}

    def _show(self, region, frame) -> None:
        corner, across = frame
        scale = across / (PX * self.width)
        groups = [g for g in (self.still, self.moving) if g is not None]
        with gpu.matrix.push_pop():
            gpu.matrix.multiply_matrix(Matrix.Translation((*corner, 0.0)) @ Matrix.Diagonal((scale, scale, 1.0, 1.0)))
            for group in groups:
                group.draw_shapes(region)
        for group in groups:
            group.draw_labels(region, corner, scale)


def _corners(camera) -> tuple[Vector, Vector]:
    """Lower left and lower right of what the camera sees, in the building."""
    frame = camera.data.view_frame(scene=bpy.context.scene)
    low = sorted(frame, key=lambda v: v.y)[:2]
    left, right = sorted(low, key=lambda v: v.x)
    turn = camera.matrix_world.normalized()
    return turn @ left, turn @ right


def _place(point: Vector, perspective, width: float, height: float) -> tuple[float, float]:
    at = perspective @ point
    return (at.x + 1) * width / 2, (at.y + 1) * height / 2


def _frame_of(context, region) -> tuple[tuple[float, float], float] | None:
    """Where the camera's lower left corner is in the region, and how wide its frame is, in pixels."""
    camera = context.scene.camera
    a, b = (_place(p, context.region_data.perspective_matrix, region.width, region.height) for p in _corners(camera))
    across = b[0] - a[0]
    return (a, across) if across > 1e-3 else None


class _LargeRegion:
    def __init__(self, region, times: float):
        self.width, self.height = region.width * times, region.height * times


class _OnPaper:
    """A context with a region so large that it has PX pixels to the millimetre."""

    def __init__(self, context, times: float):
        self._context, self.region = context, _LargeRegion(context.region, times)

    def __getattr__(self, name: str):
        return getattr(self._context, name)


def _on_paper(context, width: float):
    """The large context, and where the corner of the camera's frame is in it."""
    _, across = _frame_of(context, context.region)
    paper = _OnPaper(context, PX * width / across)
    return paper, _frame_of(paper, paper.region)[0]


def _paper_width(context) -> float:
    """How many mm of paper the camera's frame is wide, by the measure decoration.py has for mm."""
    region, zoom = context.region, context.space_data.region_3d.view_camera_zoom
    from bonsai.bim.module.drawing.decoration import BaseDecorator

    camera = context.scene.camera
    scale = tool.Drawing.get_scale_ratio(tool.Drawing.get_diagram_scale(camera)["Scale"])
    paper = scale * camera.data.ortho_scale * 1000
    _, across = _frame_of(context, region)
    said = BaseDecorator.camera_zoom_to_factor(None, zoom) * region.width
    return paper * across / said


def _settings(context) -> tuple:
    """What all the notes depend on, besides the IFC."""
    from bonsai.bim.module.drawing import drawing_font
    from bonsai.bim.module.drawing.decoration import BaseDecorator

    camera = context.scene.camera
    prefs = tool.Blender.get_addon_preferences()
    return (
        camera.as_pointer(),
        tuple(round(v, 6) for corner in _corners(camera) for v in corner),
        tuple(round(v, 6) for row in camera.matrix_world for v in row),
        camera.data.ortho_scale,
        tuple(prefs.decorations_colour),
        prefs.doc.magic_font_scale,
        drawing_font.is_old(),
        BaseDecorator.new_font_id,
    )


def _ifc_stamp() -> tuple:
    from bonsai.bim.ifc import IfcStore

    steps = len(IfcStore.history[-1]["operations"]) if IfcStore.history else 0
    return id(tool.Ifc.get()), IfcStore.last_transaction, len(IfcStore.history), len(IfcStore.future), steps


_views: dict[int, Notes] = {}  # of each 3D view
_seen: tuple = ()  # which objects of the drawing were visible at the last redraw
_told: set[tuple[str, str]] = set()


def others_are_seen(context) -> bool:
    """A note has been hidden or shown since the last redraw. Nothing in the IFC changes then."""
    global _seen
    camera = context.scene.camera
    collection = tool.Blender.get_object_bim_props(camera).collection if camera else None
    now = hash(tuple(o.as_pointer() for o in collection.all_objects if o.visible_get())) if collection else 0
    before, _seen = _seen, (camera.as_pointer() if camera else 0, now)
    return _seen != before


def _tell(obj) -> None:
    """One note that can not be drawn must not take the others with it."""
    fault = traceback.format_exc()
    if (obj.name, fault) not in _told:
        _told.add((obj.name, fault))
        print(f"The note {obj.name} can not be drawn:\n{fault}")


def draw(context, pairs, data) -> bool:
    """Draw the notes in the region that is drawn now. False when it can not: then they are drawn one by one."""
    if not on or context.scene.camera.data.type != "ORTHO":
        return False
    view = context.space_data.as_pointer()
    if view not in _views and len(_views) >= 4:
        _views.clear()
    notes = _views.setdefault(view, Notes())
    try:
        return notes.draw(context, pairs, data)
    except Exception:
        _views.pop(view, None)
        raise


def forget() -> None:
    _views.clear()


@persistent
def _on_depsgraph(_scene, depsgraph) -> None:
    views = [notes for notes in _views.values() if notes.notes]
    if not views:
        return
    for update in depsgraph.updates:
        if (update.is_updated_geometry or update.is_updated_transform) and isinstance(update.id, bpy.types.Object):
            name = update.id.name
            for notes in views:
                if name in notes.notes:
                    notes.changed.add(name)


@persistent
def _on_change_of_file(*_args) -> None:
    forget()


def register() -> None:
    handlers = bpy.app.handlers
    handlers.depsgraph_update_post.append(_on_depsgraph)
    for which in (handlers.load_post, handlers.undo_post, handlers.redo_post):
        which.append(_on_change_of_file)


def unregister() -> None:
    handlers = bpy.app.handlers
    for which, what in (
        (handlers.depsgraph_update_post, _on_depsgraph),
        (handlers.load_post, _on_change_of_file),
        (handlers.undo_post, _on_change_of_file),
        (handlers.redo_post, _on_change_of_file),
    ):
        if what in which:
            which.remove(what)
    forget()
