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

"""Arched Top for Bonsai's parametric window (diana-bonsai-fork 2026-12-22).

Bonsai's window generator only makes rectangles. This bolt-on wraps it: with Arch Rise 0 the window is generated
unchanged; with a rise, the top of the whole window is a circular arc and the lining, frames and glass follow it.
Half the width gives a semicircle, less gives a flatter (segmental) arch. Every window type works: each pane is the
part of its rectangle that lies under the arch, so a transom may sit below, at or above the start of the curve.

The Profile (ELEVATION_VIEW) is arched too. Bonsai cuts the wall opening from it, so the hole follows the window.
Overall Height is to the top of the arch. The plan symbol is cut below the arch and stays as it was.

IFC4 keeps true arcs; IFC2X3 has no arc in a polyline, so the arch is made of short straight pieces there.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, NamedTuple

import ifcopenshell
import ifcopenshell.api.context
import ifcopenshell.api.geometry
import ifcopenshell.util.representation
import ifcopenshell.util.unit
from ifcopenshell.api.geometry.add_window_representation import DEFAULT_PANEL_SCHEMAS
from ifcopenshell.util.shape_builder import ShapeBuilder

if TYPE_CHECKING:
    import bmesh

EPS_M = 0.0002  # corners closer than this are one corner: the kernel gives no shape for tiny edges
LIP_M = 0.001
GLASS_M = 0.01
STEP = math.radians(5)  # one straight piece, where arcs are not available
ARC = math.radians(10)  # one arc in the IFC: viewers turn each arc into very few straight pieces

Point = tuple[float, float]


class Outline(NamedTuple):
    """A closed outline in the window's elevation (x, z); arcs holds the indices of the arcs' middle points."""

    points: list[Point]
    arcs: list[int]


class Solid(NamedTuple):
    aspect: str  # Lining, Framing or Glazing
    outer: Outline
    inner: Outline | None
    y: float
    depth: float


def effective_rise(width: float, height: float, rise: float) -> float:
    """The rise that can be built: at most a semicircle, and never higher than the window."""
    return max(0.0, min(rise or 0.0, width / 2, height))


class Arch:
    """The arch of a window; every length in the same unit, eps included."""

    def __init__(self, width: float, height: float, rise: float, eps: float):
        self.x = width / 2
        self.radius = ((width / 2) ** 2 + rise**2) / (2 * rise)
        self.z = height - self.radius
        self.eps = eps

    def outline(self, x0: float, x1: float, z0: float, z1: float, inset: float) -> Outline | None:
        """The part of a rectangle under the arch, the arch moved inwards by ``inset``. None: nothing is left."""
        r = self.radius - inset
        if r <= self.eps or z0 >= self.z + r - self.eps:
            return None

        def half_chord(z: float) -> float:
            return math.sqrt(max(r**2 - (z - self.z) ** 2, 0.0))

        def top(x: float) -> float:
            return self.z + math.sqrt(max(r**2 - (x - self.x) ** 2, 0.0))

        if z0 > self.z:  # the bottom edge is above the centre: the arch cuts its ends
            x0, x1 = max(x0, self.x - half_chord(z0)), min(x1, self.x + half_chord(z0))
        else:
            x0, x1 = max(x0, self.x - r), min(x1, self.x + r)
        if x1 - x0 <= self.eps or z1 - z0 <= self.eps:
            return None

        # along the top from right to left; the flat top edge z1 may cut the arch
        xs = [x1]
        if self.z <= z1 < self.z + r - self.eps:
            half = half_chord(z1)
            xs += [x for x in (self.x + half, self.x - half) if x0 + self.eps < x < x1 - self.eps]
        xs.append(x0)
        points: list[Point] = [(x0, z0), (x1, z0)]
        arcs: list[int] = []
        if (z := min(z1, top(x1))) > z0 + self.eps:
            points.append((x1, z))
        for a, b in zip(xs, xs[1:]):
            middle = (a + b) / 2
            if top(middle) <= z1 + self.eps:
                # never below the centre: a rounding error there would turn the arch upside down
                angles = [math.atan2(max(top(x) - self.z, 0.0), x - self.x) for x in (a, b)]
                pieces = 2 * max(1, math.ceil((angles[1] - angles[0]) / ARC / 2))  # even: a corner at the very top
                for k in range(1, 2 * pieces):
                    angle = angles[0] + (angles[1] - angles[0]) * k / (2 * pieces)
                    if k % 2:
                        arcs.append(len(points))
                    points.append((self.x + r * math.cos(angle), self.z + r * math.sin(angle)))
            points.append((b, min(z1, top(b))))
        if points[-1][1] <= z0 + self.eps:
            points.pop()  # the arch ends in the first corner
        return Outline(points, arcs)


def sampled(outline: Outline) -> list[Point]:
    """The outline with its arcs as short straight pieces."""
    points: list[Point] = []
    count = len(outline.points)
    for i, point in enumerate(outline.points):
        if i not in outline.arcs:
            points.append(point)
            continue
        (ax, ay), (bx, by), (cx, cy) = outline.points[i - 1], point, outline.points[(i + 1) % count]
        d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
        a2, b2, c2 = ax * ax + ay * ay, bx * bx + by * by, cx * cx + cy * cy
        ox = (a2 * (by - cy) + b2 * (cy - ay) + c2 * (ay - by)) / d
        oy = (a2 * (cx - bx) + b2 * (ax - cx) + c2 * (bx - ax)) / d
        r = math.hypot(ax - ox, ay - oy)
        start = math.atan2(ay - oy, ax - ox)
        # twice the way to the middle point: the end angle of a semicircle may round to -180 instead of 180
        half = (math.atan2(by - oy, bx - ox) - start + math.pi) % (2 * math.pi) - math.pi
        steps = max(2, math.ceil(abs(half) * 2 / STEP))
        for k in range(1, steps):
            angle = start + 2 * half * k / steps
            points.append((ox + r * math.cos(angle), oy + r * math.sin(angle)))
    return points


def _panes(schema: list[list[int]], width: float, height: float, lining: dict[str, Any]) -> Iterator[tuple]:
    """(panel index, x0, x1, z0, z1, has a post at LEFT/TOP/RIGHT/BOTTOM) for each pane, as Bonsai lays them out."""
    rows = list(reversed(schema))  # from the bottom
    columns = len(rows[0])
    mullions = [lining["FirstMullionOffset"], lining["SecondMullionOffset"]]
    transoms = [lining["FirstTransomOffset"], lining["SecondTransomOffset"]]
    xs = [0.0, *mullions[: columns - 1], width]
    zs = [0.0, *transoms[: len(rows) - 1], height]
    for panel in sorted({i for row in rows for i in row}):
        cells = [(r, c) for r, row in enumerate(rows) for c, i in enumerate(row) if i == panel]
        r0, r1 = min(r for r, _ in cells), max(r for r, _ in cells) + 1
        c0, c1 = min(c for _, c in cells), max(c for _, c in cells) + 1
        yield panel, xs[c0], xs[c1], zs[r0], zs[r1], (c0 > 0, r1 < len(rows), c1 < columns, r0 > 0)


def solids(
    partition_type: str,
    width: float,
    height: float,
    rise: float,
    lining: dict[str, Any],
    panels: list[dict[str, Any]],
    unit: float,
) -> list[Solid]:
    """The window's parts. ``unit``: metres per length unit of the other values."""
    arch = Arch(width, height, rise, EPS_M / unit)
    lip, glass = LIP_M / unit, GLASS_M / unit
    lt, depth, offset_y = lining["LiningThickness"], lining["LiningDepth"], lining["LiningOffset"]
    offset_x = lining["LiningToPanelOffsetX"]
    post = (lining["MullionThickness"] / 2, lining["TransomThickness"] / 2)
    result: list[Solid] = []

    for panel, x0, x1, z0, z1, posts in _panes(DEFAULT_PANEL_SCHEMAS[partition_type], width, height, lining):

        def inside(insets: list[float], arc_inset: float) -> Outline | None:
            left, up, right, down = insets
            return arch.outline(x0 + left, x1 - right, z0 + down, z1 - up, arc_inset)

        frame_depth, frame_thickness = panels[panel]["FrameDepth"], panels[panel]["FrameThickness"]
        frame_y = depth - frame_depth + lining["LiningToPanelOffsetY"]
        thickness = [post[i % 2] if has_post else lt for i, has_post in enumerate(posts)]
        # a post shows as much of itself beside the frame as the lining does
        offsets = [max(offset_x - lt + t, 0.0) if has_post else offset_x for t, has_post in zip(thickness, posts)]
        outer = inside([0.0] * 4, 0.0)
        if outer is None:
            continue  # the whole pane is above the arch

        # the lining, thinner behind the frame (the rebate the frame sits in)
        if 0 < frame_y < depth and any(o < t for o, t in zip(offsets, thickness)):
            result.append(Solid("Lining", outer, inside(thickness, lt), offset_y, frame_y))
            behind = [min(t, o) for t, o in zip(thickness, offsets)]
            if max(behind) > arch.eps:
                hole = inside([max(b, lip) for b in behind], max(min(lt, offset_x), lip))
                result.append(Solid("Lining", outer, hole, offset_y + frame_y, depth - frame_y))
        else:
            result.append(Solid("Lining", outer, inside(thickness, lt), offset_y, depth))

        frame = inside(offsets, offset_x)
        if frame is None:
            continue
        pane = inside([o + frame_thickness for o in offsets], offset_x + frame_thickness)
        result.append(Solid("Framing", frame, pane, offset_y + frame_y, frame_depth))
        if pane is not None:
            result.append(Solid("Glazing", pane, None, offset_y + frame_y + (frame_depth - glass) / 2, glass))
    return result


