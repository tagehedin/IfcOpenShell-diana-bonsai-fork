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

"""Fast, undoable element visibility inside linked IFC models.

Shared by the linked-element tools (Hide Queried Element, Hide All Except,
Unhide All, Hide IFC Class, Select by GlobalId) and BCF Project 2 viewpoints,
so they all agree on what's hidden. Built on the same data layout as
``tool.Project.Link`` (chunk meshes with ``obj["guids"]``/``obj["guid_ids"]``,
the ``BBIM_HIDE_LINKED_GEOMETRY`` Mask modifier, ``obj["hidden_indices"]``),
whose upstream functions are left untouched.

Measured costs (9 links / ~6,400 chunks / 52k elements, all links visible):
- any hide_viewport change or adding a modifier inside a linked model triggers a
  depsgraph relations rebuild: ~500 ms however many chunks change;
- changing only the vertex weights of an existing Mask modifier re-evaluates that
  one chunk: ~100 ms;
- hiding a whole link handle: ~36 ms.
So visibility is kept as a desired *state* (``Spec``) and applied as a diff:
chunks already right are never written, a chunk's Mask modifier is kept once it
exists (unhiding clears its weights instead of removing it), whole-element
chunks use hide_viewport, and "show only these" hides whole link handles and
instances a small isolation collection with just the relevant chunks.

Undo: writes to linked data aren't tracked by Blender's undo. Each change stores
its Spec under a token in ``BIMProjectProperties.link_visibility_token`` (ordinary
undo-tracked data); undo_post/redo_post re-apply the library side of whichever
Spec the token lands on - the same bridge IfcStore uses for IFC edits. Local data
(handle hide flags, isolation collections) is restored by Blender's undo itself.

Link reloads replace every chunk object; a cheap depsgraph check notices the
changed instance collections and re-applies the current Spec.

Save / reopen: the current Spec (plus culling) is written to a hidden Text on save and
re-applied on open, and the queried element's highlight is rebuilt - see the end of the file.
"""

from __future__ import annotations

import sqlite3
import time
import uuid
from collections.abc import Iterable
from typing import TYPE_CHECKING, Optional, TypedDict

import bpy
import numpy as np
from bpy.app.handlers import persistent

import bonsai.tool as tool
from bonsai.bim.module.project import link_storeys

if TYPE_CHECKING:
    from bonsai.bim.module.project.prop import Link

MASK_NAME = "BBIM_HIDE_LINKED_GEOMETRY"  # tool.Project.Link's name - its query/select helpers keep working
TAG = "bbim_link_isolation"
LINK_KEY = "bbim_link_filepath"
_OLD_TAGS = ("bcf2_link_isolation",)  # leftovers from the first BCF2-only version


class Spec(TypedDict):
    hidden: frozenset[str]
    """GlobalIds hidden while everything else stays visible."""
    only: Optional[frozenset[str]]
    """If set: show only these GlobalIds (plus nothing else) in the links in only_scope."""
    only_scope: Optional[frozenset[str]]
    """Link filepaths isolated to `only`; None means every loaded link."""


EMPTY: Spec = {"hidden": frozenset(), "only": None, "only_scope": None}

# link filepath -> {"ptr", "chunks", "lookup": {guid: (chunk, index)}, "db"}
_cache: dict[str, dict] = {}
_specs: dict[str, Spec] = {}
_labels: dict[str, str] = {}  # token -> label of the change ("BCF viewpoint", "Hide IFC Class IfcWall", ...)
_current: Spec = EMPTY
_applied_token: str = ""
_verified = False

# fork: Work Area (work_area.py). Plan rectangle (xmin, ymin, xmax, ymax) in world coordinates: linked
# chunks lying completely outside it are hidden whole (hide_viewport, which also frees their GPU data).
# Kept apart from the Spec on purpose: Unhide All, undo steps and BCF viewpoints don't change it, and BCF
# capture treats what it hides as visible (area_hides), so a viewpoint never carries the Work Area.
_area: Optional[tuple[float, float, float, float]] = None
_area_hidden: set[int] = set()  # as_pointer() of chunks hidden only because of the Work Area


def _chunk_bounds(entry: dict, handle: bpy.types.Object) -> dict:
    """{chunk: (xmin, ymin, xmax, ymax)} in world space, cached per link placement. Chunks with
    non-finite bounds (NaN vertices in the IFC) are left out, so the Work Area never hides them."""
    col = handle.instance_collection
    key = (tuple(v for row in handle.matrix_world for v in row), tuple(col.instance_offset))
    cached = entry.get("bounds")
    if cached and cached[0] == key:
        return cached[1]
    from mathutils import Matrix

    instance = np.array(handle.matrix_world @ Matrix.Translation(-col.instance_offset), dtype=np.float64)
    bounds = {}
    for chunk in entry["chunks"]:
        corners = np.array(chunk.bound_box, dtype=np.float64)
        m = instance @ np.array(chunk.matrix_world, dtype=np.float64)
        world = corners @ m[:3, :3].T + m[:3, 3]
        lo, hi = world.min(axis=0), world.max(axis=0)
        if np.isfinite(lo).all() and np.isfinite(hi).all():
            bounds[chunk] = (lo[0], lo[1], hi[0], hi[1])
    entry["bounds"] = (key, bounds)
    return bounds


def _outside_area(entry: dict, handle: bpy.types.Object, area) -> list[bpy.types.Object]:
    xmin, ymin, xmax, ymax = area
    return [
        chunk
        for chunk, (x0, y0, x1, y1) in _chunk_bounds(entry, handle).items()
        if x1 < xmin or x0 > xmax or y1 < ymin or y0 > ymax
    ]


