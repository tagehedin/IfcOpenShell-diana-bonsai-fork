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

"""Save Guard (diana-bonsai-fork, batch 2, proposal 5): a quick model check after every Save IFC.

ExportIFC._execute (project/operator.py, "# fork: Save Guard") calls after_save() once the file is written. The
save is never blocked or changed: when the check finds problems the status bar says "Saved, but ..." with the
count, and a small window with "Open Modellkontroll" appears, once per new set of problems (the same problems
again at the next Ctrl+S do not pop up again).

The check has a time budget (checks.SAVE_BUDGET, 0.35 s). On a very large model the rules that did not fit are
named in the panel and run first at the next save, so every rule gets its turn over a few saves.

Results live here (Results), not in the .blend: they refer to step ids of the open IFC and are cleared when
another file is opened.
"""

from __future__ import annotations

import time
from typing import Optional

import bpy
import ifcopenshell

import bonsai.tool as tool
from bonsai.bim.file_token import file_token
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.health import checks
from bonsai.bim.module.health.checks import Finding, Item, Report


class Results:
    report: Optional[Report] = None  # what the panel shows
    when: float = 0.0  # time.time() of report
    source: str = ""  # "save" or "check"
    carried: set[str] = set()  # rule ids kept from an older Modellkontroll (may be out of date)
    carried_when: float = 0.0
    skipped_by_file: dict[str, list[str]] = {}  # Save Guard rotation on large models
    too_big_by_file: dict[str, set[str]] = {}  # rules that never fit the save budget on this file
    popup_signature: tuple = ()  # the problems last shown in the pop-up
    links: dict[str, dict] = {}  # link IDS results by link filepath (ids_jobs.py)
    expanded: set[str] = set()  # rule ids opened in the panel
    last_save_seconds: float = 0.0
    out_of_date: bool = False  # an undo or redo changed the model after the report was made (review F8)
    file_id: int = 0  # file_token() of the ifcopenshell.file the report belongs to (id() can be reused)

    @classmethod
    def current(cls) -> Optional[Report]:
        """The report, if it still belongs to the open IFC (another project opened = old step ids)."""
        if cls.report is not None and cls.file_id != file_token(tool.Ifc.get()):
            cls.clear()
        return cls.report

    @classmethod
    def clear(cls) -> None:
        cls.report = None
        cls.out_of_date = False
        cls.when = 0.0
        cls.source = ""
        cls.carried = set()
        cls.popup_signature = ()
        cls.links = {}
        cls.expanded = set()


def ignored_rules() -> set[str]:
    props = getattr(bpy.context.scene, "BIMHealthProperties", None)
    if props is None or not props.ignored:
        return set()
    return {r for r in props.ignored.split(",") if r}


# ---------------------------------------------------------------------------------------------------------------
# Blender-side rules (the IFC rules are in checks.py)
# ---------------------------------------------------------------------------------------------------------------


def blender_checks(ifc: ifcopenshell.file, full: bool = False) -> list[Finding]:
    edited = Finding(checks.EDITED_NOT_WRITTEN)
    for obj in list(IfcStore.edited_objs):
        try:
            name = obj.name
        except ReferenceError:  # deleted since
            continue
        element = tool.Ifc.get_entity(obj)
        if element is None:
            continue
        edited.items.append(Item(element.id(), f'"{name}" has shape edits that are not in the IFC.', object_name=name))

    shared = Finding(checks.SHARED_ELEMENT)
    owner: dict[int, str] = {}
    for obj in _project_objects():
        if obj.library is not None or obj.override_library is not None:
            continue  # library objects belong to other files
        step_id = obj.BIMObjectProperties.ifc_definition_id
        if not step_id:
            continue
        if step_id in owner:
            first = owner[step_id]
            real = IfcStore.id_map.get(step_id)
            copy_name = obj.name if real is None or real.name != obj.name else first
            keep_name = first if copy_name == obj.name else obj.name
            if _exists(ifc, step_id):
                shared.items.append(
                    Item(
                        step_id,
                        f'"{copy_name}" points to the same IFC element as "{keep_name}".',
                        object_name=copy_name,
                    )
                )
        else:
            owner[step_id] = obj.name
    findings = [edited, shared]
    if full:
        findings.append(_not_saved_objects())
    return [f for f in findings if f.items]


def _exists(ifc: ifcopenshell.file, step_id: int) -> bool:
    try:
        ifc.by_id(step_id)
        return True
    except RuntimeError:
        return False


def _project_collection() -> Optional[bpy.types.Collection]:
    project = tool.Ifc.get().by_type("IfcProject")
    project_obj = tool.Ifc.get_object(project[0]) if project else None
    return getattr(getattr(project_obj, "BIMObjectProperties", None), "collection", None)


def _project_objects():
    """The objects of the IFC project's collection tree. Not bpy.data.objects: with large links loaded that
    holds hundreds of thousands of library objects, and walking them would cost the Save Guard its budget."""
    collection = _project_collection()
    return collection.all_objects if collection is not None else bpy.data.objects