def _curve(builder: ShapeBuilder, outline: Outline, elevation: bool = False) -> ifcopenshell.entity_instance:
    points, arcs = outline
    if builder.file.schema == "IFC2X3":
        points, arcs = sampled(outline), []
    if elevation:
        points = [(x, 0.0, z) for x, z in points]
    return builder.polyline(points, closed=True, arc_points=arcs)


def profile_context(file: ifcopenshell.file, props: Any) -> ifcopenshell.entity_instance | None:
    """The context of the elevation outline Bonsai cuts the hole from. Many files lack it, and then the hole is a
    rectangle: it is added for an arched window."""
    context = ifcopenshell.util.representation.get_context(file, "Model", "Profile", "ELEVATION_VIEW")
    if context or props.arch_rise <= EPS_M:
        return context
    model = ifcopenshell.util.representation.get_context(file, "Model")
    return ifcopenshell.api.context.add_context(
        file, context_type="Model", context_identifier="Profile", target_view="ELEVATION_VIEW", parent=model
    )


def add_window_representation(
    file: ifcopenshell.file, arch_rise: float = 0.0, **data: Any
) -> ifcopenshell.entity_instance:
    """Drop-in for ifcopenshell.api.geometry.add_window_representation with an optional ``arch_rise``
    (project units, as every other length)."""
    if file.schema == "IFC2X3":  # no named parts on types there; Bonsai's own generator stopped with an error
        data["part_of_product"] = None
    context = data["context"]
    width, height = data["overall_width"], data["overall_height"]
    unit = ifcopenshell.util.unit.calculate_unit_scale(file)
    rise = effective_rise(width, height, arch_rise)
    if rise <= EPS_M / unit or context.TargetView == "PLAN_VIEW":
        return ifcopenshell.api.geometry.add_window_representation(file, **data)

    builder = ShapeBuilder(file)
    if context.TargetView == "ELEVATION_VIEW":
        outline = Arch(width, height, rise, EPS_M / unit).outline(0.0, width, 0.0, height, 0.0)
        assert outline
        return builder.get_representation(context, _curve(builder, outline, elevation=True))

    items: list[ifcopenshell.entity_instance] = []
    aspects: dict[str, list[ifcopenshell.entity_instance]] = {"Lining": [], "Framing": [], "Glazing": []}
    parts = solids(
        data["partition_type"], width, height, rise, data["lining_properties"], data["panel_properties"], unit
    )
    for solid in parts:
        holes = [_curve(builder, solid.inner)] if solid.inner else []
        profile = builder.profile(_curve(builder, solid.outer), inner_curves=holes)
        item = builder.extrude(profile, solid.depth, position=(0.0, solid.y, 0.0), **builder.extrude_kwargs("Y"))
        items.append(item)
        aspects[solid.aspect].append(item)
    representation = builder.get_representation(context, items)
    if part_of_product := data.get("part_of_product"):
        for name, aspect_items in aspects.items():
            if aspect_items:
                ifcopenshell.api.geometry.add_shape_aspect(
                    file, name, items=aspect_items, representation=representation, part_of_product=part_of_product
                )
    return representation


