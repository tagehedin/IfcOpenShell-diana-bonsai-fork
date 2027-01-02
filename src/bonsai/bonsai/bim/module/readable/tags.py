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

"""Where the tags of a drawing could stand instead: rooms, apartments, wall types, doors, windows and fire classes.

What is moved away from the thing it is about gets a line to it, with a dot."""

from __future__ import annotations

import functools
import math

import ifcopenshell.util.element
import numpy as np
import shapely
from mathutils import Vector

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.drawing_tags import autotag, linked, spots

from . import collect
from . import page as P

LEFT, RIGHT = "middle-left", "middle-right"
ROOMS = (autotag.APARTMENT, autotag.ROOM)
OPENINGS = (autotag.LITTERA, autotag.FIRE)
WITH_LEADER = 5.0  # what a line costs: a text at its own place is easier to read
BEYOND = 45.0  # mm round a room where its name is looked for a place, when it has none inside
FAR = 120.0  # mm from where the name of a large room stands that another place is looked for
DOT_INSIDE = 2.0  # mm from the room's edge to the dot of such a line


class Tag:
    def __init__(self, reader: collect.Reader, annotation, obj):
        frame = reader.frame
        self.annotation, self.obj = annotation, obj
        self.category = autotag.tag_category(annotation)
        said = linked.said_by(annotation)  # None as product: its link can't be seen now, so it stands where it stands
        self.product = reader.scene.about(said)[1] if said else tool.Drawing.get_assigned_product(annotation)
        self.boxes, self.strokes = reader.text(annotation, obj)
        self.is_boxed = bool(ifcopenshell.util.element.get_pset(annotation, "EPset_Annotation", "Symbol"))
        self.is_moved_by_hand = autotag.is_hand_moved(frame, obj, annotation)
        home = autotag.stored_placement(annotation, frame, autotag.CLEARED)
        self.home = home if home is not None else autotag.stored_placement(annotation, frame)

    @property
    def can_move(self) -> bool:
        about = linked.object_of(self.product) if self.product else None
        return about is not None and not self.is_moved_by_hand and not self.is_boxed and len(self.boxes) > 0


def notes(reader: collect.Reader, page: P.Page, movable: list) -> None:
    """The tags as notes on the page."""
    openings: dict[int, list[Tag]] = {}
    for annotation, obj in movable:
        tag = Tag(reader, annotation, obj)
        if not tag.can_move:
            page.add(P.Note(tag.boxes, tag.strokes, key=[tag]))
        elif tag.category in OPENINGS:
            openings.setdefault(tag.product.id(), []).append(tag)
        else:
            make, rank = (_room_places, 0) if tag.category in ROOMS else (_wall_places, 1)
            page.add(P.Note(tag.boxes, tag.strokes, make(reader, tag), rank, True, key=[tag]))
    for tags in openings.values():
        strokes = next((t.strokes for t in tags if not np.isnan(t.strokes).all()), P.no_strokes())
        page.add(P.Note(np.concatenate([t.boxes for t in tags]), strokes, _opening_places(reader, tags), 3, key=tags))


# ---------------------------------------------------------------- rooms and apartments


def _room_places(reader: collect.Reader, tag: Tag):
    @functools.cache
    def shape_on_paper():
        outline = autotag.room_polygon(reader.frame, tool.Ifc.get_object(tag.product))
        return outline and shapely.transform(outline, lambda p: np.array([reader.on(*q) for q in p]))

    def places(page: P.Page, i: int) -> P.Places:
        if (shape := shape_on_paper()) is None:
            return P.joined([])
        lines, size = reader.lines(tag.annotation)
        lines = [text for text, _align in lines]
        here = tag.boxes[:, :2].mean(0)
        within = _inside(lines, size, shape, here)
        if len(within) and page.judge(i, within.boxes, within.strokes).min() < P.ON_TEXT:
            return within  # on a line at worst
        return P.joined([within, _outside(lines, size, shape, here)])

    return places


def _grid(low, high, step: float = 0.0) -> np.ndarray:
    """step: mm, 0 = about 35 x 35 places, 1 mm apart at least"""
    step = step or float(np.clip(math.sqrt(max((high[0] - low[0]) * (high[1] - low[1]), 0.0)) / 35, 1.0, 5.0))
    x = np.arange(low[0], max(high[0], low[0]) + 0.01, step)
    y = np.arange(low[1], max(high[1], low[1]) + 0.01, step)
    return np.stack([g.ravel() for g in np.meshgrid(x, y)], axis=1)


