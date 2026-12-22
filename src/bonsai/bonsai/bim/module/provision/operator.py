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
import os

import bpy
import ifcopenshell
import ifcopenshell.api.aggregate
import ifcopenshell.api.context
import ifcopenshell.api.geometry
import ifcopenshell.api.georeference
import ifcopenshell.api.project
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.unit
import ifcopenshell.util.element
import ifcopenshell.util.geolocation
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.provision import logic

MEP_CLASSES = ("IfcPipeSegment", "IfcDuctSegment", "IfcCableCarrierSegment", "IfcFlowSegment")
INSULATION_CLASSES = ("IfcCovering",)
# fork review 12-22: a link's elements carry their exact class name (from its cache), so every subtype is listed.
HOST_CLASSES = (
    "IfcWall",
    "IfcWallStandardCase",
    "IfcWallElementedCase",
    "IfcSlab",
    "IfcSlabStandardCase",
    "IfcSlabElementedCase",
    "IfcRoof",
    "IfcCurtainWall",
)
TOP_CLASSES = ("IfcSlab", "IfcSlabStandardCase", "IfcSlabElementedCase", "IfcRoof")  # belong to the storey of their top
PSET = "AS_Håltagning"


def _links():
    from bonsai.bim.module.clash.blenderclash import link_ifc_path

    props = tool.Project.get_project_props()
    return [(i, link, link_ifc_path(link)) for i, link in enumerate(props.links) if link.is_loaded]


# fork review 12-22: Blender keeps only pointers to a dynamic enum's strings: the lists live on the functions.
def _link_items(self, context):
    items = [(str(i), os.path.basename(path), path) for i, link, path in _links() if path]
    _link_items.cache = items or [("-1", "(no linked model)", "")]
    return _link_items.cache


def _host_items(self, context):
    _host_items.cache = [("ACTIVE", "Active Model", "Walls, slabs and roofs of the open project")] + [
        (str(i), os.path.basename(path), path) for i, link, path in _links() if path
    ]
    return _host_items.cache


def output_path() -> str:
    path = tool.Ifc.get_path()
    stem = os.path.splitext(os.path.basename(path))[0]
    return os.path.join(os.path.dirname(path), f"{stem}_Håltagning.ifc")


class _Host:
    __slots__ = ("key", "name", "tris", "lo", "hi", "storey")

    def __init__(self, key, name, tris, storey):
        self.key, self.name, self.tris, self.storey = key, name, tris, storey
        flat = tris.reshape(-1, 3)
        self.lo, self.hi = flat.min(0), flat.max(0)

    def inside(self, p) -> bool:
        hits = logic.segment_hits(np.asarray(p, float), np.array([0.5773, 0.5774, 0.5774]), 1e4, self.tris)
        return len(hits) % 2 == 1


def _object_tris(obj) -> np.ndarray | None:
    mesh = obj.data
    if obj.type != "MESH" or mesh is None or not len(mesh.polygons):
        return None
    n = len(mesh.vertices)
    co = np.empty(n * 3)
    mesh.vertices.foreach_get("co", co)
    m = np.array(obj.matrix_world)
    co = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
    mesh.calc_loop_triangles()
    tri = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
    mesh.loop_triangles.foreach_get("vertices", tri)
    return co[tri.reshape(-1, 3)]


def _elements_of_link(path: str):
    from bonsai.bim.module.clash.blenderclash import BlenderClasher

    return BlenderClasher()._collect_elements({"file": path})