# --- lookup ------------------------------------------------------------------------------------


def _loaded_links() -> list[tuple[Link, bpy.types.Object]]:
    result = []
    for link in tool.Project.get_project_props().links:
        if not link.is_loaded:
            continue
        handle = tool.Project.get_link_empty_handle(link)
        if handle and handle.instance_collection:
            result.append((link, handle))
    return result


def _entry(link: Link, handle: bpy.types.Object) -> dict:
    col = handle.instance_collection
    entry = _cache.get(link.filepath)
    if entry and entry["ptr"] == col.as_pointer():
        try:
            if entry["chunks"]:
                entry["chunks"][0].name
            return entry
        except ReferenceError:
            pass
    chunks, plan_3d = _model_chunks(col)
    lookup = {}
    for obj in chunks:
        for i, guid in enumerate(obj["guids"]):
            lookup[guid] = (obj, i)
    entry = {
        "ptr": col.as_pointer(),
        "chunks": chunks,
        "lookup": lookup,
        "plan_3d": plan_3d,
        "db": next((o["db"] for o in chunks if "db" in o), None),
        "ifc_filepath": next((o["ifc_filepath"] for o in chunks if "ifc_filepath" in o), None),
    }
    _cache[link.filepath] = entry
    return entry


def _model_chunks(col: bpy.types.Collection) -> tuple[list[bpy.types.Object], dict[bpy.types.Object, str]]:
    """The link's 3D chunk objects -> (chunks, {chunk: storey name} for chunks in a "(3D for 2D)"
    collection). Chunks in a "<storey> (2D)" collection are plan symbols, hidden except while a plan
    drawing is active (tool.Project.activate_links_2d): they are left out, so the lookup points to the
    element's 3D body and visibility changes never show plan linework in the model view."""
    chunks: list[bpy.types.Object] = []
    plan_3d: dict[bpy.types.Object, str] = {}
    seen: set[bpy.types.Object] = set()

    def walk(c: bpy.types.Collection, storey: Optional[str]) -> None:
        if c.name.endswith(" (2D)"):
            return
        sub_3d = c.name.endswith(" (3D for 2D)")
        for obj in c.objects:
            if obj in seen or "guids" not in obj:
                continue
            seen.add(obj)
            chunks.append(obj)
            if sub_3d and storey:
                plan_3d[obj] = storey
        for child in c.children:
            walk(child, c.name)

    walk(col, None)
    return chunks, plan_3d


def find_chunk(link: Link, guid: str) -> Optional[bpy.types.Object]:
    """Chunk object holding `guid` in a loaded link (searches the nested storey collections,
    unlike tool.Project.Link.get_obj_by_guid)."""
    handle = tool.Project.get_link_empty_handle(link)
    if not link.is_loaded or not handle or not handle.instance_collection:
        return None
    hit = _entry(link, handle)["lookup"].get(guid)
    return hit[0] if hit else None


def with_geometry(link: Link, guids: Iterable[str]) -> set[str]:
    """The subset of guids that have chunk geometry in this link."""
    handle = tool.Project.get_link_empty_handle(link)
    if not link.is_loaded or not handle or not handle.instance_collection:
        return set()
    lookup = _entry(link, handle)["lookup"]
    return {g for g in guids if g in lookup}


def class_guids(link: Link, ifc_class: str) -> set[str]:
    handle = tool.Project.get_link_empty_handle(link)
    if not handle or not (db := _entry(link, handle)["db"]):
        return set()
    con = sqlite3.connect(db)
    try:
        return {row[0] for row in con.execute("SELECT global_id FROM elements WHERE ifc_class = ?", (ifc_class,))}
    finally:
        con.close()


def _element_verts(obj: bpy.types.Object, indices: Iterable[int]) -> list[int]:
    """Vertex indices of the given guid indices in a chunk - numpy, no per-polygon Python loop."""
    mesh = obj.data
    n_faces = len(mesh.polygons)
    ends = np.asarray(obj["guid_ids"], dtype=np.int64)
    starts = np.concatenate(([0], ends[:-1]))
    face_mask = np.zeros(n_faces, dtype=bool)
    for i in indices:
        face_mask[starts[i] : ends[i]] = True
    selected = np.nonzero(face_mask)[0]
    if not len(selected):
        return []
    n_loops = len(mesh.loops)
    if n_loops == 3 * n_faces and ".corner_vert" in mesh.attributes:
        # Triangulated (all link chunks): the attribute API is ~10x faster than polygons/loops.foreach_get,
        # which cost ~25 ms per 60k-vertex chunk (lean_links.py).
        corner_vert = np.empty(n_loops, dtype=np.int32)
        mesh.attributes[".corner_vert"].data.foreach_get("value", corner_vert)
        return np.unique(corner_vert.reshape(-1, 3)[selected]).tolist()
    loop_start = np.empty(n_faces, dtype=np.int32)
    loop_total = np.empty(n_faces, dtype=np.int32)
    mesh.polygons.foreach_get("loop_start", loop_start)
    mesh.polygons.foreach_get("loop_total", loop_total)
    loop_vert = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", loop_vert)
    lengths = loop_total[selected].astype(np.int64)
    block_offsets = np.concatenate(([0], np.cumsum(lengths)[:-1]))
    loops = np.repeat(loop_start[selected] - block_offsets, lengths) + np.arange(lengths.sum())
    return np.unique(loop_vert[loops]).tolist()


