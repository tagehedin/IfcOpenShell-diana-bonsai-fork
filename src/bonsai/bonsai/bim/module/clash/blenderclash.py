# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2024 Dion Moult <dion@thinkmoult.com>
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

"""
blenderclash — BVH-based clash detection using Blender-resident mesh geometry.

No IFC file re-parsing or geometry re-tessellation. Uses BVHTree.overlap() on
meshes already loaded in Blender's linked-model collections.

Output format is identical to ifcclash.ClashResult so the existing Bonsai clash
UI (clash list, decorator, smart grouping, JSON export) works unchanged.
"""

from __future__ import annotations

import json
import os
import sqlite3
from typing import Optional

import bpy
import ifcopenshell
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

import bonsai.tool as tool
from bonsai.bim.module.clash import rules as clash_rules  # fork: rules by property, ignore rules, duplicates

GROUPS = ("a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l")


def link_ifc_path(link) -> str:
    """Absolute path of a loaded link's IFC file, from where Blender actually loaded its
    <file>.ifc.cache.blend - not obj["ifc_filepath"], which is baked into the cache when it is
    built and goes stale when the project folder is moved or opened from another machine."""
    handle = tool.Project.get_link_empty_handle(link)
    col = handle.instance_collection if handle else None
    if col and col.library:
        library = bpy.path.abspath(col.library.filepath)
        if library.endswith(".cache.blend"):
            return os.path.normpath(library[: -len(".cache.blend")])
    if link.filepath:
        try:
            return os.path.normpath(tool.Ifc.resolve_uri(link.filepath))
        except Exception:
            pass
    return ""


def link_instance_matrix(handle) -> Matrix:
    """World transform of a link's chunk objects: they sit in an instance collection shown by the
    link's empty, so the empty's placement (model origin, project north, a moved link) applies on
    top of the objects' own matrix_world."""
    col = handle.instance_collection
    return handle.matrix_world @ Matrix.Translation(-col.instance_offset)


def same_file(path1: str, path2: str) -> bool:
    if not path1 or not path2:
        return False
    if os.path.normcase(os.path.realpath(path1)) == os.path.normcase(os.path.realpath(path2)):
        return True
    try:
        return os.path.samefile(path1, path2)
    except OSError:
        return False


# ---------------------------------------------------------------------------
# Inside test for large meshes
# ---------------------------------------------------------------------------


def _ray_frame() -> np.ndarray:
    """Rows u, v, d of a right-handed frame whose d is a slightly tilted "up": no edge of a model
    drawn along the axes runs along it, so a ray practically never grazes an edge or a vertical face."""
    d = np.array([0.1131, 0.0717, 1.0])
    d /= np.linalg.norm(d)
    u = np.cross((0.0, 1.0, 0.0), d)
    u /= np.linalg.norm(u)
    return np.array([u, np.cross(d, u), d])


