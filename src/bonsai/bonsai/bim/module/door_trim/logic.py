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
"""Door foder (dörrfoder) that follows the wall, as part of the door TYPE (diana-bonsai-fork, 2026-12-17).

Martin 2026-12-16: "Frame depth is usually fixed, like 95 or 120. 'Foder kan följa öppning men inte karm', but
optional, it can but not as common." So:

- The karm (lining) depth is the door type's own value (BBIM_Door lining_depth, Bonsai's door panel). Nothing here
  ever changes it, and nothing in Bonsai makes it follow the wall: a door in a thicker wall keeps its karm.
- Foder is OFF by default: a door type is Bonsai's door, untouched. A door type can be given "foder som följer
  väggen": then the type's body gets foder on the wall faces (not on the karm faces, where Bonsai's own casing sits),
  made for ONE wall thickness and Inset, like window trim (window_trim/logic.py). Doors of that type in another wall
  are flagged, never switched: the user accepts 'Byt till DT01-2' or 'Skapa ny variant…' (Martin's littera rule).

The IFC side, no Blender here (operator.py adds the Blender objects through window_trim's hooks):

- The foder is extruded solids in the type's Model/Body/MODEL_VIEW representation map, with one IfcShapeAspect
  "Dörrfoder" and the items styled from the material "Foder vitmålat"; the type's IfcMaterialConstituentSet gets a
  constituent "Dörrfoder" (BIP DF01). Same convention as Bonsai's Lining/Framing/Glazing and as window trim.
- Bonsai's own casing (on the karm faces) is switched off for such a type (BBIM_Door casing_thickness 0), so the
  door panel shows what is drawn. Switching the foder off leaves the karm only. (Bonsai's door panel writes its
  own casing value back after an edit; for a type with foder it is ignored: never drawn, not part of data_key.)
- Design values in the user pset "Dörrfoder" (Väggtjocklek, Inset, Sidor), bookkeeping in BBIM_DoorTrim (Family,
  Signature, Version), the karm and foder size mirrored to IfcDoorLiningProperties (LiningDepth ... CasingThickness,
  CasingDepth: IFC's own place for door casing), the foder length per door in IfcElementQuantity "AS_Dörrfoder".
- Only Bonsai's parametric doors (BBIM_Door), not sliding doors, and only IFC4 (shape aspects on maps): foreign
  types (Revit, Archicad) and IFC2X3 files are never touched.

Geometry, in the door's local axes (x along the wall, y through it, z up), project units: the karm is y = k0..k1
(BBIM_Door lining_offset, + lining_depth), the wall face the door faces (-Y) is at y = k0 - Inset and the other face
Väggtjocklek further (Inset as fill_inset measures it). On each foder side a 56 x 12 mm frame lies on the wall face
around the opening (x over the whole unit, sidelights included; no foder at the floor). Where the karm is flush with
that face (or stands out of it), the foder covers the karm's outer edge up to the door leaf's rebate, as Bonsai's
casing does; where the karm sits deeper, the foder starts at the opening edge and the reveal stays open.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Optional

import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.style
import ifcopenshell.guid
import ifcopenshell.util.element
from ifcopenshell.util.shape_builder import ShapeBuilder, V

from bonsai.bim.module.window_trim import logic as wt

PSET = "Dörrfoder"  # user pset on the type: Väggtjocklek, Inset, Sidor
TRIM_PSET = "BBIM_DoorTrim"  # bookkeeping: Family, Signature, Version
QTO = "AS_Dörrfoder"
ASPECT = "Dörrfoder"  # shape aspect and constituent name
MATERIAL = "Foder vitmålat"  # the same material as the window foder
COLOUR = (0.95, 0.95, 0.94)
BIP = "BIP DF01 Dörrfoder"  # BIP Bygg/Rumskomplettering DFxx = Dörrfoder
QUANTITY = "Foder löpmeter"
VERSION = 1
TOLERANCE_MM = wt.TOLERANCE_MM

BOTH, BACK, FRONT = "båda", "bak", "fram"  # foder on both wall faces, only the +Y face, only the -Y face
SIDES = (BOTH, BACK, FRONT)
SIDE_TEXT = {BOTH: "both sides", BACK: "only behind the door (+Y)", FRONT: "only in front of the door (-Y)"}

DIMS_MM = {
    "foder_w": 56.0,  # face width (A-Sidan's foder 12x56, as the window foder FFD01)
    "foder_t": 12.0,  # thickness off the wall face
    "karm_visible": 10.0,  # where the foder covers the karm, at least this much karm stays visible
}


class TrimError(Exception):
    """A user-facing reason why the foder cannot be built (shown as the operator's message)."""


# ---------------------------------------------------------------------------------------------------------------
# Reading a door type
# ---------------------------------------------------------------------------------------------------------------


def supported(file: ifcopenshell.file) -> bool:
    return wt.supported(file)


def door_data(element_type) -> Optional[dict]:
    """The type's BBIM_Door data (Bonsai's parametric door), or None."""
    if element_type is None:
        return None
    data = wt._pset(element_type, "BBIM_Door").get("Data")
    if not data:
        return None
    try:
        return json.loads(data)
    except (TypeError, ValueError):
        return None


def data_key(element_type) -> Optional[str]:
    """The type's door data without Bonsai's casing values (off for a type with wall-following foder, but Bonsai's
    door panel writes its own value back after an edit): what makes two door types the same door."""
    data = door_data(element_type)
    if data is None:
        return None
    lining = dict(data.get("lining_properties") or {})
    lining.pop("casing_thickness", None)
    lining.pop("casing_depth", None)
    return json.dumps(dict(data, lining_properties=lining), sort_keys=True, default=str)


def is_sliding(element_type) -> bool:
    return "SLIDING" in str((door_data(element_type) or {}).get("door_type", ""))


def is_parametric(element_type) -> bool:
    """A Bonsai parametric door whose body is still the one Bonsai generates (not edited by hand)."""
    if door_data(element_type) is None:
        return False
    rmap = wt.body_map(element_type)
    return rmap is not None and rmap.MappedRepresentation.RepresentationType in ("SweptSolid", "CSG", "Clipping")


def why_not(element_type) -> Optional[str]:
    """Why this door type cannot get foder that follows the wall, or None when it can."""
    if element_type is None:
        return "the door has no type"
    if not supported(element_type.file):
        return "needs IFC4 (this file is IFC2X3)"
    if door_data(element_type) is None:
        return "the type is not a Bonsai door (e.g. from Revit or Archicad)"
    if wt.body_map(element_type) is None:
        return "the type has no 3D shape"
    if not is_parametric(element_type):
        return "the type's shape was edited by hand"
    if is_sliding(element_type):
        return "sliding doors are not supported (the leaf runs in front of the wall)"
    return None


@dataclass
class Karm:
    y0: float  # project units
    y1: float
    thickness: float
    rebate: float  # lining_to_panel_offset_x: how far the leaf reaches into the karm


def karm(element_type) -> Optional[Karm]:
    data = door_data(element_type)
    if data is None:
        return None
    lining = data.get("lining_properties") or {}
    k = 0.001 / wt.unit_scale(element_type.file)
    depth = lining.get("lining_depth") or 50.0 * k
    thickness = lining.get("lining_thickness") or 50.0 * k
    y0 = float(lining.get("lining_offset", 0.0) or 0.0)
    rebate = lining.get("lining_to_panel_offset_x")
    rebate = float(rebate) if rebate is not None else float(thickness)
    return Karm(y0, y0 + float(depth), float(thickness), rebate)


def extents(element_type) -> Optional[tuple[float, float, float]]:
    """(x0, x1, height) of the whole door unit (sidelights included), project units."""
    from bonsai.bim.module.model import door_sidelight  # pure ifcopenshell

    data = door_data(element_type)
    if not data or not data.get("overall_width") or not data.get("overall_height"):
        return None
    width = float(data["overall_width"])
    sidelight = {"side": data.get("sidelight_side", "NONE"), "width": data.get("sidelight_width", 0.0) or 0.0}
    x0, x1 = door_sidelight.total_extents(width, sidelight)
    return float(x0), float(x1), float(data["overall_height"])


@dataclass
class Design:
    thickness: float  # project units
    inset: float
    sides: str


def design(element_type) -> Optional[Design]:
    """The wall the type's foder is made for, or None (the type has no foder that follows the wall)."""
    if element_type is None:
        return None
    pset = wt._pset(element_type, PSET)
    if pset.get("Väggtjocklek") is None or pset.get("Inset") is None or not wt._pset(element_type, TRIM_PSET):
        return None
    sides = pset.get("Sidor") if pset.get("Sidor") in SIDES else BOTH
    return Design(float(pset["Väggtjocklek"]), float(pset["Inset"]), sides)


def has_foder(element_type) -> bool:
    return design(element_type) is not None


def family(element_type) -> str:
    return wt._pset(element_type, TRIM_PSET).get("Family") or element_type.GlobalId


def family_index(file: ifcopenshell.file) -> dict[str, list]:
    index: dict[str, list] = {}
    for element_type in file.by_type("IfcDoorType"):
        index.setdefault(family(element_type), []).append(element_type)
    for members in index.values():
        members.sort(key=lambda t: (t.Name or "", t.id()))
    return index


# ---------------------------------------------------------------------------------------------------------------
# Measuring a door in its wall, the fit check
# ---------------------------------------------------------------------------------------------------------------


def measure(door) -> tuple[Optional[wt.Measured], str]:
    """Wall thickness and Inset (from the wall face the door faces, -Y, to the karm front) as the door sits now."""
    wall = wt.host_wall(door)
    if wall is None:
        return None, "it is not in a wall"
    faces = wt.wall_faces(door, wall)
    if faces is None:
        return None, "the wall has no layers, or the door is not parallel to it"
    k = karm(ifcopenshell.util.element.get_type(door))
    if k is None:
        return None, "the frame is unknown"
    return wt.Measured(faces[1] - faces[0], k.y0 - faces[0], faces, (k.y0, k.y1)), ""


@dataclass
class Fit:
    door: Any
    element_type: Any
    status: str  # fit, mismatch, cant_check, no_foder, no_type, unsupported
    measured: Optional[wt.Measured] = None
    design: Optional[Design] = None
    reason: str = ""
    variant: Any = None  # a type of the family made for this wall, or None

    def lines(self) -> list[str]:
        file = self.door.file
        name = self.element_type.Name if self.element_type is not None else ""
        if self.status == "fit":
            return ["The architraves fit the wall"]
        if self.status == "mismatch":
            m, d = self.measured, self.design
            return [
                f"The architraves do not fit the wall: wall {wt.mm_text(file, m.thickness)}, Inset {wt.mm_text(file, m.inset)}",
                f"Type {name}",
                f"is made for wall {wt.mm_text(file, d.thickness)}, Inset {wt.mm_text(file, d.inset)}",
            ]
        if self.status == "cant_check":
            return [f"Cannot be checked: {self.reason}"]
        if self.status == "no_foder":
            return [f"Type {name}: frame without wall-following architraves"]
        if self.status == "unsupported":
            return ["Architraves in the type need IFC4"]
        return ["The door has no type"]

    def text(self) -> str:
        lines = self.lines()
        if self.status == "mismatch":
            head, *rest = lines
            return f"{head}. " + " ".join(rest)
        return " ".join(lines)


def _close(file, a: float, b: float) -> bool:
    return wt._close(file, a, b)


def check(door, index: Optional[dict] = None) -> Fit:
    element_type = ifcopenshell.util.element.get_type(door)
    if element_type is None:
        return Fit(door, None, "no_type")
    if not supported(door.file):
        return Fit(door, element_type, "unsupported")
    wanted = design(element_type)
    if wanted is None:
        return Fit(door, element_type, "no_foder")
    measured, reason = measure(door)
    if measured is None:
        return Fit(door, element_type, "cant_check", design=wanted, reason=reason)
    file = door.file
    fit = Fit(door, element_type, "fit", measured, wanted)
    if _close(file, measured.thickness, wanted.thickness) and _close(file, measured.inset, wanted.inset):
        return fit
    fit.status = "mismatch"
    fit.variant = find_variant(element_type, measured.thickness, measured.inset, wanted.sides, index=index)
    return fit


def mismatches(file: ifcopenshell.file, doors=None, tick: Optional[Callable[[int], None]] = None) -> list[Fit]:
    """Doors of types with wall-following foder that sit in another wall. Types without it (the default, foreign
    models, IFC2X3) are never looked at."""
    if not supported(file):
        return []
    with_foder = {t.id() for t in file.by_type("IfcDoorType") if wt._pset(t, TRIM_PSET)}
    if not with_foder:
        return []
    index = family_index(file)
    out = []
    for counter, door in enumerate(file.by_type("IfcDoor") if doors is None else doors, 1):
        if tick is not None:
            tick(counter)
        element_type = ifcopenshell.util.element.get_type(door)
        if element_type is None or element_type.id() not in with_foder:
            continue
        fit = check(door, index)
        if fit.status == "mismatch":
            out.append(fit)
    return out


def mismatch_note(elements) -> Optional[str]:
    """Status-bar line after a re-host, Superglue or Inset change: never a pop-up, never a type change."""
    doors = [e for e in elements if e is not None and e.is_a("IfcDoor")]
    if not doors:
        return None
    try:
        found = mismatches(doors[0].file, doors)
    except Exception as error:  # a note must never break the move
        print(f"Door architrave check failed: {error!r}")
        return None
    if not found:
        return None
    if len(found) > 1:
        return f"{len(found)} doors: the architraves no longer fit the wall (Door Architraves panel / Model Check)"
    return f"{found[0].door.Name}: the architraves no longer fit the wall (Door Architraves panel / Model Check)"


# ---------------------------------------------------------------------------------------------------------------
# Variants: finding and naming (Martin's littera rule, as window_trim)
# ---------------------------------------------------------------------------------------------------------------


def find_variant(element_type, thickness: float, inset: float, sides: str, index=None):
    file = element_type.file
    members = (index or family_index(file)).get(family(element_type)) or [element_type]
    data = data_key(element_type)
    for candidate in members:
        d = design(candidate)
        if d is None or d.sides != sides:
            continue
        if data_key(candidate) != data:
            continue
        if _close(file, d.thickness, thickness) and _close(file, d.inset, inset):
            return candidate
    return None


def base_littera(element_type) -> str:
    """'DT01-1' -> 'DT01', 'DT01' -> 'DT01', from the family's first type."""
    file = element_type.file
    try:
        first = file.by_guid(family(element_type))
    except RuntimeError:
        first = None
    word, _ = wt._split_name((first or element_type).Name or "")
    match = wt._SUFFIX.match(word)
    if match and (match.group(2) == "1" or first is None):
        return match.group(1)
    return word


def propose_name(element_type, index=None) -> str:
    """<base>-<n> <rest>, n = highest number used by the family or by any door type with that littera, + 1."""
    file = element_type.file
    index = index or family_index(file)
    base = base_littera(element_type)
    _, rest = wt._split_name(element_type.Name or "")
    used = {1}
    for candidate in list(index.get(family(element_type)) or []) + list(file.by_type("IfcDoorType")):
        number = wt._number_of(wt._split_name(candidate.Name or "")[0], base)
        if number is not None:
            used.add(number)
    taken = {t.Name for t in file.by_type("IfcDoorType")}
    n = max(used) + 1
    while True:
        name = f"{base}-{n} {rest}".strip()
        if name not in taken:
            return name
        n += 1


# ---------------------------------------------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------------------------------------------


def dims(file: ifcopenshell.file) -> dict[str, float]:
    k = 0.001 / wt.unit_scale(file)
    return {name: v * k for name, v in DIMS_MM.items()}


def boxes(element_type, d: Design) -> list[tuple[float, float, float, float, float, float]]:
    """The foder as boxes (x0, x1, y0, y1, z0, z1) in the type's local axes, project units."""
    k, ext = karm(element_type), extents(element_type)
    if k is None or ext is None:
        return []
    file = element_type.file
    m = dims(file)
    tol = wt.from_mm(file, TOLERANCE_MM)
    xa, xb, height = ext
    fw, ft = m["foder_w"], m["foder_t"]
    w0 = k.y0 - d.inset
    w1 = w0 + d.thickness
    cover = max(0.0, min(k.thickness - m["karm_visible"], k.rebate))
    out = []
    faces = []
    if d.sides in (BOTH, FRONT):
        face = min(w0, k.y0)  # a karm that stands out of the wall carries the foder on its own face
        faces.append((face - ft, face, cover if k.y0 <= w0 + tol else 0.0))
    if d.sides in (BOTH, BACK):
        face = max(w1, k.y1)
        faces.append((face, face + ft, cover if k.y1 >= w1 - tol else 0.0))
    for y0, y1, e in faces:
        inner_left, inner_right, inner_top = xa + e, xb - e, height - e
        out.append((inner_left - fw, inner_left, y0, y1, 0.0, inner_top))  # left jamb
        out.append((inner_right, inner_right + fw, y0, y1, 0.0, inner_top))  # right jamb
        out.append((inner_left - fw, inner_right + fw, y0, y1, inner_top, inner_top + fw))  # head
    return out


def foder_length(element_type, d: Design) -> float:
    """Running length of foder per door, project units."""
    total = 0.0
    for x0, x1, _y0, _y1, z0, z1 in boxes(element_type, d):
        total += max(x1 - x0, z1 - z0)
    return total


def _items(file, parts: list) -> list:
    builder = ShapeBuilder(file)
    items = []
    for x0, x1, y0, y1, z0, z1 in parts:
        profile = builder.rectangle(size=V(x1 - x0, y1 - y0), position=V(x0, y0))
        items.append(builder.extrude(builder.profile(profile), z1 - z0, position=V(0.0, 0.0, z0)))
    return items


# ---------------------------------------------------------------------------------------------------------------
# Regenerating the door type's own body (as Bonsai's door panel does), without Bonsai's karm casing
# ---------------------------------------------------------------------------------------------------------------

_LINING_KEYS = {
    "lining_depth": "LiningDepth",
    "lining_thickness": "LiningThickness",
    "lining_offset": "LiningOffset",
    "lining_to_panel_offset_x": "LiningToPanelOffsetX",
    "lining_to_panel_offset_y": "LiningToPanelOffsetY",
    "transom_thickness": "TransomThickness",
    "transom_offset": "TransomOffset",
    "casing_thickness": "CasingThickness",
    "casing_depth": "CasingDepth",
    "threshold_thickness": "ThresholdThickness",
    "threshold_depth": "ThresholdDepth",
    "threshold_offset": "ThresholdOffset",
}
_PANEL_KEYS = {
    "panel_depth": "PanelDepth",
    "panel_width_ratio": "PanelWidth",
    "frame_depth": "FrameDepth",
    "frame_thickness": "FrameThickness",
}


def representation_data(data: dict) -> dict:
    """BBIM_Door Data (project units) -> door_sidelight.add_door_representation's keyword arguments, as door.py
    builds them from the door panel. Missing keys get ifcopenshell's defaults. Bonsai's casing is off."""
    lining = {camel: float(data["lining_properties"][snake]) for snake, camel in _LINING_KEYS.items()
              if (data.get("lining_properties") or {}).get(snake) is not None}  # fmt: skip
    from bonsai.bim.module.model import door_glass  # pure ifcopenshell

    lining["CasingThickness"] = 0.0
    panel = {camel: float(data["panel_properties"][snake]) for snake, camel in _PANEL_KEYS.items()
             if (data.get("panel_properties") or {}).get(snake) is not None}  # fmt: skip
    return {
        "operation_type": data.get("door_type") or "SINGLE_SWING_LEFT",
        "overall_height": float(data["overall_height"]),
        "overall_width": float(data["overall_width"]),
        "lining_properties": lining,
        "panel_properties": panel,
        "sidelight": {
            "side": data.get("sidelight_side", "NONE"),
            "width": float(data.get("sidelight_width", 0.0) or 0.0),
            "transom": bool(data.get("sidelight_transom", False)),
        },
        "glass": door_glass.of(data),
    }


def _write_no_casing(element_type) -> None:
    """Bonsai's own casing (on the karm faces) off in the type's BBIM_Door, so the door panel shows what is drawn
    and a later panel edit does not bring it back."""
    data = door_data(element_type)
    lining = data.get("lining_properties") or {}
    if not lining.get("casing_thickness") and "casing_depth" not in lining:
        return
    lining["casing_thickness"] = 0.0
    lining.pop("casing_depth", None)
    data["lining_properties"] = lining
    file = element_type.file
    found = wt._pset(element_type, "BBIM_Door")
    ifcopenshell.api.pset.edit_pset(
        file, pset=file.by_id(found["id"]), properties={"Data": file.createIfcText(json.dumps(data, default=list))}
    )


def regenerate(element_type) -> None:
    """The type's body again from its BBIM_Door data, without Bonsai's casing and without foder, with fresh
    Lining/Framing/Glazing shape aspects styled from the type's constituents."""
    from bonsai.bim.module.model import door_sidelight  # pure ifcopenshell

    file = element_type.file
    data = door_data(element_type)
    if data is None:
        raise TrimError(f"{element_type.Name} is not a Bonsai door")
    rmap = wt.body_map(element_type)
    if rmap is None:
        raise TrimError(f"{element_type.Name} has no 3D shape")
    stale = []
    for aspect in list(rmap.HasShapeAspects or ()):
        stale.extend(wt._remove_aspect(file, aspect))
    in_body = set(rmap.MappedRepresentation.Items)  # removed with the old body below
    stale = [i for i in dict.fromkeys(stale) if i not in in_body]
    new = door_sidelight.add_door_representation(
        file, context=wt.body_context(file), part_of_product=rmap, **representation_data(data)
    )
    wt._swap_map_representation(rmap, new)
    wt._remove_items(file, stale)
    wt._style_aspect_items(element_type, rmap)


# ---------------------------------------------------------------------------------------------------------------
# Materials, IFC mirrors
# ---------------------------------------------------------------------------------------------------------------


def foder_material(file: ifcopenshell.file):
    spec = {"material": MATERIAL, "colour": COLOUR}
    for material in file.by_type("IfcMaterial"):
        if material.Name == MATERIAL:
            if wt._material_style(material) is None:
                wt._add_style(file, material, spec)
            return material
    material = ifcopenshell.api.material.add_material(file, name=MATERIAL)
    wt._add_style(file, material, spec)
    return material


def _sync_constituent(element_type, present: bool) -> None:
    """A constituent 'Dörrfoder' in the type's constituent set when the foder is there, none otherwise. A set shared
    with other types is copied first. Types without a constituent set are left alone (the items are styled)."""
    file = element_type.file
    material = ifcopenshell.util.element.get_material(element_type, should_inherit=False)
    if material is None or not material.is_a("IfcMaterialConstituentSet"):
        return
    have = next((c for c in material.MaterialConstituents or () if c.Name == ASPECT), None)
    if (have is not None) == present and (have is None or have.Description == BIP):
        return
    occurrences = set(ifcopenshell.util.element.get_types(element_type))
    users = wt._set_users(material) - {element_type}
    if users - occurrences:
        new = ifcopenshell.api.material.copy_material(file, material=material)
        own = [element_type] + [o for o in users if o in occurrences]
        ifcopenshell.api.material.unassign_material(file, products=own)
        ifcopenshell.api.material.assign_material(file, products=own, material=new)
        material = new
        have = next((c for c in material.MaterialConstituents or () if c.Name == ASPECT), None)
    if not present:
        if have is not None:
            ifcopenshell.api.material.remove_constituent(file, constituent=have)
        return
    if have is None:
        have = ifcopenshell.api.material.add_constituent(
            file, constituent_set=material, material=foder_material(file), name=ASPECT
        )
    have.Description = BIP


def _sync_lining_properties(element_type, with_foder: bool) -> None:
    """IfcDoorLiningProperties on the type: a mirror of the karm (and the foder as casing). The geometry is the
    truth (ParameterTakesPrecedence FALSE)."""
    data = door_data(element_type)
    k = karm(element_type)
    if data is None or k is None:
        return
    file = element_type.file
    lining = data.get("lining_properties") or {}
    m = dims(file)
    values = {
        "LiningDepth": k.y1 - k.y0,
        "LiningThickness": k.thickness,
        "LiningOffset": k.y0,
        "LiningToPanelOffsetX": float(lining.get("lining_to_panel_offset_x") or 0.0) or None,
        "LiningToPanelOffsetY": float(lining.get("lining_to_panel_offset_y") or 0.0) or None,
        "CasingThickness": m["foder_w"] if with_foder else None,
        "CasingDepth": m["foder_t"] if with_foder else None,
    }
    # IFC's where rules: a threshold thickness needs its depth, a transom thickness its offset (and the reverse)
    threshold = float(lining.get("threshold_thickness") or 0.0)
    threshold_depth = float(lining.get("threshold_depth") or 0.0)
    has_threshold = threshold > 0 and threshold_depth > 0
    values["ThresholdThickness"] = threshold if has_threshold else None
    values["ThresholdDepth"] = threshold_depth if has_threshold else None
    values["ThresholdOffset"] = float(lining.get("threshold_offset") or 0.0) if has_threshold else None
    transom = float(lining.get("transom_thickness") or 0.0)
    transom_offset = float(lining.get("transom_offset") or 0.0)
    has_transom = transom > 0 and transom_offset > 0
    values["TransomThickness"] = transom if has_transom else None
    values["TransomOffset"] = transom_offset if has_transom else None
    found = next((p for p in element_type.HasPropertySets or () if p.is_a("IfcDoorLiningProperties")), None)
    if found is None:
        found = file.create_entity("IfcDoorLiningProperties", GlobalId=ifcopenshell.guid.new(), Name="Karm")
        element_type.HasPropertySets = tuple(element_type.HasPropertySets or ()) + (found,)
    for key, value in values.items():
        setattr(found, key, value)
    element_type.ParameterTakesPrecedence = False


def _sync_quantity(element_type, length: Optional[float]) -> None:
    file = element_type.file
    qto = next((p for p in element_type.HasPropertySets or () if p.is_a("IfcElementQuantity") and p.Name == QTO), None)
    if not length:
        if qto is not None:
            ifcopenshell.api.pset.remove_pset(file, product=element_type, pset=qto)
        return
    if qto is None:
        qto = ifcopenshell.api.pset.add_qto(file, product=element_type, name=QTO)
    old = list(qto.Quantities or ())
    qto.Quantities = [file.create_entity("IfcQuantityLength", Name=QUANTITY, LengthValue=float(length))]
    for quantity in old:
        file.remove(quantity)


def _remove_pset(element_type, name: str) -> None:
    found = wt._pset(element_type, name)
    if found:
        ifcopenshell.api.pset.remove_pset(
            element_type.file, product=element_type, pset=element_type.file.by_id(found["id"])
        )


# ---------------------------------------------------------------------------------------------------------------
# Building, removing, staleness
# ---------------------------------------------------------------------------------------------------------------


def _signature(element_type, d: Design) -> str:
    payload = {
        "data": data_key(element_type),
        "design": [round(wt.to_mm(element_type.file, v), 1) for v in (d.thickness, d.inset)] + [d.sides],
        "dims": DIMS_MM,
        "version": VERSION,
    }
    return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]


