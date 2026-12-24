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
"""Vymallar (view templates), fork batch 7b-12, 2026-12-22.

A template is a named set of drawing settings in groups; each group is either controlled by the template or not.
Applying a template to a drawing writes the controlled groups and remembers the template on the drawing, so that
editing the template later updates every drawing that follows it; groups the template does not control stay as
the user set them on each drawing.

Storage, all on IFC entities (undoable through Bonsai's IFC transactions):
- IfcProject pset "AS_Vymallar": one IfcText property per template, "<name>" = JSON
  {"controls": [group, ...], "values": {group: {...}}};
- drawing pset "AS_Ritning": "Vymall" = template name, "VymallUtesluter" = the Exclude part the template last added
  (so it can be swapped without touching the rest of the drawing's Exclude).

Groups:
- scale: EPset_Drawing Scale/HumanScale/IsNTS
- styles: EPset_Drawing Stylesheet/Markers/Symbols/Patterns/ShadingStyles/CurrentShadingStyle
- content: EPset_Drawing HasUnderlay/HasLinework/HasAnnotation/SurfaceColours/SurfaceShadows/SurfacePresentation
- phase: EPset_Renovation.Phase (status/phase.py)
- trim: AS_Ritning.VisaFönstertillbehör (cad2/drawing_trim.py)
- patterns: AS_Ritning.VisaYtmönster/DoldaYtmönster (surface_pattern module)
- colours: AS_Ritning.Färgschema (colour_scheme module)
- exclude: one part of EPset_Drawing.Exclude owned by the template (parts are joined with " + ")
Not in a template (names a limit): camera depth and the drawing's extent (they belong to each view's geometry),
and link print settings (they are per link, not per drawing).
"""

from __future__ import annotations

import json

import ifcopenshell.api.pset
import ifcopenshell.util.element

PROJECT_PSET = "AS_Vymallar"
DRAWING_PSET = "AS_Ritning"
TEMPLATE_PROP = "Vymall"
EXCLUDE_PROP = "VymallUtesluter"

GROUPS = ("scale", "styles", "content", "phase", "trim", "patterns", "colours", "exclude")
GROUP_LABELS = {
    "scale": "Scale",
    "styles": "Styles",
    "content": "Content",
    "phase": "Phase",
    "trim": "Window Trim",
    "patterns": "Material Patterns",
    "colours": "Colour Scheme",
    "exclude": "Exclude",
}
EPSET = "EPset_Drawing"
EPSET_KEYS = {
    "scale": ("Scale", "HumanScale", "IsNTS"),
    "styles": ("Stylesheet", "Markers", "Symbols", "Patterns", "ShadingStyles", "CurrentShadingStyle"),
    "content": (
        "HasUnderlay",
        "HasLinework",
        "HasAnnotation",
        "SurfaceColours",
        "SurfaceShadows",
        "SurfacePresentation",
        "SurfacePresentationStyle",
    ),
}


# ---------------------------------------------------------------- storage


def templates(ifc_file) -> dict[str, dict]:
    project = ifc_file.by_type("IfcProject")[0]
    out = {}
    for name, value in (ifcopenshell.util.element.get_pset(project, PROJECT_PSET) or {}).items():
        if name == "id" or not isinstance(value, str):
            continue
        try:
            data = json.loads(value)
        except ValueError:
            continue
        if isinstance(data, dict):
            data.setdefault("controls", list(GROUPS))
            data.setdefault("values", {})
            out[name] = data
    return dict(sorted(out.items(), key=lambda kv: kv[0].lower()))


def _project_pset(ifc_file):
    project = ifc_file.by_type("IfcProject")[0]
    pset = ifcopenshell.util.element.get_pset(project, PROJECT_PSET)
    if pset:
        return ifc_file.by_id(pset["id"])
    return ifcopenshell.api.pset.add_pset(ifc_file, product=project, name=PROJECT_PSET)


def save_template(ifc_file, name: str, data: dict) -> None:
    text = json.dumps({"controls": list(data["controls"]), "values": data["values"]}, ensure_ascii=False)
    ifcopenshell.api.pset.edit_pset(
        ifc_file, pset=_project_pset(ifc_file), properties={name: ifc_file.createIfcText(text)}
    )


def delete_template(ifc_file, name: str) -> int:
    """Remove the template; drawings keep their settings and stop following it. Returns how many followed."""
    n = 0
    for drawing in drawings_using(ifc_file, name):
        _set_drawing_props(ifc_file, drawing, {TEMPLATE_PROP: None})
        n += 1
    pset = _project_pset(ifc_file)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={name: None}, should_purge=True)
    if not [
        k
        for k in ifcopenshell.util.element.get_pset(ifc_file.by_type("IfcProject")[0], PROJECT_PSET) or {}
        if k != "id"
    ]:
        ifcopenshell.api.pset.remove_pset(ifc_file, product=ifc_file.by_type("IfcProject")[0], pset=pset)
    return n


def drawings(ifc_file) -> list:
    return [a for a in ifc_file.by_type("IfcAnnotation") if a.ObjectType == "DRAWING"]


def template_of(drawing) -> str:
    return ifcopenshell.util.element.get_pset(drawing, DRAWING_PSET, TEMPLATE_PROP) or ""


def controlling_template(ifc_file, drawing, group: str) -> str | None:
    """fork review 12-22: the name of the template the drawing follows when that template controls `group`."""
    name = template_of(drawing)
    data = templates(ifc_file).get(name) if name else None
    return name if data is not None and group in data.get("controls", ()) else None


def drawings_using(ifc_file, name: str) -> list:
    return [d for d in drawings(ifc_file) if template_of(d) == name]


