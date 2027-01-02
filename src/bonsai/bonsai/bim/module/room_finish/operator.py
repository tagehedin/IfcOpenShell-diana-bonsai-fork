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

import bmesh
import bpy
import ifcopenshell.api.geometry
import ifcopenshell.api.owner
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.type
import ifcopenshell.guid
import ifcopenshell.util.element
import ifcopenshell.util.representation
import ifcopenshell.util.unit
import numpy as np
import shapely
import shapely.affinity
from ifcopenshell.util.shape_builder import ShapeBuilder
from mathutils import Matrix, Vector
from mathutils.geometry import tessellate_polygon

import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.dim_chain.logic import footprint_all
from bonsai.bim.module.room_finish import logic

AREA_PSET = "AS_Golvyta"
LOWEST = 0.35  # how far below the floor level the slab can lie (m)
KINDS = {"WALLS": "CLADDING", "FLOOR": "FLOORING", "CEILING": "CEILING"}
LABELS = {"CLADDING": "Wall", "FLOORING": "Floor", "CEILING": "Ceiling"}


def _spaces(context) -> list:
    return [e for o in context.selected_objects if (e := tool.Ifc.get_entity(o)) is not None and e.is_a("IfcSpace")]


def _world_mesh(obj):
    """World triangles of an object. Its own mesh when it has no modifiers (Bonsai's case): asking for the evaluated
    mesh would re-evaluate the whole scene after every covering this tool adds (minutes on a large model)."""
    if obj.type != "MESH" or obj.data is None:
        return None
    ev = None
    if obj.modifiers:
        ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = ev.to_mesh()
    else:
        mesh = obj.data
    try:
        n = len(mesh.vertices)
        co = np.empty(n * 3)
        mesh.vertices.foreach_get("co", co)
        co = co.reshape(-1, 3)
        m = np.array(obj.matrix_world)
        verts = co @ m[:3, :3].T + m[:3, 3] if n else np.zeros((0, 3))
        mesh.calc_loop_triangles()
        tri = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tri)
        faces = tri.reshape(-1, 3)
    finally:
        if ev is not None:
            ev.to_mesh_clear()
    if not len(verts) or not len(faces):
        return None
    return {"verts": verts, "faces": faces, "bottom_z": float(verts[:, 2].min()), "top_z": float(verts[:, 2].max())}


def coverings_of(space, predefined: str) -> list:
    out = []
    for rel in getattr(space, "HasCoverings", None) or []:
        out += [c for c in rel.RelatedCoverings if ifcopenshell.util.element.get_predefined_type(c) == predefined]
    return out


def is_area(covering) -> bool:
    """A floor area drawn by hand (a shower's tiles), not the finish of the whole room."""
    return bool(ifcopenshell.util.element.get_pset(covering, AREA_PSET, "Delyta"))


def plan_shape(covering):
    obj = tool.Ifc.get_object(covering)
    shape = _world_mesh(obj) if obj else None
    return footprint_all(shape) if shape else None


def polygons(shape, smallest: float = 0.01) -> list:
    """The polygons of a shape without slivers (m²)."""
    return [p for p in getattr(shape, "geoms", [shape]) if p.geom_type == "Polygon" and p.area > smallest]


def finish_base(context, shape, z: float, t: float) -> float:
    """Where a floor finish of thickness t begins. z is the room's floor: that is the slab's upper side in a project
    drawn from the structure, and the finished floor where the slab, often in a linked file, lies a bit lower. Then the
    finish goes down from it. No slab to be seen: as the other floor finishes of the storey lie."""
    from bonsai.bim.module.cabinets import operator as cabinets

    place = shape.representative_point()
    top, down = Vector((place.x, place.y, z + 0.5)), Vector((0.0, 0.0, -1.0))
    reach = 0.5 + LOWEST
    slabs = cabinets._surfaces(context, ("IfcSlab", "IfcRoof"), *cabinets._around([top, top + down * reach], 0.0))
    found = cabinets._cast(slabs, top, down, reach)
    if found and found[1].z > 0.99:
        return round(max(z - t, min(found[0].z, z)), 6)
    for covering in tool.Ifc.get().by_type("IfcCovering"):
        if ifcopenshell.util.element.get_predefined_type(covering) != "FLOORING":
            continue
        obj = tool.Ifc.get_object(covering)
        mesh = _world_mesh(obj) if obj else None
        if mesh and abs(mesh["top_z"] - z) < 1e-4:
            return round(z - t, 6)
        if mesh and abs(mesh["bottom_z"] - z) < 1e-4:
            break
    return z


