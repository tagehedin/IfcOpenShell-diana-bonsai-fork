# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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
"""SB11 layer names (BSAB 96, "Bsab 96 (SB 11)" as in A-Sidan's AutoCAD Architecture standard).

Martin 2026-12-10: DXF layers follow SB11. A layer name is Part (2) + Element (6) + Presentation (2) +
Status (1), e.g. "A-27C---E-N" = Arkitekt, Stomytterväggar, Beskrivande grafik, Nytt.

- Part: who is responsible. Own model: Scene.BIMCad2Properties.sb11_part (default "A-"); a link: its
  per-link SB11 Part, guessed from its file name ("K-20-V-0001.ifc" -> "K-").
- Element: BSAB 96 byggdel from the IFC class (ELEMENT_CODES). A guess per class; walls use their
  Pset_WallCommon IsExternal / LoadBearing like the layer list does.
- Presentation: "E-" (Beskrivande grafik), as every model layer of the office standard - also the
  projection lines of doors, windows, furniture, stairs, MEP etc. (their plan symbols). Only the
  projection lines of the building body (walls, slabs, roofs, columns, beams, ...: edges below or
  beyond the cut) go to "EJ" (Bortom, synlig), so they keep their own thin colour instead of the cut
  colour. Judgment call (Claude 2026-12-10), Martin may change it.
- Status: from the element's Pset_*Common.Status (NEW -> N, EXISTING -> E, DEMOLISH -> R,
  TEMPORARY -> T); none -> N.

OFFICE_LAYERS: the 136 SB11 layers of A-Sidan's sb11.dws (BIM/DXFLayers, read with LibreDWG
2026-12-10) with their ACI colour and linetype. A layer found there gets the office colour; any
other layer keeps the colour of its IFC layer in the Layer Properties list.
The value lists of the standard are in BIM/DXFLayers/sb11_*_from_screenshot.txt.
"""

from __future__ import annotations

import os
import re

PARTS = {
    "A-": "Arkitekt",
    "B-": "Berg-projektör",
    "D-": "Data-projektör",
    "E-": "El-projektör",
    "F-": "Förvaltare",
    "G-": "Geotekniker",
    "H-": "Hiss-projektör",
    "I-": "Inredningsarkitekt",
    "K-": "Byggnadskonstruktör",
    "L-": "Landskapsarkitekt",
    "M-": "Mark-projektör",
    "P-": "Projekt- och Entreprenadgemensamt",
    "R-": "VA-projektör",
    "S-": "Styr & övervakningsprojektör",
    "T-": "Trafik- och vägprojektör",
    "V-": "VVS-projektör",
    "W-": "VS-projektör",
}

NO_CODE = "------"

# Layer stem (IFC class, walls split by Pset_WallCommon) -> BSAB 96 element code. Exact names first.
ELEMENT_CODES: dict[str, str] = {
    "IfcWallExternalLoadBearing": "27C---",  # Stomytterväggar
    "IfcWallExternal": "42E---",  # Ytterväggskompletteringar (the office's non-load-bearing outer wall layer)
    "IfcWallLoadBearing": "27B---",  # Stominnerväggar
    "IfcWall": "43CB--",  # Innerväggar
    "IfcWallStandardCase": "43CB--",
    "IfcWallElementedCase": "43CB--",
    "IfcCurtainWall": "42D--F",  # Partier i yttervägg
    "IfcSlab": "27F---",  # Stombjälklag
    "IfcRoof": "27G---",  # Yttertak- och ytterbjälklagsstommar
    "IfcColumn": "27D---",  # Pelarstommar
    "IfcBeam": "27E---",  # Balkstommar
    "IfcMember": "27Z---",  # Övriga bärverk
    "IfcPlate": "27Z---",
    "IfcFooting": "15ST--",  # Fundament
    "IfcPile": "15B---",  # Pålverk
    "IfcStair": "45CA--",  # Invändiga trappor
    "IfcStairFlight": "45CA--",
    "IfcRamp": "45C---",
    "IfcRampFlight": "45C---",
    "IfcRailing": "45BY--",  # Diverse huskompletteringar, räcken
    "IfcWindow": "42D--B",  # Fönster och fönsterdörrar i yttervägg
    "IfcDoor": "43CC-C",  # Dörrar i innerväggar
    "IfcCovering": "43E---",  # Innertak
    "IfcFurniture": "46B--C",  # Lös inredning
    "IfcClearanceZone": "46B--C",  # betjäningsarea of furniture/fittings; presentation E2 (see CLEARANCE_STEM)
    "IfcFurnishingElement": "46B--C",
    "IfcSystemFurnitureElement": "46B--B",  # Fast inredning
    "IfcFurnitureBuiltIn": "46B--B",  # IfcFurniture with Pset_FurnitureTypeCommon.IsBuiltIn (drawing_view)
    "IfcSanitaryTerminal": "46C---",  # Utrustning
    "IfcTransportElement": "71----",  # Hissystem
    "IfcSpaceHeater": "56----",  # Värmesystem
    "IfcFireSuppressionTerminal": "54----",  # Brandsläckningssystem
    "IfcCommunicationsAppliance": "64----",  # Tele- och datasystem
    "IfcAudioVisualAppliance": "64----",
}

