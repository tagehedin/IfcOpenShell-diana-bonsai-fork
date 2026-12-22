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
"""Planark i serie (fork, batch 7c item 18 part 2, 2026-12-22). No bpy.

A series starts from a model sheet that holds one plan drawing. "Skapa planark" makes, for each chosen storey:
- a plan drawing: Bonsai's duplicate of the model plan (same framing, styles, view template), its camera moved up or
  down by the storey difference, AssociatedLevel set, named by replacing the model storey's name;
- a sheet with the model sheet's title block, named and numbered from the model sheet the same way (the storey's
  number replaces the model storey's number in the sheet number, e.g. A-40-1-08-11-000 -> A-40-1-08-12-000; when the
  model number has no storey number in it, -2, -3 ... is added);
- every entry of the model sheet's layout (the plan, legends, schedules, notes) copied to the same position, so the
  plans line up sheet to sheet and note blocks are on all of them.
The series is stored on the project (AS_Arkserier, JSON per model sheet). Running it again adds missing storeys and
puts references added to the model sheet since then on the series' other sheets too.
"""

from __future__ import annotations

import copy
import json
import os
import re
import xml.etree.ElementTree as ET

import ifcopenshell
import ifcopenshell.api.pset
import ifcopenshell.util.element

PSET = "AS_Arkserier"


def _project(ifc_file):
    return ifc_file.by_type("IfcProject")[0]


def series(ifc_file) -> dict:
    raw = ifcopenshell.util.element.get_pset(_project(ifc_file), PSET, "Serier")
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return {}


def save_series(ifc_file, data: dict) -> None:
    project = _project(ifc_file)
    pset = ifcopenshell.util.element.get_pset(project, PSET)
    pset = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, product=project, name=PSET)
    ifcopenshell.api.pset.edit_pset(
        ifc_file, pset=pset, properties={"Serier": ifc_file.createIfcText(json.dumps(data, ensure_ascii=False))}
    )


def storey_number(name: str) -> str | None:
    m = re.search(r"\d+", name or "")
    return m.group(0) if m else None


def replace_storey(text: str, old_storey: str, new_storey: str) -> str | None:
    """text with the model storey's name replaced (same case style); None when it is not in the text."""
    if not text or not old_storey:
        return None
    i = text.lower().find(old_storey.lower())
    if i < 0:
        return None
    found = text[i : i + len(old_storey)]
    new = new_storey.upper() if found.isupper() else new_storey
    return text[:i] + new + text[i + len(old_storey) :]


def sheet_identification(model_id: str, old_storey: str, new_storey: str, index: int) -> str:
    old_n, new_n = storey_number(old_storey), storey_number(new_storey)
    if old_n and new_n and len(old_n) == len(new_n):
        parts = re.split(r"(\d+)", model_id)
        hits = [i for i, p in enumerate(parts) if p == old_n]
        if len(hits) == 1:
            parts[hits[0]] = new_n
            return "".join(parts)
    return f"{model_id}-{index}"


def copy_layout_entries(model_layout: str, new_layout: str, rewrite) -> int:
    """Copy every placed entry (<g data-type=...>) of the model layout into the new layout, same position.
    rewrite(g) adjusts ids/links of a copy and returns False to skip it. Returns entries copied."""
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
    model = ET.parse(model_layout).getroot()
    tree = ET.parse(new_layout)
    root = tree.getroot()
    n = 0
    for g in model:
        if g.tag.endswith("g") and g.get("data-type") and g.get("data-type") != "titleblock":
            entry = copy.deepcopy(g)
            if rewrite(entry):
                root.append(entry)
                n += 1
    tree.write(new_layout)
    return n


def relink(entry, old_href_target: str, new_target: str, layout_dir: str) -> None:
    for image in entry.iter():
        for key in list(image.attrib):
            if key.endswith("href") and os.path.basename(image.attrib[key]) == os.path.basename(old_href_target):
                image.attrib[key] = os.path.relpath(new_target, layout_dir)