def _prism(name: str, polygon, z0: float, z1: float) -> bpy.types.Object:
    rings = [list(polygon.exterior.coords)[:-1]] + [list(r.coords)[:-1] for r in polygon.interiors]
    flat = [Vector((x, y, 0.0)) for ring in rings for x, y in ring]
    tris = tessellate_polygon([[Vector((x, y, 0.0)) for x, y in ring] for ring in rings])
    bm = bmesh.new()
    bottom = [bm.verts.new((v.x, v.y, z0)) for v in flat]
    top = [bm.verts.new((v.x, v.y, z1)) for v in flat]
    for a, b, c in tris:
        for vs in ((bottom[c], bottom[b], bottom[a]), (top[a], top[b], top[c])):
            try:
                bm.faces.new(vs)
            except ValueError:
                pass
    start = 0
    for ring in rings:
        n = len(ring)
        for i in range(n):
            j = (i + 1) % n
            try:
                bm.faces.new((bottom[start + i], bottom[start + j], top[start + j], top[start + i]))
            except ValueError:
                pass
        start += n
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    return bpy.data.objects.new(name, mesh)


def _rel(ifc_file, cls: str, attr: str, relating, covering) -> None:
    """Add the covering to the element's/space's covering relationship (an existing one is reused, also an empty
    one left by another program)."""
    for rel in ifc_file.by_type(cls):
        if getattr(rel, attr) == relating:
            rel.RelatedCoverings = list(rel.RelatedCoverings or []) + [covering]
            return
    ifc_file.create_entity(
        cls,
        GlobalId=ifcopenshell.guid.new(),
        OwnerHistory=ifcopenshell.api.owner.create_owner_history(ifc_file),  # mandatory in IFC2X3
        **{attr: relating, "RelatedCoverings": [covering]},
    )


def _drop_empty_rels(ifc_file) -> None:
    for cls in ("IfcRelCoversBldgElements", "IfcRelCoversSpaces"):
        for rel in list(ifc_file.by_type(cls)):
            if not rel.RelatedCoverings:
                ifc_file.remove(rel)


def finish_types(ifc_file, predefined: str | None = None) -> list:
    return sorted(
        (t for t in ifc_file.by_type("IfcCoveringType") if predefined is None or t.PredefinedType == predefined),
        key=lambda t: t.Name or "",
    )


def thickness_of(covering_type) -> float:
    """mm: as thick as the finishes of this type are made; 0 when there are none yet."""
    unit = ifcopenshell.util.unit.calculate_unit_scale(covering_type.file)
    for covering in reversed(ifcopenshell.util.element.get_types(covering_type)):
        body = ifcopenshell.util.representation.get_representation(covering, "Model", "Body", "MODEL_VIEW")
        solids = [i for i in body.Items if i.is_a("IfcExtrudedAreaSolid")] if body else []
        if solids and covering_type.PredefinedType != "CLADDING":  # a wall's are drawn upwards
            return round(solids[0].Depth * unit * 1000, 3)
    return 0.0


def usual_thickness() -> float:
    """mm: as the floor that was laid last; 0 when there is none yet."""
    kind = ifcopenshell.util.element.get_predefined_type
    floors = [c for c in tool.Ifc.get().by_type("IfcCovering") if kind(c) == "FLOORING"]
    last = max(floors, key=lambda c: c.id(), default=None)
    covering_type = ifcopenshell.util.element.get_type(last) if last is not None else None
    return thickness_of(covering_type) if covering_type is not None else 0.0


def take_thickness(self, context) -> None:
    """The chosen finish is laid as thick as it is elsewhere."""
    if self.finish.isdigit() and (thick := thickness_of(tool.Ifc.get().by_id(int(self.finish)))):
        self.thickness_mm = thick


def _type_items(self, context):
    ifc_file = tool.Ifc.get()
    items = [("NEW", "New Finish Type ...", "Create a covering type with the name below")]
    if ifc_file is not None:
        items += [
            (str(t.id()), f"{t.Name} ({LABELS.get(t.PredefinedType, t.PredefinedType)})", "")
            for t in finish_types(ifc_file)
        ]
    _type_items.cache = items  # fork review 12-22: Blender keeps only pointers to a dynamic enum's strings
    return items