def _set_drawing_props(ifc_file, drawing, properties: dict) -> None:
    pset = ifcopenshell.util.element.get_pset(drawing, DRAWING_PSET)
    if pset:
        pset = ifc_file.by_id(pset["id"])
    elif all(v is None for v in properties.values()):
        return
    else:
        pset = ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=DRAWING_PSET)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=properties, should_purge=True)
    if not pset.HasProperties:  # an empty property set is invalid IFC
        ifcopenshell.api.pset.remove_pset(ifc_file, product=drawing, pset=pset)


# ---------------------------------------------------------------- capture / apply


def split_exclude(exclude: str) -> list[str]:
    return [p.strip() for p in (exclude or "").split("+") if p.strip()]


def capture(drawing) -> dict[str, dict]:
    """The drawing's current settings, per group."""
    from bonsai.bim.module.cad2 import drawing_trim
    from bonsai.bim.module.status import phase

    pset = ifcopenshell.util.element.get_pset(drawing, EPSET) or {}
    values = {group: {k: pset.get(k) for k in keys if pset.get(k) is not None} for group, keys in EPSET_KEYS.items()}
    values["phase"] = {"Phase": phase.get_phase(drawing)}
    values["trim"] = {"Shown": bool(drawing_trim.is_shown(drawing))}
    from bonsai.bim.module.surface_pattern import core as patterns

    values["patterns"] = {"Shown": patterns.is_shown(drawing), "Hidden": sorted(patterns.hidden_materials(drawing))}
    from bonsai.bim.module.colour_scheme import core as colour_scheme

    values["colours"] = {"Scheme": colour_scheme.scheme_of(drawing)}
    own = ifcopenshell.util.element.get_pset(drawing, DRAWING_PSET, EXCLUDE_PROP) or ""
    values["exclude"] = {"Part": own}
    return values


def apply(ifc_file, drawing, name: str, data: dict) -> list[str]:
    """Write the template's controlled groups onto the drawing. Returns notes for the user (groups skipped)."""
    from bonsai.bim.module.cad2 import drawing_trim
    from bonsai.bim.module.status import phase

    notes = []
    controls = set(data.get("controls", ()))
    values = data.get("values", {})
    epset_props = {}
    for group, keys in EPSET_KEYS.items():
        if group in controls:
            for k in keys:
                if k in values.get(group, {}):
                    epset_props[k] = values[group][k]
    if epset_props:
        pset = ifcopenshell.util.element.get_pset(drawing, EPSET)
        pset = (
            ifc_file.by_id(pset["id"])
            if pset
            else ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=EPSET)
        )
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=epset_props)
    if "phase" in controls and "Phase" in values.get("phase", {}):
        if phase.get_phase(drawing) != values["phase"]["Phase"]:
            phase.set_phase(ifc_file, drawing, values["phase"]["Phase"])
    if "trim" in controls and "Shown" in values.get("trim", {}):
        if drawing_trim.is_plan(drawing) and bool(drawing_trim.is_shown(drawing)) != bool(values["trim"]["Shown"]):
            drawing_trim.set_shown(drawing, bool(values["trim"]["Shown"]))
    if "patterns" in controls and "Shown" in values.get("patterns", {}):
        from bonsai.bim.module.surface_pattern import core as patterns

        wanted = bool(values["patterns"]["Shown"]), set(values["patterns"].get("Hidden", ()))
        if wanted != (patterns.is_shown(drawing), patterns.hidden_materials(drawing)):
            patterns.set_shown(ifc_file, drawing, *wanted)
    if "colours" in controls and "Scheme" in values.get("colours", {}):
        from bonsai.bim.module.colour_scheme import core as colour_scheme

        wanted = values["colours"]["Scheme"]
        if colour_scheme.scheme_of(drawing) != wanted:
            colour_scheme.save_scheme(ifc_file, drawing, wanted)
    new_own = None
    if "exclude" in controls:
        part = (values.get("exclude", {}).get("Part") or "").strip()
        if not drawing_trim.is_editable(drawing):
            notes.append(f"{drawing.Name}: Exclude is a saved search, the template's part was not added")
        else:
            old_own = ifcopenshell.util.element.get_pset(drawing, DRAWING_PSET, EXCLUDE_PROP) or ""
            parts = split_exclude(drawing_trim.exclude_of(drawing))
            old_parts = split_exclude(old_own)
            parts = [p for p in parts if p not in old_parts]
            appended = []
            for p in split_exclude(part):
                if p not in parts:
                    parts.append(p)
                    appended.append(p)
            pset = ifcopenshell.util.element.get_pset(drawing, EPSET)
            pset = (
                ifc_file.by_id(pset["id"])
                if pset
                else ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=EPSET)
            )
            ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"Exclude": " + ".join(parts) or None})
            # fork review 12-22: only the parts this template added are its own; a part the user already had
            # stays the user's when the template changes or is detached
            new_own = " + ".join(appended) or None
    props = {TEMPLATE_PROP: name}
    if "exclude" in controls:
        props[EXCLUDE_PROP] = new_own
    _set_drawing_props(ifc_file, drawing, props)
    return notes


def detach(ifc_file, drawing) -> None:
    """The drawing stops following its template; its settings stay as they are."""
    _set_drawing_props(ifc_file, drawing, {TEMPLATE_PROP: None, EXCLUDE_PROP: None})


def reapply_all(ifc_file, name: str) -> tuple[int, list[str]]:
    data = templates(ifc_file).get(name)
    if data is None:
        return 0, []
    notes = []
    users = drawings_using(ifc_file, name)
    for drawing in users:
        notes += apply(ifc_file, drawing, name, data)
    return len(users), notes
