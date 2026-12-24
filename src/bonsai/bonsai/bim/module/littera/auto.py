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
"""Type marks by themselves: a door or window type gets its mark the first time it is placed (fork, 2026-12-23).

Martin: "om man skapar en utvändig ståldörr så blir littera YDS10-1 (om det är 10M och ingen tidigare typ finns, om -1
och -2 är upptagna så blir det YDS10-3)". Outside: the type says so, or most of its doors are in exterior walls. Steel, wood
or aluminium: the type's name, else its leaf, else its frame. A type that has a valid mark keeps it. The mark belongs
to the type: equal doors share it. Switched off with "Give Type Marks Automatically" in Type Tools."""

from __future__ import annotations

import re

import ifcopenshell.util.element as ue

from bonsai.bim.module.littera import logic

KINDS = (
    ("S", re.compile(r"stål|steel|plåt")),
    ("A", re.compile(r"alum|\balu\b")),
    ("T", re.compile(r"trä(?!ff)|wood|timber|\bek\b|\boak\b|björk|\bfuru?\b|\bask\b|\bbok\b|\bgran\b|\blärk\b")),
)
LEAF = ("framing", "panel", "blad")
_SIZE = re.compile(r"\b(\d{1,2})\s?[x×]\s?\d{1,2}\b|\b(\d{1,2})M\b")
_SIZE_WORD = re.compile(r"^[A-ZÅÄÖ]{0,6}\d{1,2}[x×]\d{1,2}\s+")


def _kind(text: str) -> str:
    found = [letter for letter, words in KINDS if words.search(text.lower())]
    return found[0] if len(found) == 1 else ""


def kind_of_name(name: str) -> str:
    """S, A or T when the name says one of them, else ''."""
    return _kind(name)


def material_letter(element_type) -> str:
    """S, A, T, or '' when nothing says what the door is made of."""
    if letter := _kind(element_type.Name or ""):
        return letter
    material = ue.get_material(element_type)
    if material is None:
        return ""
    parts = getattr(material, "MaterialConstituents", None)
    if not parts:
        return _kind(" ".join(m.Name or "" for m in ue.get_materials(element_type)))
    parts = [((p.Name or "").lower(), p.Material.Name or "") for p in parts if p.Material]
    leaf = " ".join(m for name, m in parts if any(w in name for w in LEAF))
    return _kind(leaf) or _kind(" ".join(m for name, m in parts if "gla" not in name))


def _in_exterior_walls(element_type, wall) -> bool:
    """Most of the type's doors decide, not only the one placed last."""
    from bonsai.bim.module.window_trim.logic import is_exterior_wall

    hosts = [
        rel.RelatingOpeningElement.VoidsElements[0].RelatingBuildingElement
        for occurrence in ue.get_types(element_type)
        for rel in getattr(occurrence, "FillsVoids", None) or ()
        if rel.RelatingOpeningElement.VoidsElements
    ]
    said = [is_exterior_wall(w) for w in hosts or [wall] if w is not None and w.is_a("IfcWall")]
    return 2 * sum(said) > len(said)


def code_for(element_type, wall=None) -> str:
    code = logic.default_code(element_type)
    if code not in ("D", "YD"):  # the name already says a kind, or it is a window
        return code
    said = ue.get_pset(element_type, "Pset_DoorCommon", "IsExternal")
    outside = code == "YD" or (said is None and _in_exterior_walls(element_type, wall))
    return ("YD" if outside else "D") + material_letter(element_type)


def number_for(ifc_file, element_type, code: str, width: float = 0.0) -> str:
    """width: of the placed object in mm, for types where the file doesn't say"""
    if number := logic.propose_number(ifc_file, element_type, code):
        return number
    if size := _SIZE.search(element_type.Name or ""):
        return str(int(size.group(1) or size.group(2)))
    return str(max(1, round(width / 100.0))) if width else ""


def _give(ifc_file, element_type, code: str, number: str) -> str:
    littera = logic.compose(code, number, logic.next_variant(ifc_file, element_type, code, number))
    if not number or logic.problem(ifc_file, element_type, littera):
        return ""
    description = _SIZE_WORD.sub("", logic.description_of(element_type, code)).strip()
    logic.apply(ifc_file, element_type, littera, description)
    return littera


def has_other_mark(element_type) -> bool:
    """A mark of another kind (D-101, ID-03): someone chose it, so it is never replaced. A bare number is Revit's id."""
    tag = (element_type.Tag or "").strip()
    return bool(tag) and not tag.isdigit() and not logic.has_valid_littera(element_type)


def ensure(ifc_file, element_type, wall=None, width: float = 0.0) -> str:
    """Give the type a mark when it has none. Returns the new mark, or ''."""
    if not logic.applies_to(element_type) or logic.has_valid_littera(element_type):
        return ""
    twins = logic.twins(ifc_file, element_type)  # hung the other way: one mark
    if any(has_other_mark(t) for t in (element_type, *twins)):
        return ""
    for twin in twins:
        if logic.has_valid_littera(twin):
            littera = logic.littera_of(twin)
            description = _SIZE_WORD.sub("", logic.description_of(element_type, "")).strip()
            logic.apply(ifc_file, element_type, littera, description)
            return littera
    code = code_for(element_type, wall)
    mark = _give(ifc_file, element_type, code, number_for(ifc_file, element_type, code, width))
    for twin in twins if mark else ():
        logic.apply(ifc_file, twin, mark, _SIZE_WORD.sub("", logic.description_of(twin, code)).strip())
    return mark