def fill_bmesh(bm: bmesh.types.BMesh, props: Any) -> bool:
    """Live preview while editing (metres): the same solids. False: the window has no arch, nothing was added."""
    from mathutils import Vector
    from mathutils.geometry import tessellate_polygon

    rise = effective_rise(props.overall_width, props.overall_height, props.arch_rise)
    if rise <= EPS_M:
        return False
    lining = {
        "LiningDepth": props.lining_depth,
        "LiningThickness": props.lining_thickness,
        "LiningOffset": props.lining_offset,
        "LiningToPanelOffsetX": props.lining_to_panel_offset_x,
        "LiningToPanelOffsetY": props.lining_to_panel_offset_y,
        "MullionThickness": props.mullion_thickness,
        "FirstMullionOffset": props.first_mullion_offset,
        "SecondMullionOffset": props.second_mullion_offset,
        "TransomThickness": props.transom_thickness,
        "FirstTransomOffset": props.first_transom_offset,
        "SecondTransomOffset": props.second_transom_offset,
    }
    panels = [
        {"FrameDepth": depth, "FrameThickness": thickness}
        for depth, thickness in zip(props.frame_depth, props.frame_thickness)
    ]
    for solid in solids(props.window_type, props.overall_width, props.overall_height, rise, lining, panels, 1.0):
        loops = [sampled(o) for o in (solid.outer, solid.inner) if o]
        triangles = tessellate_polygon([[Vector((x, z, 0.0)) for x, z in loop] for loop in loops])
        flat = [p for loop in loops for p in loop]
        front = [bm.verts.new((x, solid.y, z)) for x, z in flat]
        back = [bm.verts.new((x, solid.y + solid.depth, z)) for x, z in flat]
        for verts in (front, back):
            for triangle in triangles:
                bm.faces.new([verts[i] for i in triangle])
        start = 0
        for loop in loops:
            for i in range(len(loop)):
                a, b = start + i, start + (i + 1) % len(loop)
                bm.faces.new((front[a], front[b], back[b], back[a]))
            start += len(loop)
    return True
