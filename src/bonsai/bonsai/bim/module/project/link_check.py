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

"""Link Check and the "what changed" report of a link reload (diana-bonsai-fork).

Link Check compares every link with the host model: is the IFC file newer than the loaded link, is a
newer version of the file in the same folder, length unit, map coordinates, north, where the link lies
compared with the host, storey names and heights, and IDs (GlobalIds) the link shares with the host or
with another link. Each check gets OK / Check / Problem and a sentence that says what it means.

The change report lists what the consultant changed since the previous reload: new, removed and changed
elements (by GlobalId), with Zoom, and coloured boxes in the viewport (green new, orange changed, red
removed). It stays until the next reload, also after a restart (it is a file next to the link's cache).

Nothing here opens a link's IFC in the user's Blender. The background Blender that rebuilds a link's cache
already has the IFC open; it writes two small files next to the cache (write_worker_sidecars):

- ``<link>.ifc.cache.check.json``: schema, application, unit, map conversion, north, storeys;
- ``<link>.ifc.cache.fingerprint.new.npz``: per element GlobalId, class, name, storey, bounding box,
  triangle count, centre of its triangles, a hash of its key attributes and a hash of its properties.

When the new cache replaces the old one (commit_reload, called by LoadLink and link_jobs), the new
fingerprint is compared with the previous one, the result is written to ``<link>.ifc.cache.changes.json``
and the new fingerprint becomes ``<link>.ifc.cache.fingerprint.npz``. Caches made before this file existed
have no fingerprint: their first reload starts the tracking, the next one lists changes.

The checks run on demand (Check Links), after a link reload and after a file is opened. They read only the
small files above, the cache's .json and, for old caches, the element database (.cache.sqlite).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional

import bpy
import numpy as np

VERSION = 1
META_SUFFIX = ".ifc.cache.check.json"
FP_SUFFIX = ".ifc.cache.fingerprint.npz"
FP_NEW_SUFFIX = ".ifc.cache.fingerprint.new.npz"
CHANGES_SUFFIX = ".ifc.cache.changes.json"

# Tolerances. Martin's call (proposal 16); these are the defaults, written here in one place.
GEOMETRY_TOLERANCE = 0.002  # m: an element whose box or centre moved less than this is unchanged
STOREY_TOLERANCE = 0.010  # m: storey heights closer than this match
STOREY_PROBLEM = 0.5  # m: more than this is a problem, between the two only "check"
POSITION_MARGIN = 2.0  # m around the host's elements in the position check
SIZE_TOO_SMALL = 0.02  # m: median element size below this means a wrong export unit
SIZE_TOO_LARGE = 200.0  # m: median element size above this means a wrong export unit
NORTH_TOLERANCE = 0.01  # degrees
CHURN_SHARE = 0.5  # more than half the elements new or removed: probably new IDs, not real changes
MAX_BOXES = 50000  # viewport boxes per link; beyond that only the first ones are drawn

OK, WARN, ERROR, UNKNOWN = "OK", "WARN", "ERROR", "UNKNOWN"
_RANK = {OK: 0, UNKNOWN: 1, WARN: 2, ERROR: 3}

# Attributes kept per element for the change report, with their name in the report.
EXTRA_ATTRIBUTES = {
    "type_names": "type",
    "predefined": "predefined type",
    "object_types": "object type",
    "tags": "tag",
}

SPATIAL_CLASSES = {
    "IfcProject",
    "IfcSite",
    "IfcBuilding",
    "IfcBuildingStorey",
    "IfcSpace",
    "IfcFacility",
    "IfcFacilityPart",
    "IfcBridge",
    "IfcBridgePart",
    "IfcRoad",
    "IfcRoadPart",
    "IfcRailway",
    "IfcRailwayPart",
    "IfcMarineFacility",
    "IfcMarinePart",
    "IfcExternalSpatialElement",
    "IfcSpatialZone",
}


def sidecar(ifc_path: str | os.PathLike, suffix: str) -> Path:
    """<name>.ifc -> <name><suffix>, from the cache .blend name exactly as Bonsai names it (with_suffix), so
    the worker and the user's Blender agree for any case of the extension (same rule as nav_sidecar)."""
    blend = str(Path(ifc_path).with_suffix(".ifc.cache.blend"))
    return Path(blend[: -len(".ifc.cache.blend")] + suffix)


def _hash(*values: Any) -> int:
    h = hashlib.blake2b(digest_size=8)
    for v in values:
        h.update(repr(v).encode("utf-8", "replace"))
        h.update(b"\x1f")
    return int.from_bytes(h.digest(), "little", signed=True)


def _write_json_atomic(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)


def _log(message: str) -> None:
    print(f"[Bonsai] [Link Check] {message}", flush=True)


# =====================================================================================================
# Worker side: runs inside the background Blender that builds a link's cache (the link IFC is open)
# =====================================================================================================


def write_worker_sidecars(ifc_path: str | os.PathLike, ifc_file, objects, tmp_blend: str | os.PathLike) -> None:
    """Write the check data and the new fingerprint of a link. Called by the cache worker after it saved
    the new cache .blend (tmp_blend), with the objects it made and the IFC it has open."""
    import bonsai.tool as tool

    t0 = time.perf_counter()
    ifc_path = Path(ifc_path)
    gprops = tool.Georeference.get_georeference_props()
    meta = collect_meta(ifc_file, gprops)
    meta["ifc_mtime"] = ifc_path.stat().st_mtime if ifc_path.exists() else 0.0
    _write_json_atomic(sidecar(ifc_path, META_SUFFIX), meta)
    t1 = time.perf_counter()
    fp = fingerprint_from_objects(objects, ifc_file)
    st = os.stat(tmp_blend)
    fp["source_size"] = np.array(st.st_size)
    fp["source_mtime_ns"] = np.array(st.st_mtime_ns)
    fp["offset"] = np.array(_offset_key(meta), dtype=str)
    out = sidecar(ifc_path, FP_NEW_SUFFIX)
    tmp = out.with_name(out.name[: -len(".npz")] + ".tmp.npz")
    np.savez(tmp, **fp)
    os.replace(tmp, out)
    _log(
        f"wrote check data ({(t1 - t0) * 1000:.0f} ms) and fingerprint of {len(fp['guids'])} elements "
        f"({time.perf_counter() - t1:.1f} s)"
    )


def _offset_key(meta: dict) -> str:
    """How link coordinates were shifted when the cache was made (the host's false origin). Boxes from two
    caches can only be compared when this is the same."""
    o = meta.get("blender_offset") or {}
    return json.dumps([o.get(k) for k in ("has", "x", "y", "z", "xa", "xo")])


def collect_meta(ifc_file, gprops) -> dict:
    import ifcopenshell.util.geolocation
    import ifcopenshell.util.placement
    import ifcopenshell.util.unit

    unit_scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    meta: dict[str, Any] = {"version": VERSION, "schema": ifc_file.schema, "unit_scale": unit_scale}
    try:
        unit = ifcopenshell.util.unit.get_project_unit(ifc_file, "LENGTHUNIT")
        meta["length_unit"] = ifcopenshell.util.unit.get_full_unit_name(unit) if unit else ""
    except Exception:
        meta["length_unit"] = ""
    try:
        fn = ifc_file.header.file_name
        meta["application"] = str(fn.originating_system or fn.preprocessor_version or "")
        meta["exported"] = str(fn.time_stamp or "")
    except Exception:
        meta["application"] = meta["exported"] = ""
    try:
        meta["crs"] = (ifcopenshell.util.geolocation.get_crs(ifc_file) or {}).get("Name") or ""
    except Exception:
        meta["crs"] = ""
    try:
        p = ifcopenshell.util.geolocation.get_helmert_transformation_parameters(ifc_file)
        meta["map_conversion"] = (
            {"e": p.e, "n": p.n, "h": p.h, "xaa": p.xaa, "xao": p.xao, "scale": p.scale} if p else None
        )
    except Exception:
        meta["map_conversion"] = None
    try:
        meta["true_north"] = float(ifcopenshell.util.geolocation.get_true_north(ifc_file))
        meta["grid_north"] = float(ifcopenshell.util.geolocation.get_grid_north(ifc_file))
    except Exception:
        meta["true_north"] = meta["grid_north"] = 0.0
    has = bool(getattr(gprops, "has_blender_offset", False))
    off = {"has": has}
    if has:
        off.update(
            x=gprops.blender_offset_x,
            y=gprops.blender_offset_y,
            z=gprops.blender_offset_z,
            xa=gprops.blender_x_axis_abscissa,
            xo=gprops.blender_x_axis_ordinate,
        )
    meta["blender_offset"] = off
    storeys = []
    for s in ifc_file.by_type("IfcBuildingStorey"):
        try:
            elevation = ifcopenshell.util.placement.get_storey_elevation(s) * unit_scale
        except Exception:
            elevation = (getattr(s, "Elevation", 0.0) or 0.0) * unit_scale
        point = _storey_point_in_cache(s, unit_scale, off)
        storeys.append(
            {"name": s.Name or f"Storey {s.id()}", "guid": s.GlobalId, "elevation": elevation, "point": point}
        )
    meta["storeys"] = storeys
    # The same GlobalId on more than one element inside the link itself (a broken export): the number of such IDs.
    # Openings and other voids are left out: Revit gives the openings of one element the same ID (K-20: 8 IDs on
    # 40 openings); they are never shown, clashed or sent in BCF, so they would only be a false alarm.
    ids: dict[str, int] = {}
    for e in ifc_file.by_type("IfcProduct"):
        if not e.is_a("IfcFeatureElement"):
            ids[e.GlobalId] = ids.get(e.GlobalId, 0) + 1
    meta["internal_duplicate_ids"] = sum(1 for n in ids.values() if n > 1)
    return meta


