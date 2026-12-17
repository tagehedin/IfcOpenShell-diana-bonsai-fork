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

"""LEGACY reader for the 12-11 window trim (diana-bonsai-fork). Nothing in here creates trim any more.

2026-12-11 to 2026-12-16 the fork generated smygbrädor, fönsterbänk, foder and bleck as one IfcCovering per part
per window (pset BBIM_RevealTrim {Kind, Host, Signature}), rebuilt on every save. Martin decided 2026-12-16 that
the trim belongs IN the window type, the IFC way (window_trim/logic.py). Save now generates nothing.

What stays here is what the upgrade (window_trim.logic.migrate, "Uppgradera fönstertillbehör") needs to read an
old model: the part kinds, each window's effective switches (type pset "Fönstertillbehör" overridden by the
occurrence's, incl. InsidaFlip) and its old room side (the deeper reveal is the room side).
"""

from __future__ import annotations

import json
from typing import Any

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.shape
import ifcopenshell.util.unit
import numpy as np

SETTINGS_PSET = "Fönstertillbehör"
LINK_PSET = "BBIM_RevealTrim"

# kind -> settings key, covering predefined/object type, type name (BIP code first), BIP data, material, colour
KINDS: dict[str, dict[str, Any]] = {
    "SB": {
        "setting": "Smygbrädor",
        "predefined": "USERDEFINED",
        "object_type": "Smygbräda",
        "type_name": "SB01 Smygbräda 12 MDF vitmålad",
        "bip": {"TypeDescription": "Smygbrädor", "BSABwr": "NSC.71"},
        "material": "Smygbräda MDF vitmålad",
        "colour": (0.94, 0.94, 0.92, 0.0),
    },
    "FB": {
        "setting": "Fönsterbänk",
        "predefined": "USERDEFINED",
        "object_type": "Fönsterbänk",
        "type_name": "FB01 Fönsterbänk 22 MDF vitmålad",
        "bip": {"TypeDescription": "Fönsterbänkar", "BSABwr": "NSC.72"},
        "material": "Fönsterbänk MDF vitmålad",
        "colour": (0.96, 0.96, 0.95, 0.0),
    },
    "FFD": {
        "setting": "Foder",
        "predefined": "MOLDING",
        "object_type": "Fönsterfoder",
        "type_name": "FFD01 Fönsterfoder 12x56 vitmålat",
        "bip": {"TypeDescription": "Fönsterfoder", "BSABwr": "NSC.71"},
        "material": "Foder vitmålat",
        "colour": (0.95, 0.95, 0.94, 0.0),
    },
    "FBL": {
        "setting": "Fönsterbleck",
        "predefined": "USERDEFINED",
        "object_type": "Fönsterbleck",
        "type_name": "Fönsterbleck plåt",
        "bip": {"TypeDescription": "Fönsterbleck"},
        "material": "Plåt fönsterbleck",
        "colour": (0.45, 0.47, 0.49, 0.0),
    },
    "DBL": {
        "setting": "Droppbleck",
        "predefined": "USERDEFINED",
        "object_type": "Droppbleck",
        "type_name": "Droppbleck plåt",
        "bip": {"TypeDescription": "Droppbleck"},
        "material": "Plåt fönsterbleck",
        "colour": (0.45, 0.47, 0.49, 0.0),
    },
}


def _scale(file: ifcopenshell.file) -> float:
    return ifcopenshell.util.unit.calculate_unit_scale(file)


def settings(window: ifcopenshell.entity_instance) -> dict[str, bool]:
    """Which parts this window gets: the type's pset Fönstertillbehör, overridden by the occurrence's."""
    out = {k["setting"]: True for k in KINDS.values()}
    out["InsidaFlip"] = False
    window_type = ifcopenshell.util.element.get_type(window)
    for source in (window_type, window):
        if source is None:
            continue
        pset = ifcopenshell.util.element.get_pset(source, SETTINGS_PSET) or {}
        for key in out:
            if isinstance(pset.get(key), bool):
                out[key] = pset[key]
    return out


