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

"""Sheets in Simple: the bar in the order the work is done - open a sheet, put views, pictures and texts on it, fill in
the title block, bring it up to date, publish - and the card for what is clicked on the sheet."""

import time

import bpy

import bonsai.tool as tool
from bonsai.bim.module.sheet_view import draw_on_sheet, marks, pictures, session, up_to_date, views

from . import card, change_menu, menus, modes, picture_menu, sheet_set
from .menus import Tile

MODE = "SHEETS"
PAPER = [(5, 3), (15, 3), (19, 7), (19, 21), (5, 21), (5, 3)]
BAR = (
    ("SHEETS", "Sheets", [PAPER, [(15, 3), (15, 7), (19, 7)]]),
    ("VIEWS", "Add Views", [[(3, 5), (21, 5), (21, 19), (3, 19), (3, 5)], [(6, 8), (13, 8), (13, 16), (6, 16), (6, 8)], [(17, 9), (17, 15)], [(15, 12), (19, 12)]]),
    ("PICTURE", "Add Picture", [[(3, 5), (21, 5), (21, 19), (3, 19), (3, 5)], [(3, 17), (9, 10), (14, 15), (17, 12), (21, 16)]]),
    ("WRITE", "Text and Lines", [[(4, 6), (4, 4), (14, 4), (14, 6)], [(9, 4), (9, 14)], [(7, 14), (11, 14)], [(4, 20), (20, 20)]]),
    ("NEW", "New Sheets", [PAPER, [(12, 9), (12, 17)], [(8, 13), (16, 13)]]),
    ("CHANGES", "Changes", [[(6, 15), (3, 11), (6, 7), (9, 3), (14, 4), (19, 5), (21, 10), (18, 15), (12, 17), (6, 15)], [(16, 16), (20, 21)]]),
    ("PUBLISH", "Publish", [[(12, 15), (12, 3)], [(7, 8), (12, 3), (17, 8)], [(4, 14), (4, 20), (20, 20), (20, 14)]]),
    ("PANELS", "Panels", [[(3, 5), (21, 5), (21, 19), (3, 19), (3, 5)], [(9, 5), (9, 19)], [(5, 9), (7, 9)], [(5, 12), (7, 12)]]),
)  # fmt: skip
ON_A_SHEET = ("VIEWS", "PICTURE", "WRITE")
_known: tuple = (None, 0.0, [])  # looked up at most once a second
_made = None  # the file in which a sheet was made from another tab, until one comes here


def sheets() -> list[tuple[int, str]]:
    """(id, number and name), by number."""
    global _known
    ifc_file = tool.Ifc.get()
    if _known[0] != id(ifc_file) or time.monotonic() - _known[1] > 1:
        found = [d for d in ifc_file.by_type("IfcDocumentInformation") if d.Scope == "SHEET"]
        names = [(d.id(), f"{tool.Drawing.get_sheet_identification(d) or ''}  {d.Name or ''}".strip()) for d in found]
        _known = (id(ifc_file), time.monotonic(), sorted(names, key=lambda n: n[1].lower()))
    return _known[2]


def look_again() -> None:
    global _known
    _known = (None, 0.0, [])


def is_open() -> bool:
    return session.collection() is not None and session.sheet() is not None


def ready(context, key: str) -> bool:
    if key == "SHEETS":
        return bool(sheets())
    return is_open() or key not in ON_A_SHEET


def open_sheet(sheet: int):
    def do(context, operator):
        props = tool.Drawing.get_document_props()
        if not any(s.is_sheet and s.ifc_definition_id == sheet for s in props.sheets):
            bpy.ops.bim.load_sheets()
        props.active_sheet_index = next(
            i for i, s in enumerate(props.sheets) if s.is_sheet and s.ifc_definition_id == sheet
        )
        menus.show(MODE, "")
        bpy.ops.bim.fork_sheet_view_open("EXEC_DEFAULT", True)

    return do


