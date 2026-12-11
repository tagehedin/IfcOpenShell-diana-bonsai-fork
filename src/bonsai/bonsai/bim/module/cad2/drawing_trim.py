# Bonsai fork: window trim (smygbrädor, fönsterbänk, foder, fönsterbleck, droppbleck) on or off per drawing.
#
# The trim elements are made by model/reveal_trim.py on every window. Some drawings should not show them (Plan 11
# test 2026-12-11: Martin's Revit plans have none). The switch is stored in IFC as part of the drawing's own filter,
# EPset_Drawing.Exclude, which Bonsai already applies when a drawing is activated and when it is printed - no
# separate setting that could disagree with it.
from __future__ import annotations

import ifcopenshell
import ifcopenshell.api.pset
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.model import reveal_trim


def _parts() -> list[str]:
    return [f'IfcCovering, Name="{kind["object_type"]}"' for kind in reveal_trim.KINDS.values()]


def _split(exclude: str) -> list[str]:
    return [p.strip() for p in exclude.split("+") if p.strip()]


def exclude_of(drawing: ifcopenshell.entity_instance) -> str:
    return ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "Exclude") or ""


def is_editable(drawing: ifcopenshell.entity_instance) -> bool:
    """False when the drawing's Exclude is a saved search (JSON): that one is edited in the drawing's filter."""
    return not exclude_of(drawing).lstrip().startswith("{")


def is_hidden(drawing: ifcopenshell.entity_instance) -> bool:
    parts = set(_split(exclude_of(drawing)))
    return all(p in parts for p in _parts())


def set_hidden(drawing: ifcopenshell.entity_instance, hidden: bool) -> None:
    ifc_file = tool.Ifc.get()
    parts = [p for p in _split(exclude_of(drawing)) if p not in _parts()]
    if hidden:
        parts += _parts()
    pset = tool.Pset.get_element_pset(drawing, "EPset_Drawing")
    if not pset:
        pset = ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name="EPset_Drawing")
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"Exclude": " + ".join(parts) or None})
