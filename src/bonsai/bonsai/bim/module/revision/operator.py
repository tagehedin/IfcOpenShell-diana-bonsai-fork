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

"""What can be done with a change memo (ändrings-PM): start, change, issue, take back, delete, and make its sheets."""

import datetime

import bpy

import bonsai.tool as tool
from bonsai.bim.module.revision import cloud, clouds, core, pages

LACKS = (
    "This project is IFC2X3, which has no dates for documents: change memos need IFC4. Clouds can be drawn all the same"
)


def _poll(cls) -> bool:
    ifc_file = tool.Ifc.get()
    if ifc_file is None:
        cls.poll_message_set("Open or start an IFC project first.")
        return False
    if not core.supported(ifc_file):
        cls.poll_message_set(LACKS)
        return False
    return True


def _open_sheet_is_stored() -> None:
    """What was just done on the open sheet counts too."""
    from bonsai.bim.module.sheet_view import session

    session.store()
    clouds.forget()


def _redraw() -> None:
    clouds.follow()
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()


def _date(text: str) -> str:
    """Empty: today. Also 20270201, but it is always written with the lines."""
    text = text.strip()
    return (datetime.date.fromisoformat(text) if text else datetime.date.today()).isoformat()


class MemoFields:
    """What is said about a change memo."""

    __annotations__ = {
        "number": bpy.props.IntProperty(name="Number", min=1),
        "title": bpy.props.StringProperty(
            name="Title", description="In a few words, for instance Nya dörrar i källaren", maxlen=120
        ),
        "date": bpy.props.StringProperty(name="Date", description="YYYY-MM-DD; empty: today"),
        "status": bpy.props.EnumProperty(name="Status", items=[(s, s, "") for s in core.STATUSES]),
        "approved": bpy.props.StringProperty(name="Approved by"),
    }

    def read(self, memo=None) -> None:
        ifc_file = tool.Ifc.get()
        last = next((i for i in reversed(core.issues(ifc_file)) if i.IntendedUse), None)
        self.number = core.number_of(memo) if memo else core.next_number(ifc_file)
        self.title = pages._title(memo)
        self.date = (core.date_of(memo) if memo else "") or datetime.date.today().isoformat()
        status = (memo or last).IntendedUse if memo or last else ""
        self.status = status if status in core.STATUSES else core.STATUSES[0]
        self.approved = core.approved_by(memo or last) if memo or last else ""

    def draw_fields(self, layout) -> None:
        layout.use_property_split, layout.use_property_decorate = True, False
        layout.prop(self, "number")
        row = layout.row()
        row.activate_init = True
        row.prop(self, "title")
        layout.prop(self, "date")
        layout.row().prop(self, "status", expand=True)
        layout.prop(self, "approved")

    def checked(self) -> bool:
        self.title, self.approved = cloud.clean(self.title), cloud.clean(self.approved)
        try:
            self.date = _date(self.date)
        except ValueError:
            self.report({"ERROR"}, "The date must be YYYY-MM-DD. Nothing was changed")
            return False
        return True


class NewMemo(MemoFields, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.revision_new_memo"
    bl_label = "New PM"
    bl_description = "Start the next change memo. The clouds that are drawn belong to it until it is issued"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _poll(cls):
            return False
        if memo := core.open_memo(tool.Ifc.get()):
            cls.poll_message_set(f"{core.label(memo)} is still open. Issue it first")
            return False
        return True

    def invoke(self, context, event):
        self.read()
        return context.window_manager.invoke_props_dialog(self, width=420, confirm_text="Start")

    def draw(self, context):
        self.draw_fields(self.layout)

    def _execute(self, context):
        if not self.checked():
            return {"CANCELLED"}
        try:
            memo = core.add_memo(tool.Ifc.get(), self.number, self.title, self.date, self.status, self.approved)
        except ValueError as error:
            self.report({"ERROR"}, f"{error}. Nothing was changed")
            return {"CANCELLED"}
        _redraw()
        self.report({"INFO"}, f"{core.label(memo)} is open. Draw clouds round what is changed, then issue it")


class EditMemo(MemoFields, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.revision_edit_memo"
    bl_label = "Change the PM"
    bl_description = "Its number, title, date, status and who approved it. The sheets it was issued to follow"
    bl_options = {"REGISTER", "UNDO"}

    memo_id: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})

    poll = classmethod(lambda cls, context: _poll(cls))

    def invoke(self, context, event):
        self.read(tool.Ifc.get().by_id(self.memo_id))
        return context.window_manager.invoke_props_dialog(self, width=420, confirm_text="Save")

    def draw(self, context):
        self.draw_fields(self.layout)

    def _execute(self, context):
        if not self.checked():
            return {"CANCELLED"}
        ifc_file = tool.Ifc.get()
        memo = ifc_file.by_id(self.memo_id)
        _open_sheet_is_stored()
        before = core.number_of(memo)
        try:
            core.edit_memo(ifc_file, memo, self.number, self.title, self.date, self.status, self.approved)
        except ValueError as error:
            self.report({"ERROR"}, f"{error}. Nothing was changed")
            return {"CANCELLED"}
        if self.number != before:
            clouds.renumber(ifc_file, before, self.number)
            pages.renumber(before, self.number)
            tool.Drawing.import_sheets()
        _redraw()