# MEP and other families by class-name prefix (IFC4 and IFC2X3 names), checked in this order.
ELEMENT_PREFIXES: tuple[tuple[str, str], ...] = (
    ("IfcDuct", "57----"),  # Luftbehandlingssystem
    ("IfcAirTerminal", "57----"),
    ("IfcAirToAirHeatRecovery", "57----"),
    ("IfcDamper", "57----"),
    ("IfcFan", "57----"),
    ("IfcCable", "63----"),  # Elkraftsystem
    ("IfcLightFixture", "63----"),
    ("IfcLamp", "63----"),
    ("IfcOutlet", "63----"),
    ("IfcSwitchingDevice", "63----"),
    ("IfcElectric", "63----"),
    ("IfcProtectiveDevice", "63----"),
    ("IfcJunctionBox", "63----"),
    ("IfcPipe", "5-----"),  # VA, VVS, Kyl- och Processsystem
    ("IfcValve", "5-----"),
    ("IfcPump", "5-----"),
    ("IfcTank", "5-----"),
    ("IfcFlow", "5-----"),
    ("IfcDistribution", "5-----"),
    ("IfcEnergyConversionDevice", "5-----"),
    ("IfcBoiler", "56----"),
    ("IfcSensor", "8-----"),  # Styr & övervakningssystem
    ("IfcController", "8-----"),
    ("IfcActuator", "8-----"),
    ("IfcAlarm", "8-----"),
)

ABOVE = "EL"  # diana-bonsai-fork 2026-12-11: above the cut plane (Martin's Revit DXF)
# Martin 2026-12-11: cut lines get "EI" (Snitt, skuren, as his Revit DXF) so cut and projection are separate layers
# in CAD; the status character (N/E/R/T) stays instead of Revit's "_". The office file has no EI layers: they
# take the colour and linetype of the element's E- layer (office_style).
CUT = "EI"
PRESENTATION = {"cut": CUT, "projection": "E-", "above": ABOVE}
# diana-bonsai-fork 2026-12-11: betjäningsareor / friytor (SS 91 42 21) are proxies with this ObjectType. They get
# a layer stem of their own and SB11 presentation E2 "Normerade friutrymmen", drawn dashed, so the whole layer can
# be switched off in a drawing or in CAD.
CLEARANCE_STEM = "IfcClearanceZone"
CLEARANCE_OBJECT_TYPES = frozenset({"betjäningsarea", "friyta"})
CLEARANCE_PRESENTATION = "E2"
BEYOND = "EJ"
BUILT_IN_FURNITURE_STEM = "IfcFurnitureBuiltIn"
# Martin 2026-12-11 (as the A-40 PDF prints it): loose furniture (beds, tables, chairs, sofas) grey, built-in
# furniture and sanitary black. The office file has ACI 1 (black) for 46B--C; its plan lines print grey ACI 8.
LOOSE_FURNITURE_CODE = "46B--C"
LOOSE_FURNITURE_ACI = 8
# Martin 2026-12-11: windows - cut red (the office layer's ACI 1), projection grey ACI 9. A DXF layer has one
# colour, so a window's projection lines get a layer of their own: the window's layer with presentation EJ.
WINDOW_CODES = frozenset({"42D--B", "43CC-B"})
WINDOW_PROJECTION_ACI = 9
# Martin 2026-12-11: projection lines ("EJ", Bortom synlig) that the office file has no layer for were drawn in the
# IFC layer's colour (white on screen) - they are cyan instead.
BEYOND_ACI = 4
# Element codes whose projection lines are "beyond" lines (EJ), not symbols.
BEYOND_CODES = frozenset(
    {
        "27C---",
        "42E---",
        "27B---",
        "43CB--",
        "27F---",
        "27G---",
        "27D---",
        "27E---",
        "27Z---",
        "15ST--",
        "15B---",
        "43E---",
        NO_CODE,
    }
)