def build(element_type, thickness: float, inset: float, sides: str = BOTH) -> dict[str, Any]:
    """Build (or rebuild) the foder into the type for a wall of this thickness and this Inset. Every door of the
    type changes with it. Raises TrimError with a reason."""
    if (reason := why_not(element_type)) is not None:
        raise TrimError(f"{element_type.Name if element_type else ''}: {reason}")
    if sides not in SIDES:
        raise TrimError(f"Unknown side {sides}")
    file = element_type.file
    _write_no_casing(element_type)
    regenerate(element_type)
    d = Design(thickness, inset, sides)
    parts = boxes(element_type, d)
    if not parts:
        raise TrimError(f"The frame or the size of {element_type.Name} is unknown")
    rmap = wt.body_map(element_type)
    rep = rmap.MappedRepresentation
    items = _items(file, parts)
    rep.Items = tuple(rep.Items) + tuple(items)
    aspect = ifcopenshell.api.geometry.add_shape_aspect(
        file, ASPECT, items=items, representation=rep, part_of_product=rmap
    )
    aspect.Description = BIP
    style = wt._material_style(foder_material(file))
    if style is not None:
        for item in items:
            ifcopenshell.api.style.assign_item_style(file, item=item, style=style)
    _sync_constituent(element_type, True)
    wt._edit_pset(
        element_type,
        PSET,
        {
            "Väggtjocklek": file.create_entity("IfcLengthMeasure", round(thickness, 6)),
            "Inset": file.create_entity("IfcLengthMeasure", round(inset, 6)),
            "Sidor": sides,
        },
    )
    family_id = wt._pset(element_type, TRIM_PSET).get("Family") or element_type.GlobalId
    wt._edit_pset(
        element_type, TRIM_PSET, {"Family": family_id, "Signature": _signature(element_type, d), "Version": VERSION}
    )
    _sync_lining_properties(element_type, True)
    length = foder_length(element_type, d)
    _sync_quantity(element_type, length)
    return {"length": length, "sides": sides}


