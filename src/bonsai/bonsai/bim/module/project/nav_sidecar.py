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

"""The simplified navigation model of one link, saved next to its cache (diana-bonsai-fork).

``<link>.ifc.cache.nav.npz`` holds the walls, roofs and floors of a link: real triangles, with the element,
storey and material of every triangle. It is made once per link version, in a background Blender, so the
user's Blender never builds it (Martin 2026-12-14: "only once for a project", hiding must not rebuild it).
nav_proxy.py loads it and shows those triangles while the view moves on slow machines.

Made in two places:
- by the background Blender that builds a link's cache (operator.build_link_cache_command), right after it
  saved the new cache .blend, from the objects it has just made;
- for caches made before this file existed: nav_proxy starts a background Blender that opens the existing
  cache .blend and runs this file as a script (``blender -b --factory-startup <cache.blend> --python
  nav_sidecar.py -- <out.npz>``).

Only bpy, numpy and sqlite3 are imported, so the script runs without Bonsai.

Valid while ``source_size``/``source_mtime_ns`` match the cache .blend. A link reload writes the new cache to
a temporary .blend and renames it; renaming keeps size and modification time, so the sidecar written from the
temporary file matches the renamed cache.

Layout (arrays in the .npz):
- ``guids`` (E) GlobalIds of the kept elements; ``elem_storey`` (E) index into ``storeys`` (S), the name of
  the collection the element's chunk is in (a storey in Bonsai's link cache);
- ``elem_tri_start`` / ``elem_vert_start`` (E+1): element e owns triangles [tri_start[e], tri_start[e+1]) and
  vertices [vert_start[e], vert_start[e+1]). Elements never share vertices, so a subset of elements is a
  slice-and-concatenate, no searching;
- ``positions`` (V, 3) float32 in the link's instance coordinates; ``tris`` (T, 3) int32 vertex indices;
- ``tri_mat`` (T) index into ``materials`` (M), material names ("" for none).
"""

from __future__ import annotations

import os
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np

VERSION = 1
SUFFIX = ".ifc.cache.nav.npz"
# Kept while navigating (Martin 2026-12-12: "only walls, roofs and floors"). IfcSlab covers floors, roof
# slabs and landings.
SHELL_CLASSES = (
    "IfcWall",
    "IfcWallStandardCase",
    "IfcWallElementedCase",
    "IfcCurtainWall",
    "IfcRoof",
    "IfcSlab",
    "IfcSlabStandardCase",
    "IfcSlabElementedCase",
)


def _log(message: str) -> None:
    print(f"[Simplify links {time.strftime('%H:%M:%S')}] {message}", flush=True)


def sidecar_for_cache_blend(cache_blend: str | os.PathLike) -> Path:
    """<name>.ifc.cache.blend -> <name>.ifc.cache.nav.npz"""
    p = str(cache_blend)
    if p.endswith(".ifc.cache.blend"):
        return Path(p[: -len(".ifc.cache.blend")] + SUFFIX)
    return Path(p + ".nav.npz")


def sidecar_for_ifc(ifc_path: str | os.PathLike) -> Path:
    # Built from the cache .blend name exactly as Bonsai names it (with_suffix), so the cache worker and
    # nav_proxy agree for any case of the extension: A.IFC -> A.ifc.cache.blend -> A.ifc.cache.nav.npz.
    return sidecar_for_cache_blend(Path(ifc_path).with_suffix(".ifc.cache.blend"))


def check(data: dict) -> None:
    """Raises ValueError when the arrays are not a consistent simplified model (see the module docstring).
    A file that opens but is damaged or foreign would otherwise fail later, while drawing, or give Blender a
    mesh with vertex indices out of range."""
    missing = [k for k in ("guids", "elem_storey", "storeys", "elem_tri_start", "elem_vert_start", "positions",
                           "tris", "tri_mat", "materials") if k not in data]  # fmt: skip
    if missing:
        raise ValueError(f"missing arrays {missing}")
    e, s, m = len(data["guids"]), len(data["storeys"]), len(data["materials"])
    ts, vs = data["elem_tri_start"], data["elem_vert_start"]
    tris, positions, tri_mat, storey = data["tris"], data["positions"], data["tri_mat"], data["elem_storey"]
    if positions.ndim != 2 or positions.shape[1] != 3 or tris.ndim != 2 or tris.shape[1] != 3:
        raise ValueError("positions and tris must have 3 columns")
    if len(storey) != e or len(ts) != e + 1 or len(vs) != e + 1 or len(tri_mat) != len(tris):
        raise ValueError("array lengths do not match the number of elements or triangles")
    if ts[0] != 0 or vs[0] != 0 or ts[-1] != len(tris) or vs[-1] != len(positions):
        raise ValueError("element ranges do not cover the triangles and vertices")
    if (np.diff(ts) < 0).any() or (np.diff(vs) < 0).any():
        raise ValueError("element ranges are not in order")
    if e and (storey.min() < 0 or storey.max() >= s):
        raise ValueError("storey index out of range")
    if len(tri_mat) and (tri_mat.min() < 0 or tri_mat.max() >= max(m, 1)):
        raise ValueError("material index out of range")
    if len(tris):
        # Every triangle must use only its own element's vertices.
        owner = np.repeat(np.arange(e), np.diff(ts))
        lo, hi = vs[owner][:, None], vs[owner + 1][:, None]
        if ((tris < lo) | (tris >= hi)).any():
            raise ValueError("triangle vertex index outside its element's vertices")


