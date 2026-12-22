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
"""Schakt: one shaft that cuts an opening in every slab between two storeys, kept together (fork, larger items,
2026-12-22; Revit's shaft opening). The shaft is an IfcGroup (ObjectType 'Schakt') with pset AS_Schakt {Profil:
the outline in project coordinates, Fran / Till: storey GlobalIds}; its openings are IfcOpeningElements voiding the
slabs, members of the group. 'Uppdatera' throws the openings away and cuts again, so slabs added or moved later are
cut too, and a moved or resized shaft follows its profile. Slabs cut: IfcSlab (floors and roofs) whose top lies
above the bottom storey's floor and at most at the top storey's floor (+0.5 m), and whose plan meets the profile."""

import json
import math

import bpy
import ifcopenshell.api.feature
import ifcopenshell.api.geometry
import ifcopenshell.api.group
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.util.element
import ifcopenshell.util.representation
import ifcopenshell.util.shape_builder
import ifcopenshell.util.unit
import numpy as np
import shapely
import shapely.affinity

import bonsai.tool as tool
from bonsai.bim.module.areor.operator import _offsets, _z_range, storeys, to_blender, to_project

OBJECT_TYPE = "Schakt"
PSET = "AS_Schakt"
SLACK = 0.05  # the opening reaches this far past both faces of the slab


def shafts(ifc_file) -> list:
    return sorted((g for g in ifc_file.by_type("IfcGroup") if g.ObjectType == OBJECT_TYPE), key=lambda g: g.Name or "")


def data_of(group) -> dict:
    ps = ifcopenshell.util.element.get_pset(group, PSET) or {}
    try:
        ps["Profil"] = json.loads(ps.get("Profil") or "[]")
    except ValueError:
        ps["Profil"] = []
    return ps


def openings_of(group) -> list:
    return [e for rel in group.IsGroupedBy for e in rel.RelatedObjects if e.is_a("IfcOpeningElement")]


def _storey(ifc_file, guid):
    return next((s for s in ifc_file.by_type("IfcBuildingStorey") if s.GlobalId == guid), None)


def _shaft(ifc_file, gid):
    """The shaft with this id, or None when it is gone (undo, removed, another file loaded)."""
    # fork review 12-22: panel buttons carry ids that can be stale
    try:
        group = ifc_file.by_id(gid)
    except RuntimeError:
        return None
    return group if group.is_a("IfcGroup") and group.ObjectType == OBJECT_TYPE else None


GONE = "That shaft no longer exists."


def _storeys_gone(ifc_file, group) -> bool:
    data = data_of(group)
    return _storey(ifc_file, data.get("Fran")) is None or _storey(ifc_file, data.get("Till")) is None


def _storey_items(self, context):
    items = [(s.GlobalId, s.Name or s.GlobalId, "") for s in storeys(tool.Ifc.get())] if tool.Ifc.get() else []
    _storey_items.cache = items or [("NONE", "No storeys", "")]
    return _storey_items.cache


def rectangle(cx, cy, w, d, angle_deg) -> shapely.Polygon:
    a = math.radians(angle_deg)
    ux, uy = math.cos(a), math.sin(a)
    vx, vy = -uy, ux
    pts = [
        (cx + sx * w / 2 * ux + sy * d / 2 * vx, cy + sx * w / 2 * uy + sy * d / 2 * vy)
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))
    ]
    return shapely.Polygon(pts)


def _slab_hits(ifc_file, profile_b: shapely.Polygon, z_from: float, z_to: float) -> list:
    """Slabs to cut: (element, obj, z_bottom, z_top) in Blender world metres."""
    from bonsai.bim.module.dim_chain.logic import footprint_all
    from bonsai.bim.module.room_finish.operator import _world_mesh

    x0, y0, x1, y1 = profile_b.bounds
    out = []
    for slab in ifc_file.by_type("IfcSlab"):
        obj = tool.Ifc.get_object(slab)
        if obj is None or obj.type != "MESH":
            continue
        zb, zt = _z_range(obj)
        if not (z_from + SLACK < zt <= z_to + 0.5):
            continue
        m = np.array(obj.matrix_world)
        bb = np.array([tuple(c) for c in obj.bound_box]) @ m[:3, :3].T + m[:3, 3]
        if bb[:, 0].max() < x0 or bb[:, 0].min() > x1 or bb[:, 1].max() < y0 or bb[:, 1].min() > y1:
            continue
        shape = _world_mesh(obj)
        fp = footprint_all(shape) if shape is not None else None
        if fp is None or not fp.buffer(0).intersection(profile_b).area > 1e-4:
            continue
        out.append((slab, obj, zb, zt))
    return out


