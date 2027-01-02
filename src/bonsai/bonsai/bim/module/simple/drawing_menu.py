# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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

"""Drawings in Simple: the drawings as tiles in groups, notes to put on them, and what the title block says of them.

A drawing's Status, Date and so on are kept in its property set "Stämpel", where the title block reads them
(drawing/titleblock_data.py). What was filled in on its sheet goes before that, so it is shown here, and changed here."""

import time
from fractions import Fraction

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.drawing import titleblock_data, view_framing
from bonsai.bim.module.drawing.prop import new_drawing_scales
from bonsai.bim.module.sheet_view import title_block

from . import build_here, menus, new_view, notes, view_card
from .menus import Tile

MODE = "DRAWINGS"
FRAME = [(4, 4), (20, 4), (20, 20), (4, 20), (4, 4)]
BAR = (
    ("PLANS", "Plans", [FRAME, [(4, 13), (11, 13), (11, 20)], [(14, 4), (14, 10), (20, 10)]]),
    ("SECTIONS", "Sections", [[(3, 20), (21, 20)], [(5, 20), (5, 9), (12, 4), (19, 9), (19, 20)], [(5, 14), (19, 14)]]),
    ("ELEVATIONS", "Elevations", [[(3, 20), (21, 20)], [(5, 20), (5, 7), (19, 7), (19, 20)], [(8, 10), (11, 10), (11, 14), (8, 14), (8, 10)], [(14, 20), (14, 11), (17, 11), (17, 20)]]),
    ("OTHERS", "Other Views", [[(4, 9), (12, 5), (20, 9), (20, 17), (12, 21), (4, 17), (4, 9), (12, 13), (20, 9)], [(12, 13), (12, 21)]]),
    ("ANNOTATE", "Annotate", [[(4, 17), (20, 17)], [(4, 14), (4, 20)], [(20, 14), (20, 20)], [(8, 4), (16, 4)], [(12, 4), (12, 12)]]),
    ("NEW", "New View", [FRAME, [(12, 8), (12, 16)], [(8, 12), (16, 12)]]),
    ("UPDATE", "All Drawings", [[(19, 8), (15, 5), (10, 5), (6, 8), (5, 12), (6, 16), (10, 19), (15, 19), (19, 16)], [(19, 3), (19, 8), (14, 8)]]),
    ("PANELS", "Panels", [[(3, 5), (21, 5), (21, 19), (3, 19), (3, 5)], [(9, 5), (9, 19)], [(5, 9), (7, 9)], [(5, 12), (7, 12)]]),
    ("BUILD", "Build", [[(3, 8), (15, 12), (15, 21), (3, 17), (3, 8)], [(3, 8), (9, 4), (21, 8), (15, 12)], [(21, 8), (21, 17), (15, 21)]]),
)  # fmt: skip
GROUPS = {
    "PLANS": ("PLAN_VIEW", "REFLECTED_PLAN_VIEW"),
    "SECTIONS": ("SECTION_VIEW",),
    "ELEVATIONS": ("ELEVATION_VIEW",),
}
FIELDS = ("Status", "Handling", "Datum", "SkapadAv", "GodkandAv")  # as they are called in the title block file
_known: tuple = (None, 0.0, [], {})  # drawings and {file of a drawing: its sheets}, looked up at most once a second


def drawings(group: str = "") -> list:
    """The drawings of a group, or all, by name with numbers in order."""
    global _known
    ifc_file = tool.Ifc.get()
    if _known[0] != id(ifc_file) or time.monotonic() - _known[1] > 1:
        found = [
            (a.id(), ifcopenshell.util.element.get_pset(a, "EPset_Drawing", "TargetView") or "", a.Name or "Unnamed")
            for a in ifc_file.by_type("IfcAnnotation")
            if a.ObjectType == "DRAWING"
        ]
        found.sort(key=lambda d: _order(d[2]))
        on_sheets: dict[str, list] = {}
        for sheet in ifc_file.by_type("IfcDocumentInformation"):
            if sheet.Scope == "SHEET":
                for reference in tool.Drawing.get_document_references(sheet):
                    if tool.Drawing.get_reference_description(reference) == "DRAWING":
                        on_sheets.setdefault(reference.Location, []).append(sheet.id())
        _known = (id(ifc_file), time.monotonic(), found, on_sheets)
    views = GROUPS.get(group)
    taken = [v for g in GROUPS.values() for v in g]
    return [d for d in _known[2] if not group or (d[1] in views if views else d[1] not in taken)]


