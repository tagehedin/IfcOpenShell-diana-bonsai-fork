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
"""Underlägg operators. An underlay is one Blender mesh of loose edges in the collection 'Underlays' (older files:
'Underlägg'), outside the
IFC project's collections, so it is never saved into the IFC (it lives in the .blend). It is not selectable, and it
keeps where it came from (file, placement, storey) in its custom properties so 'Reload Underlay' can read the file again.

Placement: PROJECT - the DXF's coordinates are the IFC project's coordinates (same origin, its own units);
MAP - they are map coordinates (easting, northing), turned into project coordinates by the IFC's map conversion;
CURSOR - the DXF's origin goes to the 3D cursor. Bonsai's false origin is undone in every mode."""

import os
import time

import bpy
import ifcopenshell.util.geolocation
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.underlag import logic

COLLECTION = "Underlays"
LEGACY_COLLECTION = "Underlägg"  # name used before 2026-12-22; files saved then keep it
PROP = "fork_underlay"


def underlays() -> list:
    return [o for o in bpy.data.objects if o.get(PROP)]


def _collection():
    coll = bpy.data.collections.get(COLLECTION) or bpy.data.collections.get(LEGACY_COLLECTION)
    if coll is None:
        coll = bpy.data.collections.new(COLLECTION)
    if coll.name not in bpy.context.scene.collection.children:
        bpy.context.scene.collection.children.link(coll)
    return coll


def _storey_items(self, context):
    from bonsai.bim.module.areor.operator import storeys

    items = [(s.GlobalId, s.Name or s.GlobalId, "") for s in storeys(tool.Ifc.get())] if tool.Ifc.get() else []
    _storey_items.cache = items + [("CURSOR_Z", "3D Cursor Height", "")]
    return _storey_items.cache


def _to_blender_xy(xy: np.ndarray, mode: str, origin) -> np.ndarray:
    """(N,2) DXF metres -> Blender world (N,2)."""
    ifc_file = tool.Ifc.get()
    if mode == "CURSOR":
        return xy + np.array(origin[:2])
    unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file) if ifc_file else 1.0
    pts = xy
    if mode == "MAP" and ifc_file is not None:
        params = ifcopenshell.util.geolocation.get_helmert_transformation_parameters(ifc_file)
        if params is not None:
            # map metres -> map units -> project units -> metres; the conversion is affine, so three points fix it
            mu = _map_unit(ifc_file)
            e0, n0 = (float(pts[:, 0].mean()), float(pts[:, 1].mean())) if len(pts) else (0.0, 0.0)
            base = np.array([(e0, n0), (e0 + 1.0, n0), (e0, n0 + 1.0)])
            img = (
                np.array(
                    [ifcopenshell.util.geolocation.auto_enh2xyz(ifc_file, e / mu, n / mu, 0.0)[:2] for e, n in base]
                )
                * unit
            )
            a = np.column_stack((img[1] - img[0], img[2] - img[0]))
            pts = (pts - base[0]) @ a.T + img[0]
    from bonsai.bim.module.areor.operator import _offsets

    off = _offsets()
    if off is None:
        return pts
    # the false origin is a shift and a turn: apply it to all points at once
    m0 = ifcopenshell.util.geolocation.global2local(np.eye(4), *off)
    r, t = m0[:2, :2], m0[:2, 3]
    return pts @ r.T + t


def _map_unit(ifc_file) -> float:
    """Metres per map unit (IfcProjectedCRS.MapUnit, else the project's length unit, as IFC defines it)."""
    if ifc_file.schema == "IFC2X3":
        return 1.0  # unchanged: the IFC2X3 property-set georeference is read as metres
    for crs in ifc_file.by_type("IfcProjectedCRS"):
        if crs.MapUnit is not None:
            return _si(crs.MapUnit)
    # fork review 12-22: no MapUnit means eastings/northings are in the project's length unit (mm in a mm project).
    return ifcopenshell.util.unit.calculate_unit_scale(ifc_file)


def _si(unit) -> float:
    prefix = {"MILLI": 0.001, "CENTI": 0.01, "DECI": 0.1, "KILO": 1000.0}
    if unit.is_a("IfcSIUnit"):
        return prefix.get(unit.Prefix, 1.0) if unit.Prefix else 1.0
    if unit.is_a("IfcConversionBasedUnit"):
        return float(unit.ConversionFactor.ValueComponent.wrappedValue) * _si(unit.ConversionFactor.UnitComponent)
    return 1.0


def build(obj, path: str, mode: str, units: str, z: float, origin, layers: set | None) -> int:
    """(Re)make the underlay mesh from the file. Returns the number of lines."""
    data, _scale = logic.read_dxf(path, units, layers)
    segs = [s for s in data.values() if len(s)]
    seg = np.concatenate(segs) if segs else np.zeros((0, 2, 2))
    flat = _to_blender_xy(seg.reshape(-1, 2), mode, origin) if len(seg) else np.zeros((0, 2))
    verts = np.column_stack((flat, np.full(len(flat), z)))
    mesh = obj.data
    mesh.clear_geometry()
    mesh.vertices.add(len(verts))
    mesh.vertices.foreach_set("co", verts.ravel())
    n = len(verts) // 2
    mesh.edges.add(n)
    mesh.edges.foreach_set("vertices", np.arange(2 * n, dtype=np.int32))
    mesh.update()
    obj[PROP] = 1
    obj["underlay_path"] = path
    obj["underlay_mode"] = mode
    obj["underlay_units"] = units
    obj["underlay_z"] = float(z)
    obj["underlay_origin"] = [float(v) for v in origin]
    obj["underlay_layers"] = ",".join(sorted(layers)) if layers else ""
    obj["underlay_mtime"] = os.path.getmtime(path)
    return n


