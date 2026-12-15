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

"""Window trim (fönstertillbehör) generated from the host wall.

diana-bonsai-fork 2026-12-11. Martin: doors and windows are modelled with karm, dörrblad, glas, båge, foder,
tröskel, smygbrädor på insida, fönsterbräda, fönsterbleck and droppbleck ("man ska kunna släcka dom").

Smygbrädor, fönsterbänk, foder and bleck depend on the wall: its thickness and where in it the window sits.
That is occurrence data, so they are not part of the window type's geometry. Each part is its own
IfcCovering (own BIP-coded type: SB, FB, FFD; bleck has no BIP code), related to the window with
IfcRelCoversBldgElements and contained in the window's storey. Being separate elements they can be hidden in
the viewport and in drawings, quantified, and switched off per window type in the type's pset
"Fönstertillbehör" (one boolean per part; missing pset = all on).

Geometry is computed in the window's local axes (x along the width 0..OverallWidth, y through the wall,
z up 0..OverallHeight): the wall faces come from the wall's material layer set usage, the karm from the
window type's body. The room side is the side with the deeper reveal (the window normally sits towards the
façade); an occurrence can flip it with "Fönstertillbehör.InsidaFlip". Every generated covering stores
a signature of its inputs in BBIM_RevealTrim, so sync() only rebuilds windows whose inputs changed.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

import ifcopenshell
import ifcopenshell.api.geometry
import ifcopenshell.api.material
import ifcopenshell.api.owner
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.api.spatial
import ifcopenshell.api.style
import ifcopenshell.api.type
import ifcopenshell.geom
import ifcopenshell.guid
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import ifcopenshell.util.shape
import ifcopenshell.util.unit
import numpy as np
from ifcopenshell.util.shape_builder import ShapeBuilder, V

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


def _scale(file: ifcopenshell.file) -> float:
    return ifcopenshell.util.unit.calculate_unit_scale(file)


def _dims(file: ifcopenshell.file) -> dict[str, float]:
    k = 0.001 / _scale(file)
    return {name: v * k for name, v in DIMS_MM.items()}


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


def signature(data: dict[str, Any]) -> str:
    return hashlib.sha1(json.dumps(data, sort_keys=True, default=float).encode()).hexdigest()[:16]


def shapes(data: dict[str, Any], d: dict[str, float]) -> dict[str, list[tuple[str, list, tuple[float, float]]]]:
    """Per kind: extrusions (axis, 2D polygon, (start, end) along the axis). Axis "Z": polygon in (x, y);
    axis "X": polygon in (y, z). Window local axes, project units."""
    W, H = data["width"], data["height"]
    k0, k1 = data["karm"]
    w0, w1 = data["wall"]
    s = data["room_sign"]  # +1: the room is towards +y
    ki, ke = (k0, k1) if s < 0 else (k1, k0)  # karm face to the room / to the façade
    wi, we = (w0, w1) if s < 0 else (w1, w0)
    so = -s  # towards the façade
    f = data["flags"]
    out: dict[str, list] = {}

    def box(x0, x1, y0, y1, z0, z1):
        return ("Z", [(x0, y0), (x1, y0), (x1, y1), (x0, y1)], (z0, z1))

    has_bank = f["Fönsterbänk"]
    has_foder = f["Foder"]
    z_sill = d["bank_t"] if has_bank else 0.0
    if has_bank:
        ear = d["foder_w"] + d["bank_ear_past_foder"] if has_foder else d["bank_ear"]
        front = wi + s * d["bank_overhang"]
        polygon = [(0, ki), (W, ki), (W, wi), (W + ear, wi), (W + ear, front), (-ear, front), (-ear, wi), (0, wi)]
        out["FB"] = [("Z", polygon, (0.0, d["bank_t"]))]
    if f["Smygbrädor"]:
        t = d["smyg_t"]
        out["SB"] = [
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
        out["FFD"] = parts
    t = d["bleck_t"]
    if f["Fönsterbleck"]:
        tip = we + so * d["bleck_overhang"]
        profile = [
            (ke, 0.0),
            (tip, -d["bleck_fall"]),
            (tip, -d["bleck_fall"] - d["bleck_drip"]),
            (tip - so * t, -d["bleck_fall"] - d["bleck_drip"]),
            (tip - so * t, -d["bleck_fall"] - t),
            (ke, -t),
        ]
        out["FBL"] = [("X", profile, (0.0, W))]
    if f["Droppbleck"]:
        tip = we + so * d["dropp_overhang"]
        profile = [
            (ke, H),
            (tip, H),
            (tip, H - d["dropp_drip"]),
            (tip - so * t, H - d["dropp_drip"]),
            (tip - so * t, H - t),
            (ke, H - t),
        ]
        out["DBL"] = [("X", profile, (0.0, W))]
    return out


def _body_context(file: ifcopenshell.file) -> ifcopenshell.entity_instance:
    return ifcopenshell.util.representation.get_context(file, "Model", "Body", "MODEL_VIEW")


def _representation(file: ifcopenshell.file, extrusions: list) -> ifcopenshell.entity_instance:
    builder = ShapeBuilder(file)
    items = []
    for axis, polygon, (start, end) in extrusions:
        profile = builder.profile(builder.polyline(polygon, closed=True))
        if axis == "Z":
            items.append(builder.extrude(profile, end - start, position=V(0.0, 0.0, start)))
        else:  # "X": polygon in (y, z)
            items.append(
                builder.extrude(profile, end - start, position=V(start, 0.0, 0.0), **builder.extrude_kwargs("X"))
            )
    return builder.get_representation(_body_context(file), items)


def _material(file: ifcopenshell.file, kind: dict[str, Any]) -> ifcopenshell.entity_instance:
    for material in file.by_type("IfcMaterial"):
        if material.Name == kind["material"]:
            return material
    material = ifcopenshell.api.material.add_material(file, name=kind["material"])
    style = ifcopenshell.api.style.add_style(file, name=kind["material"])
    r, g, b, transparency = kind["colour"]
    ifcopenshell.api.style.add_surface_style(
        file,
        style=style,
        ifc_class="IfcSurfaceStyleShading",
        attributes={
            "SurfaceColour": {"Name": None, "Red": r, "Green": g, "Blue": b},
            "Transparency": transparency,
        },
    )
    ifcopenshell.api.style.assign_material_style(file, material=material, style=style, context=_body_context(file))
    return material


def _covering_type(file: ifcopenshell.file, kind: dict[str, Any]) -> ifcopenshell.entity_instance:
    for element_type in file.by_type("IfcCoveringType"):
        if element_type.Name == kind["type_name"]:
            return element_type
    element_type = ifcopenshell.api.root.create_entity(
        file, ifc_class="IfcCoveringType", name=kind["type_name"], predefined_type=kind["predefined"]
    )
    if kind["predefined"] == "USERDEFINED":
        element_type.ElementType = kind["object_type"]
    ifcopenshell.api.material.assign_material(file, products=[element_type], material=_material(file, kind))
    pset = ifcopenshell.api.pset.add_pset(file, product=element_type, name="BIP")
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties=kind["bip"])
    return element_type


def existing(window: ifcopenshell.entity_instance) -> dict[str, ifcopenshell.entity_instance]:
    """Coverings generated for this window, by kind."""
    out = {}
    for rel in getattr(window, "HasCoverings", None) or ():
        for covering in rel.RelatedCoverings:
            link = ifcopenshell.util.element.get_pset(covering, LINK_PSET)
            if link and link.get("Kind") in KINDS and link.get("Host") in (None, window.GlobalId):
                out[link["Kind"]] = covering
    return out


def _release_foreign(file: ifcopenshell.file, window: ifcopenshell.entity_instance) -> None:
    """Take this window out of covering relations to another window's trim.

    Bonsai's copy (Shift+D, Paste, Blocks) copies the window's IfcRelCoversBldgElements, so the copy
    pointed at the original's trim: one set of trim shared by every copy, rebuilt at each save at
    the last window's place, and no trim of its own (review 2026-12-15). The copy gets its own.
    """
    for rel in list(getattr(window, "HasCoverings", None) or ()):
        keep = []
        for covering in rel.RelatedCoverings:
            link = ifcopenshell.util.element.get_pset(covering, LINK_PSET)
            if link and link.get("Kind") in KINDS and link.get("Host") not in (None, window.GlobalId):
                continue
            keep.append(covering)
        if len(keep) == len(rel.RelatedCoverings):
            continue
        if keep:
            rel.RelatedCoverings = keep
        else:
            file.remove(rel)


def _cover_relation(file: ifcopenshell.file, window: ifcopenshell.entity_instance, covering) -> None:
    for rel in getattr(window, "HasCoverings", None) or ():
        if covering not in rel.RelatedCoverings:
            rel.RelatedCoverings = tuple(rel.RelatedCoverings) + (covering,)
        return
    attributes = {
        "GlobalId": ifcopenshell.guid.new(),
        "RelatingBuildingElement": window,
        "RelatedCoverings": [covering],
    }
    if file.schema == "IFC2X3":
        attributes["OwnerHistory"] = ifcopenshell.api.owner.create_owner_history(file)
    file.create_entity("IfcRelCoversBldgElements", **attributes)


def build(window: ifcopenshell.entity_instance) -> dict[str, Any]:
    """Create, update or remove this window's trim in IFC. Returns {"created": [...], "updated": [...],
    "removed": [...] (elements), "skipped": bool}. Blender objects are handled by the caller."""
    file = window.file
    result = {"created": [], "updated": [], "removed": [], "skipped": False}
    _release_foreign(file, window)
    have = existing(window)
    data = compute(window)
    wanted = shapes(data, _dims(file)) if data else {}
    sig = signature(data) if data else ""
    for kind_key, covering in have.items():
        if kind_key not in wanted:
            result["removed"].append(covering)
    if all(
        (ifcopenshell.util.element.get_pset(have[k], LINK_PSET) or {}).get("Signature") == sig
        for k in wanted
        if k in have
    ) and set(wanted) <= set(have):
        result["skipped"] = not result["removed"]
        return result
    container = ifcopenshell.util.element.get_container(window)
    matrix = ifcopenshell.util.placement.get_placement(window.ObjectPlacement)
    for kind_key, extrusions in wanted.items():
        kind = KINDS[kind_key]
        covering = have.get(kind_key)
        if covering is None:
            covering = ifcopenshell.api.root.create_entity(
                file, ifc_class="IfcCovering", name=kind["object_type"], predefined_type=kind["predefined"]
            )
            if kind["predefined"] == "USERDEFINED":
                covering.ObjectType = kind["object_type"]
            ifcopenshell.api.type.assign_type(
                file, related_objects=[covering], relating_type=_covering_type(file, kind)
            )
            if container:
                ifcopenshell.api.spatial.assign_container(file, products=[covering], relating_structure=container)
            _cover_relation(file, window, covering)
            result["created"].append(covering)
        else:
            for old in list(covering.Representation.Representations if covering.Representation else ()):
                ifcopenshell.api.geometry.unassign_representation(file, product=covering, representation=old)
                ifcopenshell.api.geometry.remove_representation(file, representation=old)
            result["updated"].append(covering)
        ifcopenshell.api.geometry.edit_object_placement(file, product=covering, matrix=matrix, is_si=False)
        ifcopenshell.api.geometry.assign_representation(
            file, product=covering, representation=_representation(file, extrusions)
        )
        link = ifcopenshell.util.element.get_pset(covering, LINK_PSET)
        pset = (
            file.by_id(link["id"]) if link else ifcopenshell.api.pset.add_pset(file, product=covering, name=LINK_PSET)
        )
        ifcopenshell.api.pset.edit_pset(
            file, pset=pset, properties={"Kind": kind_key, "Host": window.GlobalId, "Signature": sig}
        )
    return result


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


def sync_blender(windows: list[ifcopenshell.entity_instance] | None = None) -> dict[str, int]:
    """Build the trim in IFC and bring the Blender objects in line. Runs inside Bonsai."""
    import bpy

    import bonsai.bim.import_ifc as import_ifc
    from bonsai import tool

    file = tool.Ifc.get()
    if windows is None:
        windows = file.by_type("IfcWindow")
    stats = {"windows": 0, "created": 0, "updated": 0, "removed": 0}
    to_load = set()
    to_remove = list(orphans(file))
    for window in windows:
        result = build(window)
        if result["skipped"]:
            continue
        stats["windows"] += 1
        stats["created"] += len(result["created"])
        stats["updated"] += len(result["updated"])
        to_remove += result["removed"]
        for covering in result["created"] + result["updated"]:
            obj = tool.Ifc.get_object(covering)
            if obj is not None:  # reload: drop the old object, the importer creates it again
                tool.Ifc.unlink(obj=obj)
                bpy.data.objects.remove(obj)
            to_load.add(covering)
    for covering in to_remove:
        obj = tool.Ifc.get_object(covering)
        if obj is not None:
            tool.Geometry.delete_ifc_object(obj)
        else:
            ifcopenshell.api.root.remove_product(file, product=covering)
        stats["removed"] += 1
    # A deleted window leaves its IfcRelCoversBldgElements without RelatingBuildingElement, and
    # removing its trim empties it: both are invalid IFC (review 2026-12-15).
    for rel in file.by_type("IfcRelCoversBldgElements"):
        if rel.RelatingBuildingElement is None or not rel.RelatedCoverings:
            file.remove(rel)
    if to_load:
        settings_ = import_ifc.IfcImportSettings.factory()
        importer = import_ifc.IfcImporter(settings_)
        importer.file = file
        importer.calculate_unit_scale()
        importer.process_context_filter()
        importer.material_creator.load_existing_materials()
        importer.create_generic_elements(to_load)
        for obj in importer.added_data.values():
            tool.Collector.assign(obj, should_clean_users_collection=False)
    return stats