def _order(name: str) -> list:
    import re

    return [(0, int(p), "") if p.isdigit() else (1, 0, p.lower()) for p in re.split(r"(\d+)", name) if p]


def look_again() -> None:
    global _known
    _known = (None, 0.0, [], {})


def active():
    found = tool.Drawing.get_document_props().active_drawing_id
    return next((d for d in drawings() if d[0] == found), None) if found else None


def sheets_of(drawing) -> list:
    drawings()
    document = tool.Drawing.get_drawing_document(drawing)
    return [tool.Ifc.get().by_id(i) for i in _known[3].get(document.Location, ())] if document else []


def stamp(drawing) -> dict[str, str]:
    """What the title block says: the sheet's own fields go before the drawing's."""
    data = dict(ifcopenshell.util.element.get_pset(drawing, titleblock_data.PSET) or {})
    for sheet in sheets_of(drawing)[:1]:
        data.update(title_block.sheet_values(sheet))
    return {k: str(v) for k, v in data.items() if k in FIELDS and v}


def _note(drawing_id: int) -> str:
    drawing = tool.Ifc.get().by_id(drawing_id)
    scale = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "HumanScale")
    data = stamp(drawing)
    return "   ".join(t for t in (scale, data.get("Status"), data.get("Datum")) if t)


_places: dict[tuple, tuple] = {}  # the zoom and place one had, for each way drawings look
_last_way: tuple | None = None


def _way(context) -> tuple | None:
    """The way the open drawing looks; None when the 3D view is not in one."""
    view = getattr(context.space_data, "region_3d", None)
    if view is None or view.view_perspective != "CAMERA" or context.scene.camera is None:
        return None
    axis = context.scene.camera.matrix_world.to_3x3().col[2].normalized()
    return (id(tool.Ifc.get()), *(round(v, 2) + 0.0 for v in axis))


def _show_place(context, before: tuple | None, fitted: bool) -> None:
    """From plan to plan, and back from the 3D view, one stays at the same place. That place means nothing in an
    elevation: there one comes to where one was, and the first time all of it is shown."""
    global _last_way
    view, now = getattr(context.space_data, "region_3d", None), _way(context)
    if now is None:
        return
    _last_way = now
    if fitted or now != before and now not in _places:
        view_card.see_all_of_it(context)
    elif now != before:
        view.view_camera_zoom, view.view_camera_offset = _places[now]


def open_drawing(context, drawing_id: int) -> None:
    before = _way(context) or _last_way  # Blender keeps the zoom of the drawing while one looks in 3D
    if before and (view := getattr(context.space_data, "region_3d", None)):
        _places[before] = view.view_camera_zoom, tuple(view.view_camera_offset)
    bpy.ops.bim.activate_drawing("INVOKE_DEFAULT", True, drawing=drawing_id)
    fitted = view_framing.outgrown(tool.Ifc.get().by_id(drawing_id))
    if fitted:
        bpy.ops.bim.fork_simple_fit_view("EXEC_DEFAULT", True, draw_again=False)
    _show_place(context, before, fitted)


def _open(drawing_id: int):
    def do(context, operator):
        menus.show(MODE, "")
        build_here.stop()
        open_drawing(context, drawing_id)

    return do


def _run(name: str, **settings):
    def do(context, operator):
        menus.show(MODE, "")
        getattr(bpy.ops.bim, name)("INVOKE_DEFAULT", True, **settings)

    return do