class FinishBuilder:
    """Makes the coverings of a room. The operator has the properties finish and new_name."""

    def _type(self, ifc_file, predefined):
        if self.finish != "NEW":
            t = ifc_file.by_id(int(self.finish))
            return t
        for t in finish_types(ifc_file, predefined):
            if t.Name == self.new_name.strip():
                return t
        t = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcCoveringType", predefined_type=predefined)
        t.Name = self.new_name.strip() or "Ytskikt"
        return t

    def _clear(self, ifc_file, space, predefined):
        for c in coverings_of(space, predefined):
            if is_area(c):  # drawn by hand (Draw Floor Area): stays, the finish goes around it
                continue
            obj = tool.Ifc.get_object(c)
            ifcopenshell.api.root.remove_product(ifc_file, product=c)
            if obj is not None:
                bpy.data.objects.remove(obj)

    def _create(self, ifc_file, body, name, poly, za, zb, collection, unit):
        """One covering, built directly (as autotag does) instead of through Bonsai's object-to-IFC conversion
        (0.2 s per element on a large model): an extruded outline (IfcExtrudedAreaSolid, the outline with its holes)
        placed at the outline's corner, and the same prism as its Blender mesh."""
        ox, oy = poly.bounds[0], poly.bounds[1]
        local = shapely.affinity.translate(poly, -ox, -oy)
        obj = _prism(name, local, 0.0, zb - za)
        obj.matrix_world = Matrix.Translation((ox, oy, za))
        collection.objects.link(obj)
        element = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcCovering", name=name)
        tool.Root.set_object_name(obj, element)
        tool.Ifc.link(element, obj)
        builder = ShapeBuilder(ifc_file)
        rings = [local.exterior, *local.interiors]
        curves = [builder.polyline([(x / unit, y / unit) for x, y in list(r.coords)[:-1]], closed=True) for r in rings]
        item = builder.extrude(builder.profile(curves[0], inner_curves=curves[1:]), magnitude=(zb - za) / unit)
        representation = builder.get_representation(body, [item])
        ifcopenshell.api.geometry.assign_representation(ifc_file, product=element, representation=representation)
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        obj.data.name = tool.Loader.get_mesh_name(representation)
        tool.Ifc.link(representation, obj.data)
        return element

    def _place(self, context, ifc_file, space, covering_type, pieces, t) -> list:
        """The coverings of one room. pieces: (polygon, za, zb, wall or None, gross area, net area)."""
        from bonsai.bim.module.rooms import rooms_core

        space_obj = tool.Ifc.get_object(space)
        storey = rooms_core.get_storey(space)
        collection = space_obj.users_collection[0] if space_obj.users_collection else context.scene.collection
        body = ifcopenshell.util.representation.get_context(ifc_file, "Model", "Body", "MODEL_VIEW")
        unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)  # metres per project length unit
        # fork review 12-22: areas go in the project's area unit (m² in nearly every file, but not always).
        area_unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file, "AREAUNIT")
        made = []
        for poly, za, zb, wall, gross, net in pieces:
            covering = self._create(ifc_file, body, covering_type.Name, poly, za, zb, collection, unit)
            made.append(covering)
            # The type carries PredefinedType (assign_type clears the occurrence's own, as IFC asks).
            ifcopenshell.api.type.assign_type(ifc_file, related_objects=[covering], relating_type=covering_type)
            home = (rooms_core.get_storey(wall) if wall is not None else None) or storey  # an upper wall's storey
            if home is not None:
                ifcopenshell.api.spatial.assign_container(ifc_file, products=[covering], relating_structure=home)
            tool.Collector.assign(tool.Ifc.get_object(covering), should_clean_users_collection=True)
            qto = ifcopenshell.api.pset.add_qto(ifc_file, product=covering, name="Qto_CoveringBaseQuantities")
            ifcopenshell.api.pset.edit_qto(
                ifc_file,
                qto=qto,
                properties={
                    "GrossArea": round(gross / area_unit, 3),
                    "NetArea": round(max(net, 0.0) / area_unit, 3),
                    "Width": t / unit,
                },
            )
            space_attr = "RelatedSpace" if ifc_file.schema == "IFC2X3" else "RelatingSpace"  # renamed in IFC4
            _rel(ifc_file, "IfcRelCoversSpaces", space_attr, space, covering)
            if wall is not None:
                _rel(ifc_file, "IfcRelCoversBldgElements", "RelatingBuildingElement", wall, covering)
        return made