class CreateProvisions(bpy.types.Operator):
    bl_idname = "bim.fork_provisions_create"
    bl_label = "Make Provisions for Voids"
    bl_description = (
        "Make provisions for voids where pipes, ducts and cable trays of an MEP model pass through walls, slabs and "
        "roofs: sized boxes (section + clearance), numbered HT-<storey>-NNN, written to <project>_Håltagning.ifc "
        "and linked. Running again keeps the numbers"
    )
    bl_options = {"REGISTER"}

    mep: bpy.props.EnumProperty(name="MEP Model", items=_link_items)
    hosts: bpy.props.EnumProperty(name="Walls/Slabs From", items=_host_items)
    clearance_mm: bpy.props.FloatProperty(name="Clearance per Side (mm)", default=25.0, min=0.0, max=500.0)
    insulation: bpy.props.BoolProperty(
        name="Include Insulation", default=True, description="Insulation (IfcCovering) in the MEP model widens the hole"
    )

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the IFC project first (the provisions file is written next to it).")
            return False
        if not _links():
            cls.poll_message_set("Link the MEP model first.")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=380)

    def execute(self, context):
        links = {str(i): path for i, link, path in _links()}
        mep_path = links.get(self.mep)
        if not mep_path:
            self.report({"ERROR"}, "Choose a loaded MEP model.")
            return {"CANCELLED"}
        ifc_file = tool.Ifc.get()
        storeys = sorted(ifc_file.by_type("IfcBuildingStorey"), key=lambda s: s.Elevation or 0.0)
        hosts = self._hosts(ifc_file, storeys, links)
        classes = MEP_CLASSES + (INSULATION_CLASSES if self.insulation else ())
        meps = [e for e in _elements_of_link(mep_path) if e.ifc_class in classes]
        self._too_short = []
        provisions = self._find(meps, hosts, self.clearance_mm / 1000.0)
        provisions = logic.merge(provisions)
        from bonsai.bim.module.rooms import rooms_core

        codes = {s.id(): rooms_core.storey_code(ifc_file, s, storeys) for s in storeys}
        path = output_path()
        existing = read_numbers(path)
        numbered = logic.number(provisions, existing, codes)
        try:
            write_file(path, ifc_file, numbered, storeys, {h.key: h.name for h in hosts}, mep_path)
        except OSError:
            # fork review 12-22: the old file is open in another program (Windows locks it); nothing was replaced.
            self.report({"WARNING"}, f"{os.path.basename(path)} is open in another program; close it and run again.")
            return {"CANCELLED"}
        kept = sum(1 for p, n in numbered if n in existing.values())
        self._link(path)
        self.report(
            {"INFO"},
            f"{len(numbered)} provisions ({kept} kept, {len(numbered) - kept} new, "
            f"{len(set(existing.values()) - {n for _, n in numbered})} gone) in {os.path.basename(path)}.",
        )
        if self._too_short:
            # fork review 12-22: a short box-shaped segment's axis cannot be told; say so instead of guessing.
            print("Provisions: segments too short to measure:", ", ".join(self._too_short))
            self.report(
                {"WARNING"},
                f"{len(self._too_short)} segments near a wall or slab are too short to measure (their direction "
                "cannot be told from their shape): check them by hand. GlobalIds in the system console.",
            )
        return {"FINISHED"}

    def _hosts(self, ifc_file, storeys, links) -> list:
        out = []
        if self.hosts == "ACTIVE":
            from bonsai.bim.module.rooms import rooms_core

            for cls in ("IfcWall", "IfcSlab", "IfcRoof", "IfcCurtainWall"):
                for e in ifc_file.by_type(cls):
                    obj = tool.Ifc.get_object(e)
                    tris = _object_tris(obj) if obj is not None else None
                    if tris is not None and len(tris):
                        s = rooms_core.get_storey(e)
                        out.append(_Host(e.GlobalId, e.Name or e.is_a(), tris, s.id() if s else None))
        else:
            for eg in _elements_of_link(links.get(self.hosts, "")):
                if eg.ifc_class in HOST_CLASSES:
                    tris = eg.tris64()
                    # fork review 12-22: a slab or roof belongs to the storey at its top (its floor level), not
                    # the one below its underside; a wall to the storey it stands on. _storey_at allows 0.05 m, so
                    # a structural slab top up to 50 mm under the storey's (finished floor) level still counts.
                    if eg.ifc_class in TOP_CLASSES:
                        z = float(tris[:, :, 2].max())
                    else:
                        z = float(tris[:, :, 2].min())
                    out.append(_Host(eg.guid, eg.ifc_name, tris, _storey_at(storeys, z)))
        return out

    def _find(self, meps, hosts, clearance) -> list:
        out = []
        if not hosts:
            return out
        host_lo = np.array([h.lo for h in hosts])
        host_hi = np.array([h.hi for h in hosts])
        for eg in meps:
            verts = np.asarray(eg._ws_verts, dtype=float)
            lo, hi = verts.min(0) - 0.01, verts.max(0) + 0.01
            near = np.nonzero(np.all(lo <= host_hi, axis=1) & np.all(hi >= host_lo, axis=1))[0]
            if not len(near):
                continue  # most segments: no wall or slab anywhere near, no fitting needed
            section = logic.fit_section(verts)
            if section is None:
                continue
            if section is logic.TOO_SHORT:
                self._too_short.append(eg.guid)
                continue
            for i in near:
                h = hosts[i]
                c = logic.crossing(section, h.tris, h.inside)
                if c is None or c[1] - c[0] < 0.005:
                    continue
                out.append(logic.Provision(section, c[0], c[1], clearance, [eg.guid], h.key, h.storey))
        return out

    def _link(self, path: str) -> None:
        for i, link, p in _links():
            if p and os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(path)):
                bpy.ops.bim.reload_link(link_index=i)
                return
        props = tool.Project.get_project_props()
        for i, link in enumerate(props.links):  # linked earlier but unloaded
            # fork review 12-22: a link's path is relative to the IFC file (Bonsai's rule), not to the .blend.
            try:
                p = tool.Ifc.resolve_uri(link.filepath or link.name)
            except Exception:
                continue
            if p and os.path.normcase(os.path.abspath(p)) == os.path.normcase(os.path.abspath(path)):
                bpy.ops.bim.load_link(link_index=i)
                return
        bpy.ops.bim.link_ifc(filepath=path, directory=os.path.dirname(path), use_relative_path=False)