def source_stat(cache_blend: str | os.PathLike) -> tuple[int, int]:
    st = os.stat(cache_blend)
    return st.st_size, st.st_mtime_ns


def shell_guids(db: str) -> frozenset:
    """GlobalIds of the walls, roofs and slabs in a link's element database."""
    con = sqlite3.connect(db)
    try:
        marks = ",".join("?" * len(SHELL_CLASSES))
        rows = con.execute(f"SELECT global_id FROM elements WHERE ifc_class IN ({marks})", SHELL_CLASSES)
        return frozenset(r[0] for r in rows)
    finally:
        con.close()


def extract(chunks, fallback_db: str | None = None) -> dict:
    """Arrays (see the module docstring) from Bonsai link chunk objects: mesh objects with ``guids``,
    ``guid_ids`` (end face index per element) and ``db`` (element database). Chunks must be triangulated, as
    Bonsai's link chunks are."""
    t0 = time.perf_counter()
    keep_by_db: dict[str, frozenset] = {}
    storeys: dict[str, int] = {}
    materials: dict[str, int] = {}
    guids_out: list[str] = []
    elem_storey: list[int] = []
    tri_counts: list[np.ndarray] = []
    vert_counts: list[np.ndarray] = []
    positions: list[np.ndarray] = []
    tris_out: list[np.ndarray] = []
    mats_out: list[np.ndarray] = []
    vert_base = 0
    n_chunks = n_used = n_elements = n_chunk_tris = 0
    for chunk in chunks:
        n_chunks += 1
        db = chunk.get("db")
        if db and not os.path.exists(db) and fallback_db and os.path.exists(fallback_db):
            db = fallback_db  # the project was moved after the cache was made
        if not db:
            continue
        if db not in keep_by_db:
            t = time.perf_counter()
            try:
                keep_by_db[db] = shell_guids(db)
            except sqlite3.Error as e:
                # Never write an empty model for an unreadable database: the link would then hide for good.
                raise RuntimeError(f"could not read element database {db}: {e}") from e
            _log(
                f"  element database {os.path.basename(db)}: {len(keep_by_db[db])} walls/roofs/floors, "
                f"read in {(time.perf_counter() - t) * 1000:.0f} ms"
            )
        keep = keep_by_db[db]
        guids = list(chunk["guids"])
        n_elements += len(guids)
        selected = [i for i, g in enumerate(guids) if g in keep]
        if not selected:
            continue
        me = chunk.data
        nf, nl = len(me.polygons), len(me.loops)
        n_chunk_tris += nf
        if nl != 3 * nf:
            _log(f"  chunk {chunk.name} skipped: not triangulated ({nf} faces, {nl} corners)")
            continue
        ends = np.minimum(np.asarray(chunk["guid_ids"], np.int64), nf)
        starts = np.concatenate(([0], ends[:-1]))
        selected = [i for i in selected if i < len(ends) and ends[i] > starts[i]]
        if not selected:
            continue
        n_used += 1
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.attributes["position"].data.foreach_get("vector", co)
        co = co.reshape(-1, 3)
        if not chunk.matrix_world.is_identity:
            m = np.array(chunk.matrix_world, np.float32)
            co = co @ m[:3, :3].T + m[:3, 3]
        corner_vert = np.empty(nl, np.int32)
        me.attributes[".corner_vert"].data.foreach_get("value", corner_vert)
        corner_vert = corner_vert.reshape(-1, 3)
        face_mat = np.zeros(nf, np.int32)
        if "material_index" in me.attributes:
            me.attributes["material_index"].data.foreach_get("value", face_mat)
        slot_names = [s.material.name if s.material else "" for s in chunk.material_slots] or [""]
        lut = np.array([materials.setdefault(n, len(materials)) for n in slot_names], np.int32)
        storey_name = chunk.users_collection[0].name if chunk.users_collection else ""
        storey = storeys.setdefault(storey_name, len(storeys))

        # Faces of the selected elements, element by element; each element gets its own vertices.
        counts = np.array([ends[i] - starts[i] for i in selected], np.int64)
        faces = np.concatenate([np.arange(starts[i], ends[i]) for i in selected])
        elem_local = np.repeat(np.arange(len(selected)), counts)
        tri_v = corner_vert[faces]  # (n, 3) chunk vertex indices
        key = elem_local[:, None].astype(np.int64) * len(co) + tri_v
        uniq, inverse = np.unique(key.ravel(), return_inverse=True)
        uniq_elem = uniq // len(co)
        uniq_vert = uniq % len(co)
        # np.unique sorts by element first, so each element's vertices are contiguous.
        vcounts = np.bincount(uniq_elem, minlength=len(selected))
        positions.append(co[uniq_vert])
        tris_out.append((inverse.reshape(-1, 3) + vert_base).astype(np.int32))
        mats_out.append(lut[np.minimum(face_mat[faces], len(lut) - 1)])
        tri_counts.append(counts)
        vert_counts.append(vcounts)
        vert_base += len(uniq)
        for i in selected:
            guids_out.append(guids[i])
            elem_storey.append(storey)

    tc = np.concatenate(tri_counts) if tri_counts else np.zeros(0, np.int64)
    vc = np.concatenate(vert_counts) if vert_counts else np.zeros(0, np.int64)
    data = {
        "version": np.array(VERSION),
        "guids": np.array(guids_out, dtype=str) if guids_out else np.zeros(0, dtype="<U22"),
        "elem_storey": np.array(elem_storey, np.int32),
        "storeys": np.array(sorted(storeys, key=storeys.get), dtype=str) if storeys else np.zeros(0, dtype="<U1"),
        "elem_tri_start": np.concatenate(([0], np.cumsum(tc))).astype(np.int64),
        "elem_vert_start": np.concatenate(([0], np.cumsum(vc))).astype(np.int64),
        "positions": np.concatenate(positions).astype(np.float32) if positions else np.zeros((0, 3), np.float32),
        "tris": np.concatenate(tris_out) if tris_out else np.zeros((0, 3), np.int32),
        "tri_mat": np.concatenate(mats_out).astype(np.int32) if mats_out else np.zeros(0, np.int32),
        "materials": np.array(sorted(materials, key=materials.get), dtype=str) if materials else np.zeros(0, "<U1"),
    }
    _log(
        f"  extracted {len(guids_out)} walls/roofs/floors of {n_elements} elements from {n_used} of {n_chunks} "
        f"chunks: {len(data['tris']):,} triangles ({100.0 * len(data['tris']) / max(n_chunk_tris, 1):.1f}% of "
        f"those chunks), {len(data['positions']):,} vertices, {len(storeys)} storeys, {len(materials)} materials, "
        f"in {(time.perf_counter() - t0) * 1000:.0f} ms"
    )
    return data


