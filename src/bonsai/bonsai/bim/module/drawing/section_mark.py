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
# This file was generated with the assistance of an AI coding tool.
"""The section mark on plans, as Swedish drawings have it (diana-bonsai-fork; from Martin's example).

An open arrow in the direction one looks, its tip on the section line. The line is heavy at its ends and thin through
the building. Beside each end: the sheet's number and the view's name. Replaces the circle, where a full sheet number
does not fit. A mark with its own symbol (BBIM_Section, StartArrowSymbol/EndArrowSymbol) is drawn as before.

All sizes are mm on paper, with y down.
"""

import ifcopenshell.util.element
from mathutils import Vector

import bonsai.tool as tool

HEAVY_LENGTH = 20.0
ARROW_AT = 5.0  # from the line's end
ARROW_LENGTH = 14.0
HEAD = (4.4, 2.5)  # along the shaft, to each side
TEXT_GAP = 1.6
LINE_SPACING = 4.0
TEXT_HEIGHT = 2.5
THIN, HEAVY, ARROW = 0.18, 0.35, 0.7
DASH = "8.5, 1.2, 0.6, 1.2"


PENS = (0.13, 0.25)  # with the standard look: the line, its ends
BESIDE, LEVEL = 1.8, 1.45  # mm there from the line to the text, and from the line's end to the nearest text's edge


def _office() -> bool:
    from bonsai.bim.module.drawing import level_mark

    return level_mark.is_used()


def applies(display_data: dict) -> bool:
    ends = (display_data["start"], display_data["end"])
    return all(e["add_circle"] or not e["add_symbol"] for e in ends)


def labels(element) -> list[str]:
    """The sheet's number (when the view is on a sheet) and the view's name."""
    ifc = tool.Ifc.get()
    if element.Description and ifcopenshell.util.element.get_pset(element, "AS_Rumsuppstallning"):
        return [element.Description]  # on a sheet where the section itself stands beside it
    drawing = tool.Drawing.get_annotation_element(element)
    if drawing is None:
        return []
    result = []
    reference = tool.Drawing.get_drawing_reference(drawing)
    if reference:
        for other in ifc.by_type("IfcDocumentReference"):
            if other.Location != reference.Location or tool.Drawing.get_reference_description(other) != "DRAWING":
                continue
            if sheet := tool.Drawing.get_reference_document(other):
                if number := tool.Document.get_document_information_id(sheet):
                    result.append(number)
                break
    if drawing.Name:
        result.append(drawing.Name)
    return result


def ends(edges) -> list[tuple[int, int]]:
    """(end vertex, its neighbour) of the line, not the corners of a stepped section."""
    near: dict[int, list[int]] = {}
    for a, b in edges:
        near.setdefault(a, []).append(b)
        near.setdefault(b, []).append(a)
    return [(v, n[0]) for v, n in near.items() if len(n) == 1]


def look_direction(points, edges, end: int, neighbour: int) -> Vector:
    """The way one looks, on paper: to the left of the line as it was drawn."""
    a, b = (end, neighbour) if any(tuple(e) == (end, neighbour) for e in edges) else (neighbour, end)
    along = (points[b] - points[a]).normalized()
    return Vector((along.y, -along.x))


def mark(end: Vector, inward: Vector, look: Vector) -> dict:
    """Shaft, head and text of one end."""
    tip = end + inward * ARROW_AT
    back = tip - look * HEAD[0]
    side = inward * HEAD[1]
    if abs(look.x) > abs(look.y):
        # The line runs up the paper: the text beside its end, on the side one looks towards.
        anchor = "right" if look.x < 0 else "left"
        text = end + look * TEXT_GAP + Vector((0, TEXT_HEIGHT / 2))
        first = -1  # the last line of text is level with the end, the others above it
        if _office():  # by the lower end to the right, by the upper end to the left, and clear of the arrow
            below = inward.y < 0
            anchor, first = ("left", 0) if below else ("right", -1)
            text = end + Vector((BESIDE if below else -BESIDE, LEVEL))
    else:
        # Across the paper: above (or below) the line, from the end inwards.
        anchor = "left" if inward.x > 0 else "right"
        text = end + look * TEXT_GAP + (Vector((0, TEXT_HEIGHT)) if look.y > 0 else Vector((0, 0)))
        first = -1 if look.y < 0 else 0
    return {
        "shaft": (tip - look * ARROW_LENGTH, tip),
        "head": (back - side, tip, back + side),
        "text": text,
        "anchor": anchor,
        "upwards": first == -1,
        "name_first": first == 0 and _office(),  # the name stands nearest the arrow
    }


