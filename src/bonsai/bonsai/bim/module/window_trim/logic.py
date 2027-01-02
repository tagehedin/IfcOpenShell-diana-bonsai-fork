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
"""Window trim (fönstertillbehör) as part of the window TYPE (diana-bonsai-fork, 2026-12-16).

Martin's decisions (2026-12-16): smygbrädor, fönsterbänk, fönsterfoder, fönsterbleck and droppbleck belong IN the
window type, the IFC way, not as generated objects per window. A type variant is defined by the wall thickness and
the window's position in the wall (Inset); his littera rule names the variants (FO05, FO05-2, FO05-3). A window
that no longer fits its type is never switched automatically: it is flagged, and the user accepts a suggestion
with one click. The per-type part switches stay (pset "Fönstertillbehör", missing = on).

The IFC side, no Blender here (the operators in operator.py add the Blender objects):

- Each trim part is an extruded solid in the type's Model/Body/MODEL_VIEW representation map, with one
  IfcShapeAspect per part (Name = the part name) and the item styled from the part's material. The type's
  IfcMaterialConstituentSet gets one constituent per part with the same name (IFC4's constituent <-> shape aspect
  link that Bonsai already uses for Lining/Framing/Glazing); Description holds the BIP text.
- Plan: Plan/Body/PLAN_VIEW stays A-Sidan's symbol without trim. A sibling map in the subcontext
  Plan/Body/USERDEFINED "MedFönstertillbehör" holds the symbol plus the trim outlines; only the fork's drawing code
  uses it, for drawings with AS_Ritning.VisaFönstertillbehör.
- Design values on the type: pset "Fönstertillbehör" (switches, Väggtjocklek, Inset, Rumssida). Bookkeeping in
  BBIM_WindowTrim (Family = GlobalId of the family's first type, Signature of all inputs, Version). Standard data
  mirrored for other programs: Pset_WindowCommon.HasSillInternal/HasSillExternal, IfcWindowLiningProperties (karm),
  IfcElementQuantity "AS_Fönstertillbehör" (part lengths per window of the type).
- IFC2X3 has no shape aspects on maps and no constituent sets: trim in types is not offered there.

Geometry is that of the 12-11 design (reveal_trim.py, now legacy): 12 mm smyg, 22 mm bänk with 20 mm overhang,
foder 56x12, 1 mm bleck with 35 mm overhang and 15 mm fall, droppbleck. It is computed in the type's local axes
(x 0..width, y through the wall, z 0..height) from the type's karm and the type's design values: the wall face the
window faces (-Y) is at y = karm front - Inset, the other face Väggtjocklek further.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Optional

import ifcopenshell
import ifcopenshell.api.context
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.style
import ifcopenshell.api.type
import ifcopenshell.guid
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import ifcopenshell.util.unit
import numpy as np
from ifcopenshell.util.shape_builder import ShapeBuilder, V

PSET = "Fönstertillbehör"  # user pset on the type: switches + design values
TRIM_PSET = "BBIM_WindowTrim"  # bookkeeping: Family, Signature, Version
QTO = "AS_Fönstertillbehör"
LEGACY_PSET = "BBIM_RevealTrim"  # the 12-11 per-window IfcCoverings
PLAN_TRIM_VIEW = "MedFönstertillbehör"
VERSION = 1
TOLERANCE_MM = 1.0
ROOM_BACK = "bak"  # the room is on the window's +Y side (a Bonsai window faces the façade with -Y)
ROOM_FRONT = "fram"  # the room is on the -Y side

# part (shape aspect and constituent name) -> switch in PSET, legacy kind, material, colour, BIP text, quantity
PARTS: dict[str, dict[str, Any]] = {
    "Smygbräda": {
        "switch": "Smygbrädor",
        "kind": "SB",
        "material": "Smygbräda MDF vitmålad",
        "colour": (0.94, 0.94, 0.92),
        "bip": "BIP SB01 Smygbrädor",
        "quantity": "Smyg löpmeter",
    },
    "Fönsterbänk": {
        "switch": "Fönsterbänk",
        "kind": "FB",
        "material": "Fönsterbänk MDF vitmålad",
        "colour": (0.96, 0.96, 0.95),
        "bip": "BIP FB01 Fönsterbänkar",
        "quantity": "Fönsterbänk längd",
    },
    "Fönsterfoder": {
        "switch": "Foder",
        "kind": "FFD",
        "material": "Foder vitmålat",
        "colour": (0.95, 0.95, 0.94),
        "bip": "BIP FFD01 Fönsterfoder",
        "quantity": "Foder löpmeter",
    },
    "Fönsterbleck": {
        "switch": "Fönsterbleck",
        "kind": "FBL",
        "material": "Plåt fönsterbleck",
        "colour": (0.45, 0.47, 0.49),
        "bip": "Fönsterbleck",
        "quantity": "Fönsterbleck längd",
    },
    "Droppbleck": {
        "switch": "Droppbleck",
        "kind": "DBL",
        "material": "Plåt fönsterbleck",
        "colour": (0.45, 0.47, 0.49),
        "bip": "Droppbleck",
        "quantity": "Droppbleck längd",
    },
}
SWITCHES = [p["switch"] for p in PARTS.values()]
# English display text for the stored switch and quantity names (the stored names stay Swedish: they are IFC data)
SWITCH_TEXT = {
    "Smygbrädor": "Reveal Linings",
    "Fönsterbänk": "Window Board",
    "Foder": "Architraves",
    "Fönsterbleck": "Sill Flashing",
    "Droppbleck": "Drip Flashing",
}
QUANTITY_TEXT = {
    "Smyg löpmeter": "Reveal linings",
    "Fönsterbänk längd": "Window board",
    "Foder löpmeter": "Architraves",
    "Fönsterbleck längd": "Sill flashing",
    "Droppbleck längd": "Drip flashing",
}
KIND_TO_PART = {p["kind"]: name for name, p in PARTS.items()}

# dimensions in mm (converted to project units)
DIMS_MM = {
    "smyg_t": 12.0,  # smygbräda thickness
    "bank_t": 22.0,  # fönsterbänk thickness
    "bank_overhang": 20.0,  # bänk in front of the wall face, into the room
    "bank_ear": 30.0,  # bänk beyond the reveal sides (without foder)
    "bank_ear_past_foder": 10.0,  # with foder: the bänk ends this far beyond the foder
    "foder_w": 56.0,
    "foder_t": 12.0,
    "bleck_t": 1.0,
    "bleck_overhang": 35.0,  # beyond the façade
    "bleck_fall": 15.0,
    "bleck_drip": 25.0,
    "dropp_overhang": 20.0,
    "dropp_drip": 15.0,
}


class TrimError(Exception):
    """A user-facing reason why trim cannot be built (shown as the operator's message)."""


# ---------------------------------------------------------------------------------------------------------------
# Units, contexts, small helpers
# ---------------------------------------------------------------------------------------------------------------


def supported(file: ifcopenshell.file) -> bool:
    """Trim in types needs IFC4 (shape aspects on representation maps, constituent sets)."""
    return file.schema != "IFC2X3"


def unit_scale(file: ifcopenshell.file) -> float:
    return ifcopenshell.util.unit.calculate_unit_scale(file)


def to_mm(file: ifcopenshell.file, value: float) -> float:
    return float(value) * unit_scale(file) * 1000.0


def from_mm(file: ifcopenshell.file, value_mm: float) -> float:
    return float(value_mm) / 1000.0 / unit_scale(file)


def dims(file: ifcopenshell.file) -> dict[str, float]:
    k = 0.001 / unit_scale(file)
    return {name: v * k for name, v in DIMS_MM.items()}


def body_context(file: ifcopenshell.file):
    return ifcopenshell.util.representation.get_context(file, "Model", "Body", "MODEL_VIEW")


def plan_context(file: ifcopenshell.file):
    return ifcopenshell.util.representation.get_context(file, "Plan", "Body", "PLAN_VIEW")


def trim_plan_contexts(file: ifcopenshell.file) -> list:
    return [
        c
        for c in file.by_type("IfcGeometricRepresentationSubContext")
        if c.ContextType == "Plan" and c.TargetView == "USERDEFINED" and c.UserDefinedTargetView == PLAN_TRIM_VIEW
    ]


def trim_plan_context(file: ifcopenshell.file, create: bool = False):
    found = trim_plan_contexts(file)
    if found or not create:
        return found[0] if found else None
    plan = plan_context(file)
    parent = plan.ParentContext if plan is not None else None
    if parent is None:
        parent = next(
            (
                c
                for c in file.by_type("IfcGeometricRepresentationContext", include_subtypes=False)
                if c.ContextType == "Plan"
            ),
            None,
        )
    if parent is None:
        return None
    context = ifcopenshell.api.context.add_context(
        file, context_type="Plan", context_identifier="Body", target_view="USERDEFINED", parent=parent
    )
    context.UserDefinedTargetView = PLAN_TRIM_VIEW
    return context


def _map_in(element_type, context) -> Optional[ifcopenshell.entity_instance]:
    if context is None:
        return None
    for rmap in element_type.RepresentationMaps or ():
        if rmap.MappedRepresentation.ContextOfItems == context:
            return rmap
    return None


def body_map(element_type):
    return _map_in(element_type, body_context(element_type.file))


def _pset(element, name: str) -> dict:
    return ifcopenshell.util.element.get_pset(element, name, should_inherit=False) or {}


def _edit_pset(element, name: str, properties: dict) -> None:
    file = element.file
    found = _pset(element, name)
    pset = file.by_id(found["id"]) if found else ifcopenshell.api.pset.add_pset(file, product=element, name=name)
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties=properties)


def _remove_items(file: ifcopenshell.file, items) -> None:
    """Remove representation items that nothing uses any more (their styles first)."""
    for item in items:
        try:
            for styled in list(item.StyledByItem or ()):
                file.remove(styled)
            if not file.get_total_inverses(item):
                ifcopenshell.util.element.remove_deep2(file, item)
        except RuntimeError:  # already removed
            pass