def regenerate(ifc_file, group) -> int:
    """Remove the shaft's openings and cut every slab it crosses again. Returns the number of openings."""
    hosts = set()
    for opening in openings_of(group):
        for rel in opening.VoidsElements:
            host_obj = tool.Ifc.get_object(rel.RelatingBuildingElement)
            if host_obj is not None:
                hosts.add(host_obj)
        ifcopenshell.api.feature.remove_feature(ifc_file, feature=opening)
    data = data_of(group)
    bottom, top = _storey(ifc_file, data.get("Fran")), _storey(ifc_file, data.get("Till"))
    made = 0
    if data["Profil"] and bottom is not None and top is not None:
        off = _offsets()
        profile_b = to_blender([shapely.Polygon(data["Profil"])], off)[0]
        z_from = tool.Ifc.get_object(bottom).matrix_world.translation.z
        z_to = tool.Ifc.get_object(top).matrix_world.translation.z
        if z_to < z_from:
            z_from, z_to = z_to, z_from
        unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        context = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
        builder = ifcopenshell.util.shape_builder.ShapeBuilder(ifc_file)
        from bonsai.bim.module.provision.operator import _to_project

        c = profile_b.centroid
        local = [((x - c.x) / unit, (y - c.y) / unit) for x, y in list(profile_b.exterior.coords)[:-1]]
        for slab, obj, zb, zt in _slab_hits(ifc_file, profile_b, z_from, z_to):
            opening = ifcopenshell.api.root.create_entity(
                ifc_file, ifc_class="IfcOpeningElement", predefined_type="OPENING", name=group.Name
            )
            m = np.eye(4)
            m[:3, 3] = (c.x, c.y, zb - SLACK)
            m = _to_project(m)
            m[:3, 3] /= unit
            ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=opening, matrix=m, is_si=False)
            curve = builder.polyline(local, closed=True)
            solid = builder.extrude(builder.profile(curve), magnitude=(zt - zb + 2 * SLACK) / unit)
            rep = builder.get_representation(context, [solid])
            ifcopenshell.api.geometry.assign_representation(ifc_file, product=opening, representation=rep)
            ifcopenshell.api.feature.add_feature(ifc_file, feature=opening, element=slab)
            ifcopenshell.api.group.assign_group(ifc_file, products=[opening], group=group)
            hosts.add(obj)
            made += 1
    if hosts:
        tool.Model.reload_body_representation(hosts)
    return made


def _new_name(ifc_file) -> str:
    names = {g.Name for g in shafts(ifc_file)}
    n = 1
    while f"SCHAKT {n}" in names:
        n += 1
    return f"SCHAKT {n}"


def _profile_from_selection(context):
    """The active mesh's plan outline (an IfcSpace called SCHAKT, a drawn rectangle ...), or None."""
    from bonsai.bim.module.dim_chain.logic import footprint_all
    from bonsai.bim.module.room_finish.operator import _world_mesh

    obj = context.active_object
    if obj is None or obj.type != "MESH" or not obj.select_get():
        return None
    element = tool.Ifc.get_entity(obj)
    if element is not None and not element.is_a("IfcSpace"):
        return None
    shape = _world_mesh(obj)
    fp = footprint_all(shape) if shape is not None else None
    if fp is None or fp.is_empty:
        return None
    if fp.geom_type == "MultiPolygon":
        fp = max(fp.geoms, key=lambda p: p.area)
    return shapely.Polygon(fp.exterior).simplify(0.002)