class IssueMemo(MemoFields, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.revision_issue_memo"
    bl_label = "Issue the PM"
    bl_description = (
        "The sheets with clouds of this change memo get their next letter, and its number, date and status in their "
        "title blocks. Other sheets can be ticked too"
    )
    bl_options = {"UNDO"}  # no panel afterwards: it would issue again, with the ticks from before

    shown: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})  # the window has been filled in
    make_memo: bpy.props.BoolProperty(
        name="Make the PM as a sheet", default=True, description="An A4 that lists what was changed on each sheet"
    )

    @classmethod
    def poll(cls, context):
        if not _poll(cls):
            return False
        if core.open_memo(tool.Ifc.get()) is None:
            cls.poll_message_set("There is no open PM. New PM starts one, and so does the first cloud")
            return False
        if not tool.Ifc.get_path():
            cls.poll_message_set("Save the project first: the PM becomes a sheet, and sheets are files beside it")
            return False
        return True

    def invoke(self, context, event):
        ifc_file = tool.Ifc.get()
        memo = core.open_memo(ifc_file)
        clouds.forget()
        self.read(memo)
        self.shown = True
        if not core.approved_by(memo):
            last = next((i for i in reversed(core.issues(ifc_file)) if core.approved_by(i)), None)
            self.approved = core.approved_by(last) if last else ""
        list_sheets(context, memo)
        return context.window_manager.invoke_props_dialog(self, width=640, confirm_text="Issue")

    def draw(self, context):
        props, layout = context.scene.BIMRevisionProperties, self.layout
        self.draw_fields(layout.column())
        layout.separator()
        chosen = sum(c.chosen for c in props.choices)
        row = layout.row()
        row.label(text=f"{chosen} of {len(props.choices)} sheets get a new letter")
        row.operator("bim.revision_choose_all", text="All").chosen = True
        row.operator("bim.revision_choose_all", text="None").chosen = False
        rows = min(max(len(props.choices), 3), 14)
        layout.template_list("BIM_UL_revision_sheets", "", props, "choices", props, "active_choice", rows=rows)
        if left := sum(bool(c.clouds) and not c.chosen for c in props.choices):
            text = "1 sheet with clouds is" if left == 1 else f"{left} sheets with clouds are"
            layout.label(text=f"{text} not ticked: those clouds are not printed, and not in the PM", icon="ERROR")
        else:
            layout.label(text="")  # so that the window does not move under the pointer when one is unticked
        if props.without_words:
            one = props.without_words == 1
            text = "1 cloud has no words" if one else f"{props.without_words} clouds have no words"
            layout.label(text=f"{text}: the PM can't say what was changed there", icon="ERROR")
        layout.prop(self, "make_memo")

    def _execute(self, context):
        ifc_file, props = tool.Ifc.get(), context.scene.BIMRevisionProperties
        memo = core.open_memo(ifc_file)
        _open_sheet_is_stored()
        if not self.shown:  # called without the window: as it stands
            self.read(memo)
            list_sheets(context, memo)
        if not self.checked():
            return {"CANCELLED"}
        chosen = [ifc_file.by_id(c.sheet_id) for c in props.choices if c.chosen]
        if not chosen:
            self.report({"ERROR"}, "Tick at least one sheet. Nothing was changed")
            return {"CANCELLED"}
        before = core.number_of(memo)
        try:
            core.edit_memo(ifc_file, memo, self.number, self.title, self.date, self.status, self.approved)
        except ValueError as error:
            self.report({"ERROR"}, f"{error}. Nothing was changed")
            return {"CANCELLED"}
        if self.number != before:
            clouds.renumber(ifc_file, before, self.number)
            pages.renumber(before, self.number)
        clouds.adopt(ifc_file, memo)
        core.issue_memo(ifc_file, memo, chosen)
        clouds.forget()
        if self.make_memo:
            pages.make(pages.MEMO, self.number)
        if pages.made(pages.LIST):
            pages.make(pages.LIST)
        tool.Drawing.import_sheets()
        _redraw()
        what = "1 sheet has" if len(chosen) == 1 else f"{len(chosen)} sheets have"
        self.report({"INFO"}, f"{core.label(memo)} is issued: {what} a new letter")