def is_block_member(element) -> bool:
    """True for elements of a Block (definition or placed copy): they must match their definition."""
    if _pset(element, "BBIM_BlockMember"):
        return True
    for rel in getattr(element, "HasAssignments", None) or ():
        if rel.is_a("IfcRelAssignsToGroup") and getattr(rel.RelatingGroup, "ObjectType", None) in (
            "BBIM_BlockDefinition",
            "BBIM_BlockInstance",
        ):
            return True
    return False


# ---------------------------------------------------------------------------------------------------------------
# Reading a type: parametric data, karm, size, switches, design values, family
# ---------------------------------------------------------------------------------------------------------------


def parametric_data(element_type) -> Optional[dict]:
    if element_type is None:
        return None
    data = _pset(element_type, "BBIM_Window").get("Data")
    if not data:
        return None
    try:
        return json.loads(data)
    except (TypeError, ValueError):
        return None


def is_parametric(element_type) -> bool:
    """A Bonsai parametric window whose body is still the one Bonsai generates (not edited by hand)."""
    if parametric_data(element_type) is None:
        return False
    rmap = body_map(element_type)
    return rmap is None or rmap.MappedRepresentation.RepresentationType in ("SweptSolid", "CSG", "Clipping")


_BOUNDS_CACHE: dict[tuple, tuple[float, float, float, float, float, float]] = {}


def _body_bounds(element_type) -> Optional[tuple]:
    """(x0, x1, y0, y1, z0, z1) of the type's body without its trim, project units."""
    rmap = body_map(element_type)
    if rmap is None:
        return None
    rep = rmap.MappedRepresentation
    key = (element_type.GlobalId, rep.id(), len(rep.Items))  # GlobalId: ids repeat between files
    if key in _BOUNDS_CACHE:
        return _BOUNDS_CACHE[key]
    import ifcopenshell.geom
    import ifcopenshell.util.shape

    trim_items = set(_aspect_items(rmap, PARTS))
    settings = ifcopenshell.geom.settings()
    pts = []
    for item in rep.Items:
        if item in trim_items:
            continue
        try:
            shape = ifcopenshell.geom.create_shape(settings, item)
        except Exception:
            continue
        verts = np.array(ifcopenshell.util.shape.get_vertices(shape))
        if len(verts):
            pts.append(verts)
    if not pts:
        return None
    allv = np.vstack(pts) / unit_scale(element_type.file)
    lo, hi = allv.min(axis=0), allv.max(axis=0)
    _BOUNDS_CACHE[key] = (lo[0], hi[0], lo[1], hi[1], lo[2], hi[2])
    return _BOUNDS_CACHE[key]


def karm(element_type) -> Optional[tuple[float, float]]:
    """(y0, y1) of the window's lining (karm) in its local axes, project units."""
    if element_type is None:
        return None
    data = parametric_data(element_type)
    lining = (data or {}).get("lining_properties") or {}
    if "lining_depth" in lining:
        y0 = float(lining.get("lining_offset", 0.0) or 0.0)
        return y0, y0 + float(lining["lining_depth"])
    bounds = _body_bounds(element_type)
    if bounds is None:
        return None
    return bounds[2], bounds[3]


def size(element_type) -> Optional[tuple[float, float]]:
    """(width, height) of the type's windows, project units."""
    data = parametric_data(element_type)
    if data and data.get("overall_width") and data.get("overall_height"):
        return float(data["overall_width"]), float(data["overall_height"])
    for occurrence in ifcopenshell.util.element.get_types(element_type):
        if getattr(occurrence, "OverallWidth", None) and getattr(occurrence, "OverallHeight", None):
            return float(occurrence.OverallWidth), float(occurrence.OverallHeight)
    bounds = _body_bounds(element_type)
    if bounds is None:
        return None
    return bounds[1] - bounds[0], bounds[5] - bounds[4]


def switches(element) -> dict[str, bool]:
    """Which parts the type has: its pset Fönstertillbehör, missing = on."""
    out = {name: True for name in SWITCHES}
    pset = _pset(element, PSET)
    for key in out:
        if isinstance(pset.get(key), bool):
            out[key] = pset[key]
    return out


@dataclass
class Design:
    thickness: float  # project units
    inset: float
    side: str  # ROOM_BACK / ROOM_FRONT
    switches: dict[str, bool]


def design(element_type) -> Optional[Design]:
    """The wall situation the type's trim was built for, or None if the type has no trim yet."""
    if element_type is None:
        return None
    pset = _pset(element_type, PSET)
    if pset.get("Väggtjocklek") is None or pset.get("Inset") is None or not _pset(element_type, TRIM_PSET):
        return None
    side = pset.get("Rumssida") if pset.get("Rumssida") in (ROOM_BACK, ROOM_FRONT) else ROOM_BACK
    return Design(float(pset["Väggtjocklek"]), float(pset["Inset"]), side, switches(element_type))


def has_trim(element_type) -> bool:
    return design(element_type) is not None


def family(element_type) -> str:
    return _pset(element_type, TRIM_PSET).get("Family") or element_type.GlobalId


def family_index(file: ifcopenshell.file) -> dict[str, list]:
    index: dict[str, list] = {}
    for element_type in file.by_type("IfcWindowType"):
        index.setdefault(family(element_type), []).append(element_type)
    for members in index.values():
        members.sort(key=lambda t: (t.Name or "", t.id()))
    return index


# ---------------------------------------------------------------------------------------------------------------
# Measuring a window in its wall
# ---------------------------------------------------------------------------------------------------------------


def host_wall(window) -> Optional[ifcopenshell.entity_instance]:
    for rel in getattr(window, "FillsVoids", None) or ():
        for voids in rel.RelatingOpeningElement.VoidsElements:
            return voids.RelatingBuildingElement
    return None


def layer_faces(window, wall) -> Optional[tuple[float, float]]:
    """(y of the face where the wall's FIRST material layer is, y of the face of its LAST layer) in the window's
    local axes (project units), from the wall's layer set usage. None: no AXIS2 usage, or not parallel."""
    usage = ifcopenshell.util.element.get_material(wall, should_skip_usage=False)
    if not usage or not usage.is_a("IfcMaterialLayerSetUsage") or usage.LayerSetDirection != "AXIS2":
        return None
    thickness = sum(layer.LayerThickness or 0.0 for layer in usage.ForLayerSet.MaterialLayers)
    offset = usage.OffsetFromReferenceLine or 0.0
    far = offset + (thickness if usage.DirectionSense == "POSITIVE" else -thickness)
    m_wall = ifcopenshell.util.placement.get_placement(wall.ObjectPlacement)
    m_window = ifcopenshell.util.placement.get_placement(window.ObjectPlacement)
    rel = np.linalg.inv(m_window) @ m_wall
    if abs(rel[1, 1]) < 0.999:  # the window is not parallel to the wall
        return None
    first, last = (float((rel @ np.array([0.0, y, 0.0, 1.0]))[1]) for y in (offset, far))
    return first, last


def wall_faces(window, wall) -> Optional[tuple[float, float]]:
    """The wall's two faces as y values in the window's local axes (project units), from its layer set usage."""
    faces = layer_faces(window, wall)
    if faces is None:
        return None
    return min(faces), max(faces)


@dataclass
class Measured:
    thickness: float  # project units
    inset: float
    faces: tuple[float, float]
    karm: tuple[float, float]


def measure(window) -> tuple[Optional[Measured], str]:
    """Wall thickness and Inset of a window as it sits now. Inset as fill_inset defines it: from the wall face the
    window faces (its -Y side) to the karm front."""
    wall = host_wall(window)
    if wall is None:
        return None, "it is not in a wall"
    faces = wall_faces(window, wall)
    if faces is None:
        return None, "its wall has no layers, or the window is not parallel to it"
    k = karm(ifcopenshell.util.element.get_type(window))
    if k is None:
        return None, "its frame is unknown"
    return Measured(faces[1] - faces[0], k[0] - faces[0], faces, k), ""


def _close(file, a: float, b: float) -> bool:
    return abs(to_mm(file, a) - to_mm(file, b)) <= TOLERANCE_MM + 1e-6


def mm_text(file, value: float) -> str:
    """404.5 -> '404.5', 50.0 -> '50' (wall build-ups often end in half millimetres)."""
    return f"{to_mm(file, value):.1f}".removesuffix(".0")


FACADE_SIDE_TEXT = "the trim is on the façade side"


@dataclass
class Fit:
    window: Any
    element_type: Any
    status: str  # fit, mismatch, wrong_side, cant_check, no_trim, no_type, unsupported
    measured: Optional[Measured] = None
    design: Optional[Design] = None
    reason: str = ""
    variant: Any = None  # an existing type of the family that fits (wall, Inset and room side), or None
    side: Optional[str] = None  # the room side the window really has, when it can be told (see room_side)
    side_source: str = ""  # "rum" (door/window data), "vägg" (the wall's layers) or "" (unknown)

    @property
    def side_wrong(self) -> bool:
        """The type's trim faces the façade: the room is known to be on the other side."""
        return self.side is not None and self.design is not None and self.side != self.design.side

    @property
    def target_side(self) -> str:
        """The room side a fitting variant must have: the real one when known, else the type's."""
        return self.side or (self.design.side if self.design is not None else ROOM_BACK)

    def lines(self) -> list[str]:
        """The status as short lines (the panel is narrow); text() joins them."""
        file = self.window.file
        name = self.element_type.Name if self.element_type is not None else ""
        if self.status == "fit":
            return ["Fits the wall"]
        if self.status == "wrong_side":
            # two lines: in one, the narrow panel cut the middle of the text (re-review 2026-12-17); text() is unchanged
            return ["Does not fit the wall:", FACADE_SIDE_TEXT]
        if self.status == "mismatch":
            m, d = self.measured, self.design
            out = [
                f"Does not fit the wall: wall {mm_text(file, m.thickness)}, Inset {mm_text(file, m.inset)}",
                f"Type {name}",
                f"is made for wall {mm_text(file, d.thickness)}, Inset {mm_text(file, d.inset)}",
            ]
            if self.side_wrong:
                out.append(f"and {FACADE_SIDE_TEXT}")
            return out
        if self.status == "cant_check":
            return [f"Cannot be checked: {self.reason}"]
        if self.status == "no_trim":
            return [f"Type {name} has no window trim yet"]
        if self.status == "unsupported":
            return ["Window trim in the type needs IFC4"]
        return ["The window has no type"]

    def text(self) -> str:
        lines = self.lines()
        if self.status == "mismatch":
            head, *rest = lines
            return f"{head}. " + " ".join(rest)
        return " ".join(lines)