def text_lines(shape: dict, lines: list[str]):
    """(text, baseline position) of each line."""
    for i, line in enumerate(lines[::-1] if shape.get("name_first") else lines):
        row = i - len(lines) + 1 if shape["upwards"] else i
        yield line, shape["text"] + Vector((0, row * LINE_SPACING))


def draw_svg(writer, obj, display_data: dict) -> None:
    element = tool.Ifc.get_entity(obj)
    classes = " ".join(writer.get_attribute_classes(obj))
    points = {}
    for vertex in obj.data.vertices:
        p = writer.project_point_onto_camera(obj.matrix_world @ vertex.co)
        points[vertex.index] = Vector((writer.raw_width / 2 + p.x, writer.raw_height / 2 - p.y)) * writer.svg_scale
    edges = [tuple(e.vertices) for e in obj.data.edges]

    # The styles are written on the lines: a project keeps its own copy of the style sheet from the day it was made.
    def line(a, b, width, dash):
        style = f"stroke-width: {width}; stroke-dasharray: {dash}; marker-start: none; marker-end: none"
        writer.svg.add(writer.svg.line(start=tuple(a), end=tuple(b), class_=classes, style=style))

    thin, heavy = PENS if _office() else (THIN, HEAVY)
    if display_data["connect_markers"]:
        for a, b in edges:
            line(points[a], points[b], thin, DASH)
    lines = labels(element)
    for end, neighbour in ends(edges):
        if not display_data["start" if end == 0 else "end"]["add_symbol"]:
            continue
        span = points[neighbour] - points[end]
        if span.length < 1e-6:
            continue
        inward = span.normalized()
        line(points[end], points[end] + inward * min(HEAVY_LENGTH, span.length / 3), heavy, DASH)
        shape = mark(points[end], inward, look_direction(points, edges, end, neighbour))
        line(*shape["shaft"], ARROW, "none")
        style = f"stroke-width: {ARROW}; stroke-dasharray: none; fill: none; marker-start: none; marker-end: none"
        writer.svg.add(writer.svg.polyline([tuple(p) for p in shape["head"]], class_=classes, style=style))
        anchor = "end" if shape["anchor"] == "right" else "start"
        for text, position in text_lines(shape, lines):
            writer.svg.add(writer.svg.text(text, insert=tuple(position), class_="SECTION", text_anchor=anchor))


def decorate(decorator, context, obj, winspace_verts, edges, display_data: dict) -> None:
    """The same mark in the 3D view, over the drawing."""
    scale = decorator._mm_to_px(context) / 1000  # px per mm
    if scale <= 0:
        return
    flip = Vector((1, -1))
    points = {i: Vector(v[:2]) * flip / scale for i, v in enumerate(winspace_verts)}
    thin, heavy = ([], []), ([], [])

    def add(target, *pts):
        start = len(target[0])
        target[0].extend((p * flip * scale).to_3d() for p in pts)
        target[1].extend((start + i, start + i + 1) for i in range(len(pts) - 1))

    if display_data["connect_markers"]:
        for a, b in edges:
            add(thin, points[a], points[b])
    lines = display_data.get("labels") or []
    texts = []
    for end, neighbour in ends(edges):
        if not display_data["start" if end == 0 else "end"]["add_symbol"]:
            continue
        span = points[neighbour] - points[end]
        if span.length < 1e-6:
            continue
        inward = span.normalized()
        add(thin, points[end], points[end] + inward * min(HEAVY_LENGTH, span.length / 3))
        shape = mark(points[end], inward, look_direction(points, edges, end, neighbour))
        add(heavy, *shape["shaft"])
        add(heavy, *shape["head"])
        texts.extend((t, p * flip * scale, f"bottom-{shape['anchor']}") for t, p in text_lines(shape, lines))
    if thin[0]:
        decorator.draw_lines(context, obj, *thin)
    if heavy[0]:
        decorator.draw_lines(context, obj, *heavy, line_width=2.5)
    for text, position, alignment in texts:
        decorator.draw_label(
            context, text, position, Vector((1, 0)), box_alignment=alignment, font_size_mm=TEXT_HEIGHT
        )  # fmt: skip