def host_wall(window: ifcopenshell.entity_instance) -> ifcopenshell.entity_instance | None:
    for rel in getattr(window, "FillsVoids", None) or ():
        for voids in rel.RelatingOpeningElement.VoidsElements:
            return voids.RelatingBuildingElement
    return None


def _wall_faces(window: ifcopenshell.entity_instance, wall: ifcopenshell.entity_instance) -> tuple[float, float] | None:
    """The wall's two faces as y values in the window's local axes (project units), from the layer set usage."""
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
    faces = sorted(float((rel @ np.array([0.0, y, 0.0, 1.0]))[1]) for y in (offset, far))
    return faces[0], faces[1]


_KARM_CACHE: dict[int, tuple[float, float]] = {}


def _karm(window: ifcopenshell.entity_instance) -> tuple[float, float] | None:
    """(y0, y1) of the window's lining (karm) in its local axes."""
    window_type = ifcopenshell.util.element.get_type(window)
    if window_type is None:
        return None
    pset = ifcopenshell.util.element.get_pset(window_type, "BBIM_Window")
    if pset and pset.get("Data"):
        lining = json.loads(pset["Data"]).get("lining_properties", {})
        if "lining_depth" in lining:
            # BBIM_Window lengths are in project units, like the representation
            y0 = float(lining.get("lining_offset", 0.0))
            return y0, y0 + float(lining["lining_depth"])
    if window_type.id() in _KARM_CACHE:
        return _KARM_CACHE[window_type.id()]
    body = None
    for rep_map in window_type.RepresentationMaps or ():
        rep = rep_map.MappedRepresentation
        if rep.ContextOfItems.ContextType == "Model" and rep.RepresentationIdentifier == "Body":
            body = rep
            break
    if body is None:
        return None
    settings_ = ifcopenshell.geom.settings()
    ys = []
    for item in body.Items:
        try:
            shape = ifcopenshell.geom.create_shape(settings_, item)
        except Exception:
            continue
        ys.extend(np.array(ifcopenshell.util.shape.get_vertices(shape))[:, 1] / _scale(window.file))
    if not ys:
        return None
    _KARM_CACHE[window_type.id()] = (min(ys), max(ys))
    return _KARM_CACHE[window_type.id()]


def compute(window: ifcopenshell.entity_instance) -> dict[str, Any] | None:
    """Inputs for the trim of one window, or None when it can't be placed (no wall, unsupported wall)."""
    wall = host_wall(window)
    if wall is None or not window.OverallWidth or not window.OverallHeight:
        return None
    faces = _wall_faces(window, wall)
    karm = _karm(window)
    if faces is None or karm is None:
        return None
    w0, w1 = faces
    k0, k1 = karm
    flags = settings(window)
    room_is_negative = (k0 - w0) >= (w1 - k1)  # deeper reveal = room side
    if flags["InsidaFlip"]:
        room_is_negative = not room_is_negative
    return {
        "width": float(window.OverallWidth),
        "height": float(window.OverallHeight),
        "karm": (k0, k1),
        "wall": (w0, w1),
        "room_sign": -1.0 if room_is_negative else 1.0,
        "flags": flags,
        "placement": np.round(ifcopenshell.util.placement.get_placement(window.ObjectPlacement), 3).tolist(),
    }


def existing(window: ifcopenshell.entity_instance) -> dict[str, ifcopenshell.entity_instance]:
    """Coverings generated for this window, by kind."""
    out = {}
    for rel in getattr(window, "HasCoverings", None) or ():
        for covering in rel.RelatedCoverings:
            link = ifcopenshell.util.element.get_pset(covering, LINK_PSET)
            if link and link.get("Kind") in KINDS and link.get("Host") in (None, window.GlobalId):
                out[link["Kind"]] = covering
    return out


def orphans(file: ifcopenshell.file) -> list[ifcopenshell.entity_instance]:
    """Generated coverings whose window no longer exists (deleted windows)."""
    out = []
    for covering in file.by_type("IfcCovering"):
        link = ifcopenshell.util.element.get_pset(covering, LINK_PSET)
        if not link:
            continue
        try:
            host = file.by_guid(link.get("Host"))
        except RuntimeError:
            host = None
        if host is None:
            out.append(covering)
    return out
