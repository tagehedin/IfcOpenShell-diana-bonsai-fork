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
"""Balconies on a sheet: a figure of each type with its measures, a section through each kind of railing, and how many
there are (fork, Martin 2027-01-02). A balcony is a room outdoors: its name is its type, and the plans show that and its
area. Those without a room get one. Made in the same steps as the sheets of rooms, and updated in the same way."""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element as ue
import ifcopenshell.util.unit
import numpy as np

import bonsai.core.drawing as drawing_core
import bonsai.tool as tool
from bonsai.bim.module.balcony_sheets import gather, logic
from bonsai.bim.module.cad2 import drawing_trim, layer_colours
from bonsai.bim.module.rooms import rooms_core as rc
from bonsai.bim.module.rumsuppstallning import notes, rooms
from bonsai.bim.module.rumsuppstallning import operator as sheets_of_rooms
from bonsai.bim.module.rumsuppstallning.marks import Note

NAME = notes.NAMES[2]
GROUP = "BALKONGER"  # what its sheet is called
KEY = "BALKONGER"
SECTION = "Principsektion"  # how the names of the sections through railings begin
LEFT_OUT = ("IfcDoor", "IfcWindow", "IfcFurnishingElement")
GIVEN = " (ny)"  # while views get new names: two types may change names with each other
HEIGHT = 2.5  # metres of a balcony's room
_found: list[logic.Kind] = []  # what the window shows
_rooms: dict = {}  # what MakeBalconyRooms is to do


# ---------------------------------------------------------------- the rooms


def make_rooms(ifc_file, kinds: list[logic.Kind]) -> list:
    """Each balcony's room: its type as its name, and its area. One that has got another edge since is made again.
    Returns the rooms that were made or changed."""
    from bonsai.bim.module.rooms import operator as rooms_operator

    changed = []
    for kind in kinds:
        for one in kind.places:
            outline, floor = gather.in_project(one.outline, one.floor)
            is_new = one.space is None
            if is_new:
                one.space = rooms_operator.make_room(ifc_file, one.storey, outline, floor, HEIGHT, outdoors=True)
            elif not one.laid and (solid := rc.get_body_extrusion(one.space)) is not None:
                rc.replace_extrusion_outline(ifc_file, one.space, solid, outline)
            if is_new or not one.laid:
                _write_size(ifc_file, one.space, outline)
                text = ifc_file.createIfcText(gather.text_of(one.outline))
                sheets_of_rooms._edit_pset(ifc_file, one.space, gather.PSET, {"Kontur": text})
            elif one.name == kind.name:
                continue
            if is_new:
                one.space.Name, one.space.LongName = None, kind.name
            elif getattr(one.space, "LongName", None) or not one.space.Name:
                one.space.LongName = kind.name
            else:
                one.space.Name = kind.name
            one.name, one.laid = kind.name, True
            changed.append(one.space)
    if changed:
        rooms_operator.rename_space_objects(changed)
        rooms_operator.refresh_space_objects(changed)
        tool.Spatial.import_spatial_decomposition()
    return changed


def rooms_on(storey) -> list[logic.Balcony]:
    """The balconies of a storey that have no room yet get one, for Place Rooms."""
    places, _told = gather.find()
    kinds, _odd = logic.kinds(places)
    for kind in kinds:
        kind.places = [p for p in kind.places if p.space is None and p.storey == storey]
    make_rooms(tool.Ifc.get(), kinds)
    return [p for kind in kinds for p in kind.places]


