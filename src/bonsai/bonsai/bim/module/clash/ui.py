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

from typing import TYPE_CHECKING, assert_never

import bpy
from bpy.types import Panel

import bonsai.tool as tool
from bonsai.bim.module.clash import history as clash_history  # fork
from bonsai.bim.module.clash import rules_ops as clash_rules_ops  # fork
from bonsai.bim.module.clash.data import ClashData

if TYPE_CHECKING:
    from bonsai.bim.module.clash.prop import (
        BIMClashProperties,
        Clash,
        ClashSet,
        SmartClashGroup,
    )


class BIM_PT_ifcclash(Panel):
    bl_label = "Clash Sets"
    bl_idname = "BIM_PT_ifcclash"
    bl_options = {"DEFAULT_CLOSED"}
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_clash_detection"

    def draw(self, context):
        if not ClashData.is_loaded:
            ClashData.load()

        assert self.layout
        layout = self.layout
        props = tool.Clash.get_clash_props()

        row = layout.row(align=True)
        row.operator("bim.add_clash_set")
        row.operator("bim.import_clash_sets", text="", icon="IMPORT")
        row.operator("bim.export_clash_sets", text="", icon="EXPORT")

        if not props.clash_sets:
            return

        layout.template_list("BIM_UL_clash_sets", "", props, "clash_sets", props, "active_clash_set_index")

        if not props.active_clash_set:
            return

        clash_set = props.active_clash_set

        row = layout.row(align=True)
        row.prop(clash_set, "name")
        row.operator("bim.remove_clash_set", icon="X", text="").index = props.active_clash_set_index

        row = layout.row()
        row.prop(clash_set, "mode")

        if clash_set.mode == "intersection":
            row = layout.row()
            row.prop(clash_set, "tolerance")
            row = layout.row()
            row.prop(clash_set, "check_all")
        elif clash_set.mode == "collision":
            row = layout.row()
            row.prop(clash_set, "allow_touching")
        elif clash_set.mode == "clearance":
            row = layout.row()
            row.prop(clash_set, "clearance")
            # fork: no Check All here - Blender Clash always measures the closest distance in clearance mode.
        else:
            assert_never(clash_set.mode)

        from bonsai.bim.module.clash.prop import GROUP_NAMES

        color_map = {item.name: item for item in props.group_highlight_colors}

        def draw_clash_set_group(group: tool.Clash.ClashSourceGroup) -> None:
            row = layout.row(align=True)
            if color_item := color_map.get(group):
                icon = "HIDE_OFF" if color_item.show_highlight else "HIDE_ON"
                row.prop(color_item, "show_highlight", text="", icon=icon, toggle=True)
                icon_own = "RESTRICT_SELECT_OFF" if color_item.show_own_objects else "RESTRICT_SELECT_ON"
                row.prop(color_item, "show_own_objects", text="", icon=icon_own, toggle=True)
                row.prop(color_item, "color", text="")
            rule = clash_set.get_group_rule(group)
            row.label(text=f"Group {group.upper()}:", icon="OUTLINER_OB_POINTCLOUD")
            row.operator("bim.add_clash_source_from_link", icon="LINKED", text="").group = group
            row.operator("bim.add_clash_source", icon="ADD", text="").group = group

            sources = clash_set.get_clash_sources_group(group)
            if not sources:
                return
            layout_ = layout.box()

            # Group rule: which IFC classes take part, and the group's own clearance
            row = layout_.row(align=True)
            row.prop(rule, "filter_mode", text="")
            if rule.filter_mode != "ALL":
                row.operator("bim.add_clash_group_class", text="Add Class", icon="ADD").group = group
            row.separator()
            row.prop(rule, "use_clearance", toggle=True, icon="CON_DISTLIMIT")
            sub = row.row(align=True)
            sub.active = rule.use_clearance
            sub.prop(rule, "clearance", text="")
            if rule.filter_mode != "ALL":
                if rule.classes:
                    grid = layout_.grid_flow(row_major=True, columns=3, even_columns=True, align=True)
                    for class_index, ifc_class in enumerate(rule.classes):
                        cell = grid.row(align=True)
                        cell.label(text=ifc_class.name, icon="FILTER")
                        op = cell.operator("bim.remove_clash_group_class", text="", icon="X")
                        op.group = group
                        op.index = class_index
                elif not rule.query.strip():
                    layout_.label(
                        text="No classes or query yet - every element takes part until you add one", icon="INFO"
                    )
                # fork: Where query (by property, name, type, material or storey)
                clash_rules_ops.draw_group_where(layout_, group, rule)
            for index, source in enumerate(sources):
                row = layout_.row(align=True)
                row.column().label(text="", icon="POINTCLOUD_POINT")

                # Draw user attention to empty filepaths.
                col = row.column()
                col.alert = not bool(source.name)
                col.prop(source, "name", text="", placeholder="source.ifc")

                op = row.operator("bim.select_clash_source", icon="FILE_FOLDER", text="")
                op.index = index
                op.group = group
                # Make sure file selection sticks to "name" field.
                row.label(text="", icon="BLANK1")

                # The upstream per-file filter (source.mode / filter_groups) isn't used by Blender Clash -
                # filtering is per group (the rule row above), so it isn't shown here.
                op = row.operator("bim.remove_clash_source", icon="X", text="")
                op.index = index
                op.group = group

        layout.separator()
        # Always show A and B; show each further group only if the previous has sources
        last_filled = max(
            (i for i, g in enumerate(GROUP_NAMES) if clash_set.get_clash_sources_group(g)),
            default=1,
        )
        for group in GROUP_NAMES[: min(last_filled + 2, len(GROUP_NAMES))]:
            draw_clash_set_group(group)
            layout.separator()

        if clash_set.clashes_loaded:
            row = layout.row(align=True)
            icon_v = "HIDE_OFF" if props.show_volume_highlight else "HIDE_ON"
            row.prop(props, "show_volume_highlight", text="Hard Clashes", icon=icon_v, toggle=True)
            icon_v = "HIDE_OFF" if props.show_soft_volume_highlight else "HIDE_ON"
            row.prop(props, "show_soft_volume_highlight", text="Soft Clashes", icon=icon_v, toggle=True)
            row = layout.row(align=True)
            row.prop(props, "show_all_intersections", text="Show All Hard Clashes", icon="OVERLAY", toggle=True)
            row.prop(props, "show_all_soft_intersections", text="Show All Soft Clashes", icon="OVERLAY", toggle=True)

            row = layout.row()
            row.prop(props, "use_link_color_override", toggle=True, icon="MATERIAL")
            if props.use_link_color_override:
                box = layout.box()
                for item in props.link_color_overrides:
                    display = item.name.split("/")[-1].split("\\")[-1]
                    row = box.row(align=True)
                    row.prop(item, "enabled", text="")
                    sub = row.row(align=True)
                    sub.active = item.enabled
                    sub.label(text=display)
                    sub.prop(item, "color", text="")
            layout.separator()

        row = layout.row()
        row.prop(props, "should_create_clash_snapshots")

        if tool.Clash.get_results_folder():
            auto_label = str(tool.Clash.get_clash_json_path(clash_set.name))
        else:
            auto_label = f"<save the file first>/clashes/{tool.Clash.get_clash_json_path(clash_set.name).name}"

        row = layout.row()
        row.enabled = False
        row.label(text=auto_label, icon="FILE_BLANK")

        # One tickbox per pair of groups with files: unticked pairs are not clash checked.
        pairs = clash_set.get_group_pairs()
        if pairs:
            skipped = clash_set.get_skipped_pairs()
            layout.label(text="Check Group Pairs:")
            mode_names = {"HARD": "Hard Only", "CLEARANCE": "Clearance"}
            for pair in pairs:
                is_checked = pair not in skipped
                row = layout.row(align=True)
                row.operator(
                    "bim.toggle_clash_group_pair",
                    text=pair.upper(),
                    icon="CHECKBOX_HLT" if is_checked else "CHECKBOX_DEHLT",
                    depress=is_checked,
                ).pair = pair
                # How the pair is checked: what the set and groups give it, or its own rule.
                sub = row.row(align=True)
                sub.active = is_checked
                rule = clash_set.get_pair_rule(pair)
                mode = rule.mode if rule else "DEFAULT"
                if mode == "DEFAULT":
                    default = clash_set.get_default_pair_clearance(pair)
                    text = f"Default: {default * 1000:g} mm" if default else "Default: Hard"
                else:
                    text = mode_names[mode]
                sub.operator_menu_enum("bim.set_clash_group_pair_mode", "mode", text=text).pair = pair
                if mode == "CLEARANCE":
                    sub.prop(rule, "clearance", text="")

        # fork: duplicate check and ignore rules
        clash_rules_ops.draw_set_rules(layout, clash_set)

        row = layout.row()
        row.operator("bim.execute_blender_clash", icon="MESH_DATA")

        row = layout.row()
        row.operator("bim.load_executed_clash", icon="IMPORT")

        row = layout.row()
        if clash_set.clashes_loaded:
            row.column().label(text=f"{len(clash_set.clashes)} Clashes Found", icon="PIVOT_CURSOR")

            col = row.column()
            col.alignment = "RIGHT"
            col.prop(clash_set, "clashes_loaded", text="", icon="TRASH", invert_checkbox=True)

            if warning := tool.Clash.stale_link_placement_message(clash_set):
                layout.label(text=warning, icon="ERROR")

            # fork: clash history - stale warning, counts per status, status filter.
            clash_history.draw_summary(layout, clash_set)
            clash_rules_ops.draw_run_report(layout, clash_set)  # fork: what the rules left out
            clash_rules_ops.draw_kind_filter(layout, clash_set)  # fork: Clashes / Duplicates
            status_filter = clash_history.get_filter()

            split = layout.split(factor=0.07, align=True)
            split.label(text="#")

            row = split.row(align=True)
            row.label(text="Group A Element")
            row.label(text="Group B Element")
            row.label(text="Type")

            clashes = props.active_clash_set.clashes
            if status_filter == "resolved":
                clash_history.draw_resolved(layout, clash_set)
            else:
                if not clash_history.list_is_filtered(clash_set):
                    all_selected = bool(clashes) and all(c.selected for c in clashes)
                else:
                    flags = clash_history.filter_flags(clash_set, status_filter, 1)
                    shown = [c for c, f in zip(clashes, flags) if f]
                    all_selected = bool(shown) and all(c.selected for c in shown)
                row = layout.row()
                row.operator(
                    "bim.select_all_clashes",
                    text="Deselect All" if all_selected else "Select All",
                    icon="CHECKBOX_HLT" if all_selected else "CHECKBOX_DEHLT",
                    emboss=False,
                )
                layout.template_list(
                    "BIM_UL_clashes", "", props.active_clash_set, "clashes", props, "active_clash_index"
                )
                clash_history.draw_active_details(layout, clash_set, props.active_clash)
            row = layout.row()
            row.prop(
                props,
                "build_clash_volumes",
                toggle=True,
                icon="CHECKBOX_HLT" if props.build_clash_volumes else "CHECKBOX_DEHLT",
            )
            row = layout.row()
            row.operator("bim.select_clash", text="Move to Clash", icon="CAMERA_DATA")
            row = layout.row()
            op = row.operator("bim.select_clash", text="Activate Clash", icon="RESTRICT_SELECT_OFF")
            op.move_camera = False
            row.operator("bim.hide_clash", text="Close Clash View")
        else:
            row.label(text="Clashes Are Not Loaded", icon="PIVOT_CURSOR")

        layout.separator()
        layout.label(text="Smart Groups:", icon="OUTLINER_OB_POINTCLOUD")

        row = layout.row(align=True)
        row.prop(props, "smart_clash_grouping_max_distance")

        row = layout.row(align=True)
        row.operator("bim.smart_clash_group")

        row = layout.row(align=True)
        row.operator("bim.load_smart_groups_for_active_clash_set")

        layout.template_list(
            "BIM_UL_smart_groups", "", clash_set, "smart_clash_groups", clash_set, "active_smart_group_index"
        )
        # fork 7a-6: draft BCF topics (BCF Project 2) from these groups
        row = layout.row(align=True)
        row.operator("bcf2.topics_from_clashes", text="Make BCF Topics", icon="AUTOMERGE_OFF")
        row.operator("bcf2.topics_from_clashes", text="", icon="RESTRICT_SELECT_OFF").only_active_group = True

        row = layout.row(align=True)
        row.prop(
            props,
            "build_clash_volumes",
            toggle=True,
            icon="CHECKBOX_HLT" if props.build_clash_volumes else "CHECKBOX_DEHLT",
        )
        row = layout.row(align=True)
        row.operator("bim.select_smart_group", text="Move to Smart Group", icon="CAMERA_DATA")
        row = layout.row(align=True)
        op = row.operator("bim.select_smart_group", text="Activate Smart Group", icon="RESTRICT_SELECT_OFF")
        op.move_camera = False
        row.operator("bim.hide_clash", text="Close Clash View")


