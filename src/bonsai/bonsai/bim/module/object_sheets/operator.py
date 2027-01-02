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

"""Anything that is chosen on a sheet: a plan, a view from the front and a section, with its measures, how steep it is, how
high it hangs and what it is made of (fork, Martin 2027-01-02). Made in the same steps as the sheets of rooms, and updated
in the same way: what has been moved, drawn or written by hand stays."""

from __future__ import annotations

import os
import re

import bpy
import ifcopenshell.util.element as ue
import numpy as np

import bonsai.core.drawing as drawing_core
import bonsai.tool as tool
from bonsai.bim.module.cad2 import layer_colours
from bonsai.bim.module.object_sheets import gather, logic
from bonsai.bim.module.rumsuppstallning import notes, rooms
from bonsai.bim.module.rumsuppstallning import operator as sheets_of_rooms

NAME = notes.NAMES[3]
STORE = "Objekt"  # {key: {"delar": [GlobalId], "namn", "skala", "sida"}}
FURNITURE = ("IfcFurnishingElement", "IfcFlowTerminal")
OTHERS = {"45-4-2": ("Skärmtak", "Detaljer", "Detalj"), "46-0-6": ("Fast inredning", "Inredning", "Detaljer")}
SIDES = ("As Found", "From the Right", "From Behind", "From the Left")


def sets() -> dict[str, dict]:
    """The objects that have a sheet, with what is left of them."""
    ifc_file, out = tool.Ifc.get(), {}
    for key, about in rooms.stored(STORE).items():
        if sheets_of_rooms.views_of(ifc_file, key):
            out[key] = {**about, "elements": [e for g in about.get("delar", ()) if (e := _by_guid(ifc_file, g))]}
    return out


def _by_guid(ifc_file, guid: str):
    try:
        return ifc_file.by_guid(guid)
    except RuntimeError:
        return None


def known(elements: list) -> tuple[str, dict]:
    """The sheet that one of these is on already, as (key, about). ("", {}) when there is none."""
    mine = {e.GlobalId for e in elements}
    return next(((key, about) for key, about in sets().items() if mine & set(about["delar"])), ("", {}))


def job_for(context, key: str, elements: list, name: str, scale: str, turned: int) -> dict:
    """What the sheet maker needs: a room, whose views are the plan, the view and the section. Empty: nothing to draw"""
    from bonsai.bim.module.uppstallning import drawing

    one = gather.read(context, elements, turned, _moved_cut(key))
    if one is None:
        return {}
    chosen, views = None, {}
    for s in logic.SCALES if not scale.isdigit() else (int(scale),):
        chosen, views = s, {v.name: v for v in _views(one, s)}
        _at, (w, h) = logic.arrange({n: v.picture for n, v in views.items()})
        x, y, aw, ah = sheets_of_rooms.PlaceOnSheets._area(None, None)
        if w <= aw and h <= ah:
            break
    return {
        "key": key or f"OBJEKT {elements[0].GlobalId}",
        "label": name,
        "views": list(views.values()),
        "titles": {
            logic.PLAN: logic.plan_title(name, 88.0, lambda text: drawing.measure(text, 5.0)),
            logic.VIEW: logic.VIEW,
            logic.SECTION: logic.SECTION,
        },
        "storey": one.storey.id() if one.storey is not None else 0,
        "group": "OBJEKT",
        "part": "46-0-6" if all(any(e.is_a(c) for c in FURNITURE) for e in elements) else "45-4-2",
        "own_sheet": True,
        "rows": [],
        "scale": chosen,
        "about": {"delar": [e.GlobalId for e in elements], "namn": name, "skala": scale, "sida": turned},
    }


def _moved_cut(key: str) -> tuple | None:
    """Where somebody has put the section, if they have moved it since it was made."""
    import json

    if not key or (drawing := sheets_of_rooms.views_of(tool.Ifc.get(), key).get(logic.SECTION)) is None:
        return None
    try:
        before = json.loads(ue.get_pset(drawing, sheets_of_rooms.PSET, "Ram") or "null")
    except ValueError:
        return None
    now = sheets_of_rooms._frame_now(drawing)
    if not before or max(abs(a - b) for a, b in zip(before, now)) <= 0.002:
        return None
    return tuple(sheets_of_rooms._camera(drawing).matrix_world.translation[:2])


