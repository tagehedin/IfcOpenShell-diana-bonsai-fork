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
"""Where an elevation's mark stands in the plans (fork, 2027-01-01).

In front of its facade, outside the dimensions there, and it goes along when the elevation is framed again. A mark the
user has moved stays where it was put: the place we chose is remembered on the mark, and when it stands somewhere else it
is not ours any more.

With the standard look it is the office's mark: a black triangle that points at the facade, and the elevation's name
beyond its tip (Martin 2027-01-02).
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass

import bpy
import ifcopenshell.api.geometry
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np
from mathutils import Matrix, Vector

import bonsai.bim.module.drawing.facades as facades
import bonsai.bim.module.drawing.view_framing as view_framing
import bonsai.core.geometry
import bonsai.tool as tool

FRONT = 0.026  # m on paper from the facade: a dimension chain stands 8 mm from it, the whole length 6 mm further out
TIP = 0.0071  # m on paper from the mark's middle to the tip of its arrow
SAME = 0.001  # m
LARGE = 5.0  # m each way: a railing or a slab that goes around a corner of the yard

# The triangle and the name, mm on paper
BASE, HIGH = 7.0, 3.5
TO_NAME = 2.2
TEXT, SPACING = 2.5, 4.0
LONG = 40.0  # a longer name is written in two lines


@dataclass
class Mark:
    triangle: list[tuple[float, float]]  # its tip is the mark's own place
    lines: list[tuple[str, tuple[float, float]]]  # the middle of each line's lower edge
    along: tuple[float, float]  # the way the name is written

    @property
    def angle(self) -> float:
        """Degrees, clockwise on a paper with y down."""
        return math.degrees(math.atan2(self.along[1], self.along[0]))


def _in_lines(name: str) -> list[str]:
    from bonsai.bim.module.drawing import drawing_font

    lines = name.replace("\\n", "\n").split("\n")
    if len(lines) > 1 or drawing_font.text_width(name, TEXT) <= LONG or " " not in name:
        return lines
    if " - " in name:
        return name.split(" - ", 1)
    words = name.split()
    halves = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    return list(min(halves, key=lambda h: max(drawing_font.text_width(t, TEXT) for t in h)))


def layout(name: str, at, look) -> Mark:
    """mm on paper, y down. look: the way one sees from the mark."""
    x, y = at
    lx, ly = look
    side = (-ly, lx)
    back = (x - lx * HIGH, y - ly * HIGH)
    triangle = [
        (x, y),
        (back[0] + side[0] * BASE / 2, back[1] + side[1] * BASE / 2),
        (back[0] - side[0] * BASE / 2, back[1] - side[1] * BASE / 2),
    ]
    # Along the facade, read from below or from the right
    along = side if side[0] > 1e-3 or (abs(side[0]) <= 1e-3 and side[1] < 0) else (-side[0], -side[1])
    down = (-along[1], along[0])
    lines = _in_lines(name)
    above = lx * down[0] + ly * down[1] < 0  # the name stands above the tip as it is read
    out = []
    for i, line in enumerate(lines):
        away = TO_NAME + (len(lines) - 1 - i) * SPACING if above else TO_NAME + TEXT + i * SPACING
        out.append((line, (x + lx * away, y + ly * away)))
    return Mark(triangle, out, along)


def _name(obj) -> str:
    element = tool.Ifc.get_entity(obj)
    drawing = tool.Drawing.get_annotation_element(element)
    return (drawing.Name if drawing else element.Description or element.Name) or ""


def draw_svg(writer, obj) -> None:
    middle = np.array((writer.raw_width, writer.raw_height)) / 2
    ends = [writer.project_point_onto_camera(obj.matrix_world @ Vector(v)) for v in ((0, 0, 0), (0, 0, -1))]
    at, towards = ((middle + np.array((p.x, -p.y))) * writer.svg_scale for p in ends)
    look = towards - at
    if np.hypot(*look) < 1e-6:
        return
    mark = layout(_name(obj), at, look / np.hypot(*look))
    corners = " L ".join(f"{x:.3f},{y:.3f}" for x, y in mark.triangle)
    triangle = writer.svg.path(d=f"M {corners} Z", class_=" ".join(writer.get_attribute_classes(obj)))
    # written on it: a project keeps its own copy of the style sheet from the day it was made
    triangle["style"] = "marker-start: none; marker-end: none; stroke: none; fill: black"
    writer.svg.add(triangle)
    for text, place in mark.lines:
        for tag in writer.create_text_tag(
            text, Vector(place), angle=round(mark.angle, 3), box_alignment="bottom-middle", class_str="regular"
        ):
            writer.svg.add(tag)


def decorate(decorator, context, obj, ends) -> None:
    """The same in the 3D view. ends: the mark's place and a point further on the way it looks, in pixels."""
    scale = decorator._mm_to_px(context) / 1000  # px per mm
    a, b = (np.array(v[:2], float) for v in ends)
    if scale <= 0 or np.hypot(*(b - a)) < 1e-6:
        return
    look = (b - a) / np.hypot(*(b - a))
    mark = layout(_name(obj), a * (1, -1) / scale, look * (1, -1))
    pixels = lambda p: Vector((p[0] * scale, -p[1] * scale, 0.0))
    decorator.draw_batch(
        "TRIS", [pixels(p) for p in mark.triangle], decorator._prefs_value("decorations_colour"), [(0, 1, 2)]
    )
    for text, place in mark.lines:
        decorator.draw_label(
            context,
            text,
            pixels(place).xy,
            Vector((mark.along[0], -mark.along[1])),
            box_alignment="bottom-middle",
            font_size_mm=TEXT,
        )


