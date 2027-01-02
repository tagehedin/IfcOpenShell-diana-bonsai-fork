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
"""Stairs on sheets: a section through the whole shaft and a plan of every storey, with the flights' numbers, steps,
measures and heights (fork, Martin 2027-01-02). Made in the same three steps as the sheets of rooms, and updated in the
same way: what somebody has moved, drawn or written stays."""

from __future__ import annotations

import os
import re

import bpy
import ifcopenshell.util.element as ue
import numpy as np

import bonsai.core.drawing as drawing_core
import bonsai.tool as tool
from bonsai.bim.module.cad2 import crop, layer_colours
from bonsai.bim.module.rumsuppstallning import notes, rooms
from bonsai.bim.module.rumsuppstallning import operator as sheets_of_rooms
from bonsai.bim.module.rumsuppstallning.marks import Note
from bonsai.bim.module.stair_sheets import gather, logic

NAME = notes.NAMES[1]
GROUP = "TRAPPOR, HANDLEDARE OCH RÄCKEN"  # what its sheets are called
GREY = "#c0c0c0"  # what is cut
MAIN = "SEKTION"  # the view that the plans stand beside
_listed: list[dict] = []  # the shafts that the window shows


def find(with_links: bool = True) -> tuple[list[dict], list[str]]:
    """([{"stairs", "flights", "key", "label"}], what could not be read), from the first shaft to the last"""
    found, problems = gather.stairs(with_links)
    out = []
    views = {ue.get_pset(d, rooms.PSET, "Rum") for d in tool.Ifc.get().by_type("IfcAnnotation") if d.ObjectType == "DRAWING"}  # fmt: skip
    for n, shaft in enumerate(logic.shafts(found), 1):
        flights = logic.numbered(shaft)
        # the key is a stair's: that of any of them, when the lowest one was taken away or another was put under it
        key = next((s.key for s in shaft if s.key in views), shaft[0].key)
        names = list(dict.fromkeys(s.name for s in shaft if s.name))
        name = names[0] if len(names) == 1 else f"{names[0]}–{names[-1]}" if names else f"T{n:02d}"
        out.append({"stairs": shaft, "flights": flights, "key": key, "name": name, "sheet": key in views})
    return out, problems


