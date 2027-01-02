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
"""Fields an office has put in its own title blocks, besides those the stamp always has.

{{Field}} is a text. {{#Field_value}} ... {{/Field_value}} is a part of the title block that is shown when the field has
that value, for instance one scale bar out of three (Skalstock_50, Skalstock_100), or the storeys of a key section
(Nyckel_p09, Nyckel_p10). The program knows two of them from the drawing: the scale bar from the scale, and the key
section from the storeys. {{Utskriftstid}} is the time the sheet was made, and is filled in only in the file."""

from __future__ import annotations

import datetime
import os
import re

import ifcopenshell

import bonsai.tool as tool

TAG = re.compile(r"\{\{\{?\s*([#^/&]?)\s*([^{}\s]+)\s*\}?\}\}")
PRINTED = "Utskriftstid"
FROM = {"Skalstock": "Skala", "Nyckel": "Vaningsplan", "Nyckelsektion": "Vaningsplan"}  # unless something is typed
LISTED = {"HanvisningNummer", "HanvisningNamn", "HanvisningY"}  # of each sheet in the list of references
ALWAYS = {"Filnamn", "Format", "Identification", "Name", "Description", "Revision", PRINTED, *LISTED}
_read: dict[str, tuple] = {}


def file_of(sheet: ifcopenshell.entity_instance) -> str:
    """The title block file of a sheet, or empty."""
    for reference in tool.Drawing.get_document_references(sheet):
        if tool.Drawing.get_reference_description(reference) == "TITLEBLOCK" and reference.Location:
            return tool.Ifc.resolve_uri(reference.Location)
    return ""


def tags(path: str) -> tuple[list[str], dict[str, list[str]]]:
    """(names of the texts, {field: its values}) in a title block file."""
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return [], {}
    if (known := _read.get(path)) and known[0] == stamp:
        return known[1:]
    with open(path, encoding="utf-8", errors="replace") as file:
        found = TAG.findall(file.read())
    texts, choices = [], {}
    for kind, name in found:
        if kind in ("#", "^"):
            field, line, value = name.rpartition("_")
            if line and value not in choices.setdefault(field, []):
                choices[field].append(value)
        elif kind != "/" and name not in texts:
            texts.append(name)
    _read[path] = (stamp, texts, choices)
    return texts, choices


def _one(text: str) -> str:
    """What is compared: 1:50 and 50 are the same, and so are 9, 09 and p09."""
    numbers = re.findall(r"\d+", text)
    return str(int(numbers[-1])) if numbers else text.strip().casefold()


def chosen(text: str) -> set[str]:
    """09, 11-13 -> 9, 11, 12, 13; 1:50 (A0), 1:100 -> 50, 100"""
    if scales := re.findall(r"1\s*:\s*(\d+)", text):
        return {str(int(n)) for n in scales}
    out = set()
    for part in re.split(r"[,;/]+|\s+(?=\S*\d)", text):
        ends = [_one(end) for end in re.split(r"\s*[-–]\s*", part.strip()) if end.strip()]
        if len(ends) == 2 and all(end.isdigit() for end in ends) and 0 < int(ends[1]) - int(ends[0]) < 100:
            out.update(str(n) for n in range(int(ends[0]), int(ends[1]) + 1))
        else:
            out.update(ends)
    return out


def shown(path: str, data: dict) -> dict[str, str]:
    """{Field_value: "x"} for the parts of the title block that are to be seen."""
    out = {}
    for field, values in tags(path)[1].items():
        wanted = chosen(str(data.get(field) or data.get(FROM.get(field, "")) or ""))
        out.update({f"{field}_{value}": "x" for value in values if _one(value) in wanted})
    return out


def of_sheet(sheet, usual: set[str], data: dict) -> list[tuple[str, str, str]]:
    """(name, what it is when nothing is typed, its values) of the fields to ask for on this sheet."""
    texts, choices = tags(file_of(sheet))
    attributes = set(sheet.get_info(recursive=False))
    out = []
    for name in texts:
        if name not in usual | ALWAYS | attributes | set(choices) and not re.fullmatch(r"Rev\d+\w*", name):
            out.append((name, str(data.get(name) or ""), ""))
    for name, values in choices.items():
        out.append((name, str(data.get(FROM.get(name, "")) or ""), ", ".join(values)))
    return out


def printed(data: dict) -> dict:
    return {**data, PRINTED: datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