def rebuild(element_type) -> dict[str, Any]:
    d = design(element_type)
    if d is None:
        raise TrimError(f"{element_type.Name} has no wall-following architraves")
    return build(element_type, d.thickness, d.inset, d.sides)


def remove(element_type) -> None:
    """Foder off: the karm only (Bonsai's casing stays off). The type's doors keep their type."""
    if not has_foder(element_type) and not wt._pset(element_type, TRIM_PSET):
        return
    if is_parametric(element_type):
        regenerate(element_type)
    else:  # edited by hand: take out only our foder
        rmap = wt.body_map(element_type)
        if rmap is not None:
            rep = rmap.MappedRepresentation
            removed = []
            for aspect in list(rmap.HasShapeAspects or ()):
                if aspect.Name == ASPECT:
                    removed.extend(wt._remove_aspect(rmap.file, aspect))
            gone = set(removed)
            rep.Items = [i for i in rep.Items if i not in gone]
            wt._remove_items(rmap.file, list(gone))
    _sync_constituent(element_type, False)
    _remove_pset(element_type, PSET)
    _remove_pset(element_type, TRIM_PSET)
    _sync_quantity(element_type, None)
    _sync_lining_properties(element_type, False)


def foder_present(element_type) -> bool:
    rmap = wt.body_map(element_type)
    if rmap is None:
        return False
    body_items = set(rmap.MappedRepresentation.Items)
    return any(
        a.Name == ASPECT and any(i in body_items for ar in a.ShapeRepresentations for i in ar.Items)
        for a in rmap.HasShapeAspects or ()
    )


