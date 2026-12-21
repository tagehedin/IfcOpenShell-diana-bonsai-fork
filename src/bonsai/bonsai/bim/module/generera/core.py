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

"""The Generera steps. Each runs exactly what its own button runs (same locks, same overwrite rules), in a fixed
order; ``write=False`` counts what would change. Must run inside an IFC operator: reading rooms and doors writes
moved objects' placements to the IFC first (as the buttons do), so the check is its own undo step."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

import ifcopenshell.util.element

import bonsai.tool as tool


@dataclass
class StepResult:
    key: str
    title: str
    summary: str = ""
    changes: int = 0
    rows: list = field(default_factory=list)  # (status, label, message, element id)
    seconds: float = 0.0


def _storeys_with_rooms(ifc_file):
    from bonsai.bim.module.rooms.operator import storeys_with_rooms

    return storeys_with_rooms(ifc_file)


def step_rooms(context, write: bool, reshape: bool, data: bool) -> StepResult:
    from bonsai.bim.module.rooms import rooms_core as rc
    from bonsai.bim.module.rooms.operator import StoreyGeometry, refresh_space_objects, room_label, update_storey_rooms

    title = "Rooms and room data"
    result = StepResult("ROOMS", title)
    ifc_file = tool.Ifc.get()
    reshaped = data_changed = 0
    to_refresh = []
    for storey in _storeys_with_rooms(ifc_file):
        r = update_storey_rooms(StoreyGeometry(storey), None, write=write, reshape=reshape, data=data)
        reshaped += r["reshaped"]
        data_changed += r["data_changed"]
        to_refresh += r["to_refresh"]
        for space, status, message in r["rows"]:
            if status in ("UPDATED", "ERROR", rc.RoomMatch.OPEN, rc.RoomMatch.MERGE, rc.RoomMatch.SPLIT):
                kind = "CHANGE" if status == "UPDATED" else "PROBLEM"
                result.rows.append((kind, f"{storey.Name}: {room_label(space)}", message, space.id()))
    if write:
        refresh_space_objects(to_refresh)
    result.changes = reshaped + data_changed
    if not write:
        result.summary = f"{reshaped} rooms to reshape, room data changes in {data_changed}"
    else:
        result.summary = f"{reshaped} rooms reshaped, room data changed in {data_changed}"
    return result


UNNUMBERED = re.compile(r"^\d+$")


def step_numbers(context, write: bool) -> StepResult:
    """Only rooms without a number get one; nothing is renumbered."""
    from bonsai.bim.module.rooms import rooms_core as rc
    from bonsai.bim.module.rooms.operator import rename_space_objects, room_label, storey_rooms

    result = StepResult("NUMBERS", "Numbers for new rooms")
    ifc_file = tool.Ifc.get()
    storeys = ifc_file.by_type("IfcBuildingStorey")
    total = 0
    for storey in _storeys_with_rooms(ifc_file):
        spaces, points = storey_rooms(storey)
        unnumbered = [s for s in spaces if not UNNUMBERED.match((s.Name or "").strip())]
        if not unnumbered:
            continue
        code = rc.storey_code(ifc_file, storey, storeys)
        if write and ifcopenshell.util.element.get_pset(storey, rc.PSET_STOREY, "Våningskod") != code:
            rc.set_storey_code(ifc_file, storey, code)
        old = {s: s.Name for s in unnumbered}
        changes = rc.assign_numbers(ifc_file, storey, spaces, code, points, only=unnumbered, dry_run=not write)
        if write:
            rename_space_objects(changes)
        for space, number in changes.items():
            label = f"{storey.Name}: {old.get(space) or room_label(space)}"
            result.rows.append(("CHANGE", label, f"{'Got' if write else 'Gets'} number {number}.", space.id()))
        total += len(changes)
    result.changes = total
    result.summary = f"{total} new rooms {'numbered' if write else 'to number'}"
    return result


def step_doors(context, write: bool) -> StepResult:
    from bonsai.bim.module.rooms import door_operator

    result = StepResult("DOORS", "Door and window data")
    text, results = door_operator.run(context, write=write)
    props = context.scene.BIMRoomsProperties
    for item in props.door_results:
        kind = "PROBLEM" if item.status in ("PROBLEM", "DUPLICATE") else "CHANGE"
        result.rows.append((kind, item.label, item.message, item.space_id))
    result.changes = sum(1 for d in results if d.kind == "door" and d.number_status == "NEW")
    result.summary = re.sub(r"\s*\(\d+(\.\d+)? s\)\.?$", "", text)  # the step's own time is shown once
    return result


def step_bip(context, write: bool) -> StepResult:
    from bonsai.bim.module.project import bip_pset

    result = StepResult("BIP", "BIP codes")
    stats = bip_pset.sync(tool.Ifc.get(), dry_run=not write)
    if who := stats.get("skipped_foreign"):
        result.summary = f"Skipped: the model was made in another program ({who})"
        return result
    result.changes = stats["changed"] + stats["removed"]
    verb = "updated" if write else "to update"
    result.summary = (
        f"{stats['changed']} elements {verb}, {stats['removed']} empty BIP sets {'removed' if write else 'to remove'}"
    )
    return result


def run_all(context, write: bool) -> list[StepResult]:
    props = context.scene.BIMGenereraProperties
    out = []
    steps = []
    if props.do_rooms or props.do_room_data:
        steps.append(lambda: step_rooms(context, write, props.do_rooms, props.do_room_data))
    if props.do_numbers:
        steps.append(lambda: step_numbers(context, write))
    if props.do_doors:
        steps.append(lambda: step_doors(context, write))
    if props.do_bip:
        steps.append(lambda: step_bip(context, write))
    for step in steps:
        t = time.perf_counter()
        result = step()
        result.seconds = time.perf_counter() - t
        out.append(result)
        print(f"[Generera] {result.title}: {result.summary} ({result.seconds:.1f} s)")
    return out


def store(context, results: list[StepResult], write: bool) -> None:
    props = context.scene.BIMGenereraProperties
    props.rows.clear()
    for r in results:
        head = props.rows.add()
        head.kind = "STEP"
        head.label = r.title
        head.message = f"{r.summary} ({r.seconds:.1f} s)"
        for kind, label, message, element_id in r.rows[:200]:
            row = props.rows.add()
            row.kind, row.label, row.message, row.element_id = kind, label, message, element_id
        if len(r.rows) > 200:
            more = props.rows.add()
            more.kind = "NOTE"
            more.label = f"… and {len(r.rows) - 200} more"
    props.title = "Generated" if write else "Check (nothing changed)"
    props.active_row = 0
