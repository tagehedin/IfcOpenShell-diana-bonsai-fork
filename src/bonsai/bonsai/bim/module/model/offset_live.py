# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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

"""Apply the tool header's "Offset" field as soon as the user enters a value.

Typing a number in Offset (height above the element's storey) and pressing Enter moves every
selected element to that height and regenerates it (what the refresh button plus Shift+G did as
two separate steps), as one undo step.

Bonsai itself also writes this field: the selection handler fills in the active element's current
offset on every selection change and after every IFC commit, and the "get" arrow does the same.
Those writes must never move anything. They always write the active element's real offset, so a
value that equals it is not a user edit and is ignored; only a different value is applied.
Dragging the field fires on every step, so the apply waits until the value has been still for a
moment and then runs once.
"""

from __future__ import annotations

import bpy
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit

import bonsai.core.model as core
import bonsai.tool as tool

DEBOUNCE_S = 0.25
# 0.01 mm, in metres: a typed value closer than this to the current offset counts as unchanged.
TOLERANCE = 1e-5

_applying = False

FILL_CLASSES = ("IfcWindow", "IfcWindowStandardCase", "IfcDoor", "IfcDoorStandardCase")
NON_REGEN_PROFILE_CLASSES = ("IfcCableCarrierSegment", "IfcCableSegment", "IfcDuctSegment", "IfcPipeSegment")


def get_offset_from_storey(obj: bpy.types.Object) -> float | None:
    """World height of obj above its containing storey (metres), or None if it isn't on a storey.

    Shared with the selection handler so both always compute the same number (world Z, so Block
    members, which are parented, report their real height)."""
    element = tool.Ifc.get_entity(obj)
    if not element:
        return None
    container = ifcopenshell.util.element.get_container(element)
    if not container or not container.is_a("IfcBuildingStorey"):
        return None
    unit_scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    storey_z = ifcopenshell.util.placement.get_storey_elevation(container) * unit_scale
    return round(obj.matrix_world.translation.z - storey_z, 6) or 0.0  # else the header shows -0.00019 mm


def is_something_selected() -> bool:
    """Bonsai's own list also holds the active object when nothing is selected. The header then shows the settings of
    the next new element, and a height typed there also changed the wall that was drawn last."""
    view_layer = bpy.context.view_layer
    return bool(view_layer and any(True for _ in view_layer.objects.selected))


def _is_user_edit(value: float) -> bool:
    if not tool.Ifc.get() or not is_something_selected() or not tool.Model.get_selected_mesh_ifc_objects():
        return False
    obj = tool.Blender.get_active_object()
    current = get_offset_from_storey(obj) if obj else None
    if current is None:
        # Bonsai only writes the field for an active element on a storey, so this is the user.
        return True
    return abs(value - current) > TOLERANCE


def on_offset_update(props, context) -> None:
    """Update callback of BIMModelProperties.wall_offset_from_level."""
    if _applying:
        return
    if not _is_user_edit(props.wall_offset_from_level):
        return
    if bpy.app.timers.is_registered(_apply_later):
        bpy.app.timers.unregister(_apply_later)
    bpy.app.timers.register(_apply_later, first_interval=DEBOUNCE_S)


def _apply_later():
    global _applying
    props = tool.Model.get_model_props()
    # Check again: selection or value may have changed while waiting.
    if not _is_user_edit(props.wall_offset_from_level):
        return None
    override = _view3d_override()
    _applying = True
    try:
        if override:
            with bpy.context.temp_override(**override):
                bpy.ops.bim.apply_wall_offset_and_regen()
        else:
            bpy.ops.bim.apply_wall_offset_and_regen()
    except RuntimeError as e:
        print(f"Offset: could not apply ({e})")
    finally:
        _applying = False
    return None


def _view3d_override() -> dict | None:
    window = bpy.context.window or (
        bpy.context.window_manager.windows[0] if bpy.context.window_manager.windows else None
    )
    if not window:
        return None
    for area in window.screen.areas:
        if area.type == "VIEW_3D":
            region = next((r for r in area.regions if r.type == "WINDOW"), None)
            return {"window": window, "screen": window.screen, "area": area, "region": region}
    return {"window": window, "screen": window.screen}


def _regen_kind(element) -> str | None:
    """Which regeneration Shift+G would run for this element (mirrors hotkey_S_G in workspace.py)."""
    usage = tool.Model.get_usage_type(element)
    if usage == "LAYER2":
        return "wall_underside" if tool.Model.has_underside_connection(element) else "wall"
    if usage == "LAYER3":
        return "slab"
    if tool.System.get_ports(element):
        return "ports"
    if usage == "PROFILE" and element.is_a() not in NON_REGEN_PROFILE_CLASSES:
        return "profile"
    if element.is_a() in FILL_CLASSES:
        return "fill"
    # IfcSpace is left out on purpose: Shift+G on a space regenerates it from its bounding walls,
    # which is a different action from "move it up".
    return None


class ApplyWallOffsetAndRegen(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.apply_wall_offset_and_regen"
    bl_label = "Apply Offset and Regenerate"
    bl_description = "Move the selected elements to the Offset above their storey, then regenerate them (one undo step)"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(tool.Model.get_selected_mesh_ifc_objects())

    def _execute(self, context):
        objs = tool.Model.get_selected_mesh_ifc_objects()
        bpy.ops.bim.change_wall_offset()
        context.view_layer.update()  # regeneration reads the new world matrices

        groups: dict[str, list[bpy.types.Object]] = {}
        for obj in objs:
            element = tool.Ifc.get_entity(obj)
            if element and (kind := _regen_kind(element)):
                groups.setdefault(kind, []).append(obj)

        for kind, group in groups.items():
            if kind == "ports":
                for obj in group:  # this operator only acts on the active object
                    with context.temp_override(active_object=obj, object=obj, selected_objects=[obj]):
                        bpy.ops.bim.regenerate_distribution_element()
                continue
            with context.temp_override(active_object=group[0], object=group[0], selected_objects=group):
                if kind == "wall":
                    bpy.ops.bim.recalculate_wall()
                elif kind == "wall_underside":
                    bpy.ops.bim.regenerate_wall_to_underside()
                elif kind == "slab":
                    bpy.ops.bim.recalculate_slab()
                elif kind == "profile":
                    bpy.ops.bim.recalculate_profile()
                elif kind == "fill":
                    # Through the fill rules, not bpy.ops.bim.recalculate_fill: a window/door may not leave its
                    # host (Martin 2026-12-14), and the Regen commits the placement, so nothing would catch it
                    # later (audit DW-05, 2026-12-15).
                    from bonsai.bim.module.model import fill_autoregen

                    # An Offset never changes the wall (re-hosting is for G moves only, review 2026-12-16).
                    kept = fill_autoregen.update_fillings(group, allow_rehost=False).get("kept in host", 0)
                    if kept:
                        self.report(
                            {"WARNING"},
                            f"Offset would take {kept} window(s)/door(s) out of their wall; they were not moved",
                        )
            if kind == "slab":
                for obj in group:
                    wall_objs = tool.Model.get_connected_wall_objs(tool.Ifc.get_entity(obj))
                    if wall_objs:
                        core.regenerate_wall_to_underside(tool.Ifc, tool.Geometry, tool.Model, wall_objs)
        return {"FINISHED"}
