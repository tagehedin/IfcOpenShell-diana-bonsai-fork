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

"""Inset: how deep a filling (window, door, anything in a host's void) sits in its host.

Martin 2026-12-14, Revit-style: Inset is measured from the host face the filling FACES to the filling's
frame (karm) front face; positive = into the wall, 0 = flush. Bonsai's parametric doors/windows give the frame
position in their data; other elements (e.g. imported ones) use their outermost face. A Bonsai filling faces along its own -Y
axis (measured on the showcase: every facade window is 50 mm in from the outer face on its -Y side), so a
flip (180 deg turn) measures from the other face, like Revit's "flip facing".

The geometry is the truth. The value is mirrored into the element's IFC data (pset "Placement", property
"Inset", project length unit) after every update and on save, so schedules can show it; editing that property
directly does not move the element. To change it: the tool header's Inset field (Enter applies to every
selected filling) or moving the filling with G perpendicular to the wall.
In a model made in another program, only fillings the user moved in Bonsai get the pset (see sync_all_insets).
"""

from __future__ import annotations

import json
import math

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.unit
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.model import fill_autoregen

PSET = "Placement"
PROP = "Inset"
DEBOUNCE_S = 0.25
TOLERANCE = 1e-5  # m: a header value this close to the measured inset is not an edit
MIN_FACING_COS = math.cos(math.radians(30))  # the filling must face a host face within 30 degrees

_applying = False


def facing_direction(obj: bpy.types.Object) -> Vector:
    return (obj.matrix_world.to_3x3() @ Vector((0.0, -1.0, 0.0))).normalized()


def measure_inset(obj: bpy.types.Object, host_obj: bpy.types.Object | None = None) -> float | None:
    """Inset in metres, or None if obj is not a filling with a loaded host.

    host_obj: measure against this wall instead of the filling's own host (re-hosting, fill_rehost)."""
    element = tool.Ifc.get_entity(obj)
    if not element:
        return None
    if host_obj is None:
        if not getattr(element, "FillsVoids", None):
            return None
        host_obj = fill_autoregen.get_host_obj(element)
    if not host_obj:
        return None
    facing = facing_direction(obj)
    from bonsai.bim.module.model import curved_wall

    if curved_wall.is_curved(tool.Ifc.get_entity(host_obj)):
        return curved_wall.measure_inset(obj, host_obj, frame_front_local_y(element))
    # The host's thickness axis is the local axis most parallel to the way the filling faces: Y for Bonsai's
    # walls, Z for slabs and roofs (roof windows, hatches; audit DW-10, 2026-12-15).
    host_rot = host_obj.matrix_world.to_3x3()
    dots = [
        facing.dot((host_rot @ axis).normalized()) for axis in (Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1)))
    ]
    i = max(range(3), key=lambda k: abs(dots[k]))
    if abs(dots[i]) < MIN_FACING_COS:
        return None  # the filling faces no host face: any number would be misleading
    coords = [c[i] for c in host_obj.bound_box]
    face_local = Vector((0.0, 0.0, 0.0))
    face_local[i] = max(coords) if dots[i] > 0 else min(coords)
    face = host_obj.matrix_world @ face_local
    if (frame_y := frame_front_local_y(element)) is not None:
        front = (obj.matrix_world @ Vector((0.0, frame_y, 0.0))).dot(facing)
    else:
        from bonsai.bim.module.window_trim import karm_box  # without a window type's trim (2026-12-17)

        front = max((obj.matrix_world @ c).dot(facing) for c in karm_box.local_corners(obj))
    return face.dot(facing) - front


def frame_front_local_y(element) -> float | None:
    """Local Y (metres) of the frame's (karm) front face for Bonsai's parametric doors/windows, or None.

    Their BBIM_Door/BBIM_Window data puts the lining (frame) lining_offset in front of the element's reference
    plane (local y = 0), in project units. Casing (foder), handles and sliding leaves stick out beyond it and
    are ignored, as Martin decided 2026-12-14. Other elements fall back to their outermost geometry."""
    for pset_name in ("BBIM_Door", "BBIM_Window"):
        data = ifcopenshell.util.element.get_pset(element, pset_name, "Data")
        if not data:
            continue
        try:
            offset = float(json.loads(data).get("lining_properties", {}).get("lining_offset", 0.0) or 0.0)
        except (ValueError, TypeError, AttributeError):
            return None
        return offset * ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    return None


