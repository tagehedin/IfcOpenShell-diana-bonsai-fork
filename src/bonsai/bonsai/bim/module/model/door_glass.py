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
"""Glass in the leaf of Bonsai's parametric door, and a plate above its frame (fork).

Bonsai's leaf is a solid board. A balcony door, a shop door or a door in a stairwell has glass in it: a frame of wood or
metal round one pane, or round two with a rail between them. And where the hole is higher than the door, a plate covers
what is left. Like the sidelights this wraps Bonsai's generator: the door is made unchanged and its leaf exchanged.

The settings are in the door's BBIM_Door data and are written only when they are used, so other doors stay as they were.
"""

from __future__ import annotations

from typing import Any

import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.util.element
import ifcopenshell.util.unit
from ifcopenshell.util.shape_builder import ShapeBuilder, V

SETTINGS = ("glass_frame", "glass_below", "glass_rail", "glass_rail_width", "cover_above")
PANE = 0.024  # m, a sealed unit; never more than most of the leaf's own thickness


def of(source, scale: float = 1.0) -> dict[str, float] | None:
    """The settings, from a door's properties or its stored data; None when it has neither glass nor plate."""
    get = source.get if isinstance(source, dict) else lambda name, default: getattr(source, name, default)
    values = {name: float(get(name, 0.0) or 0.0) / scale for name in SETTINGS}
    return values if values["glass_frame"] > 0 or values["cover_above"] > 0 else None


def panes(width: float, height: float, glass: dict[str, float]) -> list[tuple[float, float, float, float]]:
    """(x0, z0, x1, z1) of the glass, from the leaf's lower corner. The rail's height counts from there as well."""
    frame, rail = glass["glass_frame"], glass["glass_rail"]
    x0, x1, z0, z1 = frame, width - frame, glass["glass_below"] or frame, height - frame
    if frame <= 0 or x1 <= x0 or z1 <= z0:
        return []
    above = rail + (glass["glass_rail_width"] or frame)
    parts = [(z0, rail), (above, z1)] if z0 < rail and above < z1 else [(z0, z1)]
    return [(x0, low, x1, high) for low, high in parts]


def _pane_depth(leaf_depth: float, unit: float) -> float:
    return min(PANE / unit, leaf_depth * 0.6)


def _box_of(item) -> tuple[Any, Any] | None:
    """(lowest corner, size) of a board that is extruded upwards."""
    if not item.is_a("IfcExtrudedAreaSolid") or tuple(item.ExtrudedDirection.DirectionRatios) != (0.0, 0.0, 1.0):
        return None
    curve = getattr(item.SweptArea, "OuterCurve", None)
    if curve is None or (
        item.Position is not None and item.Position.Axis and item.Position.Axis.DirectionRatios[2] < 1
    ):
        return None
    points = curve.Points.CoordList if curve.is_a("IfcIndexedPolyCurve") else [p.Coordinates for p in curve.Points]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    at = item.Position.Location.Coordinates if item.Position else (0.0, 0.0, 0.0)
    return (at[0] + min(xs), at[1] + min(ys), at[2]), (max(xs) - min(xs), max(ys) - min(ys), item.Depth)


def _leaves(representation, leaf_depth: float, door_height: float) -> list:
    found = []
    for item in representation.Items:
        box = _box_of(item)
        if box and abs(box[1][1] - leaf_depth) < leaf_depth * 1e-4 and box[1][2] > door_height / 3:
            found.append((item, *box))
    return found


def _upright(builder: ShapeBuilder, outer, holes, depth: float, position):
    """A board that stands in the wall's plane, with holes through it."""

    def curve(x0, z0, x1, z1):
        return builder.polyline([(x0, z0), (x1, z0), (x1, z1), (x0, z1)], closed=True)

    profile = builder.profile(curve(*outer), inner_curves=[curve(*hole) for hole in holes])
    return builder.extrude(profile, depth, position=V(*position), **builder.extrude_kwargs("Y"))


def add_door_representation(file: ifcopenshell.file, glass: dict[str, float], **data: Any):
    """As door_sidelight.add_door_representation, with the settings of this module in project units."""
    from . import door_sidelight

    height, cover = data["overall_height"], glass["cover_above"]
    context, lining = data["context"], data["lining_properties"]
    flat = context.TargetView == "ELEVATION_VIEW" or context.ContextType == "Plan"
    if cover > 0 and context.TargetView != "ELEVATION_VIEW":  # the hole in the wall takes the plate too
        data = {**data, "overall_height": height - cover}
    representation = door_sidelight.add_door_representation(file, **data)
    if representation is None or flat:
        return representation

    unit, builder = ifcopenshell.util.unit.calculate_unit_scale(file), ShapeBuilder(file)
    product, aspects = data.get("part_of_product"), {"Glazing": [], "Lining": []}
    exchanged = {}
    leaf_depth = data["panel_properties"].get("PanelDepth") or 0.035 / unit
    for item, corner, size in _leaves(representation, leaf_depth, height - cover):
        holes = panes(size[0], size[2], glass)
        if not holes:
            continue
        exchanged[item] = _upright(builder, (0.0, 0.0, size[0], size[2]), holes, size[1], corner)
        thick = _pane_depth(size[1], unit)
        for hole in holes:
            at = (corner[0], corner[1] + (size[1] - thick) / 2, corner[2])
            aspects["Glazing"].append(_upright(builder, hole, [], thick, at))
    if cover > 0:
        x0, x1 = door_sidelight.total_extents(data["overall_width"], data.get("sidelight"))
        at = (0.0, lining.get("LiningOffset") or 0.0, 0.0)
        plate = _upright(builder, (x0, height - cover, x1, height), [], lining.get("LiningDepth") or 0.05 / unit, at)
        aspects["Lining"].append(plate)

    for shape in [i for item in exchanged for i in file.get_inverse(item) if i.is_a("IfcShapeRepresentation")]:
        shape.Items = tuple(exchanged.get(i, i) for i in shape.Items)  # the shape itself and its part "Framing"
    for item in exchanged:
        ifcopenshell.util.element.remove_deep2(file, item)
    representation.Items = (*representation.Items, *aspects["Glazing"], *aspects["Lining"])
    if product:
        for name, items in aspects.items():
            if items:
                ifcopenshell.api.geometry.add_shape_aspect(
                    file, name, items=items, representation=representation, part_of_product=product
                )
    return representation


def bm_leaf(bm, size, position, props) -> list | None:
    """The leaf while it is being edited, from boxes: None when it has no glass."""
    from mathutils import Vector

    from .door import create_bm_box

    glass = of(props)
    holes = panes(size.x, size.z, glass) if glass else []
    if not holes:
        return None
    verts = []

    def board(x0, z0, x1, z1, depth=size.y):
        at = position + Vector((x0, (size.y - depth) / 2, z0))
        verts.extend(create_bm_box(bm, Vector((x1 - x0, depth, z1 - z0)), at))

    x0, x1 = holes[0][0], holes[0][2]
    board(0, 0, x0, size.z)
    board(x1, 0, size.x, size.z)
    edges = [0.0, *(z for hole in holes for z in (hole[1], hole[3])), size.z]
    for low, high in zip(edges[::2], edges[1::2]):
        board(x0, low, x1, high)
    for hole in holes:
        board(*hole, depth=_pane_depth(size.y, 1.0))
    return verts
