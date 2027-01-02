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

"""Reads the texts of a drawing as boxes on the paper: figures of dimensions, tags, and what somebody has written."""

from __future__ import annotations

import math
from collections.abc import Callable

import bpy
import ifcopenshell.util.element
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.drawing import dimension_row, dimension_style, drawing_font
from bonsai.bim.module.drawing_tags import autotag, dot_leader, linked, white

from . import page as P

AIR = 0.4  # mm between two texts
ROOM_AIR = 2.0  # mm round the name of a room: a figure right under it reads as one more line of it
FIGURE = 2  # who moves first: apartments and rooms 0, walls 1, figures 2, doors and windows 3


class Reader:
    def __init__(self, camera: bpy.types.Object, drawing, linework: str | None):
        """linework: the drawing's lines without its notes, if they have been made."""
        import bonsai.bim.module.drawing.helper as helper

        self.frame = autotag.Frame(camera, drawing)
        self.drawing = drawing
        self.scene = linked.Scene(self.frame)
        self.left, right, low, self.top = helper.ortho_view_frame(camera.data)[:4]
        self.mm = 1000.0 * self.frame.scale
        self.size = ((right - self.left) * self.mm, (self.top - low) * self.mm)
        self.paper = white.Paper.of(linework, *self.size)
        self.large = dimension_style.now() == dimension_style.LARGE
        self.letters = np.array(self.paper.boxes, float).reshape(-1, 5)  # of fittings: they stand where they stand
        group = tool.Drawing.get_drawing_group(drawing)
        self.annotations = [
            e for e in (tool.Drawing.get_group_elements(group) if group else ()) if e.is_a("IfcAnnotation")
        ]
        self.figures: dict[int, list] = {}  # annotation -> its notes, one for each stretch

    # --- the building and the paper

    def on(self, x: float, y: float) -> tuple[float, float]:
        return (x - self.left) * self.mm, (self.top - y) * self.mm

    def back(self, x: float, y: float) -> tuple[float, float]:
        return x / self.mm + self.left, self.top - y / self.mm

    def world(self, points) -> np.ndarray:
        """Points in the building on the paper."""
        m = np.array(self.frame.inverse)
        p = np.asarray(points, float).reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
        return np.stack([(p[:, 0] - self.left) * self.mm, (self.top - p[:, 1]) * self.mm], axis=1)

    # --- all of it

    def read(self, tags: Callable) -> P.Page:
        """tags: makes notes that can move of the tags that Tags has placed."""
        lines, chains, notes, movable = [], [], [], []
        for annotation in self.annotations:
            obj = tool.Ifc.get_object(annotation)
            if not isinstance(obj, bpy.types.Object):
                continue
            kind = ifcopenshell.util.element.get_predefined_type(annotation)
            if kind == "DIMENSION":
                for points in _curves(obj):
                    on_paper = self.world(points)
                    lines += list(zip(on_paper[:-1], on_paper[1:]))
                    chains += [annotation.id()] * (len(on_paper) - 1)
                    notes += self.chain(annotation, obj, points, on_paper)
            elif kind in ("TEXT", "TEXT_LEADER"):
                if autotag.tag_category(annotation):
                    movable.append((annotation, obj))
                else:
                    notes.append(P.Note(*self.text(annotation, obj), key=annotation))
            elif kind not in ("DRAWING", "IMAGE"):
                for points in _curves(obj):
                    self.paper.line([tuple(p) for p in self.world(points)], white.NOTE)
        cabinets = self.letters[self.letters[:, 2] < 4 * self.letters[:, 3]].copy()
        cabinets[:, 2:4] = 2 * white.CABINET * self.mm
        page = P.Page(self.paper.ink, np.array(lines), np.array(chains), cabinets)
        for box in self.letters:
            page.add(P.Note(box[None]))
        for note in notes:
            page.add(note)
        tags(self, page, movable)
        return page

    # --- dimensions

    def chain(self, annotation, obj, points: np.ndarray, on_paper: np.ndarray) -> list:
        from bonsai.bim.module.drawing.data import DecoratorData

        data = DecoratorData.get_dimension_data(obj)
        height = dimension_style.TEXT_MM[dimension_style.now()]
        described = annotation.Description or ""
        stretches, texts = [], []
        for a, b, p, q in zip(points[:-1], points[1:], on_paper[:-1], on_paper[1:]):
            length = float(np.hypot(*(q - p)))
            if length < 1e-6:
                return []
            text = described if data["show_description_only"] else self._figure(float(np.linalg.norm(b - a)), data)
            width = max(dimension_row.width(t, self.large) for t in (text, described))
            stretches.append(P.Stretch(p, (q - p) / length, length, width, height, dimension_row._fits(width, length)))
            texts.append(text)
        usual = dimension_row.spots([s.length for s in stretches], [s.width for s in stretches], self.large)
        notes = []
        for one, place, text in zip(stretches, usual, texts):
            along, across, bent = place
            boxes = [one.box(along, across)]
            if described and not data["show_description_only"]:  # it stands under the line
                boxes.append(one.box(along, across, -1.0 - height))
            still = len(boxes) > 1 or not text
            notes.append(
                P.Note(
                    np.array(boxes),
                    one.bent(bent),
                    None if still else _figure_places(one),
                    FIGURE,
                    chain=annotation.id(),
                    key=annotation,
                )
            )
        self.figures[annotation.id()] = notes
        return notes

    def _figure(self, length: float, data: dict) -> str:
        from bonsai.bim.module.drawing import helper

        if not hasattr(self, "_precision"):
            pset = ifcopenshell.util.element.get_pset(self.drawing, "EPset_Drawing") or {}
            self._precision = pset.get("MetricPrecision") or pset.get("ImperialPrecision"), pset.get("DecimalPlaces")
        text = helper.format_distance(
            length,
            precision=self._precision[0],
            decimal_places=self._precision[1],
            suppress_zero_inches=data["suppress_zero_inches"],
            custom_unit=data["custom_unit"],
        )
        return data["text_prefix"] + str(text) + data["text_suffix"]

    # --- texts

    def lines(self, annotation) -> tuple[list[tuple[str, str]], float]:
        """(its lines and how they are set, the height of its capitals in mm)"""
        classes = (ifcopenshell.util.element.get_pset(annotation, "EPset_Annotation", "Classes") or "").split()
        size = next((autotag.TEXT_HEIGHT_MM[c] for c in classes if c in autotag.TEXT_HEIGHT_MM), 2.5)
        about = tool.Drawing.get_assigned_product(annotation) or annotation
        rep = tool.Drawing.get_annotation_representation(annotation)
        lines = []
        for i in rep.Items if rep else ():
            if i.is_a("IfcTextLiteral"):  # asking one for what it has not got makes ifcopenshell read its rules: 4 s
                align = i.BoxAlignment if i.is_a("IfcTextLiteralWithExtent") else "bottom-left"
                text = tool.Drawing.replace_text_literal_variables(i.Literal, about).replace("\\n", "\n")
                lines += [(line, align) for line in text.split("\n")]
        return lines, size

    def text(self, annotation, obj) -> tuple[np.ndarray, np.ndarray]:
        """(a box for each of its lines, its leader)"""
        x, y, angle = self.frame.plane_xy_angle(obj)
        x, y = self.on(x, y)
        bent = P.no_strokes()
        if ifcopenshell.util.element.get_predefined_type(annotation) == "TEXT_LEADER":
            place = self.world(dot_leader.points(obj))
            if len(place):
                x, y = place[0]
            bent = P.stroke(*place[: P.SLOTS + 1])
        lines, size = self.lines(annotation)
        if ifcopenshell.util.element.get_pset(annotation, "EPset_Annotation", "Symbol") and lines:  # in a box
            width = max(drawing_font.text_width(t, size) for t, _a in lines) + 2.0
            return np.array([(x, y, max(width, 12.0), 5.0, -angle)]), bent
        air = ROOM_AIR if autotag.tag_category(annotation) in (autotag.ROOM, autotag.APARTMENT) else AIR
        return text_boxes((x, y), -angle, lines, size, air), bent