def _storey_point_in_cache(storey, unit_scale: float, off: dict) -> list[float]:
    """The storey's origin in the coordinates of the link cache's objects: the same shift as the cache
    worker gives each element's matrix (LoadLinkedProject.bake_geometry_pass)."""
    import ifcopenshell.util.geolocation
    import ifcopenshell.util.placement

    try:
        if storey.ObjectPlacement:
            m = np.array(ifcopenshell.util.placement.get_local_placement(storey.ObjectPlacement), dtype=float)
        else:
            m = np.eye(4)
            m[2][3] = getattr(storey, "Elevation", 0.0) or 0.0
        m[0:3, 3] *= unit_scale
        if off.get("has"):
            m = ifcopenshell.util.geolocation.global2local(
                m,
                float(off["x"]) * unit_scale,
                float(off["y"]) * unit_scale,
                float(off["z"]) * unit_scale,
                float(off["xa"]),
                float(off["xo"]),
            )
        return [float(v) for v in m[0:3, 3]]
    except Exception:
        return [0.0, 0.0, 0.0]


def _chunk_ranges(me, ends: np.ndarray):
    """Per element: (vertex indices of its faces as (n, 3) or edges as (n, 2), element of each row)."""
    nf = len(me.polygons)
    if nf:
        nl = len(me.loops)
        if nl != 3 * nf:
            return None
        corner_vert = np.empty(nl, np.int32)
        me.attributes[".corner_vert"].data.foreach_get("value", corner_vert)
        return corner_vert.reshape(-1, 3), np.minimum(ends, nf)
    return None


def fingerprint_from_objects(objects, ifc_file) -> dict:
    """Per element arrays (see the module docstring) from Bonsai link cache objects: mesh objects with
    ``guids`` and ``guid_ids`` (end face index per element). Elements that appear in several objects (3D
    and plan symbol) are merged."""
    guid_rows: list[str] = []
    storey_rows: list[str] = []
    mins: list[np.ndarray] = []
    maxs: list[np.ndarray] = []
    sums: list[np.ndarray] = []
    counts: list[np.ndarray] = []
    for obj in objects:
        if obj.type != "MESH" or "guids" not in obj or "guid_ids" not in obj:
            continue
        me = obj.data
        guids = list(obj["guids"])
        if not guids:
            continue
        storey = obj.users_collection[0].name if obj.users_collection else ""
        for suffix in (" (3D for 2D)", " (2D)"):
            storey = storey.removesuffix(suffix)
        co = np.empty(len(me.vertices) * 3, np.float64)
        me.attributes["position"].data.foreach_get("vector", co)
        co = co.reshape(-1, 3)
        if not obj.matrix_world.is_identity:
            m = np.array(obj.matrix_world, np.float64)
            co = co @ m[:3, :3].T + m[:3, 3]
        n = len(guids)
        e_min = np.full((n, 3), np.nan)
        e_max = np.full((n, 3), np.nan)
        e_sum = np.zeros((n, 3))
        e_cnt = np.zeros(n, np.int64)
        nf = len(me.polygons)
        # fork (lean_links.py): every triangulated object uses the same centre measure (mean of triangle
        # centres), so an element doesn't seem to move when it changes from a separate object to a chunk
        # (Lean link caches, or an update that crosses Bonsai's 333-triangle threshold). Was: vertex mean.
        ranges = _chunk_ranges(me, np.asarray(obj["guid_ids"], np.int64))
        if ranges is None and n == 1 and len(co):
            # One element in a non-triangulated mesh: all its vertices, no face lookup.
            e_min[0], e_max[0] = co.min(axis=0), co.max(axis=0)
            e_cnt[0] = nf
            e_sum[0] = co.mean(axis=0) * nf
        elif ranges is not None:
            tri, ends = ranges
            starts = np.concatenate(([0], ends[:-1]))
            e_cnt = np.maximum(ends - starts, 0)
            used = int(e_cnt.sum())
            pts = co[tri[:used]]  # (T, 3 corners, xyz); elements own consecutive faces
            nonempty = np.nonzero(e_cnt)[0]
            if len(nonempty):
                at = starts[nonempty]
                e_min[nonempty] = np.minimum.reduceat(pts.min(axis=1), at)
                e_max[nonempty] = np.maximum.reduceat(pts.max(axis=1), at)
                e_sum[nonempty] = np.add.reduceat(pts.sum(axis=1) / 3.0, at)
        elif nf == 0 and "edge_ids" in obj and len(me.edges):
            # Line-only plan symbols (no faces), one box per element from its own edges (edge_ids: end edge index
            # per element). A box of the whole object would give every door of a storey the box of all its door
            # symbols, so moving one door would report all of them as changed. Counted as 0 triangles.
            edge_verts = np.empty(len(me.edges) * 2, np.int32)
            me.edges.foreach_get("vertices", edge_verts)
            edge_verts = edge_verts.reshape(-1, 2)
            ends = np.minimum(np.asarray(obj["edge_ids"], np.int64), len(edge_verts))
            if len(ends) == n:
                starts = np.concatenate(([0], ends[:-1]))
                used = int(max(ends.max(initial=0), 0))
                pts = co[edge_verts[:used]]  # (E, 2 ends, xyz)
                nonempty = np.nonzero(ends > starts)[0]
                if len(nonempty):
                    at = starts[nonempty]
                    e_min[nonempty] = np.minimum.reduceat(pts.min(axis=1), at)
                    e_max[nonempty] = np.maximum.reduceat(pts.max(axis=1), at)
        elif len(co):
            # Line-only without per-element edges (caches from before edge_ids): one box per object.
            e_min[:] = co.min(axis=0)
            e_max[:] = co.max(axis=0)
        guid_rows.extend(guids)
        storey_rows.extend([storey] * n)
        mins.append(e_min)
        maxs.append(e_max)
        sums.append(e_sum)
        counts.append(e_cnt)

    if guid_rows:
        all_min, all_max = np.concatenate(mins), np.concatenate(maxs)
        all_sum, all_cnt = np.concatenate(sums), np.concatenate(counts)
        uniq, first, inverse = np.unique(np.array(guid_rows), return_index=True, return_inverse=True)
        k = len(uniq)
        b_min = np.full((k, 3), np.nan)
        b_max = np.full((k, 3), np.nan)
        c_sum = np.zeros((k, 3))
        c_cnt = np.zeros(k, np.int64)
        np.fmin.at(b_min, inverse, all_min)
        np.fmax.at(b_max, inverse, all_max)
        np.add.at(c_sum, inverse, all_sum)
        np.add.at(c_cnt, inverse, all_cnt)
        centre = np.where(c_cnt[:, None] > 0, c_sum / np.maximum(c_cnt, 1)[:, None], (b_min + b_max) / 2)
        storeys = [storey_rows[i] for i in first]
        guids = [str(g) for g in uniq]
    else:
        guids, storeys = [], []
        b_min = b_max = centre = np.zeros((0, 3))
        c_cnt = np.zeros(0, np.int64)

    classes, names, extra, attr_hash = _element_attributes(ifc_file, guids, storeys)
    prop_hash = _property_hashes(objects, guids)
    return {
        "version": np.array(VERSION),
        "guids": np.array(guids, dtype=str) if guids else np.zeros(0, "<U22"),
        "classes": np.array(classes, dtype=str) if classes else np.zeros(0, "<U1"),
        "names": np.array(names, dtype=str) if names else np.zeros(0, "<U1"),
        "storeys": np.array(storeys, dtype=str) if storeys else np.zeros(0, "<U1"),
        "bbox": np.hstack((b_min, b_max)).astype(np.float64) if guids else np.zeros((0, 6)),
        "centre": centre.astype(np.float64),
        "tris": c_cnt.astype(np.int64),
        **{k: (np.array(v, dtype=str) if v else np.zeros(0, "<U1")) for k, v in extra.items()},
        "attr_hash": np.array(attr_hash, dtype=np.int64),
        "prop_hash": np.array(prop_hash, dtype=np.int64),
    }


def _element_attributes(ifc_file, guids: list[str], storeys: list[str]):
    import ifcopenshell.util.element

    classes, names, hashes = [], [], []
    extra: dict[str, list[str]] = {k: [] for k in EXTRA_ATTRIBUTES}
    for guid, storey in zip(guids, storeys):
        try:
            el = ifc_file.by_guid(guid)
        except Exception:
            el = None
        if el is None:
            classes.append("")
            names.append("")
            for values in extra.values():
                values.append("")
            hashes.append(_hash(storey))
            continue
        cls = el.is_a()
        name = el.Name or ""
        try:
            element_type = ifcopenshell.util.element.get_type(el)
            type_name = (element_type.Name or "") if element_type else ""
            predefined = ifcopenshell.util.element.get_predefined_type(el) or ""
        except Exception:
            type_name = predefined = ""
        values = {
            "type_names": type_name,
            # Unset and NOTDEFINED mean the same; exporters (IFC2X3 vs IFC4) differ in which they write.
            "predefined": "" if str(predefined) in ("NOTDEFINED", "None") else str(predefined),
            "object_types": str(getattr(el, "ObjectType", None) or ""),
            "tags": str(getattr(el, "Tag", None) or ""),
        }
        for k, v in values.items():
            extra[k].append(v)
        classes.append(cls)
        names.append(name)
        hashes.append(_hash(cls, name, *values.values(), storey))
    return classes, names, extra, hashes