def check(window, index: Optional[dict] = None, cache: Optional[dict] = None) -> Fit:
    """Does the window fit its type's trim: wall thickness, Inset and, when it can be told, the room side.
    cache: a dict shared between calls of one run (room outlines)."""
    element_type = ifcopenshell.util.element.get_type(window)
    if element_type is None:
        return Fit(window, None, "no_type")
    if not supported(window.file):
        return Fit(window, element_type, "unsupported")
    wanted = design(element_type)
    if wanted is None:
        return Fit(window, element_type, "no_trim")
    measured, reason = measure(window)
    if measured is None:
        return Fit(window, element_type, "cant_check", design=wanted, reason=reason)
    file = window.file
    side, source = room_side(window, measured, cache)
    fit = Fit(window, element_type, "fit", measured, wanted, side=side, side_source=source)
    size_ok = _close(file, measured.thickness, wanted.thickness) and _close(file, measured.inset, wanted.inset)
    if size_ok and not fit.side_wrong:
        return fit
    fit.status = "mismatch" if not size_ok else "wrong_side"
    fit.variant = find_variant(element_type, measured.thickness, measured.inset, fit.target_side, index=index)
    return fit


MISFITS = ("mismatch", "wrong_side")


def mismatches(file: ifcopenshell.file, windows=None, tick: Optional[Callable[[int], None]] = None) -> list[Fit]:
    """Windows of trimmed types that do not fit their wall (thickness, Inset or room side). Only types with trim are looked at, so foreign models
    (and IFC2X3) are never flagged."""
    if not supported(file):
        return []
    trimmed = {t.id() for t in file.by_type("IfcWindowType") if _pset(t, TRIM_PSET)}
    if not trimmed:
        return []
    index = family_index(file)
    cache: dict = {}
    out = []
    for counter, window in enumerate(file.by_type("IfcWindow") if windows is None else windows, 1):
        if tick is not None:
            tick(counter)
        element_type = ifcopenshell.util.element.get_type(window)
        if element_type is None or element_type.id() not in trimmed:
            continue
        fit = check(window, index, cache)
        if fit.status in MISFITS:
            out.append(fit)
    return out


# ---------------------------------------------------------------------------------------------------------------
# Variants: finding and naming
# ---------------------------------------------------------------------------------------------------------------


def find_variant(element_type, thickness: float, inset: float, side: str, wanted_switches=None, index=None):
    """The first type (by name) of the family that fits this wall situation, or None."""
    file = element_type.file
    members = (index or family_index(file)).get(family(element_type)) or [element_type]
    wanted_switches = wanted_switches or switches(element_type)
    data = _pset(element_type, "BBIM_Window").get("Data")
    for candidate in members:
        d = design(candidate)
        if d is None or d.side != side or d.switches != wanted_switches:
            continue
        if _pset(candidate, "BBIM_Window").get("Data") != data:
            continue
        if _close(file, d.thickness, thickness) and _close(file, d.inset, inset):
            return candidate
    return None


_SUFFIX = re.compile(r"^(.*)-(\d+)$")


def _split_name(name: str) -> tuple[str, str]:
    parts = (name or "").split(" ", 1)
    return parts[0], parts[1] if len(parts) > 1 else ""


def base_littera(element_type, index=None) -> str:
    """The littera without a variant suffix: from the family's first type. 'YGP10-1' -> 'YGP10', 'FO05' -> 'FO05'."""
    file = element_type.file
    family_id = family(element_type)
    try:
        first = file.by_guid(family_id)
    except RuntimeError:
        first = None
    word, _ = _split_name((first or element_type).Name or "")
    match = _SUFFIX.match(word)
    if match and match.group(2) == "1":
        return match.group(1)
    if first is None and match:
        return match.group(1)
    return word


# The project library files whose variant numbers a new project variant must not reuse (review L4). operator.py sets
# it to Bonsai's loaded Project Library plus "Bonsai Library*.ifc" in Bonsai's data folder 'libraries'; headless
# callers may set it themselves. A function, so the files are only read when a name is proposed.
LIBRARY_FILES: Optional[Callable[[], list]] = None
# How many wall variants each library window family has (Library/build/arch_lib_10_window_variants.py: YVB01-05).
LIBRARY_WALL_VARIANTS = 5


def _number_of(word: str, base: str) -> Optional[int]:
    if word == base:
        return 1
    if word.startswith(base + "-") and word[len(base) + 1 :].isdigit():
        return int(word[len(base) + 1 :])
    return None


def used_numbers(element_type, base: str, index=None, library_files=None) -> set[int]:
    """Variant numbers already used for this littera: by the family in the project, by any project window type
    with the same littera, and by the same family in the project library files (L4: FO05-2 in Bonsai Library is
    made for YVB02, so a project variant for another wall must not also be called FO05-2)."""
    file = element_type.file
    family_id = family(element_type)
    used = {1}
    members = list((index or family_index(file)).get(family_id) or [element_type])
    candidates = members + list(file.by_type("IfcWindowType"))
    for lib in library_files if library_files is not None else _library_files():
        try:
            candidates += [t for t in lib.by_type("IfcWindowType") if family(t) == family_id]
        except Exception:
            continue
    for candidate in candidates:
        number = _number_of(_split_name(candidate.Name or "")[0], base)
        if number is not None:
            used.add(number)
    # A family that came from the A-Sidan library keeps the library's wall variants (-1 .. -5 = YVB01 .. YVB05)
    # reserved even when the library file is not at hand, so a project variant never takes a name that means
    # another wall in the library (review L4, option a).
    try:
        first = file.by_guid(family_id)
    except RuntimeError:
        first = None
    if any(_pset(t, "EPset_ASidanLibrary") for t in (first, element_type) if t is not None):
        used.update(range(1, LIBRARY_WALL_VARIANTS + 1))
    return used


def _library_files() -> list:
    if LIBRARY_FILES is None:
        return []
    try:
        return [f for f in LIBRARY_FILES() or () if f is not None]
    except Exception as error:  # a name proposal must never fail on a library file
        print(f"Window trim: project library not read ({error!r})")
        return []


def propose_name(element_type, index=None, library_files=None) -> str:
    """Martin's littera rule: <base>-<n> <rest>, n = highest number used + 1 (no suffix counts as 1). Used numbers:
    see used_numbers (the family in the project and in the project library, and the same littera in the project)."""
    file = element_type.file
    index = index or family_index(file)
    base = base_littera(element_type, index)
    _, rest = _split_name(element_type.Name or "")
    used = used_numbers(element_type, base, index, library_files)
    taken = {t.Name for t in file.by_type("IfcWindowType")}
    n = max(used) + 1
    while True:
        name = f"{base}-{n} {rest}".strip()
        if name not in taken:
            return name
        n += 1


# ---------------------------------------------------------------------------------------------------------------
# Geometry of the trim (same rules as the 12-11 reveal_trim.shapes)
# ---------------------------------------------------------------------------------------------------------------


def extrusions(
    width: float, height: float, karm_y: tuple, wall_y: tuple, room_sign: float, flags: dict, d: dict
) -> dict[str, list]:
    """Per part: [(axis, polygon, (start, end))]. Axis "Z": polygon in (x, y); axis "X": polygon in (y, z)."""
    W, H = width, height
    k0, k1 = karm_y
    w0, w1 = wall_y
    s = room_sign  # +1: the room is towards +y
    ki, ke = (k0, k1) if s < 0 else (k1, k0)  # karm face to the room / to the façade
    wi, we = (w0, w1) if s < 0 else (w1, w0)
    so = -s
    out: dict[str, list] = {}

    def box(x0, x1, y0, y1, z0, z1):
        return ("Z", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], (z0, z1))

    has_bank = flags["Fönsterbänk"]
    has_foder = flags["Foder"]
    z_sill = d["bank_t"] if has_bank else 0.0
    if has_bank:
        ear = d["foder_w"] + d["bank_ear_past_foder"] if has_foder else d["bank_ear"]
        front = wi + s * d["bank_overhang"]
        polygon = [(0, ki), (W, ki), (W, wi), (W + ear, wi), (W + ear, front), (-ear, front), (-ear, wi), (0, wi)]
        out["Fönsterbänk"] = [("Z", polygon, (0.0, d["bank_t"]))]
    if flags["Smygbrädor"] and abs(wi - ki) > 1e-9:
        t = d["smyg_t"]
        out["Smygbräda"] = [
            box(0, t, wi, ki, z_sill, H - t),
            box(W - t, W, wi, ki, z_sill, H - t),
            box(0, W, wi, ki, H - t, H),
        ]
    if has_foder:
        fw, ft = d["foder_w"], d["foder_t"]
        y_out = wi + s * ft
        parts = [
            box(-fw, 0, wi, y_out, z_sill, H + fw),
            box(W, W + fw, wi, y_out, z_sill, H + fw),
            box(-fw, W + fw, wi, y_out, H, H + fw),
        ]
        if not has_bank:
            parts.append(box(-fw, W + fw, wi, y_out, -fw, 0))
        out["Fönsterfoder"] = parts
    t = d["bleck_t"]
    if flags["Fönsterbleck"]:
        tip = we + so * d["bleck_overhang"]
        out["Fönsterbleck"] = [
            (
                "X",
                [
                    (ke, 0.0),
                    (tip, -d["bleck_fall"]),
                    (tip, -d["bleck_fall"] - d["bleck_drip"]),
                    (tip - so * t, -d["bleck_fall"] - d["bleck_drip"]),
                    (tip - so * t, -d["bleck_fall"] - t),
                    (ke, -t),
                ],
                (0.0, W),
            )
        ]
    if flags["Droppbleck"]:
        tip = we + so * d["dropp_overhang"]
        out["Droppbleck"] = [
            (
                "X",
                [
                    (ke, H),
                    (tip, H),
                    (tip, H - d["dropp_drip"]),
                    (tip - so * t, H - d["dropp_drip"]),
                    (tip - so * t, H - t),
                    (ke, H - t),
                ],
                (0.0, W),
            )
        ]
    return out


