# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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

"""What the user has chosen for the type sheets: the columns of the tables, and types moved to another sheet.

Both are kept in the IFC project, so they are the same next time the sheets are updated and on another computer.
A type is remembered by its mark. One that gets another mark goes back to the sheet of its BIP code.
"""

from __future__ import annotations

import bpy
import ifcopenshell.util.element as ue

import bonsai.tool as tool
from bonsai.bim.module.littera import logic as littera_logic
from bonsai.bim.module.sheet_view import placement
from bonsai.bim.module.uppstallning import layout, looks, partitions

PROPERTY = "Uppstallningar"
WIDTH = 24.0  # mm: of a column the user has added
TABLES = {**looks.TABLES, "PARTITIONS": partitions.COLUMNS}
TABLE_NAMES = {**looks.TABLE_NAMES, "PARTITIONS": "Glazed Partitions"}
# which sheets a table is on, as they are made. A hatch or a gate may be a door or a window in IFC
SHEETS_WITH = {
    "DOORS": ("DOORS",),
    "OUTER_DOORS": ("DOORS",),
    "WINDOWS": ("WINDOWS",),
    "ROOF_WINDOWS": ("WINDOWS", "DOORS"),
    "HATCHES": ("DOORS", "WINDOWS"),
    "GATES": ("DOORS", "WINDOWS"),
    "GRILLES": ("DOORS", "WINDOWS"),
    "PARTITIONS": ("PARTITIONS",),
}
OUR_OWN = ("BBIM_", "AS_", "EPset_")  # property sets that hold the programs' own data


# ---------------------------------------------------------------- kept in the project


def stored() -> dict:
    file = tool.Ifc.get()
    return placement._all(file, PROPERTY) if file is not None else {}


def store(**changes) -> bool:
    """columns={kind: [...]}, sheets={kind: {type: [group, page]}}. False when the project has it so already."""
    before = stored()
    data = {**before, **changes}
    data = {k: v for k, v in data.items() if v not in ({}, None)}
    if data == before:
        return False
    placement.write(tool.Ifc.get(), PROPERTY, data)
    return True


# ---------------------------------------------------------------- columns


def columns(kind: str) -> tuple:
    """((heading, width, names of the properties), ...) of the table, as looks.INNER_DOORS."""
    known = {c[0]: c for c in (*more(kind), *TABLES[kind])}
    chosen = (stored().get("columns") or {}).get(kind)
    out = []
    for c in chosen if isinstance(chosen, list) else ():
        if isinstance(c, str) and c in known:
            out.append(known[c])
        elif isinstance(c, list) and len(c) == 2 and all(isinstance(v, str) for v in c):
            out.append((c[0], WIDTH, (c[1],)))
    return tuple(out) or TABLES[kind]


def more(kind: str) -> tuple:
    """Columns that are offered but not shown until somebody chooses them."""
    there = {c[0] for c in TABLES[kind]}
    return () if kind == "PARTITIONS" else tuple(c for c in looks.MORE if c[0] not in there)


def set_columns(kind: str, chosen: list) -> bool:
    """chosen: a heading of the standard table, or [heading, property name]"""
    all_ = dict(stored().get("columns") or {})
    all_.pop(kind, None)
    if chosen and chosen != [c[0] for c in TABLES[kind]]:
        all_[kind] = chosen
    return store(columns=all_)


PARTITION_CLASSES = ("IfcCurtainWall", "IfcCurtainWallType")
OPENING_CLASSES = ("IfcDoorType", "IfcDoorStyle", "IfcWindowType", "IfcWindowStyle")


def _table_of(element_type) -> str:
    group = layout.group_of(littera_logic.littera_of(element_type))
    door = "Door" in element_type.is_a() and group not in looks.BALCONY_DOORS
    return looks.table_of("DOORS" if door else "WINDOWS", group)


def property_names(kind: str) -> list[str]:
    """What the types in use have written on them, in this file and the linked ones, and the standard table lacks."""
    from bonsai.bim.module.uppstallning import sheets

    classes = sheets.CURTAIN if kind == "PARTITIONS" else sheets.OPENINGS
    known = {n for c in (*TABLES[kind], *more(kind)) for n in (c[0], *c[2])}
    names = set()
    for _name, file, _mirrored in sheets.sources(True, classes)[0]:
        for ifc_class in PARTITION_CLASSES if kind == "PARTITIONS" else OPENING_CLASSES:
            try:
                elements = file.by_type(ifc_class)
            except RuntimeError:  # not in this IFC version
                continue
            if kind != "PARTITIONS":
                elements = [e for e in elements if _table_of(e) == kind]
            for e in elements:
                for pset, values in ue.get_psets(e).items():
                    if not pset.startswith(OUR_OWN):
                        names.update(n for n, v in values.items() if n != "id" and not isinstance(v, (dict, list)))
    return sorted(names - known, key=str.lower)


