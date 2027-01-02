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

"""Where the texts of a working drawing go: rooms and apartments on white paper in the room, wall types beside the wall
with a straight line to it. A text that stands somewhere already, put there by the tool or by hand, stays."""

from __future__ import annotations

import math
import os
import re

import numpy as np
from mathutils import Vector

import bonsai.tool as tool

from . import dot_leader, linked, white

LINE = 4.13  # mm from line to line in a text of 2.5 mm
AIR = 0.5  # mm around a text
NEAR, FAR = 3.0, 17.0  # mm from the wall to the text
FAR_IN_ROOM = 150.0  # mm from where the name of a room is wished to where it is looked for a place
MIDDLE, LEFT = "center", "middle-left"


def is_free(target, options) -> bool:
    """Whether the target is one that looks for its place."""
    from . import autotag

    return bool(target.line) or options.large and target.category in (autotag.ROOM, autotag.APARTMENT)


def _written(target) -> list[str]:
    if linked.is_linked(target.product):
        return [t for t in (linked.text_of(x, target.product) for x in target.literals) if t]
    return [t for t in (tool.Drawing.replace_text_literal_variables(x, target.product) for x in target.literals) if t]


def size_of(target) -> tuple[float, float]:
    """mm on paper, with a little air."""
    texts, part = _written(target), target.size / 2.5
    width = max((white.text_width(t) for t in texts), default=0.0) * part
    return width + 2 * AIR, (len(texts) - 1) * LINE * part + target.size + 2 * AIR


class Sheet:
    """The drawing's paper: metres in the drawing's plane to mm on paper and back."""

    def __init__(self, frame, drawing, skip):
        import bonsai.bim.module.drawing.helper as helper

        self.left, right, low, self.top = helper.ortho_view_frame(frame.camera.data)[:4]
        self.mm = 1000.0 * frame.scale
        document = tool.Drawing.get_drawing_document(drawing)
        path = tool.Drawing.get_document_uri(document) if document else None
        if path and os.path.isfile(path):
            skip = {*skip, *self.gone(path)}
        self.paper = white.Paper.of(
            path, (right - self.left) * self.mm, (self.top - low) * self.mm, skip, white.CABINET * self.mm
        )

    @staticmethod
    def gone(path: str) -> set[str]:
        """Notes in the picture of the drawing that have been deleted since it was made."""
        with open(path, encoding="utf-8") as picture:
            guids = set(re.findall(r"GlobalId-([0-9A-Za-z_$]{22})", picture.read()))
        return (
            guids
            - {e.GlobalId for e in tool.Ifc.get().by_type("IfcAnnotation")}
            - {e.GlobalId for e in tool.Ifc.get().by_type("IfcElement")}
        )

    def on(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.left) * self.mm, (self.top - y) * self.mm

    def back(self, x: float, y: float) -> tuple[float, float]:
        return x / self.mm + self.left, self.top - y / self.mm


def settle(frame, drawing, targets: list, ours: dict, options) -> set:
    """Gives every one of the targets that has no good place one. Returns the keys of those that stay where they are."""
    from . import autotag

    if not targets:
        return set()
    stays, looking, leaves = set(), [], []
    for target in targets:
        key = (target.product.id(), target.category)
        if (found := ours.get(key)) and stands(frame, target, found[0]):
            stays.add(key)
        else:
            looking.append(target)
            leaves += [a.GlobalId for a in found or ()]
    if not looking:
        return stays
    sheet = Sheet(frame, drawing, leaves)
    order = {autotag.APARTMENT: 0, autotag.ROOM: 1, autotag.WALL: 2}
    for target in sorted(looking, key=lambda t: order.get(t.category, 3)):
        if target.category == autotag.WALL:
            _beside_wall(frame, sheet, target)
        else:
            _in_room(frame, sheet, target)
    return stays


