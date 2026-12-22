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
import json
import os
import xml.etree.ElementTree as ET

import bpy
import ifcopenshell.api.document
import ifcopenshell.api.drawing
import ifcopenshell.api.geometry
import ifcopenshell.api.group
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.util.element
import ifcopenshell.util.unit
import numpy as np
from mathutils import Matrix

import bonsai.bim.module.drawing.sheeter as sheeter
import bonsai.core.drawing as drawing_core
import bonsai.core.geometry
import bonsai.tool as tool
from bonsai.bim.module.rumsuppstallning import logic

PSET = "AS_Rumsuppstallning"
SCALE = 50.0
LETTER = "Rumsuppställning bokstav"
_job: dict = {}


def _spaces(context) -> list:
    return [e for o in context.selected_objects if (e := tool.Ifc.get_entity(o)) is not None and e.is_a("IfcSpace")]


def _room_label(space) -> str:
    return " ".join(x for x in (space.Name, getattr(space, "LongName", None)) if x).upper() or f"RUM {space.id()}"


def views_of(ifc_file, space) -> dict:
    """{'PLAN' or 'A-B': drawing} made by this tool for the room."""
    out = {}
    for d in ifc_file.by_type("IfcAnnotation"):
        if d.ObjectType != "DRAWING":
            continue
        ps = ifcopenshell.util.element.get_pset(d, PSET)
        if ps and ps.get("Rum") == space.GlobalId and ps.get("Vy"):
            out[ps["Vy"]] = d
    return out


def _measure(context, space) -> dict | None:
    """Geometry of a room in Blender world metres (before anything is created)."""
    from bonsai.bim.module.dim_chain.logic import footprint_all
    from bonsai.bim.module.room_finish.operator import _world_mesh
    from bonsai.bim.module.rooms import rooms_core

    obj = tool.Ifc.get_object(space)
    shape = _world_mesh(obj) if obj is not None else None
    if shape is None:
        return None
    poly = footprint_all(shape)
    if poly is None:
        return None
    if poly.geom_type == "MultiPolygon":
        poly = max(poly.geoms, key=lambda p: p.area)
    pts, letters, sides = logic.lettered(logic.corners(poly))
    storey = rooms_core.get_storey(space)
    above = None
    if storey is not None:
        storeys = sorted(
            (s for s in tool.Ifc.get().by_type("IfcBuildingStorey") if tool.Ifc.get_object(s) is not None),
            key=lambda s: tool.Ifc.get_object(s).matrix_world.translation.z,
        )
        z_here = tool.Ifc.get_object(storey).matrix_world.translation.z if tool.Ifc.get_object(storey) else None
        higher = [tool.Ifc.get_object(s).matrix_world.translation.z for s in storeys]
        higher = [z for z in higher if z_here is not None and z > z_here + 0.5]
        above = min(higher) if higher else None
    bottom, top = logic.heights(shape["bottom_z"], shape["top_z"], above)
    centre = np.array(poly.centroid.coords[0])
    return {
        "space": space.id(),
        "storey": storey.id() if storey else None,
        "poly": poly,
        "pts": pts,
        "letters": letters,
        "sides": sides,
        "bottom": bottom,
        "top": top,
        "floor": shape["bottom_z"],
        "centre": centre,
        "group": logic.group_of(_room_label(space)),
    }


def _rename(drawing, name: str) -> None:
    name = tool.Drawing.ensure_unique_drawing_name(name) if drawing.Name != name else name
    drawing.Name = name
    tool.Drawing.get_drawing_group(drawing).Name = name
    reference = tool.Drawing.get_drawing_reference(drawing)
    if reference is not None:
        reference.Location = tool.Drawing.get_default_drawing_path(name)
        information = tool.Drawing.get_reference_document(reference)
        if information is not None:
            information.Name = name