def _storey_at(storeys, z_world: float):
    """The highest storey of the open project at or below this height (Blender metres)."""
    best = None
    for s in storeys:
        obj = tool.Ifc.get_object(s)
        z = obj.matrix_world.translation.z if obj is not None else None
        if z is not None and z <= z_world + 0.05:
            best = s.id()
    return best or (storeys[0].id() if storeys else None)


def read_numbers(path: str) -> dict:
    """key -> number from an earlier run's file."""
    if not os.path.exists(path):
        return {}
    try:
        f = ifcopenshell.open(path)
    except Exception:
        return {}
    out = {}
    for e in f.by_type("IfcBuildingElementProxy"):
        ps = ifcopenshell.util.element.get_pset(e, PSET) or {}
        if ps.get("Nyckel") and ps.get("Nummer"):
            out[ps["Nyckel"]] = ps["Nummer"]
    return out


def _to_project(matrix_m: np.ndarray) -> np.ndarray:
    """Blender world (metres) -> the open project's coordinates (metres), undoing Bonsai's false origin."""
    props = tool.Georeference.get_georeference_props()
    if not props.has_blender_offset:
        return matrix_m
    unit_scale = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    return np.array(
        ifcopenshell.util.geolocation.local2global(
            matrix_m,
            float(props.blender_offset_x) * unit_scale,
            float(props.blender_offset_y) * unit_scale,
            float(props.blender_offset_z) * unit_scale,
            float(props.blender_x_axis_abscissa),
            float(props.blender_x_axis_ordinate),
        )
    )


def _copy_georeference(src: ifcopenshell.file, dst: ifcopenshell.file) -> None:
    """The open project's map conversion and CRS, with the same meaning in the new file.

    fork review 12-22: the CRS's MapUnit was dropped (an entity), so a mm project with MapUnit METRE got eastings in
    metres read as mm. The map unit is recreated (an SI unit with its prefix; any other unit, such as feet, becomes
    metres with the coordinates converted), and Scale follows if the new file's length unit differs from the old."""
    conversions = src.by_type("IfcMapConversion") if src.schema != "IFC2X3" else []
    if not conversions:
        return
    mc = conversions[0]
    crs = mc.TargetCRS
    ifcopenshell.api.georeference.add_georeferencing(dst)
    keep = lambda info: {
        k: v for k, v in info.items() if k not in ("id", "type") and not isinstance(v, ifcopenshell.entity_instance)
    }
    projected = keep(crs.get_info()) if crs else {}
    operation = keep(mc.get_info())
    src_unit = ifcopenshell.util.unit.calculate_unit_scale(src)  # metres per project length unit
    dst_unit = ifcopenshell.util.unit.calculate_unit_scale(dst)
    map_unit = getattr(crs, "MapUnit", None) if crs else None
    old_map = ifcopenshell.util.unit.get_unit_scale(map_unit) if map_unit is not None else src_unit
    new_unit = None
    if map_unit is not None and map_unit.is_a("IfcSIUnit"):
        new_map = old_map
        new_unit = ifcopenshell.api.unit.add_si_unit(dst, unit_type="LENGTHUNIT", prefix=map_unit.Prefix)
    elif map_unit is not None:  # a conversion-based unit (feet ...): the new file says metres
        new_map = 1.0
        new_unit = ifcopenshell.api.unit.add_si_unit(dst, unit_type="LENGTHUNIT")
    else:
        new_map = dst_unit  # no MapUnit: map coordinates are in the file's own length unit
    factor = old_map / new_map  # old map units -> new map units
    for k in ("Eastings", "Northings", "OrthogonalHeight"):
        if operation.get(k) is not None:
            operation[k] = operation[k] * factor
    # Scale takes project lengths to map lengths: keep the true scale when either unit changed.
    rescale = old_map * dst_unit / (src_unit * new_map)
    if abs(rescale - 1.0) > 1e-12:
        operation["Scale"] = (operation.get("Scale") or 1.0) * rescale
    ifcopenshell.api.georeference.edit_georeferencing(dst, projected_crs=projected, coordinate_operation=operation)
    if new_unit is not None:
        dst.by_type("IfcProjectedCRS")[0].MapUnit = new_unit