def never_framed(elevation) -> bool:
    """Made before there was a building and not opened since: its camera still stands where the cursor was."""
    if not ifcopenshell.util.element.get_pset(elevation, view_framing.PART, "MadeEmpty"):
        return False
    if view_framing.crop_of(elevation) or view_framing.part_of(elevation):
        return False
    size = ifcopenshell.util.element.get_pset(elevation, "EPset_Drawing") or {}
    return (round(size.get("Width") or 50, 3), round(size.get("Height") or 50, 3)) == (50.0, 50.0)


def seen_from(elevation, matrix: Matrix) -> Matrix:
    """The elevation's place in the scene; matrix is its place in the file, which a false origin sets apart."""
    obj = tool.Ifc.get_object(elevation)
    return obj.matrix_world.normalized() if obj is not None else matrix


_box: tuple = (None, 0.0, None)  # of which model, when, what


def _building():
    """The corners of everything built. Each mark asks for it, and in a large model it takes a while."""
    global _box
    model = (id(tool.Ifc.get()), len(bpy.data.objects))
    if _box[0] != model or time.monotonic() - _box[1] > 2.0:
        _box = (model, time.monotonic(), view_framing._corners(None))
    return _box[2]


_round: tuple = (None, 0.0, [])


def _around():
    """The corners of what runs around a yard, such as the railing of a walkway: the box around it says nothing of where
    it stands."""
    global _round
    model = (id(tool.Ifc.get()), len(bpy.data.objects))
    if _round[0] != model or time.monotonic() - _round[1] > 2.0:
        found = []
        for of_class in ("IfcRailing", "IfcSlab", "IfcRoof", "IfcCurtainWall"):
            for element in tool.Ifc.get().by_type(of_class):
                obj = tool.Ifc.get_object(element)
                if obj is None or obj.type != "MESH" or min(obj.dimensions.xy) < LARGE:
                    continue
                corners = np.empty(len(obj.data.vertices) * 3, dtype=np.float32)
                obj.data.vertices.foreach_get("co", corners)
                place = np.array(view_framing._world(obj))
                found.append(corners.reshape(-1, 3) @ place[:3, :3].T + place[:3, 3])
        _round = (model, time.monotonic(), found)
    return _round[2]


def _indoors(at: Matrix, points) -> bool:
    """An elevation of a room, its camera put there by hand: the mark stays where it is seen from."""
    x, y = at.translation.xy
    low, high = points[:, :2].min(0), points[:, :2].max(0)
    return low[0] < x < high[0] and low[1] < y < high[1]


def _before(facade, points, ratio: float) -> np.ndarray:
    """In front of the middle of a facade and of the balconies there; in a yard not further out than its middle."""
    normal, right = np.array(facade.normal), np.array(facade.right)
    front = facade.out
    if points is not None:
        points = np.vstack([points, *_around()]) if facade.kind == facades.COURT else points
        along, ahead = points[:, :2] @ right, points[:, :2] @ normal
        end = facade.out + (facade.far - facade.out) / 3
        # at the sides of a yard stand the facades next to it, some of them aslant
        side = (facade.high - facade.low) / 4 if facade.kind == facades.COURT else 0.0
        front = max([front, *ahead[(along > facade.low + side) & (along < facade.high - side) & (ahead < end)]])
    ahead = front + (FRONT / ratio if ratio else 0.0)
    if facade.kind == facades.COURT:
        ahead = min(ahead, facade.out + 0.45 * (facade.far - facade.out))
    return normal * ahead + right * (facade.low + facade.high) / 2


