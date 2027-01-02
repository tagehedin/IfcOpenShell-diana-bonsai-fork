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
"""Room Sheets in the Sheets tab: a list of rooms to tick, and the choices (fork, Martin 2026-12-23: as in the office's
Revit tool, "man väljer i lista")."""

import os
import re

import bpy
import ifcopenshell.util.element as ue

import bonsai.tool as tool
from bonsai.bim.module.rumsuppstallning import equipment, logic, operator, rooms
from bonsai.bim.module.uppstallning import sheets
from bonsai.bim.module.uppstallning.sheets import count

last_notes: list[str] = []
_items: list[tuple] = []  # Blender needs the texts of a menu to stay alive


def props(context=None):
    return (context or bpy.context).scene.BIMRoomSheetProperties


def _store_room(self, _context) -> None:
    name = self.group.strip().upper()
    group = "" if name == logic.group_of(self.label) else name
    bpy.ops.bim.fork_room_sheets_store_room(key=self.key, group=group, own_sheet=self.own_sheet)


class StoreRoom(bpy.types.Operator, tool.Ifc.Operator):
    """An operator, so that Ctrl+Z takes it back in the IFC too."""

    bl_idname = "bim.fork_room_sheets_store_room"
    bl_label = "Store Room Sheet"
    bl_options = {"INTERNAL"}

    key: bpy.props.StringProperty()
    group: bpy.props.StringProperty()
    own_sheet: bpy.props.BoolProperty()

    def _execute(self, context):
        data = rooms.stored("Rum")
        about = {**data.get(self.key, {}), "grupp": self.group, "eget": self.own_sheet}
        data[self.key] = {k: v for k, v in about.items() if v}
        rooms.store("Rum", {k: v for k, v in data.items() if v})


class RoomRow(bpy.types.PropertyGroup):
    key: bpy.props.StringProperty()
    label: bpy.props.StringProperty()
    name: bpy.props.StringProperty()  # what the list's search looks in
    storey: bpy.props.StringProperty()
    area: bpy.props.StringProperty()
    source: bpy.props.StringProperty()
    sheet: bpy.props.StringProperty()
    ticked: bpy.props.BoolProperty(
        name="Include", description="Make or update this room's views and sheet", options=set()
    )
    group: bpy.props.StringProperty(
        name="Sheet Name",
        description="Rooms with the same sheet name share sheets. Empty: after the room's name",
        update=_store_room,
    )
    own_sheet: bpy.props.BoolProperty(
        name="Own Sheet", description="No other room goes on this room's sheet", update=_store_room
    )


class RoomSheetProperties(bpy.types.PropertyGroup):
    rows: bpy.props.CollectionProperty(type=RoomRow)
    active: bpy.props.IntProperty(name="Room", options=set())
    scale: bpy.props.EnumProperty(name="Scale", items=[(s, f"1:{s}", "") for s in operator.SCALES], default="50")
    with_links: bpy.props.BoolProperty(
        name="Linked Models", default=True, description="Rooms and equipment of the linked models that are drawn"
    )
    with_list: bpy.props.BoolProperty(
        name="Equipment List",
        default=False,
        description="A list of what stands in the room under its views, with the same letters",
    )
    all_walls: bpy.props.BoolProperty(
        name="All Four Walls of Kitchens",
        description="Without it a kitchen gets a view of the walls where something is built in",
    )
    loose: bpy.props.BoolProperty(
        name="Loose Furniture", description="Chairs, tables, beds, sofas, rugs and plants in the list too"
    )
    lights: bpy.props.BoolProperty(name="Lighting", description="Light fixtures in the list too")


CHOICES = {
    "skala": "scale",
    "lankar": "with_links",
    "allavaggar": "all_walls",
    "lista": "with_list",
    "losa": "loose",
    "ljus": "lights",
}


def _choices(context) -> dict:
    return {**{k: getattr(props(context), v) for k, v in CHOICES.items()}, "kolumner": columns()}


def columns() -> list:
    found = rooms.stored("Kolumner").get("kolumner")
    return found if found else [list(c) for c in equipment.DEFAULT]