# --- applying a Spec ---------------------------------------------------------------------------


def _set_chunk(chunk: bpy.types.Object, want: set[int], stats: dict, swapped_out: bool = False) -> None:
    """Make exactly the `want` element indices of a chunk hidden, writing only what differs.
    `swapped_out`: the chunk is hidden by the plan-drawing 2D swap - keep it hidden and only
    update its mask, so the right elements show when the swap is reversed."""
    n = len(chunk["guids"])
    has_mask = MASK_NAME in chunk.modifiers
    current = set(chunk.get("hidden_indices") or [])
    shared_mesh = chunk.data.users > 1  # vertex weights live on the mesh - can't mask a shared one

    if swapped_out:
        if not chunk.hide_viewport:
            chunk.hide_viewport = True
            stats["writes"] += 1
        if not want:
            if current:
                _clear_weights(chunk)
                stats["writes"] += 1
            return
        if shared_mesh:
            stats["unmaskable"] += 1
            return
        if has_mask and current == want:
            return
    elif want and len(want) == n and not (has_mask and not shared_mesh):
        # Whole chunk: hide_viewport (no modifier needed).
        if current:
            _clear_weights(chunk)
        if not chunk.hide_viewport:
            chunk.hide_viewport = True
            stats["writes"] += 1
        return

    if chunk.hide_viewport and not swapped_out:
        chunk.hide_viewport = False
        stats["writes"] += 1
    if not want:
        if current:
            _clear_weights(chunk)
            stats["writes"] += 1
        return
    if shared_mesh:
        stats["unmaskable"] += 1
        return
    if has_mask and current == want:
        return
    if has_mask:
        vertex_group = chunk.vertex_groups[MASK_NAME]
        modifier = chunk.modifiers[MASK_NAME]
        if not modifier.invert_vertex_group:  # e.g. left in "hide unselected" mode by upstream Hide All Except
            modifier.invert_vertex_group = True
        if current:
            vertex_group.remove(range(len(chunk.data.vertices)))
    else:
        vertex_group = tool.Project.Link.setup_hide_modifier(chunk, "hide_selected")
        stats["new_masks"] += 1
    vertex_group.add(_element_verts(chunk, want), 1.0, "REPLACE")
    chunk["hidden_indices"] = sorted(want)
    stats["writes"] += 1


def _clear_weights(chunk: bpy.types.Object) -> None:
    # Keep the modifier: removing it costs a full rebuild, and re-adding it later another one.
    if MASK_NAME in chunk.vertex_groups:
        chunk.vertex_groups[MASK_NAME].remove(range(len(chunk.data.vertices)))
    if (modifier := chunk.modifiers.get(MASK_NAME)) and not modifier.invert_vertex_group:
        # Upstream Hide All Except leaves it in "keep only the group" mode - with an empty
        # group that would hide the whole chunk.
        modifier.invert_vertex_group = True
    if "hidden_indices" in chunk:
        del chunk["hidden_indices"]


def _is_tagged(id_data) -> bool:
    return TAG in id_data or any(t in id_data for t in _OLD_TAGS)


def _isolation_ids(filepath: Optional[str] = None):
    objs = [o for o in bpy.data.objects if o.library is None and _is_tagged(o)]
    cols = [c for c in bpy.data.collections if c.library is None and _is_tagged(c)]
    if filepath is not None:
        objs = [o for o in objs if o.get(LINK_KEY) == filepath]
        cols = [c for c in cols if c.get(LINK_KEY) == filepath]
    return objs, cols


def _sync_isolation(context, link: Link, handle: bpy.types.Object, chunks: list, stats: dict) -> None:
    objs, cols = _isolation_ids(link.filepath)
    if not chunks:
        for o in objs:
            bpy.data.objects.remove(o)
            stats["writes"] += 1
        for c in cols:
            bpy.data.collections.remove(c)
        return
    col = cols[0] if cols else None
    if col is None:
        col = bpy.data.collections.new(f"Link Isolation {link.name}")
        col[TAG] = True
        col[LINK_KEY] = link.filepath
        col.instance_offset = handle.instance_collection.instance_offset
    inst = objs[0] if objs else None
    if inst is None:
        inst = bpy.data.objects.new(f"Link Isolation {link.name}", None)
        inst[TAG] = True
        inst[LINK_KEY] = link.filepath
        inst.instance_type = "COLLECTION"
        inst.empty_display_size = 0.01
        context.scene.collection.objects.link(inst)
    if inst.instance_collection != col:
        inst.instance_collection = col
    # BCF "show only" runs hide_view_set(unselected=True) on the host project first, which also
    # hides an instancer kept from the previous viewpoint - reusing it hidden would show nothing.
    if context.view_layer.objects.get(inst.name) and inst.hide_get():
        inst.hide_set(False)
    if inst.matrix_world != handle.matrix_world:
        inst.matrix_world = handle.matrix_world.copy()
    have, want = set(col.objects), set(chunks)
    for o in have - want:
        col.objects.unlink(o)
    for o in want - have:
        col.objects.link(o)
    if have != want:
        stats["writes"] += 1