def points_into(frame, target, annotation) -> bool:
    """Whether a room's name that stands outside it still has its line to the room."""
    from . import autotag

    obj, about = tool.Ifc.get_object(annotation), tool.Ifc.get_object(target.product)
    if obj is None or about is None or annotation.ObjectType != "TEXT_LEADER":
        return False
    place, outline = dot_leader.points(obj), autotag.room_polygon(frame, about)
    if len(place) < 2 or outline is None:
        return False
    import shapely

    return outline.buffer(0.05).contains(shapely.Point(frame.to_plane(place[-1])))


def stands(frame, target, annotation) -> bool:
    """Whether a tag that is there already stands well: where somebody put it, or still at what it is about."""
    from . import autotag

    obj = tool.Ifc.get_object(annotation)
    about = linked.object_of(target.product)
    if target.category in (autotag.ROOM, autotag.APARTMENT) and points_into(frame, target, annotation):
        return True
    if obj is None or about is None or bool(target.line) != (annotation.ObjectType == "TEXT_LEADER"):
        return False
    if target.line:
        place = dot_leader.points(obj)
        if len(place) < 2:
            return False
        low, high = autotag.local_bbox(about)
        at = about.matrix_world.inverted() @ place[-1]
        return all(low[i] - 0.02 <= at[i] <= high[i] + 0.02 for i in (0, 1))
    if autotag.is_hand_moved(frame, obj, annotation):
        return True
    outline = autotag.room_polygon(frame, about)
    if outline is None:
        return False
    import shapely

    return outline.buffer(0.05).contains(shapely.Point(frame.to_plane(obj.matrix_world.translation)))


def _in_room(frame, sheet: Sheet, target) -> None:
    from . import autotag

    obj = tool.Ifc.get_object(target.product)
    width, height = size_of(target)
    outline = autotag.room_polygon(frame, obj)
    wish = target.xy
    if target.category == autotag.APARTMENT and outline is not None:
        wish = _inside_the_door(frame, target.product, outline) or wish
    x, y = sheet.on(*wish)
    if outline is not None:
        import shapely

        x0, y1 = sheet.on(*outline.bounds[:2])
        x1, y0 = sheet.on(*outline.bounds[2:])
        # in a large room only round where it would stand: a walkway round a courtyard has a million places
        x0, x1 = max(x0, min(x, x1) - FAR_IN_ROOM), min(x1, max(x, x0) + FAR_IN_ROOM)
        y0, y1 = max(y0, min(y, y1) - FAR_IN_ROOM), min(y1, max(y, y0) + FAR_IN_ROOM)
        across = np.arange(x0 + width / 2, max(x1 - width / 2, x0 + width / 2) + 0.01, 1.0)
        down = np.arange(y0 + height / 2, max(y1 - height / 2, y0 + height / 2) + 0.01, 1.0)
        cx, cy = (v.ravel() for v in np.meshgrid(across, down))
        ink = sheet.paper.sums(cx, cy, width, height)
        px, py = sheet.back(cx, cy)
        half_w, half_h = width / 2 / sheet.mm, height / 2 / sheet.mm
        boxes = shapely.box(px - half_w, py - half_h, px + half_w, py + half_h)
        shapely.prepare(outline)
        over = ~shapely.covers(outline, boxes)
        outside = np.zeros(len(boxes))
        outside[over] = shapely.area(boxes[over]) - shapely.area(shapely.intersection(boxes[over], outline))
        ink = ink + outside * sheet.mm**2 * white.TEXT + 0.5 * np.hypot(cx - x, cy - y)
        best = int(np.argmin(ink))
        x, y = float(cx[best]), float(cy[best])
    sheet.paper.take(x, y, width, height)
    lines = len(_written(target))
    target.xy = sheet.back(x - width / 2 + AIR, y - (lines - 1) * LINE * target.size / 2.5 / 2)
    target.align = LEFT


