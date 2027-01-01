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

"""Sidelights (sidoljus) for Bonsai's parametric door.

diana-bonsai-fork 2026-12-11 (Martin: "vi behöver en dörr som har sidoljus"). Bonsai's door generator
(ifcopenshell.api.geometry.add_door_representation) knows a transom window but no sidelights. This
bolt-on wraps it: the door itself is generated unchanged, and a fixed glazed sidelight is added on the
left, right or both sides, in the same lining (depth, thickness, offset), with the same frame and
glass as the door's transom window. With a transom, the sidelight can be divided at the transom height
(överljus over the sidelight too) or be one full-height pane.

Geometry convention: ``overall_width`` stays the width of the DOOR part, so Bonsai's own gizmos and
panel maths are untouched. A right sidelight extends from ``overall_width`` to +X, a left one to -X;
the object origin stays at the door lining's corner. Construction (Martin 2026-12-11, "själva geometriska
uppbyggnaden"): one frame for the whole unit. The door's own lining jamb IS the post between door and
sidelight (the sidelight has no inner jamb, so no overlapping solids); the sidelight's outer jamb, head and
sill have the door lining's section (thickness x full depth); the glazing bead and glass sit inside the
clear opening, centred in the frame depth. The Profile (ELEVATION_VIEW) outline, which Bonsai
uses to cut the wall opening, and the casing are widened to the whole unit.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import ifcopenshell
import ifcopenshell.api.geometry
from ifcopenshell.api.geometry.add_door_representation import create_ifc_door_lining
from ifcopenshell.api.geometry.add_window_representation import create_ifc_window
from ifcopenshell.util.shape_builder import ShapeBuilder, V

if TYPE_CHECKING:
    import bmesh

SIDES = ("NONE", "LEFT", "RIGHT", "BOTH")


def _sides(side: str) -> list[str]:
    return {"LEFT": ["LEFT"], "RIGHT": ["RIGHT"], "BOTH": ["LEFT", "RIGHT"]}.get(side, [])


def total_extents(overall_width: float, sidelight: dict[str, Any] | None) -> tuple[float, float]:
    """(x_min, x_max) of the whole door unit, sidelights included, in the same units as the input."""
    if not sidelight:
        return 0.0, overall_width
    sides = _sides(sidelight.get("side", "NONE"))
    width = sidelight.get("width", 0.0)
    return (-width if "LEFT" in sides else 0.0), overall_width + (width if "RIGHT" in sides else 0.0)


def _field_geometry(side: str, overall_width: float, width: float, lining_thickness: float) -> tuple[float, float]:
    """x position and width of a sidelight field, outside the door's lining (its jamb is the shared post)."""
    if side == "RIGHT":
        return overall_width, width
    return -width, width


def glazing_section(depth: float, frame_depth: float) -> tuple[float, float]:
    """(y offset, depth) of the glazing bead: centred in the frame depth, never deeper than the frame."""
    bead = min(frame_depth, depth * 0.7)
    return (depth - bead) / 2, bead


def _windows(
    side: str,
    overall_width: float,
    overall_height: float,
    sidelight: dict[str, Any],
    lining: dict[str, Any],
    panel: dict[str, Any],
) -> list[tuple[Any, list[float], Any, float]]:
    """Per sidelight window part: (position, lining thickness L/T/R/B, size, z) - one or two parts."""
    lt = lining["LiningThickness"]
    depth = lining["LiningDepth"]
    tt = lining["TransomThickness"] / 2  # Bonsai halves it: each half belongs to the window below/above
    x, w = _field_geometry(side, overall_width, sidelight["width"], lt)
    # thickness order of create_ifc_window: (LEFT, TOP, RIGHT, BOTTOM); the inner side is the door's jamb
    left, right = (lt, 0.0) if side == "LEFT" else (0.0, lt)
    parts = []
    if tt and sidelight.get("transom", True):
        low_h = lining["TransomOffset"] + tt
        parts.append(((x, 0.0, 0.0), [left, tt, right, lt], (w, depth, low_h)))
        parts.append(((x, 0.0, low_h), [left, lt, right, tt], (w, depth, overall_height - low_h)))
    else:
        parts.append(((x, 0.0, 0.0), [left, lt, right, lt], (w, depth, overall_height)))
    return parts


