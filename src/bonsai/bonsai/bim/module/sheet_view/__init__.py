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

# This file was generated with the assistance of an AI coding tool.
"""Sheet View (diana-bonsai-fork): open a sheet inside Bonsai and place its views by hand.

svg_scene.py  reads the SVGs            placement.py  where views sit: IFC metadata and layout file
session.py    paper and view objects    display.py    draws the sheet
title_block.py  the stamp's fields in a form (title_block_many.py: for all ticked sheets)   pictures.py  renderings and photos
marks.py      lines and texts           draw_on_sheet.py  the tools that make them
views.py      into a view, crop, line up   up_to_date.py  does a view still match the model?
"""

import datetime

import bpy

import bonsai.tool as tool

from . import (
    add_views,
    arranging,
    display,
    draw_on_sheet,
    pictures,
    placement,
    session,
    title_block,
    title_block_many,
    views,
)


class SheetViewProperties(bpy.types.PropertyGroup):
    line_weights: bpy.props.BoolProperty(
        name="Line Weights", default=True, description="Show lines as thick as they print. Off: all lines one pixel"
    )
    view_frames: bpy.props.BoolProperty(
        name="View Frames", default=True, description="Show a thin frame around each view. It never prints"
    )


def _chosen_sheet():
    try:
        return tool.Ifc.get().by_id(tool.Drawing.get_active_sheet().ifc_definition_id)
    except (StopIteration, RuntimeError, AttributeError):
        return None


