# This file was generated with the assistance of an AI coding tool.

"""Real battens (or cover strips) on the joints of a surface pattern (fork, 2026-12-24).

One IfcCovering per surface holds them all. They stop at openings and at a sloping roof, because the joints do. Run it
again after the wall or the pattern has changed: the old ones are replaced."""

from __future__ import annotations

import json

import bpy
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.guid
import ifcopenshell.util.element
import ifcopenshell.util.representation
import ifcopenshell.util.shape_builder
import ifcopenshell.util.unit
import numpy as np

import bonsai.core.geometry
import bonsai.core.root
import bonsai.tool as tool
from bonsai.bim.module.surface_pattern import core

PSET = core.BATTEN_PSET


def battens_of(element) -> list:
    return [
        covering
        for rel in getattr(element, "HasCoverings", None) or ()
        for covering in rel.RelatedCoverings
        if ifcopenshell.util.element.get_pset(covering, PSET)
    ]


def settings_of(covering) -> dict | None:
    text = ifcopenshell.util.element.get_pset(covering, PSET, "Data")
    try:
        data = json.loads(text) if text else None
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def lines(face: core.Face, width: float, ends: bool) -> list[tuple[np.ndarray, np.ndarray]]:
    """Where the battens' middles run, in the element's own axes, on the surface. width: metres."""
    import shapely

    out = []
    for level, triangles in face.planes():
        polygons = shapely.polygons(triangles)
        shape = shapely.union_all(polygons[shapely.area(polygons) > 1e-9], grid_size=1e-5)
        if shape.is_empty:
            continue
        flat = [np.asarray(face.joints(shape))]
        if ends:
            uv = face.to_pattern(np.array(shape.envelope.exterior.coords))
            (u0, v0), (u1, v1) = uv.min(axis=0), uv.max(axis=0)
            # and none beside it that would overlap
            near = [v0 + width / 2, v1 - width / 2]
            middle = face.to_pattern(flat[0])[..., 1].mean(axis=1) if len(flat[0]) else np.empty(0)
            keep = np.all([np.abs(middle - v) > width for v in near], axis=0) if len(middle) else slice(0)
            flat[0] = flat[0][keep]
            for v in near:
                line = shapely.LineString(face.from_pattern(np.array(((u0, v), (u1, v)))))
                for part in shapely.get_parts(shapely.intersection(line, shape)):
                    if part.geom_type == "LineString" and part.length > width:
                        flat.append(np.array(part.coords)[[0, -1]][None])
        for a, b in np.concatenate(flat):
            out.append(tuple(p[0] * face.x + p[1] * face.y + level * face.normal for p in (a, b)))
    return out


def remove(element) -> int:
    """Take away the battens of a surface."""
    old = battens_of(element)
    for covering in old:
        obj = tool.Ifc.get_object(covering)
        if isinstance(obj, bpy.types.Object):
            tool.Geometry.delete_ifc_object(obj)
        else:
            ifcopenshell.api.root.remove_product(tool.Ifc.get(), product=covering)
    for rel in getattr(element, "HasCoverings", None) or ():
        if old and not rel.RelatedCoverings:  # an empty one is not valid IFC
            history = rel.OwnerHistory
            tool.Ifc.get().remove(rel)
            if history:
                ifcopenshell.util.element.remove_deep2(tool.Ifc.get(), history)
    return len(old)


def build(element, material_name: str, width: float, depth: float, ends: bool):
    """Battens (mm) on the surfaces of an element that show a material. Returns the covering, or None: no joints."""
    file, host = tool.Ifc.get(), tool.Ifc.get_object(element)
    mesh = host.data
    mesh.calc_loop_triangles()
    co = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", co)
    tris = np.empty(len(mesh.loop_triangles) * 3, np.int32)
    mesh.loop_triangles.foreach_get("vertices", tris)
    runs = [
        (a, b, face.normal)
        for face in core.faces(element, co.reshape(-1, 3), tris.reshape(-1, 3))
        if face.pattern.material == material_name and not face.level and not face.pattern.height
        for a, b in lines(face, width / 1000, ends)
    ]
    remove(element)
    if not runs:
        return None
    context = ifcopenshell.util.representation.get_context(file, "Model", "Body", "MODEL_VIEW")
    scale = 1.0 / ifcopenshell.util.unit.calculate_unit_scale(file)
    mm = scale / 1000
    builder, items = ifcopenshell.util.shape_builder.ShapeBuilder(file), []
    outline = [(0.0, -width / 2 * mm), (depth * mm, -width / 2 * mm), (depth * mm, width / 2 * mm)]
    outline.append((0.0, width / 2 * mm))
    for a, b, normal in runs:
        length = float(np.linalg.norm(b - a))
        along = (b - a) / length
        items.append(
            builder.extrude(
                builder.profile(builder.polyline(outline, closed=True)),
                length * scale,
                position=[float(v) for v in a * scale],
                position_z_axis=[float(v) for v in along],
                position_x_axis=[float(v) for v in normal],
            )
        )
    representation = builder.get_representation(context, items)

    obj = bpy.data.objects.new("Läkt", bpy.data.meshes.new("Läkt"))
    obj.matrix_world = host.matrix_world.copy()
    covering = bonsai.core.root.assign_class(
        tool.Ifc,
        tool.Collector,
        tool.Root,
        obj=obj,
        ifc_class="IfcCovering",
        predefined_type="CLADDING",
        should_add_representation=False,
    )
    container = ifcopenshell.util.element.get_container(element)
    if container is not None:
        tool.Ifc.run("spatial.assign_container", products=[covering], relating_structure=container)
    material = next(m for m in file.by_type("IfcMaterial") if m.Name == material_name)
    ifcopenshell.api.material.assign_material(file, products=[covering], material=material)
    pset = ifcopenshell.api.pset.add_pset(file, product=covering, name=PSET)
    data = {"material": material_name, "width": width, "depth": depth, "ends": ends}
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties={"Data": json.dumps(data, ensure_ascii=False)})
    file.create_entity(
        "IfcRelCoversBldgElements",
        GlobalId=ifcopenshell.guid.new(),
        OwnerHistory=covering.OwnerHistory,
        RelatingBuildingElement=element,
        RelatedCoverings=[covering],
    )
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    ifcopenshell.api.geometry.assign_representation(file, product=covering, representation=representation)
    bonsai.core.geometry.switch_representation(
        tool.Ifc,
        tool.Geometry,
        obj=obj,
        representation=representation,
    )
    tool.Collector.assign(obj)
    return covering