def lengths(width: float, height: float, flags: dict, d: dict, parts: dict) -> dict[str, float]:
    """Running lengths per window, project units, for the parts present."""
    W, H = width, height
    has_bank, has_foder = "Fönsterbänk" in parts, "Fönsterfoder" in parts
    z_sill = d["bank_t"] if has_bank else 0.0
    out = {}
    if has_bank:
        ear = d["foder_w"] + d["bank_ear_past_foder"] if flags["Foder"] else d["bank_ear"]
        out["Fönsterbänk"] = W + 2 * ear
    if "Smygbräda" in parts:
        out["Smygbräda"] = 2 * (H - d["smyg_t"] - z_sill) + W
    if has_foder:
        fw = d["foder_w"]
        out["Fönsterfoder"] = 2 * (H + fw - z_sill) + (W + 2 * fw) * (1 if has_bank else 2)
    if "Fönsterbleck" in parts:
        out["Fönsterbleck"] = W
    if "Droppbleck" in parts:
        out["Droppbleck"] = W
    return out


# ---------------------------------------------------------------------------------------------------------------
# Materials and styles
# ---------------------------------------------------------------------------------------------------------------


def _material_style(material):
    file = material.file
    style = ifcopenshell.util.representation.get_material_style(material, body_context(file))
    if style is not None:
        return style
    for definition in material.HasRepresentation or ():
        for styled_rep in definition.Representations:
            for item in styled_rep.Items:
                for style in item.Styles:
                    if style.is_a("IfcSurfaceStyle"):
                        return style
    return None


def part_material(file: ifcopenshell.file, part: str):
    spec = PARTS[part]
    for material in file.by_type("IfcMaterial"):
        if material.Name == spec["material"]:
            if _material_style(material) is None:
                _add_style(file, material, spec)
            return material
    material = ifcopenshell.api.material.add_material(file, name=spec["material"])
    _add_style(file, material, spec)
    return material


def _add_style(file, material, spec) -> None:
    style = ifcopenshell.api.style.add_style(file, name=spec["material"])
    r, g, b = spec["colour"]
    ifcopenshell.api.style.add_surface_style(
        file,
        style=style,
        ifc_class="IfcSurfaceStyleShading",
        attributes={"SurfaceColour": {"Name": None, "Red": r, "Green": g, "Blue": b}, "Transparency": 0.0},
    )
    context = body_context(file)
    if context is not None:
        ifcopenshell.api.style.assign_material_style(file, material=material, style=style, context=context)


def _constituent_materials(element_type) -> dict[str, Any]:
    material = ifcopenshell.util.element.get_material(element_type, should_inherit=False)
    if material is None or not material.is_a("IfcMaterialConstituentSet"):
        return {}
    return {c.Name: c.Material for c in material.MaterialConstituents or () if c.Material is not None}


def _style_aspect_items(element_type, rmap) -> None:
    """Style each Lining/Framing/Glazing item from its constituent's material (as Bonsai's window panel does)."""
    file = element_type.file
    by_name = _constituent_materials(element_type)
    for aspect in rmap.HasShapeAspects or ():
        if aspect.Name in PARTS or aspect.Name not in by_name:
            continue
        style = _material_style(by_name[aspect.Name])
        if style is None:
            continue
        for aspect_rep in aspect.ShapeRepresentations:
            for item in aspect_rep.Items:
                ifcopenshell.api.style.assign_item_style(file, item=item, style=style)


def _set_users(material) -> set:
    return {o for rel in material.AssociatedTo or () for o in rel.RelatedObjects}


def _sync_constituents(element_type, present: list[str]) -> str:
    """One constituent per present part, none for absent parts. Only for types that already have a constituent
    set (Bonsai windows do); a type with a single material or none is left alone (its items are styled anyway)."""
    file = element_type.file
    material = ifcopenshell.util.element.get_material(element_type, should_inherit=False)
    if material is None or not material.is_a("IfcMaterialConstituentSet"):
        return "no constituent set"
    have = {c.Name: c for c in material.MaterialConstituents or ()}
    add = [p for p in present if p not in have]
    remove = [c for name, c in have.items() if name in PARTS and name not in present]
    describe = [have[p] for p in present if p in have and have[p].Description != PARTS[p]["bip"]]
    if not add and not remove and not describe:
        return "unchanged"
    occurrences = set(ifcopenshell.util.element.get_types(element_type))
    users = _set_users(material) - {element_type}
    if users - occurrences:  # shared with other types: this type gets its own copy
        new = ifcopenshell.api.material.copy_material(file, material=material)
        own = [element_type] + [o for o in users if o in occurrences]
        ifcopenshell.api.material.unassign_material(file, products=own)
        ifcopenshell.api.material.assign_material(file, products=own, material=new)
        material = new
        have = {c.Name: c for c in material.MaterialConstituents or ()}
        remove = [c for name, c in have.items() if name in PARTS and name not in present]
    for constituent in remove:
        ifcopenshell.api.material.remove_constituent(file, constituent=constituent)
    for part in present:
        constituent = have.get(part)
        if constituent is None:
            constituent = ifcopenshell.api.material.add_constituent(
                file, constituent_set=material, material=part_material(file, part), name=part
            )
        constituent.Description = PARTS[part]["bip"]
    return "updated"


# ---------------------------------------------------------------------------------------------------------------
# Shape aspects of a map
# ---------------------------------------------------------------------------------------------------------------


def _aspect_items(rmap, names) -> list:
    out = []
    for aspect in getattr(rmap, "HasShapeAspects", None) or ():  # IFC2X3 maps have no shape aspects
        if aspect.Name in names:
            for aspect_rep in aspect.ShapeRepresentations:
                out.extend(aspect_rep.Items)
    return out


def trim_parts_present(element_type) -> set[str]:
    rmap = body_map(element_type)
    if rmap is None:
        return set()
    body_items = set(rmap.MappedRepresentation.Items)
    return {
        aspect.Name
        for aspect in rmap.HasShapeAspects or ()
        if aspect.Name in PARTS and any(i in body_items for ar in aspect.ShapeRepresentations for i in ar.Items)
    }


def _remove_aspect(file, aspect) -> list:
    items = [i for ar in aspect.ShapeRepresentations for i in ar.Items]
    for aspect_rep in list(aspect.ShapeRepresentations):
        file.remove(aspect_rep)
    file.remove(aspect)
    return items


def _strip_trim(rmap) -> None:
    """Take the trim parts out of a body map (items, aspects, styles)."""
    file = rmap.file
    rep = rmap.MappedRepresentation
    removed = []
    for aspect in list(rmap.HasShapeAspects or ()):
        if aspect.Name in PARTS:
            removed.extend(_remove_aspect(file, aspect))
    removed = list(dict.fromkeys(removed))
    if removed:
        gone = set(removed)
        rep.Items = [i for i in rep.Items if i not in gone]
        _remove_items(file, removed)


def _prune_aspects(rmap) -> None:
    """Shape aspects may only name items of the map's own body (upstream's regeneration leaves stale ones)."""
    file = rmap.file
    rep = rmap.MappedRepresentation
    body_items = set(rep.Items)
    stale = []
    for aspect in list(rmap.HasShapeAspects or ()):
        for aspect_rep in list(aspect.ShapeRepresentations):
            if aspect_rep.ContextOfItems != rep.ContextOfItems:
                continue
            keep = [i for i in aspect_rep.Items if i in body_items]
            stale.extend(i for i in aspect_rep.Items if i not in body_items)
            if keep:
                if len(keep) != len(aspect_rep.Items):
                    aspect_rep.Items = keep
            else:
                file.remove(aspect_rep)
        if not aspect.ShapeRepresentations:
            file.remove(aspect)
    _remove_items(file, list(dict.fromkeys(stale)))


# ---------------------------------------------------------------------------------------------------------------
# Regenerating a parametric window type's own shape (as Bonsai's window panel does, with clean aspects)
# ---------------------------------------------------------------------------------------------------------------

_LINING_KEYS = {
    "lining_depth": "LiningDepth",
    "lining_thickness": "LiningThickness",
    "lining_offset": "LiningOffset",
    "lining_to_panel_offset_x": "LiningToPanelOffsetX",
    "lining_to_panel_offset_y": "LiningToPanelOffsetY",
    "mullion_thickness": "MullionThickness",
    "first_mullion_offset": "FirstMullionOffset",
    "second_mullion_offset": "SecondMullionOffset",
    "transom_thickness": "TransomThickness",
    "first_transom_offset": "FirstTransomOffset",
    "second_transom_offset": "SecondTransomOffset",
}
# Bonsai's BIMWindowProperties defaults (metres), for keys an older BBIM_Window Data may lack
_LINING_DEFAULTS_M = {
    "lining_depth": 0.05,
    "lining_thickness": 0.05,
    "lining_offset": 0.05,
    "lining_to_panel_offset_x": 0.025,
    "lining_to_panel_offset_y": 0.025,
    "mullion_thickness": 0.05,
    "first_mullion_offset": 0.3,
    "second_mullion_offset": 0.45,
    "transom_thickness": 0.05,
    "first_transom_offset": 0.3,
    "second_transom_offset": 0.6,
}


def representation_data(file: ifcopenshell.file, data: dict) -> dict:
    """BBIM_Window Data (project units) -> the keyword arguments of add_window_representation, as window.py builds
    them from the window panel's properties."""
    k = 1.0 / unit_scale(file)
    lining = data.get("lining_properties") or {}
    partition = data.get("window_type") or "SINGLE_PANEL"
    panels = {"SINGLE": 1, "DOUBLE": 2, "TRIPLE": 3}.get(partition.split("_")[0], 1)
    panel_props = data.get("panel_properties") or {}
    depth = panel_props.get("frame_depth") or [0.035 * k] * 3
    thickness = panel_props.get("frame_thickness") or [0.035 * k] * 3
    return {
        "partition_type": partition,
        "overall_height": float(data["overall_height"]),
        "overall_width": float(data["overall_width"]),
        "arch_rise": float(data.get("arch_rise") or 0.0),
        "lining_properties": {
            camel: float(lining[snake]) if lining.get(snake) is not None else _LINING_DEFAULTS_M[snake] * k
            for snake, camel in _LINING_KEYS.items()
        },
        "panel_properties": [
            {"FrameDepth": float(depth[i]), "FrameThickness": float(thickness[i])} for i in range(panels)
        ],
    }