def _property_hashes(objects, guids: list[str]) -> list[int]:
    """A hash of each element's own property sets, from the element database the worker has just written."""
    db = next((o.get("db") for o in objects if o.get("db")), None)
    if not db or not os.path.exists(db) or not guids:
        return [0] * len(guids)
    hashes: dict[str, Any] = {}
    con = sqlite3.connect(db)
    try:
        rows = con.execute(
            "SELECT e.global_id, p.set_name, p.name, p.value FROM properties p "
            "JOIN elements e ON e.id = p.element_id ORDER BY p.element_id, p.set_name, p.name"
        )
        wanted = set(guids)
        for guid, set_name, name, value in rows:
            if guid not in wanted:
                continue
            h = hashes.get(guid)
            if h is None:
                h = hashes[guid] = hashlib.blake2b(digest_size=8)
            h.update(f"{set_name}\x1f{name}\x1f{value}\x1e".encode("utf-8", "replace"))
    except sqlite3.Error:
        return [0] * len(guids)
    finally:
        con.close()
    return [int.from_bytes(hashes[g].digest(), "little", signed=True) if g in hashes else 0 for g in guids]


# =====================================================================================================
# The user's Blender: fingerprint comparison when the new cache replaces the old one
# =====================================================================================================


def read_fingerprint(path: Path) -> Optional[dict]:
    try:
        with np.load(path, allow_pickle=False) as f:
            if int(f["version"]) != VERSION:
                return None
            return {k: f[k] for k in f.files}
    except Exception:
        return None


def commit_reload(ifc_path: str | os.PathLike, link_name: str = "") -> Optional[dict]:
    """The link's new cache .blend is in place: compare the new fingerprint with the previous one, write the
    change report and keep the new fingerprint. Never raises: a failure only means no change report."""
    try:
        return _commit_reload(Path(ifc_path), link_name)
    except Exception as e:
        import traceback

        traceback.print_exc()
        _log(f"change report skipped: {e!r}")
        return None


def _commit_reload(ifc_path: Path, link_name: str) -> Optional[dict]:
    new_path = sidecar(ifc_path, FP_NEW_SUFFIX)
    old_path = sidecar(ifc_path, FP_SUFFIX)
    blend = ifc_path.with_suffix(".ifc.cache.blend")
    if not new_path.exists():
        return None
    new = read_fingerprint(new_path)
    # Only the fingerprint made together with this cache .blend counts (a rename keeps size and time).
    if new is None or not blend.exists():
        return None
    st = os.stat(blend)
    if (int(new["source_size"]), int(new["source_mtime_ns"])) != (st.st_size, st.st_mtime_ns):
        _log(f"{ifc_path.name}: fingerprint does not belong to the current cache; ignored")
        os.remove(new_path)
        return None
    old = read_fingerprint(old_path) if old_path.exists() else None
    t = time.perf_counter()
    report = compare_fingerprints(old, new)
    report["link"] = link_name or ifc_path.name
    report["time"] = time.time()
    report["ifc_mtime"] = ifc_path.stat().st_mtime if ifc_path.exists() else 0.0
    _write_json_atomic(sidecar(ifc_path, CHANGES_SUFFIX), report)
    os.replace(new_path, old_path)
    ChangeReports.forget(str(ifc_path))
    _log(f"{ifc_path.name}: {summary_text(report)} (compared in {(time.perf_counter() - t) * 1000:.0f} ms)")
    return report


def compare_fingerprints(old: Optional[dict], new: dict) -> dict:
    report: dict[str, Any] = {"version": VERSION, "new_count": int(len(new["guids"]))}
    if old is None:
        report.update(first=True, old_count=0, added=0, removed=0, changed=0, items=[])
        return report
    old_index = {str(g): i for i, g in enumerate(old["guids"])}
    new_index = {str(g): i for i, g in enumerate(new["guids"])}
    added = [g for g in new_index if g not in old_index]
    removed = [g for g in old_index if g not in new_index]
    common = [g for g in new_index if g in old_index]
    positions = str(old.get("offset", "")) == str(new.get("offset", ""))
    report.update(first=False, old_count=int(len(old["guids"])), positions_compared=positions)

    items: list[dict] = []

    def item(kind: str, src: dict, i: int, reason: str = "") -> dict:
        bbox = src["bbox"][i]
        return {
            "g": str(src["guids"][i]),
            "k": kind,
            "c": str(src["classes"][i]),
            "n": str(src["names"][i]),
            "s": str(src["storeys"][i]),
            "r": reason,
            "b": [None if math.isnan(v) else round(float(v), 4) for v in bbox],
        }

    for g in added:
        items.append(item("added", new, new_index[g]))
    for g in removed:
        items.append(item("removed", old, old_index[g]))

    n_geo = n_data = 0
    if common:
        oi = np.array([old_index[g] for g in common])
        ni = np.array([new_index[g] for g in common])
        tris_diff = old["tris"][oi] != new["tris"][ni]
        if positions:
            ob, nb = old["bbox"][oi], new["bbox"][ni]
            box_diff = np.nan_to_num(np.abs(nb - ob), nan=0.0).max(axis=1)
            box_diff[np.isnan(ob).any(axis=1) != np.isnan(nb).any(axis=1)] = np.inf
            shift = np.linalg.norm(np.nan_to_num(new["centre"][ni] - old["centre"][oi]), axis=1)
            osize, nsize = ob[:, 3:] - ob[:, :3], nb[:, 3:] - nb[:, :3]
            size_diff = np.nan_to_num(np.abs(nsize - osize), nan=0.0).max(axis=1)
            geo = tris_diff | (box_diff > GEOMETRY_TOLERANCE) | (shift > GEOMETRY_TOLERANCE)
        else:
            shift = size_diff = np.zeros(len(common))
            geo = tris_diff
        attr = old["attr_hash"][oi] != new["attr_hash"][ni]
        props = old["prop_hash"][oi] != new["prop_hash"][ni]
        for k in np.nonzero(geo | attr | props)[0]:
            o, n = int(oi[k]), int(ni[k])
            reasons = []
            if geo[k]:
                n_geo += 1
                if not tris_diff[k] and size_diff[k] <= GEOMETRY_TOLERANCE and shift[k] > GEOMETRY_TOLERANCE:
                    reasons.append(f"moved {shift[k] * 1000:.0f} mm")
                else:
                    reasons.append("shape changed")
            else:
                n_data += 1
            if attr[k]:
                on, nn = str(old["names"][o]), str(new["names"][n])
                if on != nn:
                    reasons.append(f"renamed from '{on}'")
                if str(old["storeys"][o]) != str(new["storeys"][n]):
                    reasons.append(f"moved from storey '{old['storeys'][o]}'")
                if str(old["classes"][o]) != str(new["classes"][n]):
                    reasons.append(f"was {old['classes'][o]}")
                for key, label in EXTRA_ATTRIBUTES.items():
                    if key not in old or key not in new:
                        continue
                    ov, nv = str(old[key][o]), str(new[key][n])
                    if ov != nv:
                        reasons.append(f"{label} '{ov}' -> '{nv}'" if ov or nv else f"{label} changed")
            if props[k]:
                reasons.append("properties changed")
            items.append(item("changed", new, n, ", ".join(reasons)))
    report.update(
        added=len(added),
        removed=len(removed),
        changed=n_geo + n_data,
        changed_geometry=n_geo,
        changed_data=n_data,
        guid_churn=bool(old["guids"].size and (len(added) + len(removed)) > CHURN_SHARE * max(len(old_index), 1)),
        items=items,
    )
    # Storey summary for the headline, e.g. "Plan 10-12": the storeys with most changes.
    per_storey: dict[str, int] = {}
    for it in items:
        per_storey[it["s"]] = per_storey.get(it["s"], 0) + 1
    report["storeys"] = [s for s, _n in sorted(per_storey.items(), key=lambda kv: -kv[1])[:4] if s]
    return report


def summary_text(report: Optional[dict]) -> str:
    if not report:
        return "No change report yet."
    if report.get("first"):
        return "Change tracking started; the next reload lists what changed."
    a, r, c = report.get("added", 0), report.get("removed", 0), report.get("changed", 0)
    if not (a or r or c):
        return "No changes since the previous reload."
    text = f"{a} new, {r} removed, {c} changed"
    if storeys := report.get("storeys"):
        text += f" (mostly {', '.join(storeys[:3])})"
    return text