class ApplyRoomFinish(bpy.types.Operator, FinishBuilder, tool.Ifc.Operator):
    bl_idname = "bim.fork_room_finish"
    bl_label = "Apply Finish to Rooms"
    bl_description = (
        "Give the selected rooms a finish (paint, tiles, flooring ...): one IfcCovering per wall side, and/or the "
        "floor or ceiling, tied to the wall and the room, with its net area. Replaces that surface's earlier finish, "
        "but goes around floor areas drawn with Draw Floor Area"
    )
    bl_options = {"REGISTER", "UNDO"}

    surface: bpy.props.EnumProperty(
        name="Surface", items=[("WALLS", "Walls", ""), ("FLOOR", "Floor", ""), ("CEILING", "Ceiling", "")]
    )
    finish: bpy.props.EnumProperty(name="Finish", items=_type_items, update=take_thickness)
    new_name: bpy.props.StringProperty(name="Name", default="Målning NCS S 0502-Y")
    thickness_mm: bpy.props.FloatProperty(name="Thickness (mm)", default=2.0, min=0.5, max=100.0)

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        if not _spaces(context):
            cls.poll_message_set("Select one or more rooms (IfcSpace).")
            return False
        return True

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=360)

    def draw(self, context):
        self.layout.prop(self, "surface", expand=True)
        self.layout.prop(self, "finish")
        if self.finish == "NEW":
            self.layout.prop(self, "new_name")
        self.layout.prop(self, "thickness_mm")

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        predefined = KINDS[self.surface]
        covering_type = self._type(ifc_file, predefined)
        if covering_type.PredefinedType != predefined:
            self.report({"ERROR"}, f"{covering_type.Name} is a {LABELS.get(covering_type.PredefinedType)} finish.")
            return {"CANCELLED"}
        t = self.thickness_mm / 1000.0
        spaces = _spaces(context)
        self._cache = {}
        made = 0
        for space in spaces:
            self._clear(ifc_file, space, predefined)
            made += self._space(context, ifc_file, space, covering_type, predefined, t)
        _drop_empty_rels(ifc_file)
        self.report(
            {"INFO"}, f"{made} {LABELS[predefined].lower()} finishes in {len(spaces)} rooms ({covering_type.Name})."
        )
        return {"FINISHED"}

    def _walls_near(self, ifc_file, room, z0, z1):
        """Walls and columns whose box touches the room's (plan + height), from any storey; footprints with their
        doors'/windows' plan boxes added, z ranges, filling boxes, ids grouped per storey. Meshes are read once
        per run (cached over the selected rooms)."""
        from bonsai.bim.module.rooms import rooms_core

        cache = self._cache
        x0, y0, x1, y1 = room.buffer(0.5).bounds
        walls, heights, fillings, storeys = {}, {}, {}, {}
        for e in ifc_file.by_type("IfcWall") + ifc_file.by_type("IfcColumn"):
            o = tool.Ifc.get_object(e)
            if o is None or o.type != "MESH":
                continue
            c = [o.matrix_world @ Vector(b) for b in o.bound_box]
            if (
                max(p.x for p in c) < x0
                or min(p.x for p in c) > x1
                or max(p.y for p in c) < y0
                or min(p.y for p in c) > y1
                or max(p.z for p in c) <= z0 + 0.05
                or min(p.z for p in c) >= z1 - 0.05
            ):
                continue
            if e.id() not in cache:
                s = _world_mesh(o)
                fp = footprint_all(s) if s else None
                boxes, local = [], []
                for rel in getattr(e, "HasOpenings", None) or []:
                    for fill in rel.RelatedOpeningElement.HasFillings or []:
                        fo = tool.Ifc.get_object(fill.RelatedBuildingElement)
                        if fo is not None:
                            # fork review 12-22: the filling's own box (8 world corners), not the world AABB
                            boxes.append(np.array([tuple(fo.matrix_world @ Vector(b)) for b in fo.bound_box]))
                            lb = [Vector(b) for b in fo.bound_box]
                            local.append(
                                (
                                    (
                                        min(p.x for p in lb),
                                        min(p.y for p in lb),
                                        max(p.x for p in lb),
                                        max(p.y for p in lb),
                                    ),
                                    fo.matrix_world.copy(),
                                )
                            )
                if local and fp is not None:
                    # A door cut to the floor splits the wall's footprint (also at the wall's end): its opening
                    # still counts as wall (gross), and its area comes off in net.
                    th = logic.wall_thickness(fp)
                    fp = shapely.union_all([fp] + [logic.door_gap(lb, m, th) for lb, m in local])
                storey = rooms_core.get_storey(e)
                cache[e.id()] = (
                    fp,
                    (s["bottom_z"], s["top_z"]) if s else (0.0, 0.0),
                    boxes,
                    storey.id() if storey else 0,
                )
            fp, hz, boxes, sid = cache[e.id()]
            if fp is None:
                continue
            walls[e.id()], heights[e.id()], fillings[e.id()] = fp, hz, boxes
            storeys.setdefault(sid, []).append(e.id())
        return walls, heights, fillings, storeys

    def _space(self, context, ifc_file, space, covering_type, predefined, t) -> int:
        from bonsai.bim.module.rooms import rooms_core

        space_obj = tool.Ifc.get_object(space)
        shape = _world_mesh(space_obj) if space_obj else None
        if shape is None:
            return 0
        room = footprint_all(shape)
        if room is None:
            return 0
        if room.geom_type == "MultiPolygon":
            room = max(room.geoms, key=lambda p: p.area)
        z0, z1 = shape["bottom_z"], shape["top_z"]
        storey = rooms_core.get_storey(space)
        pieces = []  # (polygon, za, zb, wall or None, net area)
        if predefined == "CLADDING":
            walls, heights, fillings, storeys = self._walls_near(ifc_file, room, z0, z1)
            # Per storey, so a double-height room gets its lower and its upper walls' faces.
            parts = []
            for group in storeys.values():
                ws = {k: walls[k] for k in group}
                parts += [p for a, b in logic.merge_collinear(logic.edges(room)) for p in logic.wall_parts(a, b, ws)]
            for a, b, wall_id in parts:
                # Only as high as both the room and the wall (a tall room above a low wall, a wall into the slab).
                za, zb = max(z0, heights[wall_id][0]), min(z1, heights[wall_id][1])
                if zb - za < 0.05:
                    continue
                gross = float(np.linalg.norm(b - a)) * (zb - za)
                net = gross - logic.opening_area_on_edge(a, b, fillings.get(wall_id, []), za, zb)
                pieces.append((logic.strip(a, b, room, t), za, zb, ifc_file.by_id(wall_id), gross, net))
        elif predefined == "FLOORING":
            areas = [f for c in coverings_of(space, predefined) if (f := plan_shape(c)) is not None]
            base = finish_base(context, room, z0, t)
            for part in polygons(room.difference(shapely.union_all(areas)) if areas else room):
                pieces.append((part, base, base + t, None, part.area, part.area))
        else:
            pieces.append((room, z1 - t, z1, None, room.area, room.area))
        return len(self._place(context, ifc_file, space, covering_type, pieces, t))