class OpenSheetView(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_sheet_view_open"
    bl_label = "Open Sheet View"
    bl_description = "Show the selected sheet in the 3D view, with its title block and views. Move a view with G"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            return False
        if not tool.Drawing.get_document_props().sheets:
            cls.poll_message_set("Load the sheets and select one first")
            return False
        return True

    def _execute(self, context):
        import os

        sheet = _chosen_sheet()
        if sheet is None:
            self.report({"ERROR"}, "Select a sheet in the list first")
            return {"CANCELLED"}
        path = placement.layout_path(sheet)
        if not path or not os.path.exists(path):
            # Never an empty sheet instead: the lines and texts on it live in this file.
            self.report({"ERROR"}, f"This sheet's layout file is missing. It should be here: {path}")
            return {"CANCELLED"}
        if session.collection() is not None:
            session.store()
            session.close()
        try:
            n, differs = session.build(sheet)
            display.load()
        except Exception as e:  # never leave the paper lying in the model
            session.close()
            display.forget()
            self.report({"ERROR"}, f"This sheet could not be opened: {e}")
            return {"CANCELLED"}
        if not session.show(context):
            session.close()
            self.report({"ERROR"}, "Open a 3D view first")
            return {"CANCELLED"}
        display.start()
        if differs:
            self.report({"INFO"}, f"{differs} views are placed as in the IFC; the layout file has them elsewhere")
        elif display.problems:
            self.report({"WARNING"}, display.problems[0])
        else:
            self.report({"INFO"}, f"{n} view{'' if n == 1 else 's'} on the sheet")
        return {"FINISHED"}


class CloseSheetView(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_sheet_view_close"
    bl_label = "Close Sheet"
    bl_description = "Keep the placements and go back to the model"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return session.collection() is not None

    def _execute(self, context):
        session.store()  # the layout file follows when the project is saved, so closing without saving undoes it all
        session.close()
        return {"FINISHED"}


class UseLayoutPlacement(bpy.types.Operator):
    bl_idname = "bim.fork_sheet_view_use_layout"
    bl_label = "Use Layout File Positions"
    bl_description = "Put the views where the layout file has them, for a sheet that was arranged in another program"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return session.sheet() is not None

    def execute(self, context):
        _w, _h, _t, entries = placement.read_layout(placement.layout_path(session.sheet()))
        objects = session.view_objects()
        for entry in entries:
            if entry.ref in objects:
                objects[entry.ref].location = session.to_world(*entry.centre)
        return {"FINISHED"}


class RemoveView(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_sheet_view_remove_view"
    bl_label = "Remove View from Sheet"
    bl_description = "Take the selected view off this sheet. The drawing itself stays in the project"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return _active_view(context) is not None

    def _execute(self, context):
        obj = _active_view(context)
        ref, name = obj[session.REF], obj.name
        session.store()  # the other views' places, before the layout file is read again
        placement.bring_layout_in_line(session.sheet())
        tool.Drawing.remove_drawing_from_sheet(tool.Ifc.get().by_id(ref))
        display.load()
        bpy.data.objects.remove(obj, do_unlink=True)
        self.report({"INFO"}, f"{name} is no longer on this sheet")
        return {"FINISHED"}


class FrameSheet(bpy.types.Operator):
    bl_idname = "bim.fork_sheet_view_frame"
    bl_label = "Show Whole Sheet"
    bl_description = "Zoom so the whole sheet fits in the 3D view"

    @classmethod
    def poll(cls, context):
        return session.collection() is not None

    def execute(self, context):
        for _window, area, region, space in session.shown_views():
            session.frame(space, region)
            area.tag_redraw()
        return {"FINISHED"}


def _active_view(context):
    """The selected view on the open sheet, or None."""
    col, active = session.collection(), context.view_layer.objects.active
    if col is None or active is None or session.REF not in active or not active.select_get():
        return None
    return active if active.name in col.objects else None


def _active_picture(context):
    active = context.view_layer.objects.active
    return active if active in pictures.objects() and active.select_get() else None


class ViewTitles(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_sheet_view_titles"
    bl_label = "View Titles"
    bl_description = "Show or leave out the number, name and scale under the selected views, or under all views when none is selected"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return bool(session.sheet() is not None and session.view_objects())

    def _execute(self, context):
        refs = _refs_of_titles(context)
        shown = not _titles_shown(refs)
        placement.show_titles(session.sheet(), refs, shown)
        if shown:
            session.store()  # the views' places, before the layout file is read again
            placement.bring_layout_in_line(session.sheet())
            placement.add_missing_titles(session.sheet(), refs)
        display.load()
        display.redraw()
        return {"FINISHED"}


def _refs_of_titles(context) -> list[int]:
    views_here = session.view_objects()
    return [ref for ref, obj in views_here.items() if obj.select_get()] or list(views_here)


def _titles_shown(refs) -> bool:
    return any(ref not in display.untitled and display.has_title(ref) for ref in refs)


class CaptionSize(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_sheet_caption_size"
    bl_label = "Caption Size"
    bl_description = "Text height of the caption on paper in mm, for all selected pictures"
    bl_options = {"REGISTER", "UNDO"}

    height: bpy.props.FloatProperty(name="Height", default=pictures.CAPTION_SIZE, min=1.0, max=50.0)

    @classmethod
    def poll(cls, context):
        return _active_picture(context) is not None

    def _execute(self, context):
        for picture in pictures.objects():
            if picture.select_get():
                picture[pictures.CAPTION_HEIGHT] = self.height
        session.store()
        display.redraw()
        return {"FINISHED"}


def _draw_open_sheet(layout, context) -> None:
    props = context.window_manager.fork_sheet_view
    sheet = session.sheet()
    if sheet is None:
        layout.label(text="The sheet is no longer in the project", icon="ERROR")
        layout.operator("bim.fork_sheet_view_close", icon="X")
        return
    width, height = session.paper_size()
    layout.label(text=f"{tool.Drawing.get_sheet_identification(sheet)}  {sheet.Name or ''}", icon="FILE")
    layout.label(text=f"{width:.0f} x {height:.0f} mm")
    row = layout.row(align=True)
    row.operator("bim.fork_sheet_view_frame", icon="FULLSCREEN_ENTER")
    row.operator("bim.fork_sheet_view_close", icon="X")
    layout.operator("bim.fork_sheet_view_add", icon="ADD")
    row = layout.row(align=True)
    row.operator("bim.fork_sheet_picture_add", icon="IMAGE_DATA")
    row.operator("bim.fork_sheet_picture_paste", text="", icon="PASTEDOWN")
    layout.operator("bim.fork_title_block_edit", icon="TEXT")
    layout.operator("bim.fork_sheet_arrange", icon="MOD_BUILD")
    draw_on_sheet.draw_buttons(layout, context)
    row = layout.row(align=True)
    row.prop(props, "line_weights", toggle=True)
    row.prop(props, "view_frames", toggle=True)
    if session.view_objects():
        refs = _refs_of_titles(context)
        text = "View Titles" if len(refs) == len(session.view_objects()) else "Title of Selected View"
        layout.operator("bim.fork_sheet_view_titles", text=text, depress=_titles_shown(refs))
    for text in display.problems:
        layout.label(text=text, icon="ERROR")
    views.draw_warnings(layout)
    views.draw_align(layout)
    if display.put_back:
        layout.label(text=f"{display.put_back} was put back.", icon="INFO")
        layout.label(text="Use Remove View from Sheet to take it away")
    active = _active_view(context)
    objects = session.view_objects()
    if active is not None:
        box = layout.box()
        box.label(text=active.name, icon="IMAGE_PLANE")
        col = box.column(align=True)
        col.prop(active, "location", index=0, text="X")
        col.prop(active, "location", index=1, text="Y")
        if (at := display.drawn_at(active[session.REF])) is not None:
            box.label(text=f"Drawn {datetime.datetime.fromtimestamp(at):%Y-%m-%d %H:%M}")
        if views.drawing_of(active[session.REF]) is not None:
            row = box.row(align=True)
            row.operator("bim.fork_sheet_enter_view", icon="GREASEPENCIL").ref = active[session.REF]
            row.operator("bim.fork_sheet_crop", icon="MOD_BOOLEAN")
        box.operator("bim.fork_sheet_view_remove_view", icon="REMOVE")
    elif (picture := _active_picture(context)) is not None:
        box = layout.box()
        box.label(text=picture.name, icon="IMAGE_DATA")
        col = box.column(align=True)
        col.prop(picture, "location", index=0, text="X")
        col.prop(picture, "location", index=1, text="Y")
        if pictures.CAPTION in picture:
            box.prop(picture, f'["{pictures.CAPTION}"]', text="Caption")
            row = box.row(align=True)
            row.label(text="Size")
            for height in pictures.CAPTION_SIZES:
                now = abs(pictures.caption_height(picture) - height) < 0.01
                row.operator("bim.fork_sheet_caption_size", text=f"{height:g}", depress=now).height = height
        w, h = pictures.size(picture)
        box.label(text=f"{w:.0f} x {h:.0f} mm. S scales, X takes it away")
    else:
        layout.label(text=f"{len(objects)} view{'' if len(objects) == 1 else 's'}. Click one and press G to move it")
    layout.operator("bim.fork_sheet_view_use_layout", icon="FILE_REFRESH")


class BIM_PT_fork_sheet_view(bpy.types.Panel):
    bl_label = "Sheet View"
    bl_idname = "BIM_PT_fork_sheet_view"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_sheets"

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw(self, context):
        if session.collection() is None:
            self.layout.operator("bim.fork_sheet_view_open", icon="WINDOW")
        else:
            row = self.layout.row(align=True)
            row.operator("bim.fork_sheet_view_open", text="Open Selected Sheet", icon="WINDOW")
            row.operator("bim.fork_sheet_view_close", icon="X")
        self.layout.operator("bim.fork_title_block_edit", icon="TEXT")
        props = tool.Drawing.get_document_props()
        n = sum(1 for s in props.sheets if s.is_sheet and s.is_selected) if props.is_editing_sheets else 0
        text = f"Edit {n} Ticked Sheets" if n > 1 else "Edit Ticked Sheets"
        self.layout.operator("bim.fork_title_block_edit_many", text=text, icon="CHECKBOX_HLT")


class BIM_PT_fork_sheet_view_side(bpy.types.Panel):
    bl_label = "Sheet"
    bl_idname = "BIM_PT_fork_sheet_view_side"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Sheet"

    @classmethod
    def poll(cls, context):
        return session.collection() is not None and session.is_shown(context.space_data)

    def draw(self, context):
        _draw_open_sheet(self.layout, context)


classes = (
    SheetViewProperties,
    OpenSheetView,
    CloseSheetView,
    UseLayoutPlacement,
    RemoveView,
    FrameSheet,
    ViewTitles,
    CaptionSize,
    title_block.TitleBlockOwnField,
    title_block.EditTitleBlock,
    title_block_many.EditTickedSheets,
    add_views.ViewChoice,
    add_views.AddViews,
    pictures.AddPicture,
    pictures.PastePicture,
    pictures.DropPicture,
    arranging.ArrangeSheet,
    *draw_on_sheet.classes,
    *views.classes,
    BIM_PT_fork_sheet_view,
    BIM_PT_fork_sheet_view_side,
)


def register():
    bpy.types.WindowManager.fork_sheet_view = bpy.props.PointerProperty(type=SheetViewProperties)
    draw_on_sheet.register()
    views.register()
    bpy.app.handlers.load_post.append(session.load_post)
    bpy.app.handlers.undo_post.append(display.undo_post)
    bpy.app.handlers.redo_post.append(display.undo_post)


def unregister():
    display.stop()
    draw_on_sheet.unregister()
    views.unregister()
    bpy.app.handlers.load_post.remove(session.load_post)
    bpy.app.handlers.undo_post.remove(display.undo_post)
    bpy.app.handlers.redo_post.remove(display.undo_post)
    del bpy.types.WindowManager.fork_sheet_view
