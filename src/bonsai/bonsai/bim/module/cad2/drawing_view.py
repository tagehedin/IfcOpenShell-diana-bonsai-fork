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
IfcWallLoadBearing and IfcWallExternalLoadBearing. A layer that is hidden in the list is not drawn
(the export drops it too). A layer missing from the list, or with colour 256 (ByLayer) or 0
(ByBlock), shows as ACI 7, like a CAD program shows a layer without its own colour.

Cost model: slicing runs once (in a timer, never inside the draw callback) when the drawing camera
moves or the user presses Refresh; colour/weight changes only rebuild the cached GPU batches; each
redraw just draws the cached batches. Model edits do NOT refresh automatically yet (Refresh button).
Known gap: the drawing's own include/exclude filters are not applied yet (every element the plane
crosses is shown), except a fixed list of classes that are never drawn as cut elements.
"""

from __future__ import annotations

import os
import sqlite3
import time

import bpy
import gpu
import numpy as np
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.cad2 import plot_styles
from bonsai.bim.module.cad2.cad2engine import Cad2Canvas

# Never shown as cut lines (spaces are drawn by the export as room polygons, not as cut elements).
SKIP_CLASSES = frozenset(
    {"IfcSpace", "IfcOpeningElement", "IfcAnnotation", "IfcVirtualElement", "IfcGrid", "IfcGridAxis"}
)
WALL_CLASSES = frozenset({"IfcWall", "IfcWallStandardCase", "IfcWallElementedCase"})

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


def _layer_of_entity(entity) -> str | None:
    """Layer stem of an element (the export adds "-cut" / "-projection"), None if never drawn."""
    cls = entity.is_a()
    # Only real elements: type objects (IfcColumnType etc.) can have geometry in the scene, but the
    # export never draws them.
    if cls in SKIP_CLASSES or not entity.is_a("IfcProduct"):
        return None
    if entity.is_a("IfcWall"):
        import ifcopenshell.util.element

        pset = ifcopenshell.util.element.get_psets(entity).get("Pset_WallCommon", {})
        sub = wall_layer_class(bool(pset.get("IsExternal", False)), bool(pset.get("LoadBearing", False)))
        if sub:
            cls = sub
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
    wall_ids = [i for i, c in info.values() if c in WALL_CLASSES]
    flags: dict[int, dict[str, bool]] = {}
    if wall_ids:
        marks = ",".join("?" * len(wall_ids))
        for element_id, name, value in con.execute(
            "SELECT element_id, name, value FROM properties WHERE set_name = 'Pset_WallCommon' "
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
        layers.append(cls)
    return layers


# --- slicing --------------------------------------------------------------------------------------


def split_layer_key(name: str) -> tuple[str, int | None]:
    """ "IfcFlowSegment-projection@8" -> ("IfcFlowSegment-projection", 8): a link's print colour override
    rides along in the layer key; the lines stay on their normal layer."""
    base, _, aci = name.partition("@")
    return base, (int(aci) if aci else None)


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
    bb = obj.bound_box
    lo, hi = np.array(bb[0][:]), np.array(bb[6][:])
    rot_axis = matrix[:3, :3].T @ axis
    centre = rot_axis @ ((lo + hi) * 0.5) + axis @ (matrix[:3, 3] - origin)
    radius = np.abs(rot_axis) @ ((hi - lo) * 0.5)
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


WELD_PER_M = 2000  # vertices closer than 0.5 mm (within one element) count as one
# Projection lines are lifted this far towards the camera so they win the depth test against the
# face they lie on, but stay behind the 2 mm near clip (they start 4 mm from the camera).
PROJECTION_LIFT = 0.001


def feature_edges(
    wco: np.ndarray, tris: np.ndarray, elem: np.ndarray, view: np.ndarray, smooth: np.ndarray | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """Edges worth drawing of a triangle mesh in world space: (segments (S,2,3), element per segment).

    Vertices are welded per element first, because triangulated IFC meshes often repeat vertices per
    face; without welding every triangle diagonal would look like an open border."""
    a, b, c = wco[tris[:, 0]], wco[tris[:, 1]], wco[tris[:, 2]]
    n = np.cross(b - a, c - a)
    area = np.linalg.norm(n, axis=1)
    ok = area > 1e-12
    tris, elem, n = tris[ok], elem[ok], n[ok] / area[ok][:, None]
    if not len(tris):
        return np.empty((0, 2, 3)), np.empty(0, np.int64)
    corner_v = tris.reshape(-1)
    q = np.round(wco * WELD_PER_M).astype(np.int64)
    keys = np.column_stack((q[corner_v], np.repeat(elem, 3)))
    _, first, wid = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    wid = wid.reshape(-1, 3)
    vert_of = corner_v[first]  # welded id -> an original vertex
    n_tris = len(tris)
    edges = np.concatenate((wid[:, [0, 1]], wid[:, [1, 2]], wid[:, [2, 0]]))
    opposite = np.concatenate((wid[:, 2], wid[:, 0], wid[:, 1]))
    face = np.tile(np.arange(n_tris), 3)
    edges.sort(axis=1)
    key = edges[:, 0].astype(np.int64) * (len(first) + 1) + edges[:, 1]
    order = np.argsort(key, kind="stable")
    _, start, counts = np.unique(key[order], return_index=True, return_counts=True)
    picked = [order[start[counts != 2]]]  # open borders and non-manifold edges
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
    picked.append(i1[sharp | (s1 != s2)])
    sel = np.concatenate(picked)
    ends = edges[sel]
    seg = np.stack((wco[vert_of[ends[:, 0]]], wco[vert_of[ends[:, 1]]]), axis=1)
    return seg, elem[face[sel]]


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


def compute_drawing_lines(
    camera: bpy.types.Object, triangles_out: list | None = None
) -> tuple[dict[str, np.ndarray], str]:
    """Cut and projection lines of everything in the drawing camera's view box, per export layer.

    triangles_out: if given, the world-space triangles (T,3,3) of every drawn element are appended to
    it, for the export's hidden-line depth image (drawing_export.py)."""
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
    cons: dict[str, sqlite3.Connection] = {}
    n_objects = 0
    n_unmapped = 0
    link_settings = _link_drawing_settings()
    suffix = ""  # "@<aci>" for lines of a link with a print colour

    def add(name: str, seg: np.ndarray) -> None:
        name += suffix
        if len(seg):
            per_layer.setdefault(name, []).append(seg.reshape(-1, 3).astype(np.float32))

    try:
        for inst in depsgraph.object_instances:
            obj = inst.object
            if obj.type != "MESH" or obj == camera:
                continue
            matrix = np.array(inst.matrix_world, np.float64)
            lo, hi = _box_interval(obj, matrix, normal, point)
            if hi <= 0 or lo >= depth:
                continue  # entirely in front of the cut or beyond the view depth
            lo_x, hi_x = _box_interval(obj, matrix, axis_x, origin)
            lo_y, hi_y = _box_interval(obj, matrix, axis_y, origin)
            if hi_x < -half_x or lo_x > half_x or hi_y < -half_y or lo_y > half_y:
                continue  # outside the drawing frame
            is_link_chunk = "guids" in obj and "db" in obj
            suffix = ""
            if is_link_chunk:
                link_path = os.path.normcase(os.path.abspath(obj.get("ifc_filepath", "")))
                link_color = link_settings.get(link_path, 0)
                if link_color is None:
                    continue  # this link is not drawn
                suffix = f"@{link_color}" if link_color else ""
                try:
                    stems = _link_layers(list(obj["guids"]), obj["db"], cons)
                except sqlite3.Error:
                    continue
                if not any(stems):
                    continue
                if obj.data is not None and not len(obj.data.polygons):
                    # A linked 2D chunk: plan symbols swapped in for a Plan drawing (doors, furniture).
                    parts = _link_wire_parts(obj, matrix, stems)
                    if parts is None:
                        n_unmapped += 1
                    else:
                        n_objects += 1
                        for stem, seg in parts:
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
                if not stem:
                    continue
                stems = [stem]
            mesh = obj.data
            if not mesh:
                continue
            if not len(mesh.polygons):
                # A 2D symbol (e.g. a door's plan representation: swing arc and leaf, lines only).
                # The export puts these on "<class>-projection" (checked in a real exported DXF,
                # 2026-12-09: the door symbols were on IfcDoor-projection).
                if not is_link_chunk and len(mesh.edges):
                    add(f"{stems[0]}-projection", _wire_segments(mesh, matrix) - normal * PROJECTION_LIFT)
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
            if lo < 0 < hi:
                seg, tri_idx = slice_mesh(co, tris, matrix, point, normal)
                tri_elem = elem[tri_idx]
                for e in np.unique(tri_elem):
                    add(f"{stems[e]}-cut", seg[tri_elem == e])
            wco = co @ matrix[:3, :3].T + matrix[:3, 3]
            if triangles_out is not None:
                triangles_out.append(wco[tris].astype(np.float32))
            smooth = np.array([is_smooth_class(st) for st in stems] + [False])
            seg, seg_elem = feature_edges(wco, tris, elem, normal, smooth)
            seg, kept = clip_to_depth(seg, point, normal, depth)
            seg_elem = seg_elem[kept]
            seg = seg - normal * PROJECTION_LIFT
            for e in np.unique(seg_elem):
                add(f"{stems[e]}-projection", seg[seg_elem == e])
    finally:
        for con in cons.values():
            con.close()
    result = {name: np.concatenate(parts) for name, parts in per_layer.items()}
    n_cut = sum(len(a) for k, a in result.items() if split_layer_key(k)[0].endswith("-cut")) // 2
    n_proj = sum(len(a) for k, a in result.items() if split_layer_key(k)[0].endswith("-projection")) // 2
    stats = (
        f"{n_cut} cut + {n_proj} projection lines, {len(result)} layers, {n_objects} objects, "
        f"{(time.perf_counter() - t0):.2f} s"
    )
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
    _canvas.clear()
    _proj_canvas.clear()
    dark = _background_is_dark()
    for key, pts in _state["layers"].items():
        name, link_color = split_layer_key(key)
        ls = styles.get(name)
        if ls is not None and not ls.visible:
            continue
        aci = link_color or (ls.dxf_color if ls is not None else 256)
        color = aci_rgba(aci, dark)
        # Printed weight from the office pen of this colour (plot_styles), so screen = paper.
        weight = plot_styles.resolve(aci, ls.line_weight if ls is not None else 0.25)[1]
        width = max(1.0, weight * PX_PER_MM) if show_weights else 1.0
        canvas = _proj_canvas if name.endswith("-projection") else _canvas
        canvas.add_segments(pts.tolist(), color, width)


# --- refresh scheduling and drawing ----------------------------------------------------------------


def _geom_key(scene: bpy.types.Scene, camera: bpy.types.Object) -> tuple:
    m = camera.matrix_world
    return (
        camera.name,
        tuple(round(v, 5) for row in m for v in row),
        round(camera.data.clip_start, 6),
        scene.BIMCad2Properties.refresh_count,
        # A link's print colour or drawing eye changes which layer keys its lines get.
        tuple(sorted(_link_drawing_settings().items())),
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