def _apply(context, spec: Spec, *, previous: Spec, library_only: bool = False) -> dict:
    stats = {"writes": 0, "new_masks": 0, "unmaskable": 0, "found": 0, "per_link": {}, "not_found": set()}
    links = _loaded_links()
    entries = {link.filepath: _entry(link, handle) for link, handle in links}
    only, scope = spec["only"], spec["only_scope"]

    def isolated(link: Link) -> bool:
        return only is not None and (scope is None or link.filepath in scope) and not link.is_hidden

    wanted_guids = set(spec["hidden"]) | set(only or ())
    remaining = set(wanted_guids)
    desired: dict[bpy.types.Object, set[int]] = {}
    iso_chunks: dict[str, list] = {}
    for link, handle in links:
        entry = entries[link.filepath]
        lookup = entry["lookup"]
        link_isolated = isolated(link)
        kept: dict[bpy.types.Object, set[int]] = {}
        for guid in list(remaining):
            hit = lookup.get(guid)
            if not hit:
                continue
            remaining.discard(guid)
            stats["found"] += 1
            stats["per_link"][link.name] = stats["per_link"].get(link.name, 0) + 1
            chunk, index = hit
            if only is not None and guid in only and link_isolated:
                kept.setdefault(chunk, set()).add(index)
        for chunk, indices in kept.items():
            desired[chunk] = set(range(len(chunk["guids"]))) - indices
        for guid in spec["hidden"]:
            hit = lookup.get(guid)
            if not hit:
                continue
            chunk, index = hit
            if link_isolated:
                if chunk in kept:  # hidden inside the isolated set
                    desired[chunk].add(index)
            else:
                desired.setdefault(chunk, set()).add(index)
        if link_isolated:
            iso_chunks[link.filepath] = list(kept)
    stats["not_found"] = remaining

    # fork: Work Area - chunks completely outside it are kept hidden whole, like a 2D-swapped chunk: their
    # element masks still follow the Spec, so the right elements show when the Work Area is cleared.
    _area_hidden.clear()
    if _area is not None:
        for link, handle in links:
            _area_hidden.update(c.as_pointer() for c in _outside_area(entries[link.filepath], handle, _area))
    stats["area_hidden"] = len(_area_hidden)

    for link, handle in links:
        entry = entries[link.filepath]
        # Storeys whose "(3D for 2D)" chunks a plan drawing has swapped for their 2D symbols.
        swapped = set(handle.get("bim_2d_swapped_storeys") or ()) if entry["plan_3d"] else set()
        for chunk in entry["chunks"]:
            want = desired.get(chunk)
            swapped_out = bool(swapped) and entry["plan_3d"].get(chunk) in swapped
            swapped_out = swapped_out or (bool(_area_hidden) and chunk.as_pointer() in _area_hidden)  # fork
            if want is None and "hidden_indices" not in chunk and chunk.hide_viewport == swapped_out:
                continue  # fast path - already as visible as it should be
            _set_chunk(chunk, want or set(), stats, swapped_out)

    if not library_only:
        was_isolated = _isolated_filepaths(previous)
        for link, handle in links:
            now = isolated(link)
            if (now or link.is_hidden) and not handle.hide_get():
                # Links hidden in the Links panel stay hidden, even after a BCF hide_view_clear.
                handle.hide_set(True)
            elif not now and link.filepath in was_isolated and handle.hide_get() and not link.is_hidden:
                handle.hide_set(False)
            _sync_isolation(context, link, handle, iso_chunks.get(link.filepath, []), stats)
        # Leftovers from the first BCF2-only version, which had no link key.
        for o in [o for o in bpy.data.objects if o.library is None and _is_tagged(o) and LINK_KEY not in o]:
            bpy.data.objects.remove(o)
        for c in [c for c in bpy.data.collections if c.library is None and _is_tagged(c) and LINK_KEY not in c]:
            bpy.data.collections.remove(c)
    return stats


def _isolated_filepaths(spec: Spec) -> set[str]:
    if spec["only"] is None:
        return set()
    if spec["only_scope"] is None:
        return {link.filepath for link, _ in _loaded_links()}
    return set(spec["only_scope"])


def _commit(context, spec: Spec, label: str) -> dict:
    global _current, _applied_token
    t0 = time.perf_counter()
    stats = _apply(context, spec, previous=_current)
    token = str(uuid.uuid4())
    _specs[token] = spec
    _labels[token] = label
    tool.Project.get_project_props().link_visibility_token = token
    _applied_token = token
    _current = spec
    context.view_layer.update()  # the single batched rebuild, inside the timing
    stats["ms"] = (time.perf_counter() - t0) * 1000
    print(
        f"[Links] {label}: {stats['ms']:.0f} ms, {stats['writes']} change(s)"
        + (f", {stats['new_masks']} new mask(s)" if stats["new_masks"] else "")
        + (f", {stats['unmaskable']} chunk(s) share a mesh and can't be partly hidden" if stats["unmaskable"] else "")
    )
    _schedule_verify(spec)
    from bonsai.bim.module.project import visibility_why  # fork: the Show Hidden outlines follow

    visibility_why.invalidate()
    return stats


# --- public API --------------------------------------------------------------------------------


def current() -> Spec:
    return _current


def is_active() -> bool:
    return _current != EMPTY


def hide_elements(context, guids: Iterable[str], label: str = "Hide") -> dict:
    guids = frozenset(guids)
    spec: Spec = dict(_current)
    spec["hidden"] = _current["hidden"] | guids
    if _current["only"] is not None:
        spec["only"] = _current["only"] - guids
    return _commit(context, spec, label)


def isolate(context, link: Link, guids: Iterable[str], label: str = "Hide All Except") -> dict:
    """Show only `guids` within one linked model. Other links keep their hidden elements, but an
    isolation in another link is replaced by this one (that link shows whole again)."""
    spec: Spec = {"hidden": _current["hidden"], "only": frozenset(guids), "only_scope": frozenset({link.filepath})}
    return _commit(context, spec, label)