class ChangeReports:
    """Change reports read from disk once per link (and again after a reload), then kept in memory."""

    _reports: dict[str, Optional[dict]] = {}

    @classmethod
    def get(cls, link_filepath: str, ifc_path: Optional[Path] = None) -> Optional[dict]:
        if link_filepath not in cls._reports:
            report = None
            try:
                path = sidecar(ifc_path or _ifc_path(link_filepath), CHANGES_SUFFIX)
                if path.exists():
                    report = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                report = None
            cls._reports[link_filepath] = report
            ChangeOverlay.dirty = True
        return cls._reports[link_filepath]

    @classmethod
    def forget(cls, key: str = "") -> None:
        if key:
            # Keys are link.filepath (as stored), the argument may be the resolved path: drop both.
            for k in list(cls._reports):
                if k == key or _safe_resolve(k) == _safe_resolve(key):
                    del cls._reports[k]
        else:
            cls._reports.clear()
        ChangeOverlay.dirty = True


def _safe_resolve(p: str) -> str:
    try:
        return str(_ifc_path(p).resolve())
    except Exception:
        return p


def _ifc_path(link_filepath: str) -> Path:
    import bonsai.tool as tool

    return tool.Project.get_link_ifc_path(link_filepath)


# =====================================================================================================
# The checks
# =====================================================================================================


class Check:
    __slots__ = ("title", "status", "message", "detail")

    def __init__(self, title: str, status: str, message: str, detail: str = ""):
        self.title, self.status, self.message, self.detail = title, status, message, detail


class LinkResult:
    def __init__(self, name: str):
        self.name = name
        self.checks: list[Check] = []
        self.info = ""
        self.time = time.time()

    def add(self, title: str, status: str, message: str, detail: str = "") -> None:
        self.checks.append(Check(title, status, message, detail))

    @property
    def status(self) -> str:
        return max((c.status for c in self.checks), key=lambda s: _RANK[s], default=UNKNOWN)

    def counts(self) -> tuple[int, int]:
        return sum(c.status == ERROR for c in self.checks), sum(c.status == WARN for c in self.checks)


class Results:
    by_link: dict[str, LinkResult] = {}  # link.filepath -> result
    last_run = 0.0
    took = 0.0


