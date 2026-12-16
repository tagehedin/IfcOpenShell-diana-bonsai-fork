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

# This file was generated with the assistance of an AI coding tool.

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Optional

import bpy

import bonsai.tool as tool
from bonsai.bim.module.health import checks, fixes, save_guard
from bonsai.bim.module.health.save_guard import Results


def _finding(rule_id: str) -> Optional[checks.Finding]:
    if Results.current() is None:
        return None
    return next((f for f in Results.report.findings if f.rule.id == rule_id), None)


def _ids_path(context) -> str:
    path = context.scene.BIMHealthProperties.ids_path.strip()
    return bpy.path.abspath(path) if path else ""


def _redraw(context) -> None:
    for area in context.screen.areas if context.screen else ():
        area.tag_redraw()


def _objects_of(items: list[checks.Item]) -> list[bpy.types.Object]:
    ifc = tool.Ifc.get()
    objects = []
    for item in items:
        obj = bpy.data.objects.get(item.object_name) if item.object_name else None
        if obj is None and item.element_id and ifc is not None:
            try:
                obj = tool.Ifc.get_object(ifc.by_id(item.element_id))
            except RuntimeError:
                obj = None
        if obj is not None and obj not in objects:
            objects.append(obj)
    return objects


def _select(context, objects: list[bpy.types.Object], zoom: bool) -> int:
    visible = [o for o in objects if o.name in context.view_layer.objects]
    if not visible:
        return 0
    for obj in context.selected_objects:
        obj.select_set(False)
    for obj in visible:
        obj.hide_set(False)
        obj.select_set(True)
    context.view_layer.objects.active = visible[0]
    if zoom:
        for area in context.screen.areas if context.screen else ():
            if area.type == "VIEW_3D":
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                if region is not None:
                    with context.temp_override(area=area, region=region):
                        bpy.ops.view3d.view_selected()
                break
    return len(visible)


class BIM_OT_health_check_model(bpy.types.Operator):
    bl_idname = "bim.health_check_model"
    bl_label = "Check Model"
    bl_description = (
        "Run every model check: structure, A-Sidan's rules (one storey per element, littera on door and window "
        "types, millimetres), the IFC schema check if switched on, and the IDS file if one is chosen. "
        "Nothing in the model is changed"
    )
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get():
            cls.poll_message_set("Open or create an IFC project first.")
            return False
        return True

    def execute(self, context):
        props = context.scene.BIMHealthProperties
        ifc = tool.Ifc.get()
        ids_path = _ids_path(context)
        if ids_path and not os.path.isfile(ids_path):
            self.report({"ERROR"}, f"The IDS file {ids_path} was not found. Choose another file or clear the field.")
            return {"CANCELLED"}
        context.window_manager.progress_begin(0, 1)
        try:
            report = checks.run_deep(ifc, schema=props.run_schema, ids_path=ids_path)
            blender = save_guard.blender_checks(ifc, full=True)
            report.findings[:0] = blender
            report.covered.update(save_guard.BLENDER_RULES | {"not_saved"})
            if not ids_path:
                report.covered.add("ids:*")  # no IDS chosen: older IDS results no longer apply
        finally:
            context.window_manager.progress_end()
        save_guard.store(report, "check")
        for error in report.errors:
            self.report({"WARNING"}, f"A check could not run: {error}")
        count = checks.count_problems(report.findings, save_guard.ignored_rules())
        notes = sum(len(f.items) for f in report.findings if f.rule.severity == checks.NOTE)
        if count:
            self.report({"WARNING"}, f"Model check: {count} problem(s) found in {report.seconds:.1f} s. See the list.")
        else:
            self.report(
                {"INFO"},
                f"Model check: no problems found ({report.seconds:.1f} s)" + (f", {notes} note(s)." if notes else "."),
            )
        _redraw(context)
        return {"FINISHED"}


class BIM_OT_health_show_report(bpy.types.Operator):
    bl_idname = "bim.health_show_report"
    bl_label = "Model Check"
    bl_description = "Show the result of the last model check"
    bl_options = {"REGISTER"}

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=560)

    def execute(self, context):
        return {"FINISHED"}

    def draw(self, context):
        from bonsai.bim.module.health import ui

        layout = self.layout
        report = Results.current()
        found = save_guard.problems(report, quick_only=True)
        count = sum(len(f.items) for f in found)
        layout.label(text=f"The IFC was saved. The model check found {count} problem(s):", icon="ERROR")
        col = layout.column(align=True)
        for finding in found[:8]:
            col.label(
                text=f"{len(finding.items)} {finding.rule.title}", icon=ui.ICONS.get(finding.rule.severity, "DOT")
            )
        layout.label(text="Nothing was changed. Open Modellkontroll to see each element, select it and fix it.")
        row = layout.row()
        row.operator("bim.health_open_panel", text="Open Modellkontroll", icon="VIEWZOOM")


