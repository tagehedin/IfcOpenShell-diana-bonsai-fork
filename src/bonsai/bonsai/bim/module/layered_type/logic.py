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
from __future__ import annotations

import re

import ifcopenshell
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.style
import ifcopenshell.util.element
import ifcopenshell.util.unit

NUMBER = r"\d+(?:[.,]\d+)?"
FIRST = re.compile(rf"^({NUMBER})\s*(?:mm)?\s+(.+)$")
LAST = re.compile(rf"^(.+?)\s+({NUMBER})\s*(?:mm)?$")
# a comma between two digits is a decimal comma: 12,5 Gips. A slash between two belongs to the name: Betong C30/37
SEPARATOR = re.compile(r"\s*(?:[|;\n]|[,/](?!\d)|(?<!\d)[,/])\s*")
# a colour that is told by its blackness, chromaticness and hue: S 4040-Y70R, S 0500-N
TOLD = re.compile(r"\b(\d\d)(\d\d)-(N|[YRBG](?:\d\d[YRBG])?)\b")
ELEMENTARY = {"Y": (1.0, 0.83, 0.0), "R": (0.77, 0.0, 0.2), "B": (0.0, 0.53, 0.74), "G": (0.0, 0.62, 0.42)}

# word in the material's name: colour. The first that fits is used, so colour words stand before materials.
COLOURS = (
    ("kontrast", (0.05, 0.05, 0.055)),
    ("rödbrun", (0.33, 0.12, 0.07)),
    ("silver", (0.55, 0.56, 0.55)),
    ("mörkgrön", (0.05, 0.16, 0.11)),
    ("sandsten", (0.46, 0.41, 0.34)),
    ("kalksten", (0.66, 0.62, 0.54)),
    ("skiffer", (0.30, 0.31, 0.32)),
    ("granit", (0.45, 0.44, 0.44)),
    ("berg", (0.33, 0.32, 0.28)),
    ("höst", (0.42, 0.26, 0.08)),
    ("fors", (0.80, 0.85, 0.86)),
    ("barr", (0.045, 0.115, 0.055)),
    ("lövtäcke", (0.26, 0.22, 0.11)),
    ("mossa", (0.21, 0.27, 0.11)),
    ("vatten", (0.30, 0.42, 0.46)),
    ("aprikos", (0.80, 0.64, 0.46)),
    ("falurö", (0.38, 0.09, 0.06)),
    ("valnöt", (0.25, 0.14, 0.08)),
    ("mörkblå", (0.04, 0.11, 0.26)),
    ("ljusblå", (0.42, 0.56, 0.68)),
    ("turkos", (0.16, 0.45, 0.52)),
    ("grön marmor", (0.07, 0.17, 0.12)),
    ("onyx", (0.70, 0.40, 0.15)),
    ("travertin", (0.80, 0.70, 0.55)),
    ("glasull", (0.82, 0.76, 0.46)),
    ("frostat", (0.88, 0.90, 0.89)),
    ("mjölk", (0.88, 0.90, 0.89)),
    ("rosa", (0.66, 0.38, 0.36)),
    ("ockra", (0.62, 0.42, 0.20)),
    ("umbra", (0.22, 0.14, 0.09)),
    ("svart", (0.05, 0.05, 0.05)),
    ("vit", (0.86, 0.85, 0.82)),
    ("röd", (0.45, 0.13, 0.09)),
    ("grön", (0.20, 0.33, 0.18)),
    ("blå", (0.15, 0.24, 0.42)),
    ("gul", (0.78, 0.62, 0.22)),
    ("brun", (0.27, 0.17, 0.10)),
    ("mörkgrå", (0.18, 0.18, 0.18)),
    ("ljusgrå", (0.68, 0.69, 0.69)),
    ("grå", (0.42, 0.43, 0.43)),
    ("luft", (0.80, 0.85, 0.88)),
    ("isoler", (0.82, 0.76, 0.46)),
    ("mineralull", (0.82, 0.76, 0.46)),
    ("cellplast", (0.88, 0.89, 0.90)),
    ("betong", (0.55, 0.55, 0.53)),
    ("bruk", (0.62, 0.61, 0.58)),
    ("tegel", (0.48, 0.20, 0.13)),
    ("klinker", (0.42, 0.30, 0.24)),
    ("kakel", (0.88, 0.88, 0.86)),
    ("gips", (0.85, 0.85, 0.83)),
    ("puts", (0.80, 0.78, 0.73)),
    ("grus", (0.55, 0.52, 0.47)),
    ("makadam", (0.48, 0.47, 0.45)),
    ("jord", (0.24, 0.17, 0.11)),
    ("gräs", (0.22, 0.36, 0.13)),
    ("sedum", (0.36, 0.42, 0.20)),
    ("duk", (0.10, 0.10, 0.11)),
    ("papp", (0.10, 0.10, 0.11)),
    ("tätskikt", (0.10, 0.10, 0.11)),
    ("stål", (0.50, 0.51, 0.52)),
    ("plåt", (0.45, 0.47, 0.48)),
    ("zink", (0.42, 0.45, 0.48)),
    ("krom", (0.72, 0.73, 0.75)),
    ("rostfri", (0.62, 0.63, 0.64)),
    ("koppar", (0.55, 0.27, 0.17)),
    ("mässing", (0.66, 0.50, 0.22)),
    ("aluminium", (0.62, 0.63, 0.64)),
    ("marmor", (0.84, 0.83, 0.80)),
    ("granit", (0.45, 0.44, 0.43)),
    ("skiffer", (0.20, 0.21, 0.22)),
    ("kalksten", (0.70, 0.66, 0.57)),
    ("sand", (0.72, 0.64, 0.48)),
    ("sten", (0.52, 0.51, 0.48)),
    ("vatten", (0.10, 0.30, 0.32)),
    ("glas", (0.60, 0.74, 0.70)),
    ("ceder", (0.45, 0.24, 0.13)),
    ("ek", (0.60, 0.43, 0.26)),
    ("björk", (0.78, 0.65, 0.46)),
    ("furu", (0.75, 0.56, 0.34)),
    ("gran", (0.75, 0.58, 0.38)),
    ("plywood", (0.68, 0.49, 0.30)),
    ("regel", (0.78, 0.62, 0.40)),
    ("limträ", (0.76, 0.58, 0.36)),
    ("trä", (0.70, 0.52, 0.32)),
    ("panel", (0.70, 0.52, 0.32)),
    ("osb", (0.72, 0.56, 0.34)),
    ("spån", (0.72, 0.58, 0.40)),
)
SHORT = ("ek", "vit", "gul", "blå", "röd", "osb", "duk", "grå")  # as whole words or at a word's start only
KINDS = {
    "EXTERIOR": ("IfcWallType", "SOLIDWALL", True),
    "PARTITION": ("IfcWallType", "PARTITIONING", False),
    "FLOOR": ("IfcSlabType", "FLOOR", False),
    "GROUND": ("IfcSlabType", "BASESLAB", True),
    "ROOF": ("IfcSlabType", "ROOF", True),
    "CEILING": ("IfcCoveringType", "CEILING", False),
}