def _views(one: logic.Thing, scale: float) -> list[notes.View]:
    k, edge = scale / 1000, one.around
    w, d, h = one.width, one.depth, one.height
    # what stands on a floor shows a little of it, and what hangs low shows all of the way down
    low = -one.over_floor - 0.15 if one.hangs else -0.15 if one.stands else -edge
    high = h + edge
    u, v = one.frame.u, one.frame.v

    written = logic.plan_notes(one, k)
    crop = (-edge / k, -edge / k, (w + edge) / k, (d + edge) / k)
    box, lines, picture = notes._finished(logic.PLAN, written, (w / k, d / k), crop, ((edge / k) + 1.0,) * 4, k)
    m = np.eye(4)
    m[:2, 0], m[:2, 1] = u, v
    m[:2, 3] = one.frame.world((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    at = h + 0.05 if one.from_above else logic.CUT
    m[2, 3] = one.low + at
    plan = notes.View(logic.PLAN, m, box, lines, at + 0.02, picture, written, flat=True)

    def upright(name: str, wide: float, written: list, across, towards, middle) -> notes.View:
        """across: to the right in the picture; towards: where one looks; middle: (x in the picture) -> in the building"""
        crop = (-edge / k, low / k, (wide + edge) / k, high / k)
        least = (edge / k + 1.0, -low / k + 1.0, edge / k + 1.0, (high - h) / k + 1.0)
        box, lines, picture = notes._finished(name, written, (wide / k, h / k), crop, least, k)
        m = np.eye(4)
        m[:2, 0], m[:3, 1], m[:3, 2] = across, (0, 0, 1), (*-towards, 0)
        m[:2, 3] = middle((box[0] + box[2]) / 2)
        m[2, 3] = one.low + (box[1] + box[3]) / 2
        deep = d + edge + 0.05 if name == logic.VIEW else w - one.cut + edge
        return notes.View(name, m, box, lines, deep, picture, written)

    front = upright(
        logic.VIEW, w, logic.view_notes(one, k, low, high), u, v, lambda x: one.frame.world(x, -0.05)
    )  # fmt: skip
    section = upright(
        logic.SECTION,
        d,
        logic.section_notes(one, k, low, high, notes._measure),
        -v,
        u,
        lambda x: one.frame.world(one.cut, d - x),
    )
    return [plan, front, section]


def _numbers(key: str) -> str:
    """Of the sheets that its views are on."""
    placed, out = sheets_of_rooms.sheets_of_views(tool.Ifc.get()), {}
    for view in sheets_of_rooms.views_of(tool.Ifc.get(), key).values():
        for sheet, _r in placed.get(tool.Drawing.get_drawing_reference(view).Location, ()):
            out[tool.Drawing.get_sheet_identification(sheet) or sheet.Name or "-"] = None
    return ", ".join(out)


class BuildObjectViews(bpy.types.Operator, tool.Ifc.Operator):
    """Step 1: the plan, the view and the section with what is written on them, in IFC."""

    bl_idname = "bim.fork_object_views"
    bl_label = "Object Sheets (views)"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        job = sheets_of_rooms._job
        job["views"], stored = {}, rooms.stored(STORE)
        for thing in job["rooms"]:
            key = thing["key"]
            thing["before"] = (stored.get(key) or {}).get("namn")
            stored[key] = thing["about"]
            existing = sheets_of_rooms.views_of(ifc_file, key)
            made = []
            for view in thing["views"]:
                drawing = existing.pop(view.name, None)
                if drawing is None:
                    kind = ("PLAN_VIEW", thing["storey"]) if view.flat else ("SECTION_VIEW", "NORTH")
                    drawing = sheets_of_rooms._new_drawing(ifc_file, *kind)
                    sheets_of_rooms._edit_pset(ifc_file, drawing, rooms.PSET, {"Rum": key, "Vy": view.name})
                name = f"{NAME.upper()} {thing['label']} {view.name}"
                sheets_of_rooms._rename(drawing, sheets_of_rooms._safe(name))
                if kept := sheets_of_rooms._set_camera(ifc_file, drawing, view, thing["scale"]):
                    job["notes"].append(f"{drawing.Name}: your own {' and '.join(kept)} kept")
                if view.flat:  # what hangs over it has nothing to do with it
                    sheets_of_rooms._edit_pset(ifc_file, drawing, "EPset_Drawing", {"LinesInFront": False})
                layer_colours.set_shown(ifc_file, drawing, False)
                notes.write(ifc_file, drawing, view, thing["scale"], sheets_of_rooms._in_drawing(drawing), NAME)
                made.append((view.name, drawing.id()))
            job["views"][key] = made
        rooms.store(STORE, {k: about for k, about in stored.items() if sheets_of_rooms.views_of(ifc_file, k)})


class PlaceObjectSheets(sheets_of_rooms.PlaceOnSheets):
    """Step 3: each on a sheet of its own, A-45-4-201 and up. What is on a sheet already stays where it is."""

    bl_idname = "bim.fork_object_place"
    bl_label = "Object Sheets (sheets)"
    bl_options = {"INTERNAL"}

    MAIN = logic.PLAN

    def _execute(self, context):
        super()._execute(context)
        for thing in sheets_of_rooms._job[
            "rooms"
        ]:  # the sheet is called what the object is, unless it has been renamed
            if not thing["before"] or thing["before"] == thing["label"]:
                continue
            for i in rooms.stored("Ark").get(f"{thing['group']}|{thing['key']}", ()):
                sheet = self.ifc_file.by_id(i)
                if sheet.Name == thing["before"].upper():
                    number = tool.Drawing.get_sheet_identification(sheet)
                    drawing_core.rename_sheet(tool.Ifc, tool.Drawing, sheet, number, thing["label"].upper())

    def _under(self, picture, under: float) -> float:
        return logic.title_under(picture)

    def _title(self, room, name: str) -> str | None:
        return room["titles"].get(name)

    def _arrange(self, main, sides: list, listed, area: tuple, names: list) -> tuple:
        at, size = logic.arrange(dict(zip(names, (main, *sides))))
        return [at[n] for n in names], size

    def _letters(self, sheet_ids) -> None:
        pass  # nothing here has letters

    def _sheet_name(self, room) -> str:
        return room["label"].upper()

    def _paper(self, room) -> str:
        from bonsai.bim.module.uppstallning import sheets

        return logic.title_block(room["label"], sheets.title_blocks(), OTHERS[room["part"]]) or sheets.TITLE_BLOCK

    def _number(self, series, group: str) -> str:
        there = {tool.Drawing.get_sheet_identification(d) for d in self.ifc_file.by_type("IfcDocumentInformation") if d.Scope == "SHEET"}  # fmt: skip
        part = next(r["part"] for r in sheets_of_rooms._job["rooms"] if f"{r['group']}|{r['key']}" in series)
        return next(n for i in range(1, 10000) if (n := f"A-{part}{i:02d}") not in there)


class MakeObjectSheet(bpy.types.Operator):
    bl_idname = "bim.fork_object_sheet"
    bl_label = "Object Sheet"
    bl_description = (
        "A plan, a view from the front and a section of what is selected, with its measures, its slope, how high it hangs "
        "and what it is made of, on a sheet. Press again to update: what you moved, drew or wrote stays"
    )
    bl_options = {"REGISTER", "UNDO"}

    ids: bpy.props.StringProperty(options={"HIDDEN", "SKIP_SAVE"})
    name: bpy.props.StringProperty(name="Name", description="Of the sheet and under the plan", options={"SKIP_SAVE"})
    scale: bpy.props.EnumProperty(
        name="Scale",
        items=[("FIT", "As Large as the Sheet Takes", ""), *((str(s), f"1:{s}", "") for s in logic.SCALES)],
        default="FIT",
        options={"SKIP_SAVE"},
    )
    side: bpy.props.EnumProperty(
        name="Front",
        description="Where the view is taken from. The section is looked at from the left of it",
        items=[(str(i), name, "") for i, name in enumerate(SIDES)],
        default="0",
        options={"SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not tool.Ifc.get_path():
            cls.poll_message_set("Save the IFC project first (drawings are stored next to it)")
            return False
        return True

    def invoke(self, context, event):
        elements = gather.chosen(context)
        there = sets()
        if not elements and not there:
            self.report({"INFO"}, "Select something in the model first: a canopy, a shelf, a bench, a roof")
            return {"CANCELLED"}
        self.ids = ",".join(e.GlobalId for e in elements)
        if elements:
            _key, about = known(elements)
            self.name = about.get("namn") or gather.name_of(elements)
            self.scale, self.side = about.get("skala") or "FIT", str(about.get("sida") or 0)
        return context.window_manager.invoke_props_dialog(self, width=320, confirm_text="Make Sheet")

    def draw(self, context):
        if not self.ids:
            n = len(sets())
            self.layout.label(text="Nothing is selected.")
            self.layout.label(text=f"Update the {n} object sheets there are?" if n > 1 else "Update the one there is?")
            return
        self.layout.prop(self, "name")
        self.layout.prop(self, "scale")
        self.layout.prop(self, "side")

    def _wanted(self, context) -> list[tuple]:
        """[(key, elements, name, scale, turned)]"""
        ifc_file = tool.Ifc.get()
        elements = [e for g in self.ids.split(",") if g and (e := _by_guid(ifc_file, g))] or gather.chosen(context)
        if not elements:
            return [
                (key, a["elements"], a["namn"], a["skala"], a["sida"]) for key, a in sets().items() if a["elements"]
            ]
        key, about = known(elements)
        if key and {e.GlobalId for e in elements} < set(about["delar"]):
            elements = about["elements"]  # one of the things on it was chosen: the sheet keeps them all
        name = self.name.strip() or about.get("namn") or gather.name_of(elements)
        return [(key, elements, name, self.scale, int(self.side))]

    def execute(self, context):
        from bonsai.bim.module.simple import sheet_menu

        wanted = self._wanted(context)
        if not wanted:
            self.report({"ERROR"}, "Select something in the model first")
            return {"CANCELLED"}
        if len(wanted) == 1 and (away := gather.spread(gather.shapes(wanted[0][1]) or [(np.zeros((1, 3)), None)])):
            self.report(
                {"ERROR"}, f"These stand {away:.0f} m from each other: choose one, or things that belong together"
            )
            return {"CANCELLED"}
        found = [thing for one in wanted if (thing := job_for(context, *one))]
        if not found:
            self.report({"ERROR"}, "There is nothing to draw: it has no shape of its own")
            return {"CANCELLED"}
        on, new, told = 0, 0, []
        for thing in found:  # one at a time: each has its own scale
            job = {"rooms": [thing], "notes": [], "scale": thing["scale"]}
            try:
                _done, n, fresh, said = sheets_of_rooms.carry_out(
                    context, job, bpy.ops.bim.fork_object_views, bpy.ops.bim.fork_object_place
                )
            except RuntimeError as e:
                locked = re.search(r"PermissionError: .*?'(.+?)'", str(e))
                if not locked:
                    raise
                name = os.path.basename(locked[1].replace("\\\\", "/").replace("\\", "/"))
                self.report({"ERROR"}, f"{name} is open in another program. Close it and make the sheet again")
                return {"FINISHED"}
            on, new, told = on + n, new + fresh, [*told, *said]
        for note in told:
            print(f"Object sheets: {note}")
        sheet_menu.show_chosen(context)
        text = f"{len(found)} objects on {on} sheets ({new} new)"
        if len(found) == 1:
            text = f"{found[0]['label']} in 1:{found[0]['scale']:g} on sheet {_numbers(found[0]['key'])}"
        self.report({"WARNING"} if told else {"INFO"}, text + (f". {told[0]}" if told else ""))
        return {"FINISHED"}