def show_chosen(context) -> None:
    """Open the sheet that was just made, for one who works with sheets: it is chosen in the list already."""
    global _made
    look_again()
    if modes.mode_of(context.workspace) != MODE:
        _made = id(tool.Ifc.get())
        return
    try:
        bpy.ops.bim.fork_sheet_view_open()
    except RuntimeError as e:
        print(f"The new sheet was not opened: {e}")


def open_made(window) -> None:
    """On the way to this tab: a sheet that was made from the model is what one comes to see."""
    global _made
    made, _made = _made, None
    area = modes._biggest(window.screen)
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    if made is None or made != id(tool.Ifc.get()) or area.type != "VIEW_3D" or region is None:
        return
    with bpy.context.temp_override(window=window, screen=window.screen, area=area, region=region):
        try:
            bpy.ops.bim.fork_sheet_view_open("EXEC_DEFAULT", True)
            menus.show(MODE, "")
        except RuntimeError as e:
            print(f"The new sheet was not opened: {e}")


def _new_sheet(context, operator) -> None:
    global _known
    before = {i for i, _name in sheets()}
    tool.Drawing.get_document_props().titleblock = sheet_set.paper()
    bpy.ops.bim.add_sheet("EXEC_DEFAULT", True)
    _known = (None, 0.0, [])
    if made := [i for i, _name in sheets() if i not in before]:
        open_sheet(made[0])(context, operator)
        operator.report({"INFO"}, "Click its name to give it a number and a name")


def _run(name: str, **settings):
    def do(context, operator):
        menus.show(MODE, "")
        getattr(bpy.ops.bim, name)("INVOKE_DEFAULT", True, **settings)

    return do


def tiles(context, key: str) -> list[Tile]:
    if key == "WRITE":
        return [
            Tile("Text", _run("fork_sheet_write")),
            Tile("Line", _run("fork_sheet_draw", shape="LINE")),
            Tile("Rectangle", _run("fork_sheet_draw", shape="RECTANGLE")),
            Tile("Revision Cloud", _run("fork_sheet_draw_cloud"), "round a change"),
            Tile("Cloud Around", _run("fork_sheet_draw_cloud", around=True), "what is selected"),
        ]
    if key.startswith(change_menu.KEY):
        return change_menu.tiles(context, key)
    if key == "NEW":
        left = len(sheet_set.waiting())
        every = [Tile("All Views on Sheets", _run("fork_simple_views_on_sheets"), f"{left} to place")] if left else []
        return [
            *every,
            Tile("Empty Sheet", _new_sheet, sheet_set.paper()),
            Tile("One for Each Storey", _run("fork_sheet_series"), "as the chosen plan sheet"),
            Tile("Types", _run("fork_type_sheets"), "doors, windows, walls"),
            Tile("Rooms", _run("fork_rumsuppstallning"), "every wall of a room"),
            Tile("Stairs", _run("fork_stair_sheets"), "a section and every plan"),
            Tile("Balconies", _run("fork_balcony_sheets"), "each type and how many"),
            Tile("Object", _run("fork_object_sheet"), "what is selected"),
            Tile("Paper", lambda c, o: sheet_set.next_paper(), sheet_set.paper()),
        ]
    now = session.sheet().id() if is_open() else 0
    return [Tile(name, open_sheet(i), "", i == now) for i, name in sheets()]


def at_first() -> str:
    """The row that is open when one comes here: the sheets to choose from, or what makes them."""
    return "" if is_open() else "SHEETS" if sheets() else "NEW"