def _views(shaft: dict, scale: float) -> None:
    """Adds what the sheet maker needs: the views with their notes, label, group."""
    from bonsai.bim.module.drawing import level_mark

    k = scale / 1000
    stairs, flights = shaft["stairs"], shaft["flights"]
    landings = [one for s in stairs for one in s.landings]
    room = gather.room_at(flights)
    frame = logic.frame_of(flights)
    size = logic.place(frame, flights, landings, room[0] if room else None)
    shaft["label"] = " ".join(x for x in (shaft["name"], (room[1] if room else "").upper()) if x)
    low, high = min(f.run.foot for f in flights), max(f.run.top for f in flights)
    ground = [b for s in stairs for b in (s.bounds,)]
    bounds = tuple(f(b[i] for b in ground) for i, f in enumerate((min, min, max, max)))
    rails = gather.rails(bounds, low, high)
    own = rooms.own_storeys()
    reached = [(z, s.Name or "", s) for z, s in own if low - logic.FLOOR < z < high + logic.FLOOR]
    views = [_section(shaft, frame, size, reached, (low, high), own, scale, level_mark)]
    frame = logic.plan_frame(flights, _across(reached))
    w, h = logic.place(frame, flights, landings, room[0] if room else None)
    for f in flights:
        if f.way:
            b = 1 if f.way == "X" else 0
            others = [o for o in flights if o.way == f.way and abs(o.box[b] - f.box[b]) > 0.3]
            far = not others or f.box[b] > np.mean([o.box[b] for o in others])
            f.rails = logic.rail_ends(frame, f, rails, f.box[b + 2] if far else f.box[b])
    ends = {}  # {storey: how far down its plan looks}, where a stair only arrives
    for z, name, storey in reversed(reached):  # the highest at the top of the sheet
        here = [s for s in stairs if abs(s.foot - z) < logic.FLOOR]
        below = [s for s in stairs if abs(s.top - z) < logic.FLOOR]
        if not here and not below:
            continue
        shown = here or below
        if not here:
            ends[storey.GlobalId] = min(s.foot for s in below) - 0.1
        mine = [f for s in shown for f in s.flights]
        mine = mine if here else [max(mine, key=lambda f: f.run.top)]
        number = logic.landing_name(shown[0].storey or name)
        size = w / k, h / k
        around = logic.AROUND / k
        written = logic.plan_notes((w, h, k), mine, [one for s in shown for one in s.landings], number, not here)
        doors = _doors(frame, (w, h), z, k)
        edge = (-around, -around, size[0] + around, size[1] + around)
        box, lines, picture = notes._finished(storey.GlobalId, written, size, edge, (around + 1.0,) * 4, k)
        m = np.eye(4)
        m[:2, 0], m[:2, 1] = frame.u, frame.v
        m[:2, 3] = frame.world((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        view = notes.View(storey.GlobalId, m, box, lines, 0.0, picture, [*written, *doors], flat=True)
        views.append(view)
    shaft |= {
        "views": views,
        "titles": {s.GlobalId: n for _z, n, s in reached} | {MAIN: shaft["label"]},
        "storeys": {s.GlobalId: s.id() for _z, _n, s in reached},
        "ends": ends,
        "group": GROUP,
        "own_sheet": False,
        "rows": [],
    }


def _across(reached: list[tuple]) -> np.ndarray:
    """What is to the right in the storeys' own plans."""
    for _z, _name, storey in reached:
        if (plan := sheets_of_rooms._model_plan(tool.Ifc.get(), storey)) is not None:
            axis = np.array(sheets_of_rooms._camera(plan).matrix_world)[:2, 0]
            if np.linalg.norm(axis) > 0.5:
                return axis / np.linalg.norm(axis)
    return np.array((1.0, 0.0))


def _section(shaft, frame, size, reached, heights, own, scale: float, level_mark) -> notes.View:
    k = scale / 1000
    (w, h), (low, high) = size, heights
    above = next((z for z, _s in own if z > high + 1.0), None)
    top = min(high + logic.OVER, above + 0.3 if above is not None else np.inf)
    line = lambda name: level_mark.width(name) if level_mark.is_used() else 35.0
    written = logic.section_notes((w, k, low), frame, shaft["stairs"], shaft["flights"], reached, line)
    around = logic.AROUND / k
    paper = w / k, (top - low) / k
    edge = (-around, -logic.FLOOR / k, paper[0] + around, paper[1])
    least = (around + 1.0, logic.FLOOR / k + 1.0, around + 1.0, 1.0)
    box, lines, picture = notes._finished(MAIN, written, paper, edge, least, k)
    first = shaft["flights"][0]
    cut = (first.box[1] + first.box[3]) / 2 if first.way == "X" else h / 2
    m = np.eye(4)
    m[:2, 0], m[:3, 1], m[:3, 2] = frame.u, (0, 0, 1), (*-frame.v, 0)
    m[:2, 3] = frame.world((box[0] + box[2]) / 2, cut)
    m[2, 3] = low + (box[1] + box[3]) / 2
    return notes.View(MAIN, m, box, lines, h - cut + logic.BEHIND, picture, written, flat=False)


def _doors(frame, size: tuple, level: float, k: float) -> list[Note]:
    """The marks of the doors into the stairwell, on the side they open to."""
    from bonsai.bim.module.rumsuppstallning import equipment

    w, h = size
    corners = np.array([frame.world(x, y) for x in (0, w) for y in (0, h)])
    out = []
    for door in equipment.doors([(*corners.min(0), *corners.max(0))], False):
        if not door.has_mark or not level - 0.3 < door.matrix[2, 3] < level + 0.5:
            continue
        x, y = frame.to(door.matrix[:2, 3] + door.matrix[:2, 0] * door.width / 2)[0]
        if not (-0.45 < x < w + 0.45 and -0.45 < y < h + 0.45):
            continue
        axes = np.stack((frame.u, frame.v))
        way, along = axes @ door.matrix[:2, 1], axes @ door.matrix[:2, 0]
        off = door.faces[1] / k + 2.7
        at = x / k + way[0] * off, y / k + way[1] * off
        if not (0 < at[0] < w / k and 0 < at[1] < h / k):  # it opens out of the stairwell
            off = door.faces[0] / k - 2.7
            at = x / k + way[0] * off, y / k + way[1] * off
        angle = float(np.degrees(np.arctan2(along[1], along[0])))
        angle = (angle + 90.0 - 1e-3) % 180.0 - 90.0 + 1e-3
        out.append(Note("DOOR", [at], "{{type.Tag}}", [door], turned=angle))
    return out


class BuildStairViews(bpy.types.Operator, tool.Ifc.Operator):
    """Step 1: the section and the plans with what is written on them, in IFC."""

    bl_idname = "bim.fork_stair_views"
    bl_label = "Stair Sheets (views)"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        job = sheets_of_rooms._job
        job["views"] = {}
        for shaft in job["rooms"]:
            key = shaft["key"]
            existing = sheets_of_rooms.views_of(ifc_file, key)
            made = []
            for view in shaft["views"]:
                drawing = existing.pop(view.name, None)
                what = MAIN if view.name == MAIN else shaft["titles"][view.name]
                if drawing is None:
                    drawing = self._new(ifc_file, shaft, view)
                    sheets_of_rooms._edit_pset(ifc_file, drawing, rooms.PSET, {"Rum": key, "Vy": view.name})
                sheets_of_rooms._rename(drawing, sheets_of_rooms._safe(f"{NAME.upper()} {shaft['name']} {what}"))
                if view.flat:  # cut where it is cut: as the storey's own plan, or where somebody has put it since
                    at = float(sheets_of_rooms._camera(drawing).matrix_world.translation.z)
                    view.matrix[2, 3] = at
                    if view.name in shaft["ends"]:
                        view.depth = at - shaft["ends"][view.name]
                kept = sheets_of_rooms._set_camera(ifc_file, drawing, view, job["scale"])
                if kept:
                    job["notes"].append(f"{drawing.Name}: your own {' and '.join(kept)} kept")
                properties = {crop.PLAIN_COLOUR: GREY}
                if view.flat:
                    properties["WholeStairs"] = True
                sheets_of_rooms._edit_pset(ifc_file, drawing, "EPset_Drawing", properties)
                layer_colours.set_shown(ifc_file, drawing, False)
                notes.write(ifc_file, drawing, view, job["scale"], sheets_of_rooms._in_drawing(drawing), NAME)
                made.append((view.name, drawing.id()))
            for name, gone in existing.items():  # a storey that the stair doesn't reach any more
                if sheets_of_rooms._has_own_annotations(gone):
                    job["notes"].append(
                        f"{gone.Name}: the stair no longer reaches it, kept because you have drawn on it"
                    )
                    continue
                location = tool.Drawing.get_drawing_reference(gone).Location
                for sheet, r in sheets_of_rooms.sheets_of_views(ifc_file).get(location, ()):
                    sheets_of_rooms.take_off(sheet, [r])
                drawing_core.remove_drawing(tool.Ifc, tool.Drawing, drawing=gone)
            job["views"][key] = made

    def _new(self, ifc_file, shaft, view):
        if not view.flat:
            return sheets_of_rooms._new_drawing(ifc_file, "SECTION_VIEW", "NORTH")
        storey = ifc_file.by_id(shaft["storeys"][view.name])
        model = sheets_of_rooms._model_plan(ifc_file, storey)
        if model is not None:
            return sheets_of_rooms.duplicate_model_plan(ifc_file, model)
        return sheets_of_rooms._new_drawing(ifc_file, "PLAN_VIEW", storey.id())


class PlaceStairSheets(sheets_of_rooms.PlaceOnSheets):
    """Step 3: each shaft on a sheet, A-45-4-501 and up. What is on a sheet already stays where it is."""

    bl_idname = "bim.fork_stair_place"
    bl_label = "Stair Sheets (sheets)"
    bl_options = {"INTERNAL"}

    MAIN = MAIN

    def _title(self, room, name: str) -> str | None:
        return room["titles"].get(name)

    def _arrange(self, main, sides: list, listed, area: tuple, names: list) -> tuple:
        return logic.stack(main, sides, (area[2], area[3]))

    def _letters(self, sheet_ids) -> None:
        pass  # nothing here has letters

    def _execute(self, context):
        self.before = {d.id() for d in tool.Ifc.get().by_type("IfcDocumentInformation") if d.Scope == "SHEET"}
        super()._execute(context)

    def _find_place(self, series, series_key, room, size, prefer) -> tuple:
        """Stairs that are made together may share a sheet. One that was there before gets nothing new, except the
        views of its own stairs: it may have been sent out."""
        ids = series.get(series_key, [])
        finished = [i for i in ids if i in self.before and i not in prefer]
        series[series_key] = [i for i in ids if i not in finished]
        found = super()._find_place(series, series_key, room, size, prefer)
        series[series_key] = finished + series[series_key]
        return found

    def _paper(self, room) -> str:
        from bonsai.bim.module.uppstallning import sheets

        return sheets.title_block_for("STAIRS", "")

    def _number(self, series, group: str) -> str:
        there = {tool.Drawing.get_sheet_identification(d) for d in self.ifc_file.by_type("IfcDocumentInformation") if d.Scope == "SHEET"}  # fmt: skip
        return next(n for i in range(501, 10000) if (n := f"A-45-4-{i}") not in there)


class MakeStairSheets(bpy.types.Operator):
    bl_idname = "bim.fork_stair_sheets"
    bl_label = "Stair Sheets"
    bl_description = (
        "A section through the whole stairwell and a plan of every storey, with the numbers, steps and measures of the "
        "flights and the heights of landings and floors, on sheets. Press again to update: what you moved, drew or wrote "
        "stays"
    )
    bl_options = {"REGISTER", "UNDO"}

    selected: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})
    ticks: bpy.props.BoolVectorProperty(name="Stairs", size=32, options={"SKIP_SAVE"})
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
        _listed[:], _problems = find()
        if not _listed:
            self.report({"INFO"}, "There are no stairs yet")
            return {"CANCELLED"}
        self.scale = rooms.stored("Trappor").get("skala") or "50"
        if self.selected:
            return self.execute(context)
        sheets = any(s["sheet"] for s in _listed)
        self.ticks = [i < len(_listed) and (_listed[i]["sheet"] or not sheets) for i in range(32)]
        return context.window_manager.invoke_props_dialog(self, width=320, confirm_text="Make Sheets")

    def draw(self, context):
        column = self.layout.column(align=True)
        for i, shaft in enumerate(_listed[:32]):
            row = column.row(align=True)
            row.prop(self, "ticks", index=i, text="")
            split = row.split(factor=0.45)
            split.label(text=shaft["name"])
            flights = len(shaft["flights"])
            split.label(text=f"{flights} flight{'s' * (flights > 1)}" + (", has a sheet" if shaft["sheet"] else ""))
        if len(_listed) > 32:
            column.label(text=f"{len(_listed) - 32} more: select them and use Stair Sheet on the card")
        self.layout.prop(self, "scale")

    def execute(self, context):
        from bonsai.bim.module.simple import sheet_menu

        found, problems = find()
        if self.selected:
            picked = {e.GlobalId for o in context.selected_objects if (e := tool.Ifc.get_entity(o)) is not None}
            picked |= {w.GlobalId for o in context.selected_objects if (e := tool.Ifc.get_entity(o)) is not None and (w := ue.get_aggregate(e))}  # fmt: skip
            chosen = [s for s in found if picked & {x.key for x in s["stairs"]}]
        else:
            names = {s["key"] for s, tick in zip(_listed, self.ticks) if tick}
            chosen = [s for s in found if s["key"] in names]
        if not chosen:
            self.report({"ERROR"}, "Select a stair" if self.selected else "Tick the stairs to make sheets for")
            return {"CANCELLED"}
        scale = float(self.scale)
        for shaft in chosen:
            _views(shaft, scale)
        bpy.ops.bim.fork_stair_choices(scale=self.scale)
        job = {"rooms": chosen, "notes": problems, "scale": scale}
        try:
            done, on, new, told = sheets_of_rooms.carry_out(
                context, job, bpy.ops.bim.fork_stair_views, bpy.ops.bim.fork_stair_place
            )
        except RuntimeError as e:
            locked = re.search(r"PermissionError: .*?'(.+?)'", str(e))
            if not locked:
                raise
            name = os.path.basename(locked[1].replace("\\\\", "/").replace("\\", "/"))
            self.report({"ERROR"}, f"{name} is open in another program. Close it and make the sheets again")
            return {"FINISHED"}
        for note in told:
            print(f"Stair sheets: {note}")
        text = f"{done} stair{'s' * (done > 1)} on {on} sheet{'s' * (on > 1)} ({new} new)"
        sheet_menu.show_chosen(context)
        self.report({"WARNING"} if told else {"INFO"}, text + (f". {told[0]}" if told else ""))
        return {"FINISHED"}


class StoreStairChoices(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_stair_choices"
    bl_label = "Store Stair Sheet Choices"
    bl_options = {"INTERNAL"}

    scale: bpy.props.StringProperty()
    what: bpy.props.StringProperty(default="Trappor")

    def _execute(self, context):
        rooms.store(self.what, {"skala": self.scale})