def show_elements(context, guids: Iterable[str], label: str = "Show Again") -> dict:
    """fork: the cross in the list of hidden things. Everything else stays as it is."""
    spec: Spec = dict(_current)
    spec["hidden"] = _current["hidden"] - frozenset(guids)
    return _commit(context, spec, label)


def end_isolation(context, label: str = "End Isolation") -> dict:
    """fork: the whole link shows again, except what is hidden in it."""
    return _commit(context, {"hidden": _current["hidden"], "only": None, "only_scope": None}, label)


def reapply(context) -> None:
    """Re-apply the current state after something else changed chunk visibility (the plan-drawing
    2D swap shows and hides whole "(3D for 2D)" chunks, which would undo whole-chunk hides)."""
    if _current == EMPTY and _area is None:  # fork: a Work Area also needs re-applying
        return
    try:
        _apply(context, _current, previous=_current)
    except Exception as e:
        print(f"[Links] Re-applying linked-model visibility failed: {e!r}")


def unhide_all(context, label: str = "Unhide All") -> dict:
    return _commit(context, EMPTY, label)


# fork: Work Area (work_area.py) ---------------------------------------------------------------


def get_area() -> Optional[tuple[float, float, float, float]]:
    return _area


def set_area(context, area: Optional[tuple[float, float, float, float]]) -> dict:
    """Set (or with None clear) the Work Area and apply it at once. Not an undo step: like the
    Links panel's Hide, it is a view setting, and undo never brings back what it hid."""
    global _area
    t0 = time.perf_counter()
    _area = None if area is None else tuple(float(v) for v in area)
    stats = _apply(context, _current, previous=_current)
    context.view_layer.update()
    stats["ms"] = (time.perf_counter() - t0) * 1000
    shown = sum(len(_entry(link, handle)["chunks"]) for link, handle in _loaded_links()) - len(_area_hidden)
    stats["shown"] = shown
    print(
        f"[Links] Work Area {'cleared' if _area is None else 'set'}: {len(_area_hidden)} linked piece(s) "
        f"switched off, {shown} shown, {stats['ms']:.0f} ms"
    )
    return stats


def area_hides(chunk: bpy.types.Object, link: Link, handle: bpy.types.Object) -> bool:
    """True when the Work Area is the only thing keeping this chunk from being drawn (for BCF capture,
    which must not export the Work Area as hidden elements)."""
    if not _area_hidden or chunk.as_pointer() not in _area_hidden:
        return False
    entry = _entry(link, handle)
    swapped = set(handle.get("bim_2d_swapped_storeys") or ()) if entry["plan_3d"] else set()
    if swapped and entry["plan_3d"].get(chunk) in swapped:
        return False
    # Its instancer must be shown: the link handle, or this link's isolation instance holding the chunk.
    shown_by = handle.visible_get() if bpy.context.view_layer.objects.get(handle.name) else False
    if not shown_by:
        objs, cols = _isolation_ids(link.filepath)
        shown_by = any(
            o.visible_get()
            and o.instance_collection is not None
            and any(x == chunk for x in o.instance_collection.objects)
            for o in objs
            if bpy.context.view_layer.objects.get(o.name)
        )
    if not shown_by:
        return False
    # Every collection from the link's root down to the chunk must be shown (storey visibility).
    parents = entry.get("parents")
    if parents is None:
        parents = {}
        stack = [handle.instance_collection]
        while stack:
            c = stack.pop()
            for child in c.children:
                parents[child] = c
                stack.append(child)
        entry["parents"] = parents
    root = handle.instance_collection
    for c in chunk.users_collection:
        if c is not root and c not in parents:
            continue
        ok = True
        while c is not None:
            if link_storeys.is_hidden(handle, c):  # fork
                ok = False
                break
            c = parents.get(c)
        if ok:
            return True
    return False


def apply_bcf(context, default_visibility: bool, guids: Iterable[str]) -> str:
    """BCF viewpoint visibility for linked models (replaces any manual hides). -> summary line."""
    requested, n_suffixed = _strip_guid_suffixes(frozenset(guids))
    guids, n_expanded, n_parts = _expand_decomposition(requested)
    whole_links: list[tuple[Link, bpy.types.Object]] = []
    if default_visibility:
        # A link with every element hidden (typically: it was hidden in the Outliner when the
        # viewpoint was made) is hidden as a whole, by its handle - like the Outliner's eye, which
        # then brings it back after orbiting out. Element by element, the eye couldn't.
        for link, handle in _loaded_links():
            link_guids = _entry(link, handle)["lookup"].keys()
            if link_guids and link_guids <= guids:
                whole_links.append((link, handle))
                guids = guids - link_guids
        spec: Spec = {"hidden": guids, "only": None, "only_scope": None}
    else:
        spec = {"hidden": frozenset(), "only": guids, "only_scope": None}
    stats = _commit(context, spec, "BCF viewpoint")
    if whole_links:
        # After _commit: it may unhide handles of links that the previous viewpoint isolated.
        for _, handle in whole_links:
            handle.hide_set(True)
        context.view_layer.update()
    # Assemblies that were expanded show up as "not found" themselves - don't count them as missing.
    not_found = {g for g in stats["not_found"] if g in requested}
    no_geometry = _classify_missing(not_found)
    per_link = ", ".join(f"{name}: {n}" for name, n in stats["per_link"].items()) or "none"
    mode = "show all, hide exceptions" if default_visibility else "show only exceptions"
    summary = f"[BCF2] Links ({mode}): {len(requested)} exception(s)"
    if n_suffixed:
        summary += f" ({n_suffixed} MagiCAD-style 'GlobalId.number' id(s) matched by their GlobalId)"
    if n_expanded:
        summary += f", {n_expanded} of them assemblies/groups shown through {n_parts} part(s)"
    summary += f"; {stats['found']} object(s) found in links ({per_link})"
    if whole_links:
        summary += ", hidden as whole link(s): " + ", ".join(link.name for link, _ in whole_links)
    unexpanded_no_geometry = {k: n for k, n in no_geometry.items()}
    if n_expanded:
        # Expanded ones are in no_geometry too (they have no geometry of their own) - report only the rest.
        remaining = sum(unexpanded_no_geometry.values()) - n_expanded
        if remaining > 0:
            summary += f", {remaining} in a link without geometry or parts"
    elif unexpanded_no_geometry:
        summary += ", in a link but without geometry: " + ", ".join(f"{n} {k}" for k, n in no_geometry.items())
    missing = len(not_found) - sum(no_geometry.values())
    return (
        summary + f", {max(missing, 0)} not in any loaded link (host project or unloaded model); {stats['ms']:.0f} ms"
    )