STATUS_CODES = {"NEW": "N", "EXISTING": "E", "DEMOLISH": "R", "TEMPORARY": "T"}
DEFAULT_STATUS = "N"

# From sb11.dws: layer -> (ACI, linetype ("" = continuous; DASHED_2 -> DASHED, DASHDOT2/4 -> CENTER)).
OFFICE_LAYERS: dict[str, tuple[int, str]] = {
    "A-------AA-": (1, ""),
    "A-------C4N": (7, ""),
    "A-------D-N": (1, ""),
    "A-------D3N": (7, ""),
    "A-------E-N": (2, ""),
    "A-------EDN": (3, ""),
    "A-------EEN": (1, ""),
    "A-------EXN": (1, ""),
    "A-------EYN": (3, ""),
    "A-------F-N": (7, ""),
    "A-------H2N": (1, ""),
    "A-------I-N": (1, ""),
    "A-------J1N": (3, ""),
    "A-------J2N": (3, ""),
    "A-------K-N": (1, ""),
    "A-------N-N": (1, ""),
    "A-------O-N": (7, ""),
    "A-------O4N": (1, ""),
    "A-------V3N": (1, ""),
    "A-------W1N": (3, ""),
    "A-------Y2N": (3, ""),
    "A-------Y3N": (3, "CENTER"),
    "A--VE---E-N": (3, ""),
    "A--VG---E-N": (1, ""),
    "A-13G---EDN": (1, ""),
    "A-13G---H-N": (4, ""),
    "A-13GS--EDN": (4, ""),
    "A-27----E-N": (7, ""),
    "A-27B---E-E": (3, ""),
    "A-27B---E-N": (3, ""),
    "A-27B---E-R": (1, "DASHED"),
    "A-27C---E-E": (7, ""),
    "A-27C---E-N": (7, ""),
    "A-27C---E-R": (1, "DASHED"),
    "A-27D---E-E": (3, ""),
    "A-27D---E-N": (3, ""),
    "A-27D---E-R": (1, "DASHED"),
    "A-27D---T2N": (3, ""),
    "A-27E---E-E": (1, "CENTER"),
    "A-27E---E-N": (1, "CENTER"),
    "A-27E---E-R": (1, "DASHED"),
    "A-27E---T2N": (3, ""),
    "A-27F---E-E": (3, ""),
    "A-27F---E-N": (3, ""),
    "A-27F---E-R": (1, "DASHED"),
    "A-27G---E-E": (1, ""),
    "A-27G---E-N": (1, ""),
    "A-27G---E-R": (1, "DASHED"),
    "A-27HF--E-N": (1, ""),
    "A-27Z---E-E": (1, "CENTER"),
    "A-27Z---E-N": (1, "CENTER"),
    "A-27Z---E-R": (1, "DASHED"),
    "A-42D---E-N": (1, ""),
    "A-42D--BE-E": (1, ""),
    "A-42D--BE-N": (1, ""),
    "A-42D--BE-R": (1, "DASHED"),
    "A-42D--BT2N": (1, ""),
    "A-42D--CE-E": (1, ""),
    "A-42D--CE-N": (1, ""),
    "A-42D--CE-R": (1, "DASHED"),
    "A-42D--CT2N": (1, ""),
    "A-42D--FE-E": (1, ""),
    "A-42D--FE-N": (1, ""),
    "A-42D--FE-R": (1, "DASHED"),
    "A-42D--M--N": (1, ""),
    "A-42E---E-E": (3, ""),
    "A-42E---E-N": (3, ""),
    "A-42E---E-R": (1, "DASHED"),
    "A-43CB--E-E": (1, ""),
    "A-43CB--E-N": (1, ""),
    "A-43CB--E-R": (1, "DASHED"),
    "A-43CC-BE-E": (1, ""),
    "A-43CC-BE-N": (1, ""),
    "A-43CC-BE-R": (1, "DASHED"),
    "A-43CC-CE-E": (1, ""),
    "A-43CC-CE-N": (1, ""),
    "A-43CC-CE-R": (1, "DASHED"),
    "A-43E---EEN": (1, ""),
    "A-43E---T2N": (1, ""),
    "A-43E---Y3N": (1, "CENTER"),
    "A-44----T2N": (3, ""),
    "A-45BY--E-E": (1, ""),
    "A-45BY--E-N": (1, ""),
    "A-45BY--E-R": (1, "DASHED"),
    "A-45CA--E-E": (1, ""),
    "A-45CA--E-N": (1, ""),
    "A-45CA--E-R": (1, "DASHED"),
    "A-46B--BE-E": (1, ""),
    "A-46B--BE-N": (1, ""),
    "A-46B--BE-R": (1, "DASHED"),
    "A-46B--BT2N": (1, ""),
    "A-46B--CE-E": (1, ""),
    "A-46B--CE-N": (1, ""),
    "A-46B--CE-R": (1, "DASHED"),
    "A-46B--CT2N": (3, ""),
    "A-46C-----N": (4, ""),
    "A-46C---E-E": (1, ""),
    "A-46C---E-N": (1, ""),
    "A-46C---E-R": (1, "DASHED"),
    "A-46C---T2N": (3, ""),
    "A-46Z---E0N": (7, ""),
    "A-5-----E-E": (1, ""),
    "A-5-----E-N": (1, ""),
    "A-5-----E-R": (1, "DASHED"),
    "A-5-----T2N": (3, ""),
    "A-6-----E-N": (1, ""),
    "A-6-----EBN": (4, ""),
    "A-6-----T2N": (1, ""),
    "A-63----E-N": (4, ""),
    "A-64----E-N": (4, ""),
    "A-71----E-E": (1, ""),
    "A-71----E-N": (1, ""),
    "A-71----E-R": (1, "DASHED"),
    "A-8-----E-N": (4, ""),
    "A-A-BRA-E-N": (30, ""),
    "A-A-BRA-T2N": (3, ""),
    "A-A-BTA-E-N": (174, ""),
    "A-A-BTA-T2N": (5, ""),
    "A-A-LOA-T2N": (3, ""),
    "A-A-NTA-E-N": (5, ""),
    "A-A-NTA-T2N": (3, ""),
    "A-B-A---E-N": (7, ""),
    "A-B-B---E-N": (7, ""),
    "A-B-U---E-N": (112, ""),
    "A-L-16--E-N": (4, ""),
    "A-L-17--E-N": (4, ""),
    "A-L-1760E-N": (1, ""),
    "A-M-5125E-N": (4, ""),
    "A-S-A---E-N": (1, ""),
    "A-U-----E-N": (3, ""),
    "A-U-----EEN": (1, ""),
    "A-U-----T2N": (3, ""),
    "A-V27---T2N": (3, ""),
    "A-XBC---E-N": (1, ""),
    "A-XBF---T2N": (3, ""),
    "P-------F-N": (7, ""),
}