def _swap_map_representation(rmap, new) -> None:
    file = rmap.file
    old = rmap.MappedRepresentation
    for inverse in file.get_inverse(old):
        ifcopenshell.util.element.replace_attribute(inverse, old, new)
    ifcopenshell.api.geometry.remove_representation(file, representation=old)


def regenerate(element_type) -> None:
    """Rebuild the type's elevation, body and plan symbol from its BBIM_Window data. The body gets fresh
    Lining/Framing/Glazing shape aspects (the library's were stale) and no trim."""
    from bonsai.bim.module.model import window_arch, window_leaves, window_plan  # pure ifcopenshell

    file = element_type.file
    data = parametric_data(element_type)
    if data is None:
        raise TrimError(f"{element_type.Name} is not a Bonsai parametric window")
    rep_data = representation_data(file, data)
    profile = ifcopenshell.util.representation.get_context(file, "Model", "Profile", "ELEVATION_VIEW")
    body = body_context(file)
    plan = plan_context(file)
    if (rmap := _map_in(element_type, profile)) is not None:
        new = window_arch.add_window_representation(file, context=profile, **rep_data)
        _swap_map_representation(rmap, new)
    rmap = _map_in(element_type, body)
    if rmap is not None:
        stale = []
        for aspect in list(rmap.HasShapeAspects or ()):
            stale.extend(_remove_aspect(file, aspect))
        in_body = set(rmap.MappedRepresentation.Items)  # removed with the old body below
        stale = [i for i in dict.fromkeys(stale) if i not in in_body]
        new = window_arch.add_window_representation(file, context=body, part_of_product=rmap, **rep_data)
        _swap_map_representation(rmap, new)
        _remove_items(file, stale)
        _style_aspect_items(element_type, rmap)
    if (rmap := _map_in(element_type, plan)) is not None:
        new = window_plan.representation(file, plan, {**rep_data, "opening": window_leaves.read(data)})
        _swap_map_representation(rmap, new)


# ---------------------------------------------------------------------------------------------------------------
# Building the trim into a type
# ---------------------------------------------------------------------------------------------------------------


def _signature(element_type, thickness, inset, side, flags, width, height, karm_y) -> str:
    payload = {
        "data": _pset(element_type, "BBIM_Window").get("Data"),
        "switches": flags,
        "design": [round(to_mm(element_type.file, v), 1) for v in (thickness, inset)] + [side],
        "size": [round(to_mm(element_type.file, v), 1) for v in (width, height, *karm_y)],
        "dims": DIMS_MM,
        "version": VERSION,
    }
    return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]


def current_signature(element_type) -> Optional[str]:
    d = design(element_type)
    k, wh = karm(element_type), size(element_type)
    if d is None or k is None or wh is None:
        return None
    return _signature(element_type, d.thickness, d.inset, d.side, d.switches, wh[0], wh[1], k)


def _items_for(file, parts: dict) -> dict[str, list]:
    builder = ShapeBuilder(file)
    out = {}
    for part, extrusion_list in parts.items():
        items = []
        for axis, polygon, (start, end) in extrusion_list:
            profile = builder.profile(builder.polyline([(float(x), float(y)) for x, y in polygon], closed=True))
            if axis == "Z":
                items.append(builder.extrude(profile, end - start, position=V(0.0, 0.0, start)))
            else:
                items.append(
                    builder.extrude(profile, end - start, position=V(start, 0.0, 0.0), **builder.extrude_kwargs("X"))
                )
        out[part] = items
    return out


def _plan_outlines(file, parts: dict, width: float) -> list:
    builder = ShapeBuilder(file)
    lines = []
    for extrusion_list in parts.values():
        for axis, polygon, _ in extrusion_list:
            if axis == "Z":
                points = [(float(x), float(y)) for x, y in polygon]
            else:  # bleck: (y, z) profile along x 0..W -> its outline in plan
                ys = [float(y) for y, _z in polygon]
                points = [(0.0, min(ys)), (width, min(ys)), (width, max(ys)), (0.0, max(ys))]
            lines.append(builder.polyline(points, closed=True))
    return lines


def _sync_plan_sibling(element_type, parts: dict, width: float) -> None:
    """Plan/Body/USERDEFINED 'MedFönstertillbehör': the plan symbol plus the trim outlines (drawings only)."""
    file = element_type.file
    plan_map = _map_in(element_type, plan_context(file))
    existing = [_map_in(element_type, c) for c in trim_plan_contexts(file)]
    existing = [m for m in existing if m is not None]
    if plan_map is None:
        for rmap in existing:
            _remove_map(element_type, rmap)
        return
    context = trim_plan_context(file, create=True)
    if context is None:
        return
    symbol = plan_map.MappedRepresentation
    items = [ifcopenshell.util.element.copy_deep(file, i) for i in symbol.Items] + _plan_outlines(file, parts, width)
    new = file.createIfcShapeRepresentation(context, "Body", symbol.RepresentationType or "Curve2D", items)
    if existing:
        _swap_map_representation(existing[0], new)
        for rmap in existing[1:]:
            _remove_map(element_type, rmap)
    else:  # assign_representation on a type adds the map and maps it into every occurrence
        ifcopenshell.api.geometry.assign_representation(file, product=element_type, representation=new)


def _remove_map(element_type, rmap) -> None:
    file = element_type.file
    for occurrence in ifcopenshell.util.element.get_types(element_type):
        for rep in list(occurrence.Representation.Representations if occurrence.Representation else ()):
            if any(i.is_a("IfcMappedItem") and i.MappingSource == rmap for i in rep.Items):
                ifcopenshell.api.geometry.unassign_representation(file, product=occurrence, representation=rep)
                ifcopenshell.api.geometry.remove_representation(file, representation=rep)
    rep = rmap.MappedRepresentation
    element_type.RepresentationMaps = [m for m in element_type.RepresentationMaps if m != rmap] or None
    origin = rmap.MappingOrigin
    file.remove(rmap)
    ifcopenshell.api.geometry.remove_representation(file, representation=rep)
    if origin is not None and not file.get_total_inverses(origin):
        ifcopenshell.util.element.remove_deep2(file, origin)


def _sync_lining_properties(element_type) -> None:
    """IfcWindowLiningProperties on the type, a mirror of the karm in BBIM_Window (the geometry is the truth)."""
    data = parametric_data(element_type)
    if data is None or not element_type.is_a("IfcWindowType"):
        return
    file = element_type.file
    lining = data.get("lining_properties") or {}
    depth, thickness = lining.get("lining_depth"), lining.get("lining_thickness")
    if not depth or not thickness or depth <= 0 or thickness <= 0:
        return
    values = {
        "LiningDepth": float(depth),
        "LiningThickness": float(thickness),
        "LiningOffset": float(lining.get("lining_offset", 0.0) or 0.0),
        "LiningToPanelOffsetX": float(lining.get("lining_to_panel_offset_x", 0.0) or 0.0),
        "LiningToPanelOffsetY": float(lining.get("lining_to_panel_offset_y", 0.0) or 0.0),
    }
    found = next((p for p in element_type.HasPropertySets or () if p.is_a("IfcWindowLiningProperties")), None)
    if found is None:
        found = file.create_entity("IfcWindowLiningProperties", GlobalId=ifcopenshell.guid.new(), Name="Karm")
        element_type.HasPropertySets = tuple(element_type.HasPropertySets or ()) + (found,)
    for key, value in values.items():
        setattr(found, key, value)
    element_type.ParameterTakesPrecedence = False


def _sync_quantities(element_type, part_lengths: dict) -> None:
    file = element_type.file
    qto = next((p for p in element_type.HasPropertySets or () if p.is_a("IfcElementQuantity") and p.Name == QTO), None)
    if not part_lengths:
        if qto is not None:
            ifcopenshell.api.pset.remove_pset(file, product=element_type, pset=qto)
        return
    if qto is None:
        qto = ifcopenshell.api.pset.add_qto(file, product=element_type, name=QTO)
    old = list(qto.Quantities or ())
    qto.Quantities = [
        file.create_entity("IfcQuantityLength", Name=PARTS[part]["quantity"], LengthValue=float(value))
        for part, value in part_lengths.items()
    ]
    for quantity in old:
        file.remove(quantity)


def build(element_type, thickness: float, inset: float, side: str) -> dict[str, Any]:
    """Build (or rebuild) the trim into the type for a wall of this thickness and this Inset. Every window of the
    type changes with it. Returns {"parts": [...], "lengths": {...}}. Raises TrimError with a reason."""
    file = element_type.file
    if not supported(file):
        raise TrimError("Window trim in the type needs IFC4 (this file is IFC2X3)")
    rmap = body_map(element_type)
    if rmap is None:
        raise TrimError(f"{element_type.Name} has no 3D body (Model/Body)")
    if (parametric_data(element_type) or {}).get("arch_rise"):
        raise TrimError(f"{element_type.Name} has an arched top: trim is only made for straight windows")
    if is_parametric(element_type):
        regenerate(element_type)
        rmap = body_map(element_type)
    else:
        _strip_trim(rmap)
    _prune_aspects(rmap)
    k, wh = karm(element_type), size(element_type)
    if k is None or wh is None:
        raise TrimError(f"The frame or size of {element_type.Name} is unknown")
    width, height = wh
    flags = switches(element_type)
    d = dims(file)
    wall_y = (k[0] - inset, k[0] - inset + thickness)
    room_sign = 1.0 if side == ROOM_BACK else -1.0
    parts = extrusions(width, height, k, wall_y, room_sign, flags, d)
    rep = rmap.MappedRepresentation
    by_part = _items_for(file, parts)
    for part, items in by_part.items():
        rep.Items = tuple(rep.Items) + tuple(items)
        aspect = ifcopenshell.api.geometry.add_shape_aspect(
            file, part, items=items, representation=rep, part_of_product=rmap
        )
        aspect.Description = PARTS[part]["bip"]
        style = _material_style(part_material(file, part))
        if style is not None:
            for item in items:
                ifcopenshell.api.style.assign_item_style(file, item=item, style=style)
    present = list(parts)
    _sync_constituents(element_type, present)
    _sync_plan_sibling(element_type, parts, width)
    _edit_pset(
        element_type,
        PSET,
        {
            **flags,
            "Väggtjocklek": file.create_entity("IfcLengthMeasure", round(thickness, 6)),
            "Inset": file.create_entity("IfcLengthMeasure", round(inset, 6)),
            "Rumssida": side,
        },
    )
    if not _pset(element_type, TRIM_PSET).get("Family"):
        family_id = element_type.GlobalId
    else:
        family_id = _pset(element_type, TRIM_PSET)["Family"]
    _edit_pset(
        element_type,
        TRIM_PSET,
        {
            "Family": family_id,
            "Signature": _signature(element_type, thickness, inset, side, flags, width, height, k),
            "Version": VERSION,
        },
    )
    if element_type.is_a("IfcWindowType"):
        _edit_pset(
            element_type,
            "Pset_WindowCommon",
            {"HasSillInternal": "Fönsterbänk" in parts, "HasSillExternal": "Fönsterbleck" in parts},
        )
    _sync_lining_properties(element_type)
    part_lengths = lengths(width, height, flags, d, parts)
    _sync_quantities(element_type, part_lengths)
    return {"parts": present, "lengths": part_lengths}