def as_text(layers) -> str:
    """What parse() reads: 12.5 Gips / 70 Regel"""
    return " / ".join(f"{round(thickness, 3):g} {name}".strip() for thickness, name in layers)


def parse(text: str) -> tuple[list[tuple[float, str]], list[str]]:
    """([(thickness in mm, material)], [what could not be read])"""
    layers, wrong = [], []
    for part in SEPARATOR.split(text.strip()):
        if not part:
            continue
        if match := FIRST.match(part):
            number, name = match.groups()
        elif match := LAST.match(part):
            name, number = match.groups()
        else:
            wrong.append(part)
            continue
        thickness = float(number.replace(",", "."))
        if thickness > 0:
            layers.append((thickness, " ".join(name.split())))
        else:
            wrong.append(part)
    return layers, wrong


def find_material(ifc_file: ifcopenshell.file, name: str) -> ifcopenshell.entity_instance | None:
    """An existing material of that name; capitals don't matter, so 'plywood' does not become a second one."""
    materials = ifc_file.by_type("IfcMaterial")
    return next((m for m in materials if m.Name == name), None) or next(
        (m for m in materials if (m.Name or "").casefold() == name.casefold()), None
    )


SEE_THROUGH = {"vatten": 0.35, "frostat": 0.35, "mjölk": 0.35, "glasull": 0.0, "glasfiber": 0.0, "glas": 0.7}


