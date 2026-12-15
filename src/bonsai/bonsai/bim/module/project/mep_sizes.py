# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Dion Moult <dion@thinkmoult.com>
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

"""Pipe/duct size text for the measure tool (diana-bonsai-fork).

The measured cross-section is whatever surface was clicked: on an insulated pipe that is the
insulation. Martin wants both: the pipe and the insulation, whichever of the two is hit.

Sizes come from the element's own properties, as MEP software exports them:
- MagiCAD own psets ("MagiCAD Pset_Duct" etc.): ConnectionSize_mm, Insulation_thickness_mm.
  The insulation (IfcCovering) repeats its duct's values (checked on V-57, 2026-12-08).
- Swedish BIP pset ("BIP"): Diameter and InsulationThickness on pipes, InsulationThickness on
  insulation (no pipe size there). Diameter can be the nominal size (DN50 on a 60 mm steel pipe).

So: pipe = measured size, or measured minus 2 x insulation when the insulation was hit; the
stored size is added as "nom." only when it differs from the actual one.
"""

from __future__ import annotations

import re
from typing import Optional

import bpy

import bonsai.tool as tool

SIZE_NAMES = ("ConnectionSize_mm", "Diameter", "NominalDiameter", "Size")
INSULATION_NAMES = ("Insulation_thickness_mm", "InsulationThickness")


def _number(value) -> Optional[float]:
    """A single size like '315' or '315.0'; None for '400/315', '800x500', '' etc."""
    if value is None:
        return None
    text = str(value).strip()
    if not re.fullmatch(r"\d+(\.\d+)?", text):
        return None
    return float(text)


def _rect(value) -> Optional[tuple[float, float]]:
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*[xX×]\s*(\d+(?:\.\d+)?)\s*", str(value or ""))
    return (float(match.group(1)), float(match.group(2))) if match else None


def _element_data(obj: bpy.types.Object, face_index: int) -> Optional[tuple[str, dict[str, str]]]:
    """(IFC class, {property name: value}) of the element under the hit, linked or hosted."""
    if tool.Project.Link.is_linked_element(obj):
        guid = tool.Project.Link.get_guid_by_face_index(obj, face_index)
        if guid is None:
            return None
        import sqlite3

        # Resolved from the loaded link, not the absolute path baked into the cache (stale after a move).
        con = tool.Project.Link.open_link_cache_db(obj)
        if con is None:
            return None
        try:
            row = con.execute("SELECT id, ifc_class FROM elements WHERE global_id = ? LIMIT 1", (guid,)).fetchone()
            if row is None:
                return None
            props = {}
            for set_name, name, value in con.execute(
                "SELECT set_name, name, value FROM properties WHERE element_id = ?", (row[0],)
            ):
                if set_name and (set_name.startswith("MagiCAD") or set_name == "BIP" or set_name.startswith("Pset_")):
                    props.setdefault(name, value)
            return row[1], props
        except sqlite3.Error:
            return None
        finally:
            con.close()
    element = tool.Ifc.get_entity(obj)
    if element is None:
        return None
    import ifcopenshell.util.element

    props = {}
    for pset in ifcopenshell.util.element.get_psets(element).values():
        for name, value in pset.items():
            if name != "id":
                props.setdefault(name, value)
    return element.is_a(), props


def _read(props: dict, names) -> Optional[str]:
    for name in names:
        if (value := props.get(name)) not in (None, ""):
            return value
    return None


def round_info(obj: bpy.types.Object, face_index: int, radius: float) -> tuple[Optional[str], float]:
    """(label, outer offset in metres) for a round pipe/duct hit.

    Label e.g. 'd 315 + insul. 30 = 375 mm', None = use the plain label. The offset is how far the
    outer surface (insulation included) lies outside the measured radius: the insulation thickness
    when the bare pipe was hit, 0 when the insulation itself or an uninsulated pipe was hit."""
    try:
        data = _element_data(obj, face_index)
    except Exception:
        return None, 0.0
    if data is None:
        return None, 0.0
    ifc_class, props = data
    measured = radius * 2000
    insulation = _number(_read(props, INSULATION_NAMES)) or 0.0
    stored = _number(_read(props, SIZE_NAMES))
    is_insulation = ifc_class == "IfcCovering"
    if is_insulation and insulation:
        pipe, outer, offset = measured - 2 * insulation, measured, 0.0
    else:
        pipe, outer = measured, measured + 2 * insulation if insulation else None
        offset = insulation / 1000
    nominal = f" (nom. {stored:.0f})" if stored and abs(stored - pipe) >= 1 else ""
    if insulation:
        return f"d {pipe:.0f}{nominal} + insul. {insulation:.0f} = {outer:.0f} mm", offset
    if nominal:
        return f"d: {pipe:.0f} mm{nominal}", offset
    return None, offset


def rect_info(obj: bpy.types.Object, face_index: int, width: float, height: float) -> tuple[Optional[str], float]:
    """(label, outer offset in metres) for a rectangular duct hit, e.g. '800 x 500 + insul. 30 =
    860 x 560 mm'. Offset as in round_info."""
    try:
        data = _element_data(obj, face_index)
    except Exception:
        return None, 0.0
    if data is None:
        return None, 0.0
    ifc_class, props = data
    w, h = width * 1000, height * 1000
    insulation = _number(_read(props, INSULATION_NAMES)) or 0.0
    if not insulation:
        return None, 0.0
    if ifc_class == "IfcCovering":
        dw, dh, ow, oh, offset = w - 2 * insulation, h - 2 * insulation, w, h, 0.0
    else:
        dw, dh, ow, oh, offset = w, h, w + 2 * insulation, h + 2 * insulation, insulation / 1000
    return f"{dw:.0f} x {dh:.0f} + insul. {insulation:.0f} = {ow:.0f} x {oh:.0f} mm", offset