def _set(lines: list[str], size: float, align: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(boxes seen from the place of the text, low corner, high corner)"""
    boxes = collect.text_boxes((0.0, 0.0), 0.0, [(line, align) for line in lines], size, collect.ROOM_AIR)
    return boxes, (boxes[:, :2] - boxes[:, 2:4] / 2).min(0), (boxes[:, :2] + boxes[:, 2:4] / 2).max(0)


def _inside(lines, size, shape, here) -> P.Places:
    boxes, low, high = _set(lines, size, LEFT)
    a, b = np.maximum(shape.bounds[:2], here - FAR), np.minimum(shape.bounds[2:], here + FAR)
    at = _grid(a - low, np.maximum(b - high, a - low))
    whole = shapely.box(at[:, 0] + low[0], at[:, 1] + low[1], at[:, 0] + high[0], at[:, 1] + high[1])
    size_ = (high - low).prod()
    shapely.prepare(shape)
    out = ~shapely.covers(shape, whole)
    beyond = np.zeros(len(at))
    beyond[out] = size_ - shapely.area(shapely.intersection(whole[out], shape))
    ok = beyond < 0.03 * size_
    if not ok.any():
        ok = beyond < beyond.min() + 0.1 * size_  # the room is smaller than its name
    at, beyond = at[ok], beyond[ok]
    away = np.hypot(*(at + (low + high) / 2 - here).T)
    return P.Places(
        boxes[None] + np.pad(at, ((0, 0), (0, 3)))[:, None],
        P.no_strokes(len(at)),
        0.02 * away + 0.5 * beyond,
        [("ROOM", tuple(p), LEFT, None) for p in at],
    )


def _outside(lines, size, shape, here) -> P.Places:
    """Beside the room, with a line to it from the first line of the text."""
    room = shape.buffer(-DOT_INSIDE)
    if room.is_empty:
        room = shape
    a = np.maximum(np.array(shape.bounds[:2]) - BEYOND, here - FAR)
    b = np.minimum(np.array(shape.bounds[2:]) + BEYOND, here + FAR)
    parts = []
    for align, side in ((LEFT, -1.0), (RIGHT, 1.0)):
        boxes, low, high = _set(lines, size, align)
        at = _grid(a, b, 4.0)
        whole = shapely.box(at[:, 0] + low[0], at[:, 1] + low[1], at[:, 0] + high[0], at[:, 1] + high[1])
        far = shapely.distance(whole, shape)
        ok = far > 1.0
        at, far = at[ok], far[ok]
        dots = shapely.get_coordinates(
            shapely.line_interpolate_point(shapely.shortest_line(room, shapely.points(at)), 0)
        )
        ok = (dots[:, 0] - at[:, 0]) * side > 0.5  # the line goes out from the text, not through it
        at, dots, far = at[ok], dots[ok], far[ok]
        strokes = P.no_strokes(len(at))
        strokes[:, 0, 0], strokes[:, 0, 1] = at, dots
        parts.append(
            P.Places(
                boxes[None] + np.pad(at, ((0, 0), (0, 3)))[:, None],
                strokes,
                WITH_LEADER + 4.0 + 0.2 * far,
                [("ROOM", tuple(p), align, tuple(d)) for p, d in zip(at, dots)],
            )
        )
    return P.joined(parts)


# ---------------------------------------------------------------- walls


def _wall_places(reader: collect.Reader, tag: Tag):
    """Beside the wall with a straight line to it, as Tags puts them (drawing_tags/spots.py)."""

    def places(_page: P.Page, _i: int) -> P.Places:
        frame, obj = reader.frame, linked.object_of(tag.product)
        lines, size = reader.lines(tag.annotation)
        low, high = autotag.local_bbox(obj)
        axis = 0 if (high.x - low.x) >= (high.y - low.y) else 1
        ends = [list((low + high) / 2), list((low + high) / 2)]
        ends[0][axis], ends[1][axis] = low[axis], high[axis]
        a, b = (np.array(reader.on(*frame.to_plane(obj.matrix_world @ Vector(e)))) for e in ends)
        length = float(np.hypot(*(b - a))) or 1e-6
        along, half = (b - a) / length, (high[1 - axis] - low[1 - axis]) / 2 * reader.mm
        normal, way = np.array((-along[1], along[0])), math.atan2(along[1], along[0])
        at = [np.zeros(0)]
        for stretch in autotag.free_stretches(obj, tag.product, axis, 0.0):
            s0, s1 = ((v - low[axis]) / max(high[axis] - low[axis], 1e-9) * length for v in stretch)
            edge = min(1.0, (s1 - s0) / 2)
            at.append(np.linspace(s0 + edge, s1 - edge, max(1, min(40, int((s1 - s0) / 1.5)))))
        at = np.concatenate(at)
        away = np.arange(spots.NEAR, spots.FAR + 8.0, 1.5)
        s, d = (g.ravel() for g in np.meshgrid(at, away))
        parts = []
        for turned in (way, way + math.pi / 2):
            angle = spots._readable(turned)
            steep = 0.0 if abs(math.sin(angle)) < 0.72 else 5.0
            for side in (1.0, -1.0):
                out = normal * side
                align = _hangs(out, angle)
                boxes = collect.text_boxes((0.0, 0.0), angle, [(line, align) for line, _a in lines], size)
                dots = a + along * s[:, None] + out * half
                start = dots + out * d[:, None]
                strokes = P.no_strokes(len(s))
                strokes[:, 0, 0], strokes[:, 0, 1] = start, dots - out * half
                cost = P.ON_INK * (0.6 * d + steep + 0.05 * np.abs(s - length / 2))
                what = [("WALL", tuple(p), align, tuple(q), angle) for p, q in zip(start, dots - out * half)]
                parts.append(P.Places(boxes[None] + np.pad(start, ((0, 0), (0, 3)))[:, None], strokes, cost, what))
        return P.joined(parts)

    return places


def _hangs(out: np.ndarray, angle: float) -> str:
    """How a text is set that lies out from the end of its line. out: on the paper, y down"""
    c, s = math.cos(angle), math.sin(angle)
    across, down = float(out @ (c, s)), float(out @ (-s, c))
    if abs(across) > abs(down):
        return LEFT if across > 0 else RIGHT
    return "top-middle" if down > 0 else "bottom-middle"


# ---------------------------------------------------------------- doors and windows


def _opening_places(reader: collect.Reader, tags: list[Tag]):
    """Along the wall, further out from it, or on its other side; with a line when it is far from its opening."""

    def places(_page: P.Page, _i: int) -> P.Places:
        frame, about = reader.frame, linked.object_of(tags[0].product)
        low, high = autotag.local_bbox(about)
        opening = np.array(reader.on(*frame.to_plane(about.matrix_world @ Vector(((low.x + high.x) / 2, 0.0, 0.0)))))
        half = (high.x - low.x) / 2 * reader.mm
        home, whose = [], []
        for k, tag in enumerate(tags):
            x, y, angle = _place_of(reader, tag.home)
            lines, size = reader.lines(tag.annotation)
            align = "center"
            home.append(collect.text_boxes((x, y), angle, [(line, align) for line, _a in lines], size))
            whose += [k] * len(lines)
        home = np.concatenate(home)
        angle = home[0, 4]
        along, out = np.array((math.cos(angle), math.sin(angle))), np.array((-math.sin(angle), math.cos(angle)))
        middle = home[:, :2].mean(0) - opening
        if middle @ out < 0:
            out = -out
        off, far = float(middle @ along), float(middle @ out)
        nearest = int(np.argmin((home[:, :2] - opening) @ out))
        parts = []
        for other in (False, True):
            way = -out if other else out
            s, d = (g.ravel() for g in np.meshgrid(np.arange(-18.0, 18.1, 1.5), np.arange(0.0, 15.1, 1.5)))
            move = along * s[:, None] + way * d[:, None] - (out * 2 * far if other else 0.0)
            boxes = home[None] + np.pad(move, ((0, 0), (0, 3)))[:, None]
            loose = (np.abs(off + s) > half + 1.0) | (d > 5.0)
            strokes = P.no_strokes(len(s))
            near = (
                int(np.argmin((home[:, :2] - opening) @ -out)) if other else nearest
            )  # of the two lines, the one next to the wall has the line
            start = boxes[:, near, :2] - way * (home[near, 3] - collect.AIR) / 2
            strokes[loose, 0, 0], strokes[loose, 0, 1] = start[loose], opening
            align = _hangs(way, angle)
            what = [
                ("OPENING", tuple(m), (whose[near], tuple(p), align, tuple(opening)) if has else None)
                for m, p, has in zip(move, start, loose)
            ]
            cost = 0.25 * np.abs(s) + 0.35 * d + WITH_LEADER * loose + (4.0 if other else 0.0)
            parts.append(P.Places(boxes, strokes, cost, what))
        return P.joined(parts)

    return places


def _place_of(reader: collect.Reader, matrix) -> tuple[float, float, float]:
    m = reader.frame.inverse @ matrix
    x_axis = m.to_3x3().col[0]
    x, y = reader.on(m.translation.x, m.translation.y)
    return x, y, -math.atan2(x_axis.y, x_axis.x)


# ---------------------------------------------------------------- into the file


def write(reader: collect.Reader, moved: list[P.Note]) -> int:
    """Puts the tags of these notes where they stand now. Returns how many."""
    frame, drawing = reader.frame, reader.drawing
    new = []
    count = 0
    for note in moved:
        kind, *rest = note.what
        if kind == "OPENING":
            (dx, dy), leader = rest
            for k, tag in enumerate(note.key):
                x, y, angle = _place_of(reader, tag.home)
                if leader and leader[0] == k:
                    _k, start, align, dot = leader
                    new.append(_again(reader, tag, start, angle, align, dot))
                elif _is_leader(tag.annotation):
                    new.append(_again(reader, tag, (x + dx, y + dy), angle, "center", None))
                else:
                    _shift(reader, tag, (x + dx, y + dy), angle)
                count += 1
        else:
            at, align, dot, *turned = rest
            tag = note.key[0]
            angle = turned[0] if turned else 0.0
            if dot is None and not _is_leader(tag.annotation):
                _shift(reader, tag, at, angle)
            else:
                new.append(_again(reader, tag, at, angle, align, dot))
            count += 1
    if new:
        group = tool.Drawing.get_drawing_group(drawing)
        tool.Ifc.run("group.assign_group", group=group, products=new)
        autotag.show_in_drawing(frame.camera, new)
    return count


def _is_leader(annotation) -> bool:
    return ifcopenshell.util.element.get_predefined_type(annotation) == "TEXT_LEADER"


def _shift(reader: collect.Reader, tag: Tag, at, angle: float) -> None:
    obj = tag.obj
    obj.matrix_world = reader.frame.tag_matrix(reader.back(*at), -angle)
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    autotag.write_placement(tag.annotation, obj.matrix_world, **_home(tag))


def _home(tag: Tag) -> dict:
    """Doors and windows remember where Tags wants them: as long as that is the same place they stay moved."""
    return {autotag.CLEARED: tag.home} if tag.category in OPENINGS else {}


def _again(reader: collect.Reader, tag: Tag, at, angle: float, align: str, dot):
    """The tag with or without a line instead of the one there is. Returns the new one."""
    frame, drawing = reader.frame, reader.drawing
    literals, home = autotag.current_literals(tag.annotation), tag.home
    category, product = tag.category, tag.product
    style = ifcopenshell.util.element.get_type(tag.annotation)
    look = ifcopenshell.util.element.get_pset(style, autotag.PSET, autotag.LOOK) or "" if style else ""
    words = [w for w in look.split() if w != autotag.LINES] + ([autotag.LINES] if dot else [])
    autotag.remove_tag(tag.annotation)
    target = autotag.Target(product, category, literals, reader.back(*at), -angle, align=align)
    if dot:
        target.line = [reader.back(*dot)]
    context = tool.Drawing.get_annotation_context(frame.target_view, "TEXT")
    made = autotag.create_tag(frame, drawing, context, autotag.get_style_type(category, True, " ".join(words)), target)
    obj = tool.Ifc.get_object(made)
    values = {} if category == autotag.WALL else {autotag.CLEARED: home}
    autotag.write_placement(made, obj.matrix_world, **values)
    return made