def write(out: Path, data: dict, source: tuple[int, int]) -> None:
    """Writes atomically: a half-written sidecar is never read."""
    out = Path(out)
    tmp = out.with_name(out.name[: -len(".npz")] + ".tmp.npz")
    np.savez(tmp, source_size=np.array(source[0]), source_mtime_ns=np.array(source[1]), **data)
    os.replace(tmp, out)
    _log(f"  wrote {out.name} ({out.stat().st_size / 1e6:.1f} MB)")


def read(path: Path, cache_blend: str | os.PathLike) -> dict | None:
    """The sidecar's arrays, or None when it is missing, unreadable, of another version or made from another
    cache .blend than the current one."""
    try:
        with np.load(path, allow_pickle=False) as f:
            if int(f["version"]) != VERSION:
                return None
            if (int(f["source_size"]), int(f["source_mtime_ns"])) != source_stat(cache_blend):
                return None
            return {k: f[k] for k in f.files}
    except Exception:
        # Missing, cut off (crash, full disk, interrupted copy: BadZipFile, EOFError) or otherwise unreadable:
        # treated as missing, so it is made again instead of blocking the link (found by stress test 2026-12-14).
        return None


def chunk_objects(objects):
    return [o for o in objects if o.type == "MESH" and "guid_ids" in o and "guids" in o]


def write_from_objects(objects, out: Path, cache_blend: str | os.PathLike) -> None:
    t = time.perf_counter()
    _log(f"making simplified model {Path(out).name}")
    fallback_db = str(cache_blend).removesuffix(".blend").removesuffix(".tmp") + ".sqlite"
    write(out, extract(chunk_objects(objects), fallback_db), source_stat(cache_blend))
    _log(f"simplified model {Path(out).name} done in {time.perf_counter() - t:.1f} s")


if __name__ == "__main__":
    # blender -b --factory-startup <link>.ifc.cache.blend --python nav_sidecar.py -- <out.npz>
    import bpy

    try:
        out = Path(sys.argv[sys.argv.index("--") + 1])
        write_from_objects(bpy.data.objects, out, bpy.data.filepath)
    except Exception:
        import traceback

        traceback.print_exc()
        sys.exit(1)
