# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Dion Moult <dion@thinkmoult.com>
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

"""Lean link caches (diana-bonsai-fork, audit 2026-12 proposal 26).

Why: every move of any object in Blender costs about 5-7 microseconds per object of every
shown link (Blender walks its whole dependency graph; measured, see memory
issue_link_object_move_cost). A link cache gets one object per element with more than 333
triangles, so MEP and structure links have 1,500+ objects each, and every drag step of a wall
pays ~10 ms per such link on the Linux laptop.

What: an opt-in per link file (the Lean button in Links > Link Speed; the state lives in the link's
.cache.json, see "which links are lean" below). The cache worker merges the link's 3D objects,
storey by storey, into a few large "Chunk" objects before it saves the .cache.blend. A merged
chunk has exactly the layout of Bonsai's own small-element chunks: ``guids`` (GlobalIds) and
``guid_ids`` (end face index per element), each element with its own vertices, plus ``db`` and
``ifc_filepath``. So everything that already reads chunks keeps working unchanged: query and
select linked element, link/element/class visibility (Mask modifier), BCF viewpoints, BlenderClash
and the clash volumes, Clipping Plane Fill, drawings, the simplified navigation model and the Link
Check fingerprint.

How elements are grouped: per storey collection (the "(3D for 2D)" sub-collections separately, the
"(2D)" plan symbols are left alone), sorted along a Z-order curve of their plan centre, then packed
into chunks of at most MAX_VERTS vertices. So a chunk is a compact patch of one storey, which is what
Work Area (work_area.py) needs to switch off what lies outside the area you work on.

Costs (measured, see the feature memory): mesh instancing is lost (identical elements each get their
own copy), so a cache with many repeated elements grows; hiding one element re-evaluates its whole
chunk, which is why chunks are capped.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Optional

import bpy
import numpy as np

from bonsai.bim.module.project import link_colour  # fork 2026-12-17

# Vertices per merged chunk. Tuned on E-60/K-23 (H8-2): see memory feature_lean_links_work_area.
MAX_VERTS = 20_000
CACHE_KEY = "lean"  # key in <ifc>.cache.json: True when the cache was made lean
SKIP_SUFFIX = " (2D)"  # plan-symbol collections: line-only chunks with edge_ids, hidden by default


def _log(msg: str) -> None:
    print(f"[Bonsai] [Lean link] {msg}", flush=True)


# --- which links are lean ----------------------------------------------------------------------
#
# Lean belongs to the link's cache, not to the host file: the cache files sit next to the IFC and every
# project that links that IFC shares them. So the cache's .cache.json says whether it is lean, a rebuild keeps
# what it was, and the Lean button records a request that holds until a rebuild has made the cache that way.
# (A per-host setting would make two projects with different settings rebuild the link on every load.)

_requests: dict[str, bool] = {}  # normalised IFC path -> requested state, until a cache records it
_state_cache: dict[str, tuple[float, Optional[bool]]] = {}  # json path -> (mtime, lean) for the panel


def _key(path: str | os.PathLike) -> str:
    try:
        return os.path.normcase(os.path.realpath(path))
    except Exception:
        return str(path)


def cache_is_lean(ifc_path: str | os.PathLike) -> Optional[bool]:
    """True/False from the link's .cache.json; None when there is no readable cache json."""
    json_path = str(ifc_path) + ".cache.json"
    try:
        mtime = os.path.getmtime(json_path)
    except OSError:
        return None
    cached = _state_cache.get(json_path)
    if cached and cached[0] == mtime:
        return cached[1]
    try:
        value: Optional[bool] = bool(json.loads(Path(json_path).read_text()).get(CACHE_KEY, False))
    except Exception:
        value = None
    _state_cache[json_path] = (mtime, value)
    return value


def request(ifc_path: str | os.PathLike, lean: bool) -> None:
    _requests[_key(ifc_path)] = bool(lean)


def pending(ifc_path: str | os.PathLike) -> Optional[bool]:
    """The requested state while the cache isn't that way yet, else None."""
    key = _key(ifc_path)
    if key not in _requests:
        return None
    if cache_is_lean(ifc_path) == _requests[key]:
        del _requests[key]  # done: the cache records it now
        return None
    return _requests[key]


def wanted(ifc_path: str | os.PathLike) -> bool:
    """How the next cache of this IFC is made: the request if there is one, else as the cache is now."""
    req = pending(ifc_path)
    return bool(cache_is_lean(ifc_path)) if req is None else req


# --- worker side ---------------------------------------------------------------------------------