def _inside_the_door(frame, space, outline):
    """A place inside the door that leads into the apartment."""
    import ifcopenshell.util.element
    import shapely

    from bonsai.bim.module.apartment import core

    from . import autotag

    others = [
        p
        for r in core.rooms_of(core.apartment_of(space))
        if r != space and (o := tool.Ifc.get_object(r)) and (p := autotag.room_polygon(frame, o)) is not None
    ]
    storey = ifcopenshell.util.element.get_container(space) or ifcopenshell.util.element.get_aggregate(space)
    for door in tool.Ifc.get().by_type("IfcDoor"):
        obj = tool.Ifc.get_object(door)
        if obj is None or ifcopenshell.util.element.get_container(door) != storey:
            continue
        low, high = autotag.local_bbox(obj)
        at = shapely.Point(frame.to_plane(obj.matrix_world @ Vector(((low.x + high.x) / 2, 0.0, 0.0))))
        if outline.distance(at) < 0.45 and all(p.distance(at) > 0.45 for p in others):
            near = shapely.ops.nearest_points(outline, at)[0]
            away = Vector((near.x - at.x, near.y - at.y))
            if away.length > 1e-4:
                spot = Vector((near.x, near.y)) + away.normalized() * 0.8
                return spot.x, spot.y
    return None


def _beside_wall(frame, sheet: Sheet, target) -> None:
    from . import autotag

    obj = linked.object_of(target.product)
    width, height = size_of(target)
    low, high = autotag.local_bbox(obj)
    axis = 0 if (high.x - low.x) >= (high.y - low.y) else 1
    ends = [list((low + high) / 2), list((low + high) / 2)]
    ends[0][axis], ends[1][axis] = low[axis], high[axis]
    a, b = (np.array(sheet.on(*frame.to_plane(obj.matrix_world @ Vector(e)))) for e in ends)
    length = float(np.hypot(*(b - a))) or 1e-6
    along, half = (b - a) / length, (high[1 - axis] - low[1 - axis]) / 2 * sheet.mm
    normal = np.array((-along[1], along[0]))
    way = math.atan2(along[1], along[0])
    best = None
    for stretch in autotag.free_stretches(obj, target.product, axis, 0.0):
        s0, s1 = ((v - low[axis]) / max(high[axis] - low[axis], 1e-9) * length for v in stretch)
        edge = min(1.0, (s1 - s0) / 2)
        for s in np.linspace(s0 + edge, s1 - edge, max(1, min(24, int((s1 - s0) / 2.0)))):
            dot = a + along * s
            for turned in (way, way + math.pi / 2):
                angle = _readable(turned)
                lies_along = turned == way
                reach = (height if lies_along else width) / 2
                steep = 0.0 if abs(math.sin(angle)) < 0.72 else 5.0  # a text that lies is easier to read
                for side in (1.0, -1.0):
                    for away in np.arange(NEAR, FAR, 1.5):
                        middle = dot + normal * side * (half + away + reach)
                        start = dot + normal * side * (half + away)
                        cost = 0.6 * away + steep + 0.05 * abs(s - length / 2)
                        if best is not None and cost >= best[0]:
                            break
                        cost += sheet.paper.covers(*middle, width, height, angle) + sheet.paper.crosses(
                            start, dot + normal * side * half
                        )
                        if best is None or cost < best[0]:
                            best = cost, dot, start, middle, angle, normal * side
    if best is None:
        return
    _cost, dot, start, middle, angle, out = best
    sheet.paper.take(*middle, width, height, angle)
    target.xy, target.line, target.angle = sheet.back(*start), [sheet.back(*dot)], -angle
    c, s = math.cos(angle), math.sin(angle)
    across, down = float(out @ (c, s)), float(out @ (-s, c))  # where the text lies, seen from the line's start
    if abs(across) > abs(down):
        target.align = "middle-left" if across > 0 else "middle-right"
    else:
        target.align = "top-middle" if down > 0 else "bottom-middle"


def _readable(angle: float) -> float:
    """From the left or from below. y goes down on paper, so a text that stands reads upwards at -90 degrees."""
    angle = math.remainder(angle, 2 * math.pi)
    if angle >= math.pi / 2 - 1e-6:
        angle -= math.pi
    elif angle < -math.pi / 2 - 1e-6:
        angle += math.pi
    return angle