# ---------------------------------------------------------------- which sheet


def key_of(item) -> str:
    return item.littera or item.name


def moved(kind: str) -> dict[str, tuple[str, int]]:
    """{type: (group, page)} for the types that do not lie where their mark puts them."""
    out = {}
    for key, to in ((stored().get("sheets") or {}).get(kind) or {}).items():
        if isinstance(to, list) and len(to) == 2 and isinstance(to[0], str) and isinstance(to[1], int) and to[1] > 0:
            out[key] = to[0], to[1]
    return out


def move(kind: str, keys: list[str], to: tuple[str, int] | None) -> bool:
    """to None: back to the sheet of their code."""
    all_ = dict(stored().get("sheets") or {})
    mine = {k: list(v) for k, v in moved(kind).items() if k not in keys}
    if to is not None:
        mine.update({k: list(to) for k in keys})
    all_.pop(kind, None)
    if mine:
        all_[kind] = mine
    return store(sheets=all_)


def regrouped(kind: str, things: list, group_of, item_of=lambda t: t) -> dict[str, list]:
    """{group: its things in order}, after the moves. Without moves: exactly by their own groups."""
    to, out = moved(kind), {}
    for thing in things:
        item = item_of(thing)
        group = to.get(key_of(item), (group_of(item), 0))[0]
        out.setdefault(group, []).append(thing)
    return out


def spread(kind: str, things: list, pages_of, item_of=lambda t: t) -> tuple[list[tuple[int, list]], list[str]]:
    """([(page number, its content)], what did not fit) for one group. pages_of(things) -> [content of each page].

    A page has the types that were moved to it, and then as many of the others, in order, as there is room for."""
    to = moved(kind)
    fixed: dict[int, list] = {}
    free = []
    for thing in things:
        if key_of(item_of(thing)) in to:
            fixed.setdefault(to[key_of(item_of(thing))][1], []).append(thing)
        else:
            free.append(thing)
    if not fixed:
        return list(enumerate(pages_of(things), 1)), []
    place = {id(t): i for i, t in enumerate(things)}
    out, notes, number = [], [], 0
    while free or any(n > number for n in fixed):
        number += 1
        here = fixed.get(number, [])

        def fits(n):
            return len(pages_of(sorted([*here, *free[:n]], key=lambda t: place[id(t)]))) <= 1

        if here and not fits(0):
            most = next(n for n in range(len(here) - 1, 0, -1) if n == 1 or len(pages_of(here[:n])) <= 1)
            over, here = here[most:], here[:most]
            fixed.setdefault(number + 1, [])[:0] = over
            notes += [f"{key_of(item_of(t))}: no room on that sheet, it is on the next" for t in over]
        # As many as there is room for. The first always comes along on an empty sheet, however large it is.
        low, high = (0 if here else min(1, len(free))), len(free)
        while low < high:
            middle = (low + high + 1) // 2
            low, high = (middle, high) if fits(middle) else (low, middle - 1)
        mine = sorted([*here, *free[:low]], key=lambda t: place[id(t)])
        free = free[low:]
        if mine:
            out.append((number, pages_of(mine)[0]))
    return out, notes


# ---------------------------------------------------------------- Table Columns


class ColumnRow(bpy.types.PropertyGroup):
    use: bpy.props.BoolProperty(name="Show", default=True, description="Show this column in the table")
    heading: bpy.props.StringProperty(name="Heading", description="What stands at the top of the column")
    source: bpy.props.StringProperty()  # the property it shows; "" for a column of the standard table


def _load_columns(self, _context=None) -> None:
    self.rows.clear()
    self.names.clear()
    now = columns(self.kind)
    known = (*TABLES[self.kind], *more(self.kind))
    for c in (*now, *(c for c in known if c not in now)):
        row = self.rows.add()
        row.heading, row.use = c[0], c in now
        row.source = "" if c in known else c[2][0]
    for name in property_names(self.kind):
        self.names.add().name = name
    self.active = 0


def _add_column(self, _context) -> None:
    if not self.add:
        return
    name, self.add = self.add, ""  # calls this again, with nothing
    if name in self.names and not any(r.source == name for r in self.rows):
        row = self.rows.add()
        row.heading = row.source = name
        # after the last of the shown ones, where it is seen
        to = max((i + 1 for i, r in enumerate(self.rows[:-1]) if r.use), default=0)
        self.rows.move(len(self.rows) - 1, to)
        self.active = to


