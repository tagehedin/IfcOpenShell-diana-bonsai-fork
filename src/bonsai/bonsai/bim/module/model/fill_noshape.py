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

"""Doors and windows whose type has no 3D shape (fork, batch 7a-1, 2026-12-21).

Archicad (and other tools) export door/window types without any representation; the shape sits on each occurrence.
Bonsai builds a moved filling's new opening from the TYPE's shape, so on such a file moving a door raised
``create_shape(None)`` (A-40: all 63 doors and 44 windows). Here such a filling keeps the hole it has: the opening
moves with the filling by the same placement change and the host is recut there. The opening's size is not changed
and the user is told so in plain words.

Only placements change in the IFC. ``RecalculateFill._execute`` sends unshaped fillings here (one ``# fork:`` line),
which covers every caller (move macros, the timer, the Regen button, flip, save).
"""

from __future__ import annotations

import bpy
import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import ifcopenshell.util.unit
import numpy as np

import bonsai.core.geometry
import bonsai.tool as tool

messages: list[str] = []


def _body_context_rep(element: ifcopenshell.entity_instance):
    return ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")


def has_shape_source(filling: ifcopenshell.entity_instance) -> bool:
    """True when Bonsai can build a new opening for ``filling`` (mirrors
    ``FilledOpeningGenerator.generate_opening_from_filling``): with a type, the type needs a Model/Profile/
    ELEVATION_VIEW or a Model/Body/MODEL_VIEW representation; without a type, the occurrence needs a body."""
    filling_type = ifcopenshell.util.element.get_type(filling)
    if filling_type is not None:
        if ifcopenshell.util.representation.get_representation(filling_type, "Model", "Profile", "ELEVATION_VIEW"):
            return True
        return _body_context_rep(filling_type) is not None
    return _body_context_rep(filling) is not None


def split(objs) -> tuple[list[bpy.types.Object], list[bpy.types.Object]]:
    """(shaped, unshaped) fillings; objects that are not fillings stay with the shaped ones (upstream's code skips
    them as before)."""
    shaped, unshaped = [], []
    for obj in objs:
        element = tool.Ifc.get_entity(obj)
        if element is not None and getattr(element, "FillsVoids", None) and not has_shape_source(element):
            unshaped.append(obj)
        else:
            shaped.append(obj)
    return shaped, unshaped


def _label(element: ifcopenshell.entity_instance) -> str:
    filling_type = ifcopenshell.util.element.get_type(element)
    return (filling_type.Name if filling_type is not None and filling_type.Name else None) or element.Name or "?"


def move_opening_with_filling(obj: bpy.types.Object) -> bool:
    """Write ``obj``'s placement and move its opening(s) by the same change, keeping the opening's body; recut the
    host(s). Must run inside an IFC operator and ``tool.Geometry.batch_host_recut()``. True if anything changed."""
    element = tool.Ifc.get_entity(obj)
    if element is None or not element.FillsVoids:
        return False
    ifc_file = tool.Ifc.get()
    openings = [r.RelatingOpeningElement for r in element.FillsVoids]
    hosts = []
    for opening in openings:
        hosts.extend(r.RelatingBuildingElement for r in opening.VoidsElements or [])
    host_moved = False
    for host in hosts:
        host_obj = tool.Ifc.get_object(host)
        if host_obj and tool.Ifc.is_moved(host_obj):
            bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=host_obj)
            host_moved = True

    if not tool.Ifc.is_moved(obj):
        if host_moved:
            _recut(hosts)
        return host_moved
    # Both matrices in project units, in IFC space (no Blender offset involved): the opening keeps its place
    # relative to the filling.
    old_filling = ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)
    relative = {
        op: np.linalg.inv(old_filling) @ ifcopenshell.util.placement.get_local_placement(op.ObjectPlacement)
        for op in openings
    }
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    new_filling = ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement)
    for opening, rel in relative.items():
        # should_transform_children=False: a filling placed relative to its opening (Archicad IFC2X3) keeps the
        # world position just written.
        ifcopenshell.api.geometry.edit_object_placement(
            ifc_file, product=opening, matrix=new_filling @ rel, is_si=False
        )
        opening_obj = tool.Ifc.get_object(opening)
        if opening_obj is not None:  # an opening shown in Blender follows too
            m = ifcopenshell.util.placement.get_local_placement(opening.ObjectPlacement)
            m[:3, 3] *= ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
            opening_obj.matrix_world = tool.Loader.apply_blender_offset_to_matrix_world(opening_obj, m)
            tool.Geometry.record_object_position(opening_obj)
    # The filling's own placement may be relative to the opening: rewrite it once more from Blender so its world
    # position is exactly what the user sees (the call above kept it, this is a no-op guard against rounding).
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)

    _recut(hosts)
    note = f"{_label(element)}: the type has no 3D shape – the opening moves along but is not resized."
    if note not in messages:
        messages.append(note)
    return True


def _recut(hosts) -> None:
    recut = set()
    for host in hosts:
        recut.add(host)
        recut.update(ifcopenshell.util.element.get_decomposition(host))
    for host in recut:
        host_obj = tool.Ifc.get_object(host)
        if host_obj and host_obj.data:
            representation = tool.Geometry.get_active_representation(host_obj)
            if representation:
                tool.Geometry.recut_host(host_obj, representation)


def handle(operator, objs) -> list[bpy.types.Object]:
    """Fork hook for ``RecalculateFill._execute``: move the unshaped fillings' openings here, report once, and
    return the fillings upstream's code should handle."""
    shaped, unshaped = split(objs)
    if not unshaped:
        return shaped
    messages.clear()
    for obj in unshaped:
        move_opening_with_filling(obj)
    if messages:
        from bonsai.bim.module.model import fill_rehost

        for note in messages:
            if note not in fill_rehost.messages:
                fill_rehost.messages.append(note)
        operator.report({"WARNING"}, " ".join(messages[:3]) + (" …" if len(messages) > 3 else ""))
    return shaped