def element_code(stem: str) -> str:
    code = ELEMENT_CODES.get(stem)
    if code:
        return code
    for prefix, code in ELEMENT_PREFIXES:
        if stem.startswith(prefix):
            return code
    return NO_CODE


def status_code(value) -> str:
    """IFC Pset_*Common.Status value ("NEW", "EXISTING", ...; may be a list) -> SB11 status letter."""
    # diana-bonsai-fork 2026-12-15: also the text of a list ("['DEMOLISH']"), as the link cache stores an
    # enumerated value - read before as "N", so a linked model's demolished elements were never on R layers.
    from bonsai.bim.module.status.status import parse_value

    return STATUS_CODES.get(parse_value(value) or "", DEFAULT_STATUS)


def guess_part(filepath: str) -> str:
    """SB11 Part of a link from its file name: the first one-letter field that is a Part.
    "K-20-V-0001.ifc" -> "K-", "B311-15L-A-46-V-001_HG.ifc" -> "A-", none -> "A-"."""
    stem = os.path.splitext(os.path.basename(filepath))[0]
    for field in re.split(r"[-_. ]", stem):
        if len(field) == 1 and f"{field.upper()}-" in PARTS:
            return f"{field.upper()}-"
    return "A-"


# Doors and windows by their Pset_DoorCommon / Pset_WindowCommon IsExternal ("X" exterior, "I" interior,
# "-" not given: the ELEMENT_CODES default, interior doors and exterior windows).
EXTERIOR_CODES = {"IfcDoor": ("42D--C", "43CC-C"), "IfcWindow": ("42D--B", "43CC-B")}


