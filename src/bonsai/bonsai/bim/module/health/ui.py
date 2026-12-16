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

import textwrap
import time

from bpy.types import Panel

import bonsai.tool as tool
from bonsai.bim.module.health import checks, save_guard
from bonsai.bim.module.health.save_guard import Results

ICONS = {checks.ERROR: "ERROR", checks.WARNING: "INFO", checks.NOTE: "QUESTION"}
ITEMS_SHOWN = 40  # per rule; Select All reaches every item


def _wrap(layout, text: str, width: int) -> None:
    col = layout.column(align=True)
    col.scale_y = 0.8
    for line in textwrap.wrap(text, max(30, width)):
        col.label(text=line)


def _clock(when: float) -> str:
    return time.strftime("%H:%M", time.localtime(when)) if when else "?"


def draw_finding(layout, finding: checks.Finding, width: int, carried: bool, ignored: bool = False) -> None:
    rule = finding.rule
    key = rule.id
    expanded = key in Results.expanded
    box = layout.box()
    row = box.row(align=True)
    row.operator(
        "bim.health_toggle", text="", icon="DISCLOSURE_TRI_DOWN" if expanded else "DISCLOSURE_TRI_RIGHT", emboss=False
    ).key = key
    row.label(text=f"{len(finding.items)} {rule.title}", icon=ICONS.get(rule.severity, "DOT"))
    sub = row.row(align=True)
    if any(i.element_id or i.object_name for i in finding.items):
        sub.operator("bim.health_select_rule", text="", icon="RESTRICT_SELECT_OFF").rule_id = key
    if rule.fix and any(i.fixable for i in finding.items) and not carried:
        sub.operator("bim.health_fix", text="Fix", icon="TOOL_SETTINGS").rule_id = key
    op = sub.operator("bim.health_ignore", text="", icon="CHECKBOX_DEHLT" if ignored else "HIDE_ON")
    op.rule_id = key
    op.ignore = not ignored
    if carried:
        box.label(text=f"From the check at {_clock(Results.carried_when)}; press Check Model to update.", icon="TIME")
    if not expanded:
        return
    _wrap(box, rule.explain, width)
    col = box.column(align=True)
    for item in finding.items[:ITEMS_SHOWN]:
        row = col.row(align=True)
        row.label(text=item.text)
        if item.element_id or item.object_name:
            op = row.operator("bim.health_select", text="", icon="RESTRICT_SELECT_OFF")
            op.element_id = item.element_id
            op.object_name = item.object_name
            op = row.operator("bim.health_select", text="", icon="ZOOM_SELECTED")
            op.element_id = item.element_id
            op.object_name = item.object_name
            op.zoom = True
    if len(finding.items) > ITEMS_SHOWN:
        col.label(text=f"... and {len(finding.items) - ITEMS_SHOWN} more (Select All selects every one).")


def draw_report(layout, context) -> None:
    props = context.scene.BIMHealthProperties
    width = int((context.region.width if context.region else 400) / 7.5)
    row = layout.row(align=True)
    row.scale_y = 1.3
    row.operator("bim.health_check_model", icon="CHECKMARK")
    row = layout.row(align=True)
    row.prop(
        props,
        "show_settings",
        text="Settings",
        icon="DISCLOSURE_TRI_DOWN" if props.show_settings else "DISCLOSURE_TRI_RIGHT",
        emboss=False,
    )
    if props.show_settings:
        box = layout.box()
        box.prop(props, "check_on_save")
        box.prop(props, "run_schema")
        box.prop(props, "ids_path")
        row = box.row(align=True)
        row.operator("bim.health_check_links", icon="LINKED")

    report = Results.current()
    if report is None:
        _wrap(
            layout,
            "Not checked yet. Every Save IFC runs a quick check; Check Model runs the full check.",
            width,
        )
    else:
        ignored = save_guard.ignored_rules()
        source = {"save": "at save", "check": "Check Model", "fix": "after a fix"}.get(Results.source, "")
        count = checks.count_problems(report.findings, ignored)
        icon = "ERROR" if count else "CHECKMARK"
        layout.label(
            text=f"{count} problem(s) - {source} at {_clock(Results.when)} ({report.seconds:.1f} s)", icon=icon
        )
        if Results.out_of_date:
            _wrap(
                layout,
                "Undo or redo changed the model since then: this list may be out of date. "
                "Press Check Model to see the current state.",
                width,
            )
        later = [s for s in report.skipped if s not in report.too_big]
        if later:
            names = ", ".join(checks.CHECK_NAMES.get(s, s) for s in later)
            _wrap(
                layout,
                f"Large model: not checked at this save (time limit): {names}. They are checked first at the next "
                "save, or press Check Model.",
                width,
            )
        if report.too_big:
            names = ", ".join(checks.CHECK_NAMES.get(s, s) for s in report.too_big)
            _wrap(
                layout,
                f"This model is too large to check {names} within the half second a save may take. "
                "Check Model checks them.",
                width,
            )
        for error in report.errors:
            _wrap(layout, f"A check could not run: {error}", width)
        order = {checks.ERROR: 0, checks.WARNING: 1, checks.NOTE: 2}
        shown = sorted(
            (f for f in report.findings if f.rule.id not in ignored),
            key=lambda f: (order.get(f.rule.severity, 3), f.rule.id),
        )
        for finding in shown:
            draw_finding(layout, finding, width, carried=finding.rule.id in Results.carried)
        hidden = [f for f in report.findings if f.rule.id in ignored]
        if hidden:
            row = layout.row()
            row.prop(
                props,
                "show_ignored",
                text=f"Ignored ({len(hidden)})",
                emboss=False,
                icon="DISCLOSURE_TRI_DOWN" if props.show_ignored else "DISCLOSURE_TRI_RIGHT",
            )
            if props.show_ignored:
                for finding in hidden:
                    draw_finding(layout, finding, width, carried=finding.rule.id in Results.carried, ignored=True)

    draw_links(layout, width)