def stale_reason(element_type) -> Optional[str]:
    """Why the type's foder no longer matches the door, or None. 'handmade': the shape was edited by hand."""
    d = design(element_type)
    if d is None:
        return None
    if door_data(element_type) is not None and not is_parametric(element_type):
        return "handmade"
    if not foder_present(element_type):
        return "the architraves are missing from the door's shape (the door was regenerated)"
    if wt._pset(element_type, TRIM_PSET).get("Signature") != _signature(element_type, d):
        return "the door's size has changed since the architraves were built"
    return None


def karm_box(element_type) -> Optional[tuple]:
    """(x0, x1, y0, y1, z0, z1) of the door without its foder (karm, leaf, sidelights), project units; None when
    the type has no foder. Used by window_trim/karm_box.py so Flip Fill, slide limits and Superglue use the karm."""
    if not wt._pset(element_type, TRIM_PSET) or not foder_present(element_type):
        return None
    k, ext = karm(element_type), extents(element_type)
    if k is None or ext is None:
        return None
    return ext[0], ext[1], k.y0, k.y1, 0.0, ext[2]


# ---------------------------------------------------------------------------------------------------------------
# Enabling for a door, variants, fitting
# ---------------------------------------------------------------------------------------------------------------


def guess_sides(door, measured: Optional[wt.Measured] = None) -> tuple[str, str]:
    """(sides, why) for a type's first foder: in an exterior wall whose façade side the wall's layers tell, only
    the room side; otherwise both sides."""
    if measured is not None:
        try:
            side = wt.room_side(door, measured)[0]
        except Exception:
            side = None
        if side is not None:
            return side, "exterior door: room side only"
    return BOTH, "both sides"