_STALE_CACHE: dict = {}  # (path, stored mtime) -> (time checked, stale)
STALE_CHECK_SECONDS = 5.0


def is_stale(obj) -> bool:
    """The DXF changed since the underlay was read. fork review 12-22: the panel asks on every redraw and a DXF may
    sit on a slow network share, so the file is looked at at most every few seconds; a reload stores a new mtime,
    which is a new key, so the answer after a reload is fresh."""
    path = obj.get("underlay_path", "")
    stored = float(obj.get("underlay_mtime", 0))
    key = (path, stored)
    now = time.monotonic()
    hit = _STALE_CACHE.get(key)
    if hit is not None and now - hit[0] < STALE_CHECK_SECONDS:
        return hit[1]
    try:
        stale = os.path.getmtime(path) > stored + 1e-3
    except OSError:
        stale = False
    if len(_STALE_CACHE) > 256:
        _STALE_CACHE.clear()
    _STALE_CACHE[key] = (now, stale)
    return stale


class AddUnderlay(bpy.types.Operator):
    bl_idname = "bim.fork_underlay_add"
    bl_label = "Add Underlay (DXF)"
    bl_description = (
        "Show a DXF (a site plan, a consultant's plan) under the model as grey lines. It stays outside the IFC "
        "(saved in the .blend only), can be reloaded when the file changes, and is drawn in CAD2 plans of its storey"
    )
    bl_options = {"REGISTER", "UNDO"}
    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.dxf", options={"HIDDEN"})
    placement: bpy.props.EnumProperty(
        name="Placement",
        items=[
            ("PROJECT", "Project Coordinates", "The DXF uses the IFC project's coordinates"),
            (
                "MAP",
                "Map Coordinates",
                "The DXF uses map coordinates (SWEREF 99 ...): the IFC's map conversion places it",
            ),
            ("CURSOR", "At 3D Cursor", "The DXF's origin at the 3D cursor"),
        ],
        default="PROJECT",
    )
    units: bpy.props.EnumProperty(
        name="Unit",
        items=[("AUTO", "From File", "$INSUNITS, millimetres when unset"), ("MM", "mm", ""), ("M", "m", "")],
        default="AUTO",
    )
    storey: bpy.props.EnumProperty(name="Storey", items=_storey_items)

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.filepath.lower().endswith(".dxf") or not os.path.isfile(self.filepath):
            self.report({"ERROR"}, "Choose a .dxf file (a DWG must be saved as DXF first).")
            return {"CANCELLED"}
        cursor = context.scene.cursor.location
        if self.storey == "CURSOR_Z" or tool.Ifc.get() is None:
            z = cursor.z
        else:
            s = next((s for s in tool.Ifc.get().by_type("IfcBuildingStorey") if s.GlobalId == self.storey), None)
            z = (
                tool.Ifc.get_object(s).matrix_world.translation.z
                if s is not None and tool.Ifc.get_object(s)
                else cursor.z
            )
        name = "Underlay: " + os.path.basename(self.filepath)
        mesh = bpy.data.meshes.new(name)
        obj = bpy.data.objects.new(name, mesh)
        _collection().objects.link(obj)
        try:
            n = build(obj, self.filepath, self.placement, self.units, z, tuple(cursor), None)
        except Exception as e:
            bpy.data.objects.remove(obj)
            bpy.data.meshes.remove(mesh)
            self.report({"ERROR"}, f"Could not read the DXF: {e}")
            return {"CANCELLED"}
        obj.hide_select = True
        obj.color = (0.45, 0.45, 0.45, 1.0)
        obj["underlay_storey"] = self.storey
        self.report({"INFO"}, f"{name}: {n} lines.")
        return {"FINISHED"}


class ReloadUnderlay(bpy.types.Operator):
    bl_idname = "bim.fork_underlay_reload"
    bl_label = "Reload Underlay"
    bl_description = "Read the DXF again (all underlays when none is given)"
    bl_options = {"REGISTER", "UNDO"}
    name: bpy.props.StringProperty()

    def execute(self, context):
        objs = [bpy.data.objects[self.name]] if self.name else underlays()
        done = 0
        for obj in objs:
            path = obj.get("underlay_path", "")
            if not os.path.isfile(path):
                self.report({"WARNING"}, f"{obj.name}: {path} is missing.")
                continue
            layers = {x for x in obj.get("underlay_layers", "").split(",") if x} or None
            build(
                obj,
                path,
                obj["underlay_mode"],
                obj["underlay_units"],
                obj["underlay_z"],
                tuple(obj["underlay_origin"]),
                layers,
            )
            done += 1
        self.report({"INFO"}, f"{done} underlay(s) reloaded.")
        return {"FINISHED"}


class RemoveUnderlay(bpy.types.Operator):
    bl_idname = "bim.fork_underlay_remove"
    bl_label = "Remove Underlay"
    bl_description = "Remove the underlay from the scene (the DXF file is not touched)"
    bl_options = {"REGISTER", "UNDO"}
    name: bpy.props.StringProperty()

    def execute(self, context):
        obj = bpy.data.objects.get(self.name)
        if obj is not None and obj.get(PROP):
            mesh = obj.data
            bpy.data.objects.remove(obj)
            if mesh is not None and not mesh.users:
                bpy.data.meshes.remove(mesh)
        return {"FINISHED"}