def _set_camera(ifc_file, drawing, matrix, width, height, depth) -> None:
    obj = tool.Ifc.get_object(drawing)
    obj.matrix_world = Matrix([list(r) for r in matrix])
    bpy.context.view_layer.update()
    bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    obj.data.clip_end = depth
    props = tool.Drawing.get_camera_props(obj.data)
    props.width, props.height = width, height
    pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing")
    ifcopenshell.api.pset.edit_pset(
        ifc_file,
        pset=ifc_file.by_id(pset["id"]),
        properties={
            "Width": width,
            "Height": height,
            "Depth": depth,
            "Scale": f"1/{SCALE:g}",
            "HumanScale": f"1:{SCALE:g}",
            # the room views have their own letters: their section marks belong in no other drawing
            "GlobalReferencing": False,
        },
    )
    props.diagram_scale = f"1:{SCALE:g}|1/{SCALE:g}"


def _model_plan(ifc_file, storey):
    for d in ifc_file.by_type("IfcAnnotation"):
        if d.ObjectType != "DRAWING" or ifcopenshell.util.element.get_pset(d, PSET):
            continue
        ps = ifcopenshell.util.element.get_pset(d, "EPset_Drawing") or {}
        if ps.get("TargetView") == "PLAN_VIEW" and storey is not None and ps.get("AssociatedLevel") == storey.GlobalId:
            return d
    return None


def _new_drawing(ifc_file, target_view, hint):
    before = {d.id() for d in ifc_file.by_type("IfcAnnotation") if d.ObjectType == "DRAWING"}
    drawing_core.add_drawing(tool.Ifc, tool.Collector, tool.Drawing, target_view=target_view, location_hint=hint)
    return next(d for d in ifc_file.by_type("IfcAnnotation") if d.ObjectType == "DRAWING" and d.id() not in before)