class BIM_UL_clash_sets(bpy.types.UIList):
    def draw_item(
        self,
        context,
        layout: bpy.types.UILayout,
        data: BIMClashProperties,
        item: ClashSet,
        icon,
        active_data,
        active_propname,
    ) -> None:
        if item:
            layout.prop(item, "name", text="", emboss=False)
        else:
            layout.label(text="", translate=False)


class BIM_UL_smart_groups(bpy.types.UIList):
    def draw_item(
        self,
        context,
        layout: bpy.types.UILayout,
        data: BIMClashProperties,
        item: SmartClashGroup,
        icon,
        active_data,
        active_propname,
    ) -> None:
        if item:
            layout.label(text=str(item.number), translate=False, icon="NONE", icon_value=0)
        else:
            layout.label(text="", translate=False)


class BIM_PT_saved_clash_views(Panel):
    bl_label = "Saved Views"
    bl_idname = "BIM_PT_saved_clash_views"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_order = 11
    bl_options = {"DEFAULT_CLOSED"}
    bim_tab_name = "QUALITY"

    @classmethod
    def poll(cls, context):
        import bonsai.tool as tool

        if tool.Blender.should_show_panel(context, cls.bim_tab_name, cls.bl_idname):
            return True

    def draw(self, context):
        from bonsai.bim.module.clash.operator import get_saved_view_icon_id

        layout = self.layout
        props = tool.Clash.get_clash_props()

        layout.operator("bim.save_clash_view", icon="BOOKMARKS")

        for i, view in enumerate(props.saved_views):
            box = layout.box()

            # Snapshot thumbnail
            abs_path = bpy.path.abspath(view.image_path) if view.image_path else ""
            icon_id = get_saved_view_icon_id(abs_path)
            if icon_id:
                box.template_icon(icon_value=icon_id, scale=10)
            else:
                box.label(text="No snapshot", icon="IMAGE_DATA")

            # Fields
            box.prop(view, "name", text="Name")
            box.prop(view, "description", text="Description")
            box.prop(view, "status", text="Status")

            # Action buttons
            row = box.row(align=True)
            op = row.operator("bim.open_clash_view", text="Open View", icon="RESTRICT_VIEW_OFF")
            op.index = i
            op = row.operator("bim.reload_clash_view", text="Reload View", icon="FILE_REFRESH")
            op.index = i
            op = row.operator("bim.remove_clash_view", text="", icon="X")
            op.index = i