def add_door_representation(
    file: ifcopenshell.file,
    sidelight: dict[str, Any] | None = None,
    glass: dict[str, float] | None = None,
    **data: Any,
) -> ifcopenshell.entity_instance | None:
    """Drop-in for ifcopenshell.api.geometry.add_door_representation with an optional ``sidelight``:
    {"side": NONE|LEFT|RIGHT|BOTH, "width": float, "transom": bool}, lengths in project units.
    ``glass``: glass in the leaf and a plate above the frame, as door_glass.of() gives it."""
    if glass:
        from . import door_glass

        return door_glass.add_door_representation(file, glass, sidelight=sidelight, **data)
    sides = _sides((sidelight or {}).get("side", "NONE"))
    if not sides or (sidelight or {}).get("width", 0) <= 0:
        return ifcopenshell.api.geometry.add_door_representation(file, **data)

    context = data["context"]
    overall_width = data["overall_width"]
    overall_height = data["overall_height"]
    lining = dict(data["lining_properties"])
    panel = data["panel_properties"]
    x_min, x_max = total_extents(overall_width, sidelight)
    builder = ShapeBuilder(file)

    if context.TargetView == "ELEVATION_VIEW":
        rect = builder.rectangle((x_max - x_min, 0, overall_height), position=(x_min, 0, 0))
        return builder.get_representation(context, rect)

    if context.ContextIdentifier == "Annotation":
        # Only sliding doors have an Annotation symbol (the slide arrow); sidelights don't change it.
        return ifcopenshell.api.geometry.add_door_representation(file, **data)

    # The door's casing only spans the door: draw it ourselves around the whole unit instead.
    casing_thickness = lining.get("CasingThickness", 0.0)
    casing_depth = lining.get("CasingDepth", 0.0)
    data = dict(data, lining_properties=dict(lining, CasingThickness=0.0))
    representation = ifcopenshell.api.geometry.add_door_representation(file, **data)
    if representation is None:
        return None

    lt = lining["LiningThickness"]
    depth = lining["LiningDepth"]
    offset_y = lining["LiningOffset"]
    frame_thickness = panel.get("FrameThickness", 0.035 / _unit_scale(file))
    frame_depth = panel.get("FrameDepth", 0.035 / _unit_scale(file))
    glass_thickness = 0.01 / _unit_scale(file)

    new_items: list[ifcopenshell.entity_instance] = []
    aspects: dict[str, list[ifcopenshell.entity_instance]] = {"Lining": [], "Framing": [], "Glazing": []}

    glass_y0, glass_depth = glazing_section(depth, frame_depth)

    if context.ContextType == "Plan":
        for side in sides:
            x, w = _field_geometry(side, overall_width, sidelight["width"], lt)
            jamb_x = x if side == "LEFT" else x + w - lt
            clear_x0, clear_x1 = (x + lt, x + w) if side == "LEFT" else (x, x + w - lt)
            # outer jamb (cut), the sill seen below the cut (frame faces), glazing bead (cut) and the glass line
            new_items.append(builder.rectangle((lt, depth), position=(jamb_x, offset_y)))
            for y in (offset_y, offset_y + depth):
                new_items.append(builder.polyline([(clear_x0, y), (clear_x1, y)]))
            new_items.append(
                builder.rectangle((clear_x1 - clear_x0, glass_depth), position=(clear_x0, offset_y + glass_y0))
            )
            glass_y = offset_y + glass_y0 + glass_depth / 2
            new_items.append(builder.polyline([(clear_x0, glass_y), (clear_x1, glass_y)]))
        # the frame band continues across the door opening (threshold seen below the cut), so the whole
        # unit reads as one glazed partition: Martin's reference drawing 2026-12-11
        for y in (offset_y, offset_y + depth):
            new_items.append(builder.polyline([(lt, y), (overall_width - lt, y)]))
        representation.Items = tuple(representation.Items) + tuple(new_items)
        return representation

    # Model/Body: frame with the door lining's section, bead + glass centred in the frame depth
    for side in sides:
        for position, thickness, size in _windows(side, overall_width, overall_height, sidelight, lining, panel):
            left, top, right, bottom = thickness
            frame_size = V(size[0] - left - right, glass_depth, size[2] - top - bottom)
            items = create_ifc_window(
                builder,
                V(*size),
                thickness,
                0.0,
                glass_y0,
                frame_size,
                frame_thickness,
                glass_thickness,
                V(*position),
                x_offsets=list(thickness),
            )
            for name in aspects:
                aspects[name] += items.get(name, [])
    window_items = aspects["Lining"] + aspects["Framing"] + aspects["Glazing"]
    builder.translate(window_items, (0, offset_y, 0))
    new_items += window_items

    if not offset_y and casing_thickness:
        # same layout as Bonsai's door casing (both faces of the wall), over the whole unit
        overlap = max(casing_thickness - lt, 0)
        size = V(x_max - x_min + overlap * 2, casing_depth, overall_height + overlap)
        for y in (-casing_depth, depth):
            casing = create_ifc_door_lining(builder, size, casing_thickness, V(x_min - overlap, y, 0))
            new_items.append(casing)
            aspects["Lining"].append(casing)

    representation.Items = tuple(representation.Items) + tuple(new_items)
    part_of_product = data.get("part_of_product")
    if part_of_product:
        for name, items in aspects.items():
            if items:
                ifcopenshell.api.geometry.add_shape_aspect(
                    file, name, items=items, representation=representation, part_of_product=part_of_product
                )
    return representation


def _unit_scale(file: ifcopenshell.file) -> float:
    import ifcopenshell.util.unit

    return ifcopenshell.util.unit.calculate_unit_scale(file)


def add_bm_sidelights(bm: bmesh.types.BMesh, props: Any) -> list[bmesh.types.BMVert]:
    """Live preview while editing: the same sidelights in the bmesh (SI units, before lining offset)."""
    from mathutils import Vector

    from bonsai.bim.module.model.window import create_bm_window

    sides = _sides(props.sidelight_side)
    if not sides or props.sidelight_width <= 0:
        return []
    lining = {
        "LiningThickness": props.lining_thickness,
        "LiningDepth": props.lining_depth,
        "TransomThickness": props.transom_thickness,
        "TransomOffset": props.transom_offset,
    }
    sidelight = {"width": props.sidelight_width, "transom": props.sidelight_transom}
    verts: list = []
    for side in sides:
        for position, thickness, size in _windows(
            side, props.overall_width, props.overall_height, sidelight, lining, {}
        ):
            left, top, right, bottom = thickness
            glass_y0, glass_depth = glazing_section(props.lining_depth, props.frame_depth)
            frame_size = Vector((size[0] - left - right, glass_depth, size[2] - top - bottom))
            a, b, c = create_bm_window(
                bm,
                Vector(size),
                thickness,
                0.0,
                glass_y0,
                frame_size,
                props.frame_thickness,
                0.01,
                Vector(position),
                x_offsets=list(thickness),
            )
            verts += a + b + c
    return verts