def _strip_guid_suffixes(guids: frozenset[str]) -> tuple[frozenset[str], int]:
    """BCFs from some tools reference MagiCAD elements as '<22-char GlobalId>.<number>'
    (e.g. '1jMxxNXqH2Ev95K2KM5Qyj.186103'), which is not a valid GlobalId. When such an id has
    no exact match in any loaded link, use its GlobalId part. -> (guids, number replaced)."""
    lookups = [_entry(link, handle)["lookup"] for link, handle in _loaded_links()]
    result, n = set(), 0
    for g in guids:
        if len(g) > 22 and g[22] == "." and not any(g in lookup for lookup in lookups):
            result.add(g[:22])
            n += 1
        else:
            result.add(g)
    return frozenset(result), n


# (link filepath, instance collection pointer, guid) -> guids of its parts that have geometry
_decomposition_cache: dict[tuple[str, int, str], frozenset[str]] = {}


def _expand_decomposition(guids: frozenset[str]) -> tuple[frozenset[str], int, int]:
    """Replace guids that have no geometry of their own but do have parts (e.g. Tekla
    IfcElementAssembly) with those parts. The link cache database doesn't store aggregation, so
    this reads the linked IFC - only for such guids, only once per link load (cached).
    -> (expanded guids, number of guids expanded, number of parts added)."""
    import ifcopenshell
    import ifcopenshell.util.element

    links = _loaded_links()
    entries = [(link, _entry(link, handle)) for link, handle in links]
    unresolved = {g for g in guids if not any(g in e["lookup"] for _, e in entries)}
    if not unresolved:
        return guids, 0, 0
    result, n_expanded, parts_added = set(guids), 0, set()
    for link, e in entries:
        key = lambda g: (link.filepath, e["ptr"], g)
        todo = [g for g in unresolved if key(g) not in _decomposition_cache]
        if todo and e["db"] and e["ifc_filepath"]:
            con = sqlite3.connect(e["db"])
            try:
                in_db = {
                    row[0]
                    for row in con.execute(
                        f"SELECT global_id FROM elements WHERE global_id IN ({','.join('?' * len(todo))})", todo
                    )
                }
            finally:
                con.close()
            if in_db:
                t0 = time.perf_counter()
                ifc = ifcopenshell.open(e["ifc_filepath"])
                for g in in_db:
                    try:
                        element = ifc.by_guid(g)
                    except RuntimeError:
                        continue
                    parts = ifcopenshell.util.element.get_decomposition(element)
                    _decomposition_cache[key(g)] = frozenset(p.GlobalId for p in parts if p.GlobalId in e["lookup"])
                print(
                    f"[Links] Read {link.name} to find the parts of {len(in_db)} object(s): {time.perf_counter() - t0:.1f} s"
                )
            for g in todo:
                _decomposition_cache.setdefault(key(g), frozenset())
        for g in unresolved:
            parts = _decomposition_cache.get(key(g))
            if parts:
                n_expanded += 1
                parts_added |= parts
    return frozenset(result | parts_added), n_expanded, len(parts_added)


def _classify_missing(not_found: set[str]) -> dict[str, int]:
    """Guids with no chunk geometry that still exist in a link's cache database - e.g. Tekla
    IfcElementAssembly objects, whose geometry belongs to their parts."""
    result: dict[str, int] = {}
    if not not_found:
        return result
    guids = list(not_found)
    for link, handle in _loaded_links():
        db = _entry(link, handle)["db"]
        if not db:
            continue
        try:
            con = sqlite3.connect(db)
            rows = con.execute(
                f"SELECT ifc_class FROM elements WHERE global_id IN ({','.join('?' * len(guids))})", guids
            ).fetchall()
            con.close()
        except sqlite3.Error:
            continue
        for (ifc_class,) in rows:
            key = f"{link.name}: {ifc_class}"
            result[key] = result.get(key, 0) + 1
    return result


# --- undo / reload / load ----------------------------------------------------------------------