def fill(context, first: bool = False) -> list[str]:
    """Read the rooms again. Ticks stay; the first time the rooms that have sheets are ticked."""
    p = props(context)
    if first:
        for k, v in rooms.stored("Val").items():
            try:
                setattr(p, CHOICES[k], v)
            except (KeyError, TypeError):
                pass
    ticked = {r.key for r in p.rows if r.ticked}
    active = p.rows[p.active].key if 0 <= p.active < len(p.rows) else ""
    found, problems = rooms.find(p.with_links)
    placed = operator.sheets_of_views(tool.Ifc.get())
    about = rooms.stored("Rum")
    on = {}
    for d in tool.Ifc.get().by_type("IfcAnnotation"):
        if d.ObjectType == "DRAWING" and (key := ue.get_pset(d, operator.PSET, "Rum")):
            reference = tool.Drawing.get_drawing_reference(d)
            for sheet, _r in placed.get(reference.Location if reference else "", ()):
                on.setdefault(key, set()).add(tool.Drawing.get_sheet_identification(sheet) or "")
            on.setdefault(key, set())
    p.rows.clear()
    for room in found:
        row = p.rows.add()
        row.key, row.label = room.key, room.label
        row.storey = (room.storey.Name if room.storey else "") or ""
        row.area, row.source = room.area, room.source
        row.sheet = ", ".join(sorted(on.get(room.key, ())))
        row.name = " ".join(x for x in (room.label, row.storey, row.source) if x)
        mine = about.get(room.key) or {}
        row["group"] = mine.get("grupp") or logic.group_of(room.label)  # without storing it again
        row["own_sheet"] = bool(mine.get("eget"))
        row.ticked = room.key in on if first else room.key in ticked
        if room.key == active:
            p.active = len(p.rows) - 1
    return problems


def _has_project(cls) -> bool:
    if tool.Ifc.get() is None or not tool.Ifc.get_path():
        cls.poll_message_set("Save the IFC project first (drawings are stored next to it)")
        return False
    return True


class FindRooms(bpy.types.Operator):
    bl_idname = "bim.fork_room_sheets_find"
    bl_label = "Find Rooms"
    bl_description = "List the rooms of this file and of the linked models. Rooms that have sheets are ticked"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return _has_project(cls)

    def execute(self, context):
        last_notes[:] = fill(context, first=not props(context).rows)
        if not props(context).rows:
            self.report({"WARNING"}, "There are no rooms. Make them with Rooms > Place Rooms in the 3D view")
        return {"FINISHED"}


class TickRooms(bpy.types.Operator):
    bl_idname = "bim.fork_room_sheets_tick"
    bl_label = "Tick Rooms"
    bl_options = {"REGISTER", "UNDO"}

    which: bpy.props.EnumProperty(
        items=[
            ("ALL", "All", "Tick every room"),
            ("NONE", "None", "Untick every room. Their sheets stay"),
            ("SELECTED", "Selected in 3D", "Tick the rooms that are selected in the 3D view, and no others"),
            ("GROUP", "Same Sheet Name", "Tick the rooms with the same sheet name as the marked one, and no others"),
        ]
    )

    @classmethod
    def description(cls, context, properties):
        return cls.bl_rna.properties["which"].enum_items[properties.which].description

    def execute(self, context):
        p = props(context)
        mine = {e.GlobalId for o in context.selected_objects if (e := tool.Ifc.get_entity(o)) and e.is_a("IfcSpace")}
        group = p.rows[p.active].group if 0 <= p.active < len(p.rows) else None
        for r in p.rows:
            r.ticked = {"ALL": True, "NONE": False, "SELECTED": r.key in mine, "GROUP": r.group == group}[self.which]
        return {"FINISHED"}


class MakeRoomSheets(bpy.types.Operator):
    bl_idname = "bim.fork_rumsuppstallning"
    bl_label = "Make Room Sheets"
    bl_description = (
        "A plan and four views (A up, B right, C down, D left) with dimensions and letters for every ticked room, on "
        "sheets. Press again to update: what you moved, drew or wrote on the views and sheets stays"
    )
    bl_options = {"REGISTER", "UNDO"}

    selected: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return _has_project(cls)

    def execute(self, context):
        found, problems = rooms.find(props(context).with_links)
        if self.selected:
            wanted = {e.GlobalId for o in context.selected_objects if (e := tool.Ifc.get_entity(o)) is not None}
        else:
            wanted = {r.key for r in props(context).rows if r.ticked}
        chosen = [r for r in found if r.key in wanted]
        if not chosen:
            self.report({"ERROR"}, "Select one or more rooms" if self.selected else "Tick the rooms to make sheets for")
            return {"CANCELLED"}
        choices = _choices(context)
        bpy.ops.bim.fork_room_sheets_store()
        try:
            done, on, new, notes = operator.make(context, chosen, choices)
        except PermissionError as e:
            self.report({"ERROR"}, f"{e.filename} is open in another program. Close it and retry")
            return {"CANCELLED"}
        except RuntimeError as e:  # what goes wrong in the steps inside comes as text
            locked = re.search(r"PermissionError: .*?'(.+?)'", str(e))
            if not locked:
                raise
            name = os.path.basename(locked[1].replace("\\\\", "/").replace("\\", "/"))
            self.report({"ERROR"}, f"{name} is open in another program. Close it and make the sheets again")
            return {"FINISHED"}  # what was made before it is there, and Ctrl+Z takes it back
        fill(context)
        last_notes[:] = problems + notes
        if not done:
            self.report({"ERROR"}, "None of the rooms has a shape to work from")
            return {"CANCELLED"}
        text = f"{count(done, 'room')} on {count(on, 'sheet')} ({new} new)"
        todo = len(last_notes)
        from bonsai.bim.module.simple import sheet_menu

        sheet_menu.show_chosen(context)
        self.report({"WARNING"} if todo else {"INFO"}, text + (f", {count(todo, 'thing')} to check" if todo else ""))
        return {"FINISHED"}


