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
import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from collections import Counter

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
from bonsai.bim.module.rumsuppstallning import equipment, logic, rooms

PSET = rooms.PSET
SCALES = ("10", "20", "25", "50", "100")
LETTER = "Rumsuppställning bokstav"
NUMBER = "Rumsuppställning nummer"
TITLE_BLOCK = "BEAst A1"
_job: dict = {}


def views_of(ifc_file, key: str) -> dict:
    """{'PLAN' or 'A-B': drawing} made by this tool for the room."""
    out = {}
    for d in sorted(ifc_file.by_type("IfcAnnotation"), key=lambda e: e.id()):
        if d.ObjectType != "DRAWING":
            continue
        ps = ifcopenshell.util.element.get_pset(d, PSET)
        if ps and ps.get("Rum") == key and ps.get("Vy"):
            out.setdefault(ps["Vy"], d)  # a later one is a copy
    return out


def table_uri(key: str) -> str:
    return f"references/rumsutrustning_{hashlib.md5(key.encode()).hexdigest()[:10]}.svg"


def _rename(drawing, name: str) -> None:
    """Also the references on the sheets and the drawing's file follow. A name made unique with -X stays."""
    if re.fullmatch(re.escape(name) + r"(-X)*", drawing.Name or ""):
        return
    name = tool.Drawing.ensure_unique_drawing_name(name)
    drawing_core.update_drawing_name(tool.Ifc, tool.Drawing, drawing=drawing, name=name)


def _edit_pset(ifc_file, product, name: str, properties: dict) -> None:
    pset = ifcopenshell.util.element.get_pset(product, name)
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=product, name=name)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=properties)


def _camera(drawing):
    """A copied drawing, and one from an earlier session, has no camera in the scene until it is asked for."""
    return tool.Ifc.get_object(drawing) or tool.Drawing.import_drawing(drawing)


def _frame_now(drawing) -> list[float]:
    """Where the camera is, and the size as stored: a camera that isn't in use may show another one."""
    obj = _camera(drawing)
    pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing") or {}
    size = [float(pset.get(n) or 0.0) for n in ("Width", "Height", "Depth")]
    return [round(float(v), 4) for v in (*np.array(obj.matrix_world)[:3].ravel(), *size)]


def _set_camera(ifc_file, drawing, matrix, width, height, depth, scale) -> list[str]:
    """Returns what the user has changed by hand since the last time: that is left alone."""
    kept = []
    last = ifcopenshell.util.element.get_pset(drawing, PSET) or {}
    epset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing") or {}
    try:
        before = json.loads(last.get("Ram") or "null")
    except ValueError:
        before = None
    if before and max(abs(a - b) for a, b in zip(before, _frame_now(drawing))) > 0.002:
        kept.append("frame")
    if last.get("Skala") and epset.get("HumanScale") and last["Skala"] != epset["HumanScale"]:
        kept.append("scale")
    obj = _camera(drawing)
    props = tool.Drawing.get_camera_props(obj.data)
    # the room views have their own letters: their section marks belong in no other drawing
    properties = {"GlobalReferencing": False, "AutomaticMarks": False}
    if last.get("Vy") != "PLAN":
        properties["LinesInFront"] = False
    if "frame" not in kept:
        obj.matrix_world = Matrix([list(r) for r in matrix])
        bpy.context.view_layer.update()
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        obj.data.clip_end = depth
        props.width, props.height = width, height
        properties |= {"Width": width, "Height": height, "Depth": depth}
    if "scale" not in kept:
        properties |= {"Scale": f"1/{scale:g}", "HumanScale": f"1:{scale:g}"}
    _edit_pset(ifc_file, drawing, "EPset_Drawing", properties)
    if "scale" not in kept:
        props.diagram_scale = f"1:{scale:g}|1/{scale:g}"
        _edit_pset(ifc_file, drawing, PSET, {"Skala": f"1:{scale:g}"})
    if "frame" not in kept:
        _edit_pset(ifc_file, drawing, PSET, {"Ram": ifc_file.createIfcText(json.dumps(_frame_now(drawing)))})
    return kept