def next_name(ifc_file, element_type) -> str:
    """The name for a copy of a marked type, '' when the type has no mark."""
    if not logic.applies_to(element_type) or not logic.has_valid_littera(element_type):
        return ""
    m = logic._LITTERA.match(logic.littera_of(element_type))
    code, number = m.group(1), m.group(2) + m.group(3)
    if not m.group(4):  # DT08: the first one counts as -1
        n = max(2, logic.next_variant(ifc_file, element_type, code, number))
    else:
        used = {logic.littera_of(t) for t in ifc_file.by_type("IfcTypeProduct")}
        n = 1
        while any(u == f"{code}{number}-{n}" or u.startswith(f"{code}{number}-{n}-") for u in used):
            n += 1
    return f"{code}{number}-{n} {logic.description_of(element_type, code)}".strip()


def follow_name(ifc_file, element_type) -> None:
    """A copied type keeps its source's Tag: the Tag follows the mark in the new name, and goes when there is none."""
    if not logic.applies_to(element_type) or not logic._LITTERA.match(element_type.Tag or ""):
        return
    word = logic.first_word(element_type.Name)
    if element_type.Tag != word:
        element_type.Tag = word if logic._LITTERA.match(word) else None


def module(ifc_file, element_type) -> int:
    width = logic.width_mm(ifc_file, element_type)
    return max(1, round(width / 100.0)) if width else 0


def follow_width(ifc_file, element_type, before: int) -> str:
    """After a change of width: a mark that said the old module (before) gets the new one. Returns the new mark."""
    if not logic.applies_to(element_type) or not logic.has_valid_littera(element_type):
        return ""
    m = logic._LITTERA.match(logic.littera_of(element_type))
    now = module(ifc_file, element_type)
    if m.group(1) in logic.RUNNING_NUMBER or not m.group(4) or int(m.group(2)) != before or now in (0, before):
        return ""
    return _give(ifc_file, element_type, m.group(1), str(now))


# --- Blender ---------------------------------------------------------------------------------------------------


given: list[str] = []  # marks the draw tool has not told about yet


_foreign: tuple[int, bool] = (0, False)  # (the open file, made in another program)


def is_on(context) -> bool:
    """Never in a model that another program made: its marks are its author's."""
    global _foreign
    import bonsai.tool as tool
    from bonsai.bim.file_token import file_token
    from bonsai.bim.module.project.bip_pset import is_foreign_model

    props = getattr(context.scene, "BIMTypeToolsProperties", None)
    if props is not None and not props.auto_mark:
        return False
    token = file_token(tool.Ifc.get())
    if _foreign[0] != token:
        _foreign = (token, bool(is_foreign_model(tool.Ifc.get())))
    return not _foreign[1]


def _show(element_type, old_name: str) -> None:
    """The new name on the Blender objects of the type and of its occurrences that were named after it."""
    import bonsai.tool as tool

    if obj := tool.Ifc.get_object(element_type):
        tool.Root.set_object_name(obj, element_type)
    if tool.Blender.get_addon_preferences().occurrence_name_style == "TYPE":
        for occurrence in ue.get_types(element_type):
            if re.sub(r"\.\d{3}$", "", occurrence.Name or "") != old_name:
                continue
            occurrence.Name = element_type.Name
            if obj := tool.Ifc.get_object(occurrence):
                tool.Root.set_object_name(obj, occurrence)


def placed(operator, context, element_type, obj, wall) -> None:
    import bonsai.tool as tool

    if not is_on(context):
        return
    names = {t: t.Name or "Unnamed" for t in [element_type, *logic.twins(tool.Ifc.get(), element_type)]}
    if mark := ensure(tool.Ifc.get(), element_type, wall, obj.dimensions.x * 1000.0):
        for renamed, name in names.items():
            _show(renamed, name)
        operator.report({"INFO"}, f"Type mark {mark} given")
        given.append(mark)


def tell(operator) -> None:
    """Blender doesn't show what an operator reports when another one runs it: the draw tool says it again."""
    if given:
        operator.report({"INFO"}, f"Type mark {given[-1]} given")
    given.clear()


def widths_before(context) -> dict:
    """{type: module} of the selected doors"""
    import bonsai.tool as tool

    if not is_on(context):
        return {}
    elements = [tool.Ifc.get_entity(o) for o in tool.Blender.get_selected_objects()]
    types = {t for e in elements if e and (t := e if e.is_a("IfcTypeProduct") else ue.get_type(e))}
    return {t: module(tool.Ifc.get(), t) for t in types}


def widths_after(operator, before: dict) -> None:
    import bonsai.tool as tool

    for element_type, was in before.items():
        old, name = logic.littera_of(element_type), element_type.Name
        if mark := follow_width(tool.Ifc.get(), element_type, was):
            _show(element_type, name)
            operator.report({"INFO"}, f"Type mark {old} is now {mark}: the width changed")