def tiles(context, key: str) -> list[Tile]:
    if key == "ANNOTATE":  # they stand in the window at the right; this is for Do Anything
        return notes.tiles()
    if key == "UPDATE":
        return [
            Tile("Update All", _run("fork_simple_update_drawings", every=True)),
            Tile("Publish PDF and DXF", _run("publish_drawing_set")),
            Tile("Names, Status, Dates", _run("fork_simple_drawing_details")),
        ]
    if key == "NEW":
        return new_view.tiles()
    now = tool.Drawing.get_document_props().active_drawing_id
    return [Tile(name, _open(i), _note(i), i == now) for i, _view, name in drawings(key)]


def ready(context, key: str) -> bool:
    if key in ("ANNOTATE", "BUILD"):
        return active() is not None
    return bool(drawings()) if key == "UPDATE" else key in ("NEW", "PANELS") or bool(drawings(key))


def at_first() -> str:
    """The row that is open when one comes here: without drawings, what makes them."""
    return "" if drawings() else "NEW"


def strip(context) -> list[Tile]:
    from bonsai.bim.module.painted_view import frame

    from . import picture_menu

    if frame.is_open(context):
        return picture_menu.tiles(context)
    from . import change_menu

    return view_card.tiles() + change_menu.strip()


def press(context, key: str, operator) -> None:
    from . import modes

    if key == "NEW":
        menus.show(MODE, key)
    elif key == "PANELS":
        modes.toggle_panels(context.window, MODE)
    elif key in ("ANNOTATE", "BUILD") and active() is None:
        operator.report({"INFO"}, f"Open the drawing to {'build' if key == 'BUILD' else 'write on'} first")
    elif key == "BUILD":
        build_here.start(context)
    elif key == "ANNOTATE":
        notes.show(not notes.is_open)
    elif key == "UPDATE" or drawings(key):
        menus.show(MODE, key)
    else:
        operator.report({"INFO"}, "There are none yet. New View makes one")


class NewView(bpy.types.Operator):
    bl_idname = "bim.fork_simple_new_view"
    bl_label = "New View"
    bl_description = "Make a plan, a section, an elevation or a 3D view"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=420, confirm_text="Make the View")

    def draw(self, context):
        p, layout = tool.Drawing.get_document_props(), self.layout
        layout.use_property_split, layout.use_property_decorate = True, False
        layout.prop(p, "target_view", text="Kind")
        if p.target_view != "MODEL_VIEW":
            plan = p.target_view in GROUPS["PLANS"]
            layout.prop(p, "location_hint", text="Storey" if plan else "Looks Towards")
            layout.prop(p, "new_drawing_scale")
            if not plan:
                layout.label(text="It is placed at the 3D cursor (Shift + right click)", icon="CURSOR")
        else:
            layout.label(text="It gets what you see in the 3D view now", icon="INFO")

    def execute(self, context):
        before = {d[0] for d in drawings()}
        bpy.ops.bim.add_drawing("EXEC_DEFAULT", True)
        look_again()
        new = [d[0] for d in drawings() if d[0] not in before]
        if new:
            bpy.ops.bim.activate_drawing("EXEC_DEFAULT", True, drawing=new[0])
        return {"FINISHED"}