class BuildViews(bpy.types.Operator, tool.Ifc.Operator):
    """Step 1: the views and corner letters, in IFC."""

    bl_idname = "bim.fork_rumsupp_build"
    bl_label = "Room Elevations (views)"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        _job["views"] = {}
        for room in _job["rooms"]:
            space = ifc_file.by_id(room["space"])
            existing = views_of(ifc_file, space)
            label = _room_label(space)
            made = []
            # the plan
            plan = existing.pop("PLAN", None)
            if plan is None:
                storey = ifc_file.by_id(room["storey"]) if room["storey"] else None
                model = _model_plan(ifc_file, storey)
                if model is not None:
                    plan = drawing_core.duplicate_drawing(
                        tool.Ifc,
                        tool.Blender,
                        tool.Drawing,
                        tool.Geometry,
                        drawing=model,
                        should_duplicate_annotations=False,
                    )
                else:
                    plan = _new_drawing(ifc_file, "PLAN_VIEW", room["storey"] or 0)
                ps = ifcopenshell.api.pset.add_pset(ifc_file, product=plan, name=PSET)
                ifcopenshell.api.pset.edit_pset(ifc_file, pset=ps, properties={"Rum": space.GlobalId, "Vy": "PLAN"})
            _rename(plan, f"RUMSUPPSTÄLLNING {label} PLAN")
            cx, cy, w, h = logic.plan_box(room["poly"])
            obj = tool.Ifc.get_object(plan)
            m = np.array(obj.matrix_world)
            m[0, 3], m[1, 3] = cx, cy
            _set_camera(ifc_file, plan, m, w, h, obj.data.clip_end)
            self._letters(ifc_file, plan, room)
            made.append(("PLAN", plan.id()))
            # one view per side
            for i, j, name in room["sides"]:
                view = existing.pop(name, None)
                if view is None:
                    view = _new_drawing(ifc_file, "SECTION_VIEW", "NORTH")
                    ps = ifcopenshell.api.pset.add_pset(ifc_file, product=view, name=PSET)
                    ifcopenshell.api.pset.edit_pset(ifc_file, pset=ps, properties={"Rum": space.GlobalId, "Vy": name})
                _rename(view, f"RUMSUPPSTÄLLNING {label} VY {name}")
                m, w, h, d = logic.section_camera(
                    room["pts"][i], room["pts"][j], room["centre"], room["bottom"], room["top"]
                )
                _set_camera(ifc_file, view, m, w, h, d)
                made.append((name, view.id()))
            for gone in existing.values():  # sides that no longer exist
                drawing_core.remove_drawing(tool.Ifc, tool.Drawing, drawing=gone)
            _job["views"][room["space"]] = made

    def _letters(self, ifc_file, plan, room):
        group = tool.Drawing.get_drawing_group(plan)
        for e in [
            p
            for p in (group.IsGroupedBy[0].RelatedObjects if group.IsGroupedBy else [])
            if (p.Name or "").startswith(LETTER)
        ]:
            obj = tool.Ifc.get_object(e)
            ifcopenshell.api.root.remove_product(ifc_file, product=e)
            if obj is not None:
                bpy.data.objects.remove(obj)
        unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        context = tool.Drawing.get_annotation_context("PLAN_VIEW", "TEXT") or tool.Drawing.create_annotation_context(
            "PLAN_VIEW", "TEXT"
        )
        texts = []
        for i, letter in room["letters"].items():
            x, y = logic.letter_position(room["pts"], i)
            text = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcAnnotation", predefined_type="TEXT")
            text.Name = f"{LETTER} {letter}"
            literal = ifc_file.createIfcTextLiteralWithExtent(
                letter,
                ifc_file.createIfcAxis2Placement3D(ifc_file.createIfcCartesianPoint((0.0, 0.0, 0.0))),
                "RIGHT",
                ifc_file.createIfcPlanarExtent(0.0, 0.0),
                "center",
            )
            rep = ifc_file.createIfcShapeRepresentation(context, "Annotation", "Annotation2D", [literal])
            ifcopenshell.api.geometry.assign_representation(ifc_file, product=text, representation=rep)
            m = np.eye(4)
            m[:3, 3] = (x, y, room["floor"])
            from bonsai.bim.module.provision.operator import _to_project

            m = _to_project(m)
            m[:3, 3] /= unit
            ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=text, matrix=m, is_si=False)
            ifcopenshell.api.drawing.assign_product(ifc_file, relating_product=plan, related_object=text)
            pset = ifcopenshell.api.pset.add_pset(ifc_file, product=text, name="EPset_Annotation")
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"Classes": "header"})  # 5 mm letters
            texts.append(text)
        if texts:
            ifcopenshell.api.group.assign_group(ifc_file, products=texts, group=group)


def _series(ifc_file) -> dict:
    project = ifc_file.by_type("IfcProject")[0]
    raw = ifcopenshell.util.element.get_pset(project, PSET, "Ark")
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}


def _save_series(ifc_file, data: dict) -> None:
    project = ifc_file.by_type("IfcProject")[0]
    pset = ifcopenshell.util.element.get_pset(project, PSET)
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=project, name=PSET)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"Ark": json.dumps(data, ensure_ascii=False)})


def _svg_size_mm(path: str) -> tuple[float, float]:
    root = ET.parse(path).getroot()
    conv = sheeter.SheetBuilder().convert_to_mm
    return conv(root.attrib["width"]), conv(root.attrib["height"])