def _in_drawing(drawing) -> list:
    group = tool.Drawing.get_drawing_group(drawing)
    return [e for e in (tool.Drawing.get_group_elements(group) or []) if e != drawing] if group else []


def _is_ours(element) -> bool:
    return (element.Name or "").startswith((LETTER, NUMBER))


def _has_own_annotations(drawing) -> bool:
    return any(not _is_ours(e) for e in _in_drawing(drawing))


# fork review 12-22: drawings carrying these psets are made by fork tools; never use one as the model plan, and
# strip them from a duplicate so the copy is not mistaken for the tool's own drawing
FORK_DRAWING_PSETS = (rooms.PSET, "AS_Areaplan")


def _model_plan(ifc_file, storey):
    for d in ifc_file.by_type("IfcAnnotation"):
        if d.ObjectType != "DRAWING" or any(ifcopenshell.util.element.get_pset(d, n) for n in FORK_DRAWING_PSETS):
            continue
        ps = ifcopenshell.util.element.get_pset(d, "EPset_Drawing") or {}
        if ps.get("TargetView") == "PLAN_VIEW" and storey is not None and ps.get("AssociatedLevel") == storey.GlobalId:
            return d
    return None


def duplicate_model_plan(ifc_file, model):
    """A copy of the storey's model plan without the fork psets copied from it."""
    plan = drawing_core.duplicate_drawing(
        tool.Ifc, tool.Blender, tool.Drawing, tool.Geometry, drawing=model, should_duplicate_annotations=False
    )
    forget_tool(ifc_file, plan)
    return plan


def forget_tool(ifc_file, drawing) -> None:
    """Without what says that a fork tool made this drawing."""
    for name in FORK_DRAWING_PSETS:
        if ps := ifcopenshell.util.element.get_pset(drawing, name):
            ifcopenshell.api.pset.remove_pset(ifc_file, product=drawing, pset=ifc_file.by_id(ps["id"]))


def _new_drawing(ifc_file, target_view, hint):
    before = {d.id() for d in ifc_file.by_type("IfcAnnotation") if d.ObjectType == "DRAWING"}
    drawing_core.add_drawing(tool.Ifc, tool.Collector, tool.Drawing, target_view=target_view, location_hint=hint)
    from bonsai.bim.module.cad2 import drawing_standard

    new = next(d for d in ifc_file.by_type("IfcAnnotation") if d.ObjectType == "DRAWING" and d.id() not in before)
    drawing_standard.with_the_first(ifc_file, new)
    return new