def list_sheets(context, memo) -> None:
    """The sheets to tick: those with clouds first, and the drawing list, which changes with them."""
    props, index, number = context.scene.BIMRevisionProperties, clouds.index(), core.number_of(memo)
    props.choices.clear()
    rows, without = [], set()
    for sheet in index.sheets:
        page = pages.page_of(sheet)
        if page and page.kind == pages.MEMO:
            continue
        found = index.of_sheet(sheet, number)
        without.update(id(c) if isinstance(c, dict) else c.id() for words, c in found if not words.strip())
        rows.append((not found, page is None, pages._by_number(sheet), sheet, found, page))
    for not_found, _other, _key, sheet, found, page in sorted(rows, key=lambda r: r[:3]):
        item = props.choices.add()
        item.sheet_id, item.chosen = sheet.id(), bool(found or page)
        item.label = f"{tool.Drawing.get_sheet_identification(sheet) or ''}  {sheet.Name or ''}".strip()
        item.letters = f"{core.letter_of(sheet) or core.NO_REVISION}  >  {core.next_letter(sheet)}"
        item.clouds = len(found)
    props.without_words = len(without)


class TakeBackMemo(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.revision_take_back"
    bl_label = "Take Back"
    bl_description = "The sheets get back the letter, date and status they had before this PM, and it is open again"
    bl_options = {"REGISTER", "UNDO"}

    memo_id: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})

    poll = classmethod(lambda cls, context: _poll(cls))

    def invoke(self, context, event):
        memo = tool.Ifc.get().by_id(self.memo_id)
        n = len(core.sheets_of(tool.Ifc.get(), memo))
        return context.window_manager.invoke_confirm(
            self,
            event,
            title=f"Take back {core.label(memo)}?",
            message=f"{'1 sheet gets' if n == 1 else f'{n} sheets get'} back the letter, date and status from before it. "
            "Its clouds stay.",
            confirm_text="Take Back",
        )

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        memo = ifc_file.by_id(self.memo_id)
        if memo != core.last(ifc_file):
            self.report({"ERROR"}, "Only the last PM can be taken back. Nothing was changed")
            return {"CANCELLED"}
        try:
            n = core.take_back(ifc_file, memo)
        except ValueError as error:
            self.report({"ERROR"}, f"{error}. Nothing was changed")
            return {"CANCELLED"}
        tool.Drawing.import_sheets()
        _redraw()
        self.report({"INFO"}, f"{core.label(memo)} is open again, and {n} sheet{'' if n == 1 else 's'} as before it")


class DeleteMemo(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.revision_delete_memo"
    bl_label = "Delete the PM"
    bl_description = "Take away the open PM and its clouds"
    bl_options = {"REGISTER", "UNDO"}

    memo_id: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})

    poll = classmethod(lambda cls, context: _poll(cls))

    def invoke(self, context, event):
        clouds.forget()
        memo = tool.Ifc.get().by_id(self.memo_id)
        n = clouds.index().count(core.number_of(memo))
        what = {0: "It has no clouds.", 1: "Its cloud goes too."}.get(n, f"Its {n} clouds go too.")
        if pages.made(pages.MEMO, core.number_of(memo)):
            what += " And the sheet with the PM."
        return context.window_manager.invoke_confirm(
            self, event, title=f"Delete {core.label(memo)}?", message=what, confirm_text="Delete"
        )

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        memo = ifc_file.by_id(self.memo_id)
        if not core.is_open(memo):
            self.report({"ERROR"}, "It has been issued. Take it back first")
            return {"CANCELLED"}
        _open_sheet_is_stored()
        number, name = core.number_of(memo), core.label(memo)
        kept = [s for s in pages.made(pages.MEMO, number).values() if not pages.remove(s)]
        n = clouds.delete(ifc_file, number)
        core.remove_issue(ifc_file, memo)
        tool.Drawing.import_sheets()
        _redraw()
        text = f"{name} is deleted" + (f", with {n} clouds" if n else "")
        if kept:
            names = ", ".join(tool.Drawing.get_sheet_identification(s) or "" for s in kept)
            text += f". The sheet {names} is left, as there are views on it"
        self.report({"INFO"}, text)


class ShowClouds(bpy.types.Operator):
    bl_idname = "bim.revision_show_clouds"
    bl_label = "Show Its Clouds"
    bl_description = "On the screen only: what is printed stays as it is. Once more goes back"
    bl_options = {"INTERNAL"}

    number: bpy.props.IntProperty()

    def execute(self, context):
        clouds.look_at(0 if clouds.looking() == self.number else self.number)
        for area in context.screen.areas if context.screen else ():
            area.tag_redraw()
        return {"FINISHED"}