class PlaceOnSheets(bpy.types.Operator, tool.Ifc.Operator):
    """Step 3: the rooms' views packed on sheets per group (VÅTRUM, KÖK, TVÄTTSTUGOR, RUMSUPPSTÄLLNING)."""

    bl_idname = "bim.fork_rumsupp_sheets"
    bl_label = "Room Elevations (sheets)"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        series = _series(ifc_file)  # {group: [sheet ids]}
        by_group: dict = {}
        for room in _job["rooms"]:
            by_group.setdefault(room["group"], []).append(room)
        mine = {v for views in _job["views"].values() for _n, v in views}
        placed = 0
        sheets_used = set()
        for group, rooms in by_group.items():
            sheets = [ifc_file.by_id(i) for i in series.get(group, []) if self._exists(ifc_file, i)]
            # take this tool's views of these rooms off their sheets; they are packed again below
            for sheet in sheets:
                self._remove_views(ifc_file, sheet, mine)
            blocks, items = [], []
            for room in rooms:
                views = _job["views"][room["space"]]
                order = [v for v in views if v[0] != "PLAN"] + [v for v in views if v[0] == "PLAN"]
                sizes = []
                for _name, did in order:
                    path = tool.Drawing.get_document_uri(tool.Drawing.get_drawing_reference(ifc_file.by_id(did)))
                    sizes.append(_svg_size_mm(path) if path and os.path.exists(path) else (60.0, 60.0))
                blocks.append(sizes)
                items.append(order)
            area_w, area_h, ox, oy = self._area(sheets[0] if sheets else None)
            packed = logic.pack(blocks, area_w, area_h)
            while len(sheets) < len(packed):
                sheets.append(self._new_sheet(ifc_file, group))
            for sheet, content in zip(sheets, packed):
                for bi, positions in content:
                    for (name, did), (x, y) in zip(items[bi], positions):
                        self._place(ifc_file, sheet, ifc_file.by_id(did), ox + x, oy + y)
                        placed += 1
                sheets_used.add(sheet.id())
            series[group] = [s.id() for s in sheets]
        _save_series(ifc_file, series)
        tool.Drawing.import_sheets()
        _job["placed"] = placed
        _job["sheets"] = len(sheets_used)

    def _exists(self, ifc_file, i) -> bool:
        try:
            return ifc_file.by_id(i).is_a("IfcDocumentInformation")
        except RuntimeError:
            return False

    def _area(self, sheet):
        """Usable paper area (w, h) and its top left, from the sheet's layout (the right 150 mm is the legend column)."""
        w, h = 841.0, 594.0
        if sheet is not None:
            path = tool.Drawing.get_document_uri(sheet, "LAYOUT")
            if path and os.path.exists(path):
                try:
                    w, h = _svg_size_mm(path)
                except Exception:
                    pass
        return w - 20.0 - 150.0, h - 40.0, 20.0, 20.0

    def _new_sheet(self, ifc_file, group):
        before = {i.id() for i in ifc_file.by_type("IfcDocumentInformation")}
        existing = [s for s in ifc_file.by_type("IfcDocumentInformation") if s.Scope == "SHEET"]
        titleblock = None
        for s in existing:
            uri = tool.Drawing.get_document_uri(s, "TITLEBLOCK")
            if uri:
                titleblock = os.path.splitext(os.path.basename(uri))[0]
                break
        if titleblock is None:
            from bonsai.bim.module.drawing.data import SheetsData

            if not SheetsData.is_loaded:
                SheetsData.load()
            titleblock = SheetsData.data["titleblocks"][0][0]
        drawing_core.add_sheet(tool.Ifc, tool.Drawing, titleblock=titleblock)
        sheet = next(
            i for i in ifc_file.by_type("IfcDocumentInformation") if i.id() not in before and i.Scope == "SHEET"
        )
        n = 1
        while True:
            ident = f"A-46-4-01-00-{n:03d}"
            if not any(s.Identification == ident for s in existing):
                break
            n += 1
        drawing_core.rename_sheet(tool.Ifc, tool.Drawing, sheet, ident, group)
        return sheet

    def _remove_views(self, ifc_file, sheet, mine: set) -> None:
        layout = tool.Drawing.get_document_uri(sheet, "LAYOUT")
        refs = tool.Drawing.get_document_references(sheet)
        locations = {}
        for d in mine:
            r = tool.Drawing.get_drawing_reference(ifc_file.by_id(d))
            if r is not None:
                locations[r.Location] = d
        gone = [r for r in refs if tool.Drawing.get_reference_description(r) == "DRAWING" and r.Location in locations]
        if not gone:
            return
        ids = {str(r.id()) for r in gone}
        if layout and os.path.exists(layout):
            ET.register_namespace("", "http://www.w3.org/2000/svg")
            ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
            tree = ET.parse(layout)
            root = tree.getroot()
            for g in list(root):
                if g.get("data-type") == "drawing" and g.get("data-id") in ids:
                    root.remove(g)
            tree.write(layout)
        for r in gone:
            ifcopenshell.api.document.remove_reference(ifc_file, reference=r)

    def _place(self, ifc_file, sheet, drawing, x, y) -> None:
        info = tool.Drawing.get_drawing_document(drawing)
        references = tool.Drawing.get_document_references(sheet)
        reference = ifcopenshell.api.document.add_reference(ifc_file, information=sheet)
        count = len(
            [r for r in references if tool.Drawing.get_reference_description(r) in ("DRAWING", "SCHEDULE", "REFERENCE")]
        )
        attributes = tool.Drawing.generate_reference_attributes(
            reference, Identification=str(count + 1), Location=info.Location, Description="DRAWING"
        )
        ifcopenshell.api.document.edit_reference(ifc_file, reference=reference, attributes=attributes)
        sheeter.SheetBuilder().add_drawing(reference, drawing, sheet)
        layout = tool.Drawing.get_document_uri(sheet, "LAYOUT")
        ET.register_namespace("", "http://www.w3.org/2000/svg")
        ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
        tree = ET.parse(layout)
        for g in tree.getroot():
            if g.get("data-type") == "drawing" and g.get("data-id") == str(reference.id()):
                images = [c for c in g if c.tag.endswith("image")]
                fg = next((c for c in images if c.get("data-type") == "foreground"), images[0] if images else None)
                if fg is None:
                    break
                dx, dy = x - float(fg.get("x")), y - float(fg.get("y"))
                for c in images:
                    c.set("x", str(float(c.get("x")) + dx))
                    c.set("y", str(float(c.get("y")) + dy))
        tree.write(layout)