def strip(context) -> list[Tile]:
    if not is_open():
        return change_menu.strip()
    now = session.sheet()
    name = next((name for i, name in sheets() if i == now.id()), now.Name or "")
    out = [Tile(name, _run("fork_simple_sheet_name"), "Change its number and name")]
    out.append(Tile("Title Block", _run("fork_title_block_edit"), "Fill in status, date, client and more"))
    out.append(Tile("Arrange", _run("fork_sheet_arrange"), "Lay out the views, pictures and texts on the sheet"))
    out.append(Tile("Fit", _run("fork_sheet_view_frame"), "Show the whole sheet"))
    out.append(Tile("Delete", _run("fork_simple_delete_sheet"), "Take the sheet away. The drawings on it stay"))
    if old := len(up_to_date.stale):
        what = "1 Old View" if old == 1 else f"{old} Old Views"
        about = "The model has changed since the views with an orange frame were drawn. Draw them again"
        out.append(Tile(f"Update {what}", _run("fork_sheet_views_update"), about, True))
    return out + change_menu.strip()


def press(context, key: str, operator) -> None:
    from . import modes

    if key == "PANELS":
        modes.toggle_panels(context.window, MODE)
    elif key == "SHEETS" and not sheets():
        operator.report({"INFO"}, "There are none yet. New Sheets makes one")
    elif not ready(context, key):
        operator.report({"INFO"}, "Open a sheet first")
        menus.show(MODE, "SHEETS" if sheets() else "")
    elif key in ("SHEETS", "WRITE", "NEW", "CHANGES"):
        menus.show(MODE, key)
    else:
        name = {
            "VIEWS": "fork_sheet_view_add",
            "PICTURE": "fork_sheet_picture_add",
            "PUBLISH": "publish_drawing_set",
        }[key]
        menus.run(context, Tile(next(n for k, n, _i in BAR if k == key), _run(name)), operator)


# --- the card for what is clicked on the sheet -----------------------------------------------------------------


def _active():
    return bpy.context.view_layer.objects.active


def _do(name: str, **settings):
    return lambda: getattr(bpy.ops.bim, name)("INVOKE_DEFAULT", True, **settings)


def _enter() -> None:
    bpy.ops.bim.fork_sheet_enter_view("INVOKE_DEFAULT", True, ref=_active()[session.REF])


def _write() -> None:
    bpy.ops.bim.fork_sheet_write("INVOKE_DEFAULT", True, edit=_active().name)


ITEMS = {
    "SHEET_ENTER": card.Item("Go Into View", card.BUTTON, None, _enter, "Open the drawing to change it. Or double click it"),
    "SHEET_CROP": card.Item("Crop", card.BUTTON, None, _do("fork_sheet_crop"), "Choose how much of it is shown"),
    "SHEET_TITLE": card.Item("Title On/Off", card.BUTTON, None, _do("fork_sheet_view_titles"), "Number, name and scale under the view"),
    "SHEET_REMOVE": card.Item("Take Off Sheet", card.BUTTON, None, _do("fork_sheet_view_remove_view"), "The drawing itself stays in the project"),
    "SHEET_AGAIN": card.Item("Take Again", card.BUTTON, None, _do("fork_simple_pictures_again"), "The same picture of the model as it is now"),
    "SHEET_LOOK_FROM": card.Item("Change the View", card.BUTTON, None, _do("fork_simple_picture_view"), "Go to where it was taken from"),
    "SHEET_LARGEST": card.Item("Fill the Sheet", card.BUTTON, None, _do("fork_simple_largest_picture"), "As large as the paper has room for, in the middle"),
    "SHEET_CAPTION": card.Item("Width and Caption", card.BUTTON, None, _do("fork_simple_caption"), "Its width on paper, and the text under it"),
    "SHEET_COLUMN": card.Item("Size and Column", card.BUTTON, None, _do("fork_simple_text_size"), "Any height, and how wide its column is"),
    "SHEET_CLOUD": card.Item("Edit Words", card.BUTTON, None, _do("fork_cloud_words"), "What has been changed. Also in the change memo"),
    "SHEET_TEXT": card.Item("Edit Text", card.BUTTON, None, _write, "Or double click it"),
}  # fmt: skip
PENS = {f"SHEET_PEN_{p}": card.Item(f"Pen {p:g}", card.BUTTON, None, _do("fork_sheet_mark_style", pen=p), "Thickness in mm") for p in marks.PENS}  # fmt: skip
DASHES = {
    f"SHEET_{key}": card.Item(name, card.BUTTON, None, _do("fork_sheet_mark_style", dash=key), "Kind of line")
    for key, name in (("SOLID", "Solid"), ("DASHED", "Dashed"), ("DASHDOT", "Dash-dot"))
}
HEIGHTS = {
    f"SHEET_HIGH_{h:g}": card.Item(name, card.BUTTON, None, _do("fork_sheet_mark_style", height=h), f"{h:g} mm high")
    for name, h in (
        ("Title", 40.0),
        ("Large", 20.0),
        ("Heading", 10.0),
        ("Body", 5.0),
        ("Caption", 3.5),
        ("Small", 2.5),
    )
}
card.ITEMS.update({**ITEMS, **PENS, **DASHES, **HEIGHTS})