def worker_step(ifc_path: str, lean: bool) -> None:
    """Called by the cache worker (operator.build_link_cache_command) after the link is baked and
    before the .cache.blend is saved. Records the setting in .cache.json either way, so the user's
    Blender knows what this cache is."""
    if lean:
        stats = make_lean(bpy.data)
        _log(
            f"merged {stats['objects_before']} objects into {stats['objects_after']} "
            f"({stats['elements']} elements, {stats['vertices']:,} vertices) in {stats['seconds']:.1f}s"
        )
    json_path = Path(str(ifc_path) + ".cache.json")
    try:
        data = json.loads(json_path.read_text())
        data[CACHE_KEY] = bool(lean)
        json_path.write_text(json.dumps(data))
    except Exception as e:
        _log(f"could not record the Lean setting in {json_path.name}: {e}")


def _morton(xy: np.ndarray) -> np.ndarray:
    """Z-order key of 2D points (10 bits per axis over their own extent)."""
    if not len(xy):
        return np.zeros(0, np.int64)
    finite = np.isfinite(xy).all(axis=1)
    if not finite.any():
        return np.zeros(len(xy), np.int64)
    # Some IFC exports give an element NaN vertices: keep it, at the corner, out of the extent.
    lo = xy[finite].min(axis=0)
    span = np.maximum(xy[finite].max(axis=0) - lo, 1e-9)
    xy = np.where(finite[:, None], xy, lo)
    q = np.clip(((xy - lo) / span * 1023).astype(np.int64), 0, 1023)

    def spread(v):
        v = (v | (v << 8)) & 0x00FF00FF
        v = (v | (v << 4)) & 0x0F0F0F0F
        v = (v | (v << 2)) & 0x33333333
        v = (v | (v << 1)) & 0x55555555
        return v

    return spread(q[:, 0]) | (spread(q[:, 1]) << 1)