def text_boxes(at, angle: float, lines: list[tuple[str, str]], size: float, air: float = AIR) -> np.ndarray:
    """lines: (text, how it is set at the place). air: mm between it and the next text"""
    down = np.array((-math.sin(angle), math.cos(angle)))
    right = np.array((math.cos(angle), math.sin(angle)))
    step = drawing_font.line_em() * drawing_font.size(size)
    boxes = []
    for i, (text, align) in enumerate(lines):
        width = drawing_font.text_width(text, size)
        aside = width / 2 if "left" in align else -width / 2 if "right" in align else 0.0
        below = size / 2 if align.startswith("top") else -size / 2 if align.startswith("bottom") else 0.0
        middle = np.asarray(at, float) + right * aside + down * (below + i * step)
        boxes.append((*middle, width + air, size + air, angle))
    return np.array(boxes, float).reshape(-1, 5)


def _figure_places(one: P.Stretch) -> Callable:
    def places(_page, _i) -> P.Places:
        return P.figure_places(
            one,
            lambda name: dimension_row.moved(name, one.length, one.width),
            dimension_row.DROP,
            dimension_row.STEP,
            dimension_row.SLANT,
        )

    return places


def _curves(obj: bpy.types.Object) -> list[np.ndarray]:
    """The lines of a note in the building."""
    m, data = obj.matrix_world, obj.data
    if isinstance(data, bpy.types.Curve):
        out = []
        for spline in data.splines:
            points = [m @ p.co.to_3d() for p in (spline.bezier_points if spline.type == "BEZIER" else spline.points)]
            if spline.use_cyclic_u and points:
                points.append(points[0])
            out.append(np.array(points, float).reshape(-1, 3))
        return [p for p in out if len(p) > 1]
    if isinstance(data, bpy.types.Mesh):
        v = [m @ p.co for p in data.vertices]
        return [np.array([v[a], v[b]], float) for a, b in (e.vertices for e in data.edges)]
    return []
