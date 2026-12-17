# Bonsai fork: window trim (smygbrädor, fönsterbänk, foder, fönsterbleck, droppbleck) on or off per plan drawing.
#
# Since 2026-12-16 the trim is part of the window TYPE (window_trim/logic.py, Martin's decision): its parts are no
# longer elements, so a drawing filter cannot exclude them. Plans draw a window from its Plan/Body symbol, not by
# cutting its 3D body; each trimmed window type also has a sibling plan symbol WITH the trim outlines, in the
# subcontext Plan/Body/USERDEFINED "MedFönstertillbehör". A plan drawing whose AS_Ritning.VisaFönstertillbehör is
# true draws from that sibling first (drawing/operator.py get_linework_contexts, '# fork:'); every other plan
# shows the symbol without trim. Sections and elevations cut the 3D body, so they always show the trim (switch a
# part off in the window type to leave it out everywhere). The export (SVG/DXF) is never edited afterwards.
#
# Models not yet upgraded still have the old generated IfcCoverings: for them the toggle also writes the old
# EPset_Drawing.Exclude groups, so the button keeps working until the model is upgraded.
from __future__ import annotations

import ifcopenshell
import ifcopenshell.api.pset
import ifcopenshell.util.element

PSET = "AS_Ritning"
PROP = "VisaFönstertillbehör"
PLAN_VIEWS = ("PLAN_VIEW",)


def split_exclude(exclude: str) -> list[str]:
    return [p.strip() for p in (exclude or "").split("+") if p.strip()]


_split = split_exclude  # kept for drawing/operator.py ExcludeHidden


def exclude_of(drawing: ifcopenshell.entity_instance) -> str:
    return ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "Exclude") or ""


def is_editable(drawing: ifcopenshell.entity_instance) -> bool:
    """False when the drawing's Exclude is a saved search (JSON): that one is edited in the drawing's filter."""
    return not exclude_of(drawing).lstrip().startswith("{")


def target_view(drawing: ifcopenshell.entity_instance) -> str:
    return ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "TargetView") or ""


def is_plan(drawing: ifcopenshell.entity_instance) -> bool:
    return target_view(drawing) in PLAN_VIEWS


def _has_legacy(file: ifcopenshell.file) -> bool:
    from bonsai.bim.module.window_trim import logic

    return bool(logic.legacy_coverings(file))


def _legacy_parts() -> list[str]:
    from bonsai.bim.module.window_trim import logic

    return logic.legacy_exclude_parts()


def is_shown(drawing: ifcopenshell.entity_instance) -> bool:
    """Does this plan drawing show the window trim? New drawings: no (as in Martin's Revit plans)."""
    value = ifcopenshell.util.element.get_pset(drawing, PSET, PROP)
    if isinstance(value, bool):
        return value
    if _has_legacy(drawing.file):  # not upgraded yet: the old coverings show unless excluded
        parts = set(split_exclude(exclude_of(drawing)))
        return not all(p in parts for p in _legacy_parts())
    return False


def is_hidden(drawing: ifcopenshell.entity_instance) -> bool:
    return not is_shown(drawing)


def set_shown(drawing: ifcopenshell.entity_instance, shown: bool) -> None:
    file = drawing.file
    pset = ifcopenshell.util.element.get_pset(drawing, PSET)
    pset = file.by_id(pset["id"]) if pset else ifcopenshell.api.pset.add_pset(file, product=drawing, name=PSET)
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties={PROP: bool(shown)})
    if _has_legacy(file) and is_editable(drawing):
        parts = [p for p in split_exclude(exclude_of(drawing)) if p not in _legacy_parts()]
        if not shown:
            parts += _legacy_parts()
        epset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing")
        epset = (
            file.by_id(epset["id"])
            if epset
            else ifcopenshell.api.pset.add_pset(file, product=drawing, name="EPset_Drawing")
        )
        ifcopenshell.api.pset.edit_pset(file, pset=epset, properties={"Exclude": " + ".join(parts) or None})


def set_hidden(drawing: ifcopenshell.entity_instance, hidden: bool) -> None:
    set_shown(drawing, not hidden)


def linework_trim_contexts(ifc: ifcopenshell.file, drawing) -> list[int]:
    """Context ids to draw first in this drawing: the 'MedFönstertillbehör' plan symbols when the drawing shows
    trim, else none. Used by drawing/operator.py get_linework_contexts."""
    if drawing is None or not is_plan(drawing) or not is_shown(drawing):
        return []
    from bonsai.bim.module.window_trim import logic

    return [c.id() for c in logic.trim_plan_contexts(ifc)]


def trim_representation(element: ifcopenshell.entity_instance, context_ids: list[int]):
    """The element's own representation in one of the 'MedFönstertillbehör' contexts (a window whose type has
    trim), else None. Used by tool/drawing.py activate_drawing, so a plan that shows trim swaps windows to that
    symbol (CAD2 draws from the Blender objects)."""
    if not context_ids or not element.is_a("IfcWindow"):
        return None
    for representation in getattr(element.Representation, "Representations", None) or ():
        if representation.ContextOfItems.id() in context_ids:
            return representation
    return None