def enable(door, hooks: Optional[wt.Hooks] = None, sides: Optional[str] = None) -> dict[str, Any]:
    """'Låt foder följa väggen': the door's type gets foder made for the wall this door sits in."""
    element_type = ifcopenshell.util.element.get_type(door)
    if (reason := why_not(element_type)) is not None:
        raise TrimError(reason)
    if has_foder(element_type):
        raise TrimError(f"{element_type.Name} already has wall-following architraves")
    measured, reason = measure(door)
    if measured is None:
        raise TrimError(f"{door.Name}: {reason}")
    why = "chosen"
    if sides is None:
        sides, why = guess_sides(door, measured)
    result = build(element_type, measured.thickness, measured.inset, sides)
    others = [
        d for d in ifcopenshell.util.element.get_types(element_type) if d != door and check(d).status == "mismatch"
    ]
    return result | {"why": why, "others": others}


def create_variant(element_type, thickness: float, inset: float, sides: str, name: Optional[str] = None,
                   hooks: Optional[wt.Hooks] = None):  # fmt: skip
    """A copy of the type for another wall, with its own foder. The original is never renamed."""
    family_id = family(element_type)
    if not wt._pset(element_type, TRIM_PSET).get("Family"):
        wt._edit_pset(element_type, TRIM_PSET, {"Family": family_id})
    name = name or propose_name(element_type)
    new = hooks.copy_type(element_type, name) if hooks and hooks.copy_type else wt._copy_type_ifc(element_type, name)
    new.Name = name
    wt._restore_aspects_and_styles(element_type, new)
    wt._edit_pset(new, TRIM_PSET, {"Family": family_id})
    build(new, thickness, inset, sides)
    _relabel_variant(element_type, new, thickness, inset)
    return new