class UpdateDrawings(bpy.types.Operator):
    bl_idname = "bim.fork_simple_update_drawings"
    bl_label = "Update All Drawings"
    bl_description = "Draw again from the model as it is now"
    bl_options = {"INTERNAL"}

    every: bpy.props.BoolProperty(options={"SKIP_SAVE"})

    def invoke(self, context, event):
        if not self.every:
            return self.execute(context)
        return context.window_manager.invoke_props_dialog(self, width=360, confirm_text="Update")

    def draw(self, context):
        self.layout.label(text=f"{len(drawings())} drawings are drawn again. Bonsai can't be used meanwhile")

    def execute(self, context):
        from bonsai.bim.module.drawing_publish import publish

        now = active()
        if not self.every and now is None:
            self.report({"WARNING"}, "Open a drawing first")
            return {"CANCELLED"}
        ids = [d[0] for d in drawings()] if self.every else [now[0]]
        wrong = []
        for drawing in [tool.Ifc.get().by_id(i) for i in ids]:
            if error := publish.rebuild_drawing(context, drawing):
                wrong.append(f"{drawing.Name}: {error}")
        if self.every and now is not None:
            bpy.ops.bim.activate_drawing(drawing=now[0], should_view_from_camera=False)
        if wrong:
            self.report({"ERROR"}, f"{len(wrong)} of {len(ids)} could not be updated. {wrong[0]}")
        else:
            self.report({"INFO"}, f"{len(ids)} drawing{'' if len(ids) == 1 else 's'} updated")
        return {"FINISHED"}


# --- Details ---------------------------------------------------------------------------------------------------


LABELS = {key: label for key, label, _choices in title_block.SHEET}
CHOICES = {key: choices for key, _label, choices in title_block.SHEET if choices}
SCALES = [
    ("KEEP", "Other", "A scale that is not in this list; it is left as it is"),
    *(s[:3] for s in new_drawing_scales),
]


def _pick(key: str):
    def update(self, context):
        value = getattr(self, f"pick_{key}")
        if value != "-":
            setattr(self, key, "" if value == "EMPTY" else value)
            setattr(self, f"pick_{key}", "-")

    items = [("-", LABELS[key], ""), *((c, c, "") for c in CHOICES[key]), ("EMPTY", "(empty)", "")]
    return bpy.props.EnumProperty(name=LABELS[key], items=items, update=update)


def _for_all(key: str):
    def update(self, context):
        for row in context.window_manager.fork_drawing_details.rows:
            setattr(row, key, getattr(self, key))

    return update


class DrawingRow(bpy.types.PropertyGroup):
    __annotations__ = {
        "drawing": bpy.props.IntProperty(),
        "name": bpy.props.StringProperty(name="Name"),
        "scale": bpy.props.EnumProperty(name="Scale", items=SCALES),
        **{key: bpy.props.StringProperty(name=LABELS[key]) for key in FIELDS},
        **{f"pick_{key}": _pick(key) for key in FIELDS if key in CHOICES},
    }


class DrawingDetailsProps(bpy.types.PropertyGroup):
    """The table; its own fields are the line that fills in all rows."""

    __annotations__ = {
        "rows": bpy.props.CollectionProperty(type=DrawingRow),
        **{key: bpy.props.StringProperty(name=LABELS[key], update=_for_all(key)) for key in FIELDS},
        **{f"pick_{key}": _pick(key) for key in FIELDS if key in CHOICES},
    }