def _schedule_verify(spec: Spec) -> None:
    """Once per session: confirm, after the operator's undo push, that writes to linked data stuck."""
    global _verified
    if _verified or spec == EMPTY:
        return

    def verify():
        global _verified
        _verified = True
        bad = 0
        for link, handle in _loaded_links():
            for chunk in _entry(link, handle)["chunks"]:
                if "hidden_indices" in chunk and MASK_NAME not in chunk.modifiers:
                    bad += 1
        print(
            f"[Links] Visibility still applied after undo push: {'OK' if not bad else f'NO - {bad} chunk(s) reverted'}"
        )
        return None

    bpy.app.timers.register(verify, first_interval=0.3)


@persistent
def undo_redo_post(scene) -> None:
    global _current, _applied_token
    if not bpy.context.scene or not hasattr(bpy.context.scene, "BIMProjectProperties"):
        return
    token = tool.Project.get_project_props().link_visibility_token
    if token == _applied_token:
        return
    spec = _specs.get(token, EMPTY)
    try:
        # Local data (handle flags, isolation collections) is already restored by Blender's undo.
        _apply(bpy.context, spec, previous=_current, library_only=True)
        print("[Links] Undo/redo: linked-model visibility " + ("re-applied" if spec != EMPTY else "cleared"))
    except Exception as e:
        print(f"[Links] Undo/redo visibility sync failed: {e!r}")
    _current, _applied_token = spec, token


def _reapply_after_reload():
    global _current
    try:
        _apply(bpy.context, _current, previous=_current)
        print("[Links] Linked model(s) reloaded - re-applied the current element visibility")
    except Exception as e:
        print(f"[Links] Re-applying visibility after reload failed: {e!r}")
    return None


@persistent
def depsgraph_update_post(scene, depsgraph) -> None:
    # O(links) and only while something is hidden - this runs on every depsgraph update.
    if (_current == EMPTY and _area is None) or not _cache:  # fork: or a Work Area is set
        return
    # Look handles up fresh - stored Python references to local objects go stale after an undo,
    # which would look like a reload on every Ctrl+Z.
    for link in tool.Project.get_project_props().links:
        entry = _cache.get(link.filepath)
        if not entry or not link.is_loaded:
            continue
        handle = tool.Project.get_link_empty_handle(link)
        col = handle.instance_collection if handle else None
        if col is None or col.as_pointer() == entry["ptr"]:
            continue
        if not bpy.app.timers.is_registered(_reapply_after_reload):
            bpy.app.timers.register(_reapply_after_reload, first_interval=0.2)
        return


@persistent
def load_post(*args) -> None:
    """New file: forget session state; remove isolation leftovers saved in the file (the linked data
    they masked is fresh from disk) and show the link handles they had hidden. Then restore what
    the Explore Tool had hidden / isolated / queried when the file was saved (see save_pre)."""
    global _current, _applied_token, _area
    _cache.clear()
    _specs.clear()
    _area = None  # fork: Work Area - restored from the file by _restore_visibility
    _area_hidden.clear()
    _decomposition_cache.clear()
    _current, _applied_token = EMPTY, ""
    _remove_isolation_leftovers()
    # The query highlight may still be installed from the previous file. Until _restore_query
    # rebuilds the highlight data on the (fresh) linked chunk, drawing it would raise KeyError.
    from bonsai.bim.module.project.data import LinksData
    from bonsai.bim.module.project.decorator import ProjectDecorator

    ProjectDecorator.uninstall()
    # Culling's modal operator ends with the old file, but its flag is module state and would
    # survive - the button would read "Disable Culling" while nothing culls.
    LinksData.enable_culling = False
    if bpy.app.timers.is_registered(_restore_saved_state):
        bpy.app.timers.unregister(_restore_saved_state)
    # A moment later: Bonsai's own load_post handlers (and the clip box's) run first.
    bpy.app.timers.register(_restore_saved_state, first_interval=0.1)


def _remove_isolation_leftovers() -> None:
    objs, cols = _isolation_ids()
    if not objs and not cols:
        return
    filepaths = {o.get(LINK_KEY) for o in objs} | {c.get(LINK_KEY) for c in cols}
    for o in objs:
        bpy.data.objects.remove(o)
    for c in cols:
        bpy.data.collections.remove(c)
    for link in tool.Project.get_project_props().links:
        if link.filepath in filepaths and not link.is_hidden:
            if (handle := tool.Project.get_link_empty_handle(link)) and bpy.context.view_layer.objects.get(handle.name):
                handle.hide_set(False)
    print(f"[Links] Cleared {len(objs)} isolation object(s) saved in the file (rebuilt from the saved state)")


# --- remembered across save / reopen -----------------------------------------------------------
#
# Writes to linked data aren't saved (the links come fresh from their cache .blend on every open),
# so the state is saved as GlobalIds and re-applied on open. It lives on a hidden Text, not on the
# Scene: a Hide IFC Class can be tens of thousands of GlobalIds, and big data on the Scene slows
# every tooltip / property edit (see clash/storage.py). Elements whose GlobalId is gone from an
# updated link simply show again.
#
# The queried element needs nothing extra: queried_obj / queried_guid are saved with the scene,
# only the highlight geometry (custom properties on the linked chunk) is lost and rebuilt here.

STATE_HOLDER = ".BonsaiExploreState"
STATE_HEADER = (
    "Bonsai keeps what the Explore Tool hid, isolated and culled in linked models on this text block "
    "(written on save, re-applied on open). Do not edit it.\n"
)
STATE_VERSION = 1


@persistent
def save_pre(*args) -> None:
    try:
        _write_saved_state()
    except Exception as e:
        print(f"[Links] Couldn't store the Explore Tool state in the file: {e!r}")