def wanted(camera, elevation, matrix: Matrix) -> Matrix:
    """The mark's place in the plan of this camera. matrix: the elevation's own."""
    at = seen_from(elevation, matrix).copy()
    points = _building()
    if (facade := facades.of(elevation, at)) is not None:
        at.translation = (*_before(facade, points, view_framing._paper_ratio(camera)), at.translation.z)
        return view_framing.clear_spot(camera, tool.Drawing.get_default_annotation_matrix(camera, matrix_world=at))
    if points is not None and never_framed(elevation):
        axes = np.array(at.to_3x3()).T
        along = points @ axes.T
        low, high = along.min(0), along.max(0)
        x, y = (low[:2] + high[:2]) / 2
        at.translation = x * axes[0] + y * axes[1] + (high[2] + view_framing.OUTSIDE) * axes[2]
    ratio = view_framing._paper_ratio(camera)
    if ratio and points is not None and not _indoors(at, points):
        at.translation += at.col[2].to_3d().normalized() * max(0.0, FRONT / ratio - view_framing.OUTSIDE)
    return view_framing.clear_spot(camera, tool.Drawing.get_default_annotation_matrix(camera, matrix_world=at))


def _in_file(mark) -> list[float]:
    """Where the mark stands by the file, in metres: the same whatever false origin the session has."""
    unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    place = ifcopenshell.util.placement.get_local_placement(mark.ObjectPlacement)
    return [round(float(v) * unit, 4) for v in place[:2, 3]]


def _remembered(mark) -> list[float] | None:
    try:
        placed = json.loads(ifcopenshell.util.element.get_pset(mark, view_framing.PART, "Placed") or "null")
    except ValueError:
        return None
    return placed if isinstance(placed, list) and len(placed) == 2 else None


def remember(mark) -> None:
    """Call it when the mark has been placed."""
    if _remembered(mark) == (here := _in_file(mark)):
        return  # opening a plan does not change the file
    file = tool.Ifc.get()
    pset = ifcopenshell.util.element.get_pset(mark, view_framing.PART)
    pset = (
        file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(file, product=mark, name=view_framing.PART)
    )
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties={"Placed": json.dumps(here)})


def _is_ours(mark, here: Matrix, camera, matrix: Matrix, width: float) -> bool:
    if placed := _remembered(mark):
        return max(abs(a - b) for a, b in zip(placed, _in_file(mark))) < SAME
    # From before this was remembered: one that stands well in front of its facade is left alone.
    ratio = view_framing._paper_ratio(camera)
    at = matrix.inverted() @ here.translation
    return not (at.z > (TIP / ratio if ratio else 0) - view_framing.OUTSIDE and abs(at.x) < max(width, 1.0) / 2)


def renew(camera, mark, elevation, matrix: Matrix) -> None:
    """Put the mark right, unless the user has moved it. When its elevation is turned it always follows."""
    if obj := tool.Ifc.get_object(mark):
        here = obj.matrix_world.copy()
    else:
        here = Matrix(ifcopenshell.util.placement.get_local_placement(mark.ObjectPlacement))
        here.translation *= ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    matrix = seen_from(elevation, matrix)
    turned = not np.allclose(np.array(matrix.to_3x3()), np.array(here.to_3x3()), atol=1e-4)
    width = ifcopenshell.util.element.get_pset(elevation, "EPset_Drawing", "Width") or 0
    if not turned and not _is_ours(mark, here, camera, matrix, width):
        return
    to = wanted(camera, elevation, matrix)
    if turned or (to.translation - here.translation).xy.length > SAME:
        place(mark, to)
    remember(mark)


def place(mark, matrix: Matrix) -> None:
    if obj := tool.Ifc.get_object(mark):
        obj.matrix_world = matrix
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    else:
        ifcopenshell.api.geometry.edit_object_placement(tool.Ifc.get(), product=mark, matrix=np.array(matrix))