def _not_saved_objects() -> Finding:
    """Plain Blender objects inside the IFC project's collections: they are not written to the IFC."""
    finding = Finding(checks.NOT_SAVED)
    collection = _project_collection()
    if collection is None:
        return finding
    for obj in collection.all_objects:
        if obj.library is not None or obj.BIMObjectProperties.ifc_definition_id:
            continue
        if obj.type not in {"MESH", "CURVE", "SURFACE", "META", "FONT"}:
            continue  # empties, cameras, lights: helpers, not building parts
        if tool.Geometry.is_representation_item(obj):
            continue  # Bonsai's item editing helpers
        finding.items.append(Item(0, f'"{obj.name}" is a Blender object only.', object_name=obj.name))
    return finding


# ---------------------------------------------------------------------------------------------------------------
# Running and keeping results
# ---------------------------------------------------------------------------------------------------------------


def _file_key() -> str:
    return tool.Blender.get_bim_props().ifc_file or str(id(tool.Ifc.get()))


BLENDER_RULES = {"edited_not_written", "shared_element"}


def store(report: Report, source: str) -> None:
    """Keep a new report. Rules this run did not look at (deep-only rules after a save, rules skipped for time)
    keep their earlier findings, marked in the panel as coming from an earlier check."""
    previous = Results.current()
    carried: set[str] = set()
    if previous is not None:
        covered = report.covered

        def is_covered(rule_id: str) -> bool:
            return rule_id in covered or (rule_id.startswith("ids:") and "ids:*" in covered)

        for finding in previous.findings:
            if not is_covered(finding.rule.id):
                report.findings.append(finding)
                carried.add(finding.rule.id)
        if carried:
            Results.carried_when = Results.carried_when if Results.carried else Results.when
    Results.report = report
    Results.out_of_date = False
    Results.file_id = file_token(tool.Ifc.get())
    Results.when = time.time()
    Results.source = source
    Results.carried = carried


def problems(report: Optional[Report], quick_only: bool = False) -> list[Finding]:
    """Findings that count as problems: not notes, not ignored (and, for the pop-up, only this save's rules)."""
    if report is None:
        return []
    ignored = ignored_rules()
    return [
        f
        for f in report.findings
        if f.rule.severity != checks.NOTE
        and f.rule.id not in ignored
        and not (quick_only and f.rule.id in Results.carried)
    ]


def run_save_check() -> Report:
    ifc = tool.Ifc.get()
    start = time.perf_counter()
    key = _file_key()
    blender_findings = blender_checks(ifc)
    budget = max(0.05, checks.SAVE_BUDGET - (time.perf_counter() - start))
    too_big = Results.too_big_by_file.setdefault(key, set())
    report = checks.run_quick(ifc, budget=budget, first=Results.skipped_by_file.get(key, ()), exclude=too_big)
    report.findings[:0] = blender_findings
    report.covered.update(BLENDER_RULES)
    too_big.update(report.too_big)
    Results.skipped_by_file[key] = [s for s in report.skipped if s not in too_big]
    report.too_big = sorted(too_big)
    report.seconds = time.perf_counter() - start
    store(report, "save")
    return report


def after_save(operator: bpy.types.Operator, context: bpy.types.Context) -> None:
    """Called by Save IFC after the file is written. Never raises, never changes the model."""
    props = getattr(context.scene, "BIMHealthProperties", None)
    if props is not None and not props.check_on_save:
        return
    try:
        report = run_save_check()
    except Exception as error:  # the check must never break a save
        print(f"Bonsai Save Guard: the model check failed ({error}); the file was saved.")
        return
    Results.last_save_seconds = report.seconds
    found = problems(report, quick_only=True)
    count = sum(len(f.items) for f in found)
    skipped = ", ".join(checks.CHECK_NAMES.get(s, s) for s in sorted(set(report.skipped) | set(report.too_big)))
    print(
        f"Bonsai Save Guard: {count} problem(s) in {report.seconds:.2f} s"
        + (f"; not checked this time (large model): {skipped}" if skipped else "")
    )
    for error in report.errors:
        print(f"Bonsai Save Guard: a rule failed: {error}")
    if not count:
        Results.popup_signature = ()
        return
    text = checks.summary(found)
    operator.report(
        {"WARNING"},
        f"IFC saved, but the model check found {count} problem{'s' if count != 1 else ''}: {text}. "
        "See Modellkontroll (sidebar, Bonsai tab).",
    )
    signature = tuple(sorted((f.rule.id, len(f.items)) for f in found))
    if signature == Results.popup_signature or bpy.app.background or context.window is None:
        return
    Results.popup_signature = signature
    try:
        bpy.ops.bim.health_show_report("INVOKE_DEFAULT")
    except RuntimeError as error:  # e.g. saved from a script without a window
        print(f"Bonsai Save Guard: could not show the report window ({error}).")


@bpy.app.handlers.persistent
def on_undo_redo(*args) -> None:
    """Review F8: after Ctrl+Z of a Fix the list still showed the post-fix result. Running the check again on every
    undo would cost up to 0.35 s on big models, so the panel only says the list may be out of date."""
    if Results.report is not None:
        Results.out_of_date = True


@bpy.app.handlers.persistent
def on_file_loaded(*args) -> None:
    from bonsai.bim.module.health.ids_jobs import IdsJobs

    IdsJobs.reset()  # a link check of the previous file: stop it (Blender has dropped its timer anyway)
    Results.clear()
    Results.skipped_by_file = {}
    Results.too_big_by_file = {}