def shown(context) -> card.Card | None:
    active, col = context.view_layer.objects.active, session.collection()
    if col is None or active is None or active.name not in col.objects or not active.select_get():
        return None
    chosen = [o for o in col.objects if o.select_get()]
    if session.REF in active:
        crops = views.CropView.poll(context)
        keys = (
            ("SHEET_ENTER", "SHEET_CROP", "SHEET_TITLE", "SHEET_REMOVE") if crops else ("SHEET_TITLE", "SHEET_REMOVE")
        )
        title = active.name
    elif active in pictures.objects():
        keys, title = ("SHEET_CAPTION", "SHEET_LARGEST"), "Picture"
        if picture_menu.can_be_taken_again(context):
            keys = ("SHEET_AGAIN", "SHEET_LOOK_FROM", *keys)
    elif active in draw_on_sheet.chosen(context, "text"):
        keys, title = ("SHEET_TEXT", *HEIGHTS, "SHEET_COLUMN"), "Text"
    elif active in draw_on_sheet.chosen(context, "line"):
        keys, title = (*PENS, *DASHES), "Line"
    elif active in draw_on_sheet.chosen(context, "cloud"):
        keys, title = ("SHEET_CLOUD",), "Revision Cloud"
    else:
        return None
    if len(chosen) > 1:
        title = f"{len(chosen)} selected"
    return card.Card(chosen, tuple(o.name for o in chosen), title, [(k, card.ITEMS[k], True) for k in keys], clear=True)