def next_inset(props) -> float:
    """Where the next door or window comes: the typed value, or else what its type says."""
    if props.own_inset:
        return props.own_inset_value
    if not tool.Ifc.get() or not (props.relating_type_id or "").isdigit():
        return 0.0
    try:
        element_type = tool.Ifc.get().by_id(int(props.relating_type_id))
    except RuntimeError:  # deleted
        return 0.0
    return frame_front_local_y(element_type) or 0.0


def set_next_inset(props, value: float) -> None:
    props.own_inset, props.own_inset_value = True, value


by_hand = False  # True while the tool in hand puts one in: what a script or a room places isn't the next one


def place_next(obj: bpy.types.Object, host_obj: bpy.types.Object) -> None:
    """A door or window goes to the typed depth, before its opening is made where it stands."""
    props = tool.Model.get_model_props()
    if by_hand and props.own_inset and (now := measure_inset(obj, host_obj)) is not None:
        obj.matrix_world.translation += facing_direction(obj) * (now - props.own_inset_value)


def set_inset(obj: bpy.types.Object, value: float) -> bool:
    """Move obj perpendicular to its host so its Inset becomes value (metres). Returns True if it moved."""
    current = measure_inset(obj)
    if current is None or abs(current - value) <= TOLERANCE:
        return False
    obj.matrix_world.translation += facing_direction(obj) * (current - value)
    return True


def write_inset_pset(obj: bpy.types.Object) -> bool:
    """Mirror the measured Inset into IFC if missing or different. Must run inside an IFC operator."""
    value = measure_inset(obj)
    element = tool.Ifc.get_entity(obj)
    if value is None or not element:
        return False
    from bonsai.bim.module.window_trim import karm_box

    if karm_box.is_plan_symbol(obj) and frame_front_local_y(element) is None:
        return False  # its symbol in a plan drawing doesn't tell where the frame is
    ifc_file = tool.Ifc.get()
    # 0.01 mm resolution: measuring through placements leaves float noise (99.999993) that schedules would show
    unit_value = round(round(value, 5) / ifcopenshell.util.unit.calculate_unit_scale(ifc_file), 6) + 0.0  # no -0.0
    # The element's own pset only: a "Placement" pset on the type must never receive an occurrence's Inset
    # (Inset is an instance value; audit DW-13, 2026-12-15).
    pset = ifcopenshell.util.element.get_pset(element, PSET, should_inherit=False)
    if pset and pset.get(PROP) is not None and abs(pset[PROP] - unit_value) < 1e-6 and _is_length(ifc_file, pset):
        return False
    if pset and pset.get(PROP) is not None:  # replace, so an old value of another type (IfcReal) cannot stay
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=ifc_file.by_id(pset["id"]), properties={PROP: None})
        pset = ifcopenshell.util.element.get_pset(element, PSET, should_inherit=False)
    if pset:
        pset_entity = ifc_file.by_id(pset["id"])
    else:
        pset_entity = ifcopenshell.api.pset.add_pset(ifc_file, product=element, name=PSET)
    # a length, so other tools show it with the project's unit (a plain float would become IfcReal)
    length = ifc_file.create_entity("IfcLengthMeasure", unit_value)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={PROP: length})
    return True


def _is_length(ifc_file, pset: dict) -> bool:
    entity = ifc_file.by_id(pset["id"])
    return any(
        p.Name == PROP and p.NominalValue and p.NominalValue.is_a("IfcLengthMeasure")
        for p in getattr(entity, "HasProperties", ())
    )


def sync_all_insets() -> int:
    """On save: mirror the Inset of every hosted filling (inside the save's IFC transaction).

    A model made in another program (bip_pset.is_foreign_model) gets no new "Placement" pset on save: saving an
    Archicad/Revit model must not add fork data to all its windows and doors (2026-12-17: 107 on the A-40).
    Only fillings that already carry the fork's Inset there are kept up to date: they got it when the user moved
    one of them in Bonsai (Inset field, G, schedule, re-hosting), and a stale number would lie about the model."""
    from bonsai.bim.module.project import bip_pset

    ifc_file = tool.Ifc.get()
    if not ifc_file:
        return 0
    foreign = bool(bip_pset.is_foreign_model(ifc_file))
    changed = 0
    for rel in ifc_file.by_type("IfcRelFillsElement"):
        element = rel.RelatedBuildingElement
        if foreign and not _has_own_inset(element):
            continue
        obj = tool.Ifc.get_object(element)
        if obj and write_inset_pset(obj):
            changed += 1
    return changed


