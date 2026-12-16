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
"""Renovation phase of a drawing (Skede): which statuses a drawing shows, and how (diana-bonsai-fork, batch 2).

Stored on the drawing (its IfcAnnotation) in the fork pset EPset_Renovation, property Phase, like the fork's
other drawing settings (EPset_DrawingLayerStyles). Not in EPset_Drawing.Exclude: that filter can be a saved search
(JSON) that a status selector cannot be merged into, and a hand-edited selector could silently break the phase.

Applied in tool.Drawing.get_drawing_elements (one "# fork:" line), which Bonsai uses for activating a drawing
(viewport visibility), for printing (OpenCASCADE / Freestyle linework, also per linked IFC) and which proposal 8's
auto-tagging uses; CAD2 linework reads the phase itself for linked models (cad2/drawing_view.py), whose elements
are merged into one Blender object per chunk and cannot be hidden one by one.

Phases (judgment calls, see the batch-2 report):
  ALL         (default) every status; demolished elements dashed
  NEW_STATE   Nytt läge: existing + new; demolished and temporary left out
  DEMOLITION  Rivning: existing + demolished (dashed) + temporary; new left out
  EXISTING    Befintligt (before the works): existing + demolished, drawn alike (not dashed); new and temporary out
Elements without a status are shown in every phase (never hidden silently).
"""

from __future__ import annotations

import ifcopenshell
import ifcopenshell.api.pset
import ifcopenshell.util.element

from bonsai.bim.module.status import status as st

PSET_NAME = "EPset_Renovation"
PHASES = ("ALL", "NEW_STATE", "DEMOLITION", "EXISTING")
PHASE_LABELS = {
    "ALL": "All statuses",
    "NEW_STATE": "Nytt läge",
    "DEMOLITION": "Rivning",
    "EXISTING": "Befintligt",
}
PHASE_DESCRIPTIONS = {
    "ALL": "Every element is drawn; demolished (Rivs) elements are dashed",
    "NEW_STATE": "Existing and new elements; demolished and temporary elements are left out",
    "DEMOLITION": "Existing, demolished (dashed) and temporary elements; new elements are left out",
    "EXISTING": "The building before the works: existing and demolished elements, drawn alike; new and temporary left out",
}
HIDDEN = {
    "ALL": frozenset(),
    "NEW_STATE": frozenset({"DEMOLISH", "TEMPORARY"}),
    "DEMOLITION": frozenset({"NEW"}),
    "EXISTING": frozenset({"NEW", "TEMPORARY"}),
}


def get_phase(drawing: ifcopenshell.entity_instance | None) -> str:
    if drawing is None:
        return "ALL"
    value = ifcopenshell.util.element.get_pset(drawing, PSET_NAME, "Phase")
    return value if value in PHASES else "ALL"


def set_phase(ifc_file: ifcopenshell.file, drawing: ifcopenshell.entity_instance, phase: str) -> None:
    pset = ifcopenshell.util.element.get_pset(drawing, PSET_NAME)
    if phase == "ALL":
        if pset:
            ifcopenshell.api.pset.remove_pset(ifc_file, product=drawing, pset=ifc_file.by_id(pset["id"]))
        return
    pset_entity = ifc_file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(ifc_file, drawing, PSET_NAME)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset_entity, properties={"Phase": phase})


def hidden_statuses(drawing) -> frozenset[str]:
    return HIDDEN[get_phase(drawing)]


def filter_elements(drawing, elements: set, ifc_file: ifcopenshell.file) -> set:
    """The drawing's elements without those its phase leaves out. Annotations and spatial elements stay."""
    hidden = hidden_statuses(drawing)
    if not hidden or not elements:
        return elements
    candidates = [e for e in elements if e.is_a("IfcElement")]
    statuses = st.effective_statuses(ifc_file, candidates)
    return {e for e in elements if statuses.get(e.id()) not in hidden}


def drawn_status(element, drawing) -> str | None:
    """The status an element is drawn as in this drawing: in Befintligt, demolished elements look existing."""
    status = st.effective_status(element) if element.is_a("IfcElement") else None
    if status == "DEMOLISH" and get_phase(drawing) == "EXISTING":
        return "EXISTING"
    return status


def svg_classes(element, drawing) -> list[str]:
    """CSS classes for Bonsai's own (OpenCASCADE / Freestyle) linework: status-existing, status-new,
    status-demolish, status-temporary. A stylesheet can style them (the shipped default.css dashes demolish)."""
    try:
        status = drawn_status(element, drawing)
    except Exception:
        return []
    return [f"status-{status.lower()}"] if status else []