def _relabel_variant(source, new, thickness: float, inset: float) -> None:
    source_word, _ = wt._split_name(source.Name or "")
    new_word, _ = wt._split_name(new.Name or "")
    if source.Tag and source.Tag == source_word:
        new.Tag = new_word
    file = new.file
    note = f"för vägg {wt.mm_text(file, thickness)} mm, karm {wt.mm_text(file, inset)} mm in från väggytan"
    head = (source.Description or "").split(wt.WALL_NOTE)[0].strip()
    new.Description = f"{head} – {note}" if head else note[0].upper() + note[1:]


def fit_doors(doors: list, hooks: Optional[wt.Hooks] = None, create_missing: bool = True,
              names: Optional[dict] = None) -> dict[str, Any]:  # fmt: skip
    """Each door that does not fit to the variant of its type made for its wall; missing variants are made (with
    proposed names, or names[(type id, T mm, I mm)]) when create_missing. Block members are skipped."""
    report = {"moved": 0, "created": [], "reused": [], "skipped": []}
    groups: dict[tuple, list] = {}
    for door in doors:
        fit = check(door)
        if fit.status != "mismatch":
            if fit.status != "fit":
                report["skipped"].append(f"{door.Name}: {fit.text()}")
            continue
        if wt.is_block_member(door):
            report["skipped"].append(f"{door.Name}: part of a Block (edit the Block's definition)")
            continue
        file = door.file
        key = (
            fit.element_type.id(),
            round(wt.to_mm(file, fit.measured.thickness)),
            round(wt.to_mm(file, fit.measured.inset)),
        )
        groups.setdefault(key, []).append(fit)
    for key, fits in groups.items():
        first = fits[0]
        target = find_variant(first.element_type, first.measured.thickness, first.measured.inset, first.design.sides)
        if target is None:
            if not create_missing:
                report["skipped"] += [f"{f.door.Name}: no variant fits yet (Create New Variant)" for f in fits]
                continue
            target = create_variant(
                first.element_type,
                first.measured.thickness,
                first.measured.inset,
                first.design.sides,
                (names or {}).get(key),
                hooks=hooks,
            )
            report["created"].append(target.Name)
        elif target.Name not in report["reused"]:
            report["reused"].append(target.Name)
        wt.assign_windows([f.door for f in fits], target, hooks)
        report["moved"] += len(fits)
    return report


def set_sides(element_type, sides: str) -> dict[str, Any]:
    """Foder on both faces or on one: the whole type changes (every door of it)."""
    d = design(element_type)
    if d is None:
        raise TrimError(f"{element_type.Name} has no wall-following architraves")
    return build(element_type, d.thickness, d.inset, sides)