def rebuild(element_type) -> dict[str, Any]:
    """Build the type's trim again for its stored design values (after a switch or a window panel edit)."""
    d = design(element_type)
    if d is None:
        raise TrimError(f"{element_type.Name} has no window trim")
    return build(element_type, d.thickness, d.inset, d.side)


def set_switch(element_type, switch: str, value: bool) -> None:
    if switch not in SWITCHES:
        raise TrimError(f"Unknown part {switch}")
    _edit_pset(element_type, PSET, {switch: bool(value)})


def stale_reason(element_type) -> Optional[str]:
    """Why the type's trim no longer matches its inputs, or None. 'handmade' for a type whose shape was edited by
    hand (its trim is no longer generated)."""
    d = design(element_type)
    if d is None:
        return None
    if parametric_data(element_type) is not None and not is_parametric(element_type):
        return "handmade"
    present = trim_parts_present(element_type)
    expected = set(extrusions_for(element_type, d))
    if present != expected:
        return "the trim is missing from the window's shape (the window was regenerated)"
    stored = _pset(element_type, TRIM_PSET).get("Signature")
    if stored != current_signature(element_type):
        return "the window's size or part switches changed since the trim was built"
    return None


def extrusions_for(element_type, d: Design) -> dict:
    k, wh = karm(element_type), size(element_type)
    if k is None or wh is None:
        return {}
    wall_y = (k[0] - d.inset, k[0] - d.inset + d.thickness)
    return extrusions(
        wh[0], wh[1], k, wall_y, 1.0 if d.side == ROOM_BACK else -1.0, d.switches, dims(element_type.file)
    )


# ---------------------------------------------------------------------------------------------------------------
# Variants
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class Hooks:
    """How to copy a type and assign windows. The defaults are pure IFC (headless); the operators pass Bonsai's
    own (bim.duplicate_type / core.type.assign_type) so Blender's objects follow."""

    copy_type: Optional[Callable[[Any, str], Any]] = None
    assign: Optional[Callable[[list, Any], None]] = None
    remove: Optional[Callable[[list], None]] = None


def _copy_type_ifc(element_type, name: str):
    file = element_type.file
    new = ifcopenshell.api.root.copy_class(file, product=element_type)
    new.Name = name
    if not new.RepresentationMaps:
        new.RepresentationMaps = [
            ifcopenshell.util.element.copy_deep(file, m, exclude=["IfcGeometricRepresentationContext"])
            for m in element_type.RepresentationMaps or ()
        ] or None
    return new


def _restore_aspects_and_styles(source, new) -> None:
    """A copied map has the same items in the same order, but no shape aspects or item styles (inverses)."""
    file = source.file
    for old_map, new_map in zip(source.RepresentationMaps or (), new.RepresentationMaps or ()):
        old_rep, new_rep = old_map.MappedRepresentation, new_map.MappedRepresentation
        if len(old_rep.Items) != len(new_rep.Items):
            continue
        item_map = dict(zip(old_rep.Items, new_rep.Items))
        if not new_map.HasShapeAspects:
            for aspect in old_map.HasShapeAspects or ():
                items = [item_map[i] for ar in aspect.ShapeRepresentations for i in ar.Items if i in item_map]
                if items:
                    new_aspect = ifcopenshell.api.geometry.add_shape_aspect(
                        file, aspect.Name, items=items, representation=new_rep, part_of_product=new_map
                    )
                    new_aspect.Description = aspect.Description
        for old_item, new_item in item_map.items():
            if new_item.StyledByItem:
                continue
            for styled in old_item.StyledByItem or ():
                file.createIfcStyledItem(new_item, styled.Styles, styled.Name)


def assign_windows(windows: list, element_type, hooks: Optional[Hooks] = None) -> None:
    if not windows:
        return
    if hooks and hooks.assign:
        hooks.assign(windows, element_type)
    else:
        ifcopenshell.api.type.assign_type(element_type.file, related_objects=windows, relating_type=element_type)


def create_variant(
    element_type,
    thickness: float,
    inset: float,
    side: str,
    name: Optional[str] = None,
    wanted_switches: Optional[dict] = None,
    hooks: Optional[Hooks] = None,
):
    """A copy of the type for another wall situation, with its own trim. The original is never renamed."""
    file = element_type.file
    if not supported(file):
        raise TrimError("Window trim in the type needs IFC4 (this file is IFC2X3)")
    family_id = family(element_type)
    if not _pset(element_type, TRIM_PSET).get("Family"):
        _edit_pset(element_type, TRIM_PSET, {"Family": family_id})
    name = name or propose_name(element_type)
    new = hooks.copy_type(element_type, name) if hooks and hooks.copy_type else _copy_type_ifc(element_type, name)
    new.Name = name
    _restore_aspects_and_styles(element_type, new)
    _edit_pset(new, TRIM_PSET, {"Family": family_id})
    if wanted_switches:
        _edit_pset(new, PSET, dict(wanted_switches))
    build(new, thickness, inset, side)
    _relabel_variant(element_type, new, thickness, inset, side)
    return new


WALL_NOTE = " – för "  # the library's type Description: "<what it is> – för <wall> (vägg .. mm, karm .. mm in ...)"


def wall_note(file: ifcopenshell.file, thickness: float, inset: float, side: str, wall: str = "") -> str:
    """'för YVB02 Träregel 220 träpanel (vägg 364 mm, karm 50 mm in från fasaden)'. Inset is measured from the wall
    face the window faces (-Y): the façade when the room is behind (bak), the room face otherwise."""
    face = "fasaden" if side == ROOM_BACK else "rummet"
    wall_mm = f"{to_mm(file, thickness):.1f}".removesuffix(".0")
    numbers = f"vägg {wall_mm} mm, karm {to_mm(file, inset):.0f} mm in från {face}"
    return f"för {wall} ({numbers})" if wall else f"för {numbers}"


def _relabel_variant(source, new, thickness: float, inset: float, side: str) -> None:
    """A copied type keeps its source's Tag and Description. The Tag follows the new littera when it was the
    source's littera, and the Description always says the variant's own wall (L4: the wall thickness is in the
    Description, since the number alone does not tell the wall): a source's ' – för ...' note is replaced."""
    source_word, _ = _split_name(source.Name or "")
    new_word, _ = _split_name(new.Name or "")
    if source.Tag and source.Tag == source_word:
        new.Tag = new_word
    note = wall_note(new.file, thickness, inset, side)
    head = (source.Description or "").split(WALL_NOTE)[0].strip()
    new.Description = f"{head} – {note}" if head else note[0].upper() + note[1:]


def fit_windows(windows: list, hooks: Optional[Hooks] = None, names: Optional[dict] = None) -> dict[str, Any]:
    """Switch each window to a type of its family that fits its wall, making missing variants (proposed names, or
    names[(type id, T mm, I mm, side)]). A window whose trim faces the façade gets the variant with its real room
    side (the window itself is not moved; 'Vänd fönstret' is the other way). Block members and windows that can't be
    checked are skipped."""
    report = {"moved": 0, "created": [], "reused": [], "skipped": []}
    groups: dict[tuple, list] = {}
    cache: dict = {}
    for window in windows:
        fit = check(window, cache=cache)
        if fit.status not in MISFITS:
            if fit.status not in ("fit",):
                report["skipped"].append(f"{window.Name}: {fit.text()}")
            continue
        if is_block_member(window):
            report["skipped"].append(f"{window.Name}: part of a Block (change the Block's definition)")
            continue
        file = window.file
        key = (
            fit.element_type.id(),
            round(to_mm(file, fit.measured.thickness)),
            round(to_mm(file, fit.measured.inset)),
            fit.target_side,  # the real room side when it is known (a window turned the other way)
        )
        groups.setdefault(key, []).append(fit)
    for key, fits in groups.items():
        first = fits[0]
        side = first.target_side
        target = find_variant(first.element_type, first.measured.thickness, first.measured.inset, side)
        if target is None:
            name = (names or {}).get(key)
            target = create_variant(
                first.element_type, first.measured.thickness, first.measured.inset, side, name, hooks=hooks
            )
            report["created"].append(target.Name)
        elif target.Name not in report["reused"]:
            report["reused"].append(target.Name)
        assign_windows([f.window for f in fits], target, hooks)
        report["moved"] += len(fits)
    return report