class MakePages(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.revision_make_pages"
    bl_label = "Make Its Sheets"
    bl_description = "Make or update the PM, or the list of all sheets, as A4 sheets in the project"
    bl_options = {"REGISTER", "UNDO"}

    kind: bpy.props.EnumProperty(items=[(k, k, "") for k in (pages.LIST, pages.MEMO)], options={"HIDDEN", "SKIP_SAVE"})
    number: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            return False
        if not tool.Ifc.get_path():
            cls.poll_message_set("Save the project first: sheets are files beside it")
            return False
        return True

    @classmethod
    def description(cls, context, properties):
        if properties.kind == pages.MEMO:
            return "An A4 with what was changed on each sheet, from the words of the clouds"
        return "A4 pages with number, scale, status, date and letter of every sheet"

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        if self.kind == pages.MEMO:
            if not core.supported(ifc_file):
                self.report({"ERROR"}, LACKS)
                return {"CANCELLED"}
            memo = core.by_number(ifc_file, self.number)
            if memo is None:
                self.report({"ERROR"}, "There is no such PM")
                return {"CANCELLED"}
        elif not pages.listed():
            self.report({"ERROR"}, "There are no sheets to list yet")
            return {"CANCELLED"}
        _open_sheet_is_stored()
        found, new = pages.make(self.kind, self.number)
        _redraw()
        numbers = ", ".join(tool.Drawing.get_sheet_identification(s) or "" for s in found)
        self.report({"INFO"}, f"{'Made' if new else 'Updated'}: {numbers}")


class NewIssue(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.revision_new_issue"
    bl_label = "New Issue…"
    bl_description = "Issue the ticked sheets: each gets its next revision letter (A, B, C …) with this date and text"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not _poll(cls):
            return False
        if not core.sheets(tool.Ifc.get()):
            cls.poll_message_set("There are no sheets yet.")
            return False
        return True

    def invoke(self, context, event):
        props = context.scene.BIMRevisionProperties
        props.new_date = datetime.date.today().isoformat()
        props.choices.clear()
        for sheet in sorted(core.sheets(tool.Ifc.get()), key=lambda s: s.Identification or ""):
            item = props.choices.add()
            item.sheet_id = sheet.id()
            item.letters, item.clouds = "", 0
            item.label = f"{sheet.Identification or ''} {sheet.Name or ''}  ({sheet.Revision or core.NO_REVISION})"
        return context.window_manager.invoke_props_dialog(self, width=420)

    def draw(self, context):
        props = context.scene.BIMRevisionProperties
        layout = self.layout
        layout.prop(props, "new_text")
        layout.prop(props, "new_date")
        row = layout.row(align=True)
        row.operator("bim.revision_choose_all", text="Select All").chosen = True
        row.operator("bim.revision_choose_all", text="None").chosen = False
        col = layout.column(align=True)
        for item in props.choices:
            col.prop(item, "chosen", text=item.label)

    def _execute(self, context):
        props = context.scene.BIMRevisionProperties
        ifc_file = tool.Ifc.get()
        chosen = [ifc_file.by_id(c.sheet_id) for c in props.choices if c.chosen]
        if not chosen:
            self.report({"ERROR"}, "Tick at least one sheet.")
            return {"CANCELLED"}
        if not props.new_text.strip():
            self.report({"ERROR"}, "Write what the issue is, e.g. Bygghandling.")
            return {"CANCELLED"}
        try:
            date = _date(props.new_date)
        except ValueError:
            self.report({"ERROR"}, "The date must be YYYY-MM-DD.")
            return {"CANCELLED"}
        core.add_issue(ifc_file, props.new_text.strip(), date, chosen)
        tool.Drawing.import_sheets()
        self.report({"INFO"}, f"{len(chosen)} sheets issued: {props.new_text.strip()}.")


class ChooseAll(bpy.types.Operator):
    bl_idname = "bim.revision_choose_all"
    bl_label = "Choose All"
    bl_options = {"INTERNAL"}

    chosen: bpy.props.BoolProperty()

    def execute(self, context):
        for item in context.scene.BIMRevisionProperties.choices:
            item.chosen = self.chosen
        return {"FINISHED"}


class RemoveIssue(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.revision_remove_issue"
    bl_label = "Remove Issue"
    bl_description = "Remove this issue and its revision letters on the sheets (the sheets stay)"
    bl_options = {"REGISTER", "UNDO"}

    issue_id: bpy.props.IntProperty()

    @classmethod
    def poll(cls, context):
        return _poll(cls)

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def _execute(self, context):
        ifc_file = tool.Ifc.get()
        try:
            issue = ifc_file.by_id(self.issue_id)
        except RuntimeError:
            return {"CANCELLED"}
        n = core.remove_issue(ifc_file, issue)
        tool.Drawing.import_sheets()
        self.report({"INFO"}, f"Issue removed from {n} sheets.")
