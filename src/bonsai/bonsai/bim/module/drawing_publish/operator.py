# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Dion Moult <dion@thinkmoult.com>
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
import os

import bpy

import bonsai.tool as tool
from bonsai.bim.module.drawing_publish import publish


class PublishDrawingSet(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.publish_drawing_set"
    bl_label = "Publish Drawing Set"
    bl_description = (
        "Rebuild the drawings, build the sheets and write one PDF per sheet (with the drawing font), a merged "
        "PDF, DXF per drawing or sheet, and a drawing list into a new dated folder. "
        "Blender is busy until it is done"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or create an IFC project first.")
            return False
        if not tool.Ifc.get_path():
            cls.poll_message_set("Save the IFC project first: drawings and sheets are stored next to it.")
            return False
        if not any(d.Scope == "SHEET" for d in tool.Ifc.get().by_type("IfcDocumentInformation")):
            cls.poll_message_set("This project has no sheets. Add a sheet in the Sheets panel first.")
            return False
        return True

    def invoke(self, context, event):
        props = tool.Drawing.get_document_props()
        if not props.is_editing_sheets:
            bpy.ops.bim.load_sheets()
        # Counted once here, not in draw(): draw runs on every redraw and the model can be large
        by_location = publish.drawings_by_location()
        self.counts = {}
        for scope in ("ALL", "SELECTED"):
            sheets = publish.chosen_sheets(scope)
            self.counts[scope] = (len(sheets), len({d for s in sheets for d in publish.sheet_drawings(s, by_location)}))
        return context.window_manager.invoke_props_dialog(self, width=420, confirm_text="Publish")

    def draw(self, context):
        props = context.scene.BIMPublishSetProperties
        layout = self.layout
        layout.prop(props, "scope", text="Sheets")
        if props.scope == "SELECTED":
            _draw_ticks(layout)
        layout.prop(props, "rebuild", text="Drawings")
        col = layout.column(align=True)
        col.prop(props, "pdf_per_sheet")
        col.prop(props, "merged_pdf")
        col.prop(props, "dxf")
        col.prop(props, "dxf_sheets")
        col.prop(props, "file_list")
        layout.prop(props, "folder")
        if not props.folder.strip():
            layout.label(text="Empty folder: a 'publish' folder next to the IFC file.", icon="INFO")
        n_sheets, n_drawings = getattr(self, "counts", {}).get(props.scope, (0, 0))
        if props.scope == "SELECTED":  # ticked here, after the drawings were counted
            n_sheets = sum(1 for s in tool.Drawing.get_document_props().sheets if s.is_sheet and s.is_selected)
        if not n_sheets:
            layout.label(text="No sheets chosen: tick sheets in the Sheets list, or choose All Sheets.", icon="ERROR")
        else:
            what = f"{n_sheets} sheet{'' if n_sheets == 1 else 's'}"
            what += f" with {n_drawings} drawings" if props.scope == "ALL" else ""
            layout.label(text=f"{what} will be published.", icon="FILE")
        if props.rebuild == "ALL" and n_drawings:
            layout.label(text="Rebuilding every drawing can take several minutes.", icon="TIME")
        if not (props.pdf_per_sheet or props.merged_pdf or props.dxf or props.dxf_sheets or props.file_list):
            layout.label(text="Tick at least one kind of file.", icon="ERROR")

    def _execute(self, context):
        props = context.scene.BIMPublishSetProperties
        if not (props.pdf_per_sheet or props.merged_pdf or props.dxf or props.dxf_sheets or props.file_list):
            self.report({"WARNING"}, "Nothing to publish: tick at least one kind of file.")
            return {"CANCELLED"}
        if not tool.Drawing.get_document_props().is_editing_sheets:
            bpy.ops.bim.load_sheets()
        settings = publish.Settings(
            scope=props.scope,
            rebuild=props.rebuild,
            pdf_per_sheet=props.pdf_per_sheet,
            merged_pdf=props.merged_pdf,
            dxf=props.dxf,
            dxf_sheets=props.dxf_sheets,
            file_list=props.file_list,
            folder=props.folder,
        )
        wm = context.window_manager
        step = [0]

        def progress(text: str) -> None:
            step[0] += 1
            print(f"Publish Drawing Set: {text}")
            wm.progress_update(step[0])
            if context.workspace:
                context.workspace.status_text_set(f"Publishing: {text}")

        wm.progress_begin(0, 10000)
        try:
            from bonsai.bim.module.project import work_area

            # A Work Area is cleared once for the whole set, not per drawing (review WA-2).
            with work_area.suspended(context):
                result = publish.run(context, settings, progress)
        finally:
            wm.progress_end()
            if context.workspace:
                context.workspace.status_text_set(None)
        props.last_message = result.message()
        if result.folder:
            props.last_folder = str(result.folder)
        for warning in result.warnings:
            self.report({"WARNING"}, warning)
        if result.stopped:
            self.report({"ERROR"}, result.stopped)
            return {"CANCELLED"}
        self.report({"WARNING"} if result.errors else {"INFO"}, result.message())
        print(f"Publish Drawing Set: done in {result.seconds:.1f} s -> {result.folder}")
        return {"FINISHED"}


def _draw_ticks(layout) -> None:
    """The sheets themselves, to tick here: the list with the ticks may be in a panel that is not open."""
    sheets = [s for s in tool.Drawing.get_document_props().sheets if s.is_sheet]
    grid = layout.box().grid_flow(columns=1 if len(sheets) <= 12 else 2, align=True)
    for sheet in sheets:
        grid.prop(sheet, "is_selected", text=f"{sheet.identification}  {sheet.name}")


class OpenPublishFolder(bpy.types.Operator):
    bl_idname = "bim.open_publish_folder"
    bl_label = "Open Published Folder"
    bl_description = "Open the folder of the last publish in the file manager"

    @classmethod
    def poll(cls, context):
        folder = context.scene.BIMPublishSetProperties.last_folder
        if not folder or not os.path.isdir(folder):
            cls.poll_message_set("Nothing published yet in this session.")
            return False
        return True

    def execute(self, context):
        bpy.ops.wm.path_open(filepath=context.scene.BIMPublishSetProperties.last_folder)
        return {"FINISHED"}