class StoreChoices(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_room_sheets_store"
    bl_label = "Store Room Sheet Choices"
    bl_options = {"INTERNAL"}

    def _execute(self, context):
        rooms.store("Val", {k: getattr(props(context), v) for k, v in CHOICES.items()})


class RemoveRoomSheets(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_room_sheets_remove"
    bl_label = "Remove Views of Ticked Rooms"
    bl_description = "Delete the views and lists of the ticked rooms. Views you have drawn on, and the sheets, stay"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _has_project(cls)

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def _execute(self, context):
        import bonsai.core.drawing as core

        ifc_file = tool.Ifc.get()
        keys = {r.key for r in props(context).rows if r.ticked}
        gone = kept = 0
        for key in keys:
            placed = operator.sheets_of_views(ifc_file)
            for sheet, r in placed.get(operator.table_uri(key), ()):
                operator.take_off(sheet, [r])
            for drawing in operator.views_of(ifc_file, key).values():
                if operator._has_own_annotations(drawing):
                    kept += 1
                    continue
                for sheet, r in placed.get(tool.Drawing.get_drawing_reference(drawing).Location, ()):
                    operator.take_off(sheet, [r])
                core.remove_drawing(tool.Ifc, tool.Drawing, drawing=drawing)
                gone += 1
        tool.Drawing.import_sheets()
        fill(context)
        text = f"{gone} views removed" + (f", {kept} kept because you have drawn on them" if kept else "")
        self.report({"INFO"}, text)


# ---------------------------------------------------------------- the list's columns


def _sources(self, context) -> list:
    return _items


class AddColumn(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_room_sheets_add_column"
    bl_label = "Add Column"
    bl_description = "Choose any property of the furniture and fixtures in the project"
    bl_options = {"REGISTER", "UNDO"}
    bl_property = "source"

    source: bpy.props.EnumProperty(name="Property", items=_sources)

    @classmethod
    def poll(cls, context):
        return _has_project(cls)

    def invoke(self, context, event):
        from bonsai.bim.module.uppstallning import linked

        found = equipment._elements(tool.Ifc.get(), True, True)
        if props(context).with_links:
            for path in {p.path for p in linked.placements()}:
                try:
                    file = linked.open_file(path, "IFCFURNITURE|IFCFURNISHINGELEMENT|IFCSANITARYTERMINAL")
                except (OSError, RuntimeError):
                    continue
                found += equipment._elements(file, True, True) if file is not None else []
        there = {source for _h, source in columns()}
        names = [(k, f"{label} ({heading})") for k, (heading, label) in equipment.KNOWN.items()]
        names += [(p, p.replace(".", ": ", 1)) for p in equipment.properties(found)]
        _items[:] = [(k, label, "") for k, label in names if k not in there]
        context.window_manager.invoke_search_popup(self)
        return {"FINISHED"}

    def _execute(self, context):
        heading = equipment.KNOWN.get(self.source, (self.source.split(".", 1)[-1],))[0]
        rooms.store("Kolumner", {"kolumner": [*columns(), [heading, self.source]]})


class EditColumn(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_room_sheets_edit_column"
    bl_label = "Edit Column"
    bl_options = {"REGISTER", "UNDO"}

    index: bpy.props.IntProperty(options={"HIDDEN"})
    what: bpy.props.EnumProperty(
        items=[
            ("UP", "Move Up", "Further to the left in the list"),
            ("DOWN", "Move Down", "Further to the right in the list"),
            ("REMOVE", "Remove", "Leave this column out"),
            ("HEADING", "Heading", "Write another heading"),
        ],
        options={"HIDDEN"},
    )
    heading: bpy.props.StringProperty(name="Heading", options={"SKIP_SAVE"})

    @classmethod
    def description(cls, context, properties):
        return cls.bl_rna.properties["what"].enum_items[properties.what].description

    def invoke(self, context, event):
        if self.what != "HEADING":
            return self.execute(context)
        self.heading = columns()[self.index][0]
        return context.window_manager.invoke_props_dialog(self, width=260, title="Column Heading")

    def draw(self, context):
        self.layout.prop(self, "heading", text="")

    def _execute(self, context):
        cols = columns()
        i = self.index
        if not 0 <= i < len(cols):
            return
        if self.what == "REMOVE":
            if len(cols) == 1:
                self.report({"INFO"}, "The list needs a column. Untick Equipment List to leave it out")
                return
            del cols[i]
        elif self.what == "HEADING":
            cols[i][0] = self.heading.strip() or cols[i][0]
        else:
            j = i + (1 if self.what == "DOWN" else -1)
            if not 0 <= j < len(cols):
                return
            cols[i], cols[j] = cols[j], cols[i]
        rooms.store("Kolumner", {"kolumner": cols})


class BIM_UL_room_sheets(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_property):
        row = layout.row(align=True)
        row.prop(item, "ticked", text="")
        split = row.split(factor=0.4, align=True)
        split.label(text=item.label, icon="LINKED" if item.source else "NONE")
        right = split.split(factor=0.32, align=True)
        right.label(text=item.storey)
        right = right.split(factor=0.43, align=True)
        right.label(text=f"{item.area} m²" if item.area else "")
        right.label(text=item.sheet)


class BIM_PT_room_sheets(bpy.types.Panel):
    bl_label = "Room Sheets"
    bl_idname = "BIM_PT_room_sheets"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_sheets"
    bl_order = 1
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        layout, p = self.layout, props(context)
        row = layout.row(align=True)
        row.operator("bim.fork_room_sheets_find", icon="FILE_REFRESH")
        row.prop(p, "with_links", toggle=True, icon="LINKED")
        if not p.rows:
            return
        layout.template_list("BIM_UL_room_sheets", "", p, "rows", p, "active", rows=8)
        row = layout.row(align=True)
        for which, text in (("ALL", "All"), ("NONE", "None"), ("SELECTED", "Selected"), ("GROUP", "Same Sheet")):
            row.operator("bim.fork_room_sheets_tick", text=text).which = which
        if 0 <= p.active < len(p.rows):
            item = p.rows[p.active]
            box = layout.box().column()
            box.label(text=item.label + (f" in {item.source}" if item.source else ""), icon="HOME")
            row = box.row()
            row.label(text="Sheet Name:")
            row.prop(item, "group", text="")
            row.prop(item, "own_sheet")
        layout.prop(p, "scale")
        if any(item.ticked and item.group == "KÖK/PENTRY" for item in p.rows):
            layout.prop(p, "all_walls")
        layout.prop(p, "with_list")
        if p.with_list:
            box = layout.box().column()
            row = box.row()
            row.prop(p, "loose")
            row.prop(p, "lights")
            for i, (heading, source) in enumerate(columns()):
                row = box.row(align=True)
                split = row.split(factor=0.45, align=True)
                op = split.operator("bim.fork_room_sheets_edit_column", text=heading, emboss=False)
                op.index, op.what = i, "HEADING"
                split.label(
                    text=equipment.KNOWN[source][1] if source in equipment.KNOWN else source.replace(".", ": ", 1)
                )
                for what, icon in (("UP", "TRIA_UP"), ("DOWN", "TRIA_DOWN"), ("REMOVE", "X")):
                    op = row.operator("bim.fork_room_sheets_edit_column", text="", icon=icon)
                    op.index, op.what = i, what
            box.operator("bim.fork_room_sheets_add_column", icon="ADD")
        n = sum(r.ticked for r in p.rows)
        col = layout.column(align=True)
        big = col.row(align=True)
        big.scale_y = 1.4
        big.enabled = n > 0
        big.operator("bim.fork_rumsuppstallning", text=f"Make Room Sheets ({n})", icon="HOME").selected = False
        if any(r.ticked and r.sheet for r in p.rows):
            col.operator("bim.fork_room_sheets_remove", icon="TRASH")
        if last_notes:
            box = layout.box().column(align=True)
            box.label(text="To Check", icon="ERROR")
            sheets.draw_notes(box, context, last_notes)


@bpy.app.handlers.persistent
def forget(*_args) -> None:
    last_notes.clear()
    for scene in bpy.data.scenes:
        scene.BIMRoomSheetProperties.rows.clear()


def menu(self, context):
    if any((e := tool.Ifc.get_entity(o)) is not None and e.is_a("IfcSpace") for o in context.selected_objects):
        self.layout.operator("bim.fork_rumsuppstallning", icon="HOME").selected = True


classes = (
    RoomRow,
    RoomSheetProperties,
    FindRooms,
    TickRooms,
    MakeRoomSheets,
    StoreChoices,
    StoreRoom,
    RemoveRoomSheets,
    AddColumn,
    EditColumn,
    BIM_UL_room_sheets,
    BIM_PT_room_sheets,
)
