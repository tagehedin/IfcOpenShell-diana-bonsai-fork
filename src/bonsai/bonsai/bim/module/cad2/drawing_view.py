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
"""CAD2 drawing view: show a drawing's lines in the viewport in their DXF layer colours.

Step 1 (2026-12-09): CUT lines - every element the drawing camera's cut plane passes through is
sliced. Step 2 (same day): PROJECTION lines - the edges of everything between the cut and the
camera's view depth, inside the drawing frame: outlines, open borders and folds sharper than the
export's edge classification defaults; hidden edges are left to the viewport's depth test. Both are
drawn in the colour (and optionally the line weight) of the layer the DXF export puts them on - the
layer list under Drawings > Layer Properties. So the viewport shows what the exported DXF will look like.

Layer names mirror the export exactly (drawing/operator.py get_svg_classes + tool/drawing.py
convert_svg_to_dxf): "<IfcClass>-cut" / "<IfcClass>-projection", with walls split by Pset_WallCommon into IfcWallExternal,
IfcWallLoadBearing and IfcWallExternalLoadBearing, and exterior doors and windows (Pset_DoorCommon /
Pset_WindowCommon IsExternal) on IfcDoorExternal and IfcWindowExternal. A layer that is hidden in the list is not drawn
(the export drops it too). A layer missing from the list, or with colour 256 (ByLayer) or 0
(ByBlock), shows as ACI 7, like a CAD program shows a layer without its own colour.

Cost model: slicing runs once (in a timer, never inside the draw callback) when the drawing camera
moves or the user presses Refresh; colour/weight changes only rebuild the cached GPU batches; each
redraw just draws the cached batches. Model edits do NOT refresh automatically yet (Refresh button).
Known gap: the drawing's own include/exclude filters are not applied yet (every element the plane
crosses is shown), except a fixed list of classes that are never drawn as cut elements.
"""

from __future__ import annotations

import itertools
import json
import os
import sqlite3
import time

import bpy
import gpu
import ifcopenshell.util.element
import numpy as np
import shapely
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.cad2 import (
    above_cut,
    crop,
    cut_joints,
    fire_cells,
    fire_lines,
    ground_line,
    layer_colours,
    layer_keys,
    plan_floor,
    plot_styles,
    presentation,
    room_lines,
    wall_joints,
    whole_stairs,
)
from bonsai.bim.module.cad2.cad2engine import Cad2Canvas
from bonsai.bim.module.furniture import symbols as furniture_symbols
from bonsai.bim.module.rafters import drawing as rafters
from bonsai.bim.module.surface_pattern import draw as surface_patterns

# Never shown as cut lines (spaces are drawn by the export as room polygons, not as cut elements).
SKIP_CLASSES = frozenset(
    {"IfcSpace", "IfcOpeningElement", "IfcAnnotation", "IfcVirtualElement", "IfcGrid", "IfcGridAxis"}
)
WALL_CLASSES = frozenset({"IfcWall", "IfcWallStandardCase", "IfcWallElementedCase"})
# diana-bonsai-fork 2026-12-21 (Martin): exterior doors and windows on layers of their own, like exterior walls.
# Class -> (common property set, exterior layer stem).
OPENING_FILL_CLASSES = {
    "IfcDoor": ("Pset_DoorCommon", "IfcDoorExternal"),
    "IfcDoorStandardCase": ("Pset_DoorCommon", "IfcDoorExternal"),
    "IfcWindow": ("Pset_WindowCommon", "IfcWindowExternal"),
    "IfcWindowStandardCase": ("Pset_WindowCommon", "IfcWindowExternal"),
}

# Drawing cameras have clip_start 2 mm (tool/drawing.py): the viewport hides everything closer.
# Slice a little beyond that, so the lines are never clipped away by the camera's own near plane.
CUT_OFFSET_FACTOR = 2.0

# Pixel width per mm of line weight when line weights are shown (0.13 -> 1 px, 0.25 -> 1.5 px,
# 0.50 -> 3 px). A display choice, not a print scale: AutoCAD's LWDISPLAY is not to scale either.
PX_PER_MM = 6.0

_state: dict = {
    "geom_key": None,  # camera/refresh key the current lines were computed for
    "pending_key": None,  # key a scheduled compute will use
    "layers": {},  # layer name -> float32 array (N*2, 3) of segment endpoints
    "version": 0,
    "stats": "",
}
_canvas = Cad2Canvas()  # cut lines
_proj_canvas = Cad2Canvas()  # projection lines (depth tested)
_handle = None


# --- layer naming (mirrors the export) -----------------------------------------------------------


def wall_layer_class(is_external: bool, is_loadbearing: bool) -> str:
    if is_external and is_loadbearing:
        return "IfcWallExternalLoadBearing"
    if is_external:
        return "IfcWallExternal"
    if is_loadbearing:
        return "IfcWallLoadBearing"
    return ""


def _truthy(value) -> bool:
    return str(value).strip().lower() in {"true", "1", ".t.", "yes"}


def _is_clearance_zone(entity) -> bool:
    """diana-bonsai-fork 2026-12-11: a betjäningsarea / friyta (SS 91 42 21) is a proxy whose ObjectType (or its
    type's ElementType) says so. It gets its own dashed layer, so it can be switched off."""
    import ifcopenshell.util.element

    names = [getattr(entity, "ObjectType", None)]
    element_type = ifcopenshell.util.element.get_type(entity)
    if element_type is not None:
        names.append(getattr(element_type, "ElementType", None))
    return any(str(n or "").strip().lower() in layer_keys.CLEARANCE_OBJECT_TYPES for n in names)


class _HiddenInstance:
    """An object the drawing hid (Bonsai's drawing activation hides what lies above the camera), offered to the
    above-the-cut pass only, or as any other object."""

    is_instance = False
    instance_object = None

    def __init__(self, obj, only_above=True):
        self.object, self.only_above = obj, only_above
        self.matrix_world = obj.matrix_world


def _hidden_above_candidates(depsgraph, pressed=()):
    """diana-bonsai-fork 2026-12-11: wall cabinets and upper stair flights lie above the plan camera, so Bonsai's
    drawing activation hides them and they are not in the depsgraph. They are still drawn dash-dotted above the
    cut (as the Revit plans do), so look at hidden IFC objects of those classes too. Objects hidden in the
    viewport (monitor icon) or excluded collections stay out: only the eye toggle is ignored here.
    pressed: names of objects that are brought down under the cut (whole_stairs.py), such as an upper handrail."""
    from bonsai.bim.module.frame import builder as frames

    view_layer = depsgraph.view_layer
    for obj in view_layer.objects:
        if obj.type != "MESH" or not obj.hide_get(view_layer=view_layer) or obj.hide_viewport:
            continue
        if obj.name in pressed:
            yield _HiddenInstance(obj, only_above=False)
            continue
        entity = tool.Ifc.get_entity(obj)
        if entity is not None and above_cut.is_drawn_above(entity) and not frames.is_part(entity):
            yield _HiddenInstance(obj)  # the joists in a floor are hidden because nobody sees them: they stay hidden


def _layer_of_entity(entity) -> str | None:
    """Layer stem of an element (the export adds "-cut" / "-projection"), None if never drawn."""
    cls = entity.is_a()
    # Only real elements: type objects (IfcColumnType etc.) can have geometry in the scene, but the
    # export never draws them.
    if cls in SKIP_CLASSES or not entity.is_a("IfcProduct"):
        return None
    if entity.is_a("IfcBuildingElementProxy") and _is_clearance_zone(entity):
        return layer_keys.CLEARANCE_STEM
    if entity.is_a("IfcFurnishingElement") and not entity.is_a("IfcSystemFurnitureElement"):
        # diana-bonsai-fork 2026-12-11: built-in furniture (kitchen units, wardrobes) on a layer apart from loose
        # furniture, as in Martin's Revit DXF; IFC says which: IsBuiltIn.
        import ifcopenshell.util.element

        if ifcopenshell.util.element.get_pset(entity, "Pset_FurnitureTypeCommon", "IsBuiltIn") is True:
            return layer_keys.BUILT_IN_FURNITURE_STEM
    if entity.is_a("IfcWall"):
        import ifcopenshell.util.element

        pset = ifcopenshell.util.element.get_psets(entity).get("Pset_WallCommon", {})
        sub = wall_layer_class(bool(pset.get("IsExternal", False)), bool(pset.get("LoadBearing", False)))
        if sub:
            cls = sub
    elif cls in OPENING_FILL_CLASSES:
        import ifcopenshell.util.element

        pset_name, external = OPENING_FILL_CLASSES[cls]
        if _truthy(ifcopenshell.util.element.get_pset(entity, pset_name, "IsExternal")):
            cls = external
    return cls


def _link_layers(guids: list[str], db_path: str, cons: dict[str, sqlite3.Connection]) -> list[str | None]:
    """Layer stem per GUID of a linked-model chunk, from the link's .ifc.cache.sqlite."""
    con = cons.get(db_path)
    if con is None:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        cons[db_path] = con
    marks = ",".join("?" * len(guids))
    rows = con.execute(f"SELECT global_id, id, ifc_class FROM elements WHERE global_id IN ({marks})", guids).fetchall()
    info = {g: (i, c) for g, i, c in rows}
    wall_ids = [i for i, c in info.values() if c in WALL_CLASSES or c in OPENING_FILL_CLASSES]
    flags: dict[int, dict[str, bool]] = {}
    if wall_ids:
        marks = ",".join("?" * len(wall_ids))
        for element_id, name, value in con.execute(
            "SELECT element_id, name, value FROM properties "
            "WHERE set_name IN ('Pset_WallCommon', 'Pset_DoorCommon', 'Pset_WindowCommon') "
            f"AND name IN ('IsExternal', 'LoadBearing') AND element_id IN ({marks})",
            wall_ids,
        ):
            flags.setdefault(element_id, {})[name] = _truthy(value)
    layers: list[str | None] = []
    for guid in guids:
        element_id, cls = info.get(guid, (None, None))
        if not cls or cls in SKIP_CLASSES:
            layers.append(None)
            continue
        if cls in WALL_CLASSES:
            f = flags.get(element_id, {})
            cls = wall_layer_class(f.get("IsExternal", False), f.get("LoadBearing", False)) or cls
        elif cls in OPENING_FILL_CLASSES and flags.get(element_id, {}).get("IsExternal"):
            cls = OPENING_FILL_CLASSES[cls][1]
        layers.append(cls)
    return layers


BOX_TYPE_CLASSES = ("IfcSpaceHeaterType",)
BOX_CLASSES = ("IfcSpaceHeater",)


def _link_boxed(guids: list[str], db_path: str, cons: dict[str, sqlite3.Connection]) -> list[bool]:
    """Per GUID of a linked-model chunk: draw it as a box (a radiator)? IFC2X3 exports (Revit, MagiCAD)
    make radiators IfcFlowTerminal typed by IfcSpaceHeaterType; IFC4 has the IfcSpaceHeater class."""
    con = cons[db_path]  # opened by _link_layers
    marks = ",".join("?" * len(guids))
    type_marks = ",".join("?" * len(BOX_TYPE_CLASSES))
    class_marks = ",".join("?" * len(BOX_CLASSES))
    rows = con.execute(
        f"SELECT e.global_id FROM elements e WHERE e.global_id IN ({marks}) AND (e.ifc_class IN ({class_marks}) "
        "OR EXISTS (SELECT 1 FROM relationships r JOIN elements t ON t.id = r.to_id "
        f"WHERE r.from_id = e.id AND r.type = 'IfcRelDefinesByType' AND t.ifc_class IN ({type_marks})))",
        [*guids, *BOX_CLASSES, *BOX_TYPE_CLASSES],
    ).fetchall()
    boxed = {r[0] for r in rows}
    return [g in boxed for g in guids]


def _is_boxed_entity(entity) -> bool:
    if entity.is_a() in BOX_CLASSES:
        return True
    import ifcopenshell.util.element

    element_type = ifcopenshell.util.element.get_type(entity)
    return bool(element_type and element_type.is_a() in BOX_TYPE_CLASSES)


def _convex_hull_2d(p: np.ndarray) -> np.ndarray:
    """Convex hull (monotone chain) of 2D points, counter-clockwise."""
    p = np.unique(p, axis=0)
    if len(p) < 3:
        return p

    def half(points):
        out: list = []
        for q in points:
            while (
                len(out) >= 2
                and ((out[-1][0] - out[-2][0]) * (q[1] - out[-2][1]) - (out[-1][1] - out[-2][1]) * (q[0] - out[-2][0]))
                <= 0
            ):
                out.pop()
            out.append(q)
        return out

    lower, upper = half(p), half(p[::-1])
    return np.array(lower[:-1] + upper[:-1])


