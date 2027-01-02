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

"""A mark with a thin line to a dot in what it is about, as wall types are marked on working drawings.

It is Bonsai's own text with a leader; the class "dot-leader" on its type says that it ends in a dot, not an arrow."""

from __future__ import annotations

import bpy
import ifcopenshell.util.element

import bonsai.tool as tool

CLASS = "dot-leader"
DOT = 0.5  # mm, radius
GAP = 0.8  # mm between the text and the line


def applies(obj: bpy.types.Object) -> bool:
    element = tool.Ifc.get_entity(obj)
    classes = ifcopenshell.util.element.get_pset(element, "EPset_Annotation", "Classes") if element else None
    return CLASS in (classes or "").split()


def _from_text(line: list, gap: float) -> list:
    """The line without its first bit, so it does not touch the text."""
    way = line[1] - line[0]
    return [line[0] + way * min(gap / way.length, 0.9), *line[1:]] if way.length > 1e-9 else line


def points(obj: bpy.types.Object) -> list:
    """From the text to the dot, in the building."""
    return [obj.matrix_world @ p.co.to_3d() for s in obj.data.splines for p in s.points]


def draw_svg(writer, obj: bpy.types.Object) -> None:
    from mathutils import Vector

    place = points(obj)
    if len(place) < 2:
        return
    flat = [writer.project_point_onto_camera(p) for p in place]
    flat = [Vector((writer.raw_width / 2 + p.x, writer.raw_height / 2 - p.y)) * writer.svg_scale for p in flat]
    flat = _from_text(flat, GAP)
    classes = " ".join(writer.get_attribute_classes(obj))
    look = "stroke: black; stroke-width: 0.13; marker-start: none; marker-end: none"
    writer.svg.add(
        writer.svg.path(d="M" + " L".join(f"{p.x},{p.y}" for p in flat), class_=classes, style=f"{look}; fill: none")
    )
    writer.svg.add(writer.svg.circle(center=tuple(flat[-1]), r=DOT, class_=classes, style=f"{look}; fill: black"))
    writer.draw_text_annotation(obj, place[0])


def draw_view(decorator, context, obj: bpy.types.Object) -> None:
    import math

    from mathutils import Vector

    from bonsai.bim.module.drawing.decoration import worldspace_to_winspace

    place = points(obj)
    if len(place) < 2:
        return
    mm = decorator._mm_to_px(context) / 1000.0  # in spite of its name it is pixels to a metre of paper
    line = _from_text(list(worldspace_to_winspace(place, context)), GAP * mm)
    r, middle, n = DOT * mm, line[-1], len(line)
    edges = [(i, i + 1) for i in range(n - 1) if (line[i + 1] - line[i]).length > 1.0]
    ring = []
    if r > 1.0:
        ring = [middle + Vector((r * math.cos(a), r * math.sin(a), 0.0)) for a in (i * math.pi / 4 for i in range(8))]
        edges += [(n + i, n + (i + 1) % 8) for i in range(8)] + [(n + i, n + i + 4) for i in range(4)]
    if edges:
        decorator.draw_lines(context, obj, line + ring, edges)
    decorator.draw_text(context, obj, place[0])