class TypeTableSettings(bpy.types.PropertyGroup):
    kind: bpy.props.EnumProperty(
        name="Table",
        items=[(key, name, "") for key, name in TABLE_NAMES.items()],
        update=_load_columns,
    )
    rows: bpy.props.CollectionProperty(type=ColumnRow)
    active: bpy.props.IntProperty()
    names: bpy.props.CollectionProperty(type=bpy.types.PropertyGroup)
    add: bpy.props.StringProperty(
        name="Add", description="A property of the types that gets a column of its own", update=_add_column
    )


def settings() -> TypeTableSettings:
    return bpy.context.window_manager.fork_type_tables


class BIM_UL_fork_type_columns(bpy.types.UIList):
    def draw_item(self, context, layout_, data, item, icon, active_data, active_property):
        row = layout_.row(align=True)
        row.prop(item, "use", text="")
        if item.source:
            row.prop(item, "heading", text="", emboss=False)
            sub = row.row()
            sub.active = False
            sub.label(text=item.source if item.source != item.heading else "added")
        else:
            sub = row.row()
            sub.active = item.use
            sub.label(text=item.heading)


class MoveColumn(bpy.types.Operator):
    bl_idname = "bim.fork_type_column_move"
    bl_label = "Move Column"
    bl_description = "Move the column in the table"
    bl_options = {"INTERNAL"}

    step: bpy.props.IntProperty()

    def execute(self, context):
        s = settings()
        to = s.active + self.step
        if 0 <= to < len(s.rows):
            s.rows.move(s.active, to)
            s.active = to
        return {"FINISHED"}


class ResetColumns(bpy.types.Operator):
    bl_idname = "bim.fork_type_columns_reset"
    bl_label = "Standard Columns"
    bl_description = "The office's own table again"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        s = settings()
        s.rows.clear()
        for c in TABLES[s.kind]:
            s.rows.add().heading = c[0]
        s.active = 0
        return {"FINISHED"}


def _redraw(operator, *kinds: str) -> None:
    """Update the sheets there are of these kinds, as they were made last."""
    from bonsai.bim.module.uppstallning import sheets

    there = [k for k in kinds if k in sheets.kinds_made()]
    if not there:
        operator.report({"INFO"}, "Kept for when the type sheets are made")
        return
    made = stored().get("made") or {}
    new = redrawn = 0
    sheets.last_notes.clear()
    for kind in there:
        scale = float((made.get("scale") or {}).get(kind) or 20.0)
        with_links = bool((made.get("links") or {}).get(kind, True))
        more_new, more_redrawn, notes = sheets.make([kind], with_links, None, scale)
        new, redrawn = new + more_new, redrawn + more_redrawn
        sheets.last_notes.extend(notes)
    text = f"{sheets.count(redrawn, 'sheet')} updated" + (f" and {new} new" if new else "")
    operator.report({"INFO"}, text)


def remember_how(kind: str, with_links: bool, scale: float) -> None:
    made = stored().get("made") or {}
    links = {**(made.get("links") or {}), kind: with_links}
    store(made={"links": links, "scale": {**(made.get("scale") or {}), kind: scale}})