_BOX_TRIS = np.array(
    [[0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
     [1, 2, 6], [1, 6, 5], [2, 3, 7], [2, 7, 6], [3, 0, 4], [3, 4, 7]],
    np.int64,
)  # fmt: skip


def box_around(points: np.ndarray, normal: np.ndarray, axis_x: np.ndarray, axis_y: np.ndarray) -> np.ndarray:
    """The 8 world corners of the smallest box around points that stands straight in the view: its
    depth runs along the view normal, and in the drawing plane it is the minimum-area rectangle (turned
    to the radiator's long side, whatever its angle to the drawing)."""
    # 1 mm grid: a radiator has thousands of vertices, the outline needs a few dozen.
    p2 = np.unique(np.round(np.column_stack((points @ axis_x, points @ axis_y)) * 1000), axis=0) / 1000
    hull = _convex_hull_2d(p2)
    best = None
    if len(hull) >= 3:
        edge = np.roll(hull, -1, axis=0) - hull
        angles = np.unique(np.round(np.arctan2(edge[:, 1], edge[:, 0]) % (np.pi / 2), 9))
        for a in angles:
            u = np.array([np.cos(a), np.sin(a)])
            v = np.array([-u[1], u[0]])
            pu, pv = hull @ u, hull @ v
            area = (pu.max() - pu.min()) * (pv.max() - pv.min())
            if best is None or area < best[0]:
                best = (area, u, v, pu.min(), pu.max(), pv.min(), pv.max())
    if best is None:
        u, v = np.array([1.0, 0.0]), np.array([0.0, 1.0])
        best = (0, u, v, p2[:, 0].min(), p2[:, 0].max(), p2[:, 1].min(), p2[:, 1].max())
    _, u, v, u0, u1, v0, v1 = best
    wu = u[0] * axis_x + u[1] * axis_y
    wv = v[0] * axis_x + v[1] * axis_y
    d = points @ normal
    d0, d1 = d.min(), d.max()
    corners = [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]
    return np.array([cu * wu + cv * wv + dd * normal for dd in (d0, d1) for cu, cv in corners])


def replace_with_boxes(
    wco: np.ndarray,
    tris: np.ndarray,
    elem: np.ndarray,
    boxed: np.ndarray,
    normal: np.ndarray,
    axis_x: np.ndarray,
    axis_y: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Swap the triangles of boxed elements (boxed[e]) for one box each. World space in and out."""  # fmt: skip
    hit = boxed[elem]
    if not hit.any():
        return wco, tris, elem
    keep = ~hit
    new_co, new_tris, new_elem = [wco], [tris[keep]], [elem[keep]]
    n = len(wco)
    for e in np.unique(elem[hit]):
        points = wco[np.unique(tris[elem == e])]
        new_co.append(box_around(points, normal, axis_x, axis_y))
        new_tris.append(_BOX_TRIS + n)
        new_elem.append(np.full(12, e, elem.dtype))
        n += 8
    return np.concatenate(new_co), np.concatenate(new_tris), np.concatenate(new_elem)


# --- slicing --------------------------------------------------------------------------------------


def split_layer_key(name: str) -> tuple[str, int | None]:
    """ "IfcFlowSegment~R-projection@8" -> ("IfcFlowSegment-projection", 8): a link's print colour override
    rides along in the layer key; the lines stay on their normal layer. The status tag "~R" (see
    layer_keys.TAG) is dropped here: read it with layer_status()."""
    base, _, aci = name.partition("@")
    i = base.find(layer_keys.TAG)
    if i >= 0:
        base = base[:i] + base[i + 1 + layer_keys.TAG_LEN :]
    return base, (int(aci) if aci else None)


def layer_status(name: str) -> str:
    """Status letter of a layer key ("N" for a key without a tag)."""
    i = name.find(layer_keys.TAG)
    return name[i + 1] if i >= 0 else layer_keys.DEFAULT_STATUS


def fixed_layer(key: str) -> tuple[str, tuple[int, str]] | None:
    """(DXF layer name, (ACI, linetype)) of a layer key with a fixed layer of its own (fire compartment
    boundaries), None for the IFC class layers."""
    name, _ = split_layer_key(key)
    if name == surface_patterns.KEY:
        return surface_patterns.LAYER[0], (surface_patterns.LAYER[1], "")
    if name == room_lines.KEY:
        return room_lines.LAYER, (room_lines.ACI, room_lines.LINETYPE)
    ei = fire_lines.ei_of_key(name)
    if ei:
        layer, aci, linetype = fire_lines.style(ei)
        return layer, (aci, linetype)
    return None


def _link_tags(guids: list[str], db_path: str, cons: dict[str, sqlite3.Connection]) -> list[str]:
    """Status letter per GUID of a linked-model chunk, from Pset_*Common.Status in the link cache."""
    con = cons[db_path]  # opened by _link_layers
    marks = ",".join("?" * len(guids))
    # fork review 2026-12-16: Status also from EPset_Status (where IFC2X3 models and classes without a Common
    # Status keep it, bim/module/status), read the same way as _link_statuses, so the layer letter and the
    # phase filter agree
    rows = con.execute(
        f"SELECT e.global_id, p.value FROM elements e JOIN properties p ON p.element_id = e.id "
        f"WHERE e.global_id IN ({marks}) AND p.name = 'Status' "
        "AND (p.set_name LIKE 'Pset\\_%Common' ESCAPE '\\' OR p.set_name = 'EPset_Status')",
        guids,
    ).fetchall()
    from bonsai.bim.module.status import status as st

    statuses: dict[str, list[str]] = {}
    for guid, value in rows:
        if found := st.parse_value(value):
            statuses.setdefault(guid, []).append(found)
    return [layer_keys.status_code(st.pick(statuses.get(g))) for g in guids]


# diana-bonsai-fork 2026-12-15: the active drawing's renovation phase (bim/module/status/phase.py), set by
# compute_drawing_lines for one run: statuses left out, whether demolished elements are drawn as existing
# (phase Befintligt), and a per-run cache of effective statuses.
_phase: dict = {"hidden": frozenset(), "existing": False, "cache": {}}


def _set_phase(camera) -> None:
    from bonsai.bim.module.status import phase

    drawing = tool.Ifc.get_entity(camera) if tool.Ifc.get() else None
    name = phase.get_phase(drawing)
    _phase.update(hidden=phase.HIDDEN[name], existing=name == "EXISTING", cache={})


def _is_left_out(entity) -> bool:
    """True when the drawing's phase leaves this own element out (e.g. Rivs in Nytt läge)."""
    if not _phase["hidden"] or entity is None or not entity.is_a("IfcElement"):
        return False
    from bonsai.bim.module.status import status as st

    return st.effective_status(entity, _phase["cache"]) in _phase["hidden"]


def _phase_letter(letter: str) -> str:
    return "E" if _phase["existing"] and letter == layer_keys.STATUS_CODES["DEMOLISH"] else letter


def _link_statuses(guids: list[str], db_path: str, cons: dict[str, sqlite3.Connection]) -> list[str | None]:
    """Status (None when none) per GUID of a linked-model chunk, from the link cache."""
    from bonsai.bim.module.status import status as st

    con = cons[db_path]
    marks = ",".join("?" * len(guids))
    rows = con.execute(
        f"SELECT e.global_id, p.value FROM elements e JOIN properties p ON p.element_id = e.id "
        f"WHERE e.global_id IN ({marks}) AND p.name = 'Status' "
        "AND (p.set_name LIKE 'Pset\\_%Common' ESCAPE '\\' OR p.set_name = 'EPset_Status')",
        guids,
    ).fetchall()
    found = {g: st.parse_value(v) for g, v in rows}
    return [found.get(g) for g in guids]


def _entity_tag(entity) -> str:
    """Status letter of a native element, from its Pset_*Common Status (occurrence property sets)."""
    status = layer_keys.DEFAULT_STATUS
    for rel in getattr(entity, "IsDefinedBy", None) or ():
        if not rel.is_a("IfcRelDefinesByProperties"):
            continue
        pset = rel.RelatingPropertyDefinition
        name = getattr(pset, "Name", None) or ""
        if not (pset.is_a("IfcPropertySet") and name.startswith("Pset_") and name.endswith("Common")):
            continue
        for prop in pset.HasProperties or ():
            if prop.Name == "Status" and prop.is_a("IfcPropertyEnumeratedValue"):
                values = prop.EnumerationValues or ()
                status = layer_keys.status_code(values[0].wrappedValue if values else None)
    # diana-bonsai-fork 2026-12-15: the effective status (also a door in a demolished wall, a type's status)
    try:
        from bonsai.bim.module.status import status as st

        effective = st.effective_status(entity, _phase["cache"])
        if effective:
            status = layer_keys.status_code(effective)
    except Exception:
        pass
    return _phase_letter(status)


def _link_drawing_settings() -> dict[str, int | None]:
    """IFC path of each loaded link -> its print colour (0 = layer colours), or None when the link is
    left out of drawings (Drawings > Draw Linked Projects and the per-link eye)."""
    settings: dict[str, int | None] = {}
    try:
        draw_links = tool.Drawing.get_document_props().should_draw_linked_projects
        for link in tool.Project.get_project_props().get_loaded_links():
            path = os.path.normcase(os.path.abspath(link.filepath))
            settings[path] = getattr(link, "drawing_color", 0) if draw_links and link.include_in_drawings else None
    except Exception:
        pass
    return settings


def _link_silhouettes() -> dict[str, str]:
    """IFC paths of loaded links drawn as silhouettes (per-link toggle in Linked Projects to Draw) ->
    "ELEMENT" (an outline per element) or "LINK" (one outline for the whole link, Martin 2026-12-10)."""
    try:
        return {
            os.path.normcase(os.path.abspath(link.filepath)): (
                "LINK" if getattr(link, "silhouette_whole_link", False) else "ELEMENT"
            )
            for link in tool.Project.get_project_props().get_loaded_links()
            if getattr(link, "use_silhouette", False)
        }
    except Exception:
        return {}


def cut_plane(camera: bpy.types.Object) -> tuple[np.ndarray, np.ndarray]:
    m = camera.matrix_world
    normal = np.array((m.to_3x3() @ Vector((0, 0, -1))).normalized(), dtype=np.float64)
    offset = camera.data.clip_start * CUT_OFFSET_FACTOR
    point = np.array(m.translation, dtype=np.float64) + normal * offset
    return point, normal


def slice_mesh(
    co: np.ndarray, tris: np.ndarray, matrix: np.ndarray, point: np.ndarray, normal: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """World-space cut segments of a triangle mesh against a plane.

    co (V,3) local vertices, tris (T,3) vertex indices, matrix (4,4) object world matrix. Returns
    (segments (S,2,3), triangle index per segment (S,)). Vertices exactly on the plane count as
    below it, so every crossing triangle has exactly two crossing edges.
    """
    rot = matrix[:3, :3]
    # Plane in object space: d(v) = n . (R v + t) - n . p, exact even with scale.
    d = co @ (rot.T @ normal) + (normal @ matrix[:3, 3] - normal @ point)
    dt = d[tris]  # (T,3)
    above = dt > 0
    count = above.sum(axis=1)
    crossing = np.nonzero((count == 1) | (count == 2))[0]
    if not len(crossing):
        return np.empty((0, 2, 3), np.float32), np.empty(0, np.int64)
    t = tris[crossing]
    dt = dt[crossing]
    ab = above[crossing]
    pts = np.empty((len(crossing), 3, 3))
    cut = np.empty((len(crossing), 3), bool)
    for k, (i, j) in enumerate(((0, 1), (1, 2), (2, 0))):
        di, dj = dt[:, i], dt[:, j]
        denom = di - dj
        safe = np.where(denom == 0, 1.0, denom)
        f = (di / safe)[:, None]
        pts[:, k] = co[t[:, i]] + (co[t[:, j]] - co[t[:, i]]) * f
        cut[:, k] = ab[:, i] != ab[:, j]
    first_two = np.argsort(~cut, axis=1, kind="stable")[:, :2]
    seg = np.take_along_axis(pts, first_two[:, :, None], axis=1)  # (S,2,3) local
    seg = seg @ rot.T + matrix[:3, 3]
    return seg.astype(np.float32), crossing


def _mesh_arrays(mesh: bpy.types.Mesh) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vertices (V,3), triangles (T,3) and the polygon index of each triangle.

    Native dtypes and raw attribute arrays: foreach_get then copies memory directly. Linked-model
    meshes are all triangles, so their triangles ARE the corner list (measured 2026-12-09 on a
    18k-triangle chunk: 0.5 ms this way, 10.7 ms through loop_triangles)."""
    co = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.attributes["position"].data.foreach_get("vector", co)
    co = co.reshape(-1, 3).astype(np.float64)
    n_polys, n_loops = len(mesh.polygons), len(mesh.loops)
    if n_loops == 3 * n_polys:
        corner_vert = np.empty(n_loops, np.int32)
        mesh.attributes[".corner_vert"].data.foreach_get("value", corner_vert)
        return co, corner_vert.reshape(-1, 3), np.arange(n_polys, dtype=np.int32)
    mesh.calc_loop_triangles()
    n = len(mesh.loop_triangles)
    tris = np.empty(n * 3, np.int32)
    mesh.loop_triangles.foreach_get("vertices", tris)
    poly = np.empty(n, np.int32)
    mesh.loop_triangle_polygons.foreach_get("value", poly)
    return co, tris.reshape(-1, 3), poly


def _box_interval(
    obj: bpy.types.Object, matrix: np.ndarray, axis: np.ndarray, origin: np.ndarray
) -> tuple[float, float]:
    """The object's bounding box projected on a world axis, measured from origin: (min, max).
    bound_box[0] is the min corner and [6] the max corner in object space."""
    return _box_interval_of(_box_mid_half(obj), matrix, axis, origin)


def _box_mid_half(obj: bpy.types.Object) -> tuple[np.ndarray, np.ndarray]:
    """perf round 2: the box centre and half size in object space, read once per object (compute_drawing_lines
    tests three axes per object: 66k calls on B311)."""
    bb = obj.bound_box
    lo, hi = np.array(bb[0][:]), np.array(bb[6][:])
    return (lo + hi) * 0.5, (hi - lo) * 0.5


def _box_interval_of(
    mid_half: tuple[np.ndarray, np.ndarray], matrix: np.ndarray, axis: np.ndarray, origin: np.ndarray
) -> tuple[float, float]:
    """_box_interval from a precomputed _box_mid_half: the same operations, so the same numbers."""
    mid, half = mid_half
    rot_axis = matrix[:3, :3].T @ axis
    centre = rot_axis @ mid + axis @ (matrix[:3, 3] - origin)
    radius = np.abs(rot_axis) @ half
    return centre - radius, centre + radius


# Projection edges, same rules as the export's edge classification defaults (drawing/prop.py):
# a fold is drawn when convex by more than 45 degrees or concave by more than 12; outlines
# (silhouettes, seen from the camera) and open borders always.
RIDGE_DEGREES = 45.0
VALLEY_DEGREES = 12.0
# Round, finely tessellated parts (pipes, bends, radiators, valves, WCs): their facets meet at small
# angles, so the ridge/valley rule above drew every facet step (rings across pipe bends, ribs on
# radiators - Martin's DXF 2026-12-09). For these only outlines, open borders and real corners count.
SMOOTH_DEGREES = 60.0
SMOOTH_CLASS_PREFIXES = (
    "IfcFlow",
    "IfcDistribution",
    "IfcEnergyConversionDevice",
    "IfcPipe",
    "IfcDuct",
    "IfcCable",
    "IfcSanitaryTerminal",
    "IfcSpaceHeater",
    "IfcValve",
    "IfcAirTerminal",
    "IfcLightFixture",
    "IfcPump",
    "IfcFan",
    "IfcTank",
)


def is_smooth_class(stem: str | None) -> bool:
    return bool(stem) and stem.startswith(SMOOTH_CLASS_PREFIXES)


def _curve_step(role: str | None, data: str | None) -> float | None:
    if role == "WATER":
        return -1.0
    if not data:
        return None
    try:
        return float(json.loads(data).get("contours", 0)) / 1000
    except (ValueError, TypeError, AttributeError):
        return None


def terrain_curves(entity) -> float | None:
    """Metres between the height curves of a terrain (bim/module/terrain), -1 for its water, None for anything else."""
    if entity is None or not entity.is_a() in ("IfcBuildingElementProxy", "IfcGeographicElement"):
        return None
    pset = ifcopenshell.util.element.get_pset(entity, "AS_Terrain") or {}
    return _curve_step(pset.get("Role"), pset.get("Data"))


def _link_terrain(guids: list[str], db_path: str, cons: dict[str, sqlite3.Connection]) -> list[float | None]:
    """terrain_curves for each GUID of a linked-model chunk."""
    marks = ",".join("?" * len(guids))
    found: dict[str, dict] = {}
    for guid, name, value in cons[db_path].execute(
        "SELECT e.global_id, p.name, p.value FROM properties p JOIN elements e ON e.id = p.element_id "
        f"WHERE p.set_name = 'AS_Terrain' AND e.global_id IN ({marks})",
        guids,
    ):
        found.setdefault(guid, {})[name] = value
    return [_curve_step(v.get("Role"), v.get("Data")) if (v := found.get(g)) else None for g in guids]


EARTH_BEHIND = 0.02  # m behind the cut, so that the lines of the cut itself stay


def cut_face(segments: np.ndarray, point, normal, axis_x, axis_y) -> np.ndarray:
    """Triangles (T,3,3) of what the cut lines (N,2,3) enclose, laid in the plane through point."""
    from bonsai.bim.module.cad2 import surface_colours

    flat = surface_colours.enclosed((segments - point) @ np.column_stack((axis_x, axis_y)))
    return (point + flat[:, :, :1] * axis_x + flat[:, :, 1:] * axis_y).astype(np.float32)


def map_interval(step: float, camera) -> float:
    """Metres between height curves at the camera's scale: as on maps, never closer than 1 mm down a slope of 45
    degrees. 1:1000: 1 m, 1:10 000: 10 m."""
    scale = tool.Drawing.get_diagram_scale(camera)
    ratio = tool.Drawing.get_scale_ratio(scale["Scale"]) if scale else 0
    least = 0.001 / ratio if ratio else 0.0
    if step <= 0 or step >= least:
        return step
    return next((n for n in (0.1, 0.2, 0.5, 1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0) if n >= least * 0.999), step)


def terrain_lines(wco: np.ndarray, tris: np.ndarray, step: float) -> np.ndarray:
    from bonsai.bim.module.terrain.logic import contour_lines

    parts = [np.stack((c[:-1], c[1:]), axis=1) for c in contour_lines(wco, tris, step)]
    return np.concatenate(parts) if parts else np.empty((0, 2, 3))


def terrain_outline(wco: np.ndarray, tris: np.ndarray, normal: np.ndarray) -> np.ndarray:
    """Where the ground turns away from the viewer, and the edges of water. A face counts as turned away only when it
    clearly is: level ground seen from the side would otherwise give lines at random."""
    _, weld = np.unique(np.round(wco * WELD_PER_M).astype(np.int64), axis=0, return_inverse=True)
    corners = wco[tris]
    across = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    size = np.linalg.norm(across, axis=1)
    away = (across @ normal) > 0.06 * np.maximum(size, 1e-12)
    ends = np.concatenate((tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]))
    away = np.tile(away, 3)
    key = np.sort(weld.reshape(-1)[ends], axis=1)
    real = key[:, 0] != key[:, 1]
    ends, away, key = ends[real], away[real], key[real]
    _, first, edge, count = np.unique(key, axis=0, return_index=True, return_inverse=True, return_counts=True)
    turned = np.bincount(edge.reshape(-1), weights=away, minlength=len(first))
    return wco[ends[first[(count == 1) | ((turned > 0) & (turned < count))]]]


def water_outline(wco: np.ndarray, tris: np.ndarray, normal: np.ndarray) -> np.ndarray:
    """The banks of a stream, and the brink and foot of its falls. The pieces of a stream overlap where it bends, so an
    open edge counts only when there is no other water behind it."""
    import shapely

    _, weld = np.unique(np.round(wco * WELD_PER_M).astype(np.int64), axis=0, return_inverse=True)
    weld, corners = weld.reshape(-1), wco[tris]
    across = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    size = np.linalg.norm(across, axis=1)
    steep = np.tile(np.abs(across[:, 2]) < 0.82 * np.maximum(size, 1e-12), 3)  # falls: as logic.WHITE has it
    ends = np.concatenate((tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]))
    key = np.sort(weld[ends], axis=1)
    _, first, edge, count = np.unique(key, axis=0, return_index=True, return_inverse=True, return_counts=True)
    falls = np.bincount(edge.reshape(-1), weights=steep, minlength=len(first))
    brink = wco[ends[first[(falls > 0) & (falls < count)]]]
    banks = wco[ends[first[count == 1]]]
    u = np.cross(normal, (0.0, 0.0, 1.0) if abs(normal[2]) < 0.9 else (0.0, 1.0, 0.0))
    axes = np.stack((u / np.linalg.norm(u), np.cross(normal, u / np.linalg.norm(u))), axis=1)
    flat = corners @ axes
    a, b = flat[:, 1] - flat[:, 0], flat[:, 2] - flat[:, 0]
    seen = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) > 1e-6
    if seen.any() and len(banks):
        inside = shapely.union_all(shapely.polygons(flat[seen]), grid_size=1e-4).buffer(-0.02)
        shapely.prepare(inside)
        # in short pieces, since an edge can lie half under other water; whole again where all of it shows
        at = np.linspace(0, 1, 9)[None, :, None]
        steps = banks[:, :1] + (banks[:, 1:] - banks[:, :1]) * at
        pieces = np.stack((steps[:, :-1], steps[:, 1:]), axis=2)
        shown = ~shapely.intersects(inside, shapely.points(pieces.mean(axis=2) @ axes))
        whole = shown.all(axis=1)
        banks = np.concatenate((banks[whole], pieces[~whole][shown[~whole]]))
    return np.concatenate((banks, brink))


WELD_PER_M = 2000  # vertices closer than 0.5 mm (within one element) count as one
# Projection lines are lifted this far towards the camera so they win the depth test against the
# face they lie on, but stay behind the 2 mm near clip (they start 4 mm from the camera).
PROJECTION_LIFT = 0.001


def _symbol_is_cut(entity, depth_below_cut: float) -> bool:
    """Martin 2026-12-11: a window's plan symbol is its section at the cut, so it is drawn as cut (red), when
    the window reaches through the cut plane. A window entirely below or above the cut stays projection
    (grey). depth_below_cut: distance from the cut plane to the symbol (the window's base), in metres."""
    if entity is None or not entity.is_a("IfcWindow") or not getattr(entity, "OverallHeight", None):
        return False
    import ifcopenshell.util.unit

    height = entity.OverallHeight * ifcopenshell.util.unit.calculate_unit_scale(entity.file)
    return 0.0 <= depth_below_cut < height


# Pipe joints: MEP parts (pipes, bends, tees) end in open rings, and at a joint two parts' rings lie on
# top of each other. Seen edge-on (a horizontal pipe in plan) each ring is a line across the pipe - the
# "cross lines at every joint". Rings that match another element's ring within these tolerances are a
# joint and are not drawn; a free pipe end has no partner and keeps its line. Measured on PLAN 10 / V-50
# 2026-12-09: 7,277 rings, 3,222 joint rings seen edge-on, all on real joints.
JOINT_TOLERANCE = 0.003  # m, between ring centres and between ring radii
JOINT_EDGE_ON = 0.5  # |ring normal . view| below this: the ring is seen edge-on (draws as a line)


def _components(pairs: np.ndarray, n: int) -> np.ndarray:
    """Connected-component label per node of an undirected graph given as (E,2) node pairs."""
    label = np.arange(n)
    while True:
        low = np.minimum(label[pairs[:, 0]], label[pairs[:, 1]])
        new = label.copy()
        np.minimum.at(new, pairs[:, 0], low)
        np.minimum.at(new, pairs[:, 1], low)
        new = new[new]  # pointer jumping: converges in a few rounds
        if np.array_equal(new, label):
            return label
        label = new


def _rings(
    wco: np.ndarray, vert_of: np.ndarray, border: np.ndarray, border_elem: np.ndarray
) -> tuple[np.ndarray, dict]:
    """Group open-border edges (welded vertex pairs) into planar rings: (ring id per edge, -1 if none;
    ring data: centre (R,3), normal (R,3), radius (R,), elem (R,))."""
    ring_of = np.full(len(border), -1, np.int64)
    empty = {
        "centre": np.empty((0, 3)),
        "normal": np.empty((0, 3)),
        "radius": np.empty(0),
        "elem": np.empty(0, np.int64),
    }
    if not len(border):
        return ring_of, empty
    nodes, local = np.unique(border, return_inverse=True)
    local = local.reshape(-1, 2)
    comp = _components(local, len(nodes))[local[:, 0]]
    centres, normals, radii, elems = [], [], [], []
    for cid in np.unique(comp):
        sel = np.nonzero(comp == cid)[0]
        if len(sel) < 6:
            continue  # too few edges for a round pipe end
        pts = wco[vert_of[np.unique(border[sel])]]
        centre = pts.mean(axis=0)
        _, sv, vt = np.linalg.svd(pts - centre, full_matrices=False)
        if sv[-1] > 0.05 * sv[0]:
            continue  # not flat: not a pipe end
        ring_of[sel] = len(centres)
        centres.append(centre)
        normals.append(vt[-1])
        radii.append(np.linalg.norm(pts - centre, axis=1).mean())
        elems.append(border_elem[sel[0]])
    if not centres:
        return ring_of, empty
    return ring_of, {
        "centre": np.array(centres), "normal": np.array(normals), "radius": np.array(radii), "elem": np.array(elems, np.int64)
    }  # fmt: skip


def joint_rings(rings: dict, view: np.ndarray) -> np.ndarray:
    """Mask of rings that are a pipe joint seen edge-on (see JOINT_TOLERANCE). rings["elem"] must be unique
    per element across all objects."""
    centre, normal, radius, elem = rings["centre"], rings["normal"], rings["radius"], rings["elem"]
    joint = np.zeros(len(centre), bool)
    if len(centre) < 2:
        return joint
    # Sort along one axis and compare each ring with its neighbours inside the tolerance window.
    order = np.argsort(centre[:, 0], kind="stable")
    xs = centre[order, 0]
    for k in range(1, len(order)):
        a, b = order[:-k], order[k:]
        near = xs[k:] - xs[:-k] <= JOINT_TOLERANCE
        if not near.any():
            break
        a, b = a[near], b[near]
        match = (
            (np.linalg.norm(centre[a] - centre[b], axis=1) <= JOINT_TOLERANCE)
            & (np.abs(radius[a] - radius[b]) <= JOINT_TOLERANCE)
            & (np.abs((normal[a] * normal[b]).sum(1)) > 0.95)
            & (elem[a] != elem[b])
        )
        joint[a[match]] = True
        joint[b[match]] = True
    return joint & (np.abs(normal @ view) < JOINT_EDGE_ON)


# Silhouettes (per-link option, Martin 2026-12-09: "DXF should contain as few lines as possible"). Same method
# as our 2D-representation silhouettes (tool.Geometry.generate_silhouette_mesh): lay the element's faces flat
# in the drawing plane, merge them, keep the outer outline only. Per element, so touching parts don't melt
# into one blob (June's Projection Union merged whole link chunks).
# m: only points that change the outline by less than 0.1 mm are dropped. 1 mm (until 2026-12-10) left
# round shapes with uneven pieces, so the DXF export could not turn them into circles and arcs; the
# export simplifies the outline itself (straight runs and arcs), on paper.
SILHOUETTE_SIMPLIFY = 0.0001
SILHOUETTE_GRID = 1e-5  # m: snapping grid for the merge, avoids slivers between faces
SILHOUETTE_MIN_HOLE = 0.01  # m2 (100 x 100 mm): smaller holes inside an outline are gaps between parts


def silhouette_segments(
    wco: np.ndarray,
    tris: np.ndarray,
    elem: np.ndarray,
    point: np.ndarray,
    normal: np.ndarray,
    axis_x: np.ndarray,
    axis_y: np.ndarray,
    depth: float,
    visible: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, set[int]]:
    """Outline segments (S,2,3) in world space, the element of each, and the elements that have no outline:
    seen exactly edge-on (a riser or its insulation seen from above has no area when laid flat), which the
    caller draws with their normal lines instead. Only the part between the cut and
    the view depth counts. Each outline point gets the depth of the element's nearest point (seen from the
    camera), so the export's hidden-line test still works. visible: per triangle, not hidden behind other
    surfaces - like our 2D silhouettes (generate_silhouette_mesh), only visible faces make the outline, so
    a floor drain's flange under the floor doesn't replace its visible rim. Holes (slab openings, shafts)
    are kept. Measured on PLAN 10 / V-50 (1,160 MEP elements):
    110,138 feature lines -> 5,672 outline lines, about 3 s on the Linux laptop."""
    import shapely

    xy, d, groups, no_outline = _flat_polygons(wco, tris, elem, point, normal, axis_x, axis_y, depth, visible)
    out_seg: list[np.ndarray] = []
    out_elem: list[np.ndarray] = []
    for e, polys, t in groups:
        merged = shapely.union_all(polys, grid_size=SILHOUETTE_GRID)
        verts = np.unique(t)
        vxy, vd = xy[verts], np.maximum(d[verts], 0.0)
        for ring in _outline_rings(merged):
            # Depth per outline point: the nearest point of the element in the drawing plane, the one
            # closest to the camera among those within 2 mm.
            dist = np.linalg.norm(ring[:, None, :] - vxy[None, :, :], axis=2)
            near = dist <= np.maximum(dist.min(axis=1, keepdims=True), 0.002)
            rd = np.where(near, vd[None, :], np.inf).min(axis=1)
            p3 = point + ring[:, :1] * axis_x + ring[:, 1:2] * axis_y + rd[:, None] * normal
            out_seg.append(np.stack((p3[:-1], p3[1:]), axis=1))
            out_elem.append(np.full(len(ring) - 1, e, np.int64))
    if not out_seg:
        return np.empty((0, 2, 3)), np.empty(0, np.int64), no_outline
    return np.concatenate(out_seg), np.concatenate(out_elem), no_outline


def _outline_rings(merged) -> list[np.ndarray]:
    """Outer and inner rings of a merged shapely shape, smoothed, as (N,2) closed point arrays. Holes smaller
    than SILHOUETTE_MIN_HOLE are dropped: gaps between the parts of a valve or fitting showed as stray bits
    inside its outline (Martin 2026-12-10: "we are not actually seeing a silhouette"). Larger holes stay,
    e.g. the inside of a pipe running round a room or a slab opening."""
    import shapely

    rings = [
        np.array(r.simplify(SILHOUETTE_SIMPLIFY).coords)
        for geom in getattr(merged, "geoms", [merged])
        if geom.geom_type == "Polygon" and not geom.is_empty
        for r in (
            geom.exterior,
            *[i for i in geom.interiors if shapely.Polygon(i).area >= SILHOUETTE_MIN_HOLE],
        )
    ]
    return [r for r in rings if len(r) >= 3]


def _flat_polygons(
    wco: np.ndarray,
    tris: np.ndarray,
    elem: np.ndarray,
    point: np.ndarray,
    normal: np.ndarray,
    axis_x: np.ndarray,
    axis_y: np.ndarray,
    depth: float,
    visible: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, list[tuple[int, list, np.ndarray]], set[int]]:
    """The visible faces between the cut and the view depth laid flat in the drawing plane, per element:
    (2D point of each vertex, distance behind the cut of each vertex, [(element, shapely triangles, the
    triangles used)], elements with no area when laid flat)."""
    import shapely

    d = (wco - point) @ normal  # distance behind the cut
    a, b, c = wco[tris[:, 0]], wco[tris[:, 1]], wco[tris[:, 2]]
    facing = np.cross(b - a, c - a) @ normal < 0  # faces turned towards the camera cover the outline
    dt = d[tris]
    in_range = (dt.max(axis=1) > 0) & (dt.min(axis=1) < depth)
    rel = wco - point
    xy = np.column_stack((rel @ axis_x, rel @ axis_y))
    # Area of each triangle laid flat: a flat triangle with area is always a valid polygon, so the shapely
    # validity check is only needed for the few cut by the cut plane (speed, 2026-12-10: 38,000 checks).
    txy = xy[tris]
    flat_area = 0.5 * np.abs(
        (txy[:, 1, 0] - txy[:, 0, 0]) * (txy[:, 2, 1] - txy[:, 0, 1])
        - (txy[:, 2, 0] - txy[:, 0, 0]) * (txy[:, 1, 1] - txy[:, 0, 1])
    )
    crossing_all = dt.min(axis=1) < 0  # partly in front of the cut: keep only the part behind it
    candidate = in_range if visible is None else in_range & visible
    idx = np.flatnonzero(candidate)
    idx = idx[np.argsort(elem[idx], kind="stable")]  # triangles grouped per element, found once
    group_elem, starts = np.unique(elem[idx], return_index=True)
    ends = np.append(starts[1:], len(idx))
    groups: list[tuple[int, list, np.ndarray]] = []
    no_outline: set[int] = set()
    for e, s0, s1 in zip(group_elem, starts, ends):
        mine = idx[s0:s1]
        use = mine[facing[mine]]
        if not len(use):
            use = mine  # all faces edge-on or turned away (open or flipped mesh): use them all
        t = tris[use]
        crossing = crossing_all[use]
        whole = use[~crossing & (flat_area[use] > 1e-10)]
        polys = list(shapely.polygons(txy[whole])) if len(whole) else []
        n_whole = len(polys)
        for tri in t[crossing]:
            ring = []
            for i in range(3):
                v0, v1 = tri[i], tri[(i + 1) % 3]
                if d[v0] >= 0:
                    ring.append(xy[v0])
                if (d[v0] >= 0) != (d[v1] >= 0):
                    f = d[v0] / (d[v0] - d[v1])
                    ring.append(xy[v0] + (xy[v1] - xy[v0]) * f)
            if len(ring) >= 3:
                polys.append(shapely.Polygon(ring))
        polys = polys[:n_whole] + [g for g in polys[n_whole:] if g.is_valid and g.area > 1e-10]
        if not polys:
            no_outline.add(int(e))
            continue
        groups.append((int(e), polys, t))
    return xy, d, groups, no_outline


def whole_link_silhouette_segments(
    wco: np.ndarray,
    tris: np.ndarray,
    elem: np.ndarray,
    point: np.ndarray,
    normal: np.ndarray,
    axis_x: np.ndarray,
    axis_y: np.ndarray,
    depth: float,
    visible: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, set[int]]:
    """Like silhouette_segments, but one outline for all the elements given (a whole link, Martin 2026-12-10):
    the visible faces of every element are laid flat and merged together, as our Trace Silhouette 2D
    representation does for one object (tool.Geometry.generate_silhouette_mesh). Touching elements melt
    into one shape, so a pipe and its bend or its insulation share one outline, with no line between them.
    Holes are kept (the inside of a pipe loop is a real edge). Each outline piece goes to the layer of the
    element nearest to it, and each point gets the depth of the nearest element point closest to the camera
    (within 2 mm), as in silhouette_segments."""
    import shapely

    xy, d, groups, no_outline = _flat_polygons(wco, tris, elem, point, normal, axis_x, axis_y, depth, visible)
    if not groups:
        return np.empty((0, 2, 3)), np.empty(0, np.int64), no_outline
    merged = shapely.union_all([p for _, polys, _ in groups for p in polys], grid_size=SILHOUETTE_GRID)
    rings = _outline_rings(merged)
    if not rings:
        return np.empty((0, 2, 3)), np.empty(0, np.int64), no_outline
    used = np.concatenate([t for _, _, t in groups])
    used_elem = np.concatenate([np.full(len(t), e, np.int64) for e, _, t in groups])
    verts = np.unique(used)
    vert_elem = np.empty(len(wco), np.int64)
    vert_elem[used.ravel()] = np.repeat(used_elem, 3)
    vxy, vd, ve = xy[verts], np.maximum(d[verts], 0.0), vert_elem[verts]
    tree = shapely.STRtree(shapely.points(vxy))
    pts = np.concatenate(rings)
    first = np.cumsum([0] + [len(r) for r in rings])
    # Depth: of the nearest element point, lowered to the closest-to-camera one within 2 mm.
    (pi, vi), _ = tree.query_nearest(shapely.points(pts), return_distance=True, all_matches=False)
    rd = np.full(len(pts), np.inf)
    np.minimum.at(rd, pi, vd[vi])
    pi, vi = tree.query(shapely.points(pts), predicate="dwithin", distance=0.002)
    np.minimum.at(rd, pi, vd[vi])
    p3 = point + pts[:, :1] * axis_x + pts[:, 1:2] * axis_y + rd[:, None] * normal
    seg = np.concatenate([np.stack((p3[s0 : s1 - 1], p3[s0 + 1 : s1]), axis=1) for s0, s1 in zip(first, first[1:])])
    mid = np.concatenate([(r[:-1] + r[1:]) / 2 for r in rings])
    mi, mv = tree.query_nearest(shapely.points(mid), all_matches=False)
    seg_elem = np.empty(len(mid), np.int64)
    seg_elem[mi] = ve[mv]
    return seg, seg_elem, no_outline


_SILHOUETTE_CACHE: dict[bytes, tuple[np.ndarray, np.ndarray, set[int]]] = {}
_SILHOUETTE_CACHE_MAX = 512


def cached_silhouette_segments(
    wco: np.ndarray,
    tris: np.ndarray,
    elem: np.ndarray,
    point: np.ndarray,
    normal: np.ndarray,
    axis_x: np.ndarray,
    axis_y: np.ndarray,
    depth: float,
    visible: np.ndarray | None = None,
    whole_link: bool = False,
) -> tuple[np.ndarray, np.ndarray, set[int]]:
    """silhouette_segments (whole_link: whole_link_silhouette_segments), reused while its exact input is unchanged (2026-12-10: silhouettes took the CAD View
    from 2 to 8 s, recomputed on every refresh). The key is a hash of all the input, the visibility of each
    triangle included, so a change anywhere that hides or shows part of an element computes it again."""
    import hashlib

    h = hashlib.blake2b(digest_size=20)
    for arr in (wco, tris, elem, point, normal, axis_x, axis_y, np.float64(depth)):
        h.update(np.ascontiguousarray(arr).tobytes())
    h.update(b"-" if visible is None else np.packbits(visible).tobytes())
    h.update(b"L" if whole_link else b"E")
    key = h.digest()
    hit = _SILHOUETTE_CACHE.get(key)
    if hit is None:
        fn = whole_link_silhouette_segments if whole_link else silhouette_segments
        hit = fn(wco, tris, elem, point, normal, axis_x, axis_y, depth, visible)
        if len(_SILHOUETTE_CACHE) >= _SILHOUETTE_CACHE_MAX:
            _SILHOUETTE_CACHE.clear()
        _SILHOUETTE_CACHE[key] = hit
    return hit[0], hit[1], set(hit[2])


def on_joint_lines(
    seg: np.ndarray, rings: dict, joint: np.ndarray, axis_x: np.ndarray, axis_y: np.ndarray, tol: float = 0.003
) -> np.ndarray:
    """Mask of outline segments lying on a pipe joint seen edge-on (the line across a pipe where two parts
    meet): both ends within tol of the joint ring's line in the drawing plane."""
    hit = np.zeros(len(seg), bool)
    if not len(seg) or not joint.any():
        return hit
    centre = rings["centre"][joint]
    c2 = np.column_stack((centre @ axis_x, centre @ axis_y))
    n2 = np.column_stack((rings["normal"][joint] @ axis_x, rings["normal"][joint] @ axis_y))
    n2 /= np.maximum(np.linalg.norm(n2, axis=1, keepdims=True), 1e-12)
    along = np.column_stack((-n2[:, 1], n2[:, 0]))
    half = rings["radius"][joint] + tol
    ends = [np.column_stack((seg[:, k] @ axis_x, seg[:, k] @ axis_y)) for k in (0, 1)]
    # Only rings near the line are tested (2026-12-10: testing every line against every ring took 5 s on
    # PLAN 10 with a whole-link silhouette): a box index finds the rings whose box holds the first end.
    import shapely

    reach = half + tol  # the ring's rectangle fits in a square of this half-size around its centre
    boxes = shapely.box(c2[:, 0] - reach, c2[:, 1] - reach, c2[:, 0] + reach, c2[:, 1] + reach)
    si, ri = shapely.STRtree(boxes).query(shapely.points(ends[0]), predicate="intersects")
    if not len(si):
        return hit
    ok = np.ones(len(si), bool)
    for p in ends:
        rel = p[si] - c2[ri]
        ok &= (np.abs((rel * n2[ri]).sum(1)) <= tol) & (np.abs((rel * along[ri]).sum(1)) <= half[ri])
    hit[si[ok]] = True
    return hit


def _mosaic(mesh, poly: np.ndarray) -> np.ndarray | None:
    """fork: which triangles (of the polygons in poly) are a roof's coloured tiles (vaulted_roof). In a drawing with
    colours these show every tile, and a line round each would turn the roof black."""
    from bonsai.bim.module.vaulted_roof.builder import TILE

    tiles = np.array([m is not None and m.name.startswith(TILE) for m in mesh.materials], bool)
    if tiles.sum() < 2:
        return None
    of_polygon = np.empty(len(mesh.polygons), np.int32)
    mesh.polygons.foreach_get("material_index", of_polygon)
    found = tiles[np.minimum(of_polygon, len(tiles) - 1)][poly]
    return None if found.all() else found


def feature_edges(
    wco: np.ndarray,
    tris: np.ndarray,
    elem: np.ndarray,
    view: np.ndarray,
    smooth: np.ndarray | None = None,
    rings_out: list | None = None,
    faces_out: list | None = None,
) -> tuple[np.ndarray, np.ndarray] | tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Edges worth drawing of a triangle mesh in world space: (segments (S,2,3), element per segment).

    Vertices are welded per element first, because triangulated IFC meshes often repeat vertices per
    face; without welding every triangle diagonal would look like an open border.

    rings_out: if given (a list), the pipe-end rings of smooth elements are found too: the ring data
    dict is appended to it and a third array is returned, the ring id per segment (-1: not a ring).

    faces_out: if given (a list), (S,2,3) is appended to it: the outward directions of the two faces at each edge, NaN
    where there is none or more than two."""
    a, b, c = wco[tris[:, 0]], wco[tris[:, 1]], wco[tris[:, 2]]
    n = np.cross(b - a, c - a)
    area = np.linalg.norm(n, axis=1)
    ok = area > 1e-12
    tris, elem, n = tris[ok], elem[ok], n[ok] / area[ok][:, None]
    if not len(tris):
        if rings_out is not None:
            rings_out.append(_rings(wco, np.empty(0, np.int64), np.empty((0, 2), np.int64), np.empty(0, np.int64))[1])
            return np.empty((0, 2, 3)), np.empty(0, np.int64), np.empty(0, np.int64)
        if faces_out is not None:
            faces_out.append(np.empty((0, 2, 3)))
        return np.empty((0, 2, 3)), np.empty(0, np.int64)
    corner_v = tris.reshape(-1)
    q = np.round(wco * WELD_PER_M).astype(np.int64)
    keys = np.column_stack((q[corner_v], np.repeat(elem, 3)))
    _, first, wid = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    wid = wid.reshape(-1, 3)
    vert_of = corner_v[first]  # welded id -> an original vertex
    # A triangle at a notch of a tenth of a millimetre is only a line once its corners are welded. Left in, it made the
    # two beside it look like more than two faces at one edge, and a line went straight across the floor.
    whole = (wid[:, 0] != wid[:, 1]) & (wid[:, 1] != wid[:, 2]) & (wid[:, 2] != wid[:, 0])
    if not whole.all():
        tris, elem, n, wid = tris[whole], elem[whole], n[whole], wid[whole]
    n_tris = len(tris)
    edges = np.concatenate((wid[:, [0, 1]], wid[:, [1, 2]], wid[:, [2, 0]]))
    opposite = np.concatenate((wid[:, 2], wid[:, 0], wid[:, 1]))
    face = np.tile(np.arange(n_tris), 3)
    edges.sort(axis=1)
    key = edges[:, 0].astype(np.int64) * (len(first) + 1) + edges[:, 1]
    order = np.argsort(key, kind="stable")
    _, start, counts = np.unique(key[order], return_index=True, return_counts=True)
    border = order[start[counts == 1]]  # open borders
    picked = [border, order[start[counts > 2]]]  # and non-manifold edges
    two = counts == 2
    i1, i2 = order[start[two]], order[start[two] + 1]
    n1, n2 = n[face[i1]], n[face[i2]]
    angle = np.degrees(np.arccos(np.clip((n1 * n2).sum(1), -1.0, 1.0)))
    edge_point = wco[vert_of[edges[i1, 0]]]
    convex = ((wco[vert_of[opposite[i2]]] - edge_point) * n1).sum(1) < 0
    sharp = np.where(convex, angle > RIDGE_DEGREES, angle > VALLEY_DEGREES)
    if smooth is not None and smooth.any():
        # smooth[e]: element e is a round MEP-like part - see SMOOTH_DEGREES
        sharp = np.where(smooth[elem[face[i1]]], angle > SMOOTH_DEGREES, sharp)
    s1, s2 = n1 @ view, n2 @ view
    s1 = np.where(np.abs(s1) < 1e-6, 0.0, np.sign(s1))
    s2 = np.where(np.abs(s2) < 1e-6, 0.0, np.sign(s2))
    picked.append(i1[drawn := sharp | (s1 != s2)])
    if faces_out is not None:
        lone = np.full((len(picked[0]) + len(picked[1]), 2, 3), np.nan)
        lone[: len(border), 0] = n[face[border]]
        faces_out.append(np.concatenate((lone, np.stack((n1[drawn], n2[drawn]), axis=1))))
    sel = np.concatenate(picked)
    ends = edges[sel]
    seg = np.stack((wco[vert_of[ends[:, 0]]], wco[vert_of[ends[:, 1]]]), axis=1)
    if rings_out is None:
        return seg, elem[face[sel]]
    ring_of = np.full(len(sel), -1, np.int64)
    if smooth is not None and smooth.any() and len(border):
        in_smooth = smooth[elem[face[border]]]
        b = np.nonzero(in_smooth)[0]
        ring_ids, rings = _rings(wco, vert_of, edges[border[b]], elem[face[border[b]]])
        ring_of[b] = ring_ids  # border edges come first in sel
    else:
        rings = _rings(wco, vert_of, np.empty((0, 2), np.int64), np.empty(0, np.int64))[1]
    rings_out.append(rings)
    return seg, elem[face[sel]], ring_of


def _block_name(entity) -> str:
    """The DXF block name of an element's plan symbol: its type's name (as a Revit family type), else its class."""
    element_type = ifcopenshell.util.element.get_type(entity) if entity else None
    return (element_type.Name if element_type and element_type.Name else None) or (
        entity.is_a() if entity else "SYMBOL"
    )


def _wire_segments(mesh: bpy.types.Mesh, matrix: np.ndarray) -> np.ndarray:
    """World-space segments (E,2,3) of a mesh's edges."""
    co = np.empty(len(mesh.vertices) * 3, np.float32)
    mesh.attributes["position"].data.foreach_get("vector", co)
    co = co.reshape(-1, 3).astype(np.float64) @ matrix[:3, :3].T + matrix[:3, 3]
    ev = np.empty(len(mesh.edges) * 2, np.int32)
    mesh.edges.foreach_get("vertices", ev)
    return co[ev.reshape(-1, 2)]


def _link_wire_parts(obj: bpy.types.Object, matrix: np.ndarray, stems: list) -> list | None:
    """(layer stem, world segments) per element of a line-only linked chunk, or None if the lines
    can't be traced to their elements (old cache with mixed classes)."""
    mesh = obj.data
    if not len(mesh.edges):
        return []
    seg = _wire_segments(mesh, matrix)
    n = len(seg)
    if "edge_ids" in obj:
        ends = np.array([int(e) for e in obj["edge_ids"]], np.int64)
    else:
        # Caches built before 2026-12-09 have no edge_ids. Each element's lines use their own
        # contiguous block of vertices, in element order, so an element boundary is where every
        # later edge uses higher vertex indices than every earlier one. Trust it only when that
        # gives exactly one block per element; else fall back to a single shared class.
        ev = np.empty(n * 2, np.int32)
        mesh.edges.foreach_get("vertices", ev)
        ev = ev.reshape(-1, 2)
        lo, hi = ev.min(1), ev.max(1)
        prefix_max = np.maximum.accumulate(hi)
        suffix_min = np.minimum.accumulate(lo[::-1])[::-1]
        cuts = np.nonzero(suffix_min[1:] > prefix_max[:-1])[0] + 1
        if len(cuts) + 1 == len(stems):
            ends = np.append(cuts, n)
        else:
            distinct = {x for x in stems if x}
            if len(distinct) == 1:
                return [(distinct.pop(), seg)]
            return None
    element = np.searchsorted(ends, np.arange(n), side="right")
    parts = []
    for e in np.unique(element):
        if e < len(stems) and stems[e]:
            parts.append((stems[e], seg[element == e]))
    return parts


def clip_to_depth(
    seg: np.ndarray, point: np.ndarray, normal: np.ndarray, depth: float
) -> tuple[np.ndarray, np.ndarray]:
    """Keep the parts of segments between the cut (0) and the view depth: (segments, kept mask)."""
    d0 = (seg[:, 0] - point) @ normal
    d1 = (seg[:, 1] - point) @ normal
    keep = (np.maximum(d0, d1) > 0) & (np.minimum(d0, d1) < depth)
    seg, d0, d1 = seg[keep], d0[keep], d1[keep]
    dd = d1 - d0
    parallel = np.abs(dd) < 1e-12
    safe = np.where(parallel, 1.0, dd)
    t_a, t_b = np.clip(-d0 / safe, 0, 1), np.clip((depth - d0) / safe, 0, 1)
    t0 = np.where(parallel, 0.0, np.minimum(t_a, t_b))
    t1 = np.where(parallel, 1.0, np.maximum(t_a, t_b))
    vec = seg[:, 1] - seg[:, 0]
    out = np.stack((seg[:, 0] + vec * t0[:, None], seg[:, 0] + vec * t1[:, None]), axis=1)
    return out, keep


def _cut_faces(wco: np.ndarray, tris: np.ndarray, normal: np.ndarray) -> np.ndarray:
    """(T,1,3): which way each cut face looks, in the plane of the cut."""
    a, b, c = wco[tris[:, 0]], wco[tris[:, 1]], wco[tris[:, 2]]
    n = np.cross(b - a, c - a)
    n -= np.outer(n @ normal, normal)
    return (n / np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None])[:, None]


def _without_joints(parts: list, axis_x: np.ndarray, axis_y: np.ndarray):
    """(layer, lines) of the walls in parts, without the lines where two of a kind meet (wall_joints.py)."""
    if not parts:
        return
    sizes = [len(p[1]) for p in parts]
    kinds = {k: i for i, k in enumerate(dict.fromkeys((p[0], p[3]) for p in parts))}
    wall = np.repeat(np.arange(len(parts)), sizes)
    kind = np.repeat([kinds[(p[0], p[3])] for p in parts], sizes)
    seg, source = wall_joints.without(
        np.concatenate([p[1] for p in parts]), np.concatenate([p[2] for p in parts]), wall, kind, axis_x, axis_y
    )
    of = wall[source]
    for i in np.unique(of):
        yield parts[i][0], seg[of == i]


def _is_glass(mesh) -> np.ndarray:
    """Of each face."""
    clear = [m is not None and m.diffuse_color[3] < 0.95 for m in mesh.materials] or [False]
    index = np.zeros(len(mesh.polygons), np.int32)
    mesh.polygons.foreach_get("material_index", index)
    return np.array(clear)[np.minimum(index, len(clear) - 1)]


def compute_drawing_lines(
    camera: bpy.types.Object,
    triangles_out: list | None = None,
    silhouette_keys_out: set | None = None,
    blocks_out: list | None = None,
    depth_image_out: list | None = None,
    surfaces_out=None,
    letters_out: list | None = None,
    fills_out: list | None = None,
) -> tuple[dict[str, np.ndarray], str]:
    """Cut and projection lines of everything in the drawing camera's view box, per export layer.

    triangles_out: if given, the world-space triangles (T,3,3) of every drawn element are appended to
    it, for the export's hidden-line depth image (drawing_export.py).
    blocks_out: if given, the 2D plan symbols of own elements (doors, furniture, ...) are not merged into the
    layers but appended as (layer key, segments in the object's own coordinates, world matrix, block name), so
    the export can write each symbol once and place it per element (DXF BLOCK + INSERT, as Revit does).
    depth_image_out: if given, the (DepthImage, depth) made for silhouettes is appended to it, so the export
    can reuse it instead of rendering the same triangles again (perf 2026-12-16).
    surfaces_out: if given, a surface_colours.Surfaces that gets every drawn face with its colour.
    letters_out: if given, the letters of fittings are appended to it, for fitting_letters.write.
    fills_out: if given, a layer_colours.Fills with the coloured layers of what is cut is appended to it."""
    t0 = time.perf_counter()
    point, normal = cut_plane(camera)
    m = camera.matrix_world
    axis_x = np.array(m.col[0][:3]) / np.linalg.norm(m.col[0][:3])
    axis_y = np.array(m.col[1][:3]) / np.linalg.norm(m.col[1][:3])
    frame = camera.data.view_frame(scene=bpy.context.scene)
    half_x = max(abs(v.x) for v in frame)
    half_y = max(abs(v.y) for v in frame)
    depth = max(0.0, camera.data.clip_end - camera.data.clip_start * CUT_OFFSET_FACTOR)
    origin = np.array(m.translation[:])
    depsgraph = bpy.context.evaluated_depsgraph_get()
    per_layer: dict[str, list[np.ndarray]] = {}
    linked_walls: list[np.ndarray] = []
    cons: dict[str, sqlite3.Connection] = {}
    _set_phase(camera)
    n_objects = 0
    n_unmapped = 0
    drawing = tool.Ifc.get_entity(camera) if tool.Ifc.get() else None
    # fork: False on the wall views of a room sheet, where what stands behind the viewer only hides the wall
    in_front = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "LinesInFront") if drawing else None
    if in_front is None:
        # fork 2027-01-01: dash-dotted is for what hangs over a plan. In a section it is the half of the house that was
        # cut away: a beam or a cupboard behind the viewer, drawn across the rooms
        in_front = abs(normal[2]) > 0.5
    target = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing", "TargetView") if drawing else None
    floor = plan_floor.of(camera)
    earths: list | None = [] if target == "ELEVATION_VIEW" and abs(normal[2]) < 0.01 else None
    link_settings = _link_drawing_settings()
    silhouette_links = _link_silhouettes()
    n_silhouette = 0
    all_triangles: list[np.ndarray] = []  # for the visibility image of the silhouettes
    radiators_as_boxes = bpy.context.scene.BIMCad2Properties.radiators_as_boxes
    n_boxed = 0
    # Projection lines of objects with pipe-end rings wait until every ring is known, because a pipe and
    # its bend can sit in different objects: (stems, suffix, segments, element per segment, global ring id).
    pending: list[tuple] = []
    all_rings: list[dict] = []
    n_rings = 0
    n_elems = 0  # global element id offset, so ring matching never pairs an element with itself
    n_joint = 0
    suffix = ""  # "@<aci>" for lines of a link with a print colour
    patterns = surface_patterns.View(tool.Ifc.get_entity(camera) if tool.Ifc.get() else None, point, normal)

    fills = layer_colours.Fills(drawing, point, normal, axis_x, axis_y)
    if fills_out is not None:
        fills_out.append(fills)
    cut = cut_joints.Cut(fills)  # fork 2027-01-02: walls, floors and columns, put together by their materials
    cut.is_plain, cut.plain_colour = crop.is_plain(drawing), crop.plain_colour(drawing)
    pressed: dict[str, np.ndarray] = {}
    under_roof = normal[2] < -0.99 and rafters.shows_hidden(drawing)  # fork: dashed in this plan of the roof
    marks_gap = 0.0  # fork 2027-01-02: metres between the lines on contrast marks, in plans
    if normal[2] < -0.99:
        try:
            pressed = whole_stairs.Pressed(camera, drawing).matrices
        except Exception as e:  # nor may an odd stair
            print(f"Whole stairs: {e!r}")
        if scale := tool.Drawing.get_diagram_scale(camera):
            marks_gap = whole_stairs.HATCH / 1000 / (tool.Drawing.get_scale_ratio(scale["Scale"]) or 1.0)

    def add(name: str, seg: np.ndarray, sil: bool = False) -> None:
        name += suffix
        if len(seg):
            per_layer.setdefault(name, []).append(seg.reshape(-1, 3).astype(np.float32))
            if sil and silhouette_keys_out is not None:
                silhouette_keys_out.add(name)  # the export cleans these layers up (one line per profile)

    wall_parts = {
        "cut": [],
        "projection": [],
    }  # fork: (layer, lines, faces at them, signature) per wall (wall_joints.py)

    def furniture_lines(entity, mesh, matrix):
        """fork: the silhouette of a piece of furniture or a plant; what it hides goes into the triangles."""
        if furniture_symbols.heights(entity) is None:
            return None
        stored = None if mesh is None else _wire_segments(mesh, np.eye(4))
        if normal[2] < -0.99:
            drawn = furniture_symbols.in_plan(entity, matrix, point[2], stored)
        elif abs(normal[2]) < 0.01:
            drawn = furniture_symbols.from_side(entity, matrix, point, normal, axis_x, depth, stored)
        else:
            return None
        if drawn is not None and len(drawn[1]) and not furniture_symbols.is_see_through(entity):
            all_triangles.append(drawn[1])
            if triangles_out is not None:
                triangles_out.append(drawn[1])
            if surfaces_out is not None:
                # presentation drawings: a plant with its leaves, unless a plan cuts through it
                whole = surfaces_out.presentation and (
                    abs(normal[2]) < 0.01 or matrix[2, 3] + furniture_symbols.heights(entity)[1] < point[2]
                )
                if surfaces_out.presentation == presentation.WHITE_MODEL and surfaces_out.add_whole(
                    entity, matrix, point, normal
                ):  # it is lit as a model, so it stands there in the round, also where the cut goes through it
                    of_nature = furniture_symbols.is_plant(ifcopenshell.util.element.get_type(entity) or entity)
                    return (np.empty((0, 2, 3)) if of_nature and abs(normal[2]) < 0.01 else drawn[0]), drawn[1]
                if whole and surfaces_out.add_plant(entity, matrix):
                    return np.empty((0, 2, 3)), drawn[1]
                surfaces_out.add_flat(entity, drawn[1])
        return drawn

    def furniture_details(entity, matrix, stem, above=False):
        """fork 2027-01-01: what a plan shows of a fitting besides its outline: its open door, what a worktop hides of
        it, and its letter."""
        if normal[2] > -0.99:
            return
        lines, letters = furniture_symbols.more_in_plan(entity, matrix, point[2])
        for style, kind in (
            (furniture_symbols.PLAIN, "-projection"),
            (furniture_symbols.DASHED, layer_keys.DASHED),
            (furniture_symbols.HIDDEN, layer_keys.HIDDEN),
        ):
            if style in lines and not (above and style == furniture_symbols.HIDDEN):
                add(f"{stem}{kind}", lines[style])
        if letters_out is not None:
            letters_out.extend((*letter, above) for letter in letters)

    try:
        for inst in itertools.chain(depsgraph.object_instances, _hidden_above_candidates(depsgraph, pressed)):
            obj = inst.object
            if obj.type != "MESH" or obj == camera:
                continue
            matrix = np.array(inst.matrix_world, np.float64)
            if pressed and not inst.is_instance and (press := pressed.get(obj.name)) is not None:
                matrix = press @ matrix
            box = _box_mid_half(obj)  # perf round 2: bound box read once for the three axis tests
            lo, hi = _box_interval_of(box, matrix, normal, point)
            own_symbol = None
            if normal[2] < -0.99 and obj.data is not None and not len(obj.data.polygons) and "guids" not in obj:
                # fork: furniture shown as its flat 2D shape reaches from its underside to its top all the same
                own_symbol = furniture_symbols.heights(tool.Ifc.get_entity(inst.instance_object or obj))
                if own_symbol:
                    lo = point[2] - matrix[2, 3] - own_symbol[1]
                    hi = point[2] - matrix[2, 3] - own_symbol[0]
            is_above = hi <= 0 and lo > -above_cut.ABOVE_RANGE and obj.data is not None and "guids" not in obj
            if (
                in_front is not False
                and not is_above
                and -above_cut.ABOVE_RANGE < hi <= 0
                and obj.data is not None
                and "guids" not in obj
            ):
                # fork: a rafter counts by its foot, for its top is often higher than that
                is_above = rafters.is_ours(tool.Ifc.get_entity(inst.instance_object if inst.is_instance else obj))
            is_above = is_above and in_front is not False
            if getattr(inst, "only_above", False) and not is_above:
                continue
            if (hi <= 0 and not is_above) or lo >= depth:
                continue  # entirely in front of the cut or beyond the view depth
            lo_x, hi_x = _box_interval_of(box, matrix, axis_x, origin)
            lo_y, hi_y = _box_interval_of(box, matrix, axis_y, origin)
            if hi_x < -half_x or lo_x > half_x or hi_y < -half_y or lo_y > half_y:
                continue  # outside the drawing frame
            if is_above:
                # diana-bonsai-fork 2026-12-11: wall cabinets, beams, ceilings above the cut: a dash-dotted
                # outline (cad2/above_cut.py). Own elements only; links are not drawn above the cut yet.
                entity = tool.Ifc.get_entity(inst.instance_object if inst.is_instance else obj)
                stem = _layer_of_entity(entity) if above_cut.is_drawn_above(entity) else None
                if stem and _is_left_out(entity):
                    stem = None
                if (
                    stem
                    and abs(normal[2]) < 0.99
                    and furniture_symbols.is_plant(ifcopenshell.util.element.get_type(entity) or entity)
                ):
                    stem = None  # a plant in front of the section is not part of the view
                if stem and abs(normal[2]) > 0.99 and above_cut.stands_above(entity, point[2]):
                    stem = None
                if stem:
                    suffix = ""
                    tag = layer_keys.tag(_entity_tag(entity))
                    if normal[2] < -0.99:
                        furniture_details(entity, matrix, f"{stem}{tag}", above=True)
                    if len(obj.data.polygons) and normal[2] < -0.99 and furniture_symbols.is_fitting(entity):
                        seg = furniture_symbols.in_plan(entity, matrix, point[2], None)[0]  # as it is below the cut
                    elif len(obj.data.polygons):
                        co, tris, _ = _mesh_arrays(obj.data)
                        wco = co @ matrix[:3, :3].T + matrix[:3, 3]
                        seg = above_cut.outline(wco, tris, point, normal, axis_x, axis_y)
                        if any(entity.is_a(c) for c in above_cut.STEPPED_CLASSES):
                            seg = np.concatenate((seg, above_cut.steps(wco, tris, point, normal, axis_x, axis_y)))
                    else:
                        # its plan symbol (a Plan drawing shows the 2D representation), laid on the cut plane
                        seg = _wire_segments(obj.data, matrix)
                        seg = seg - np.outer((seg.reshape(-1, 3) - point) @ normal, normal).reshape(seg.shape)
                    add(f"{stem}{tag}-above", seg)
                    n_objects += 1
                continue
            is_link_chunk = "guids" in obj and "db" in obj
            suffix = ""
            as_silhouette = None
            link_path = ""
            if is_link_chunk:
                link_path = os.path.normcase(os.path.abspath(obj.get("ifc_filepath", "")))
                link_color = link_settings.get(link_path, 0)
                if link_color is None:
                    continue  # this link is not drawn
                suffix = f"@{link_color}" if link_color else ""
                as_silhouette = silhouette_links.get(link_path)  # None, "ELEMENT" or "LINK"
                try:
                    stems = _link_layers(list(obj["guids"]), obj["db"], cons)
                except sqlite3.Error:
                    continue
                if not any(stems):
                    continue
                # the status letter rides along in the layer stem ("IfcWall~R")
                tags = _link_tags(list(obj["guids"]), obj["db"], cons)
                stems = [f"{s}{layer_keys.tag(_phase_letter(t))}" if s else s for s, t in zip(stems, tags)]
                if _phase["hidden"]:
                    # the drawing's phase leaves these out: an empty stem drops the element's faces below
                    link_statuses = _link_statuses(list(obj["guids"]), obj["db"], cons)
                    stems = [None if st_ in _phase["hidden"] else s for s, st_ in zip(stems, link_statuses)]
                    if not any(stems):
                        continue
                boxed = _link_boxed(list(obj["guids"]), obj["db"], cons) if radiators_as_boxes else []
                if obj.data is not None and not len(obj.data.polygons):
                    # A linked 2D chunk: plan symbols swapped in for a Plan drawing (doors, furniture).
                    parts = _link_wire_parts(obj, matrix, stems)
                    if parts is None:
                        n_unmapped += 1
                    else:
                        n_objects += 1
                        for stem, seg in parts:
                            if floor is not None and stem.startswith("IfcDoor"):  # like own doors, by height only
                                seg = seg[seg[:, :, 2].min(axis=1) >= floor.level - plan_floor.REACH]
                            add(f"{stem}-projection", seg - normal * PROJECTION_LIFT)
                    continue
                # Polygon index where each element's faces end (cumulative, as written by LoadLink).
                ends = np.array(
                    [int(e) for e in tool.Project.Link.get_linked_element_guid_ids(obj, skip_hidden=True)], np.int64
                )
            else:
                entity = tool.Ifc.get_entity(inst.instance_object if inst.is_instance else obj) or (
                    tool.Ifc.get_entity(obj.original) if obj.original else None
                )
                stem = _layer_of_entity(entity) if entity else None
                if not stem or _is_left_out(entity):
                    continue
                stems = [f"{stem}{layer_keys.tag(_entity_tag(entity))}"]
                boxed = [radiators_as_boxes and _is_boxed_entity(entity)]
            mesh = obj.data
            if not mesh:
                continue
            if not len(mesh.polygons):
                # A 2D symbol (e.g. a door's plan representation: swing arc and leaf, lines only).
                # The export puts these on "<class>-projection" (checked in a real exported DXF,
                # 2026-12-09: the door symbols were on IfcDoor-projection).
                drawn = None if is_link_chunk or not len(mesh.edges) else furniture_lines(entity, mesh, matrix)
                if drawn is not None:
                    add(f"{stems[0]}-projection", drawn[0])
                    furniture_details(entity, matrix, stems[0])
                    n_objects += 1
                elif not is_link_chunk and len(mesh.edges):
                    if not plan_floor.shows(floor, entity, matrix[2, 3]):
                        continue
                    kind = "-cut" if _symbol_is_cut(entity, lo) else "-projection"
                    if blocks_out is not None:
                        blocks_out.append(
                            (f"{stems[0]}{kind}", _wire_segments(mesh, np.eye(4)), matrix, _block_name(entity))
                        )
                    else:
                        add(f"{stems[0]}{kind}", _wire_segments(mesh, matrix) - normal * PROJECTION_LIFT)
                    n_objects += 1
                continue
            co, tris, poly = _mesh_arrays(mesh)
            if not len(tris):
                continue
            n_objects += 1
            if is_link_chunk:
                elem = np.searchsorted(ends, poly, side="right")
                valid = np.array([bool(x) for x in stems] + [False])[np.minimum(elem, len(stems))]
                tris, poly, elem = tris[valid], poly[valid], elem[valid]
            else:
                elem = np.zeros(len(tris), np.int64)
            wco = co @ matrix[:3, :3].T + matrix[:3, 3]
            if under_roof and lo >= 0 and not is_link_chunk and rafters.is_ours(entity):
                add(f"{stems[0]}-above", above_cut.outline(wco, tris, point, normal, axis_x, axis_y))
                continue
            if not is_link_chunk:
                # fork: furniture and plants are drawn as their silhouette (furniture/symbols.py)
                drawn = furniture_lines(entity, None, matrix)
                if drawn is not None:
                    add(f"{stems[0]}-projection", drawn[0])
                    furniture_details(entity, matrix, stems[0])
                    continue
            if surfaces_out is not None:
                surfaces_out.add(mesh, matrix, wco, tris, poly, elem, normal, point, stems)
            # fork: the joints of tiled and boarded surfaces, from their materials (surface_pattern)
            try:
                for seg in (
                    patterns.linked(obj, co, tris, elem, matrix)
                    if is_link_chunk
                    else (patterns.lines(entity, co, tris, matrix),)
                ):
                    seg, _ = clip_to_depth(seg, point, normal, depth)
                    add(surface_patterns.KEY, seg - normal * PROJECTION_LIFT)
            except Exception as e:  # a pattern must never stop a drawing
                print(f"Material patterns: {obj.name}: {e!r}")
            if any(boxed):
                is_boxed = np.array(list(boxed) + [False] * (len(stems) + 1 - len(boxed)))
                n_boxed += len(np.unique(elem[is_boxed[elem]]))
                wco, tris, elem = replace_with_boxes(wco, tris, elem, is_boxed, normal, axis_x, axis_y)
                co, matrix = wco, np.eye(4)  # the boxes are built in world space
            if marks_gap and not is_link_chunk and whole_stairs.is_contrast(entity):
                seg, _ = clip_to_depth(whole_stairs.hatch(wco, tris, marks_gap), point, normal, depth)
                add(surface_patterns.KEY, seg - normal * PROJECTION_LIFT)
            # fork: ground and water have no corners to draw: height curves in plans, their outline in other views
            curves = _link_terrain(list(obj["guids"]), obj["db"], cons) if is_link_chunk else [terrain_curves(entity)]
            wall_kind = wall_joints.signature(entity) if not is_link_chunk and entity.is_a("IfcWall") else None
            if lo < 0 < hi:
                seg, tri_idx = slice_mesh(co, tris, matrix, point, normal)
                tri_elem = elem[tri_idx]
                joined = False
                if not is_link_chunk and entity is not None and curves[0] is None:
                    status = layer_keys.tag(_entity_tag(entity))
                    try:
                        joined = cut.add(entity, f"{stems[0]}-cut", f"{stems[0]}-projection", status, seg, matrix)
                    except Exception as e:  # an odd body must never stop a drawing
                        print(f"Layers that are cut: {obj.name}: {e!r}")
                for e in np.unique(tri_elem):
                    whole = None  # in an elevation: the earth without the holes for floors and pavings
                    if curves[e] is not None and curves[e] >= 0 and stems[e]:
                        own = {} if is_link_chunk else ground_line.data_of(entity)
                        if earths is not None and (earth := ground_line.earth(own, matrix, point, axis_x, half_x)):
                            earths.append(earth)
                            whole = ground_line.outline(earth, point, axis_x)
                        line = ground_line.surface(seg[tri_elem == e], wco[tris[tri_idx[tri_elem == e]]], own, matrix)
                        add(f"{layer_keys.GROUND_STEM}{stems[e][stems[e].find(layer_keys.TAG) :]}-cut", line)
                    elif joined:
                        pass
                    elif is_link_chunk and stems[e] and cut.takes(stems[e]):
                        of_e = seg[tri_elem == e]
                        if stems[e].startswith("IfcWall"):
                            linked_walls.append(of_e)
                        status = stems[e][i:] if (i := stems[e].find(layer_keys.TAG)) >= 0 else ""
                        key = f"{stems[e]}-cut{suffix}"
                        if not cut.add_linked(
                            stems[e], key, bool(as_silhouette), status, of_e, obj["guids"][e], obj["db"]
                        ):
                            add(f"{stems[e]}-cut", of_e, sil=bool(as_silhouette))
                    elif wall_kind is None:
                        add(f"{stems[e]}-cut", seg[tri_elem == e], sil=bool(as_silhouette))
                    else:
                        wall_parts["cut"].append((stems[0], seg, _cut_faces(wco, tris[tri_idx], normal), wall_kind))
                    if curves[e] is not None and curves[e] >= 0:
                        # fork: the cut took the ground's front away: what stands in the earth behind is still hidden
                        ground = seg[tri_elem == e] if whole is None else whole
                        earth = cut_face(ground, point + normal * EARTH_BEHIND, normal, axis_x, axis_y)
                        all_triangles.append(earth)
                        if triangles_out is not None:
                            triangles_out.append(earth)
                    if surfaces_out is not None:
                        of_e = tri_elem == e
                        surfaces_out.add_cut(
                            seg[of_e], point, normal, axis_x, axis_y, stems[e], mesh, np.unique(poly[tri_idx[of_e]])
                        )
                if not is_link_chunk and rafters.is_ours(entity):  # fork: a timber cut across has a cross
                    add(
                        surface_patterns.KEY,
                        rafters.cross(entity, seg, point, axis_x, axis_y) - normal * PROJECTION_LIFT,
                    )
                if not is_link_chunk and not joined:
                    try:
                        fills.add(entity, seg, matrix, rafters.is_ours(entity))
                    except Exception as e:  # a colour must never stop a drawing
                        print(f"Layer colours: {obj.name}: {e!r}")
                if not is_link_chunk and entity is not None and entity.is_a("IfcWall"):
                    # a fire compartment boundary: a line along the wall's middle (cad2/fire_lines.py)
                    ei = fire_lines.rating(entity)
                    if ei:
                        from bonsai.bim.module.model import curved_wall

                        add(
                            fire_lines.layer_key(ei),
                            fire_lines.centre_line(seg, matrix, curved_wall.arc_of(entity)) - normal * PROJECTION_LIFT,
                        )
            world_tris = wco[tris].astype(np.float32)
            if not is_link_chunk and abs(normal[2]) < 0.01 and furniture_symbols.is_see_through(entity):
                world_tris = world_tris[~_is_glass(mesh)[poly]]  # fork: a shower is seen through its glass
            all_triangles.append(world_tris)
            if triangles_out is not None:
                triangles_out.append(world_tris)
            smooth = np.array([is_smooth_class(st) for st in stems] + [False])
            edge_tris, edge_elem = tris, elem
            if surfaces_out is not None and (joints := _mosaic(mesh, poly)) is not None:
                edge_tris, edge_elem = tris[~joints], elem[~joints]
            for e, step in enumerate(curves):
                if step is None or not stems[e]:
                    continue
                mine = elem == e
                if normal[2] < -0.99 and step >= 0:
                    seg = terrain_lines(wco, tris[mine], map_interval(step, camera))
                else:
                    seg = (water_outline if step < 0 else terrain_outline)(wco, tris[mine], normal)
                seg, _ = clip_to_depth(seg, point, normal, depth)
                add(f"{stems[e]}-projection", seg - normal * PROJECTION_LIFT)
                edge_tris, edge_elem = edge_tris[edge_elem != e], edge_elem[edge_elem != e]
            if not len(edge_tris):
                continue
            if wall_kind is not None:
                faces: list[np.ndarray] = []
                seg, _ = feature_edges(wco, edge_tris, edge_elem, normal, faces_out=faces)
                wall_parts["projection"].append((stems[0], seg, faces[0], wall_kind))
                n_elems += len(stems) + 1
                continue
            rings: list[dict] = []
            seg, seg_elem, seg_ring = feature_edges(wco, edge_tris, edge_elem, normal, smooth, rings_out=rings)
            sil_job = (
                (wco, tris, elem, as_silhouette, link_path) if as_silhouette else None
            )  # outlines: after the loop (visibility)
            seg, kept = clip_to_depth(seg, point, normal, depth)
            seg_elem, seg_ring = seg_elem[kept], seg_ring[kept]
            seg = seg - normal * PROJECTION_LIFT
            if len(rings[0]["centre"]) or as_silhouette:
                ring_data = dict(rings[0])
                ring_data["elem"] = ring_data["elem"] + n_elems
                all_rings.append(ring_data)
                seg_ring = np.where(seg_ring >= 0, seg_ring + n_rings, -1)
                n_rings += len(ring_data["centre"])
                pending.append([stems, suffix, seg, seg_elem, seg_ring, sil_job])
            else:
                for e in np.unique(seg_elem):
                    add(f"{stems[e]}-projection", seg[seg_elem == e])
            n_elems += len(stems) + 1
        suffix = ""
        cut.solve(cons)
        between_layers = []
        for key, seg, thin, outlined in cut.lines():
            if thin:
                between_layers.append((key, seg - normal * PROJECTION_LIFT))
            else:
                add(key, seg, sil=outlined)
        for name, parts in wall_parts.items():
            for stem, seg in _without_joints(parts, axis_x, axis_y):
                if name == "projection":
                    seg = clip_to_depth(seg, point, normal, depth)[0] - normal * PROJECTION_LIFT
                add(f"{stem}-{name}", seg)
        if any(p[5] is not None for p in pending):
            # Silhouettes from visible faces only: one hidden-line image of everything drawn.
            from bonsai.bim.module.cad2.drawing_export import DepthImage

            image = DepthImage(camera, np.concatenate(all_triangles), depth)
            if depth_image_out is not None:
                depth_image_out.append((image, depth))
            sil_jobs = [job for job in pending if job[5] is not None]
            visibles = []
            for job in sil_jobs:
                wco, tris = job[5][0], job[5][1]
                a, b, c = wco[tris[:, 0]], wco[tris[:, 1]], wco[tris[:, 2]]
                centre = (a + b + c) / 3
                visible = np.zeros(len(tris), bool)
                for corner in (None, a, b, c):  # the centre, and halfway to each corner
                    sample = centre if corner is None else (centre + corner) / 2
                    visible |= image.visible_points(sample - normal * PROJECTION_LIFT)
                visibles.append(visible)
            # Whole-link silhouettes: every chunk of the link in one merge, so the outline crosses chunks.
            # Element ids are made unique over the chunks, then the result is split back per chunk.
            results: dict[int, tuple] = {}
            per_link: dict[str, list[int]] = {}
            for i, job in enumerate(sil_jobs):
                if job[5][3] == "LINK":
                    per_link.setdefault(job[5][4], []).append(i)
                else:
                    wco, tris, elem = job[5][:3]
                    results[i] = cached_silhouette_segments(
                        wco, tris, elem, point, normal, axis_x, axis_y, depth, visibles[i]
                    )
            for members in per_link.values():
                offs, wcos, triss, elems, vis = 0, [], [], [], []
                elem_base, base = [], 0
                for i in members:
                    wco, tris, elem = sil_jobs[i][5][:3]
                    wcos.append(wco)
                    triss.append(tris + offs)
                    elems.append(elem + base)
                    vis.append(visibles[i])
                    elem_base.append(base)
                    offs += len(wco)
                    base += len(sil_jobs[i][0]) + 1
                sil, sil_elem, no_outline = cached_silhouette_segments(
                    np.concatenate(wcos),
                    np.concatenate(triss),
                    np.concatenate(elems),
                    point,
                    normal,
                    axis_x,
                    axis_y,
                    depth,
                    np.concatenate(vis),
                    whole_link=True,
                )
                bounds = elem_base + [base]
                for k, i in enumerate(members):
                    lo_e, hi_e = bounds[k], bounds[k + 1]
                    mine = (sil_elem >= lo_e) & (sil_elem < hi_e)
                    results[i] = (
                        sil[mine],
                        sil_elem[mine] - lo_e,
                        {e - lo_e for e in no_outline if lo_e <= e < hi_e},
                    )
            for i, job in enumerate(sil_jobs):
                sil, sil_elem, no_outline = results[i]
                n_silhouette += len(np.unique(sil_elem))
                sil, kept = clip_to_depth(sil, point, normal, depth)
                sil, sil_elem = sil - normal * PROJECTION_LIFT, sil_elem[kept]
                # Edge-on elements keep their normal lines (a riser's circle seen from above).
                _, _, seg, seg_elem, seg_ring, _ = job
                fallback = np.isin(seg_elem, list(no_outline))
                job[2] = np.concatenate((sil, seg[fallback]))
                job[3] = np.concatenate((sil_elem, seg_elem[fallback]))
                job[4] = np.concatenate((np.full(len(sil), -2, np.int64), seg_ring[fallback]))  # -2: outline
        if pending:
            empty_rings = {
                "centre": np.empty((0, 3)),
                "normal": np.empty((0, 3)),
                "radius": np.empty(0),
                "elem": np.empty(0, np.int64),
            }
            merged = {
                k: np.concatenate([empty_rings[k]] + [r[k] for r in all_rings])
                for k in ("centre", "normal", "radius", "elem")
            }
            joint = joint_rings(merged, normal)
            n_joint = int(joint.sum())
            for stems, suffix, seg, seg_elem, seg_ring, sil_job in pending:
                # fork (2026-12-16): only lines of a ring look the ring up; with silhouettes but no pipe rings in
                # the view `joint` is empty and indexing it with 0 crashed Create Drawing (IndexError).
                keep = seg_ring < 0
                keep[~keep] = ~joint[seg_ring[~keep]]
                outline = seg_ring == -2
                if outline.any():
                    keep[outline] = ~on_joint_lines(seg[outline], merged, joint, axis_x, axis_y)
                seg, seg_elem = seg[keep], seg_elem[keep]
                for e in np.unique(seg_elem):
                    add(f"{stems[e]}-projection", seg[seg_elem == e], sil=sil_job is not None)
        for name, parts in per_layer.items():
            if name.split("@")[0].endswith("-projection") and cut.takes(name):
                per_layer[name] = [
                    cut.outside(np.concatenate(parts).reshape(-1, 2, 3)).reshape(-1, 3).astype(np.float32)
                ]
        for key, seg in between_layers:
            add(key, seg)
    finally:
        for con in cons.values():
            con.close()
    result = {name: np.concatenate(parts) for name, parts in per_layer.items()}
    if earths:  # fork 2027-01-01: the view stands in front of the house, and may cut a paving there: not its underside
        under = shapely.union_all(earths)
        for k, lines in result.items():
            stem = split_layer_key(k)[0]
            if stem.endswith(("-cut", "-projection")) and not stem.startswith(layer_keys.GROUND_STEM):
                result[k] = ground_line.in_the_open(lines, under, point, axis_x).reshape(-1, 3)
    try:
        room_lines.add(result, point, normal)
    except Exception as e:  # nor may these
        print(f"Borders between rooms: {e!r}")
    fire_keys = [k for k in result if fire_lines.ei_of_key(k)]
    if cut.is_plain:
        for k in [k for k in result if k in fire_keys or k == room_lines.KEY]:
            del result[k]
    elif fire_keys:
        try:
            fire_cells.add_borders(result, linked_walls, point, normal)
        except Exception as e:  # a boundary must never stop a drawing
            print(f"Fire boundaries in linked walls: {e!r}")
        wall_cuts = [a for k, a in result.items() if split_layer_key(k)[0].startswith("IfcWall") and k.endswith("-cut")]
        if wall_cuts:
            cuts = np.concatenate(wall_cuts).reshape(-1, 2, 3)
            past, bodies = 0.0, cut.covered("IfcWall")
            if fire_lines.looks()[1] and (scale := tool.Drawing.get_diagram_scale(camera)):
                past = fire_lines.PAST / 1000 / (tool.Drawing.get_scale_ratio(scale["Scale"]) or 1.0)
            for k in fire_keys:
                seg = result[k].reshape(-1, 2, 3)
                seg = fire_lines.extend_through_walls(seg, cuts, point, normal, axis_x, axis_y, past, bodies)
                result[k] = seg.reshape(-1, 3).astype(np.float32)
    if (edge := crop.of(drawing)) is not None:
        result = crop.apply(edge, origin, axis_x, axis_y, result, blocks_out, letters_out, fills)
    n_cut = sum(len(a) for k, a in result.items() if split_layer_key(k)[0].endswith("-cut")) // 2
    n_proj = sum(len(a) for k, a in result.items() if split_layer_key(k)[0].endswith("-projection")) // 2
    stats = (
        f"{n_cut} cut + {n_proj} projection lines, {len(result)} layers, {n_objects} objects, "
        f"{(time.perf_counter() - t0):.2f} s"
    )
    if n_boxed:
        stats += f", {n_boxed} radiators as boxes"
    if n_joint:
        stats += f", {n_joint} pipe joints"
    if n_silhouette:
        stats += f", {n_silhouette} as silhouettes"
    if n_unmapped:
        stats += f" - {n_unmapped} linked 2D objects skipped: rebuild their link cache"
    return result, stats


# --- colours ----------------------------------------------------------------------------------------


def _background_is_dark() -> bool:
    try:
        c = bpy.context.preferences.themes[0].view_3d.space.gradients.high_gradient
        return (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) < 0.5
    except Exception:
        return True


def aci_rgba(aci: int, dark_background: bool) -> tuple[float, float, float, float]:
    """AutoCAD Colour Index -> viewport colour. 7 (and ByLayer/ByBlock) is white on dark, black on light."""
    if aci in (0, 7, 256) or not 1 <= aci <= 255:
        return (1.0, 1.0, 1.0, 1.0) if dark_background else (0.0, 0.0, 0.0, 1.0)
    from ezdxf.colors import aci2rgb

    r, g, b = aci2rgb(aci)
    return (r / 255, g / 255, b / 255, 1.0)


def _layer_styles() -> dict:
    try:
        return {ls.name: ls for ls in tool.Drawing.get_document_props().layer_styles}
    except Exception:
        return {}


def _styles_fingerprint(styles: dict) -> tuple:
    return tuple((n, ls.visible, ls.dxf_color, round(ls.line_weight, 3)) for n, ls in styles.items())


def _fill_canvases(show_weights: bool, styles: dict) -> None:
    from bonsai.bim.module.drawing.operator import layer_style

    _canvas.clear()
    _proj_canvas.clear()
    dark = _background_is_dark()
    for key, pts in _state["layers"].items():
        name, link_color = split_layer_key(key)
        if name.endswith((layer_keys.DASHED, layer_keys.HIDDEN)):  # fork: the pen of the piece's other lines
            name = name.rpartition("-")[0] + "-projection"
        ls = layer_style(name, styles)
        if not ls.visible:
            continue
        fixed = fixed_layer(key)
        office_aci = fixed[1][0] if fixed else 0
        aci = link_color or office_aci or ls.dxf_color
        color = aci_rgba(aci, dark)
        # Printed weight from the office pen of this colour (plot_styles), so screen = paper.
        weight = plot_styles.resolve(aci, ls.line_weight)[1]
        width = max(1.0, weight * PX_PER_MM) if show_weights else 1.0
        canvas = _canvas if name.endswith("-cut") else _proj_canvas
        canvas.add_segments(pts.tolist(), color, width)


# --- refresh scheduling and drawing ----------------------------------------------------------------


def _geom_key(scene: bpy.types.Scene, camera: bpy.types.Object) -> tuple:
    m = camera.matrix_world
    return (
        camera.name,
        tuple(round(v, 5) for row in m for v in row),
        round(camera.data.clip_start, 6),
        scene.BIMCad2Properties.refresh_count,
        scene.BIMCad2Properties.radiators_as_boxes,
        # A link's print colour or drawing eye changes which layer keys its lines get.
        tuple(sorted(_link_drawing_settings().items())),
        tuple(sorted(_link_silhouettes().items())),
    )


def _redraw_3d_views() -> None:
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def _compute_timer():
    key = _state["pending_key"]
    scene = bpy.context.scene
    camera = scene.camera
    if camera is None or key is None:
        _state["pending_key"] = None
        return None
    if _geom_key(scene, camera) != key:
        # The camera is still moving: wait until it has been still for one more interval.
        _state["pending_key"] = _geom_key(scene, camera)
        return 0.3
    _state["pending_key"] = None
    try:
        layers, stats = compute_drawing_lines(camera)
    except Exception as e:  # never leave a broken timer running
        layers, stats = {}, f"Failed: {e}"
    _state["layers"] = layers
    _state["stats"] = stats
    _state["geom_key"] = key
    _state["version"] += 1
    _redraw_3d_views()
    return None


def request_refresh() -> None:
    _state["geom_key"] = None


def is_shown(scene: bpy.types.Scene) -> bool:
    props = getattr(scene, "BIMCad2Properties", None)
    return bool(props and props.show_drawing_lines and scene.camera and tool.Drawing.is_drawing_active())


def draw_callback() -> None:
    scene = bpy.context.scene
    props = getattr(scene, "BIMCad2Properties", None)
    if not props or not props.show_drawing_lines:
        return
    camera = scene.camera
    if camera is None or camera.type != "CAMERA" or not tool.Blender.get_ifc_definition_id(camera):
        return
    key = _geom_key(scene, camera)
    if key != _state["geom_key"]:
        if _state["pending_key"] is None:
            _state["pending_key"] = key
            bpy.app.timers.register(_compute_timer, first_interval=0.3)
        return  # old lines belong to another cut: show nothing until the new ones are ready
    decorators = _bonsai_decorator_handles()
    if decorators != _state.get("decorators") and not bpy.app.timers.is_registered(_move_to_top):
        # A Bonsai decorator was (re)installed after us: move on top (not from inside a draw callback).
        bpy.app.timers.register(_move_to_top, first_interval=0.0)
    styles = _layer_styles()
    if _canvas.needs_rebuild((_state["version"], _styles_fingerprint(styles), props.show_line_weights)):
        _fill_canvases(props.show_line_weights, styles)
    gpu.state.blend_set("ALPHA")
    # Projection lines: always depth tested, so edges behind other elements stay hidden.
    gpu.state.depth_test_set("LESS_EQUAL")
    _proj_canvas.draw(bpy.context)
    # Through the drawing camera nothing lies in front of the cut, but the cut elements' own side faces
    # run through it towards the camera (from the 2 mm near clip on), so a depth test would hide every
    # cut line behind its own element. Orbiting freely, the model above the cut should hide them.
    rv3d = bpy.context.region_data
    through_camera = rv3d is not None and rv3d.view_perspective == "CAMERA"
    gpu.state.depth_test_set("NONE" if through_camera else "LESS_EQUAL")
    _canvas.draw(bpy.context)
    gpu.state.depth_test_set("NONE")
    gpu.state.blend_set("NONE")


def _bonsai_decorator_handles() -> tuple:
    """Handles of Bonsai's own POST_VIEW decorators that Activate Drawing switches on. Blender draws
    handlers in the order they were added, so one added after ours paints over our lines: the
    CutDecorator's black outlines covered every cut wall of the active model (Martin 2026-12-09)."""
    try:
        from bonsai.bim.module.drawing import decoration

        return (decoration.CutDecorator.installed,)
    except Exception:
        return ()


def _move_to_top():
    """Re-add our draw handler so it is drawn last, on top of decorators added after it."""
    global _handle
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
        _handle = bpy.types.SpaceView3D.draw_handler_add(draw_callback, (), "WINDOW", "POST_VIEW")
        _state["decorators"] = _bonsai_decorator_handles()
        _redraw_3d_views()
    return None


def install() -> None:
    global _handle
    if _handle is None:
        _handle = bpy.types.SpaceView3D.draw_handler_add(draw_callback, (), "WINDOW", "POST_VIEW")
        _state["decorators"] = _bonsai_decorator_handles()


def uninstall() -> None:
    global _handle
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
        _handle = None
    if bpy.app.timers.is_registered(_compute_timer):
        bpy.app.timers.unregister(_compute_timer)
    if bpy.app.timers.is_registered(_move_to_top):
        bpy.app.timers.unregister(_move_to_top)
    _state["pending_key"] = None
    _state["geom_key"] = None
    _state["layers"] = {}
    _canvas.clear()
    _proj_canvas.clear()