def _read_json(path: Path) -> Optional[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _norm_storey(name: str) -> str:
    s = name.casefold().strip()
    s = re.sub(r"[_\-.]+", " ", s)
    s = re.sub(r"\d+", lambda m: str(int(m.group())), s)
    return re.sub(r"\s+", " ", s)


def _crs_key(name: str) -> tuple[str, str]:
    """('epsg', '3006') for names with an EPSG code, else ('name', name without case, spaces and separators)."""
    s = (name or "").casefold()
    if m := re.search(r"epsg\D{0,3}(\d{4,6})", s):
        return ("epsg", m.group(1))
    return ("name", re.sub(r"[\s_\-:.]+", "", s))


def _version_stem(stem: str) -> str:
    """File name without dates and revision marks, to find newer versions of the same file:
    'K-15_20261208' and 'K-15_2026-12-01 rev B' both become 'k-15'. Floor or part numbers are kept, so
    'V-57-1-10' and 'V-57-1-11' stay different files."""
    s = stem.casefold()
    s = re.sub(r"\d{4}-\d{2}-\d{2}", "", s)
    s = re.sub(r"(?<!\d)\d{6,8}(?!\d)", "", s)
    s = re.sub(r"[\s_\-]*\(\d+\)$", "", s)
    s = re.sub(r"[\s_\-]*(rev|ver|v|r)[\s_\-]?[0-9a-z]{1,3}$", "", s)
    s = re.sub(r"[\s_\-.]+$", "", s)
    s = re.sub(r"^[\s_\-.]+", "", s)
    return s


def _fmt_time(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


def _link_matrix(link) -> Optional[np.ndarray]:
    import bonsai.tool as tool

    try:
        if link.is_loaded and (obj := tool.Project.get_link_empty_handle(link)):
            return np.array(_instance_matrix(obj), dtype=float)
        return np.array(tool.Project.calculate_link_matrix(link), dtype=float)
    except Exception:
        return None


def _scale_of(m: np.ndarray) -> float:
    return float(np.cbrt(abs(np.linalg.det(m[:3, :3])))) or 1.0


def _apply(m: np.ndarray, pts: np.ndarray) -> np.ndarray:
    return pts @ m[:3, :3].T + m[:3, 3]


class _HostData:
    """What the checks need from the host model, gathered once per run."""

    def __init__(self):
        import ifcopenshell.util.geolocation
        import ifcopenshell.util.unit
        from mathutils import Vector

        import bonsai.tool as tool

        self.ifc = tool.Ifc.get()
        self.unit = ""
        self.crs = ""
        self.map_conversion = None
        self.true_north = 0.0
        self.storeys: list[tuple[str, float]] = []
        self.guids: dict[str, str] = {}
        self.box: Optional[np.ndarray] = None
        if not self.ifc:
            return
        try:
            unit = ifcopenshell.util.unit.get_project_unit(self.ifc, "LENGTHUNIT")
            self.unit = ifcopenshell.util.unit.get_full_unit_name(unit) if unit else ""
        except Exception:
            pass
        try:
            self.crs = (ifcopenshell.util.geolocation.get_crs(self.ifc) or {}).get("Name") or ""
            self.map_conversion = ifcopenshell.util.geolocation.get_helmert_transformation_parameters(self.ifc)
            self.true_north = float(ifcopenshell.util.geolocation.get_true_north(self.ifc))
        except Exception:
            pass
        for s in self.ifc.by_type("IfcBuildingStorey"):
            obj = tool.Ifc.get_object(s)
            if obj is not None:
                self.storeys.append((s.Name or f"Storey {s.id()}", float(obj.matrix_world.translation.z)))
        for p in self.ifc.by_type("IfcProduct"):
            if p.GlobalId:
                self.guids[p.GlobalId] = p.is_a()
        # Plan box of the host's elements: the corners of their Blender objects' bounding boxes (cheap, no
        # geometry read). Not the object origins: Revit places floors, roofs, proxies and in-place families at the
        # project origin with the geometry far from it (A-01: all 7 proxies at 0,0,0, geometry 80-230 m away),
        # which made every link look "beside your model". A sample of at most 2,000 elements is enough
        # (about 35 ms; 5,000 took 84 ms on the Linux laptop).
        objs = []
        for el in self.ifc.by_type("IfcElement"):
            if el.is_a("IfcFeatureElement"):
                continue
            obj = tool.Ifc.get_object(el)
            if obj is not None:
                objs.append(obj)
        pts = []
        for obj in objs[:: max(1, len(objs) // 2000)]:
            m = obj.matrix_world
            if obj.type == "MESH":
                pts.extend(tuple(m @ Vector(corner)) for corner in obj.bound_box)
            else:
                pts.append(tuple(m.translation))
        if pts:
            self.box = _robust_box(np.array(pts, dtype=float))


def _robust_box(points: np.ndarray) -> np.ndarray:
    """Box around 98% of the points, so one stray element far away doesn't make the box huge."""
    if len(points) < 20:
        return np.concatenate((points.min(axis=0), points.max(axis=0)))
    return np.concatenate((np.percentile(points, 1, axis=0), np.percentile(points, 99, axis=0)))


def _link_guids(ifc_path: Path, fp: Optional[dict]) -> dict[str, str]:
    """GlobalId -> class of the link's elements: from the fingerprint, or from the element database for
    caches made before Link Check existed."""
    if fp is not None:
        return {str(g): str(c) for g, c in zip(fp["guids"], fp["classes"])}
    db = Path(str(ifc_path) + ".cache.sqlite")
    if not db.exists():
        db = ifc_path.with_suffix(".ifc.cache.sqlite")
    if not db.exists():
        return {}
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        return {
            g: c
            for g, c in con.execute("SELECT global_id, ifc_class FROM elements")
            if g and not (c.endswith("Type") or c.endswith("Style") or c == "IfcProject")
        }
    except sqlite3.Error:
        return {}
    finally:
        con.close()


def run_checks(indices: Optional[list[int]] = None) -> dict[str, LinkResult]:
    """Check the links (all, or those at the given indices). Never raises; results in Results.by_link."""
    import bonsai.tool as tool

    t0 = time.perf_counter()
    props = tool.Project.get_project_props()
    links = list(props.links)
    try:
        host = _HostData()
    except Exception as e:
        _log(f"could not read the host model: {e!r}")
        host = None
    # Every link's IDs, for duplicates between links (also those not being checked now).
    link_data = {}
    for link in links:
        try:
            link_data[link.filepath] = _link_data(link)
        except Exception as e:
            _log(f"could not read the data of link {link.name}: {e!r}")
    for i, link in enumerate(links):
        if indices is not None and i not in indices:
            continue
        result = LinkResult(link.name)
        try:
            _check_link(result, link, link_data.get(link.filepath), host, link_data)
        except Exception as e:
            import traceback

            traceback.print_exc()
            result.add("Link Check", UNKNOWN, f"The check failed: {e}")
        Results.by_link[link.filepath] = result
    # Forget results of links that no longer exist.
    keep = {link.filepath for link in links}
    for key in list(Results.by_link):
        if key not in keep:
            del Results.by_link[key]
    for key in list(_LINK_DATA_CACHE):
        if key not in keep:
            del _LINK_DATA_CACHE[key]
    Results.last_run = time.time()
    Results.took = time.perf_counter() - t0
    _redraw()
    return Results.by_link


def _stat_key(path: Path) -> Optional[tuple]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


_LINK_DATA_CACHE: dict[str, tuple[tuple, _LinkData]] = {}


def _link_data(link) -> _LinkData:
    ifc_path = _ifc_path(link.filepath)
    return _read_ahead.get(str(ifc_path)) or _read_link_data(link.filepath, ifc_path)


def _read_link_data(name: str, ifc_path: Path) -> _LinkData:
    """_LinkData of a link, read again only when one of the files it reads changed (fork perf 2026-12-16). Every
    run_checks reads every link's data for the duplicate-ID check; after a background reload that re-read the
    fingerprints of all links (~120-170 ms on Samordning2) although only the reloaded link had changed."""
    key = (
        str(ifc_path),
        _stat_key(sidecar(ifc_path, META_SUFFIX)),
        _stat_key(ifc_path.with_suffix(".ifc.cache.json")),
        _stat_key(sidecar(ifc_path, FP_SUFFIX)),
        _stat_key(Path(str(ifc_path) + ".cache.sqlite")),
        _stat_key(ifc_path.with_suffix(".ifc.cache.sqlite")),
    )
    cached = _LINK_DATA_CACHE.get(name)
    if cached is not None and cached[0] == key:
        return cached[1]
    data = _LinkData(ifc_path)
    _LINK_DATA_CACHE[name] = (key, data)
    return data


class _LinkData:
    def __init__(self, ifc_path: Path):
        self.ifc_path = ifc_path
        self.real_path = ifc_path.resolve()  # once, with the reading: 35 ms each on an office network
        self.meta = _read_json(sidecar(self.ifc_path, META_SUFFIX))
        if self.meta and self.meta.get("version") != VERSION:
            self.meta = None
        self.cache_json = _read_json(self.ifc_path.with_suffix(".ifc.cache.json"))
        fp_path = sidecar(self.ifc_path, FP_SUFFIX)
        self.fp = read_fingerprint(fp_path) if fp_path.exists() else None
        self.guids = _link_guids(self.ifc_path, self.fp)


def _check_link(result: LinkResult, link, data: Optional[_LinkData], host: Optional[_HostData], all_data) -> None:
    ifc_path = data.ifc_path if data else _ifc_path(link.filepath)
    blend = ifc_path.with_suffix(".ifc.cache.blend")

    # 1. File up to date
    if not ifc_path.exists():
        result.add(
            "File",
            ERROR,
            f"The IFC file was not found: {ifc_path}",
            "Use Reload From... to point the link to its new place.",
        )
        return
    if not blend.exists():
        result.add("File", WARN, "The link has not been loaded yet. Load it to run all checks.")
    else:
        ifc_t, blend_t = ifc_path.stat().st_mtime, blend.stat().st_mtime
        if ifc_t > blend_t:
            result.add(
                "File",
                WARN,
                f"The IFC file was saved {_fmt_time(ifc_t)}, after this link was loaded ({_fmt_time(blend_t)}). Use Reload Latest.",
            )
        else:
            result.add("File", OK, f"The link shows the current IFC file (saved {_fmt_time(ifc_t)}).")

    # 2. Newer version in the folder
    _check_newer_version(result, ifc_path, all_data)

    meta = data.meta if data else None
    if meta:
        app = meta.get("application") or "unknown application"
        result.info = f"{meta.get('schema', '')}, made with {app}".strip(", ")
    if not meta:
        result.add(
            "More checks",
            UNKNOWN,
            "Reload this link once to check units, coordinates, north, position and storeys.",
            "Its cache was made before Link Check existed. Reload Link writes the data these checks need.",
        )

    host_ok = host is not None and host.ifc is not None
    # 3. Units
    if meta and host_ok:
        lu, hu = meta.get("length_unit") or "unknown", host.unit or "unknown"
        if lu.casefold() == hu.casefold():
            result.add("Units", OK, f"Same length unit as your model ({lu.lower()}).")
        else:
            result.add(
                "Units",
                OK,
                f"The link uses {lu.lower()}, your model {hu.lower()}. Bonsai converts this, nothing to do.",
            )

    # 4. Coordinates (map coordinates / georeferencing)
    if meta and host_ok:
        lcrs, hcrs = meta.get("crs") or "", host.crs or ""
        lmap, hmap = meta.get("map_conversion"), host.map_conversion
        same_crs = _crs_key(lcrs) == _crs_key(hcrs)
        if lcrs and hcrs and not same_crs and _crs_key(lcrs)[0] == _crs_key(hcrs)[0] == "epsg":
            result.add(
                "Coordinates",
                ERROR,
                f"The link uses coordinate system {lcrs}, your model {hcrs}. The link can be far off.",
                "Both models must use the same coordinate system (for example SWEREF 99 18 00) for links to line up. Ask the consultant to export with yours.",
            )
        elif lcrs and hcrs and not same_crs:
            # Names, not codes: programs write the same system differently ("EPSG:3006" / "SWEREF99 TM").
            result.add(
                "Coordinates",
                WARN,
                f"The link names its coordinate system {lcrs}, your model {hcrs}. Check that it is the same system; the position below shows whether the link lines up.",
                "Both models must use the same coordinate system (for example SWEREF 99 18 00) for links to line up. Different programs write the same system in different ways, so only a different EPSG code is certainly wrong.",
            )
        elif bool(lmap) != bool(hmap):
            who = "Only the link" if lmap else "Only your model"
            result.add(
                "Coordinates",
                WARN,
                f"{who} has map coordinates, so the two cannot be matched by coordinates. Check the position below.",
                "When only one model is georeferenced, Bonsai places the link by its local origin. That is right only if both models use the same local origin.",
            )
        elif lmap:
            result.add(
                "Coordinates",
                OK,
                f"Both models have map coordinates ({hcrs or lcrs or 'coordinate system not named'}); the link is placed by them.",
            )
        else:
            result.add(
                "Coordinates",
                OK,
                "Neither model has map coordinates; the link is placed by its own origin. Check the position below.",
            )

    # 5. North
    if meta and host_ok:
        diff = abs(((float(meta.get("true_north") or 0.0) - host.true_north) + 180.0) % 360.0 - 180.0)
        if diff <= NORTH_TOLERANCE:
            result.add("North", OK, "True north is the same as in your model.")
        else:
            result.add(
                "North",
                WARN,
                f"True north differs by {diff:.2f}° from your model.",
                "True north does not move the link, but sun studies, north arrows and exports to other programs use it. Ask the consultant which north is right.",
            )

    matrix = _link_matrix(link)
    # 6. Position and size
    fp = data.fp if data else None
    if fp is not None and matrix is not None and len(fp["guids"]):
        _check_position(result, fp, matrix, host if host_ok else None)
    elif meta and fp is None:
        result.add("Position", UNKNOWN, "Reload this link once to check its position.")

    # 7. Storeys
    if meta and host_ok and matrix is not None:
        _check_storeys(result, meta, matrix, host)

    # 8. Duplicate IDs
    if data is not None:
        _check_guids(result, link, data, host if host_ok else None, all_data)


def _newer_files(ifc_path: Path, linked: list[Path]) -> list[tuple[float, str]]:
    stem = _version_stem(ifc_path.stem)
    mine, others, newer = ifc_path.stat().st_mtime, None, []
    for entry in os.scandir(ifc_path.parent):
        if not entry.name.lower().endswith(".ifc") or not entry.is_file():
            continue
        p = Path(entry.path)
        if _version_stem(p.stem) != stem or entry.stat().st_mtime <= mine:
            continue
        if others is None:  # resolved only when there is something to compare: slow on a network drive
            others = {str(other.resolve()) for other in (*linked, ifc_path)}
        if str(p.resolve()) not in others:
            newer.append((entry.stat().st_mtime, p.name))
    return newer


def _check_newer_version(result: LinkResult, ifc_path: Path, all_data) -> None:
    try:
        if len(_version_stem(ifc_path.stem)) < 2:
            return
        newer = _newer_ahead.get(str(ifc_path))
        if newer is None:
            newer = _newer_files(ifc_path, [d.ifc_path for d in all_data.values() if d is not None])
        if newer:
            newer.sort(reverse=True)
            result.add(
                "Newer version",
                WARN,
                f"A newer file is in the same folder: {newer[0][1]} ({_fmt_time(newer[0][0])}).",
                "If it replaces the linked file, use Reload From... and choose it. Files that differ only by date or revision mark count as versions of the same file.",
            )
        else:
            result.add("Newer version", OK, "No newer version of this file in its folder.")
    except OSError as e:
        result.add("Newer version", UNKNOWN, f"The folder could not be read: {e}")


def _check_position(result: LinkResult, fp: dict, matrix: np.ndarray, host: Optional[_HostData]) -> None:
    bbox = fp["bbox"]
    ok = ~np.isnan(bbox).any(axis=1)
    if not ok.any():
        return
    centres = _apply(matrix, (bbox[ok, :3] + bbox[ok, 3:]) / 2)
    lbox = _robust_box(centres)
    lsize = float(np.linalg.norm(lbox[3:5] - lbox[0:2]))
    # Elements far from the rest of the link (one stray element makes the link hard to find).
    lo, hi = lbox[:3], lbox[3:]
    margin = max(lsize, 50.0) * 2
    far = int(((centres < lo - margin) | (centres > hi + margin)).any(axis=1).sum())
    # Wrong export unit: building elements are typically between a few centimetres and some tens of metres
    # across. A model saved in the wrong unit is 1000 times too small or too large (no host needed).
    sizes = np.linalg.norm(bbox[ok, 3:] - bbox[ok, :3], axis=1) * _scale_of(matrix)
    typical = float(np.median(sizes)) if len(sizes) else 0.0
    if 0.0 < typical < SIZE_TOO_SMALL or typical > SIZE_TOO_LARGE:
        shown = f"{typical * 1000:.1f} mm" if typical < 1 else f"{typical:,.0f} m"
        result.add(
            "Size",
            ERROR,
            f"A typical element of the link is {shown} across. The model was probably exported in the wrong unit.",
            "For example a model drawn in metres but saved as millimetres. Ask the consultant to check the export unit.",
        )
    if host is None or host.box is None:
        if far:
            result.add("Stray elements", WARN, f"{far} element(s) of the link lie far away from the rest of it.")
        return
    hbox = host.box
    # Share of the link's elements that lie within the host's extent in plan (2 m margin). A box overlap
    # would fail for a link whose elements stand in one line (a box without area).
    lo2, hi2 = hbox[0:2] - POSITION_MARGIN, hbox[3:5] + POSITION_MARGIN
    inside = ((centres[:, 0:2] >= lo2) & (centres[:, 0:2] <= hi2)).all(axis=1)
    share = float(inside.mean())
    gx = max(0.0, max(lbox[0] - hbox[3], hbox[0] - lbox[3]))
    gy = max(0.0, max(lbox[1] - hbox[4], hbox[1] - lbox[4]))
    gap = math.hypot(gx, gy)
    detail = (
        "Compared in plan: how many of the link's elements lie within the area of your model's elements. A consultant "
        "model of the same building should lie almost completely within it; a neighbouring building or a site model may not."
    )
    if gap > 1000:
        result.add("Position", ERROR, f"The link lies {gap / 1000:.1f} km away from your model.", detail)
    elif share == 0.0:
        where = f"; it lies {gap:.0f} m beside it" if gap >= 1 else ""
        result.add("Position", WARN, f"None of the link's elements lie within your model's area{where}.", detail)
    elif share < 0.8:
        result.add(
            "Position",
            WARN,
            f"Only {max(share * 100, 1):.0f}% of the link's elements lie within your model's area. Check for a shift.",
            detail,
        )
    else:
        result.add("Position", OK, f"{share * 100:.0f}% of the link's elements lie within your model's area.", detail)
    if far:
        result.add("Stray elements", WARN, f"{far} element(s) of the link lie far away from the rest of it.")


def _check_storeys(result: LinkResult, meta: dict, matrix: np.ndarray, host: _HostData) -> None:
    link_storeys = meta.get("storeys") or []
    if not link_storeys:
        result.add("Storeys", OK, "The link has no storeys.")
        return
    if not host.storeys:
        result.add("Storeys", UNKNOWN, "Your model has no storeys to compare with.")
        return
    host_by_name: dict[str, tuple[str, float]] = {}
    for name, z in host.storeys:
        host_by_name.setdefault(_norm_storey(name), (name, z))
    matched, unmatched, by_height = [], [], []
    for s in link_storeys:
        z = float(_apply(matrix, np.array([s.get("point") or [0, 0, s.get("elevation", 0.0)]], dtype=float))[0][2])
        hit = host_by_name.get(_norm_storey(s["name"]))
        if hit:
            matched.append((s["name"], z - hit[1]))
        else:
            near = [hn for hn, hz in host.storeys if abs(hz - z) <= STOREY_TOLERANCE]
            if near:
                by_height.append((s["name"], near[0]))
            else:
                unmatched.append((s["name"], z))
    lines = []
    status = OK
    if matched:
        offsets = np.array([d for _n, d in matched])
        off = [(n, d) for n, d in matched if abs(d) > STOREY_TOLERANCE]
        median = float(np.median(offsets))
        if (
            off
            and len(matched) >= 2
            and abs(median) > STOREY_TOLERANCE
            and np.all(np.abs(offsets - median) <= STOREY_TOLERANCE)
        ):
            status = ERROR if abs(median) > STOREY_PROBLEM else WARN
            word = "higher" if median > 0 else "lower"
            msg = f"All {len(matched)} storeys of the link sit {abs(median) * 1000:.0f} mm {word} than yours: the whole link is shifted in height."
        elif off:
            status = ERROR if max(abs(d) for _n, d in off) > STOREY_PROBLEM else WARN
            parts = [f"{n} {d * 1000:+.0f} mm" for n, d in off[:4]]
            more = f" and {len(off) - 4} more" if len(off) > 4 else ""
            msg = f"{len(off)} of {len(matched)} storeys differ in height: " + ", ".join(parts) + more + "."
        else:
            msg = f"{len(matched)} storey(s) match yours by name and height."
        lines.append(msg)
    if by_height:
        lines.append(
            "Matched by height only: "
            + ", ".join(f"'{a}' = your '{b}'" for a, b in by_height[:4])
            + ("..." if len(by_height) > 4 else "")
            + "."
        )
    if unmatched:
        names = ", ".join(n for n, _z in unmatched[:5]) + ("..." if len(unmatched) > 5 else "")
        if matched or by_height:
            # Extra levels in a consultant model (roof plan, foundation, Tekla's one "Undefined" level) are normal;
            # only heights that disagree are a coordination problem, and those are reported above.
            lines.append(f"{len(unmatched)} other storey(s) of the link are not in your model: {names}.")
        else:
            status = max(status, WARN, key=lambda s: _RANK[s])
            lines.append(f"None of the link's storeys match yours by name or height: {names}. Check the link's height.")
    result.add(
        "Storeys",
        status,
        " ".join(lines),
        "Storeys are matched by name (case, spaces and leading zeros ignored), then by height. Structural models "
        "sometimes put storeys at the top of the structural slab: a constant difference can be intended. "
        f"Heights within {STOREY_TOLERANCE * 1000:.0f} mm count as equal.",
    )


def _check_guids(result: LinkResult, link, data: _LinkData, host: Optional[_HostData], all_data) -> None:
    guids = data.guids
    if not guids:
        return
    detail = (
        "Every element in a project must have its own ID (GlobalId). With duplicates, BCF issues, clash results and "
        "Dalux can point to the wrong element. It usually means the model was made from a copy of another model. "
        "Ask the consultant to export with new IDs."
    )
    problems = []
    if host is not None:
        shared = [
            g
            for g, c in guids.items()
            if g in host.guids and c not in SPATIAL_CLASSES and host.guids[g] not in SPATIAL_CLASSES
        ]
        spatial = [
            g
            for g, c in guids.items()
            if g in host.guids and (c in SPATIAL_CLASSES or host.guids[g] in SPATIAL_CLASSES)
        ]
        if shared:
            problems.append(f"{len(shared)} element(s) have the same ID as elements in your model")
        if spatial and not shared:
            result.add(
                "Shared building IDs",
                OK,
                f"{len(spatial)} site, building, storey or space ID(s) are the same as in your model. That is usual when a model is made from yours and does no harm.",
            )
    for key, other in all_data.items():
        if other is None or key == link.filepath or other.real_path == data.real_path:
            continue
        n = sum(
            1
            for g, c in guids.items()
            if c not in SPATIAL_CLASSES and g in other.guids and other.guids[g] not in SPATIAL_CLASSES
        )
        if n:
            problems.append(f"{n} with elements in link {other.ifc_path.name}")
    internal = int((data.meta or {}).get("internal_duplicate_ids") or 0)
    if internal:
        problems.append(f"{internal} ID(s) are each used by more than one element inside the link itself")
    if problems:
        result.add("Duplicate IDs", ERROR, "; ".join(problems) + ".", detail)
    else:
        result.add("Duplicate IDs", OK, "No element shares its ID with your model or another link.", detail)


# =====================================================================================================
# Hooks: after a link's cache was rebuilt, and after a file was opened
# =====================================================================================================


def after_link_rebuilt(link_filepath: str, ifc_path: str | os.PathLike, link_name: str = "") -> None:
    """Called when a link's new cache .blend is in place (LoadLink, link_jobs). Writes the change report
    and checks that link again. Never raises."""
    commit_reload(ifc_path, link_name)
    ChangeReports.forget(link_filepath)
    try:
        import bonsai.tool as tool

        props = tool.Project.get_project_props()
        index = next((i for i, link in enumerate(props.links) if link.filepath == link_filepath), None)
        if index is not None:
            run_checks([index])
    except Exception as e:
        _log(f"check after reload skipped: {e!r}")


@bpy.app.handlers.persistent
def check_links_on_load(*args) -> None:
    Results.by_link.clear()
    _LINK_DATA_CACHE.clear()
    ChangeReports.forget()
    ChangeOverlay.highlight = None
    if bpy.app.background:
        return
    try:
        import bonsai.tool as tool

        if not tool.Project.get_project_props().links:
            return
    except Exception:
        return
    global _reader, _read_ahead, _newer_ahead
    _reader, _read_ahead, _newer_ahead = None, {}, {}  # one that still reads for the file before keeps its own
    # After the file has settled (links loaded, IFC open), not inside the load handler.
    if not bpy.app.timers.is_registered(_run_checks_timer):
        bpy.app.timers.register(_run_checks_timer, first_interval=2.0)


_read_ahead: dict[str, _LinkData] = {}  # only while the check after opening a file runs
_newer_ahead: dict[str, list] = {}
_reader: Optional[threading.Thread] = None


def _read_all(links: list[tuple[str, Path]], data: dict, newer: dict) -> None:
    """In a thread: only files, nothing of Blender's. On an office network this can take many seconds."""
    for name, path in links:
        try:
            data[str(path)] = _read_link_data(name, path)
        except Exception:  # the check itself reads it again, and says what is wrong
            pass
        try:
            newer[str(path)] = _newer_files(path, [p for _, p in links])
        except Exception:
            pass


def _run_checks_timer() -> Optional[float]:
    global _reader
    try:
        if _reader is None:
            import bonsai.tool as tool

            links = [(link.filepath, _ifc_path(link.filepath)) for link in tool.Project.get_project_props().links]
            _reader = threading.Thread(target=_read_all, args=(links, _read_ahead, _newer_ahead), daemon=True)
            _reader.start()
            return 0.5
        if _reader.is_alive():
            return 0.5
        _reader = None
        try:
            run_checks()
        finally:
            _read_ahead.clear()
            _newer_ahead.clear()
        bad = [r for r in Results.by_link.values() if r.status == ERROR]
        if bad:
            _log(
                f"{len(bad)} link(s) have problems; see Project Setup > Links > Link Check: "
                + ", ".join(r.name for r in bad)
            )
    except Exception as e:
        _log(f"check on open skipped: {e!r}")
    return None


# =====================================================================================================
# Viewport: boxes for the change report
# =====================================================================================================


class ChangeOverlay:
    handle = None
    dirty = True
    highlight: Optional[tuple[str, int]] = None  # (link filepath, item index)
    _batches: list = []  # (link filepath, colour, batch)
    _shader = None
    COLOURS = {
        "added": (0.2, 0.85, 0.3, 1.0),
        "changed": (1.0, 0.6, 0.1, 1.0),
        "removed": (0.95, 0.2, 0.2, 1.0),
    }

    @classmethod
    def install(cls) -> None:
        if cls.handle is None:
            cls.handle = bpy.types.SpaceView3D.draw_handler_add(cls.draw, (), "WINDOW", "POST_VIEW")
        cls.dirty = True

    @classmethod
    def uninstall(cls) -> None:
        if cls.handle is not None:
            try:
                bpy.types.SpaceView3D.draw_handler_remove(cls.handle, "WINDOW")
            except ValueError:
                pass
        cls.handle = None
        cls._batches = []

    @classmethod
    def _build(cls) -> None:
        import gpu
        from gpu_extras.batch import batch_for_shader

        import bonsai.tool as tool

        cls._batches = []
        cls.dirty = False
        if cls._shader is None:
            cls._shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        props = tool.Project.get_project_props()
        for link in props.links:
            report = ChangeReports.get(link.filepath)
            if not report or not report.get("items"):
                continue
            for kind, colour in cls.COLOURS.items():
                boxes = [it["b"] for it in report["items"] if it["k"] == kind and None not in it["b"]][:MAX_BOXES]
                if not boxes:
                    continue
                coords = _box_lines(np.array(boxes, dtype=np.float32))
                batch = batch_for_shader(cls._shader, "LINES", {"pos": coords})
                cls._batches.append((link.filepath, colour, batch))

    @classmethod
    def draw(cls) -> None:
        try:
            import gpu

            import bonsai.tool as tool

            wm = bpy.context.window_manager
            if not wm.BIMLinkCheckProperties.show_changes:
                return
            if cls.dirty:
                cls._build()
            if not cls._batches and cls.highlight is None:
                return
            props = tool.Project.get_project_props()
            links = {link.filepath: link for link in props.links}
            gpu.state.depth_test_set("NONE")
            gpu.state.blend_set("ALPHA")
            gpu.state.line_width_set(1.0)
            matrices: dict[str, Any] = {}
            for filepath, colour, batch in cls._batches:
                link = links.get(filepath)
                if link is None or not link.is_loaded:
                    continue
                if filepath not in matrices:
                    matrices[filepath] = _handle_matrix(link)
                m = matrices[filepath]
                if m is None:
                    continue
                with gpu.matrix.push_pop():
                    gpu.matrix.multiply_matrix(m)
                    cls._shader.uniform_float("color", colour)
                    batch.draw(cls._shader)
            if cls.highlight:
                cls._draw_highlight(links)
            gpu.state.line_width_set(1.0)
            gpu.state.blend_set("NONE")
        except Exception:
            pass

    @classmethod
    def _draw_highlight(cls, links) -> None:
        import gpu
        from gpu_extras.batch import batch_for_shader

        filepath, index = cls.highlight
        link = links.get(filepath)
        report = ChangeReports.get(filepath) if link else None
        if not report or index >= len(report.get("items", [])) or link is None:
            return
        box = report["items"][index]["b"]
        m = _handle_matrix(link) if link.is_loaded else None
        if None in box or m is None:
            return
        coords = _box_lines(np.array([box], dtype=np.float32))
        batch = batch_for_shader(cls._shader, "LINES", {"pos": coords})
        gpu.state.line_width_set(3.0)
        with gpu.matrix.push_pop():
            gpu.matrix.multiply_matrix(m)
            cls._shader.uniform_float("color", (1.0, 1.0, 1.0, 1.0))
            batch.draw(cls._shader)


def _handle_matrix(link):
    import bonsai.tool as tool

    try:
        obj = tool.Project.get_link_empty_handle(link)
        return _instance_matrix(obj) if obj else None
    except Exception:
        return None


def _instance_matrix(handle):
    """Where the link handle draws its cache objects: its matrix less the collection's instance offset (as
    link_visibility and nav_proxy do)."""
    from mathutils import Matrix, Vector

    col = handle.instance_collection
    offset = Vector(col.instance_offset) if col is not None else Vector((0.0, 0.0, 0.0))
    return handle.matrix_world @ Matrix.Translation(-offset)


_BOX_EDGES = np.array(
    [(0, 1), (1, 3), (3, 2), (2, 0), (4, 5), (5, 7), (7, 6), (6, 4), (0, 4), (1, 5), (2, 6), (3, 7)], dtype=np.int64
)


def _box_lines(boxes: np.ndarray) -> np.ndarray:
    """(N, 6) boxes (min xyz, max xyz) -> (N * 24, 3) line vertices."""
    mn, mx = boxes[:, :3], boxes[:, 3:]
    corners = np.empty((len(boxes), 8, 3), np.float32)
    for c in range(8):
        corners[:, c, 0] = np.where(c & 1, mx[:, 0], mn[:, 0])
        corners[:, c, 1] = np.where(c & 2, mx[:, 1], mn[:, 1])
        corners[:, c, 2] = np.where(c & 4, mx[:, 2], mn[:, 2])
    return corners[:, _BOX_EDGES.ravel(), :].reshape(-1, 3)


def _redraw() -> None:
    try:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type in {"PROPERTIES", "VIEW_3D"}:
                    area.tag_redraw()
    except Exception:
        pass


# =====================================================================================================
# UI
# =====================================================================================================

_ICONS = {OK: "CHECKMARK", WARN: "ERROR", ERROR: "CANCEL", UNKNOWN: "QUESTION"}
_KIND_ICONS = {"added": "ADD", "changed": "MODIFIER", "removed": "REMOVE"}
PAGE_SIZE = 12


def _update_show_changes(self, context) -> None:
    if self.show_changes:
        ChangeOverlay.install()
    else:
        ChangeOverlay.uninstall()
    _redraw()


def _update_filter(self, context) -> None:
    self.page = 0


class BIMLinkCheckProperties(bpy.types.PropertyGroup):
    show_changes: bpy.props.BoolProperty(
        name="Show Changes",
        description="Draw boxes in the viewport around what changed in the last reload of each loaded link: green new, orange changed, red removed",
        default=False,
        update=_update_show_changes,
    )
    change_filter: bpy.props.EnumProperty(
        name="Show",
        items=[
            ("ALL", "All", "Every change"),
            ("added", "New", "Elements that are new in this reload"),
            ("changed", "Changed", "Elements whose shape, position, name, storey or properties changed"),
            ("removed", "Removed", "Elements that are no longer in the link"),
        ],
        default="ALL",
        update=_update_filter,
    )
    page: bpy.props.IntProperty(name="Page", default=0, min=0)


def _wrap(layout, text: str, width_px: float, icon: str = "NONE", alert: bool = False) -> None:
    import textwrap

    chars = max(20, int(width_px / 7.0))
    col = layout.column(align=True)
    col.alert = alert
    for i, line in enumerate(textwrap.wrap(text, chars) or [""]):
        col.label(text=line, icon=icon if i == 0 else "BLANK1")


_visible_cache: list = [None, "", []]  # report, filter, items


def _visible_items(report: dict, kind: str) -> list[tuple[int, dict]]:
    """The report's items shown under the filter; kept for the last report so a redraw doesn't walk a long list."""
    if _visible_cache[0] is not report or _visible_cache[1] != kind:
        items = [(i, it) for i, it in enumerate(report.get("items", [])) if kind == "ALL" or it["k"] == kind]
        _visible_cache[:] = [report, kind, items]
    return _visible_cache[2]


class BIM_PT_link_check(bpy.types.Panel):
    bl_label = "Link Check"
    bl_idname = "BIM_PT_link_check"
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_links"

    @classmethod
    def poll(cls, context):
        import bonsai.tool as tool

        return bool(tool.Project.get_project_props().links)

    def draw(self, context):
        import bonsai.tool as tool

        layout = self.layout
        props = tool.Project.get_project_props()
        lprops = context.window_manager.BIMLinkCheckProperties
        width = context.region.width if context.region else 400

        row = layout.row(align=True)
        row.operator("bim.check_links", icon="CHECKMARK")
        row.prop(lprops, "show_changes", icon="HIDE_OFF" if lprops.show_changes else "HIDE_ON", toggle=True)
        if not Results.by_link:
            _wrap(layout, "Press Check Links to compare each link with your model.", width, icon="INFO")
        else:
            box = layout.box()
            for i, link in enumerate(props.links):
                result = Results.by_link.get(link.filepath)
                row = box.row(align=True)
                status = result.status if result else UNKNOWN
                row.alert = status == ERROR
                name = link.name.replace("\\", "/").rsplit("/", 1)[-1]
                if result:
                    errors, warnings = result.counts()
                    text = (
                        "OK"
                        if status == OK
                        else ", ".join(
                            t
                            for t in (
                                f"{errors} problem(s)" if errors else "",
                                f"{warnings} to check" if warnings else "",
                            )
                            if t
                        )
                        or "not fully checked"
                    )
                else:
                    text = "not checked"
                op = row.operator(
                    "bim.link_check_set_active",
                    text=f"{name}: {text}",
                    icon=_ICONS[status],
                    emboss=i == props.active_link_index,
                )
                op.link_index = i

        link = props.active_link
        if not link:
            return
        result = Results.by_link.get(link.filepath)
        name = link.name.replace("\\", "/").rsplit("/", 1)[-1]
        if result:
            box = layout.box()
            box.label(text=f"Checks for {name}", icon="VIEWZOOM")
            if result.info:
                box.label(text=result.info)
            for check in result.checks:
                row = box.row(align=True)
                col = row.column()
                _wrap(
                    col,
                    f"{check.title}: {check.message}",
                    width - 60,
                    icon=_ICONS[check.status],
                    alert=check.status == ERROR,
                )
                if check.detail:
                    op = row.operator("bim.show_description", text="", icon="QUESTION", emboss=False)
                    op.attr_name = check.title
                    op.description = check.message + "\n" + check.detail

        # Change report of the active link.
        report = ChangeReports.get(link.filepath)
        box = layout.box()
        box.label(text=f"Changes in the last reload of {name}", icon="FILE_REFRESH")
        if not report:
            _wrap(box, "No change report yet. It is made when the link is reloaded.", width - 20)
            return
        when = _fmt_time(report.get("time", 0))
        _wrap(box, f"{when}: {summary_text(report)}", width - 20)
        if report.get("changed"):
            box.label(
                text=f"Changed: {report.get('changed_geometry', 0)} in shape or position, {report.get('changed_data', 0)} in data only"
            )
        if report.get("guid_churn"):
            _wrap(
                box,
                "Most elements have new IDs. The consultant probably exported with new IDs, so many 'new' and 'removed' elements may be the same elements.",
                width - 20,
                icon="ERROR",
                alert=True,
            )
        if report.get("positions_compared") is False:
            _wrap(
                box,
                "Positions were not compared: your model's false origin changed since the previous reload.",
                width - 20,
                icon="INFO",
            )
        if not report.get("items"):
            return
        box.row().prop(lprops, "change_filter", expand=True)
        items = _visible_items(report, lprops.change_filter)
        pages = max(1, math.ceil(len(items) / PAGE_SIZE))
        page = min(lprops.page, pages - 1)
        col = box.column(align=True)
        for index, it in items[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]:
            row = col.row(align=True)
            label = f"{it['c'].removeprefix('Ifc')} {it['n'] or '(no name)'}"
            if it["s"]:
                label += f" | {it['s']}"
            if it["r"]:
                label += f" | {it['r']}"
            selected = ChangeOverlay.highlight == (link.filepath, index)
            op = row.operator("bim.link_change_zoom", text=label, icon=_KIND_ICONS.get(it["k"], "DOT"), emboss=selected)
            op.link_index = props.active_link_index
            op.item_index = index
        if pages > 1:
            row = box.row(align=True)
            op = row.operator("bim.link_change_page", text="", icon="TRIA_LEFT")
            op.delta = -1
            row.label(text=f"Page {page + 1} of {pages} ({len(items)} elements)")
            op = row.operator("bim.link_change_page", text="", icon="TRIA_RIGHT")
            op.delta = 1


class BIM_OT_check_links(bpy.types.Operator):
    bl_idname = "bim.check_links"
    bl_label = "Check Links"
    bl_description = (
        "Compare every link with your model: is the file up to date, units, coordinates, north, position, "
        "storey heights and duplicate IDs. Reads only the links' cache files, so it is quick"
    )

    @classmethod
    def poll(cls, context):
        import bonsai.tool as tool

        return bool(tool.Project.get_project_props().links)

    def execute(self, context):
        ChangeReports.forget()
        results = run_checks()
        errors = sum(1 for r in results.values() if r.status == ERROR)
        warnings = sum(1 for r in results.values() if r.status == WARN)
        if errors or warnings:
            self.report({"WARNING"}, f"Checked {len(results)} link(s): {errors} with problems, {warnings} to check")
        else:
            self.report({"INFO"}, f"Checked {len(results)} link(s): all OK")
        return {"FINISHED"}


class BIM_OT_link_check_set_active(bpy.types.Operator):
    bl_idname = "bim.link_check_set_active"
    bl_label = "Show Link Checks"
    bl_description = "Show the checks and the change report of this link"
    bl_options = {"INTERNAL"}
    link_index: bpy.props.IntProperty()

    def execute(self, context):
        import bonsai.tool as tool

        props = tool.Project.get_project_props()
        if 0 <= self.link_index < len(props.links):
            props.active_link_index = self.link_index
            context.window_manager.BIMLinkCheckProperties.page = 0
        return {"FINISHED"}


class BIM_OT_link_change_page(bpy.types.Operator):
    bl_idname = "bim.link_change_page"
    bl_label = "Change Page"
    bl_description = "Show the previous or next page of changes"
    bl_options = {"INTERNAL"}
    delta: bpy.props.IntProperty()

    def execute(self, context):
        lprops = context.window_manager.BIMLinkCheckProperties
        lprops.page = max(0, lprops.page + self.delta)
        return {"FINISHED"}


class BIM_OT_link_change_zoom(bpy.types.Operator):
    bl_idname = "bim.link_change_zoom"
    bl_label = "Zoom to Change"
    bl_description = (
        "Mark this element with a white box and zoom the 3D view to it. Removed elements show where they were. "
        "Linked elements can't be selected one by one, so they are marked instead"
    )
    bl_options = {"INTERNAL"}
    link_index: bpy.props.IntProperty()
    item_index: bpy.props.IntProperty()

    def execute(self, context):
        import bonsai.tool as tool

        props = tool.Project.get_project_props()
        if not 0 <= self.link_index < len(props.links):
            return {"CANCELLED"}
        link = props.links[self.link_index]
        report = ChangeReports.get(link.filepath)
        if not report or not 0 <= self.item_index < len(report.get("items", [])):
            return {"CANCELLED"}
        item = report["items"][self.item_index]
        ChangeOverlay.highlight = (link.filepath, self.item_index)
        lprops = context.window_manager.BIMLinkCheckProperties
        if not lprops.show_changes:
            lprops.show_changes = True
        if not link.is_loaded:
            self.report({"WARNING"}, "Load the link to see the element in the viewport")
            return {"FINISHED"}
        if None in item["b"]:
            self.report({"WARNING"}, "This element has no geometry to zoom to")
            return {"FINISHED"}
        m = _handle_matrix(link)
        if m is None:
            return {"FINISHED"}
        corners = _box_lines(np.array([item["b"]], dtype=np.float32))
        pts = _apply(np.array(m, dtype=float), corners.astype(float))
        centre = (pts.min(axis=0) + pts.max(axis=0)) / 2
        size = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0)))
        from mathutils import Vector

        try:
            area = tool.Blender.get_view3d_area()
        except Exception:
            area = None
        if area:
            space = next(s for s in area.spaces if s.type == "VIEW_3D")
            r3d = space.region_3d
            r3d.view_location = Vector(centre)
            r3d.view_distance = max(size * 1.5, 2.0)
            area.tag_redraw()
        return {"FINISHED"}


classes = (
    BIMLinkCheckProperties,
    BIM_PT_link_check,
    BIM_OT_check_links,
    BIM_OT_link_check_set_active,
    BIM_OT_link_change_page,
    BIM_OT_link_change_zoom,
)


def register() -> None:
    bpy.types.WindowManager.BIMLinkCheckProperties = bpy.props.PointerProperty(type=BIMLinkCheckProperties)
    if check_links_on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(check_links_on_load)


def unregister() -> None:
    ChangeOverlay.uninstall()
    if check_links_on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(check_links_on_load)
    try:
        del bpy.types.WindowManager.BIMLinkCheckProperties
    except AttributeError:
        pass