class TableColumns(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_type_columns"
    bl_label = "Table Columns"
    bl_description = "Choose which columns the tables on the type sheets have, and in which order"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and bool(tool.Ifc.get_path())

    def invoke(self, context, event):
        _load_columns(settings())
        return context.window_manager.invoke_props_dialog(self, width=420, confirm_text="Update Sheets")

    def draw(self, context):
        s = settings()
        self.layout.prop(s, "kind")
        row = self.layout.row()
        row.template_list("BIM_UL_fork_type_columns", "", s, "rows", s, "active", rows=14)
        side = row.column(align=True)
        side.operator("bim.fork_type_column_move", text="", icon="TRIA_UP").step = -1
        side.operator("bim.fork_type_column_move", text="", icon="TRIA_DOWN").step = 1
        side.separator()
        side.operator("bim.fork_type_columns_reset", text="", icon="LOOP_BACK")
        if len(s.names):
            self.layout.prop_search(s, "add", s, "names", text="Add Property", icon="PROPERTIES")
        else:
            self.layout.label(text="The types have no other properties to add", icon="INFO")

    def _execute(self, context):
        s = settings()
        rows = [r for r in s.rows if r.use]
        if not rows:
            self.report({"ERROR"}, "Leave at least one column")
            return {"CANCELLED"}
        set_columns(s.kind, [[r.heading.strip() or r.source, r.source] if r.source else r.heading for r in rows])
        _redraw(self, *SHEETS_WITH[s.kind])
        return {"FINISHED"}


# ---------------------------------------------------------------- Move Types


class TypeRow(bpy.types.PropertyGroup):
    use: bpy.props.BoolProperty(name="Move", description="Move this type to the sheet chosen below")
    key: bpy.props.StringProperty()
    where: bpy.props.StringProperty()  # number of the sheet it is on
    away: bpy.props.BoolProperty()  # it has been moved there


_targets: list[tuple[str, str, str]] = []  # Blender needs the texts to stay in memory


def _sheet_choices(self, _context):
    return _targets or [("AUTO", "The Sheet of Its Code", "")]


def _load_types(self, _context=None) -> None:
    from bonsai.bim.module.uppstallning import sheets

    self.rows.clear()
    _targets[:] = [("AUTO", "The Sheet of Its Code", "Back to where its type mark puts it")]
    at = sheets.laid_out(self.kind)
    to = moved(self.kind)
    numbers = {}
    for (group, page), keys in at.items():
        sheet = sheets.sheet_with(sheets.uri_of(self.kind, group, page))
        number = tool.Drawing.get_sheet_identification(sheet) if sheet else ""
        numbers[group, page] = number or f"{group} ({page})"
        name = f"{number} {sheet.Name}" if sheet else sheets.name_of(self.kind, group, page)
        _targets.append((f"{page}|{group}", name, "Move the ticked types to this sheet"))
        for key in keys:
            row = self.rows.add()
            row.key, row.where, row.away = key, numbers[group, page], key in to
    _targets.append(("NEW", "New Sheet", "A further sheet of the same group as the first ticked type"))
    self.to = "NEW"


class TypeMoveSettings(bpy.types.PropertyGroup):
    kind: bpy.props.EnumProperty(
        name="Types",
        items=[
            ("DOORS", "Doors", ""),
            ("WINDOWS", "Windows", ""),
            ("PARTITIONS", "Partitions", ""),
            ("WALLS", "Walls", ""),
            ("FLOORS", "Floors", ""),
            ("CEILINGS", "Ceilings", ""),
        ],
        update=_load_types,
    )
    rows: bpy.props.CollectionProperty(type=TypeRow)
    active: bpy.props.IntProperty()
    to: bpy.props.EnumProperty(name="Move To", items=_sheet_choices, description="Where the ticked types go")


class BIM_UL_fork_type_places(bpy.types.UIList):
    def draw_item(self, context, layout_, data, item, icon, active_data, active_property):
        split = layout_.split(factor=0.62)
        row = split.row(align=True)
        row.prop(item, "use", text="")
        row.label(text=item.key)
        split.label(text=item.where, icon="FORWARD" if item.away else "NONE")


class MoveTypes(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_type_sheets_move"
    bl_label = "Move Types"
    bl_description = "Put types on another type sheet than the one their type mark gives. They stay there on updates"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        from bonsai.bim.module.uppstallning import sheets

        if tool.Ifc.get() is None or not tool.Ifc.get_path() or not sheets.kinds_made():
            cls.poll_message_set("Make the type sheets first")
            return False
        return True

    def invoke(self, context, event):
        from bonsai.bim.module.uppstallning import sheets

        s = context.window_manager.fork_type_moves
        there = sheets.kinds_made()
        if s.kind not in there:
            s.kind = there[0]  # loads
        else:
            _load_types(s)
        return context.window_manager.invoke_props_dialog(self, width=460, confirm_text="Move")

    def draw(self, context):
        s = context.window_manager.fork_type_moves
        self.layout.prop(s, "kind", expand=True)
        self.layout.template_list("BIM_UL_fork_type_places", "", s, "rows", s, "active", rows=12)
        self.layout.prop(s, "to")

    def _execute(self, context):
        from bonsai.bim.module.uppstallning import sheets

        s = context.window_manager.fork_type_moves
        keys = [r.key for r in s.rows if r.use]
        if not keys:
            self.report({"ERROR"}, "Tick the types to move")
            return {"CANCELLED"}
        if s.to == "AUTO":
            to = None
        elif s.to == "NEW":
            at = sheets.laid_out(s.kind)
            group = next(group for (group, _page), there in at.items() if keys[0] in there)
            to = group, max(page for g, page in at if g == group) + 1
        else:
            page, group = s.to.split("|", 1)
            to = group, int(page)
        move(s.kind, keys, to)
        _redraw(self, s.kind)
        return {"FINISHED"}


classes = (
    ColumnRow,
    TypeTableSettings,
    BIM_UL_fork_type_columns,
    MoveColumn,
    ResetColumns,
    TableColumns,
    TypeRow,
    TypeMoveSettings,
    BIM_UL_fork_type_places,
    MoveTypes,
)


def register() -> None:
    bpy.types.WindowManager.fork_type_tables = bpy.props.PointerProperty(type=TypeTableSettings)
    bpy.types.WindowManager.fork_type_moves = bpy.props.PointerProperty(type=TypeMoveSettings)


def unregister() -> None:
    del bpy.types.WindowManager.fork_type_tables
    del bpy.types.WindowManager.fork_type_moves