def draw_links(layout, width: int) -> None:
    if not Results.links:
        return
    from bonsai.bim.module.health.ids_jobs import IdsJobs

    layout.separator()
    row = layout.row()
    row.label(text="Links against the IDS", icon="LINKED")
    if IdsJobs.busy():
        row.operator("bim.health_cancel_links", text="", icon="CANCEL")
    for filepath, entry in Results.links.items():
        box = layout.box()
        state = entry.get("state")
        name = entry.get("name", filepath)
        if state in ("queued", "running"):
            box.label(text=f"{name}: {'waiting' if state == 'queued' else 'checking ...'}", icon="SORTTIME")
            continue
        if state == "failed":
            box.label(text=f"{name}: the check failed.", icon="ERROR")
            _wrap(box, entry.get("error", ""), width)
            continue
        specs = entry.get("specs", [])
        failed = [s for s in specs if s.get("failed") or s.get("status") is False]
        if not failed:
            box.label(text=f"{name}: meets all {len(specs)} IDS requirement(s).", icon="CHECKMARK")
            continue
        box.label(text=f"{name}: {len(failed)} of {len(specs)} requirement(s) not met.", icon="ERROR")
        for index, spec in enumerate(specs):
            if not (spec.get("failed") or spec.get("status") is False):
                continue
            key = f"link:{filepath}:{index}"
            row = box.row(align=True)
            row.operator(
                "bim.health_toggle",
                text="",
                icon="DISCLOSURE_TRI_DOWN" if key in Results.expanded else "DISCLOSURE_TRI_RIGHT",
                emboss=False,
            ).key = key
            elements = [f for f in spec.get("failed", []) if f.get("class")]
            if elements:
                row.label(text=f'{len(elements)} fail "{spec.get("name", "")}"')
            else:
                row.label(text=f'Not met: "{spec.get("name", "")}"')
            op = row.operator("bim.health_show_link_failures", text="", icon="HIDE_OFF")
            op.link_filepath = filepath
            op.spec_index = index
            if key in Results.expanded:
                if spec.get("description"):
                    _wrap(box, spec["description"], width)
                col = box.column(align=True)
                for failure in spec["failed"][:ITEMS_SHOWN]:
                    cls = failure.get("class", "")
                    if not cls:  # a requirement on the whole file, not on one element
                        col.label(text=failure.get("reason", ""))
                        continue
                    col.label(
                        text=f'{cls[3:] if cls.startswith("Ifc") else cls} "{failure.get("name", "")}": {failure.get("reason", "")}'
                    )
                if len(spec["failed"]) > ITEMS_SHOWN:
                    col.label(text=f"... and {len(spec['failed']) - ITEMS_SHOWN} more.")


class BIM_PT_modellkontroll(Panel):
    """Modellkontroll: the model's data health, on demand; the Save Guard fills it after every save."""

    bl_label = "Modellkontroll (Model Check)"
    bl_idname = "BIM_PT_modellkontroll"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Bonsai"
    bl_options = {"DEFAULT_CLOSED"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def draw_header(self, context):
        report = Results.current()
        if report is None:
            return
        count = checks.count_problems(report.findings, save_guard.ignored_rules())
        self.layout.label(text=str(count) if count else "", icon="ERROR" if count else "CHECKMARK")

    def draw(self, context):
        draw_report(self.layout, context)