class DrawingDetails(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_drawing_details"
    bl_label = "Drawing Details"
    bl_description = "Name, scale, status, date and who made the drawings, in one table"
    bl_options = {"UNDO", "INTERNAL"}

    only: bpy.props.IntProperty(options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        look_again()
        p = context.window_manager.fork_drawing_details
        p.rows.clear()
        for key in FIELDS:
            p[key] = ""
        for i, _view, name in drawings():
            if self.only and i != self.only:
                continue
            row, drawing = p.rows.add(), tool.Ifc.get().by_id(i)
            row.drawing, row.name = i, name
            row.scale = _scale(drawing)
            for key, value in stamp(drawing).items():
                setattr(row, key, value)
        if not p.rows:
            self.report({"INFO"}, "There are no drawings yet. New View makes one")
            return {"CANCELLED"}
        return context.window_manager.invoke_props_dialog(self, width=960, confirm_text="Save")

    def draw(self, context):
        p, layout = context.window_manager.fork_drawing_details, self.layout
        col = layout.column(align=True)
        self._line(col, None, "Drawing", "Scale", [LABELS[k] for k in FIELDS])
        for row in p.rows:
            self._line(col, row, typing=bool(self.only))
        if len(p.rows) > 1:
            col.separator()
            self._line(col, p, "Fill in for all", "")
        layout.label(text="Drawings on the same sheet share its title block: change one of them", icon="INFO")

    @staticmethod
    def _line(col, data, name="", scale="", heads=(), typing=False):
        split = col.split(factor=0.3, align=True)
        left = split.split(factor=0.72, align=True)
        fields = split.row(align=True)
        if name:
            left.label(text=name)
            left.label(text=scale)
        else:
            named = left.row(align=True)
            named.activate_init = typing  # its name was clicked: type at once
            named.prop(data, "name", text="")
            left.prop(data, "scale", text="")
        for i, key in enumerate(FIELDS):
            if data is None:
                fields.label(text=heads[i])
                continue
            cell = fields.row(align=True)
            cell.prop(data, key, text="")
            if key in CHOICES:
                cell.prop(data, f"pick_{key}", text="", icon_only=True)

    def _execute(self, context):
        ifc_file, n = tool.Ifc.get(), 0
        names = [row.name.strip() for row in context.window_manager.fork_drawing_details.rows]
        others = {d[2] for d in drawings()} - {
            ifc_file.by_id(r.drawing).Name for r in context.window_manager.fork_drawing_details.rows
        }
        if "" in names or len(set(names)) < len(names) or others & set(names):
            self.report({"ERROR"}, "Every drawing needs a name of its own. Nothing was changed")
            return {"CANCELLED"}
        rows = list(context.window_manager.fork_drawing_details.rows)
        before = [stamp(ifc_file.by_id(r.drawing)) for r in rows]  # two of them may be on one sheet
        for row, old in zip(rows, before):
            n += self._store(ifc_file, ifc_file.by_id(row.drawing), row, old)
        look_again()
        if n:
            tool.Drawing.import_drawings()
        self.report({"INFO"}, f"{n} drawing{'' if n == 1 else 's'} changed" if n else "Nothing was changed")
        return {"FINISHED"} if n else {"CANCELLED"}

    @staticmethod
    def _store(ifc_file, drawing, row, before) -> bool:
        import bonsai.core.drawing

        changed = False
        new = {key: getattr(row, key).strip() for key in FIELDS}
        new = {k: v or None for k, v in new.items() if v != before.get(k, "")}
        if new:
            for sheet in sheets_of(drawing):
                own = title_block.sheet_values(sheet)
                if own.keys() & new.keys():
                    title_block.store(sheet, {}, {**own, **{k: v or "" for k, v in new.items() if k in own}})
            pset = ifcopenshell.util.element.get_pset(drawing, titleblock_data.PSET)
            pset = (
                ifc_file.by_id(pset["id"])
                if pset
                else ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=titleblock_data.PSET)
            )
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=new)
            changed = True
        if row.scale != "KEEP" and row.scale != _scale(drawing):
            if tool.Ifc.get_object(drawing) is None:
                tool.Drawing.import_drawing(drawing)
            view_framing.set_scale(drawing, row.scale)
            changed = True
        if row.name.strip() != drawing.Name:
            if tool.Ifc.get_object(drawing) is None:
                tool.Drawing.import_drawing(drawing)
            bonsai.core.drawing.update_drawing_name(tool.Ifc, tool.Drawing, drawing=drawing, name=row.name.strip())
            changed = True
        return changed


def _scale(drawing) -> str:
    """As in the list, or KEEP."""
    try:
        ratio = Fraction(str(ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "Scale")))
        return next((s[0] for s in new_drawing_scales if Fraction(s[0].split("|")[1]) == ratio), "KEEP")
    except ValueError:
        return "KEEP"


def register() -> None:
    bpy.types.WindowManager.fork_drawing_details = bpy.props.PointerProperty(type=DrawingDetailsProps)


def unregister() -> None:
    del bpy.types.WindowManager.fork_drawing_details