class BIM_OT_health_open_panel(bpy.types.Operator):
    bl_idname = "bim.health_open_panel"
    bl_label = "Open Modellkontroll"
    bl_description = "Open the Modellkontroll panel in the 3D view's sidebar (Bonsai tab)"
    bl_options = {"REGISTER"}

    def execute(self, context):
        opened = False
        for area in context.screen.areas if context.screen else ():
            if area.type != "VIEW_3D":
                continue
            space = area.spaces.active
            space.show_region_ui = True
            for region in area.regions:
                if region.type == "UI":
                    try:
                        region.active_panel_category = "Bonsai"
                    except (AttributeError, TypeError):
                        pass
            area.tag_redraw()
            opened = True
            break
        if not opened:
            try:
                bpy.ops.wm.call_panel(name="BIM_PT_modellkontroll", keep_open=True)
            except RuntimeError:
                self.report({"INFO"}, "Open a 3D view; Modellkontroll is in its sidebar, Bonsai tab.")
        return {"FINISHED"}


class BIM_OT_health_select(bpy.types.Operator):
    bl_idname = "bim.health_select"
    bl_label = "Select"
    bl_description = "Select this element in the 3D view (Zoom also frames it)"
    bl_options = {"REGISTER", "UNDO"}
    element_id: bpy.props.IntProperty(options={"SKIP_SAVE"})
    object_name: bpy.props.StringProperty(options={"SKIP_SAVE"})
    zoom: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})

    if TYPE_CHECKING:
        element_id: int
        object_name: str
        zoom: bool

    def execute(self, context):
        objects = _objects_of([checks.Item(self.element_id, "", object_name=self.object_name)])
        if not objects:
            self.report({"WARNING"}, "This element is not in the 3D view, or no longer exists. Run the check again.")
            return {"CANCELLED"}
        if not _select(context, objects, self.zoom):
            self.report({"WARNING"}, "The element's object is hidden in this view layer (e.g. its storey is hidden).")
            return {"CANCELLED"}
        return {"FINISHED"}


class BIM_OT_health_select_rule(bpy.types.Operator):
    bl_idname = "bim.health_select_rule"
    bl_label = "Select All"
    bl_description = "Select every element listed under this problem"
    bl_options = {"REGISTER", "UNDO"}
    rule_id: bpy.props.StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        finding = _finding(self.rule_id)
        if finding is None:
            return {"CANCELLED"}
        objects = _objects_of(finding.items)
        selected = _select(context, objects, zoom=True)
        if not selected:
            self.report({"WARNING"}, "None of these elements is shown in the 3D view.")
            return {"CANCELLED"}
        missing = len(finding.items) - selected
        self.report(
            {"INFO"},
            f"Selected {selected} element(s)." + (f" {missing} have no visible object." if missing > 0 else ""),
        )
        return {"FINISHED"}