class AddShaft(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_shaft_add"
    bl_label = "New Shaft"
    bl_description = (
        "A shaft from one storey to another: an opening in every slab it crosses, kept together and updated as one. "
        "Its outline is the selected room or mesh (seen from above), else a rectangle at the 3D cursor"
    )
    bl_options = {"REGISTER", "UNDO"}
    width_mm: bpy.props.FloatProperty(name="Width (mm)", default=600.0, min=50.0)
    depth_mm: bpy.props.FloatProperty(name="Depth (mm)", default=600.0, min=50.0)
    angle: bpy.props.FloatProperty(name="Rotation (°)", default=0.0)
    bottom: bpy.props.EnumProperty(name="From Storey", items=_storey_items)
    top: bpy.props.EnumProperty(name="To Storey", items=_storey_items)
    use_selection: bpy.props.BoolProperty(name="Use Selected Shape", default=True)

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Ifc.get().by_type("IfcBuildingStorey"):
            cls.poll_message_set("No IFC project with storeys.")
            return False
        return True

    def invoke(self, context, event):
        all_storeys = storeys(tool.Ifc.get())
        if all_storeys:
            self.bottom = all_storeys[0].GlobalId
            self.top = all_storeys[-1].GlobalId
        self.use_selection = _profile_from_selection(context) is not None
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        col = self.layout.column()
        if _profile_from_selection(context) is not None:
            col.prop(self, "use_selection")
        if not (self.use_selection and _profile_from_selection(context) is not None):
            col.prop(self, "width_mm")
            col.prop(self, "depth_mm")
            col.prop(self, "angle")
        col.prop(self, "bottom")
        col.prop(self, "top")

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        profile = _profile_from_selection(context) if self.use_selection else None
        if profile is None:
            cur = context.scene.cursor.location
            profile = rectangle(cur.x, cur.y, self.width_mm / 1000, self.depth_mm / 1000, self.angle)
        if self.bottom == self.top:
            self.report({"ERROR"}, "Choose two different storeys.")
            return {"CANCELLED"}
        group = ifcopenshell.api.group.add_group(ifc_file, name=_new_name(ifc_file))
        group.ObjectType = OBJECT_TYPE
        _save(ifc_file, group, profile, self.bottom, self.top)
        n = regenerate(ifc_file, group)
        self.report({"INFO"} if n else {"WARNING"}, f"{group.Name}: {n} slab(s) cut.")


def _save(ifc_file, group, profile_b, bottom, top) -> None:
    profile = to_project([profile_b], _offsets())[0]
    pts = [[round(x, 4), round(y, 4)] for x, y in list(profile.exterior.coords)[:-1]]
    pset = ifcopenshell.util.element.get_pset(group, PSET)
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=group, name=PSET)
    ifcopenshell.api.pset.edit_pset(
        ifc_file, pset=pset, properties={"Profil": ifc_file.createIfcText(json.dumps(pts)), "Fran": bottom, "Till": top}
    )


class UpdateShafts(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_shaft_update"
    bl_label = "Update Shafts"
    bl_description = "Cut the shaft again through every slab it now crosses (all shafts when none is given)"
    bl_options = {"REGISTER", "UNDO"}
    group: bpy.props.IntProperty(default=0)

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        groups = [_shaft(ifc_file, self.group)] if self.group else shafts(ifc_file)
        if None in groups:
            self.report({"ERROR"}, GONE)
            return
        # fork review 12-22: a shaft whose storey was deleted keeps its openings instead of losing them all
        stale = [g for g in groups if _storeys_gone(ifc_file, g)]
        for g in stale:
            self.report({"WARNING"}, f"{g.Name}: that storey no longer exists; its openings were left as they are.")
        groups = [g for g in groups if g not in stale]
        n = sum(regenerate(ifc_file, g) for g in groups)
        self.report({"INFO"}, f"{len(groups)} shaft(s), {n} opening(s).")


class MoveShaft(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_shaft_move"
    bl_label = "Move Shaft Here"
    bl_description = "Move the shaft's centre to the 3D cursor (same size and turn) and cut again"
    bl_options = {"REGISTER", "UNDO"}
    group: bpy.props.IntProperty()

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        group = _shaft(ifc_file, self.group)
        if group is None:
            self.report({"ERROR"}, GONE)
            return
        data = data_of(group)
        if not data["Profil"]:
            self.report({"ERROR"}, f"{group.Name} has no outline to move.")
            return
        if _storeys_gone(ifc_file, group):
            self.report({"ERROR"}, f"{group.Name}: that storey no longer exists.")
            return
        profile = to_blender([shapely.Polygon(data["Profil"])], _offsets())[0]
        cur = context.scene.cursor.location
        c = profile.centroid
        profile = shapely.affinity.translate(profile, cur.x - c.x, cur.y - c.y)
        _save(ifc_file, group, profile, data.get("Fran"), data.get("Till"))
        regenerate(ifc_file, group)


class RemoveShaft(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_shaft_remove"
    bl_label = "Remove Shaft"
    bl_description = "Remove the shaft and fill its openings in the slabs again"
    bl_options = {"REGISTER", "UNDO"}
    group: bpy.props.IntProperty()

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        group = _shaft(ifc_file, self.group)
        if group is None:
            self.report({"ERROR"}, GONE)
            return
        group_pset = ifcopenshell.util.element.get_pset(group, PSET)
        hosts = set()
        for opening in openings_of(group):
            for rel in opening.VoidsElements:
                if (o := tool.Ifc.get_object(rel.RelatingBuildingElement)) is not None:
                    hosts.add(o)
            ifcopenshell.api.feature.remove_feature(ifc_file, feature=opening)
        if group_pset:
            ifcopenshell.api.pset.remove_pset(ifc_file, product=group, pset=ifc_file.by_id(group_pset["id"]))
        ifcopenshell.api.group.remove_group(ifc_file, group=group)
        if hosts:
            tool.Model.reload_body_representation(hosts)