class BuildViews(bpy.types.Operator, tool.Ifc.Operator):
    """Step 1: the views, corner letters and numbers, in IFC."""

    bl_idname = "bim.fork_rumsupp_build"
    bl_label = "Room Sheets (views)"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        notes = _job["notes"]
        scale = _job["scale"]
        _job["views"] = {}
        for room in _job["rooms"]:
            key, label = room["key"], room["label"]
            existing = views_of(ifc_file, key)
            made = []
            plan = existing.pop("PLAN", None)
            if plan is None:
                storey = ifc_file.by_id(room["storey"]) if room["storey"] else None
                model = _model_plan(ifc_file, storey)
                if model is not None:
                    plan = duplicate_model_plan(ifc_file, model)
                else:
                    plan = _new_drawing(ifc_file, "PLAN_VIEW", room["storey"] or 0)
                _edit_pset(ifc_file, plan, PSET, {"Rum": key, "Vy": "PLAN"})
            _rename(plan, _safe(f"RUMSUPPSTÄLLNING {label} PLAN"))
            cx, cy, w, h = logic.plan_box(room["poly"], scale)
            obj = _camera(plan)
            m = np.array(obj.matrix_world)
            m[0, 3], m[1, 3] = cx, cy
            # a room of a linked model, or half a storey up: cut as high over its own floor
            step = room["floor"] - room["storey_z"]
            step = step if abs(step) > 0.3 else 0.0
            m[2, 3] += step - (ifcopenshell.util.element.get_pset(plan, PSET, "Lyft") or 0.0)
            kept = _set_camera(ifc_file, plan, m, w, h, obj.data.clip_end, scale)
            if "frame" not in kept:
                _edit_pset(ifc_file, plan, PSET, {"Lyft": float(step)})
            self._tell(notes, plan, kept)
            texts = [(LETTER, t, logic.letter_position(room["pts"], i, scale)) for i, t in room["letters"].items()]
            texts += [(NUMBER, str(r.number), p.middle[:2]) for r in room["rows"] for p in r.pieces]
            self._texts(ifc_file, plan, texts, room["floor"])
            made.append(("PLAN", plan.id()))

            # one view per side; what is drawn on a view stays with its wall also when the letters change
            now = {name: (*room["pts"][i], *room["pts"][j]) for i, j, name in room["sides"]}
            before = {}
            for name, view in existing.items():
                try:
                    before[name] = json.loads(ifcopenshell.util.element.get_pset(view, PSET, "Sida") or "")
                except ValueError:
                    pass
            same = logic.match_sides(before, now)
            same |= {n: n for n in now if n not in same and n in existing and n not in before}
            for i, j, name in room["sides"]:
                view = existing.pop(same[name], None) if name in same else None
                if view is None:
                    view = _new_drawing(ifc_file, "SECTION_VIEW", "NORTH")
                side = json.dumps([round(float(v), 4) for v in now[name]])
                _edit_pset(ifc_file, view, PSET, {"Rum": key, "Vy": name, "Sida": ifc_file.createIfcText(side)})
                frame = logic.section_camera(room["pts"][i], room["pts"][j], room["poly"], room["bottom"], room["top"])
                self._tell(notes, view, _set_camera(ifc_file, view, *frame, scale))
                made.append((name, view.id()))
            for name, gone in existing.items():  # sides that no longer exist
                if _has_own_annotations(gone):
                    notes.append(f"{gone.Name}: its wall is gone, kept because you have drawn on it")
                    # out of the way of the letters that are in use
                    _edit_pset(ifc_file, gone, PSET, {"Vy": f"{name} (utgått)" if "utgått" not in name else name})
                else:
                    location = tool.Drawing.get_drawing_reference(gone).Location
                    for sheet, r in sheets_of_views(ifc_file).get(location, ()):
                        take_off(sheet, [r])
                    drawing_core.remove_drawing(tool.Ifc, tool.Drawing, drawing=gone)
            for name, did in made:
                if name != "PLAN":
                    _rename(ifc_file.by_id(did), _safe(f"RUMSUPPSTÄLLNING {label} VY {name}"))
            _job["views"][key] = made

    def _tell(self, notes, drawing, kept) -> None:
        if kept:
            notes.append(f"{drawing.Name}: your own {' and '.join(kept)} kept")

    def _texts(self, ifc_file, plan, wanted: list, floor: float) -> None:
        """Letters and numbers. One that would stand where it was put last time is left where it is now, so a letter
        moved by hand stays moved."""
        there = {}
        for e in _in_drawing(plan):
            if _is_ours(e):
                there.setdefault((e.Name, e.Description), []).append(e)
        new = []
        for kind, text, (x, y) in wanted:
            mark = f"{kind} {text}", f"{x:.3f}, {y:.3f}"
            if there.get(mark):
                there[mark].pop()
            else:
                new.append((kind, text, x, y, mark))
        for e in [e for left in there.values() for e in left]:
            obj = tool.Ifc.get_object(e)
            tool.Ifc.unlink(element=e)  # first, so that Bonsai's maps hold no dead element
            ifcopenshell.api.root.remove_product(ifc_file, product=e)
            if obj is not None:
                bpy.data.objects.remove(obj)
        if not new:
            return
        from bonsai.bim.module.provision.operator import _to_project

        unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
        context = tool.Drawing.get_annotation_context("PLAN_VIEW", "TEXT") or tool.Drawing.create_annotation_context(
            "PLAN_VIEW", "TEXT"
        )
        made = []
        for kind, literal, x, y, (name, where) in new:
            text = ifcopenshell.api.root.create_entity(ifc_file, ifc_class="IfcAnnotation", predefined_type="TEXT")
            text.Name, text.Description = name, where
            item = ifc_file.createIfcTextLiteralWithExtent(
                literal,
                ifc_file.createIfcAxis2Placement3D(ifc_file.createIfcCartesianPoint((0.0, 0.0, 0.0))),
                "RIGHT",
                ifc_file.createIfcPlanarExtent(0.0, 0.0),
                "center",
            )
            rep = ifc_file.createIfcShapeRepresentation(context, "Annotation", "Annotation2D", [item])
            ifcopenshell.api.geometry.assign_representation(ifc_file, product=text, representation=rep)
            m = np.eye(4)
            m[:3, 3] = (x, y, floor)
            m = _to_project(m)
            m[:3, 3] /= unit
            ifcopenshell.api.geometry.edit_object_placement(ifc_file, product=text, matrix=m, is_si=False)
            ifcopenshell.api.drawing.assign_product(ifc_file, relating_product=plan, related_object=text)
            style = {"Classes": "large fill-bg"} if kind == LETTER else {"Classes": "small", "Symbol": "number-tag"}
            _edit_pset(ifc_file, text, "EPset_Annotation", style)
            made.append(text)
        ifcopenshell.api.group.assign_group(ifc_file, products=made, group=tool.Drawing.get_drawing_group(plan))