def layer_name(stem: str, kind: str, part: str, status: str, exterior: str = "-") -> str:
    """kind: "cut", "projection" or "above" (above the cut plane)."""
    code = element_code(stem)
    if stem in EXTERIOR_CODES and exterior in ("X", "I"):
        code = EXTERIOR_CODES[stem][0 if exterior == "X" else 1]
    presentation = (
        BEYOND if kind == "projection" and (code in BEYOND_CODES or code in WINDOW_CODES) else PRESENTATION[kind]
    )
    if stem == CLEARANCE_STEM:
        presentation = CLEARANCE_PRESENTATION
    return f"{part}{code}{presentation}{status}"


def office_style(name: str) -> tuple[int, str] | None:
    """(ACI, linetype) of an office layer, None if the office standard has no such layer. The office
    file only has the architect's layers ("A-..."): another party's layer (a K- or V- link) takes the
    colour of the same element/presentation/status on the A- layer, so a column prints the same
    whoever drew it (a link's own print colour still overrides it)."""
    if name[2:8] in WINDOW_CODES and name[8:10] == BEYOND:
        # not in the office file: grey, with the linetype of the window's E- layer (dashed when demolished)
        base = OFFICE_LAYERS.get(f"A-{name[2:8]}E-{name[10:]}")
        return (WINDOW_PROJECTION_ACI, base[1] if base else "")
    if name[8:10] == CUT and not (OFFICE_LAYERS.get(name) or OFFICE_LAYERS.get(f"A-{name[2:]}")):
        name = f"{name[:8]}E-{name[10:]}"  # a cut layer prints as the element's E- layer
    style = OFFICE_LAYERS.get(name) or OFFICE_LAYERS.get(f"A-{name[2:]}")
    if name[2:8] == LOOSE_FURNITURE_CODE and name[8:10] == "E-" and style is not None:
        return (LOOSE_FURNITURE_ACI, style[1])
    if style is None and name[8:10] == BEYOND:
        base = OFFICE_LAYERS.get(f"A-{name[2:8]}E-{name[10:]}")
        return (BEYOND_ACI, base[1] if base else "")
    if style is None and name[8:10] == ABOVE:
        # diana-bonsai-fork 2026-12-11: above the cut (cad2/above_cut.py) - not in the office file: the colour of
        # the element's E- layer, dash-dotted as in Martin's Revit DXF ("Punktstreckad")
        base = OFFICE_LAYERS.get(f"A-{name[2:8]}E-{name[10:]}") or OFFICE_LAYERS.get(f"A-{name[2:8]}E-N")
        return (base[0] if base else 1, "CENTER")
    if style is None and name[8:10] == CLEARANCE_PRESENTATION:
        # not in the office file: the colour of the element's E- layer, always dashed
        base = OFFICE_LAYERS.get(f"A-{name[2:8]}E-{name[10:]}") or OFFICE_LAYERS.get(f"A-{name[2:8]}E-N")
        style = (base[0] if base else 8, "DASHED")
    if name.endswith(STATUS_CODES["DEMOLISH"]) and (style is None or not style[1]):
        # diana-bonsai-fork 2026-12-15 (renovation status): a demolished element is always dashed, also on a layer
        # the office file has no R variant of; red (ACI 1) like every R layer of the office file.
        style = (style[0] if style else 1, "DASHED")
    return style


# Layer keys of the CAD2 lines carry Part + Status + exterior flag as a fixed 4-character tag after "~":
# "IfcDoor~A-NX-projection@8" = stem IfcDoor, Part "A-", Status "N", exterior, projection, link colour 8.
TAG = "~"
TAG_LEN = 4


def tag(part: str, status: str, exterior: str = "-") -> str:
    return f"{TAG}{part}{status}{exterior}"