class BIM_OT_health_fix(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.health_fix"
    bl_label = "Fix"
    bl_description = "Repair the elements listed under this problem, as the description says. Ctrl+Z undoes it"
    bl_options = {"REGISTER", "UNDO"}
    rule_id: bpy.props.StringProperty(options={"SKIP_SAVE"})

    if TYPE_CHECKING:
        rule_id: str

    @classmethod
    def description(cls, context, properties):
        rule = checks.RULES.get(properties.rule_id)
        return f"{rule.fix_label}. {rule.explain} Ctrl+Z undoes it." if rule else cls.bl_description

    def invoke(self, context, event):
        finding = _finding(self.rule_id)
        if finding is None:
            return {"CANCELLED"}
        count = sum(1 for i in finding.items if i.fixable)
        rule = finding.rule
        return context.window_manager.invoke_confirm(
            self,
            event,
            title=rule.fix_label,
            message=f"{rule.fix_label}: {count} item(s). Ctrl+Z undoes it.",
            confirm_text=rule.fix_label,
        )

    def _execute(self, context):
        finding = _finding(self.rule_id)
        if finding is None or not finding.rule.fix:
            self.report({"WARNING"}, "Nothing to fix. Run the check again.")
            return {"CANCELLED"}
        fix = fixes.FIXES[finding.rule.fix]
        outcome = fixes.Outcome()
        fix(tool.Ifc.get(), [i for i in finding.items if i.fixable], outcome)
        for message in outcome.skipped[:5]:
            self.report({"WARNING"}, message)
        _recheck(context, finding.rule)
        left = _finding(self.rule_id)
        left_count = len(left.items) if left else 0
        self.report(
            {"INFO"},
            f"{finding.rule.fix_label}: {outcome.done} done"
            + (f", {len(outcome.skipped)} skipped" if outcome.skipped else "")
            + (f"; {left_count} still listed." if left_count else "."),
        )
        _redraw(context)
        return {"FINISHED"}


def _recheck(context, rule: checks.Rule) -> None:
    """After a fix: the quick rules again (no time limit) and the cheap deep rule the fix was for."""
    ifc = tool.Ifc.get()
    report = checks.run_quick(ifc, budget=None)
    report.findings[:0] = save_guard.blender_checks(ifc)
    report.covered.update(save_guard.BLENDER_RULES)
    if not rule.quick:
        names = [name for name, rules in checks.CHECK_RULES.items() if rule.id in rules and name != "check_schema"]
        if names:
            deep = checks.run_deep(ifc, schema=False, only=names)
            report.findings.extend(deep.findings)
            report.covered.update(deep.covered)
    save_guard.store(report, "fix")


class BIM_OT_health_ignore(bpy.types.Operator):
    bl_idname = "bim.health_ignore"
    bl_label = "Ignore"
    bl_description = (
        "Ignore this kind of problem in this project: it is no longer counted at save. "
        "Ignored rules are listed at the bottom and can be switched back on"
    )
    bl_options = {"REGISTER", "UNDO"}
    rule_id: bpy.props.StringProperty(options={"SKIP_SAVE"})
    ignore: bpy.props.BoolProperty(default=True, options={"SKIP_SAVE"})

    def execute(self, context):
        props = context.scene.BIMHealthProperties
        ignored = save_guard.ignored_rules()
        if self.ignore:
            ignored.add(self.rule_id)
        else:
            ignored.discard(self.rule_id)
        props.ignored = ",".join(sorted(ignored))
        Results.popup_signature = ()
        _redraw(context)
        return {"FINISHED"}


class BIM_OT_health_toggle(bpy.types.Operator):
    bl_idname = "bim.health_toggle"
    bl_label = "Show the Elements"
    bl_description = "Show or hide the list of elements and the explanation"
    bl_options = {"REGISTER"}
    key: bpy.props.StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        if self.key in Results.expanded:
            Results.expanded.discard(self.key)
        else:
            Results.expanded.add(self.key)
        _redraw(context)
        return {"FINISHED"}


class BIM_OT_health_check_links(bpy.types.Operator):
    bl_idname = "bim.health_check_links"
    bl_label = "Check Links Against IDS"
    bl_description = (
        "Check every loaded link against the chosen IDS file, one link at a time in the background. "
        "Keep working; the results appear below when each link is done"
    )
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        if not context.scene.BIMHealthProperties.ids_path.strip():
            cls.poll_message_set("Choose an IDS file first.")
            return False
        if not any(link.is_loaded for link in tool.Project.get_project_props().links):
            cls.poll_message_set("No link is loaded.")
            return False
        return True

    def execute(self, context):
        from bonsai.bim.module.health.ids_jobs import IdsJobs

        ids_path = _ids_path(context)
        if not os.path.isfile(ids_path):
            self.report({"ERROR"}, f"The IDS file {ids_path} was not found.")
            return {"CANCELLED"}
        links = [link for link in tool.Project.get_project_props().links if link.is_loaded]
        started = IdsJobs.start(ids_path, links)
        self.report({"INFO"}, f"Checking {started} link(s) in the background.")
        _redraw(context)
        return {"FINISHED"}


class BIM_OT_health_cancel_links(bpy.types.Operator):
    bl_idname = "bim.health_cancel_links"
    bl_label = "Stop Link Check"
    bl_description = "Stop checking links against the IDS"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from bonsai.bim.module.health.ids_jobs import IdsJobs

        IdsJobs.cancel()
        _redraw(context)
        return {"FINISHED"}


class BIM_OT_health_show_link_failures(bpy.types.Operator):
    bl_idname = "bim.health_show_link_failures"
    bl_label = "Show in Link"
    bl_description = (
        "Show only the link's elements that fail this IDS requirement (Unhide All in Links brings the rest back)"
    )
    bl_options = {"REGISTER"}
    link_filepath: bpy.props.StringProperty(options={"SKIP_SAVE"})
    spec_index: bpy.props.IntProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        from bonsai.bim.module.project import link_visibility

        entry = Results.links.get(self.link_filepath) or {}
        specs = entry.get("specs") or []
        if not 0 <= self.spec_index < len(specs):
            return {"CANCELLED"}
        guids = {f["guid"] for f in specs[self.spec_index].get("failed", []) if f.get("guid")}
        link = next((l for l in tool.Project.get_project_props().links if l.filepath == self.link_filepath), None)
        if link is None or not link.is_loaded:
            self.report({"WARNING"}, "This link is not loaded any more.")
            return {"CANCELLED"}
        if not guids:
            self.report({"INFO"}, "The failing elements have no ID to show.")
            return {"CANCELLED"}
        link_visibility.isolate(context, link, guids, label="IDS")
        self.report({"INFO"}, f"Showing {len(guids)} element(s) of {entry.get('name', 'the link')}.")
        return {"FINISHED"}
