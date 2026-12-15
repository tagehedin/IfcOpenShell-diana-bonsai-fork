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
        # Per-group rules: {"g": {"mode": "include"|"exclude", "classes": [...], "clearance": 0.05}}
        rules: dict = clash_set.get("group_rules", {}) or {}
        # Per-pair rules, overriding the above for one pair: {"ad": {"mode": "hard"|"clearance", "clearance": 0.3}}
        pair_rules: dict = clash_set.get("pair_rules", {}) or {}

        # Collect elements for all non-empty groups
        all_groups: dict[str, list[_ElementGeom]] = {}
        configured = [g for g in GROUPS if clash_set.get(g)]
        problems: list[str] = []
        for group in configured:
            sources = clash_set[group]
            elements: list[_ElementGeom] = []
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
                elements.extend(found)
            collected = bool(elements)
            rule = rules.get(group) or {}
            classes = set(rule.get("classes", []))
            if rule.get("mode") == "include":
                elements = [e for e in elements if e.ifc_class in classes]
            elif rule.get("mode") == "exclude":
                elements = [e for e in elements if e.ifc_class not in classes]
            if collected and not elements:
                self.warnings.append(f"Group {group.upper()}: the class filter leaves no elements")
            if elements:
                all_groups[group] = elements
                note = (
                    f" ({rule['mode']} {', '.join(sorted(classes))})"
                    if rule.get("mode") in ("include", "exclude")
                    else ""
                )
                if rule.get("clearance"):
                    note += f", clearance {float(rule['clearance']) * 1000:g} mm"
                self._log(f"  Group {group.upper()}: {len(elements)} elements{note}")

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
                clash = self._check_pair(a, b, pair_mode, pair_clearance)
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

    def _check_pair(
        self,
        a: _ElementGeom,
        b: _ElementGeom,
        mode: str,
        clearance: float,
    ) -> Optional[dict]:
        if mode in ("intersection", "collision", "clearance"):
            overlaps = a.get_bvh().overlap(b.get_bvh())
            if overlaps:
                p1, p2 = self._contact_point(a, b, overlaps)
                return self._result(a, b, "collision", p1, p2, 0.0)
            # No surfaces cross, but one element may lie wholly inside the other (a pipe cast in a
            # slab, a fitting inside a recess): a hard clash at the inner element.
            if (inner := self._contained(a, b)) is not None:
                return self._result(a, b, "collision", inner, inner, 0.0)
            if mode == "clearance":
                return self._check_clearance(a, b, clearance)
        return None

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
    def _winding_number(outer: _ElementGeom, point: Vector) -> float:
        """Generalised winding number of the outer element's triangles around a point (solid angle
        sum / 4 pi): about +-1 inside a closed solid, 0 outside. Unlike counting ray hits it stays
        right when the element is several solids that share a face (layered slab or roof, pipe +
        insulation, flanges): the two copies of a shared face point opposite ways and cancel,
        where a ray counts them as one hit and flips inside/outside."""
        tri = outer._ws_verts[outer._loop_verts].astype(np.float64) - np.array(point, dtype=np.float64)
        a, b, c = tri[:, 0], tri[:, 1], tri[:, 2]
        la, lb, lc = (np.linalg.norm(v, axis=1) for v in (a, b, c))
        det = np.einsum("ij,ij->i", a, np.cross(b, c))
        div = (
            la * lb * lc
            + np.einsum("ij,ij->i", a, b) * lc
            + np.einsum("ij,ij->i", b, c) * la
            + np.einsum("ij,ij->i", c, a) * lb
        )
        return float(np.arctan2(det, div).sum() / (2 * np.pi))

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

    def _contained(self, a: _ElementGeom, b: _ElementGeom) -> Optional[Vector]:
        """Centre of whichever element lies wholly inside the other, or None. Only called when no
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
            if all(
                abs(self._winding_number(outer, Vector(verts[i].tolist()))) > 0.5
                for i in {0, len(verts) // 2, len(verts) - 1}
            ):
                return (inner.bbox_min + inner.bbox_max) / 2
        return None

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