def write_file(path, ifc_file, numbered, storeys, host_names, mep_path) -> None:
    src_unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    f = ifcopenshell.api.project.create_file(version="IFC4")
    project = ifcopenshell.api.root.create_entity(
        f, ifc_class="IfcProject", name=f"{_project_name(ifc_file)} Håltagning"
    )
    is_mm = abs(src_unit - 0.001) < 1e-9
    length = ifcopenshell.api.unit.add_si_unit(f, unit_type="LENGTHUNIT", prefix="MILLI" if is_mm else None)
    # fork review 12-22: lengths are written in the new file's unit (mm or m), not the open project's (feet ...).
    unit = 0.001 if is_mm else 1.0
    ifcopenshell.api.unit.assign_unit(f, units=[length])
    model = ifcopenshell.api.context.add_context(f, context_type="Model")
    body = ifcopenshell.api.context.add_context(
        f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=model
    )
    _copy_georeference(ifc_file, f)
    site = ifcopenshell.api.root.create_entity(f, ifc_class="IfcSite", name="Site")
    building = ifcopenshell.api.root.create_entity(f, ifc_class="IfcBuilding", name="Building")
    ifcopenshell.api.aggregate.assign_object(f, products=[site], relating_object=project)
    ifcopenshell.api.aggregate.assign_object(f, products=[building], relating_object=site)
    out_storeys = {}
    for s in storeys:
        if any(p.storey == s.id() for p, _ in numbered):
            o = ifcopenshell.api.root.create_entity(f, ifc_class="IfcBuildingStorey", name=s.Name)
            o.Elevation = s.Elevation
            ifcopenshell.api.aggregate.assign_object(f, products=[o], relating_object=building)
            out_storeys[s.id()] = o
    for p, num in sorted(numbered, key=lambda x: x[1]):
        e = ifcopenshell.api.root.create_entity(
            f, ifc_class="IfcBuildingElementProxy", predefined_type="PROVISIONFORVOID", name=num
        )
        e.ObjectType = None
        m = np.eye(4)
        m[:3, 0], m[:3, 1], m[:3, 2] = p.u, p.v, p.axis
        m[:3, 3] = p.centre - p.axis * p.depth / 2
        m = _to_project(m)
        m[:3, 3] /= unit
        ifcopenshell.api.geometry.edit_object_placement(f, product=e, matrix=m, is_si=False)
        if p.shape == "ROUND":
            profile = f.createIfcCircleProfileDef("AREA", None, None, p.width / 2 / unit)
        else:
            profile = f.createIfcRectangleProfileDef("AREA", None, None, p.width / unit, p.height / unit)
        solid = f.createIfcExtrudedAreaSolid(
            profile,
            f.createIfcAxis2Placement3D(f.createIfcCartesianPoint((0.0, 0.0, 0.0))),
            f.createIfcDirection((0.0, 0.0, 1.0)),
            p.depth / unit,
        )
        rep = f.createIfcShapeRepresentation(body, "Body", "SweptSolid", [solid])
        ifcopenshell.api.geometry.assign_representation(f, product=e, representation=rep)
        if p.storey in out_storeys:
            ifcopenshell.api.spatial.assign_container(f, products=[e], relating_structure=out_storeys[p.storey])
        else:
            ifcopenshell.api.spatial.assign_container(f, products=[e], relating_structure=building)
        ps = ifcopenshell.api.pset.add_pset(f, product=e, name="Pset_ProvisionForVoid")
        props = {"Shape": "Round" if p.shape == "ROUND" else "Rectangle", "Depth": p.depth / unit}
        if p.shape == "ROUND":
            props["Diameter"] = p.width / unit
        else:
            props["Width"], props["Height"] = p.width / unit, p.height / unit
        ifcopenshell.api.pset.edit_pset(f, pset=ps, properties=props)
        ps = ifcopenshell.api.pset.add_pset(f, product=e, name=PSET)
        ifcopenshell.api.pset.edit_pset(
            f,
            pset=ps,
            properties={
                "Nummer": num,
                "Nyckel": p.key(),
                "Installation": ", ".join(sorted(p.keys)),
                "Värd": str(p.host_key),
                "Värdnamn": host_names.get(p.host_key, ""),
                "Installationsmodell": os.path.basename(mep_path),
                "Spel": p.clearance / unit,
            },
        )
    tmp = path + ".tmp"
    f.write(tmp)
    try:
        os.replace(tmp, path)
    except OSError:
        # fork review 12-22: the file is open in another program: leave no .tmp behind; the caller reports it.
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _project_name(ifc_file) -> str:
    projects = ifc_file.by_type("IfcProject")
    return (projects[0].Name if projects and projects[0].Name else "") or "Projekt"