def room_cells(space, area_unit: float = 1.0) -> list[str]:
    """One room's row: number, name, then its floor, wall and ceiling finishes ("<type> <m²>; ...").
    area_unit: square metres per project area unit."""
    cells = [space.Name or "", getattr(space, "LongName", None) or ""]
    for predefined in ("FLOORING", "CLADDING", "CEILING"):
        per_type: dict = {}
        for c in coverings_of(space, predefined):
            t = ifcopenshell.util.element.get_type(c)
            name = (t.Name if t else c.Name) or "-"
            area = ifcopenshell.util.element.get_pset(c, "Qto_CoveringBaseQuantities", "NetArea") or 0.0
            per_type[name] = per_type.get(name, 0.0) + area * area_unit
        # fork review 12-22: the decimal comma goes in the number only; a type name keeps its own points.
        cells.append("; ".join(f"{n} {f'{a:.1f}'.replace('.', ',')} m²" for n, a in per_type.items()))
    return cells


def room_rows(ifc_file) -> list[list[str]]:
    area_unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file, "AREAUNIT")
    rows = []
    for space in sorted(ifc_file.by_type("IfcSpace"), key=lambda s: s.Name or ""):
        cells = room_cells(space, area_unit)
        if any(cells[2:]):
            rows.append(cells)
    return rows


class RoomFinishSchedule(bpy.types.Operator):
    bl_idname = "bim.fork_room_finish_schedule"
    bl_label = "Room Finish Schedule (Excel)"
    bl_description = "Write every room's finishes (floor, walls, ceiling with m²) to schedules/Rumsbeskrivning.xlsx"

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the IFC project first.")
            return False
        return True

    def execute(self, context):
        from bonsai.bim.module.schedule.export import write_xlsx

        rows = room_rows(tool.Ifc.get())
        path = tool.Ifc.resolve_uri("schedules/Rumsbeskrivning.xlsx")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            write_xlsx(path, "Rumsbeskrivning", ["Rum", "Namn", "Golv", "Väggar", "Tak"], rows)
        except OSError:  # fork review 12-22: a warning, as the other schedule writers do
            self.report({"WARNING"}, "Rumsbeskrivning.xlsx is open in another program; close it and run again.")
            return {"CANCELLED"}
        self.report({"INFO"}, f"{len(rows)} rooms written to schedules/Rumsbeskrivning.xlsx.")
        return {"FINISHED"}
