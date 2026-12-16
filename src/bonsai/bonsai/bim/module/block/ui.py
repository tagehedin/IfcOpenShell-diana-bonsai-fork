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

from __future__ import annotations

from typing import TYPE_CHECKING

import bpy
from bpy.types import Panel, UIList

import bonsai.tool as tool

if TYPE_CHECKING:
    from bonsai.bim.module.block.prop import BIMBlockDefinition, BIMBlockProperties


class BIM_PT_blocks(Panel):
    bl_label = "Blocks"
    bl_idname = "BIM_PT_blocks"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_order = 20
    bl_options = {"DEFAULT_CLOSED"}
    bim_tab_name = "PROJECT"

    @classmethod
    def poll(cls, context):
        if tool.Blender.should_show_panel(context, cls.bim_tab_name, cls.bl_idname) and tool.Ifc.get():
            return True

    def draw(self, context):
        from bonsai.bim.module.block import guard

        layout = self.layout
        props: BIMBlockProperties = context.scene.BIMBlockProperties

        # Edit Block banner: shown prominently at the top while a copy is edited
        if props.is_editing:
            edited = guard.edited_anchor()
            name = edited.get("bim_block") if edited else "?"
            edit_box = layout.box()
            edit_box.alert = True
            edit_box.label(text=f"Editing block '{name}'", icon="EDITMODE_HLT")
            col = edit_box.column(align=True)
            col.label(text="Use Bonsai's tools freely. New elements drawn here join the block.")
            col.label(text="Finish updates every copy (one undo step).")
            row = edit_box.row(align=True)
            row.operator("bim.add_to_block", text="Add Selected", icon="ADD")
            row.operator("bim.remove_from_block", text="Remove Selected", icon="REMOVE")
            edit_box.operator("bim.exit_block_edit", text="Finish Editing Block", icon="CHECKMARK")
            return

        row = layout.row(align=True)
        row.operator("bim.create_block", icon="PACKAGE")

        if not props.block_definitions:
            return

        layout.template_list("BIM_UL_blocks", "", props, "block_definitions", props, "active_block_index")

        active = props.active_block
        if active:
            box = layout.box()
            row = box.row(align=True)
            row.label(text=active.name, icon="PACKAGE")
            row.operator("bim.rename_block", text="", icon="GREASEPENCIL")
            row.operator("bim.duplicate_block", text="", icon="DUPLICATE")
            row.operator("bim.remove_block", text="", icon="X")
            row = box.row(align=True)
            row.operator("bim.place_block", icon="CURSOR")
            op = row.operator("bim.select_block_copies", icon="RESTRICT_SELECT_OFF")
            op.block_name = active.name

        layout.prop(props, "select_whole_copy")

        # Per-object block info when an object is active
        obj = context.active_object
        if not obj:
            return
        block_name = obj.get("bim_block")
        block_role = obj.get("bim_block_role")
        if not block_name or obj.library is not None:
            return
        anchor = guard.copy_anchor(obj)
        if anchor is None:
            return

        layout.separator()
        info_box = layout.box()
        is_original = anchor.get("bim_block_role") == "definition_anchor"
        info_box.label(
            text=f"Block '{block_name}': " + ("the original" if is_original else "a placed copy"), icon="PACKAGE"
        )
        if block_role in guard.ELEMENT_ROLES:
            warn = info_box.row()
            warn.label(text="Protected: use Edit Block (or Tab) to change it", icon="LOCKED")
        row = info_box.row(align=True)
        row.operator("bim.enter_block_edit", text="Edit Block", icon="EDITMODE_HLT")
        row.operator("bim.sync_block", text="Sync from This Copy", icon="FILE_REFRESH")
        if is_original:
            info_box.operator(
                "bim.select_block_definition", text="Select Original's Elements", icon="RESTRICT_SELECT_OFF"
            )
            return
        row = info_box.row(align=True)
        row.operator("bim.exclude_from_block_copy", text="Exclude from This Copy", icon="HIDE_ON")
        excluded = len(guard.excluded_keys(anchor))
        sub = row.row(align=True)
        sub.enabled = bool(excluded)
        sub.operator("bim.restore_block_copy", text=f"Restore ({excluded})", icon="HIDE_OFF")
        row = info_box.row(align=True)
        op = row.operator("bim.mirror_block_instance", text="Mirror X", icon="MOD_MIRROR")
        op.axis = "X"
        op = row.operator("bim.mirror_block_instance", text="Mirror Y", icon="MOD_MIRROR")
        op.axis = "Y"
        row = info_box.row(align=True)
        row.operator("bim.make_block_copy_unique", text="Make Unique", icon="UNLINKED")
        row.operator("bim.dissolve_block", text="Dissolve", icon="X")


class BIM_UL_blocks(UIList):
    def draw_item(
        self,
        context,
        layout: bpy.types.UILayout,
        data: BIMBlockProperties,
        item: BIMBlockDefinition,
        icon,
        active_data,
        active_propname,
    ) -> None:
        if item:
            from bonsai.bim.module.block.manage import copy_counts

            row = layout.row()
            row.label(text=item.name, icon="PACKAGE", translate=False)
            count = copy_counts().get(item.name, 0)
            row.label(text=f"{count} {'copy' if count == 1 else 'copies'}", translate=False)
        else:
            layout.label(text="", translate=False)