class _Source:
    """One source object's geometry, world space, each element with its own contiguous vertices."""

    __slots__ = ("obj", "guids", "pos", "tris", "mats", "e_v", "e_f", "centre")

    def __init__(self, obj: bpy.types.Object, mat_lut: dict, mat_list: list):
        me = obj.data
        nf, nl, nv = len(me.polygons), len(me.loops), len(me.vertices)
        self.obj = obj
        self.guids = list(obj["guids"])
        co = np.empty(nv * 3, np.float32)
        me.attributes["position"].data.foreach_get("vector", co)
        co = co.reshape(-1, 3).astype(np.float64)
        if not obj.matrix_world.is_identity:
            m = np.array(obj.matrix_world, np.float64)
            co = co @ m[:3, :3].T + m[:3, 3]
        cv = np.empty(nl, np.int32)
        me.attributes[".corner_vert"].data.foreach_get("value", cv)
        cv = cv.reshape(-1, 3)
        fm = np.zeros(nf, np.int32)
        if "material_index" in me.attributes:
            me.attributes["material_index"].data.foreach_get("value", fm)
        # Material slots -> merged material list, one material per colour.
        slots = []
        for mat in me.materials:
            key = link_colour.material_key(mat)  # fork 2026-12-17: Solid colour + Base Color (link_colour.py)
            if key not in mat_lut:
                mat_lut[key] = len(mat_list)
                mat_list.append(mat)
            slots.append(mat_lut[key])
        if not slots:
            if None not in mat_lut:
                mat_lut[None] = len(mat_list)
                mat_list.append(None)
            slots = [mat_lut[None]]
        lut = np.asarray(slots, np.int32)
        self.mats = lut[np.clip(fm, 0, len(lut) - 1)]

        ends = np.minimum(np.asarray(obj["guid_ids"], np.int64), nf)
        if len(ends) != len(self.guids):
            raise ValueError("guids and guid_ids differ in length")
        starts = np.concatenate(([0], ends[:-1]))
        # Element of every face; faces outside every element range are dropped.
        elem_of_face = np.full(nf, -1, np.int64)
        for i, (s, e) in enumerate(zip(starts, ends)):
            if e > s:
                elem_of_face[s:e] = i
        keep = elem_of_face >= 0
        faces = np.nonzero(keep)[0]
        fe = elem_of_face[faces]
        order = np.argsort(fe, kind="stable")
        faces, fe = faces[order], fe[order]
        key = fe[:, None] * nv + cv[faces]
        uniq, inverse = np.unique(key.ravel(), return_inverse=True)
        self.pos = co[uniq % nv].astype(np.float32)
        self.tris = inverse.reshape(-1, 3).astype(np.int64)
        self.mats = self.mats[faces]
        ne = len(self.guids)
        vcount = np.bincount(uniq // nv, minlength=ne)
        fcount = np.bincount(fe, minlength=ne)
        self.e_v = np.concatenate(([0], np.cumsum(vcount))).astype(np.int64)
        self.e_f = np.concatenate(([0], np.cumsum(fcount))).astype(np.int64)
        centre = np.zeros((ne, 3))
        for i in range(ne):
            v0, v1 = self.e_v[i], self.e_v[i + 1]
            if v1 > v0:
                p = self.pos[v0:v1]
                p = p[np.isfinite(p).all(axis=1)]
                centre[i] = (p.min(axis=0) + p.max(axis=0)) / 2 if len(p) else np.nan
        self.centre = centre


def _mergeable(obj: bpy.types.Object) -> bool:
    if obj.type != "MESH" or obj.data is None or "guids" not in obj or "guid_ids" not in obj:
        return False
    if obj.hide_viewport or "edge_ids" in obj:
        return False
    me = obj.data
    nf = len(me.polygons)
    return nf > 0 and len(me.loops) == 3 * nf


def _merge_collection(data, sources: list, mat_list: list, max_verts: int, made: list) -> None:
    """Appends new chunk objects (not yet linked) to `made`. Raises on failure; the caller removes `made`."""
    from bonsai import tool

    db = sources[0].obj.get("db", "")
    ifc_filepath = sources[0].obj.get("ifc_filepath", "")
    # Every element: (source index, element index), its centre and vertex count.
    refs = [(si, ei) for si, s in enumerate(sources) for ei in range(len(s.guids))]
    centres = np.concatenate([s.centre for s in sources])
    nverts = np.concatenate([np.diff(s.e_v) for s in sources])
    order = np.argsort(_morton(centres[:, :2]), kind="stable")
    groups: list[list[int]] = [[]]
    empty: list[int] = []  # elements without triangles: kept (their GlobalId), in the last chunk
    size = 0
    for k in order:
        if nverts[k] == 0:
            empty.append(int(k))
            continue
        if groups[-1] and size + nverts[k] > max_verts:
            groups.append([])
            size = 0
        groups[-1].append(int(k))
        size += int(nverts[k])
    if not groups[-1]:
        return
    groups[-1].extend(empty)
    for group in groups:
        pos, tris, mats, guids, guid_ids = [], [], [], [], []
        vbase = fbase = 0
        for k in group:
            si, ei = refs[k]
            s = sources[si]
            v0, v1, f0, f1 = s.e_v[ei], s.e_v[ei + 1], s.e_f[ei], s.e_f[ei + 1]
            pos.append(s.pos[v0:v1])
            tris.append(s.tris[f0:f1] - v0 + vbase)
            mats.append(s.mats[f0:f1])
            vbase += int(v1 - v0)
            fbase += int(f1 - f0)
            guids.append(s.guids[ei])
            guid_ids.append(fbase)
        p = np.concatenate(pos)
        t = np.concatenate(tris).astype(np.int32)
        m = np.concatenate(mats)
        used, m_local = np.unique(m, return_inverse=True)
        mesh = tool.Loader.create_mesh_from_shape(verts=p, faces=t)
        mesh.name = "Chunk"
        for mi in used:
            mesh.materials.append(mat_list[mi])
        mesh.polygons.foreach_set("material_index", m_local.astype(np.int32))
        mesh.update()
        obj = data.objects.new("Chunk", mesh)
        made.append(obj)
        obj["guids"] = guids
        obj["guid_ids"] = guid_ids
        obj["db"] = db
        obj["ifc_filepath"] = ifc_filepath
        obj["bbim_lean"] = True


def make_lean(data=None, max_verts: int = MAX_VERTS) -> dict:
    """Merge the link objects of every storey collection into chunks of at most max_verts vertices.
    Works on whatever is in bpy.data (the cache worker's freshly baked link). A collection is merged
    completely or, if anything fails, left exactly as it was. Returns statistics."""
    t0 = time.perf_counter()
    data = data or bpy.data
    before = after = n_elements = n_vertices = 0
    for col in list(data.collections):
        if col.library is not None or col.name.endswith(SKIP_SUFFIX):
            continue
        objs = [o for o in col.objects if _mergeable(o)]
        if len(objs) < 2:
            continue
        mat_lut: dict = {}
        mat_list: list = []
        sources = []
        for o in objs:
            try:
                sources.append(_Source(o, mat_lut, mat_list))
            except Exception as e:  # keep that object as it is
                _log(f"kept {o.name} unmerged: {e}")
        if len(sources) < 2:
            continue
        made: list = []
        try:
            _merge_collection(data, sources, mat_list, max_verts, made)
        except Exception as e:
            _log(f"storey '{col.name}' left as it was: {e!r}")
            for obj in made:
                me = obj.data
                data.objects.remove(obj)
                if me is not None and me.users == 0:
                    data.meshes.remove(me)
            made = []
        if not made:
            continue
        for obj in made:
            col.objects.link(obj)
            n_elements += len(obj["guids"])
            n_vertices += len(obj.data.vertices)
        after += len(made)
        before += len(sources)
        old_meshes = {s.obj.data for s in sources}
        for s in sources:
            data.objects.remove(s.obj)
        for me in old_meshes:
            if me.users == 0:
                data.meshes.remove(me)
    for mat in list(data.materials):
        if mat.users == 0 and mat.library is None:
            data.materials.remove(mat)
    return {
        "objects_before": before,
        "objects_after": after,
        "elements": n_elements,
        "vertices": n_vertices,
        "seconds": time.perf_counter() - t0,
    }