class _RayGrid:
    """fork: signed ray crossings of an element's triangles, for the inside test of large meshes.

    The sum of +1 for each face a ray from the point leaves through and -1 for each it enters is the
    winding number of a closed mesh (1 inside, 0 outside), and like the generalised winding number it
    stays right for elements made of several solids that share or overlap faces (the two copies of a
    shared face cancel). Summing the solid angle of every triangle costs (points x triangles); this
    looks only at the triangles in the point's cell of a grid laid over the triangles as seen along
    the ray, so a 100 000-triangle slab costs about as much as a box."""

    FRAME = _ray_frame()

    __slots__ = ("q", "o", "lo", "size", "nx", "ny", "start", "tri")

    def __init__(self, tris: np.ndarray) -> None:
        q = tris @ self.FRAME.T  # (T, 3, 3): u, v along the grid, w along the ray
        a, b, c = q[:, 0], q[:, 1], q[:, 2]
        o = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
        keep = np.flatnonzero(o != 0.0)  # triangles seen edge-on are never crossed
        self.q, self.o = q[keep], o[keep]
        n = len(keep)
        if not n:
            self.nx = self.ny = 0
            return
        uv_lo, uv_hi = self.q[:, :, :2].min(axis=1), self.q[:, :, :2].max(axis=1)
        self.lo = uv_lo.min(axis=0)
        extent = float((uv_hi.max(axis=0) - self.lo).max())
        side = int(min(max(np.sqrt(n), 1), 512))
        while True:
            self.size = max(extent / side, 1e-9)
            i0 = np.floor((uv_lo - self.lo) / self.size).astype(np.int64)
            i1 = np.floor((uv_hi - self.lo) / self.size).astype(np.int64)
            span = (i1 - i0 + 1).prod(axis=1)
            # Large triangles cover many cells: coarser cells keep the index small
            if side == 1 or span.sum() <= 8 * n + 100_000:
                break
            side //= 2
        self.nx, self.ny = int(i1[:, 0].max()) + 1, int(i1[:, 1].max()) + 1
        tri = np.repeat(np.arange(n), span)
        k = np.arange(len(tri)) - np.repeat(np.cumsum(span) - span, span)
        width = np.repeat(i1[:, 1] - i0[:, 1] + 1, span)
        cell = (np.repeat(i0[:, 0], span) + k // width) * self.ny + np.repeat(i0[:, 1], span) + k % width
        order = np.argsort(cell, kind="stable")
        self.tri = tri[order]
        self.start = np.concatenate(([0], np.cumsum(np.bincount(cell, minlength=self.nx * self.ny))))

    def crossings(self, points: np.ndarray) -> np.ndarray:
        """Signed ray crossings around each point: about +-1 inside a closed solid, 0 outside."""
        m = len(points)
        out = np.zeros(m)
        if not self.nx or not m:
            return out
        p = points @ self.FRAME.T
        ij = np.floor((p[:, :2] - self.lo) / self.size).astype(np.int64)
        ok = (ij[:, 0] >= 0) & (ij[:, 0] < self.nx) & (ij[:, 1] >= 0) & (ij[:, 1] < self.ny)
        cell = np.where(ok, ij[:, 0] * self.ny + ij[:, 1], 0)
        first = np.where(ok, self.start[cell], 0)
        count = np.where(ok, self.start[cell + 1] - first, 0)
        pid = np.repeat(np.arange(m), count)
        tid = self.tri[np.repeat(first, count) + np.arange(len(pid)) - np.repeat(np.cumsum(count) - count, count)]
        a, b, c = self.q[tid, 0], self.q[tid, 1], self.q[tid, 2]
        pt = p[pid]

        def edge(s, e):
            return (e[:, 0] - s[:, 0]) * (pt[:, 1] - s[:, 1]) - (e[:, 1] - s[:, 1]) * (pt[:, 0] - s[:, 0])

        e_ab, e_bc, e_ca = edge(a, b), edge(b, c), edge(c, a)
        o = self.o[tid]
        sign = np.sign(o)
        hit = (e_ab * sign > 0) & (e_bc * sign > 0) & (e_ca * sign > 0)
        # Where the ray meets the triangle's plane: barycentric weights e_bc/o (a), e_ca/o (b), e_ab/o (c)
        w = (e_bc * a[:, 2] + e_ca * b[:, 2] + e_ab * c[:, 2]) / o
        hit &= w > pt[:, 2]
        return np.bincount(pid[hit], weights=sign[hit], minlength=m)


# ---------------------------------------------------------------------------
# Per-element geometry wrapper
# ---------------------------------------------------------------------------


class _ElementGeom:
    """Lazy BVH + cached AABB for one IFC element inside a Blender mesh object."""

    __slots__ = (
        "obj",
        "guid",
        "ifc_filepath",
        "ifc_class",
        "ifc_name",
        "poly_slice",  # slice into obj.data.polygons, or None = whole object
        "matrix_world",
        "bbox_min",
        "bbox_max",
        "_ws_verts",  # (V, 3) float32 world-space verts for this element (shared ref from cache)
        "_loop_verts",  # (P, 3) int32 triangle indices into _ws_verts (relative to element)
        "_bvh",
        "_edges",  # (E, 2) unique vertex index pairs, built on first clearance check
        "_tris64",  # (T, 3, 3) float64 world-space triangles, built on first inside test
        "_rays",  # _RayGrid for inside tests on large meshes, built on first use
    )

    def __init__(
        self,
        obj: bpy.types.Object,
        guid: str,
        ifc_filepath: str,
        ifc_class: str,
        ifc_name: str,
        poly_slice: Optional[slice],
        matrix_world,
        ws_verts: Optional[np.ndarray] = None,
        loop_verts: Optional[np.ndarray] = None,
    ) -> None:
        self.obj = obj
        self.guid = guid
        self.ifc_filepath = ifc_filepath
        self.ifc_class = ifc_class
        self.ifc_name = ifc_name
        self.poly_slice = poly_slice
        self.matrix_world = matrix_world
        self.bbox_min: Optional[Vector] = None
        self.bbox_max: Optional[Vector] = None
        self._ws_verts = ws_verts  # may be None if not pre-computed
        self._loop_verts = loop_verts  # may be None if not pre-computed
        self._bvh: Optional[BVHTree] = None
        self._edges: Optional[np.ndarray] = None
        self._tris64: Optional[np.ndarray] = None
        self._rays: Optional[_RayGrid] = None

    def tris64(self) -> np.ndarray:
        if self._tris64 is None:
            self._tris64 = self._ws_verts[self._loop_verts].astype(np.float64)
        return self._tris64

    def rays(self) -> _RayGrid:
        if self._rays is None:
            self._rays = _RayGrid(self.tris64())
        return self._rays

    # ------------------------------------------------------------------
    # Numpy-backed bbox (fast path, used when ws_verts pre-computed)
    # ------------------------------------------------------------------

    def compute_bbox_fast(self) -> None:
        """Compute bbox from pre-computed world-space vertex array."""
        if self.bbox_min is not None:
            return
        ws = self._ws_verts
        if ws is None or len(ws) == 0:
            self.bbox_min = self.bbox_max = Vector((0.0, 0.0, 0.0))
            return
        mn = ws.min(axis=0)
        mx = ws.max(axis=0)
        self.bbox_min = Vector((float(mn[0]), float(mn[1]), float(mn[2])))
        self.bbox_max = Vector((float(mx[0]), float(mx[1]), float(mx[2])))

    def compute_bbox(self) -> None:
        """Fallback: compute bbox by iterating Blender mesh (slower, no cached arrays)."""
        if self.bbox_min is not None:
            return
        if self._ws_verts is not None:
            self.compute_bbox_fast()
            return
        mat = self.matrix_world
        polys = self.obj.data.polygons
        if self.poly_slice is not None:
            polys = polys[self.poly_slice]
        vert_ids = sorted({vi for p in polys for vi in p.vertices})
        if not vert_ids:
            self.bbox_min = self.bbox_max = Vector((0.0, 0.0, 0.0))
            return
        verts_data = self.obj.data.vertices
        xs, ys, zs = [], [], []
        for vi in vert_ids:
            co = mat @ verts_data[vi].co
            xs.append(co.x)
            ys.append(co.y)
            zs.append(co.z)
        self.bbox_min = Vector((min(xs), min(ys), min(zs)))
        self.bbox_max = Vector((max(xs), max(ys), max(zs)))

    # ------------------------------------------------------------------
    # BVH construction
    # ------------------------------------------------------------------

    def get_bvh(self) -> BVHTree:
        if self._bvh is not None:
            return self._bvh

        if self._ws_verts is not None and self._loop_verts is not None:
            # Fast path: use pre-computed world-space vertex array.
            # _loop_verts are already element-local indices into _ws_verts.
            verts = [Vector(v) for v in self._ws_verts]
            tris = [tuple(int(i) for i in row) for row in self._loop_verts]
            self._bvh = BVHTree.FromPolygons(verts, tris, epsilon=1e-6)
        else:
            # Fallback: derive from Blender mesh
            mat = self.matrix_world
            mesh = self.obj.data
            polys = list(mesh.polygons[self.poly_slice] if self.poly_slice is not None else mesh.polygons)
            vert_ids = sorted({vi for p in polys for vi in p.vertices})
            vert_map = {vi: i for i, vi in enumerate(vert_ids)}
            verts = [mat @ mesh.vertices[vi].co for vi in vert_ids]
            tris = [tuple(vert_map[vi] for vi in p.vertices) for p in polys]
            self._bvh = BVHTree.FromPolygons(verts, tris, epsilon=1e-6)

        return self._bvh

    def face_center(self, local_idx: int) -> Vector:
        """World-space centroid of face at BVH-local index (0-based within poly_slice)."""
        if self._ws_verts is not None and self._loop_verts is not None:
            tri = self._loop_verts[local_idx]
            pts = self._ws_verts[tri]
            c = pts.mean(axis=0)
            return Vector((float(c[0]), float(c[1]), float(c[2])))
        offset = self.poly_slice.start if self.poly_slice is not None else 0
        return self.matrix_world @ self.obj.data.polygons[offset + local_idx].center


# ---------------------------------------------------------------------------
# Per-object numpy cache (shared across all elements of the same chunk)
# ---------------------------------------------------------------------------


class _ObjCache:
    """Pre-computed world-space data for one Blender mesh object."""

    __slots__ = ("ws_verts", "tri_verts")

    def __init__(self, obj: bpy.types.Object, matrix_world) -> None:
        mesh = obj.data
        n_verts = len(mesh.vertices)
        n_polys = len(mesh.polygons)

        # All vertex coords in local space: (V, 3) float32
        local = np.empty(n_verts * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", local)
        local = local.reshape(-1, 3)

        # Apply matrix_world via numpy: ws = local @ R.T + t
        mat = np.array(matrix_world, dtype=np.float64)
        R = mat[:3, :3]
        t = mat[:3, 3]
        ws = (local.astype(np.float64) @ R.T + t).astype(np.float32)
        self.ws_verts = ws  # (V, 3) world-space

        # Loop vertex indices: all polygons must be triangles → shape (P, 3)
        loop_start = np.empty(n_polys, dtype=np.int32)
        mesh.polygons.foreach_get("loop_start", loop_start)
        loop_vi = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", loop_vi)
        # Build (P, 3) by gathering: each polygon's loop_start gives the first loop index
        idx = loop_start[:, np.newaxis] + np.arange(3, dtype=np.int32)[np.newaxis, :]
        self.tri_verts = loop_vi[idx]  # (P, 3) vertex indices per triangle


# ---------------------------------------------------------------------------
# Core clasher
# ---------------------------------------------------------------------------


class BlenderClasher:
    """
    Clash detector that operates on Blender mesh objects already loaded from
    linked IFC models — no re-reading or re-tessellating source files.

    Interface mirrors ifcclash.Clasher:
        clasher = BlenderClasher()
        clasher.settings = settings   # object with .output and .logger
        clasher.clash_sets = [...]    # same list[ClashSet] dict format as ifcclash
        clasher.clash()
        clasher.export()
    """

    _BBOX_CHUNK = 128  # A-rows per numpy AABB batch

    def __init__(self) -> None:
        self.clash_sets: list[dict] = []
        self.settings = None
        self._meta_cache: dict[str, dict[str, tuple[str, str]]] = {}
        self._obj_cache: dict[tuple, _ObjCache] = {}  # keyed by (id(obj), id(link empty))
        # Why a run can't be trusted (e.g. a group's file isn't loaded): the operator shows these and
        # doesn't save the results. Warnings are shown but don't stop the run.
        self.problems: list[str] = []
        self.warnings: list[str] = []
        # fork: per clash set name, whether an earlier clash was left out by a rule (for the history)
        self.ruled_out: dict[str, object] = {}

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def clash(self) -> None:
        for clash_set in self.clash_sets:
            self._process_clash_set(clash_set)

    def export(self) -> None:
        """Write clash results to settings.output as JSON (same format as ifcclash)."""
        # "link_placement": p1/p2 include the link empty's placement (see link_instance_matrix).
        # Results without it were made before that, so moved links' clashes sit in the wrong place.
        out = [{**{k: v for k, v in cs.items() if k != "ifc"}, "link_placement": True} for cs in self.clash_sets]
        with open(self.settings.output, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=4)

    # ------------------------------------------------------------------
    # IFC metadata
    # ------------------------------------------------------------------

    def _preload_meta(self, ifc_filepath: str) -> dict[str, tuple[str, str]]:
        if ifc_filepath in self._meta_cache:
            return self._meta_cache[ifc_filepath]
        meta: dict[str, tuple[str, str]] = {}
        sqlite_path = ifc_filepath + ".cache.sqlite"
        try:
            if os.path.isfile(sqlite_path):
                con = sqlite3.connect(sqlite_path)
                rows = con.execute("SELECT global_id, ifc_class, name FROM elements").fetchall()
                con.close()
                for guid, ifc_class, name in rows:
                    if guid:
                        meta[guid] = (ifc_class or "Unknown", name or guid)
                self._log(f"Metadata (sqlite): {len(meta)} elements from {os.path.basename(ifc_filepath)}")
            else:
                # Fallback: open the IFC file directly
                ifc = ifcopenshell.open(ifc_filepath)
                for el in ifc.by_type("IfcProduct"):
                    guid = getattr(el, "GlobalId", None)
                    if guid:
                        meta[guid] = (el.is_a(), getattr(el, "Name", None) or guid)
                self._log(f"Metadata (ifc): {len(meta)} elements from {os.path.basename(ifc_filepath)}")
        except Exception as exc:
            self._log(f"Warning: could not read metadata from {ifc_filepath}: {exc}")
        self._meta_cache[ifc_filepath] = meta
        return meta

    def _log(self, msg: str) -> None:
        if self.settings and getattr(self.settings, "logger", None):
            self.settings.logger.info(msg)

    # ------------------------------------------------------------------
    # Per-object numpy cache
    # ------------------------------------------------------------------

    def _get_obj_cache(self, obj: bpy.types.Object, matrix_world, handle=None) -> _ObjCache:
        key = (id(obj), id(handle))  # the same file linked twice is placed twice
        if key not in self._obj_cache:
            self._obj_cache[key] = _ObjCache(obj, matrix_world)
        return self._obj_cache[key]

    # ------------------------------------------------------------------
    # Element collection
    # ------------------------------------------------------------------

    def _collect_elements(self, source: dict) -> list[_ElementGeom]:
        """
        Return all _ElementGeom for one clash source.

        A source matches a loaded link whose cache Blender loaded from <source>.cache.blend
        (link_ifc_path), so a moved project folder still works. Fallback: obj["ifc_filepath"],
        the absolute path baked into the cache when it was built.

        source["file"] may arrive as a Blender "//" relative path if abspath wasn't
        applied — we resolve it here so path comparison always works.
        """
        raw_path = source["file"]
        abs_path = bpy.path.abspath(raw_path) if raw_path.startswith("//") else raw_path
        ifc_path_norm = os.path.normcase(os.path.normpath(abs_path))
        elements: list[_ElementGeom] = []
        proj_props = tool.Project.get_project_props()
        meta: Optional[dict] = None

        for link in proj_props.links:
            if not link.is_loaded:
                continue
            handle = tool.Project.get_link_empty_handle(link)
            if not handle:
                continue
            col = handle.instance_collection
            if not col:
                continue
            link_path = link_ifc_path(link)
            is_link = same_file(link_path, abs_path)
            instance = link_instance_matrix(handle)

            for obj in self._iter_objects(col):
                if obj.type != "MESH":
                    continue
                mesh = obj.data
                if not mesh or not mesh.polygons:
                    continue
                guids: list[str] = obj.get("guids", [])
                if not guids:
                    continue
                obj_ifc_raw: str = obj.get("ifc_filepath", "")
                if is_link:
                    obj_ifc_raw = abs_path
                elif not obj_ifc_raw or os.path.normcase(os.path.normpath(obj_ifc_raw)) != ifc_path_norm:
                    continue

                if meta is None:
                    # A source still naming the old (baked) path: read the names from the link's file.
                    meta = self._preload_meta(abs_path if is_link or os.path.isfile(abs_path) else link_path)

                mat = instance @ obj.matrix_world
                cache = self._get_obj_cache(obj, mat, handle)

                if len(guids) == 1:
                    guid = guids[0]
                    ifc_class, ifc_name = meta.get(guid, ("Unknown", guid))
                    ws = cache.ws_verts
                    lv = cache.tri_verts
                    eg = _ElementGeom(obj, guid, obj_ifc_raw, ifc_class, ifc_name, None, mat, ws, lv)
                    eg.compute_bbox_fast()
                    elements.append(eg)
                else:
                    self._collect_chunk_elements(obj, guids, meta, obj_ifc_raw, mat, cache, elements)

        self._log(f"Collected {len(elements)} elements from {os.path.basename(abs_path)}")
        return elements

    def _collect_chunk_elements(
        self,
        obj: bpy.types.Object,
        guids: list[str],
        meta: dict,
        obj_ifc_raw: str,
        mat,
        cache: _ObjCache,
        elements: list[_ElementGeom],
    ) -> None:
        """Extract per-element geometry slices from a chunk object using numpy arrays.

        Builds all polygon slice bounds in one numpy pass rather than calling
        get_linked_element_geom_slice() once per element (which re-allocates numpy
        arrays on every call).
        """
        # guid_ids is cumulative polygon-count: [end0, end1, ..., endN-1]
        # Avoid calling get_linked_element_geom_slice() in a loop.
        guid_ids: np.ndarray = np.array(obj["guid_ids"], dtype=np.int32)
        n = len(guids)
        if len(guid_ids) != n:
            # Fallback: mismatch, use the slow path
            for guid in guids:
                poly_slice = tool.Project.Link.get_linked_element_geom_slice(obj, guid)
                if poly_slice is None or poly_slice.start >= poly_slice.stop:
                    continue
                self._append_element_slice(
                    obj, guid, meta, obj_ifc_raw, mat, cache, poly_slice.start, poly_slice.stop, elements
                )
            return

        starts = np.concatenate([[0], guid_ids[:-1]])  # start polygon index for each element

        for i, guid in enumerate(guids):
            s = int(starts[i])
            t = int(guid_ids[i])
            if s >= t:
                continue
            self._append_element_slice(obj, guid, meta, obj_ifc_raw, mat, cache, s, t, elements)

    def _append_element_slice(
        self,
        obj: bpy.types.Object,
        guid: str,
        meta: dict,
        obj_ifc_raw: str,
        mat,
        cache: _ObjCache,
        s: int,
        t: int,
        elements: list[_ElementGeom],
    ) -> None:
        tri_sub = cache.tri_verts[s:t]  # (t-s, 3) global vertex IDs
        unique_vids, inverse = np.unique(tri_sub.ravel(), return_inverse=True)
        ws_sub = cache.ws_verts[unique_vids]  # (U, 3)
        tri_local = inverse.reshape(tri_sub.shape).astype(np.int32)  # (t-s, 3)
        ifc_class, ifc_name = meta.get(guid, ("Unknown", guid))
        eg = _ElementGeom(obj, guid, obj_ifc_raw, ifc_class, ifc_name, slice(s, t), mat, ws_sub, tri_local)
        eg.compute_bbox_fast()
        elements.append(eg)

    @staticmethod
    def _iter_objects(col: bpy.types.Collection):
        for obj in col.objects:
            yield obj
        for child in col.children:
            yield from BlenderClasher._iter_objects(child)

    # ------------------------------------------------------------------
    # Clash set processing
    # ------------------------------------------------------------------

    def _process_clash_set(self, clash_set: dict) -> None:
        import time

        t0 = time.perf_counter()
        name = clash_set.get("name", "?")
        mode = clash_set.get("mode", "intersection")
        self._log(f"BlenderClash: '{name}' ({mode})")

        base_clearance = float(clash_set.get("clearance", 0.0)) if mode == "clearance" else 0.0
        # The set's mode settings, as upstream ifcclash reads them: Intersection's tolerance (overlaps
        # no thicker than this aren't clashes) and Check All (measure the deepest overlap instead of
        # stopping at the first one past the tolerance), Collision's Allow Touching (elements that
        # only touch count too).
        tolerance = max(float(clash_set.get("tolerance", 0.002) or 0.0), self._TOUCH)
        check_all = bool(clash_set.get("check_all", False))
        allow_touching = bool(clash_set.get("allow_touching", False))
        if mode == "intersection":
            self._log(f"  Tolerance {tolerance * 1000:g} mm{', deepest overlap measured' if check_all else ''}")
        elif mode == "collision":
            self._log("  Touching elements count" if allow_touching else "  Touching elements don't count")
        # Per-group rules: {"g": {"mode": "include"|"exclude", "classes": [...], "clearance": 0.05}}
        rules: dict = clash_set.get("group_rules", {}) or {}
        # Per-pair rules, overriding the above for one pair: {"ad": {"mode": "hard"|"clearance", "clearance": 0.3}}
        pair_rules: dict = clash_set.get("pair_rules", {}) or {}

        # Collect elements for all non-empty groups
        all_groups: dict[str, list[_ElementGeom]] = {}
        configured = [g for g in GROUPS if clash_set.get(g)]
        problems: list[str] = []
        # fork: rule queries (ifcopenshell.util.selector) answered from each link's cache database.
        queries = clash_rules.QueryCache(log=self._log)
        dropped: dict[str, set[str]] = {}  # per group: GlobalIds its rule left out
        report: dict = {"groups": {}, "ignored": [], "duplicates": 0}
        source_paths: list[str] = []
        for group in configured:
            sources = clash_set[group]
            elements: list[_ElementGeom] = []
            rule = rules.get(group) or {}
            classes = set(rule.get("classes", []))
            query = (rule.get("query") or "").strip() if rule.get("mode") in ("include", "exclude") else ""
            matched: set[str] = set()
            for src in sources:
                # Never run on without a source's elements: A vs B with B missing used to become A vs A.
                file = src.get("file") or ""
                if not file or os.path.isdir(file):
                    problems.append(f"Group {group.upper()}: a source has no IFC file chosen")
                    continue
                found = self._collect_elements(src)
                if not found:
                    problems.append(
                        f"Group {group.upper()}: no elements from '{os.path.basename(file)}'"
                        " - is it linked and loaded in this file?"
                    )
                path = bpy.path.abspath(file) if file.startswith("//") else file
                source_paths.append(path)
                if query and found:
                    try:
                        matched |= queries.matching(path, query)
                    except clash_rules.RuleError as e:
                        problems.append(f"Group {group.upper()}: {e}")
                elements.extend(found)
            collected = bool(elements)
            total = len(elements)
            if rule.get("mode") in ("include", "exclude") and (classes or query):
                include = rule["mode"] == "include"

                def hit(e: _ElementGeom) -> bool:
                    return (not classes or e.ifc_class in classes) and (not query or e.guid in matched)

                kept = [e for e in elements if hit(e) == include]
                dropped[group] = {e.guid for e in elements} - {e.guid for e in kept}
                elements = kept
            if collected and not elements:
                self.warnings.append(f"Group {group.upper()}: the rule leaves no elements")
            report["groups"][group] = {"kept": len(elements), "total": total}
            if elements:
                all_groups[group] = elements
                what = ", ".join(sorted(classes)) + (" where " if classes and query else "") + query
                note = (
                    f" ({'only' if rule['mode'] == 'include' else 'except'} {what}: {len(elements)} of {total})"
                    if rule.get("mode") in ("include", "exclude") and what
                    else ""
                )
                if rule.get("clearance"):
                    note += f", clearance {float(rule['clearance']) * 1000:g} mm"
                self._log(f"  Group {group.upper()}: {len(elements)} elements{note}")

        # fork: ignore rules - clashes between elements matching one side and elements matching the
        # other are checked but not reported (counted per rule, so nothing disappears unseen).
        ignore_rules: list[tuple[str, Optional[set[str]], Optional[set[str]]]] = []
        if not problems:
            for item in clash_set.get("ignore_rules") or []:
                if not item.get("enabled", True):
                    continue
                rule_name = item.get("name") or "Ignore rule"
                if problem := clash_rules.ignore_rule_problem(item.get("a", ""), item.get("b", "")):
                    problems.append(f"Ignore rule '{rule_name}': {problem}")
                    continue
                try:
                    side_1 = clash_rules.matching_union(queries, source_paths, item.get("a", ""))
                    side_2 = clash_rules.matching_union(queries, source_paths, item.get("b", ""))
                except clash_rules.RuleError as e:
                    problems.append(f"Ignore rule '{rule_name}': {e}")
                    continue
                ignore_rules.append((rule_name, side_1, side_2))
                self._log(
                    f"  Ignore rule '{rule_name}': "
                    + " against ".join("any element" if s is None else f"{len(s)} elements" for s in (side_1, side_2))
                )
        ignored_counts = [0] * len(ignore_rules)
        ignored_pairs: set[frozenset] = set()

        def ignored_by(guid_a: str, guid_b: str) -> int:
            for index, (_name, side_1, side_2) in enumerate(ignore_rules):
                a1 = side_1 is None or guid_a in side_1
                b2 = side_2 is None or guid_b in side_2
                if a1 and b2:
                    return index
                if (side_1 is None or guid_b in side_1) and (side_2 is None or guid_a in side_2):
                    return index
            return -1

        # fork: duplicate check - the same element modelled twice (e.g. a slab in both A and K)
        duplicates = clash_set.get("duplicates") or {}
        min_overlap = float(duplicates.get("min_overlap", clash_rules.DEFAULT_MIN_OVERLAP)) if duplicates else 0.0
        if min_overlap:
            self._log(f"  Duplicates: same or compatible class overlapping {min_overlap * 100:g} % or more")
        if queries.notes:
            self.warnings.extend(queries.notes)
        if queries.seconds:
            self._log(f"  Rules looked up in {queries.seconds:.2f} s")
        queries.close()

        if problems:
            self.problems.extend(f"'{name}': {p}" for p in problems)
            for p in problems:
                self._log(f"  {p}")
            clash_set["clashes"] = {}
            return

        # If only one group has sources, self-clash it (A vs A). Not when other groups were asked for
        # and their class filter left nothing: that's A vs (nothing), not A vs A.
        group_list = list(all_groups.keys())
        if len(configured) == 1 and len(group_list) == 1:
            g = group_list[0]
            all_groups["_self"] = all_groups[g]
            group_list = [g, "_self"]

        # Pairs unticked in the clash panel (e.g. architecture vs structure).
        skip_pairs = set(clash_set.get("skip_pairs", []))

        def is_rule_group(g: str) -> bool:
            return (rules.get(g) or {}).get("mode") in ("include", "exclude") or bool(
                (rules.get(g) or {}).get("clearance")
            )

        # The most specific rule first: a clash found by both "ceilings vs MEP" and "architecture vs
        # MEP" is filed under the rule that asked for it, and only once - pairs with a class-filtered
        # group, then pairs with a clearance (group or pair rule), then the rest.
        def specificity(pair: tuple[str, str]) -> int:
            if any((rules.get(g) or {}).get("mode") in ("include", "exclude") for g in pair):
                return 0
            return 1 if any(is_rule_group(g) for g in pair) or "".join(pair) in pair_rules else 2

        pairs = [(g1, g2) for i, g1 in enumerate(group_list) for g2 in group_list[i + 1 :]]
        pairs.sort(key=specificity)

        results: dict = {}
        found: set[frozenset] = set()
        # Group pairs already done, as (GlobalIds of one group, of the other): every element pair between
        # them belongs to that more specific pair's rule, clash or not, at any distance - "ceilings vs
        # ventilation 20 mm" isn't overridden by "architecture vs ventilation 50 mm".
        done: list[tuple[set[str], set[str]]] = []
        for g1, g2 in pairs:
            pair_name = (g1 + g2).replace("_self", g1)
            same = g1 == g2 or "_self" in (g1, g2)
            if not same and pair_name in skip_pairs:
                self._log(f"  {pair_name.upper()}: skipped (unticked)")
                continue
            # A group clearance turns its pairs into clearance checks (the larger one wins).
            clearances = [float((rules.get(g) or {}).get("clearance") or 0.0) for g in (g1, g2)]
            pair_clearance = max(clearances + [base_clearance])
            pair_mode = "clearance" if pair_clearance > 0 or mode == "clearance" else mode
            # The pair's own rule wins over the set and group clearances.
            pair_rule = pair_rules.get(pair_name) or {}
            if pair_rule.get("mode") == "hard":
                pair_clearance = 0.0
                pair_mode = "collision" if mode == "clearance" else mode
            elif pair_rule.get("mode") == "clearance":
                pair_clearance = float(pair_rule.get("clearance") or 0.0)
                pair_mode = "clearance"
            # How deep an overlap must be to be a hard clash. Shallower overlaps (touching faces) are
            # no clash, or a 0 mm clearance clash in a clearance pair.
            if pair_mode == "intersection":
                hard_limit = tolerance
            elif mode == "collision" and allow_touching:
                hard_limit = 0.0
            elif pair_mode == "clearance" and mode == "intersection":
                hard_limit = tolerance
            else:
                hard_limit = self._TOUCH
            elems1, elems2 = all_groups[g1], all_groups[g2]
            candidates = self._bbox_filter(elems1, elems2, pair_clearance, same)
            label = pair_name.upper().replace("_SELF", g1.upper())
            extra = f" (clearance {pair_clearance * 1000:g} mm)" if pair_mode == "clearance" else ""
            self._log(f"  {label}: {len(candidates)} candidates → BVH check{extra}...")
            duplicates = 0
            for ai, bi in candidates:
                a, b = elems1[ai], elems2[bi]
                key = frozenset((a.guid, b.guid))
                if key in found or any(
                    (a.guid in s1 and b.guid in s2) or (a.guid in s2 and b.guid in s1) for s1, s2 in done
                ):
                    duplicates += 1
                    continue
                clash = self._duplicate(a, b, min_overlap) if min_overlap else None  # fork
                if clash is None:
                    clash = self._check_pair(
                        a, b, pair_mode, pair_clearance, hard_limit, check_all, report_depth=mode == "intersection"
                    )
                if clash and ignore_rules and (rule_index := ignored_by(a.guid, b.guid)) >= 0:
                    # fork: a clash an ignore rule covers: counted, not reported
                    ignored_counts[rule_index] += 1
                    ignored_pairs.add(key)
                    found.add(key)
                    continue
                if clash:
                    clash["pair"] = pair_name
                    if clash["type"] == "clearance":
                        # For the blue soft clash volume: the clearance used and whose zone it is
                        # (the group asking for the larger one; B for the clash set's own clearance).
                        clash["clearance"] = pair_clearance
                        # A pair rule's clearance is the pair's, not one group's: B, like the set's.
                        grow_a = not pair_rule and clearances[0] > clearances[1] and clearances[0] >= base_clearance
                        clash["clearance_side"] = "a" if grow_a else "b"
                    results[f"{a.guid}-{b.guid}"] = clash
                    found.add(key)
            done.append(({e.guid for e in elems1}, {e.guid for e in elems2}))
            if duplicates:
                self._log(f"  {label}: {duplicates} pair(s) already checked by an earlier group pair, not repeated")

        clash_set["clashes"] = results
        # fork: what the rules did, saved with the results and shown in the clash panel
        report["ignored"] = [{"name": r[0], "count": n} for r, n in zip(ignore_rules, ignored_counts)]
        report["duplicates"] = sum(1 for c in results.values() if c["type"] == "duplicate")
        clash_set["rule_report"] = report
        self.ruled_out[name] = clash_rules.ruled_out_predicate(dropped, ignored_pairs)
        for (rule_name, _s1, _s2), n in zip(ignore_rules, ignored_counts):
            self._log(f"  Ignore rule '{rule_name}': {n} clash(es) not reported")
        if report["duplicates"]:
            self._log(f"  {report['duplicates']} duplicate(s): the same element modelled twice")
        elapsed = time.perf_counter() - t0
        self._log(f"  → {len(results)} clashes found in {elapsed:.1f}s")

    # ------------------------------------------------------------------
    # AABB pre-filter (vectorised)
    # ------------------------------------------------------------------

    def _bbox_filter(
        self,
        a_list: list[_ElementGeom],
        b_list: list[_ElementGeom],
        clearance: float,
        same_source: bool,
    ) -> list[tuple[int, int]]:
        if not a_list or not b_list:
            return []

        c = float(clearance)
        b_arr = np.array(
            [[e.bbox_min.x, e.bbox_min.y, e.bbox_min.z, e.bbox_max.x, e.bbox_max.y, e.bbox_max.z] for e in b_list],
            dtype=np.float32,
        )
        b_min_x, b_min_y, b_min_z = b_arr[:, 0], b_arr[:, 1], b_arr[:, 2]
        b_max_x, b_max_y, b_max_z = b_arr[:, 3], b_arr[:, 4], b_arr[:, 5]

        pairs: list[tuple[int, int]] = []
        seen: Optional[set] = set() if same_source else None
        chunk = self._BBOX_CHUNK

        for i0 in range(0, len(a_list), chunk):
            a_slice = a_list[i0 : i0 + chunk]
            a_arr = np.array(
                [[e.bbox_min.x, e.bbox_min.y, e.bbox_min.z, e.bbox_max.x, e.bbox_max.y, e.bbox_max.z] for e in a_slice],
                dtype=np.float32,
            )
            a_min_x, a_min_y, a_min_z = a_arr[:, 0], a_arr[:, 1], a_arr[:, 2]
            a_max_x, a_max_y, a_max_z = a_arr[:, 3], a_arr[:, 4], a_arr[:, 5]

            # Axis-separated comparison: 6 × (C, B) bool arrays, much less peak memory
            # than the (C, B, 3) broadcast approach.
            overlap = (
                (a_min_x[:, np.newaxis] - c <= b_max_x[np.newaxis, :])
                & (a_max_x[:, np.newaxis] + c >= b_min_x[np.newaxis, :])
                & (a_min_y[:, np.newaxis] - c <= b_max_y[np.newaxis, :])
                & (a_max_y[:, np.newaxis] + c >= b_min_y[np.newaxis, :])
                & (a_min_z[:, np.newaxis] - c <= b_max_z[np.newaxis, :])
                & (a_max_z[:, np.newaxis] + c >= b_min_z[np.newaxis, :])
            )

            for ci, bj in np.argwhere(overlap):
                ai = i0 + int(ci)
                bj = int(bj)
                a = a_list[ai]
                b = b_list[bj]
                if a.guid == b.guid:
                    continue
                if same_source:
                    key = frozenset((a.guid, b.guid))
                    if key in seen:
                        continue
                    seen.add(key)
                pairs.append((ai, bj))

        return pairs

    # ------------------------------------------------------------------
    # Pair-level clash checks
    # ------------------------------------------------------------------

    # fork: duplicates - two elements that are the same thing modelled twice
    _DUP_GRID = 10  # sample points per axis of the two elements' combined box

    def _duplicate(self, a: _ElementGeom, b: _ElementGeom, min_overlap: float) -> Optional[dict]:
        """A "duplicate" result when a and b are of the same or compatible classes (a wall and a wall, a
        proxy and anything) and overlap each other by at least `min_overlap` of their combined volume
        (shared volume / combined volume, from sample points), else None. Checked before the normal
        clash test: two identical copies only touch face to face, which the depth test can't tell from
        two elements resting against each other."""
        if a.ifc_class in self._NOT_SOLID or b.ifc_class in self._NOT_SOLID:
            return None
        if not clash_rules.compatible_classes(a.ifc_class, b.ifc_class):
            return None
        if a._ws_verts is None or b._ws_verts is None or not len(a._loop_verts) or not len(b._loop_verts):
            return None
        # Cheap first: their boxes must already be about the same box.
        if clash_rules.box_iou(a.bbox_min, a.bbox_max, b.bbox_min, b.bbox_max) < min_overlap - 0.1:
            return None
        overlap = self._overlap_ratio(a, b)
        if overlap is None or overlap < min_overlap:
            return None
        lo = np.maximum(np.array(a.bbox_min), np.array(b.bbox_min))
        hi = np.minimum(np.array(a.bbox_max), np.array(b.bbox_max))
        centre = Vector(((lo + hi) / 2).tolist())
        result = self._result(a, b, "duplicate", centre, centre, 0.0)
        result["overlap"] = round(float(overlap), 3)
        return result

    def _overlap_ratio(self, a: _ElementGeom, b: _ElementGeom) -> Optional[float]:
        """Shared volume / combined volume of two elements (1 = the same solid): the smaller of their
        boxes' overlap (exact, catches a copy shifted by a few cm, which a sample grid can't see) and
        the overlap of the solids sampled on one grid over both boxes (catches different shapes in the
        same box). The same grid for both: an exact copy reads 1.0 whatever its shape. None when too
        few points fall inside to tell."""
        overlap = self._sampled_overlap(a, b, self._DUP_GRID)
        if overlap is None:
            overlap = self._sampled_overlap(a, b, 2 * self._DUP_GRID)  # thin, slanted elements
        if overlap is None:
            # Too thin and slanted to sample (a roof sheet): an exact copy still has the same corners.
            return 1.0 if self._same_vertices(a, b) else None
        return min(overlap, clash_rules.box_iou(a.bbox_min, a.bbox_max, b.bbox_min, b.bbox_max))

    @staticmethod
    def _same_vertices(a: _ElementGeom, b: _ElementGeom, tolerance: float = 0.001) -> bool:
        """Do two meshes have the same corners (within a millimetre), in whatever order?"""
        va, vb = a._ws_verts, b._ws_verts
        if va is None or vb is None or len(va) != len(vb) or not len(va):
            return False
        ra = np.round(np.asarray(va, dtype=np.float64) / tolerance)
        rb = np.round(np.asarray(vb, dtype=np.float64) / tolerance)
        ra = ra[np.lexsort(ra.T[::-1])]
        rb = rb[np.lexsort(rb.T[::-1])]
        return bool(np.all(np.abs(ra - rb) <= 1))

    @staticmethod
    def _grid(lo: np.ndarray, hi: np.ndarray, n: int) -> np.ndarray:
        """n x n x n points in a box, each in the middle of its cell (never on the box's sides)."""
        steps = [(np.arange(n) + 0.5) / n * (hi[i] - lo[i]) + lo[i] for i in range(3)]
        return np.stack(np.meshgrid(*steps, indexing="ij"), axis=-1).reshape(-1, 3)

    def _shared_volume(self, a: _ElementGeom, b: _ElementGeom, limit: float) -> Optional[tuple[float, Vector]]:
        """(depth, a point inside both) when two elements whose surfaces only meet still share a volume
        thicker than `limit` - two copies of the same element, whose faces lie on each other, so the
        crossing-faces depth test sees nothing deeper than a touch. None otherwise (the usual touch: a
        wall standing on a slab shares no volume). fork"""
        if a._ws_verts is None or b._ws_verts is None:
            return None
        lo = np.maximum(np.array(a.bbox_min, dtype=np.float64), np.array(b.bbox_min, dtype=np.float64))
        hi = np.minimum(np.array(a.bbox_max, dtype=np.float64), np.array(b.bbox_max, dtype=np.float64))
        depth = float(np.min(hi - lo))
        if depth <= max(limit, self._TOUCH):
            return None  # the boxes only meet in a face or a thin sliver
        # The middle of the shared box first (where a duplicate is reported too, so an approval made
        # on either kind stays in place), then a grid over it.
        points = np.vstack((((lo + hi) / 2)[np.newaxis], self._grid(lo, hi, 5)))
        inside = np.flatnonzero((self._inside_values(a, points) > 0.5) & (self._inside_values(b, points) > 0.5))
        # A point inside both only proves an overlap deeper than the tolerance when it is further than
        # the tolerance from both surfaces: a slab sloping 15 mm into a wall top has points inside both
        # in that 15 mm wedge, but under a 20 mm tolerance it is a touch (review 2026-12-16).
        find_a, find_b = a.get_bvh().find_nearest, b.get_bvh().find_nearest
        for i in inside:
            co = points[i].tolist()
            dist_a, dist_b = find_a(co)[3], find_b(co)[3]
            if dist_a is not None and dist_b is not None and min(dist_a, dist_b) > limit:
                return depth, Vector(co)
        return None

    def _sampled_overlap(self, a: _ElementGeom, b: _ElementGeom, n: int) -> Optional[float]:
        """Shared volume / combined volume of two elements, from a grid of n x n x n points over both
        boxes (the middle of each cell, so faces on the box's sides are never sampled). None when too
        few points fall inside either element to tell."""
        lo = np.minimum(np.array(a.bbox_min, dtype=np.float64), np.array(b.bbox_min, dtype=np.float64))
        hi = np.maximum(np.array(a.bbox_max, dtype=np.float64), np.array(b.bbox_max, dtype=np.float64))
        points = self._grid(lo, hi, n)
        in_a = self._inside_values(a, points) > 0.5
        if in_a.sum() < 30:
            return None
        in_b = self._inside_values(b, points) > 0.5
        union = int((in_a | in_b).sum())
        if union < 30:
            return None
        return int((in_a & in_b).sum()) / union

    # Overlaps up to this deep (m) are touching faces, not a collision: the meshes are single precision
    # and faces modelled flush meet within a few hundredths of a millimetre.
    _TOUCH = 1e-4

    def _check_pair(
        self,
        a: _ElementGeom,
        b: _ElementGeom,
        mode: str,
        clearance: float,
        hard_limit: float = 0.0,
        check_all: bool = False,
        report_depth: bool = False,
    ) -> Optional[dict]:
        """The clash between two elements, or None.

        `hard_limit`: how deep the elements must overlap for a hard clash (0: any contact, touching
        included). A shallower overlap is no clash - or, in clearance mode, a clearance clash at 0 mm.
        `report_depth` (Intersection): a hard clash is reported as upstream ifcclash does, as
        "protrusion" (part of one element inside the other) or "pierce" (one passes through the
        other) with the overlap's depth as its distance; otherwise as "collision" at 0 mm.
        `check_all`: measure the deepest overlap rather than stopping at the first one past the limit."""
        if mode not in ("intersection", "collision", "clearance"):
            return None
        overlaps = a.get_bvh().overlap(b.get_bvh())
        if overlaps:
            if hard_limit <= 0.0 or a._ws_verts is None or b._ws_verts is None:
                # Any contact counts (or no arrays to measure the depth from)
                p1, p2 = self._contact_point(a, b, overlaps)
                return self._result(a, b, "collision", p1, p2, 0.0)
            depth = self._penetration(a, b, overlaps, hard_limit, check_all and report_depth)
            if depth is not None:
                if report_depth:
                    return self._result(a, b, depth[3], depth[1], depth[2], depth[0])
                # Points inside the overlap, not the average of the crossing faces' centres.
                return self._result(a, b, "collision", depth[1], depth[2], 0.0)
            # fork: faces lying on each other can still enclose a shared volume (an element modelled
            # twice in the same place): the depth test above only sees a touch there.
            if (shared := self._shared_volume(a, b, hard_limit)) is not None:
                if report_depth:
                    return self._result(a, b, "protrusion", shared[1], shared[1], shared[0])
                return self._result(a, b, "collision", shared[1], shared[1], 0.0)
            if mode == "clearance":
                # Touching (or overlapping less than the tolerance): closer than any clearance.
                p1, p2 = self._contact_point(a, b, overlaps)
                return self._result(a, b, "clearance", p1, p2, 0.0)
            return None
        # No surfaces cross, but one element may lie wholly inside the other (a pipe cast in a
        # slab, a fitting inside a recess): a hard clash at the inner element.
        if (pair := self._contained_pair(a, b)) is not None:
            inner, outer = pair
            centre = (inner.bbox_min + inner.bbox_max) / 2
            if not report_depth:
                return self._result(a, b, "collision", centre, centre, 0.0)
            # How deep inside: the inner vertex farthest from the outer element's surface.
            find_nearest = outer.get_bvh().find_nearest
            verts = inner._ws_verts
            step = max(1, len(verts) // 256)
            depth, point, surface = 0.0, centre, centre
            for co in verts[::step].tolist():
                loc, _n, _i, dist = find_nearest(co)
                if loc is not None and dist > depth:
                    depth, point, surface = dist, Vector(co), loc.copy()
            if depth <= hard_limit:
                # Just under the other's surface, no deeper than the tolerance
                return self._result(a, b, "clearance", centre, centre, 0.0) if mode == "clearance" else None
            p1, p2 = (point, surface) if inner is a else (surface, point)
            return self._result(a, b, "protrusion", p1, p2, depth)
        # fork: two copies of one element whose faces lie exactly on each other may not even show
        # crossing triangles. Only looked for when their boxes are much the same (cheap to rule out).
        if (
            clash_rules.box_iou(a.bbox_min, a.bbox_max, b.bbox_min, b.bbox_max) >= 0.5
            and a.ifc_class not in self._NOT_SOLID
            and b.ifc_class not in self._NOT_SOLID
            and (shared := self._shared_volume(a, b, hard_limit)) is not None
        ):
            if report_depth:
                return self._result(a, b, "protrusion", shared[1], shared[1], shared[0])
            return self._result(a, b, "collision", shared[1], shared[1], 0.0)
        if mode == "clearance":
            return self._check_clearance(a, b, clearance)
        return None

    # ------------------------------------------------------------------
    # Overlap depth (Intersection tolerance, touching vs. colliding)
    # ------------------------------------------------------------------

    _DEPTH_BATCH = 64  # candidate points tested together

    def _penetration(
        self,
        a: _ElementGeom,
        b: _ElementGeom,
        overlaps: list[tuple[int, int]],
        limit: float,
        check_all: bool,
    ) -> Optional[tuple[float, Vector, Vector, str]]:
        """(depth, point on/in A, point on/in B, "protrusion" | "pierce") of the overlap between two
        elements whose surfaces cross, when it is deeper than `limit`; None for a shallower overlap or
        surfaces that only touch.

        The depth is how far one element reaches into the other, as upstream ifcclash means it: 1 mm
        for a duct pushed 1 mm into a wall (however long the overlap runs), 50 mm for a pipe ending
        50 mm into a wall, the wall's thickness for a duct passing through it. It is measured at
        candidate points on each element's surface that lie inside the other: its vertices, and the
        middle of each stretch of its edges between where they cross the other's surface. A
        candidate's depth is its distance to the other's surface - doubled when the overlap continues
        as far on the other side of the point (a duct edge halfway through a wall), and never more
        than the length of its stretch of edge (a duct through a thin sheet). An estimate from sample
        points: for slanted, grazing contacts it can be some 20 % under the exact value. Only triangles
        the BVH found crossing are looked at.

        Without `check_all` this stops at the first candidate past `limit` (the depth is then at least
        that, not necessarily the deepest). A candidate can be no deeper than twice its distance to the
        surface, so candidates are tried deepest-possible first and the search stops when none left
        can beat the depth found."""
        ov = np.asarray(overlaps, dtype=np.int64).reshape(-1, 2)
        sides = []
        for inner, outer, ti, to in ((a, b, ov[:, 0], ov[:, 1]), (b, a, ov[:, 1], ov[:, 0])):
            pts, cap, pierce = self._depth_candidates(inner, outer, ti, to)
            if not len(pts):
                continue
            find_nearest = outer.get_bvh().find_nearest
            near = [find_nearest(co) for co in pts.tolist()]
            dist = np.array([n[3] if n[0] is not None else 0.0 for n in near], dtype=np.float64)
            # The most a candidate can be: twice its distance to the surface, at most its stretch of edge.
            bound = np.minimum(cap, 2.0 * dist)
            keep = np.flatnonzero(bound > limit)
            if not len(keep):
                continue
            keep = keep[np.argsort(-bound[keep], kind="stable")]
            locs = np.array([tuple(near[i][0]) for i in keep], dtype=np.float64)
            sides.append([inner, outer, pts[keep], cap[keep], pierce[keep], dist[keep], bound[keep], locs, 0])

        best: Optional[tuple[float, Vector, Vector, str]] = None
        while True:
            # The side whose next candidate could be deepest
            open_sides = [s for s in sides if s[8] < len(s[2])]
            if not open_sides:
                break
            side = max(open_sides, key=lambda s: s[6][s[8]])
            inner, outer, pts, cap, pierce, dist, bound, locs, i0 = side
            if best is not None and bound[i0] <= best[0]:
                break
            i1 = min(i0 + (self._DEPTH_BATCH if i0 else 16), len(pts))
            side[8] = i1
            p, d, loc = pts[i0:i1], dist[i0:i1], locs[i0:i1]
            inside = self._inside_values(outer, p) > 0.5
            if not inside.any():
                continue
            # The point as far past p on the other side, away from the surface found: still in both
            # elements (inner's own edges count: a duct edge through a wall) means the overlap is about
            # twice as thick there. Not inner's flat faces: a wall face inside a duct that runs along
            # the wall would otherwise measure the duct's height instead of how deep it is in the wall.
            mirror = p + 0.9 * (p - loc)
            twice = (self._inside_values(outer, mirror) > 0.5) & self._inside_or_on_edge(inner, mirror)
            depth = np.where(inside, np.minimum(cap[i0:i1], np.where(twice, 2.0 * d, d)), 0.0)
            j = int(np.argmax(depth))
            if depth[j] > limit and (best is None or depth[j] > best[0]):
                point, surface = Vector(p[j].tolist()), Vector(loc[j].tolist())
                p1, p2 = (point, surface) if inner is a else (surface, point)
                # Pierce: the stretch enters and leaves the other element and the overlap goes on as far
                # on both sides of it (a pipe through a slab). A stretch that only runs across a shallow
                # overlap (a slab face under a duct dipping 5 mm into it) is a protrusion.
                kind = "pierce" if pierce[i0 + j] and twice[j] else "protrusion"
                best = (float(depth[j]), p1, p2, kind)
                if not check_all:
                    break
        return best

    @staticmethod
    def _depth_candidates(
        inner: _ElementGeom, outer: _ElementGeom, ti: np.ndarray, to: np.ndarray
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Candidate points on `inner` for the overlap depth, from the triangle pairs (`ti` of inner,
        `to` of outer) whose surfaces cross: (points (N, 3), the most each can be deep (its stretch of
        edge; inf for a vertex), whether it is a stretch that passes right through `outer`)."""
        verts = inner._ws_verts.astype(np.float64)
        tris = inner._loop_verts[ti]
        # Each crossing triangle's edges, as (lower, higher) vertex index, against the outer triangle
        v0 = tris.ravel()
        v1 = tris[:, [1, 2, 0]].ravel()
        lo, hi = np.minimum(v0, v1), np.maximum(v0, v1)
        other = np.repeat(outer.tris64()[to], 3, axis=0)
        # Where each edge crosses the outer triangle (Moller-Trumbore), as a fraction along the edge
        start = verts[lo]
        vec = verts[hi] - start
        t0 = other[:, 0]
        e1, e2 = other[:, 1] - t0, other[:, 2] - t0
        pvec = np.cross(vec, e2)
        det = np.einsum("ij,ij->i", e1, pvec)
        scale = np.linalg.norm(vec, axis=1) * np.linalg.norm(e1, axis=1) * np.linalg.norm(e2, axis=1)
        ok = np.abs(det) > 1e-9 * np.maximum(scale, 1e-30)
        inv = np.divide(1.0, det, out=np.zeros_like(det), where=ok)
        tvec = start - t0
        u = np.einsum("ij,ij->i", tvec, pvec) * inv
        qvec = np.cross(tvec, e1)
        v = np.einsum("ij,ij->i", vec, qvec) * inv
        t = np.einsum("ij,ij->i", e2, qvec) * inv
        eps = 1e-9
        hit = ok & (u >= -eps) & (v >= -eps) & (u + v <= 1 + eps) & (t > 1e-9) & (t < 1 - 1e-9)

        n = len(verts)
        keys, first = np.unique(lo * n + hi, return_index=True)
        e_lo, e_hi = lo[first], hi[first]
        e_len = np.linalg.norm(verts[e_hi] - verts[e_lo], axis=1)
        # Each edge's crossings with its ends (0 and 1) added, sorted along it; crossings closer than
        # 1e-7 apart (an edge through a shared edge of two outer triangles) are one.
        n_e = len(keys)
        edge = np.concatenate((np.arange(n_e), np.searchsorted(keys, lo[hit] * n + hi[hit]), np.arange(n_e)))
        param = np.concatenate((np.zeros(n_e), t[hit], np.ones(n_e)))
        is_end = np.concatenate((np.ones(n_e, bool), np.zeros(int(hit.sum()), bool), np.ones(n_e, bool)))
        order = np.lexsort((param, edge))
        edge, param, is_end = edge[order], param[order], is_end[order]
        same = edge[1:] == edge[:-1]
        dup = np.concatenate(([False], same & (np.diff(param) <= 1e-7) & ~is_end[1:]))
        edge, param, is_end = edge[~dup], param[~dup], is_end[~dup]
        # The stretches between consecutive crossings/ends of the same edge
        seg = np.flatnonzero(edge[1:] == edge[:-1])
        e = edge[seg]
        t_a, t_b = param[seg], param[seg + 1]
        mids = (t_a + t_b) / 2
        start_e = verts[e_lo[e]]
        pts = [start_e + mids[:, np.newaxis] * (verts[e_hi[e]] - start_e)]
        cap = [(t_b - t_a) * e_len[e]]
        pierce = [~is_end[seg] & ~is_end[seg + 1]]  # both ends are crossings: passes right through
        # Vertices: as deep as their distance to the surface, no stretch to cap them
        vids = np.unique(tris)
        pts.append(verts[vids])
        cap.append(np.full(len(vids), np.inf))
        pierce.append(np.zeros(len(vids), dtype=bool))
        pts_a = np.concatenate(pts)
        # Only points inside outer's box can be inside it
        lo_box = np.array(outer.bbox_min, dtype=np.float64) - 1e-6
        hi_box = np.array(outer.bbox_max, dtype=np.float64) + 1e-6
        in_box = np.all((pts_a >= lo_box) & (pts_a <= hi_box), axis=1)
        return pts_a[in_box], np.concatenate(cap)[in_box], np.concatenate(pierce)[in_box]

    @staticmethod
    def _result(a: _ElementGeom, b: _ElementGeom, kind: str, p1, p2, distance: float) -> dict:
        return {
            "a_global_id": a.guid,
            "b_global_id": b.guid,
            "a_ifc_class": a.ifc_class,
            "b_ifc_class": b.ifc_class,
            "a_name": a.ifc_name,
            "b_name": b.ifc_name,
            "type": kind,
            "p1": list(p1),
            "p2": list(p2),
            "distance": distance,
        }

    def _contact_point(
        self,
        a: _ElementGeom,
        b: _ElementGeom,
        overlaps: list[tuple[int, int]],
    ) -> tuple[Vector, Vector]:
        """Estimate contact point from centroids of up to 20 overlapping face pairs."""
        sample = overlaps[: min(20, len(overlaps))]
        sum_a = Vector((0.0, 0.0, 0.0))
        sum_b = Vector((0.0, 0.0, 0.0))
        for fa, fb in sample:
            sum_a += a.face_center(fa)
            sum_b += b.face_center(fb)
        n = len(sample)
        return sum_a / n, sum_b / n

    @staticmethod
    def _winding_numbers(outer: _ElementGeom, points: np.ndarray) -> np.ndarray:
        """Generalised winding number of the outer element's triangles around each point (solid angle
        sum / 4 pi): about +-1 inside a closed solid, 0 outside, 1/2 on a face, 1/4 on a box's edge.
        Unlike counting ray hits it stays right when the element is several solids that share a face
        (layered slab or roof, pipe + insulation, flanges): the two copies of a shared face point
        opposite ways and cancel, where a ray counts them as one hit and flips inside/outside."""
        points = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        tris = outer.tris64()
        out = np.zeros(len(points))
        if not len(tris):
            return out
        chunk = max(1, 200_000 // len(tris))
        for i in range(0, len(points), chunk):
            rel = tris[np.newaxis] - points[i : i + chunk, np.newaxis, np.newaxis, :]  # (m, T, 3, 3)
            a, b, c = rel[:, :, 0], rel[:, :, 1], rel[:, :, 2]
            la, lb, lc = (np.linalg.norm(v, axis=2) for v in (a, b, c))
            det = np.einsum("mtk,mtk->mt", a, np.cross(b, c))
            div = (
                la * lb * lc
                + np.einsum("mtk,mtk->mt", a, b) * lc
                + np.einsum("mtk,mtk->mt", b, c) * la
                + np.einsum("mtk,mtk->mt", c, a) * lb
            )
            out[i : i + chunk] = np.arctan2(det, div).sum(axis=1) / (2 * np.pi)
        return out

    # Up to this many (points x triangles) the exact winding number is cheap; above it the ray grid is used.
    _EXACT_WINDING_MAX = 50_000

    @classmethod
    def _inside_values(cls, outer: _ElementGeom, points: np.ndarray) -> np.ndarray:
        """How much each point is inside the outer element, like the size of its winding number: 1
        inside, 0 outside, between (0.5, 0.25 at an edge) on the surface. Small meshes get the exact
        generalised winding number. On large ones (a slab of 100 000 triangles) that costs seconds per
        clash, so they get signed ray crossings (1 or 0) and 0.5 for points on the surface."""
        points = np.asarray(points, dtype=np.float64).reshape(-1, 3)
        if len(points) * len(outer._loop_verts) <= cls._EXACT_WINDING_MAX:
            return np.abs(cls._winding_numbers(outer, points))
        values = np.minimum(np.abs(outer.rays().crossings(points)), 1.0)
        # On the surface (within the single precision the meshes are stored in) the ray can go either way
        find_nearest = outer.get_bvh().find_nearest
        for i, co in enumerate(points.tolist()):
            loc, _n, _i, dist = find_nearest(co)
            if loc is not None and dist <= cls._on_surface(co):
                values[i] = 0.5
        return values

    @classmethod
    def _inside_or_on_edge(cls, geom: _ElementGeom, points: np.ndarray) -> np.ndarray:
        """Whether each point is inside the element or on one of its edges (where two of its faces
        meet at an angle - not a diagonal across a flat face), within single precision."""
        result = cls._inside_values(geom, points) > 0.5
        find_range = geom.get_bvh().find_nearest_range
        for i, co in enumerate(points.tolist()):
            near = find_range(co, cls._on_surface(co))
            if near:  # On the surface: only its edges count, whichever side rounding put the point on
                n0 = near[0][1]
                result[i] = any(n0.dot(n[1]) < 0.99999 for n in near[1:])
        return result

    @staticmethod
    def _on_surface(co) -> float:
        """How close (m) a point must be to a surface to be on it: the meshes are single precision."""
        return 2e-7 * max(1.0, abs(co[0]), abs(co[1]), abs(co[2])) + 1e-8

    @classmethod
    def _winding_number(cls, outer: _ElementGeom, point: Vector) -> float:
        return float(cls._winding_numbers(outer, np.array(point, dtype=np.float64))[0])

    # Rooms, zones, storeys and openings are volumes, not physical parts: an element inside a room
    # is where it should be, not clashing with it (upstream ifcclash leaves them out altogether).
    _NOT_SOLID = {
        "IfcSpace",
        "IfcSpatialZone",
        "IfcExternalSpatialElement",
        "IfcSite",
        "IfcBuilding",
        "IfcBuildingStorey",
        "IfcOpeningElement",
        "IfcOpeningStandardCase",
        "IfcVoidingFeature",
        "IfcProjectionElement",
        "IfcSurfaceFeature",
    }

    def _contained_pair(self, a: _ElementGeom, b: _ElementGeom) -> Optional[tuple[_ElementGeom, _ElementGeom]]:
        """(inner, outer) when one element lies wholly inside the other, or None. Only called when no
        triangles overlap, so in theory one vertex inside means the whole surface is inside. Three
        vertices must be, though: a vertex resting on the other's surface (a touch) can fool the test."""
        if a.ifc_class in self._NOT_SOLID or b.ifc_class in self._NOT_SOLID:
            return None
        for inner, outer in ((a, b), (b, a)):
            if inner._ws_verts is None or not len(inner._ws_verts) or outer._ws_verts is None:
                continue
            if outer._loop_verts is None or not len(outer._loop_verts):
                continue
            if any(inner.bbox_min[i] < outer.bbox_min[i] or inner.bbox_max[i] > outer.bbox_max[i] for i in range(3)):
                continue
            verts = inner._ws_verts
            sample = verts[sorted({0, len(verts) // 2, len(verts) - 1})]
            if np.all(self._inside_values(outer, sample) > 0.5):
                return inner, outer
        return None

    def _contained(self, a: _ElementGeom, b: _ElementGeom) -> Optional[Vector]:
        """Centre of whichever element lies wholly inside the other, or None."""
        if (pair := self._contained_pair(a, b)) is None:
            return None
        return (pair[0].bbox_min + pair[0].bbox_max) / 2

    _COARSE_MIN = 0.2  # m between first-pass samples along an edge
    _REFINE = 16  # closest first-pass samples refined per direction

    def _check_clearance(
        self,
        a: _ElementGeom,
        b: _ElementGeom,
        clearance: float,
    ) -> Optional[dict]:
        """Closest distance under `clearance` between two elements that don't touch. Measured from
        points along each element's edges (not only corners) to the other's surface, both ways - two
        members crossing each other are closest somewhere along their edges, far from any corner.

        Two passes: samples every `coarse` metres, then fine samples around the closest ones. The
        distance to a surface changes no faster than the point moves, so a spot on an edge within
        `clearance` always has a first-pass sample within clearance + coarse/2 - none means no clash."""
        coarse = max(4 * clearance, self._COARSE_MIN)
        fine = max(clearance / 4, 0.005)
        best: Optional[tuple[float, Vector, Vector]] = None
        for src, dst in ((b, a), (a, b)):
            edges = self._near_edges(src, dst, clearance + coarse / 2)
            if edges is None:
                continue
            p0, vec, length = edges
            bvh = dst.get_bvh()

            find_nearest = bvh.find_nearest

            def measure(points: np.ndarray, limit: float) -> list:
                hits = []
                for i, pt in enumerate(points.tolist()):
                    loc, _norm, _idx, dist = find_nearest(pt, limit)
                    if loc is not None:
                        hits.append((dist, i, loc, pt))
                return hits

            edge_of, t = self._samples(length, coarse)
            points = p0[edge_of] + t[:, np.newaxis] * vec[edge_of]
            # Only the samples in the zone around dst (long edges run far past it)
            lo = np.array(dst.bbox_min, dtype=np.float32) - (clearance + coarse / 2)
            hi = np.array(dst.bbox_max, dtype=np.float32) + (clearance + coarse / 2)
            inside = np.all((points >= lo) & (points <= hi), axis=1)
            edge_of, t, points = edge_of[inside], t[inside], points[inside]
            near = sorted(measure(points, clearance + coarse / 2), key=lambda hit: hit[0])
            for dist, i, loc, pt in near[: self._REFINE]:
                e = edge_of[i]
                offsets = np.arange(-coarse / 2, coarse / 2 + fine, fine, dtype=np.float32) / max(length[e], 1e-9)
                ts = np.clip(t[i] + offsets, 0.0, 1.0)
                refined = [(dist, i, loc, pt)] + measure(p0[e] + ts[:, np.newaxis] * vec[e], clearance)
                for d, _i, l, q in refined:
                    if d <= clearance and (best is None or d < best[0]):
                        best = (d, l.copy(), Vector(q)) if dst is a else (d, Vector(q), l.copy())
        if best is None:
            return None
        return self._result(a, b, "clearance", best[1], best[2], best[0])

    @staticmethod
    def _samples(length: np.ndarray, step: float) -> tuple[np.ndarray, np.ndarray]:
        """(edge index, parameter 0..1) for points every `step` along each edge, both ends included."""
        counts = np.clip(np.ceil(length / step).astype(np.int64), 1, 4000) + 1
        edge_of = np.repeat(np.arange(len(length)), counts)
        starts = np.repeat(np.cumsum(counts) - counts, counts)
        t = (np.arange(counts.sum()) - starts) / np.repeat(counts - 1, counts)
        return edge_of, t.astype(np.float32)

    @staticmethod
    def _near_edges(src: _ElementGeom, dst: _ElementGeom, reach: float):
        """(start, vector, length) of `src`'s triangle edges whose box comes within `reach` of `dst`'s
        bounding box, or None."""
        verts, tris = src._ws_verts, src._loop_verts
        if verts is None or tris is None or not len(tris):
            return None
        lo = np.array(dst.bbox_min, dtype=np.float32) - reach
        hi = np.array(dst.bbox_max, dtype=np.float32) + reach
        if src._edges is None:
            edges = np.concatenate((tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]))
            src._edges = np.unique(np.sort(edges, axis=1), axis=0)
        edges = src._edges
        p0, p1 = verts[edges[:, 0]], verts[edges[:, 1]]
        keep = np.all((np.minimum(p0, p1) <= hi) & (np.maximum(p0, p1) >= lo), axis=1)
        if not keep.any():
            return None
        p0, vec = p0[keep], (p1 - p0)[keep]
        return p0, vec, np.linalg.norm(vec, axis=1)