def transparency(name: str) -> float:
    return next((much for word, much in SEE_THROUGH.items() if word in name.casefold()), 0.0)


def told_colour(name: str) -> tuple[float, float, float] | None:
    """Near enough to tell colours apart on a facade: so much white, so much black and the rest the pure colour."""
    if (told := TOLD.search(name)) is None:
        return None
    black, strong, hue = int(told[1]) / 100, int(told[2]) / 100, told[3]
    if black + strong > 1:
        return None
    pure = (0.0, 0.0, 0.0)
    if hue != "N":
        share = int(hue[1:3]) / 100 if len(hue) == 4 else 0
        pure = [a * (1 - share) + b * share for a, b in zip(ELEMENTARY[hue[0]], ELEMENTARY[hue[-1]])]
    seen = [1 - black - strong + strong * c for c in pure]
    return tuple(round(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4, 4) for c in seen)  # linear


def colour(name: str) -> tuple[float, float, float]:
    if told := told_colour(name):
        return told
    lowered = name.casefold()
    for word, rgb in COLOURS:
        if re.search(rf"\b{word}", lowered) if word in SHORT else word in lowered:
            return rgb
    return (0.65, 0.65, 0.63)


def get_material(ifc_file: ifcopenshell.file, name: str) -> ifcopenshell.entity_instance:
    material = find_material(ifc_file, name)
    if material is None:
        material = ifcopenshell.api.material.add_material(ifc_file, name=name)
        red, green, blue = colour(name)
        rgb = {"Name": None, "Red": red, "Green": green, "Blue": blue}
        style = ifcopenshell.api.style.add_style(ifc_file, name=name)
        ifcopenshell.api.style.add_surface_style(
            ifc_file,
            style=style,
            ifc_class="IfcSurfaceStyleRendering",
            attributes={"SurfaceColour": rgb, "DiffuseColour": dict(rgb), "ReflectanceMethod": "NOTDEFINED"}
            | ({"Transparency": much} if (much := transparency(name)) else {}),
        )
    return material


def make_type(
    ifc_file: ifcopenshell.file, kind: str, name: str, layers: list[tuple[float, str]]
) -> ifcopenshell.entity_instance:
    ifc_class, predefined_type, is_external = KINDS[kind]
    if ifc_file.schema == "IFC2X3" and ifc_class == "IfcWallType":
        predefined_type = "STANDARD"
    element_type = ifcopenshell.api.root.create_entity(
        ifc_file, ifc_class=ifc_class, predefined_type=predefined_type, name=name
    )
    ifcopenshell.api.material.assign_material(ifc_file, products=[element_type], type="IfcMaterialLayerSet")
    layer_set = ifcopenshell.util.element.get_material(element_type)
    layer_set.LayerSetName = name
    mm = 0.001 / ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    for thickness, material_name in layers:
        material = get_material(ifc_file, material_name)
        layer = ifcopenshell.api.material.add_layer(ifc_file, layer_set=layer_set, material=material)
        attributes = {"LayerThickness": round(thickness * mm, 9)}
        if material_name.casefold().startswith("luft"):
            attributes["IsVentilated"] = True
        ifcopenshell.api.material.edit_layer(ifc_file, layer=layer, attributes=attributes)
    if ifc_class == "IfcCoveringType":  # a covering can stand or lie, so it has to be said
        pset = ifcopenshell.api.pset.add_pset(ifc_file, product=element_type, name="EPset_Parametric")
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"LayerSetDirection": "AXIS3"})
    pset_name = {"IfcWallType": "Pset_WallCommon", "IfcSlabType": "Pset_SlabCommon"}.get(
        ifc_class, "Pset_CoveringCommon"
    )
    pset = ifcopenshell.api.pset.add_pset(ifc_file, product=element_type, name=pset_name)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"IsExternal": is_external})
    return element_type