def _write_saved_state() -> None:
    import json

    from bonsai.bim.module.project.data import LinksData

    if not bpy.context.scene or not hasattr(bpy.context.scene, "BIMProjectProperties"):
        return
    holder = bpy.data.texts.get(STATE_HOLDER)
    spec, culling = _current, bool(LinksData.enable_culling)
    if spec == EMPTY and not culling and _area is None:  # fork: or a Work Area
        if holder is not None:
            bpy.data.texts.remove(holder)
        return
    token = tool.Project.get_project_props().link_visibility_token
    state = {
        "version": STATE_VERSION,
        "label": _labels.get(token, ""),
        "hidden": sorted(spec["hidden"]),
        "only": None if spec["only"] is None else sorted(spec["only"]),
        "only_scope": None if spec["only_scope"] is None else sorted(spec["only_scope"]),
        "culling": culling,
        "work_area": None if _area is None else list(_area),  # fork: Work Area (work_area.py)
    }
    if holder is None:
        holder = bpy.data.texts.new(STATE_HOLDER)
        holder.use_fake_user = True
    holder.clear()
    holder.write(STATE_HEADER + json.dumps(state))


def _read_saved_state() -> Optional[dict]:
    import json

    holder = bpy.data.texts.get(STATE_HOLDER)
    if holder is None:
        return None
    try:
        state = json.loads(holder.as_string().split("\n", 1)[1])
    except (IndexError, ValueError) as e:
        print(f"[Links] The saved Explore Tool state in this file is unreadable, ignored: {e!r}")
        return None
    if state.get("version") != STATE_VERSION:
        print(f"[Links] Saved Explore Tool state has unknown version {state.get('version')!r}, ignored")
        return None
    return state


def _restore_saved_state():
    window = next(iter(bpy.context.window_manager.windows), None) if bpy.context.window_manager else None
    if window is None or not hasattr(window.scene, "BIMProjectProperties"):
        return None
    with bpy.context.temp_override(window=window, screen=window.screen, scene=window.scene):
        for step, restore in (("visibility", _restore_visibility), ("query", _restore_query)):
            try:
                restore(bpy.context)
            except Exception as e:
                print(f"[Links] Restoring the saved Explore Tool {step} failed: {e!r}")
    return None


def _restore_visibility(context) -> None:
    global _current, _applied_token, _area
    state = _read_saved_state()
    if not state:
        return
    # fork: Work Area (work_area.py) - set before applying, so one pass does both.
    area = state.get("work_area")
    if isinstance(area, list) and len(area) == 4 and all(isinstance(v, (int, float)) for v in area):
        _area = tuple(float(v) for v in area)
        if _current == EMPTY and not (state.get("hidden") or state.get("only") is not None):
            set_area(context, _area)
            print("[Links] Restored the saved Work Area")
    spec: Spec = {
        "hidden": frozenset(state.get("hidden") or ()),
        "only": None if state.get("only") is None else frozenset(state["only"]),
        "only_scope": None if state.get("only_scope") is None else frozenset(state["only_scope"]),
    }
    if spec != EMPTY:
        t0 = time.perf_counter()
        stats = _apply(context, spec, previous=EMPTY)
        props = tool.Project.get_project_props()
        token = props.link_visibility_token
        if not token:
            token = str(uuid.uuid4())
            props.link_visibility_token = token
        _specs[token] = spec
        _labels[token] = state.get("label") or "Restored from file"
        _current, _applied_token = spec, token
        context.view_layer.update()
        n_saved = len(spec["hidden"] | (spec["only"] or frozenset()))
        missing = len(stats["not_found"])
        print(
            f"[Links] Restored the saved linked-model visibility ({_labels[token]}): "
            f"{len(spec['hidden'])} hidden"
            + ("" if spec["only"] is None else f", {len(spec['only'])} isolated")
            + f", {n_saved - missing} found"
            + (f", {missing} no longer in a loaded link (shown)" if missing else "")
            + f"; {(time.perf_counter() - t0) * 1000:.0f} ms"
        )
    if state.get("culling"):
        _restore_culling(context)


def _restore_culling(context) -> None:
    from bonsai.bim.module.project.data import LinksData

    if LinksData.enable_culling:
        return
    for area in context.screen.areas if context.screen else []:
        if area.type != "VIEW_3D":
            continue
        region = next((r for r in area.regions if r.type == "WINDOW"), None)
        if region is None:
            continue
        with context.temp_override(area=area, region=region, space_data=area.spaces.active):
            bpy.ops.bim.enable_culling("INVOKE_DEFAULT")
        print("[Links] Restored culling")
        return


def _restore_query(context) -> None:
    """Rebuild the queried element's highlight and info, which live on the linked chunk."""
    props = tool.Project.get_project_props()
    guid = props.queried_guid
    if not guid:
        return
    obj = props.queried_obj
    if obj is None or guid not in (obj.get("guids") or ()):
        obj = None  # the link was reloaded or replaced since: find the element again
        for link in props.links:
            if obj := find_chunk(link, guid):
                break
    # Unset first: deselecting the saved pointer would try to delete highlight data it no longer has.
    for name in ("queried_obj", "queried_obj_root", "queried_guid"):
        props.property_unset(name)
    if obj is None:
        print(f"[Links] The queried element {guid} is no longer in a loaded link - query cleared")
        return
    tool.Project.Link.select_linked_element(context, obj, guid)
    print(f"[Links] Restored the queried element {guid}")