class SheetName(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_sheet_name"
    bl_label = "Number and Name"
    bl_description = "Change the number and the name of the open sheet"
    bl_options = {"REGISTER", "UNDO"}

    number: bpy.props.StringProperty(name="Number")
    name: bpy.props.StringProperty(name="Name")
    sheet_id: bpy.props.IntProperty(options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        return is_open()

    def invoke(self, context, event):
        now = session.sheet()
        self.sheet_id = now.id()
        self.number, self.name = tool.Drawing.get_sheet_identification(now) or "", now.Name or ""
        return context.window_manager.invoke_props_dialog(self, width=420, confirm_text="Save")

    def draw(self, context):
        self.layout.prop(self, "number")
        row = self.layout.row()
        row.activate_init = True  # the name can be typed at once
        row.prop(self, "name")

    def _execute(self, context):
        import bonsai.core.drawing
        from bonsai.bim.module.sheet_view import display

        ifc_file, number, name = tool.Ifc.get(), self.number.strip(), self.name.strip()
        others = {
            (tool.Drawing.get_sheet_identification(d) or "").lower()
            for d in ifc_file.by_type("IfcDocumentInformation")
            if d.Scope == "SHEET" and d.id() != self.sheet_id
        }
        if not number or not name or number.lower() in others:
            why = "Another sheet has that number" if number and name else "A sheet needs both a number and a name"
            self.report({"ERROR"}, f"{why}. Nothing was changed")
            return {"CANCELLED"}
        session.store()
        sheet = ifc_file.by_id(self.sheet_id)
        bonsai.core.drawing.rename_sheet(tool.Ifc, tool.Drawing, sheet=sheet, identification=number, name=name)
        tool.Drawing.import_sheets()
        look_again()
        display.load()
        display.redraw()
        return {"FINISHED"}


class DeleteSheet(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_delete_sheet"
    bl_label = "Delete the Sheet"
    bl_description = "Take the open sheet away. The drawings on it stay in the project"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return is_open()

    def invoke(self, context, event):
        now = session.sheet()
        return context.window_manager.invoke_confirm(
            self,
            event,
            title=f"Delete sheet {tool.Drawing.get_sheet_identification(now) or ''} {now.Name or ''}?",
            message="Its texts and lines go away, and its file. The drawings on it stay in the project.",
            confirm_text="Delete",
        )

    def _execute(self, context):
        import bonsai.core.drawing

        sheet = session.sheet()
        session.close()
        bonsai.core.drawing.remove_sheet(tool.Ifc, tool.Drawing, sheet=sheet)
        look_again()
        menus.show(MODE, at_first())
        return {"FINISHED"}


class LargestPicture(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_largest_picture"
    bl_label = "Fill the Sheet"
    bl_description = "As large as the paper has room for, in the middle"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _active() in pictures.objects()

    def _execute(self, context):
        from bonsai.bim.module.sheet_view import display

        pictures.fill_sheet(_active())
        session.store()
        display.redraw()
        return {"FINISHED"}


class TextSize(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_text_size"
    bl_label = "Size and Column"
    bl_description = "The height of the text on paper, and the width of its column"
    bl_options = {"REGISTER", "UNDO"}

    height: bpy.props.FloatProperty(name="Height (mm)", min=1, max=200, precision=1)
    width: bpy.props.FloatProperty(
        name="Column Width (mm)", min=0, max=2000, precision=0, description="0: lines are as long as they were typed"
    )

    @classmethod
    def poll(cls, context):
        return bool(draw_on_sheet.chosen(context, "text"))

    def invoke(self, context, event):
        text = draw_on_sheet.chosen(context, "text")[0]
        self.height, self.width = text[marks.HEIGHT], text.get(marks.WIDTH, 0.0)
        return context.window_manager.invoke_props_dialog(self, width=360, confirm_text="Done")

    def draw(self, context):
        self.layout.use_property_split, self.layout.use_property_decorate = True, False
        self.layout.prop(self, "height")
        self.layout.prop(self, "width")
        self.layout.label(text="0: lines are as long as they were typed")

    def _execute(self, context):
        bpy.ops.bim.fork_sheet_mark_style(height=self.height, width=self.width)
        session.store()
        return {"FINISHED"}


class Caption(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_caption"
    bl_label = "Width and Caption"
    bl_description = "The width of the picture on paper, and the text under it"
    bl_options = {"REGISTER", "UNDO"}

    width: bpy.props.FloatProperty(name="Width (mm)", min=5, max=2000, precision=0)
    text: bpy.props.StringProperty(name="Caption")
    height: bpy.props.EnumProperty(name="Text Height", items=[(str(h), f"{h:g}", "") for h in pictures.CAPTION_SIZES])

    @classmethod
    def poll(cls, context):
        return _active() in pictures.objects()

    def invoke(self, context, event):
        picture = _active()
        self.width = pictures.size(picture)[0]
        self.text = picture.get(pictures.CAPTION, "")
        now = pictures.caption_height(picture)
        self.height = str(min(pictures.CAPTION_SIZES, key=lambda h: abs(h - now)))
        return context.window_manager.invoke_props_dialog(self, width=420, confirm_text="Done")

    def draw(self, context):
        self.layout.prop(self, "width")
        self.layout.prop(self, "text")
        self.layout.row(align=True).prop(self, "height", expand=True)

    def _execute(self, context):
        from bonsai.bim.module.sheet_view import display

        picture = _active()
        picture[pictures.CAPTION], picture[pictures.CAPTION_HEIGHT] = self.text, float(self.height)
        pictures.set_width(picture, self.width)
        session.store()
        display.redraw()
        return {"FINISHED"}