def _safe(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|{}\[\];`~]', "-", name)


def _svg_size_mm(path: str) -> tuple[float, float]:
    root = ET.parse(path).getroot()
    conv = sheeter.SheetBuilder().convert_to_mm
    return conv(root.attrib["width"]), conv(root.attrib["height"])


def sheets_of_views(ifc_file) -> dict[str, list]:
    """{location of a drawing or list: [(sheet, its reference)]}"""
    out = {}
    for sheet in ifc_file.by_type("IfcDocumentInformation"):
        if sheet.Scope == "SHEET":
            for r in tool.Drawing.get_document_references(sheet):
                if tool.Drawing.get_reference_description(r) in ("DRAWING", "REFERENCE"):
                    out.setdefault(r.Location, []).append((sheet, r))
    return out


def take_off(sheet, references: list) -> None:
    from bonsai.bim.module.sheet_view import placement

    path = placement.layout_path(sheet)
    ids = {str(r.id()) for r in references}
    if path and os.path.exists(path):
        ET.register_namespace("", "http://www.w3.org/2000/svg")
        ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
        tree = ET.parse(path)
        for g in [g for g in tree.getroot() if g.get("data-id") in ids]:
            tree.getroot().remove(g)
        tree.write(f"{path}.part", encoding="utf-8")
        os.replace(f"{path}.part", path)  # never half a layout
    for r in references:
        ifcopenshell.api.document.remove_reference(tool.Ifc.get(), reference=r)


class PlaceOnSheets(bpy.types.Operator, tool.Ifc.Operator):
    """Step 3: the rooms on sheets, a series for each group. What is on a sheet already stays where it is."""

    bl_idname = "bim.fork_rumsupp_sheets"
    bl_label = "Room Sheets (sheets)"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        self.ifc_file = ifc_file = tool.Ifc.get()
        notes = _job["notes"]
        series = {"KÖK/PENTRY" if g == "KÖK" else g: ids for g, ids in rooms.stored("Ark").items()}
        series = {g: [i for i in ids if self._is_sheet(i)] for g, ids in series.items()}
        ours = {i for ids in series.values() for i in ids}
        from bonsai.bim.module.uppstallning.sheets import list_and_choose

        used, touched, new_sheets = set(), set(), 0
        before = {d.id() for d in ifc_file.by_type("IfcDocumentInformation")}
        self._as_in_ifc(ours)
        for room in _job["rooms"]:
            key, label = room["key"], room["label"]
            series_key = f"{room['group']}|{key}" if room["own_sheet"] else room["group"]
            views = [v for v in _job["views"][key] if v[0] != "PLAN"] + _job["views"][key][:1]
            info = self._table(room)
            wanted = {}  # location -> (view name, drawing or None)
            for name, did in views:
                drawing = ifc_file.by_id(did)
                wanted[tool.Drawing.get_drawing_reference(drawing).Location] = (name, drawing)
            if info is not None:
                wanted[table_uri(key)] = ("LIST", None)
            placed = sheets_of_views(ifc_file)
            if info is None:
                for sheet, r in placed.pop(table_uri(key), []):
                    take_off(sheet, [r])
            # a room that was given another sheet name leaves the tool's sheet; a view the user moved to a sheet of
            # their own stays there
            mine = set(series.get(series_key, ()))
            for location in wanted:
                for sheet, r in list(placed.get(location, ())):
                    if sheet.id() in ours and sheet.id() not in mine:
                        take_off(sheet, [r])
                        placed[location].remove((sheet, r))
            missing = [loc for loc in wanted if not placed.get(loc)]
            on = [sheet for loc in wanted for sheet, _r in placed.get(loc, ())]
            for sheet in {s.id(): s for s in on}.values():
                self._new_sizes(sheet)
                touched.add(sheet.id())
            if missing:
                sizes = {loc: self._size(loc, wanted[loc][1]) for loc in missing}
                sides = [loc for loc in missing if wanted[loc][0] not in ("PLAN", "LIST")]
                plan = next((loc for loc in missing if wanted[loc][0] == "PLAN"), None)
                listed = next((loc for loc in missing if wanted[loc][0] == "LIST"), None)
                if plan is not None:
                    x, y, aw, _ah = self._area(None)
                    at, size = logic.block(
                        [sizes[loc] for loc in sides], sizes[plan], sizes[listed] if listed else None, aw
                    )
                    blocks = [([*sides, plan, *([listed] if listed else [])], at, size)]
                else:  # one more wall, or the list
                    blocks = [([loc], [(0.0, 0.0)], (sizes[loc][0], sizes[loc][1] + logic.TITLE)) for loc in missing]
                for locations, at, size in blocks:
                    prefer = [s.id() for s in on]
                    sheet, spot, is_new = self._find_place(series, series_key, room, size, prefer)
                    new_sheets += is_new
                    ours.add(sheet.id())
                    touched.add(sheet.id())
                    for loc, (dx, dy) in zip(locations, at):
                        w, h = sizes[loc]
                        middle = spot[0] + dx + w / 2, spot[1] + dy + h / 2
                        self._put(sheet, loc, wanted[loc][1], info, middle)
                    area = self._area(sheet)
                    if size[0] > area[2] + 0.1 or size[1] > area[3] + 0.1:
                        notes.append(
                            f"{label} does not fit on its sheet in 1:{_job['scale']:g} ({size[0]:.0f} x {size[1]:.0f} "
                            "mm): move the views yourself or choose another scale"
                        )
            for sheet, r in [sr for loc in wanted for sr in sheets_of_views(ifc_file).get(loc, ())]:
                used.add(sheet.id())
                name = wanted[r.Location][0]
                title = {"PLAN": label, "LIST": None}.get(name, f"VY {name}")
                if title and r.Name != title and (not r.Name or r.Name in self._old_titles(key)):
                    ifcopenshell.api.document.edit_reference(ifc_file, reference=r, attributes={"Name": title})
            self._remember_titles(key, label, views)
        rooms.store("Ark", {g: ids for g, ids in series.items() if ids})
        for i in touched:
            sheet = ifc_file.by_id(i)
            self._scale_field(sheet)
            if self._overlaps(sheet):
                number = tool.Drawing.get_sheet_identification(sheet)
                notes.append(f"Sheet {number}: views lie on each other after the update, move them in the Sheet View")
        list_and_choose([ifc_file.by_id(i) for i in (used - before or used)])
        _job["sheets"], _job["new_sheets"] = len(used), new_sheets

    def _as_in_ifc(self, ids) -> None:
        """Ctrl+Z takes back the IFC but not the layout files: views that are gone would take up room."""
        from bonsai.bim.module.sheet_view import placement

        for sheet in map(self.ifc_file.by_id, ids):
            try:
                placement.reconcile(sheet)
            except (OSError, ET.ParseError) as e:
                print(f"Room sheets: {placement.layout_path(sheet)}: {e}")

    def _is_sheet(self, i) -> bool:
        try:
            e = self.ifc_file.by_id(i)
        except RuntimeError:
            return False
        return e.is_a("IfcDocumentInformation") and e.Scope == "SHEET"

    # titles under the views: the room's name and VY A-B. One the user has written stays

    def _old_titles(self, key) -> set:
        return set((rooms.stored("Rum").get(key) or {}).get("titlar", ()))

    def _remember_titles(self, key, label, views) -> None:
        data = rooms.stored("Rum")
        data.setdefault(key, {})["titlar"] = sorted({label, *(f"VY {n}" for n, _d in views if n != "PLAN")})
        rooms.store("Rum", data)

    def _table(self, room):
        """The list's document, its file written. None when the room has none."""
        from bonsai.bim.module.type_legend.operator import _reference_document, refresh_sheet_sizes, write_svg

        if not room["rows"]:
            return None
        uri = table_uri(room["key"])
        text, _size = equipment.table(f"UTRUSTNING {room['label']}", _job["columns"], room["rows"])
        path = tool.Ifc.resolve_uri(uri)
        write_svg(path, text)
        info = _reference_document(self.ifc_file, uri)
        if info is None:
            drawing_core.add_document(tool.Ifc, tool.Drawing, "REFERENCE", uri=uri)
            info = _reference_document(self.ifc_file, uri)
        info.Name = f"Utrustning {room['label']}"
        refresh_sheet_sizes(self.ifc_file, uri, path)
        return info

    def _size(self, location: str, _drawing) -> tuple[float, float]:
        path = tool.Ifc.resolve_uri(location)
        return _svg_size_mm(path) if os.path.exists(path) else (60.0, 60.0)

    def _new_sizes(self, sheet) -> None:
        try:
            sheeter.SheetBuilder().update_sheet_drawing_sizes(sheet)
        except (RuntimeError, OSError, AttributeError, ET.ParseError):
            pass  # a view on the sheet that no longer exists: Bonsai says so when the sheet is made

    def _area(self, sheet) -> tuple[float, float, float, float]:
        """(x, y, width, height) for rooms: left of the column with notes and title block, over the scale bar."""
        from bonsai.bim.module.sheet_view import placement
        from bonsai.bim.module.uppstallning import layout

        (sw, sh), (ox, oy), (aw, ah) = layout.SHEET, layout.ORIGIN, layout.AREA
        if sheet is not None:
            try:
                w, h, _titleblock, _entries = placement.read_layout(placement.layout_path(sheet))
                aw, ah = aw + w - sw, ah + h - sh
            except (OSError, ET.ParseError):
                pass
        return ox + 6.0, oy + 6.0, aw - 12.0, ah - 6.0

    def _boxes(self, sheet) -> list[tuple]:
        from bonsai.bim.module.sheet_view import placement

        try:
            _w, _h, _titleblock, entries = placement.read_layout(placement.layout_path(sheet))
        except (OSError, ET.ParseError):
            return []
        return [(e.x, e.y, e.width, e.height + (logic.TITLE if e.kind == "drawing" else 0.0)) for e in entries]

    def _overlaps(self, sheet) -> bool:
        boxes = [(x, y, w, h - logic.TITLE) for x, y, w, h in self._boxes(sheet)]
        for i, (x, y, w, h) in enumerate(boxes):
            for x2, y2, w2, h2 in boxes[i + 1 :]:
                if min(x + w, x2 + w2) - max(x, x2) > 1.0 and min(y + h, y2 + h2) - max(y, y2) > 1.0:
                    return True
        return False

    def _find_place(self, series, series_key, room, size, prefer) -> tuple:
        """(sheet, (x, y), it is new)"""
        ids = series.setdefault(series_key, [])
        for i in sorted(ids, key=lambda i: i not in prefer):
            sheet = self.ifc_file.by_id(i)
            spot = logic.free_spot(size, self._boxes(sheet), self._area(sheet))
            if spot is not None:
                return sheet, spot, False
        from bonsai.bim.module.uppstallning import sheets

        sheet = sheets.new_sheet(self._number(series, room["group"]), room["group"], TITLE_BLOCK, _job["scale"])
        ids.append(sheet.id())
        return sheet, self._area(sheet)[:2], True

    def _number(self, series, group: str) -> str:
        """A-46-4-101 ...: 2 for wet rooms, 3 kitchens, 4 laundries, 5 and up for names of the user's own."""
        numbers = {
            tool.Drawing.get_sheet_identification(d) or ""
            for d in self.ifc_file.by_type("IfcDocumentInformation")
            if d.Scope == "SHEET"
        }
        base, hundred = "A-46-4-", logic.SERIES.get(group)
        if hundred is None:
            mine, others = set(), set()
            for name, ids in series.items():
                for i in ids:
                    n = re.fullmatch(re.escape(base) + r"(\d+)\d\d", tool.Drawing.get_sheet_identification(self.ifc_file.by_id(i)) or "")  # fmt: skip
                    if n:
                        (mine if name.split("|")[0] == group else others).add(int(n.group(1)))
            hundred = min(mine, default=next(h for h in range(5, 1000) if h not in others))
        n = 1
        while f"{base}{hundred}{n:02d}" in numbers:
            n += 1
        return f"{base}{hundred}{n:02d}"

    def _put(self, sheet, location, drawing, info, middle) -> None:
        from bonsai.bim.module.sheet_view import placement
        from bonsai.bim.module.uppstallning import sheets

        if drawing is None:
            sheets.put_on(sheet, info, location, middle)
            return
        references = tool.Drawing.get_document_references(sheet)
        reference = ifcopenshell.api.document.add_reference(self.ifc_file, information=sheet)
        # after the last view: the equipment lists show no number, so they must not leave a gap in those of the views
        views = [r for r in references if tool.Drawing.get_reference_description(r) == "DRAWING"]
        last = max((int(i) for r in views if (i := str(r[1] or "")).isdigit()), default=0)
        attributes = tool.Drawing.generate_reference_attributes(
            reference, Identification=str(last + 1), Location=location, Description="DRAWING"
        )
        ifcopenshell.api.document.edit_reference(self.ifc_file, reference=reference, attributes=attributes)
        sheeter.SheetBuilder().add_drawing(reference, drawing, sheet)
        placement.move_in_layout(placement.layout_path(sheet), {reference.id(): middle})

    def _scale_field(self, sheet) -> None:
        """Skala in the title block: that of the views, unless the user has written something else there."""
        from bonsai.bim.module.sheet_view import title_block

        scales = Counter()
        locations = {r.Location for r in tool.Drawing.get_document_references(sheet)}
        for d in self.ifc_file.by_type("IfcAnnotation"):
            if d.ObjectType == "DRAWING" and (r := tool.Drawing.get_drawing_reference(d)) and r.Location in locations:
                scales[ifcopenshell.util.element.get_pset(d, "EPset_Drawing", "HumanScale")] += 1
        values = title_block.sheet_values(sheet)
        text = ", ".join(s for s, _n in scales.most_common() if s)
        if text and re.fullmatch(r"1:\d+(, 1:\d+)*", values.get("Skala") or "1:1"):
            title_block.store(sheet, {}, {**values, "Skala": text})


def with_number_symbol() -> None:
    """The project's own copy of the symbols, made before the ring for the numbers existed, gets that ring."""
    from pathlib import Path

    ours = Path(tool.Blender.get_data_dir_path(Path("assets") / "symbols.svg")).read_text(encoding="utf-8")
    ring = re.search(r'[ \t]*<g id="number-tag">.*?</g>\n', ours, re.DOTALL).group()
    path = tool.Ifc.resolve_uri(tool.Drawing.get_default_drawing_resource_path("Symbols"))
    if not path or not os.path.exists(path):
        return  # copied with the ring in it when the first drawing is made
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if 'id="number-tag"' not in text and "</svg>" in text:
        head, tail = text.rsplit("</svg>", 1)
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"{head}{ring}</svg>{tail}")


def make(context, chosen: list, choices: dict) -> tuple[int, int, int, list[str]]:
    """(rooms, sheets, new sheets, what the user should know). chosen: rooms.Room"""
    notes, measured = [], []
    for room in chosen:
        try:
            found = rooms.measure(room)
        except Exception as e:  # one odd room must not stop the others
            print(f"Room sheets, {room.label}: {e!r}")
            found = None
        if found is None:
            notes.append(f"{room.label}: no shape to draw, left out")
            continue
        if not found["sides"]:
            notes.append(f"{room.label}: no side is 300 mm or longer, left out")
            continue
        about = rooms.stored("Rum").get(room.key) or {}
        found["group"] = about.get("grupp") or logic.group_of(room.label)
        found["own_sheet"] = bool(about.get("eget"))
        found["rows"] = []
        measured.append(found)
    if not measured:
        return 0, 0, 0, notes
    columns = choices.get("kolumner") or equipment.DEFAULT
    if choices.get("lista", True):
        pieces, problems = equipment.pieces(
            [r["poly"].bounds for r in measured], choices.get("lankar", True), choices.get("losa"), choices.get("ljus")
        )
        notes += problems
        for room in measured:
            room["rows"] = equipment.rows(equipment.in_room(room, pieces), columns)
    props = tool.Drawing.get_document_props()
    active = props.active_drawing_id
    wm = context.window_manager
    _job.clear()
    _job.update(rooms=measured, notes=notes, scale=float(choices.get("skala", 50)), columns=columns)
    try:
        with_number_symbol()
        bpy.ops.bim.fork_rumsupp_build()
        bpy.ops.bim.load_drawings()
        views = [did for made in _job["views"].values() for _name, did in made]
        wm.progress_begin(0, len(views))
        try:
            for n, did in enumerate(views):
                wm.progress_update(n)
                bpy.ops.bim.activate_drawing(drawing=did, should_view_from_camera=False)
                bpy.ops.bim.create_drawing()
        finally:
            wm.progress_end()
        bpy.ops.bim.load_sheets()
        bpy.ops.bim.fork_rumsupp_sheets()
        if active in {d.id() for d in tool.Ifc.get().by_type("IfcAnnotation")}:  # not one that was just removed
            bpy.ops.bim.activate_drawing(drawing=active, should_view_from_camera=False)
        else:
            bpy.ops.bim.activate_model()
        return len(measured), _job["sheets"], _job["new_sheets"], list(dict.fromkeys(notes))
    finally:
        _job.clear()