class Rumsuppstallning(bpy.types.Operator):
    bl_idname = "bim.fork_rumsuppstallning"
    bl_label = "Room Elevations"
    bl_description = (
        "For the selected rooms: a 1:50 plan with a letter in every corner and one view per wall side (VY A-B ...), "
        "drawn and packed onto sheets per group (sheet series VÅTRUM, KÖK, TVÄTTSTUGOR, RUMSUPPSTÄLLNING). Run again to update"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the IFC project first (drawings are stored next to it).")
            return False
        if not _spaces(context):
            cls.poll_message_set("Select one or more rooms (IfcSpace).")
            return False
        return True

    def execute(self, context):
        rooms = [r for s in _spaces(context) if (r := _measure(context, s)) is not None]
        if not rooms:
            self.report({"ERROR"}, "The selected rooms have no shape to work from.")
            return {"CANCELLED"}
        props = tool.Drawing.get_document_props()
        active = props.get_active_drawing() if hasattr(props, "get_active_drawing") else None
        _job.clear()
        _job["rooms"] = rooms
        try:
            bpy.ops.bim.fork_rumsupp_build()
            bpy.ops.bim.load_drawings()
            for views in _job["views"].values():
                for _name, did in views:
                    bpy.ops.bim.activate_drawing(drawing=did, should_view_from_camera=False)
                    bpy.ops.bim.create_drawing()
            bpy.ops.bim.load_sheets()
            bpy.ops.bim.fork_rumsupp_sheets()
            if active is not None:
                bpy.ops.bim.activate_drawing(drawing=active.id(), should_view_from_camera=False)
            n_views = sum(len(v) for v in _job["views"].values())
            self.report({"INFO"}, f"{len(rooms)} rooms: {n_views} views on {_job.get('sheets', 0)} sheets.")
        finally:
            _job.clear()
        return {"FINISHED"}