def flip_side(windows: list, hooks: Optional[Hooks] = None) -> dict[str, Any]:
    """'Byt rumssida': move the windows to the variant with the room on the other side (made if missing)."""
    report = {"moved": 0, "created": [], "reused": [], "skipped": []}
    groups: dict[tuple, list] = {}
    for window in windows:
        element_type = ifcopenshell.util.element.get_type(window)
        d = design(element_type)
        if d is None:
            report["skipped"].append(f"{window.Name}: its type has no window trim")
            continue
        if is_block_member(window):
            report["skipped"].append(f"{window.Name}: part of a Block (change the Block's definition)")
            continue
        groups.setdefault((element_type.id(), d.thickness, d.inset, d.side), []).append(window)
    for (type_id, thickness, inset, side), members in groups.items():
        element_type = members[0].file.by_id(type_id)
        other = ROOM_FRONT if side == ROOM_BACK else ROOM_BACK
        target = find_variant(element_type, thickness, inset, other)
        if target is None:
            target = create_variant(element_type, thickness, inset, other, hooks=hooks)
            report["created"].append(target.Name)
        else:
            report["reused"].append(target.Name)
        assign_windows(members, target, hooks)
        report["moved"] += len(members)
    return report


# ---------------------------------------------------------------------------------------------------------------
# The room side: where the room is, seen from the window (review R2/L1/L2, 2026-12-17)
# ---------------------------------------------------------------------------------------------------------------
#
# A type's trim has a room side (Rumssida): smyg, bänk and foder there, bleck on the other side. A window that is
# turned the other way (placed from the inside face, R 180, Flip) has its trim on the façade. The real room side is
# found in this order, and only (1) and (2) are trusted enough to flag a window:
#   (1) door/window data (rooms tool, pset AS_Fönster): an outer-wall window has "Till rum" and no "Från rum"; the
#       side of the wall where that room's floor outline lies is the room side.
#   (2) the host wall's material layers: in an EXTERIOR wall (Pset_WallCommon.IsExternal TRUE, or, when that is not
#       set, a type littera starting with "YV" = yttervägg in A-Sidan's/BSAB's naming), the façade is the end of the
#       layer set whose layer reads as an outside finish (puts, fasad, panel, tegel, ytterskiva, plåt ...) and not as
#       an inside one (gips, gyproc, protect, glasroc, innerskiva, kakel ...). The layer set usage (offset, direction
#       sense) gives where the first and last layers are; the room is on the other face. Walls whose two ends read
#       alike (one-layer concrete, YKOS01) and interior walls (IV*) have no façade side: unknown.
#   (3) only for building a type's first trim, never for flagging: the deeper reveal is the room side, else +Y.

AS_WINDOW_PSET = "AS_Fönster"
EXTERIOR_WALL_NAME = re.compile(r"^\s*YV", re.IGNORECASE)
FACADE_WORDS = ("puts", "fasad", "panel", "tegel", "ytterskiva", "plåt", "utvändig", "klink", "skivfasad")
INTERIOR_WORDS = ("gips", "gyproc", "protect", "glasroc", "innerskiva", "kakel", "invändig", "våtrum")
ROOM_PROBES_MM = (150.0, 400.0, 800.0)  # how far outside each wall face the room is looked for


def is_exterior_wall(wall) -> bool:
    """IsExternal when it is set (on the wall or its type), else the A-Sidan littera rule YV* = yttervägg."""
    value = ifcopenshell.util.element.get_pset(wall, "Pset_WallCommon", "IsExternal")
    if isinstance(value, bool):
        return value
    wall_type = ifcopenshell.util.element.get_type(wall)
    names = [wall_type.Name if wall_type is not None else None, wall.Name]
    return any(EXTERIOR_WALL_NAME.match(n or "") for n in names)


def _layer_words(layer) -> str:
    material = layer.Material
    parts = [layer.Name, getattr(layer, "Category", None)]
    if material is not None:
        parts += [material.Name, getattr(material, "Category", None)]
    return " ".join(p for p in parts if p).lower()


def _finish_score(layer) -> int:
    """+1 reads as an outside finish, -1 as an inside one, 0 neither (or both)."""
    words = _layer_words(layer)
    return int(any(w in words for w in FACADE_WORDS)) - int(any(w in words for w in INTERIOR_WORDS))


def facade_end(wall) -> Optional[str]:
    """'first' or 'last': which end of the exterior wall's layer set is the façade; None when it can't be told."""
    if not is_exterior_wall(wall):
        return None
    usage = ifcopenshell.util.element.get_material(wall, should_skip_usage=False)
    if usage is None or not usage.is_a("IfcMaterialLayerSetUsage"):
        return None
    layers = [layer for layer in usage.ForLayerSet.MaterialLayers or () if (layer.LayerThickness or 0) > 0]
    if len(layers) < 2:
        return None
    first, last = _finish_score(layers[0]), _finish_score(layers[-1])
    if first == last:
        return None
    return "first" if first > last else "last"


def room_side_from_wall(window, wall=None) -> Optional[str]:
    """(2) The room side from the host wall's layers, or None."""
    wall = wall or host_wall(window)
    if wall is None:
        return None
    end = facade_end(wall)
    if end is None:
        return None
    faces = layer_faces(window, wall)
    if faces is None:
        return None
    facade_y, other_y = faces if end == "first" else (faces[1], faces[0])
    return ROOM_BACK if facade_y < other_y else ROOM_FRONT


def _room_outlines(file: ifcopenshell.file, number: str, storey, cache: Optional[dict]) -> list:
    key = ("room-outlines", number, storey.id() if storey is not None else 0)
    if cache is not None and key in cache:
        return cache[key]
    outlines = []
    try:
        from bonsai.bim.module.rooms import rooms_core as rc

        spaces = [s for s in file.by_type("IfcSpace") if (s.Name or "").strip() == number]
        if len(spaces) > 1 and storey is not None:
            spaces = [s for s in spaces if rc.get_storey(s) == storey] or spaces
        shapes = rc.build_shapes(file, spaces) if spaces else {}
        for space in spaces:
            if space.id() in shapes:
                outline = rc.footprint(shapes[space.id()])[0]
                if outline is not None and not outline.is_empty:
                    outlines.append(outline)
    except Exception as error:  # rooms are a hint only
        print(f"Window trim: room outline {number!r} not read ({error!r})")
    if cache is not None:
        cache[key] = outlines
    return outlines


def room_side_from_data(window, measured: Measured, cache: Optional[dict] = None) -> Optional[str]:
    """(1) The room side from the door/window data: an outer-wall window's 'Till rum' (no 'Från rum'), found on one
    side of the wall. None without that data or when the room is on neither or both sides."""
    data = _pset(window, AS_WINDOW_PSET)
    to_room = str(data.get("Till rum") or "").strip()
    from_room = str(data.get("Från rum") or "").strip()
    if not to_room or from_room:
        return None
    try:
        import shapely

        from bonsai.bim.module.rooms import rooms_core as rc

        storey = rc.get_storey(window)
    except Exception:
        return None
    outlines = _room_outlines(window.file, to_room, storey, cache)
    if not outlines:
        return None
    file = window.file
    scale = unit_scale(file)
    matrix = ifcopenshell.util.placement.get_placement(window.ObjectPlacement)
    wh = size(ifcopenshell.util.element.get_type(window)) or (0.0, 0.0)
    for distance_mm in ROOM_PROBES_MM:
        out = from_mm(file, distance_mm)
        hits = []
        for y in (measured.faces[0] - out, measured.faces[1] + out):
            point = matrix @ np.array([wh[0] / 2.0, y, 0.0, 1.0])
            p = shapely.Point(point[0] * scale, point[1] * scale)
            hits.append(any(o.contains(p) for o in outlines))
        if hits[0] != hits[1]:
            return ROOM_FRONT if hits[0] else ROOM_BACK
    return None


def room_side(window, measured: Measured, cache: Optional[dict] = None) -> tuple[Optional[str], str]:
    """(side, source): the window's real room side from (1) door/window data or (2) the wall's layers, or
    (None, '') when neither can tell. Never guesses: this is what a window is flagged on."""
    side = room_side_from_data(window, measured, cache)
    if side is not None:
        return side, "rooms"
    side = room_side_from_wall(window)
    if side is not None:
        return side, "wall"
    return None, ""


SIDE_SOURCE_TEXT = {"rooms": "from the door/window data", "wall": "from the wall's layers"}


def guess_side(window, measured: Measured, cache: Optional[dict] = None) -> tuple[str, str]:
    """(side, why) for building a type's trim: (1) door/window data, (2) the wall's layers, (3) the deeper reveal is
    the room side, else +Y."""
    side, source = room_side(window, measured, cache)
    if side is not None:
        return side, "from the door/window data (To room)" if source == "rooms" else "from the wall's layers"
    w0, w1 = measured.faces
    k0, k1 = measured.karm
    front_reveal, back_reveal = k0 - w0, w1 - k1
    if abs(to_mm(window.file, front_reveal - back_reveal)) > TOLERANCE_MM:
        return (ROOM_FRONT if front_reveal > back_reveal else ROOM_BACK), "the deeper reveal is the room side"
    return ROOM_BACK, "the window sits in the middle of the wall: room assumed behind (+Y); use Flip Room Side"


def add_trim_to_type(window, hooks: Optional[Hooks] = None, side: Optional[str] = None) -> dict[str, Any]:
    """'Lägg till tillbehör': give the window's type (which has none yet) trim for this window's wall."""
    element_type = ifcopenshell.util.element.get_type(window)
    if element_type is None:
        raise TrimError(f"{window.Name} has no type")
    if has_trim(element_type):
        raise TrimError(f"{element_type.Name} already has window trim")
    measured, reason = measure(window)
    if measured is None:
        raise TrimError(f"{window.Name}: {reason}")
    why = "chosen"
    if side is None:
        side, why = guess_side(window, measured)
    result = build(element_type, measured.thickness, measured.inset, side)
    result["side"], result["why"] = side, why
    return result


# ---------------------------------------------------------------------------------------------------------------
# Migration from the 12-11 per-window coverings
# ---------------------------------------------------------------------------------------------------------------


def legacy_coverings(file: ifcopenshell.file) -> list:
    """Coverings the 12-11 code generated (pset BBIM_RevealTrim with a known Kind)."""
    out = []
    for covering in file.by_type("IfcCovering"):
        link = _pset(covering, LEGACY_PSET)
        if link and link.get("Kind") in KIND_TO_PART:
            out.append(covering)
    return out