class BIM_PT_saved_views_npanel(Panel):
    bl_label = "Saved Views"
    bl_idname = "BIM_PT_saved_views_npanel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        from bonsai.bim.module.clash.operator import get_saved_view_icon_id

        layout = self.layout
        props = tool.Clash.get_clash_props()

        layout.operator("bim.save_clash_view", icon="BOOKMARKS")

        for i, view in enumerate(props.saved_views):
            box = layout.box()

            abs_path = bpy.path.abspath(view.image_path) if view.image_path else ""
            icon_id = get_saved_view_icon_id(abs_path)
            if icon_id:
                box.template_icon(icon_value=icon_id, scale=5)
            else:
                box.label(text="No snapshot", icon="IMAGE_DATA")

            box.prop(view, "name", text="Name")
            box.prop(view, "description", text="Description")
            box.prop(view, "status", text="Status")

            row = box.row(align=True)
            op = row.operator("bim.open_clash_view", text="Open View", icon="RESTRICT_VIEW_OFF")
            op.index = i
            op = row.operator("bim.reload_clash_view", text="Reload View", icon="FILE_REFRESH")
            op.index = i
            op = row.operator("bim.remove_clash_view", text="", icon="X")
            op.index = i


class BIM_UL_clashes(bpy.types.UIList):
    def draw_item(
        self,
        context,
        layout: bpy.types.UILayout,
        data: BIMClashProperties,
        item: Clash,
        icon,
        active_data,
        active_propname,
        index,
        fit_flag,
    ) -> None:
        if item:
            row = layout.row(align=True)
            row.prop(item, "selected", text="")

            split = row.split(factor=0.05, align=True)
            split.label(text=str(index + 1))

            inner = split.row(align=True)
            op = inner.operator("bim.select_clash_list_item", text=str(item.a_name), emboss=False)
            op.index = index
            op = inner.operator("bim.select_clash_list_item", text=str(item.b_name), emboss=False)
            op.index = index

            col = inner.column()
            col.enabled = False
            col.prop(item, "clash_type", text="")

            # fork: the clash's status across runs (New / Still open / Approved) instead of the unsaved
            # upstream "status" tickbox.
            clash_history.draw_row_badge(inner, data.name, item)
        else:
            layout.label(text="", translate=False)

    def filter_items(self, context, data, propname):
        # fork: status filter (New / Still open / Approved) from the clash history.
        status_filter = clash_history.get_filter()
        if status_filter == "resolved" or not clash_history.list_is_filtered(data):
            return [], []
        return list(clash_history.filter_flags(data, status_filter, self.bitflag_filter_item)), []