def _has_own_inset(element) -> bool:
    pset = ifcopenshell.util.element.get_pset(element, PSET, should_inherit=False)
    return bool(pset) and pset.get(PROP) is not None


# ---------------------------------------------------------------------------------------------------------------------
# The tool header field (BIMModelProperties.fill_inset), same pattern as offset_live's Offset field: Bonsai itself
# writes the active filling's measured Inset into the field; only a value that differs from it is a user edit.


def _is_user_edit(value: float) -> bool:
    if not tool.Ifc.get() or not _selected_fillings():
        return False
    obj = tool.Blender.get_active_object()
    current = measure_inset(obj) if obj else None
    if current is None:
        return True
    return abs(value - current) > TOLERANCE


def _selected_fillings() -> list[bpy.types.Object]:
    return [o for o in tool.Model.get_selected_mesh_ifc_objects() if measure_inset(o) is not None]


def on_inset_update(props, context) -> None:
    if _applying or not _is_user_edit(props.fill_inset):
        return
    if bpy.app.timers.is_registered(_apply_later):
        bpy.app.timers.unregister(_apply_later)
    bpy.app.timers.register(_apply_later, first_interval=DEBOUNCE_S)


def _apply_later():
    global _applying
    if not _is_user_edit(tool.Model.get_model_props().fill_inset):
        return None
    override = {}
    window = bpy.context.window or next(iter(bpy.context.window_manager.windows), None)
    if window:
        override = {"window": window, "screen": window.screen}
        area = next((a for a in window.screen.areas if a.type == "VIEW_3D"), None)
        if area:
            override["area"] = area
            override["region"] = next((r for r in area.regions if r.type == "WINDOW"), None)
    _applying = True
    try:
        with bpy.context.temp_override(**override):
            # Own undo step in the UI; never without a window: an undo push there segfaults (headless, 2026-12-14).
            bpy.ops.bim.apply_fill_inset("EXEC_DEFAULT", not bpy.app.background)
    except RuntimeError as e:
        print(f"Inset: could not apply ({e})")
    finally:
        _applying = False
    for win in bpy.context.window_manager.windows:  # the tool header does not redraw by itself after a timer
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()
    return None


class ApplyFillInset(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.apply_fill_inset"
    bl_label = "Apply Inset"
    bl_description = "Move the selected windows/doors to the Inset (depth from the wall face they face), one undo step"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(_selected_fillings())

    def _execute(self, context):
        value = tool.Model.get_model_props().fill_inset
        moved = [obj for obj in _selected_fillings() if set_inset(obj, value)]
        if not moved:
            return {"CANCELLED"}
        context.view_layer.update()
        stats = fill_autoregen.update_fillings(moved, allow_rehost=False)  # an Inset never changes the wall
        # update_fillings puts back any filling the new Inset would take out of its host (audit DW-14, 2026-12-15)
        kept = stats.get("kept in host", 0)
        if kept:
            self.report(
                {"WARNING"},
                f"Inset {value * 1000:g} mm would take {kept} element(s) out of the wall; not applied to them",
            )
            self._show_real_inset(context)
        if done := len(moved) - kept:
            self.report({"INFO"}, f"Inset: {done} element(s) moved")
        from bonsai.bim.module.model import fill_rehost  # fork 2026-12-16: e.g. "passar inte längre sin typ"

        for message in fill_rehost.messages:
            if "passar inte" in message:
                self.report({"WARNING"}, message)
        return {"FINISHED"}

    def _show_real_inset(self, context) -> None:
        """Put the active element's real Inset back in the header field, so it doesn't keep showing the refused value."""
        global _applying
        obj = context.active_object
        inset = measure_inset(obj) if obj else None
        if inset is None:
            return
        was_applying = _applying
        _applying = True
        try:
            tool.Model.get_model_props().fill_inset = round(inset, 5) + 0.0
        finally:
            _applying = was_applying