def _legacy_host(covering):
    file = covering.file
    for rel in getattr(covering, "CoversElements", None) or ():
        if rel.RelatingBuildingElement is not None:
            return rel.RelatingBuildingElement
    guid = _pset(covering, LEGACY_PSET).get("Host")
    if guid:
        try:
            return file.by_guid(guid)
        except RuntimeError:
            return None
    return None


def legacy_windows(file: ifcopenshell.file) -> dict[int, list]:
    """window id -> its old coverings (window id 0 = coverings whose window is gone)."""
    out: dict[int, list] = {}
    for covering in legacy_coverings(file):
        host = _legacy_host(covering)
        out.setdefault(host.id() if host is not None else 0, []).append(covering)
    return out


@dataclass
class MigrationReport:
    coverings_removed: int = 0
    covering_types_removed: int = 0
    relations_removed: int = 0
    types_kept: list = field(default_factory=list)
    variants: list = field(default_factory=list)  # (name, windows)
    windows_moved: int = 0
    windows_without_trim: list = field(default_factory=list)  # (window name, reason)
    drawings_updated: int = 0
    occurrence_psets_removed: int = 0
    # sections/elevations that hid the old trim objects: the trim is now part of the window, so they show it
    drawings_now_showing: list = field(default_factory=list)
    # windows whose old trim sat on the façade side (the old rule guessed wrong): the new trim is on the room side
    sides_corrected: list = field(default_factory=list)

    def lines(self) -> list[str]:
        out = [
            f"{self.coverings_removed} old trim objects removed ({self.covering_types_removed} trim types, "
            f"{self.relations_removed} relations).",
        ]
        if self.types_kept:
            out.append(f"Trim built into {len(self.types_kept)} types: " + ", ".join(self.types_kept[:12]))
        if self.variants:
            out.append(
                f"{len(self.variants)} new variants: " + ", ".join(f"{n} ({c} windows)" for n, c in self.variants)
            )
        if self.sides_corrected:
            out.append(
                f"{len(self.sides_corrected)} windows had their old trim on the façade side; it is now on the room "
                "side (from the door/window data or the wall's layers): " + ", ".join(self.sides_corrected[:12])
            )
        if self.windows_without_trim:
            out.append(f"{len(self.windows_without_trim)} windows got no trim:")
            out += [f"  {n}: {why}" for n, why in self.windows_without_trim[:20]]
        if self.drawings_updated:
            out.append(f"{self.drawings_updated} drawings keep their trim setting (AS_Ritning).")
        if self.drawings_now_showing:
            out.append(
                f"{len(self.drawings_now_showing)} sections/elevations hid the trim before and now show it (it is "
                "part of the window; only plans can hide it): " + ", ".join(self.drawings_now_showing[:12])
            )
        return out


def migrate(file: ifcopenshell.file, hooks: Optional[Hooks] = None) -> MigrationReport:
    """'Uppgradera fönstertillbehör': move the old per-window trim into the window types. Explicit only.

    IFC2X3: the old coverings are removed and nothing else changes. Windows whose type is not a Bonsai parametric
    window (foreign or handmade types): coverings removed, windows listed. Everything else: grouped by (type, wall
    thickness, Inset, room side, switches); the most used group keeps the type, the others get variants."""
    from bonsai.bim.module.model import reveal_trim  # the legacy reader

    report = MigrationReport()
    by_window = legacy_windows(file)
    groups: dict[int, dict[tuple, list]] = {}
    group_values: dict[tuple, tuple] = {}
    side_cache: dict = {}
    if supported(file):
        for window_id, coverings in by_window.items():
            if not window_id:
                continue
            window = file.by_id(window_id)
            element_type = ifcopenshell.util.element.get_type(window)
            if element_type is None or parametric_data(element_type) is None or not is_parametric(element_type):
                report.windows_without_trim.append(
                    (window.Name or f"#{window_id}", "its type is not a Bonsai parametric window (only removed)")
                )
                continue
            if has_trim(element_type):
                report.windows_without_trim.append((window.Name, f"{element_type.Name} already has trim"))
                continue
            measured, reason = measure(window)
            old = reveal_trim.compute(window)
            if measured is None or old is None:
                report.windows_without_trim.append((window.Name, reason or "its wall could not be read"))
                continue
            flags = {k: v for k, v in reveal_trim.settings(window).items() if k in SWITCHES}
            old_side = ROOM_BACK if old["room_sign"] > 0 else ROOM_FRONT
            # the real room side when it can be told (door/window data, the wall's layers); the old rule (deeper
            # reveal, InsidaFlip) only otherwise. Old trim that sat on the façade is corrected and reported.
            side = room_side(window, measured, side_cache)[0] or old_side
            if side != old_side:
                report.sides_corrected.append(window.Name or f"#{window_id}")
            key = (
                round(to_mm(file, measured.thickness)),
                round(to_mm(file, measured.inset)),
                side,
                tuple(sorted(flags.items())),
            )
            groups.setdefault(element_type.id(), {}).setdefault(key, []).append(window)
            group_values[(element_type.id(), key)] = (measured.thickness, measured.inset, side, flags)
    # 1. remove the old coverings first (their windows keep their types; the trim goes into the types below)
    all_coverings = [c for cs in by_window.values() for c in cs]
    covering_types = {ifcopenshell.util.element.get_type(c) for c in all_coverings} - {None}
    if hooks and hooks.remove:
        hooks.remove(all_coverings)
    else:
        for covering in all_coverings:
            ifcopenshell.api.root.remove_product(file, product=covering)
    report.coverings_removed = len(all_coverings)
    for covering_type in covering_types:
        if not ifcopenshell.util.element.get_types(covering_type):
            if hooks and hooks.remove:
                hooks.remove([covering_type])
            else:
                ifcopenshell.api.root.remove_product(file, product=covering_type)
            report.covering_types_removed += 1
    for rel in file.by_type("IfcRelCoversBldgElements"):
        if rel.RelatingBuildingElement is None or not rel.RelatedCoverings:
            file.remove(rel)
            report.relations_removed += 1
    # 2. occurrence-level switches are gone: an occurrence cannot hide part of its type's shape
    for window_id in by_window:
        if window_id:
            window = file.by_id(window_id)
            own = _pset(window, PSET)
            if own:
                ifcopenshell.api.pset.remove_pset(file, product=window, pset=file.by_id(own["id"]))
                report.occurrence_psets_removed += 1
    # 3. trim into the types: the most used group keeps the type
    for type_id, by_key in groups.items():
        element_type = file.by_id(type_id)
        ordered = sorted(by_key.items(), key=lambda kv: (-len(kv[1]), kv[0][:3]))
        first_key, first_windows = ordered[0]
        thickness, inset, side, flags = group_values[(type_id, first_key)]
        # copies first, from the clean type, then the type's own trim
        made = []
        for key, members in ordered[1:]:
            t_, i_, s_, f_ = group_values[(type_id, key)]
            variant = create_variant(element_type, t_, i_, s_, wanted_switches=f_, hooks=hooks)
            assign_windows(members, variant, hooks)
            made.append((variant.Name, len(members)))
            report.windows_moved += len(members)
        if flags != switches(element_type):
            _edit_pset(element_type, PSET, flags)
        build(element_type, thickness, inset, side)
        report.types_kept.append(element_type.Name)
        report.variants += made
    # 4. drawings keep their look
    report.drawings_updated = migrate_drawings(file, report.drawings_now_showing)
    return report


LEGACY_EXCLUDE_NAMES = ("Smygbräda", "Fönsterbänk", "Fönsterfoder", "Fönsterbleck", "Droppbleck")


def legacy_exclude_parts() -> list[str]:
    return [f'IfcCovering, Name="{name}"' for name in LEGACY_EXCLUDE_NAMES]


def migrate_drawings(file: ifcopenshell.file, now_showing: Optional[list] = None) -> int:
    """The old trim toggle wrote 'IfcCovering, Name=...' groups into EPset_Drawing.Exclude. Strip them and store the
    choice as AS_Ritning.VisaFönstertillbehör, so every plan keeps its look. Sections and elevations always show the
    trim now (it is in the window body); those that hid it are listed in now_showing."""
    from bonsai.bim.module.cad2 import drawing_trim  # pure ifcopenshell helpers

    changed = 0
    old = set(legacy_exclude_parts())
    for drawing in file.by_type("IfcAnnotation"):
        if drawing.ObjectType != "DRAWING":
            continue
        exclude = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "Exclude") or ""
        if exclude.lstrip().startswith("{"):
            continue  # a saved search: left alone
        parts = drawing_trim.split_exclude(exclude)
        hidden = all(p in parts for p in old)
        kept = [p for p in parts if p not in old]
        if hidden and now_showing is not None and not drawing_trim.is_plan(drawing):
            now_showing.append(drawing.Name or f"#{drawing.id()}")
        if kept != parts:
            pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing")
            ifcopenshell.api.pset.edit_pset(
                file, pset=file.by_id(pset["id"]), properties={"Exclude": " + ".join(kept) or None}
            )
        if _pset(drawing, drawing_trim.PSET).get(drawing_trim.PROP) is None:
            _edit_pset(drawing, drawing_trim.PSET, {drawing_trim.PROP: not hidden})
            changed += 1
    return changed


def mismatch_note(elements) -> Optional[str]:
    """Status-bar line after a re-host, Superglue or Inset change: never a pop-up, never a type change. Doors whose
    type's foder follows the wall are checked too (door_trim, 2026-12-17)."""
    elements = list(elements or ())
    from bonsai.bim.module.door_trim import logic as door_trim

    notes = [n for n in (_window_mismatch_note(elements), door_trim.mismatch_note(elements)) if n]
    return "; ".join(notes) or None


def _window_mismatch_note(elements) -> Optional[str]:
    windows = [e for e in elements if e is not None and e.is_a("IfcWindow")]
    if not windows:
        return None
    try:
        found = mismatches(windows[0].file, windows)
    except Exception as error:  # a note must never break the move
        print(f"Window trim check failed: {error!r}")
        return None
    if not found:
        return None
    n = len(found)
    return (
        f"{n} windows no longer fit their type (Window Trim panel / Model Check)"
        if n > 1
        else f"{found[0].window.Name} no longer fits its type (Window Trim panel / Model Check)"
    )