class MakeBalconyRooms(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_balcony_rooms"
    bl_label = "Rooms of Balconies"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        for old, new in _rooms["renamed"].items():
            for view in sheets_of_rooms.views_of(ifc_file, KEY).values():
                if ue.get_pset(view, rooms.PSET, "Vy") == old:
                    sheets_of_rooms._edit_pset(ifc_file, view, rooms.PSET, {"Vy": f"{new}{GIVEN}"})
        for view in sheets_of_rooms.views_of(ifc_file, KEY).values():
            if (name := ue.get_pset(view, rooms.PSET, "Vy") or "").endswith(GIVEN):
                sheets_of_rooms._edit_pset(ifc_file, view, rooms.PSET, {"Vy": name.removesuffix(GIVEN)})
        _rooms["changed"] = len(make_rooms(ifc_file, _rooms["kinds"]))


def _write_size(ifc_file, space, outline) -> None:
    length = rc.unit_scale(ifc_file)
    area = ifcopenshell.util.unit.calculate_unit_scale(ifc_file, "AREAUNIT")
    there = ue.get_pset(space, rc.QTO)
    qto = ifc_file.by_id(there["id"]) if there else ifcopenshell.api.pset.add_qto(ifc_file, product=space, name=rc.QTO)
    sizes = {"NetFloorArea": round(round(outline.area, 2) / area, 6), "NetPerimeter": round(outline.length / length, 4)}
    ifcopenshell.api.pset.edit_qto(ifc_file, qto=qto, properties=sizes)


# ---------------------------------------------------------------- the views


def _views(kinds: list[logic.Kind], scale: float) -> dict:
    """What the sheet maker needs: a room, whose views are the types."""
    k = scale / 1000
    views, rows, titles, storeys, cuts = [], {}, {}, {}, {}
    for kind in kinds:
        one = kind.first = _to_draw(kind)
        reach, _high = gather.reach_of(one)
        view = _figure(kind.name, one, reach, k)
        views.append(view)
        rows[kind.name], titles[kind.name] = logic.row_of(kind.name), kind.name.upper()
        storeys[kind.name] = one.storey.id()
        cuts[kind.name] = one
    drawn: dict[str, logic.Kind] = {}
    for kind in kinds:
        if kind.first.rails and kind.first.length > 0.8:
            best = drawn.get(kind.first.railing)
            if best is None or kind.first.depth > best.first.depth:
                drawn[kind.first.railing] = kind
    from bonsai.bim.module.uppstallning import drawing

    short = logic.short_names([r for r in drawn if r], 90.0, lambda text: drawing.measure(text, 5.0))
    for railing, kind in drawn.items():
        name = f"{SECTION} {railing or 'räcke'}"
        views.append(_section(name, kind.first))
        said = short.get(railing, "räcke")
        rows[name], titles[name] = (None, ""), f"{SECTION} {said[:1].lower()}{said[1:]}, 1:{logic.SCALE}"
    total = sum(len(kind.places) for kind in kinds)
    return {
        "key": KEY,
        "label": "Balconies",
        "views": views,
        "rows_of": rows,
        "titles": titles,
        "storeys": storeys,
        "cuts": cuts,
        "group": GROUP,
        "own_sheet": False,
        "rows": [*((kind.name, str(len(kind.places))) for kind in kinds), ("Totalt antal:", str(total))],
    }


def _to_draw(kind: logic.Kind) -> logic.Balcony:
    """Of those that are alike, the one whose view there is already, else one on a storey that has a plan."""
    alike = [p for p in kind.places if kind.first.is_like(p)]
    view = sheets_of_rooms.views_of(tool.Ifc.get(), KEY).get(kind.name)
    drawn = ue.get_pset(view, rooms.PSET, "Balkong") if view is not None else None
    for one in alike:
        if drawn and one.space is not None and one.space.GlobalId == drawn:
            return one
    return next((p for p in alike if sheets_of_rooms._model_plan(tool.Ifc.get(), p.storey) is not None), alike[0])


def _figure(name: str, one: logic.Balcony, reach: float, k: float) -> notes.View:
    size = one.length / k, one.depth / k
    around = logic.AROUND / k
    written = logic.figure_notes(one, reach, k)
    edge = (-around, 0.02, size[0] + around, size[1] + around)  # without the face of the house: that is drawn by itself
    written.append(Note("LINE", [(0.0, 0.0), (size[0], 0.0)], name="huset"))
    box, lines, picture = notes._finished(name, written, size, edge, (around + 1.0, 1.0, around + 1.0, around + 1.0), k)
    m = np.eye(4)
    m[:2, 0], m[:2, 1] = one.u, one.v
    m[:2, 3] = one.world((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    return notes.View(name, m, box, lines, 0.0, picture, written, flat=True)


def _section(name: str, one: logic.Balcony) -> notes.View:
    k = logic.SCALE / 1000
    inner, outer, high = gather.front(one)
    edge = min(logic.INWARDS, one.depth - 0.1)
    wide = edge + max(outer, 0.0) + 0.05
    size = wide / k, (high + logic.OVER) / k
    written = logic.railing_notes(edge, high, inner, outer, k)
    lines = (0.0, -logic.BELOW / k, (edge + logic.OUTWARDS) / k, size[1])
    least = (1.0, logic.BELOW / k + 1.0, (edge + logic.OUTWARDS) / k - size[0] + 1.0, 1.0)
    box, crop, picture = notes._finished(name, written, size, lines, least, k)
    m = np.eye(4)
    m[:3, 0], m[:3, 1], m[:3, 2] = (*one.v, 0), (0, 0, 1), (*one.u, 0)
    m[:2, 3] = one.world(one.length / 2, one.depth - edge + (box[0] + box[2]) / 2)
    m[2, 3] = one.floor + (box[1] + box[3]) / 2
    deep = min(1.25, one.length / 2 - 0.25)  # as far as the next post, and not to the railing at the side
    return notes.View(name, m, box, crop, deep, picture, written)


class BuildBalconyViews(bpy.types.Operator, tool.Ifc.Operator):
    """Step 1: the figures and the sections with what is written on them, in IFC."""

    bl_idname = "bim.fork_balcony_views"
    bl_label = "Balcony Sheets (views)"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        job = sheets_of_rooms._job
        sheet = job["rooms"][0]
        existing = sheets_of_rooms.views_of(ifc_file, KEY)
        made = []
        for view in sheet["views"]:
            drawing = existing.pop(view.name, None)
            if drawing is None:
                drawing = self._new(ifc_file, sheet, view)
                sheets_of_rooms._edit_pset(ifc_file, drawing, rooms.PSET, {"Rum": KEY, "Vy": view.name})
            sheets_of_rooms._rename(drawing, sheets_of_rooms._safe(f"{NAME.upper()} {view.name}"))
            scale = job["scale"] if view.flat else logic.SCALE
            if view.flat:  # cut where it is cut: as the storey's own plan, or where somebody has put it since
                at = float(sheets_of_rooms._camera(drawing).matrix_world.translation.z)
                one = sheet["cuts"][view.name]
                view.matrix[2, 3], view.depth = at, at - one.floor + 0.3
                sheets_of_rooms._edit_pset(ifc_file, drawing, rooms.PSET, {"Balkong": one.space.GlobalId})
            kept = sheets_of_rooms._set_camera(ifc_file, drawing, view, scale)
            if kept:
                job["notes"].append(f"{drawing.Name}: your own {' and '.join(kept)} kept")
            layer_colours.set_shown(ifc_file, drawing, False)
            notes.write(ifc_file, drawing, view, scale, sheets_of_rooms._in_drawing(drawing), NAME)
            made.append((view.name, drawing.id()))
        for gone in existing.values():  # a type that there is no longer
            if sheets_of_rooms._has_own_annotations(gone):
                job["notes"].append(f"{gone.Name}: there is none left, kept because you have drawn on it")
                continue
            location = tool.Drawing.get_drawing_reference(gone).Location
            for paper, r in sheets_of_rooms.sheets_of_views(ifc_file).get(location, ()):
                sheets_of_rooms.take_off(paper, [r])
            drawing_core.remove_drawing(tool.Ifc, tool.Drawing, drawing=gone)
        job["views"] = {KEY: made}

    def _new(self, ifc_file, sheet, view):
        if not view.flat:
            return sheets_of_rooms._new_drawing(ifc_file, "SECTION_VIEW", "NORTH")
        storey = ifc_file.by_id(sheet["storeys"][view.name])
        model = sheets_of_rooms._model_plan(ifc_file, storey)
        if model is not None:
            drawing = sheets_of_rooms.duplicate_model_plan(ifc_file, model)
        else:
            drawing = sheets_of_rooms._new_drawing(ifc_file, "PLAN_VIEW", storey.id())
        if drawing_trim.is_editable(drawing):  # only the balcony itself
            parts = [p for p in drawing_trim.split_exclude(drawing_trim.exclude_of(drawing)) if p not in LEFT_OUT]
            sheets_of_rooms._edit_pset(ifc_file, drawing, "EPset_Drawing", {"Exclude": " + ".join((*parts, *LEFT_OUT))})
        return drawing


# ---------------------------------------------------------------- the sheet


def table(title: str, rows: list[tuple[str, str]]) -> tuple[str, tuple[float, float]]:
    """(how many there are of each type as SVG, its size in mm): the last row is the sum"""
    from bonsai.bim.module.uppstallning import drawing

    first = max(44.0, max(drawing.measure(name, 3.0) for name, _n in rows) + 6.0)
    edges = (0.4, 0.4 + first, 0.4 + first + 44.0)
    size = edges[2] + 0.4, 15.6 + 5.6 * len(rows) + 0.4
    page = drawing.Page(size)
    page.group("header")
    page.text(title, (edges[0] + edges[2]) / 2, 6.4, bold=True)
    page.group("table")
    for (a, b), word in zip(zip(edges, edges[1:]), ("TYP", "ANTAL")):
        page.text(word, (a + b) / 2, 14.0, bold=True)
    y = 15.6
    lines = [((edges[0], -10.2), (edges[2], -10.2)), ((edges[0], -y), (edges[2], -y))]
    for name, number in rows:
        y += 5.6
        page.text(name, edges[0] + 1.5, y - 1.7, "start")
        page.text(number, edges[1] + 1.5, y - 1.7, "start")
        lines.append(((edges[0], -y), (edges[2], -y)))
    lines.append(((edges[1], -10.2), (edges[1], -(y - 5.6))))
    page.lines(lines[:-2] + lines[-1:], 0, 0, drawing.MEDIUM)
    corners = [(edges[0], -0.4), (edges[2], -0.4), (edges[2], -y), (edges[0], -y)]
    page.lines(list(zip(corners, [*corners[1:], corners[0]])), 0, 0, 0.35)
    ET.indent(page.root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(page.root, encoding="unicode"), size


class PlaceBalconySheets(sheets_of_rooms.PlaceOnSheets):
    """Step 3: the sheet, A-45-4-101. What is on a sheet already stays where it is."""

    bl_idname = "bim.fork_balcony_place"
    bl_label = "Balcony Sheets (sheets)"
    bl_options = {"INTERNAL"}

    DETAILS = f"1:{logic.SCALE}"

    def _under(self, picture, under: float) -> float:
        return logic.title_under(picture)

    @property
    def MAIN(self) -> str:
        return sheets_of_rooms._job["rooms"][0]["views"][0].name

    def _title(self, room, name: str) -> str | None:
        return room["titles"].get(name)

    def _list(self, room) -> tuple[str, str]:
        return "Antal balkonger", table("ANTAL BALKONGER", room["rows"])[0]

    def _arrange(self, main, sides: list, listed, area: tuple, names: list) -> tuple:
        rows = sheets_of_rooms._job["rooms"][0]["rows_of"]
        return logic.arrange([main, *sides], [rows[n] for n in names], listed, (area[2], area[3]))

    def _letters(self, sheet_ids) -> None:
        pass  # nothing here has letters

    def _paper(self, room) -> str:
        from bonsai.bim.module.uppstallning import sheets

        return sheets.title_block_for("BALCONIES", "")

    def _number(self, series, group: str) -> str:
        there = {tool.Drawing.get_sheet_identification(d) for d in self.ifc_file.by_type("IfcDocumentInformation") if d.Scope == "SHEET"}  # fmt: skip
        return next(n for i in range(101, 10000) if (n := f"A-45-4-{i}") not in there)


class BalconyKind(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Type", description="What this type is called, on plans too. All of it get it")
    about: bpy.props.StringProperty()


class MakeBalconySheets(bpy.types.Operator):
    bl_idname = "bim.fork_balcony_sheets"
    bl_label = "Balcony Sheet"
    bl_description = (
        "Finds the balconies by their railings, gives each a room with its type and area, and makes a sheet with a figure "
        "of every type, a section through the railing and how many there are. Press again to update: what you moved, drew "
        "or wrote stays"
    )
    bl_options = {"REGISTER", "UNDO"}

    kinds: bpy.props.CollectionProperty(type=BalconyKind, options={"SKIP_SAVE"})
    scale: bpy.props.EnumProperty(
        name="Scale", items=[(s, f"1:{s}", "") for s in sheets_of_rooms.SCALES], default="50", options={"SKIP_SAVE"}
    )

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the IFC project first (drawings are stored next to it)")
            return False
        return True

    def invoke(self, context, event):
        places, _told = gather.find()
        _found[:], _odd = logic.kinds(places)
        if not _found:
            self.report({"INFO"}, "No balconies found: draw their railings first, with a door out to each")
            return {"CANCELLED"}
        self.scale = rooms.stored("Balkonger").get("skala") or "50"
        for kind in _found:
            row = self.kinds.add()
            row.name = kind.name
            n = len(kind.places)
            row.about = f"{kind.size}   {n} balcon{'ies' if n > 1 else 'y'}"
        return context.window_manager.invoke_props_dialog(self, width=340, confirm_text="Make Sheet")

    def draw(self, context):
        column = self.layout.column(align=True)
        for row in self.kinds:
            split = column.split(factor=0.45, align=True)
            split.prop(row, "name", text="")
            split.label(text=f"  {row.about}")
        self.layout.prop(self, "scale")

    def execute(self, context):
        from bonsai.bim.module.simple import sheet_menu

        places, told = gather.find()
        kinds, odd = logic.kinds(places)
        if not kinds:
            self.report({"ERROR"}, "No balconies found: draw their railings first, with a door out to each")
            return {"CANCELLED"}
        names = [row.name.strip() for row in self.kinds]
        renamed = {}
        if len(names) == len(kinds):
            if not all(names) or len({n.lower() for n in names}) < len(names):
                self.report({"ERROR"}, "Every type needs a name of its own")
                return {"CANCELLED"}
            renamed = {kind.name: name for kind, name in zip(kinds, names) if kind.name != name}
            for kind, name in zip(kinds, names):
                kind.name = name
            kinds.sort(key=lambda k: logic.natural(k.name))
        _rooms.clear()
        _rooms.update(kinds=kinds, renamed=renamed)
        bpy.ops.bim.fork_balcony_rooms()
        changed = _rooms.pop("changed", 0)
        _rooms.clear()
        scale = float(self.scale)
        bpy.ops.bim.fork_stair_choices(scale=self.scale, what="Balkonger")
        job = {"rooms": [_views(kinds, scale)], "notes": [*told, *odd], "scale": scale}
        try:
            _done, on, new, told = sheets_of_rooms.carry_out(
                context, job, bpy.ops.bim.fork_balcony_views, bpy.ops.bim.fork_balcony_place
            )
        except RuntimeError as e:
            locked = re.search(r"PermissionError: .*?'(.+?)'", str(e))
            if not locked:
                raise
            name = os.path.basename(locked[1].replace("\\\\", "/").replace("\\", "/"))
            self.report({"ERROR"}, f"{name} is open in another program. Close it and make the sheet again")
            return {"FINISHED"}
        for note in told:
            print(f"Balcony sheets: {note}")
        n, types = sum(len(k.places) for k in kinds), len(kinds)
        text = f"{n} balcon{'ies' if n > 1 else 'y'} of {types} type{'s' * (types > 1)} on {on} sheet{'s' * (on > 1)} ({new} new)"
        text += f", {changed} rooms made or renamed" if changed else ""
        sheet_menu.show_chosen(context)
        self.report({"WARNING"} if told else {"INFO"}, text + (f". {told[0]}" if told else ""))
        return {"FINISHED"}
