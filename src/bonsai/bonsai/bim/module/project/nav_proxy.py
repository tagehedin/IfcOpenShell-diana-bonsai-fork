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

"""Simplified links while navigating: when the view moves and frames are slow, linked models show only
their walls, roofs and floors (real geometry, link colours). Everything else in the links is hidden until
the view stops, then the full model comes back.

Why: on weak GPUs (the Linux test laptop's AMD HD 8730M) a coordination file with 9 links (12.5 M
triangles) and one clipping plane costs about 285 ms per orbit frame. Its walls, roofs and slabs are 1% of
that (145,000 triangles) and draw in about 23 ms. Measured 2026-12-12; see memory
feature_navigation_box_proxy. Martin's choice after trying boxes: "we actually only need walls, roofs and
floors, the rest could just hide, when orbiting."

Only when necessary: a 3D-view draw handler times consecutive frames while the view matrix changes. The
simplified model is used only after orbit frames were slower than the preference threshold, so fast
machines never see it. A fast full-model frame clears that again.

How it is made: once per link version, in a background Blender, saved next to the link's cache as
``<link>.ifc.cache.nav.npz`` (nav_sidecar.py; Martin 2026-12-14: "only once for a project"). New and reloaded
links get it from the background Blender that builds their cache; older caches get it from a separate
background Blender started here, one link at a time. A link whose sidecar isn't ready yet simply stays full
while moving. Nothing is ever extracted in the user's Blender.

How it is drawn: the sidecar is read into memory and shown as one local mesh object per link storey, with
the link's materials, in a "BBIM Navigation Shell" collection. Ordinary objects mean Blender's own drawing
handles lighting, clipping planes and X-ray on every platform. The switch uses view-layer visibility
(hide_set), which keeps the full model's GPU buffers loaded, so switching is quick both ways; hide_viewport
would drop them (1.5-2.7 s).

Visibility, without rebuilding (Martin 2026-12-14: hiding must work for the full and the simplified model):
every triangle knows its element, so hidden links, hidden storeys (a hidden collection inside a link), hidden
elements (the link Mask modifier's ``hidden_indices``) and link isolation are mirrored by giving only the
affected storey objects a refilled mesh made from the data in memory. Links excluded in the Links list hide
completely.

Saving: the storey objects are emptied before every save and refilled afterwards, so a file holds them only
as a few KB of empty, hidden objects; they are reused when the file opens (Martin 2026-12-14: on B311 removing
and remaking them cost ~4.3 s per save). A file never holds a link hidden by us: the view is switched back
first. Undo steps and autosaves stored while simplified are recovered via the scene's HIDDEN_PROP.

Big scenes: adding or removing any object makes Blender re-sort the whole scene (B311: 1.1-1.5 s each time on
the Linux laptop), so objects are made once and then only refilled, hidden and shown.

Output: every step prints a "[Simplify links HH:MM:SS]" line in the terminal (Martin 2026-12-14).
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import traceback
from pathlib import Path
from typing import Optional

import bpy
import numpy as np
from bpy.app.handlers import persistent
from mathutils import Matrix

import bonsai.tool as tool
from bonsai.bim.module.project import link_storeys, nav_sidecar

TAG = "bbim_nav_proxy"
TEMPLATE_TAG = "bbim_nav_template"
COLLECTION_NAME = "BBIM Navigation Shell"
KEY_PROP = "bbim_nav_key"  # on each storey object: "<link name>|<storey name>", to reuse it after open/undo
HIDDEN_PROP = "bbim_nav_hidden"  # on the scene while simplified: the link views we hid (see _recover)
RECENT_S = 0.35  # a switch requested by slow frames still happens if the view moved this recently
MAX_GAP_S = 1.0  # two draws further apart than this are not consecutive navigation frames
WATCH_S = 0.02  # how often to look for a pressed navigation button once the model is known to be slow
LISTENER_S = 30.0  # the press listener ends and restarts this often, so Blender's autosave can run in between
MEASURE_IDLE_S = 2.0  # after this long without navigation, time one full-model frame (once per set of loaded links)
IDLE_CHECK_S = 1.0  # after this long without navigation, bring the simplified model in line with the links
BURST_S = 0.25  # depsgraph updates closer together than this belong to one burst (e.g. the steps of a G-move)
BURST_SCAN = 3  # updates of a burst looked through for link data; after that the next idle check runs in full
ENSURE_S = 2.0  # how often to look for links whose simplified model must be loaded or made
# Mouse-held view navigation. Seeing one of these running means a button is pressed, before the view moves,
# so the simplified model can be shown for the very first frame (Martin 2026-12-13: the hitch at the
# start of every small adjustment was the annoying part). Walk/fly and wheel zoom use frame timing instead.
CLIP_DRAG_OPERATOR = "GIZMOGROUP_OT_gizmo_tweak"  # a gizmo drag; counts only when the active object is a clip plane
NAV_OPERATORS = frozenset(
    ("VIEW3D_OT_rotate", "VIEW3D_OT_move", "VIEW3D_OT_zoom", "VIEW3D_OT_dolly", "VIEW3D_OT_view_roll")
)


class _State:
    handler = None
    shell_on = False
    slow = False  # the full model was measured too slow for navigation
    slow_run = 0  # consecutive slow navigation frames (a mouse pause causes one long gap, real slowness several)
    fast_run = 0  # consecutive fast navigation frames
    hidden_by_us: list[str] = []  # instancer names this module hid
    last_view: dict[int, tuple] = {}  # region pointer -> view matrix of its previous draw
    last_draw: dict[int, float] = {}  # region pointer -> time of its previous draw
    last_move = 0.0
    last_change = 0.0  # last scene change by the user (depsgraph update); a G/R/S move sends one per step
    switched_off_at: Optional[float] = None  # to time the first full-model frame after switching back
    maybe_changed = True  # something changed since the simplified model was last checked against the links
    watching = False
    triggers: frozenset = frozenset()  # (event type, shift, ctrl, alt, oskey) of mouse-held navigation
    listener_restart_at = 0.0
    switch_requested = False
    switched_on_at = 0.0
    timer_running = False
    shells: dict = {}  # link cache .blend path -> _Shell
    job = None  # (Popen, cache path, cache stat, start time) of the background Blender making a sidecar
    damaged: dict = {}  # cache path -> stat whose sidecar read but was inconsistent once
    failed: dict = {}  # cache path -> cache stat a sidecar job failed for (not retried until the cache changes)
    next_ensure = 0.0  # when to look for new, changed or unloaded links again
    link_libs_key: Optional[tuple] = None  # links and libraries the cached link_libs were computed from
    link_libs: dict = {}  # library pointer -> Link.filepath of every loaded link
    hidden_before: frozenset = frozenset()  # of hidden_by_us: names whose link was already hidden by the user
    reselect: list[str] = []  # hidden instancers that were selected (hide_set deselects; reselected after)
    selection_after: frozenset = frozenset()  # names selected right after switching on
    fill_stale = False  # a cut fill was due while simplified: made again once the full model is back
    measured_key: Optional[tuple] = None  # loaded links when a full-model frame was last timed while idle
    seen_key: Optional[tuple] = None  # loaded links last seen, and since when (measuring waits for Blender's
    seen_since = 0.0  # own first draw of new links, which uploads everything to the GPU: 5.9 s for B311)
    muted = False  # True while Blender processes our own hiding/showing: those change notices are not changes
    # What the links' visibility looked like at the last full check (_signature), or None when the next idle
    # check must run in full: a library's data changed (hidden elements/storeys/chunks), a link was loaded,
    # reloaded or excluded, after undo, open or save. Most idle checks follow a click that changed nothing
    # link-related; comparing this costs well under a millisecond instead of ~55 ms on B311 (2026-12-16).
    sig: Optional[tuple] = None
    idle_skipped = 0  # idle checks skipped because nothing link-related changed (for the perf bench)
    burst = 0  # depsgraph updates in the current burst (a G/R/S move sends one per step), see depsgraph_update_post


def _prefs():
    prefs = tool.Blender.get_addon_preferences()
    return getattr(prefs, "nav_simplify_links", True), getattr(prefs, "nav_simplify_threshold_ms", 66.0) / 1000.0


def _hold_s() -> float:
    return getattr(tool.Blender.get_addon_preferences(), "nav_simplify_hold_s", 1.0)


def _log(message: str) -> None:
    """Console output for every step of the simplified model (Martin 2026-12-14: "as much output in the
    terminal as possible"). Only events are printed (builds, switches, slowness changes), never per frame."""
    print(f"[Simplify links {time.strftime('%H:%M:%S')}] {message}", flush=True)


def _log_error(where: str) -> None:
    _log(f"ERROR in {where}, the full model is restored:\n{traceback.format_exc()}")


def _short(name: str) -> str:
    return name.rsplit("/", 1)[-1]


# --- what is drawn -----------------------------------------------------------------------------------


def _visible_chunks(col: bpy.types.Collection):
    """Chunks Blender draws for an instance of `col`: skips hidden collections (e.g. storeys hidden by
    storey visibility) and chunks hidden with hide_viewport."""
    for obj in col.objects:
        if obj.type == "MESH" and "guid_ids" in obj and not obj.hide_viewport:
            yield obj
    for child in col.children:
        if not child.hide_viewport:
            yield from _visible_chunks(child)


def _has_chunks(col: bpy.types.Collection) -> bool:
    if any("guid_ids" in o for o in col.objects):
        return True
    return any(_has_chunks(c) for c in col.children)


def _link_instancers(view_layer: bpy.types.ViewLayer) -> list[bpy.types.Object]:
    """Visible instancers that draw link chunks: link handles and link isolation instancers."""
    return [
        o
        for o in view_layer.objects
        # Right after objects are removed, view_layer.objects can briefly yield None.
        if o is not None
        and o.instance_type == "COLLECTION"
        and o.instance_collection
        and TAG not in o
        and o.visible_get(view_layer=view_layer)
        and _has_chunks(o.instance_collection)
    ]


def _hidden_elements(chunk: bpy.types.Object) -> set[int]:
    mask = chunk.modifiers.get("BBIM_HIDE_LINKED_GEOMETRY")
    if not mask or not mask.show_viewport:
        return set()
    return set(chunk.get("hidden_indices") or [])


def _link_libraries() -> dict[int, str]:
    """Library pointer -> Link.filepath of every loaded link. Looking up a link's handle is slow (~13 ms each
    on B311), so the result is kept until the links or the libraries change. Reopening the file or reloading a
    link gives the link new library data at a new address, so the libraries are part of the key (before, an
    excluded link showed its walls again after that). Reading these is cheap: a project has a few libraries."""
    props = tool.Project.get_project_props()
    key = (
        tuple((link.filepath, link.is_loaded) for link in props.links),
        tuple((lib.as_pointer(), lib.filepath) for lib in bpy.data.libraries),
    )
    if key != _State.link_libs_key:
        result = {}
        for link in props.links:
            if (
                link.is_loaded
                and (handle := tool.Project.get_link_empty_handle(link))
                and (col := handle.instance_collection)
                and col.library
            ):
                result[col.library.as_pointer()] = link.filepath
        _State.link_libs_key, _State.link_libs = key, result
    return _State.link_libs


def _excluded_libraries() -> frozenset:
    """Libraries of links whose "walls, roofs and floors while navigating" icon is off in the Links list:
    they hide completely while the view moves (Martin 2026-12-14)."""
    try:
        props = tool.Project.get_project_props()
        off = {link.filepath for link in props.links if link.is_loaded and not link.nav_show_shell}
        return frozenset(ptr for ptr, filepath in _link_libraries().items() if filepath in off) if off else frozenset()
    except Exception:
        return frozenset()  # no project or a link without handle: exclude nothing rather than fail a draw


def _hidden_by_others(inst: bpy.types.Object) -> bool:
    """True when an instancer we hid must stay hidden when the full model comes back, because the user hid its
    link meanwhile: in the Links panel, or by isolating another link (link_visibility). Both set the same
    hide flag as we do, and while we hold it they cannot tell, so switch_off would show the link again."""
    try:
        if link_storeys.is_part(inst):
            return link_storeys.wants_hidden(inst)
        col = inst.instance_collection
        if not col or not col.library:
            return False  # a link isolation instancer: link_visibility removes it when it is no longer wanted
        filepath = _link_libraries().get(col.library.as_pointer())
        if filepath is None:
            return False
        link = next((l for l in tool.Project.get_project_props().links if l.filepath == filepath), None)
        if link is not None and link.is_hidden:
            return True
        from bonsai.bim.module.project import link_visibility

        spec = link_visibility.current()  # same rule as link_visibility._apply: an isolated link's handle hides
        return spec["only"] is not None and (spec["only_scope"] is None or filepath in spec["only_scope"])
    except Exception:
        return False  # never keep a link hidden because of an error here


def _instancer_library(inst: bpy.types.Object) -> Optional[bpy.types.Library]:
    """The link an instancer draws: its collection's library (link handle), or the library of the chunks in a
    local link isolation collection."""
    col = inst.instance_collection
    if col.library:
        return col.library
    for obj in col.all_objects:
        if obj.library and "guid_ids" in obj:
            return obj.library
    return None


# --- the simplified links, from their sidecars (nav_sidecar.py) ---------------------------------------


class _Shell:
    """One link's simplified model in memory: the sidecar arrays plus one object per storey."""

    def __init__(self, path: str, lib: bpy.types.Library, stat: tuple, data: dict):
        nav_sidecar.check(data)  # a damaged file fails here, so _ensure_shells remakes it once (not while drawing)
        self.path = path  # the link's cache .blend
        self.name = os.path.basename(path).removesuffix(".cache.blend")
        self.lib_ptr = lib.as_pointer()
        self.lib_filepath = lib.filepath
        self.stat = stat
        self.data = data
        self.guid_index: Optional[dict[str, int]] = None
        self.chunk_ids: dict[int, Optional[np.ndarray]] = {}  # chunk pointer -> shell element per chunk element
        storey_of = data["elem_storey"]
        self.storey_elems = [np.flatnonzero(storey_of == s) for s in range(len(data["storeys"]))]
        self.objects: dict[int, str] = {}  # storey -> object name
        self.applied: dict[int, np.ndarray] = {}  # storey -> element mask the object's mesh was made with
        self.wanted: dict[int, bool] = {}  # storey -> shown while navigating
        self.materials: Optional[list] = None
        self.template: Optional[str] = None  # name of an empty mesh that already holds the link's materials

    def template_mesh(self) -> bpy.types.Mesh:
        """An empty mesh with the link's materials, copied for every storey object. Appending a material to a
        mesh makes Blender check every object in the file (B311: 25,000 objects, 59 materials = about 100 ms
        per storey); copying a mesh that already has them takes about 1 ms (measured 2026-12-14)."""
        me = bpy.data.meshes.get(self.template) if self.template else None
        if me is None or TAG not in me:
            t0 = time.perf_counter()
            me = bpy.data.meshes.new(f"Navigation Shell {self.name} materials")
            me[TAG] = True
            me[TEMPLATE_TAG] = True
            for material in self.link_materials():
                me.materials.append(material)
            self.template = me.name
            _log(
                f"  prepared {len(me.materials)} materials of {self.name} in {(time.perf_counter() - t0) * 1000:.0f} ms"
            )
        return me

    def triangles(self) -> int:
        return len(self.data["tris"])

    def ids_for_chunk(self, chunk: bpy.types.Object) -> Optional[np.ndarray]:
        key = chunk.as_pointer()
        if key not in self.chunk_ids:
            if self.guid_index is None:
                self.guid_index = {g: i for i, g in enumerate(self.data["guids"].tolist())}
            ids = np.array([self.guid_index.get(g, -1) for g in chunk["guids"]], np.int64)
            self.chunk_ids[key] = ids if (ids >= 0).any() else None
        return self.chunk_ids[key]

    def link_materials(self) -> list:
        if self.materials is None:
            self.materials = [
                bpy.data.materials.get((n, self.lib_filepath)) if n else None for n in self.data["materials"].tolist()
            ]
        return self.materials


def _piece_mesh(shell: _Shell, storey: int, elems: np.ndarray) -> bpy.types.Mesh:
    """A new mesh with the triangles of the given shell elements."""
    me = shell.template_mesh().copy()  # has the link's materials already (see _Shell.template_mesh)
    me.name = f"Navigation Shell {shell.name} {shell.data['storeys'][storey]}"
    del me[TEMPLATE_TAG]  # a copy is an ordinary storey mesh, removed with its object
    _fill_mesh(me, shell, elems)
    return me


def _fill_mesh(me: bpy.types.Mesh, shell: _Shell, elems: np.ndarray) -> None:
    """Puts the triangles of the given shell elements into an empty mesh (each element owns its vertices).
    Refilling an existing mesh instead of swapping in a new one matters on big projects: any new or removed
    object or mesh makes Blender re-sort the whole scene (B311: 1.1-1.5 s), a refill costs ~0.25 s."""
    d = shell.data
    ts, vs = d["elem_tri_start"], d["elem_vert_start"]
    tri_n = ts[elems + 1] - ts[elems]
    vert_n = vs[elems + 1] - vs[elems]
    tri_idx = np.concatenate([np.arange(ts[e], ts[e + 1]) for e in elems]) if len(elems) else np.zeros(0, np.int64)
    vert_idx = np.concatenate([np.arange(vs[e], vs[e + 1]) for e in elems]) if len(elems) else np.zeros(0, np.int64)
    new_vs = np.concatenate(([0], np.cumsum(vert_n)))[:-1]
    shift = np.repeat(new_vs - vs[elems], tri_n)  # old vertex index -> new, per triangle
    tris = (d["tris"][tri_idx] + shift[:, None]).astype(np.int32)
    points = d["positions"][vert_idx]
    me.vertices.add(len(points))
    me.attributes["position"].data.foreach_set("vector", points.ravel())
    me.loops.add(tris.size)
    me.polygons.add(len(tris))
    me.polygons.foreach_set("loop_start", np.arange(0, tris.size, 3, dtype=np.int32))
    me.attributes[".corner_vert"].data.foreach_set("value", tris.ravel())
    # Flat shading like the real links (Martin 2026-12-13: smooth shading made walls look rounded).
    me.attributes.new("sharp_face", "BOOLEAN", "FACE").data.foreach_set("value", np.ones(len(tris), bool))
    me.update(calc_edges=True)
    if len(me.materials) > 1:
        me.attributes.new("material_index", "INT", "FACE").data.foreach_set("value", d["tri_mat"][tri_idx])


def _collection(scene: bpy.types.Scene) -> bpy.types.Collection:
    col = bpy.data.collections.get(COLLECTION_NAME)
    if col is None or col.library or TAG not in col:
        col = bpy.data.collections.new(COLLECTION_NAME)
        col[TAG] = True
        col.hide_select = True
    if col.name not in scene.collection.children:
        scene.collection.children.link(col)
    return col


def remove_all(quiet: bool = False, reason: str = "") -> None:
    """Delete every simplified object and mesh and the collection, so nothing is left in the file. The
    sidecar data stays in memory; the objects are made again from it the next time they are needed."""
    objs = [o for o in bpy.data.objects if TAG in o and o.library is None]
    if objs and not quiet:
        _log(f"removed {len(objs)} simplified storey object(s){f' ({reason})' if reason else ''}")
    for obj in objs:
        bpy.data.objects.remove(obj)
    # Material templates stay: they have no users, so Blender never writes them to the file, and keeping
    # them spares the first orbit after a save about 100 ms per link.
    for me in [m for m in bpy.data.meshes if TAG in m and TEMPLATE_TAG not in m and m.library is None and not m.users]:
        bpy.data.meshes.remove(me)
    for col in [c for c in bpy.data.collections if TAG in c and c.library is None]:
        bpy.data.collections.remove(col)
    for shell in _State.shells.values():
        shell.objects.clear()
        shell.applied.clear()
    _State.maybe_changed = True
    _State.sig = None  # the next idle check runs in full


def _shell_collection() -> Optional[bpy.types.Collection]:
    col = bpy.data.collections.get(COLLECTION_NAME)
    return col if col is not None and col.library is None and TAG in col else None


def _shell_objects() -> list[bpy.types.Object]:
    """The simplified objects. They always live in our own collection; looking there instead of in
    bpy.data.objects matters: B311 has 25,000 objects and a name lookup there costs ~0.4 ms each."""
    col = _shell_collection()
    return [o for o in col.objects if TAG in o] if col else []


def _find(name: Optional[str], col: Optional[bpy.types.Collection]) -> Optional[bpy.types.Object]:
    """A simplified object by name, looked up in our collection (~30 objects), never in the whole file.
    Names, not object references, are kept: a reference to an object deleted meanwhile can crash Blender."""
    if not name or col is None:
        return None
    obj = col.objects.get(name)
    return obj if obj is not None and TAG in obj else None


def _loaded_links() -> list[tuple[str, bpy.types.Library]]:
    """(cache .blend path, library) of every loaded link."""
    result = []
    try:
        links = tool.Project.get_project_props().links
    except Exception:
        return result
    for link in links:
        if not link.is_loaded:
            continue
        handle = tool.Project.get_link_empty_handle(link)
        lib = handle.instance_collection.library if handle and handle.instance_collection else None
        if lib:
            result.append((os.path.normpath(bpy.path.abspath(lib.filepath)), lib))
    return result


def _ensure_shells() -> None:
    """Loads each loaded link's simplified model from its sidecar, or starts a background Blender that makes
    a missing or outdated sidecar (one at a time). Cheap when nothing changed: one stat per link."""
    loaded = _loaded_links()
    paths = {p for p, _ in loaded}
    for path in [p for p in _State.shells if p not in paths]:
        _drop_shell(path, "link unloaded")
    for path, lib in loaded:
        try:
            stat = nav_sidecar.source_stat(path)
        except OSError:
            continue
        shell = _State.shells.get(path)
        if shell and shell.stat == stat:
            if shell.lib_ptr != lib.as_pointer():  # same cache, library data reloaded (e.g. file reopened)
                _drop_shell(path, "link data reloaded")
            else:
                continue
        elif shell:
            _drop_shell(path, "link cache changed (reloaded link)")
        sidecar = nav_sidecar.sidecar_for_cache_blend(path)
        t0 = time.perf_counter()
        data = nav_sidecar.read(sidecar, path)
        shell = None
        if data is not None:
            try:
                shell = _Shell(path, lib, stat, data)
            except Exception as e:  # readable but inconsistent: made again, like a missing one
                name = os.path.basename(path).removesuffix(".cache.blend")
                if _State.damaged.get(path) == stat:  # damaged again after remaking: never loop background Blenders
                    _State.failed[path] = stat
                    _log(f"simplified model of {name} is still damaged after remaking it ({e!r}); not retried")
                else:
                    _State.damaged[path] = stat
                    _log(f"simplified model of {name} is damaged ({type(e).__name__}); making it again")
                data = None
        if shell is not None:
            _State.shells[path] = shell
            _adopt(shell)
            _State.maybe_changed = True
            _State.sig = None  # the next idle check runs in full
            if len(data["guids"]):
                shell.template_mesh()  # now, while idle, instead of at the first orbit
            _log(
                f"loaded simplified model of {shell.name}: {len(data['guids'])} walls/roofs/floors, "
                f"{shell.triangles():,} triangles, {len(data['storeys'])} storeys, "
                f"in {(time.perf_counter() - t0) * 1000:.0f} ms"
            )
        elif _State.job is None and _State.failed.get(path) != stat:
            _start_job(path, sidecar, stat)
    _remove_orphans({os.path.basename(p).removesuffix(".cache.blend") for p in paths})


def _adopt(shell: _Shell) -> None:
    """Reuses storey objects that are already there (saved empty in the file, or brought back by undo) instead
    of making new ones: on B311 every new or removed object costs Blender 1.1-1.5 s. Their meshes are
    refilled at the next check, because what they contain is unknown."""
    col = _shell_collection()
    if col is None:
        return
    index = {str(name): i for i, name in enumerate(shell.data["storeys"].tolist())}
    prefix = f"{shell.name}|"
    # Two links with the same file name (from different folders) must never share an object.
    taken = {n for other in _State.shells.values() if other is not shell for n in other.objects.values()}
    for obj in col.objects:
        key = obj.get(KEY_PROP)
        if not (isinstance(key, str) and key.startswith(prefix)) or TAG not in obj:
            continue
        storey = index.get(key[len(prefix) :])
        if storey is None or storey in shell.objects or obj.name in taken or obj.data is None or TAG not in obj.data:
            continue
        if obj.data.users == 1:
            shell.objects[storey] = obj.name
            shell.applied.pop(storey, None)


def _remove_orphans(loaded_names: set) -> None:
    """Removes storey objects of links that are no longer loaded (e.g. unloaded before the file was saved).
    Objects of a loaded link whose simplified model is still being made are kept for it."""
    col = _shell_collection()
    if col is None:
        return
    used = {name for shell in _State.shells.values() for name in shell.objects.values()}
    orphans = [
        o
        for o in col.objects
        if TAG in o and o.name not in used and str(o.get(KEY_PROP, "|")).split("|", 1)[0] not in loaded_names
    ]
    for obj in orphans:
        me = obj.data
        bpy.data.objects.remove(obj)
        if me is not None and TAG in me and not me.users:
            bpy.data.meshes.remove(me)
    if orphans:
        _log(f"removed {len(orphans)} simplified storey object(s) of links that are not loaded")


def _drop_shell(path: str, reason: str) -> None:
    shell = _State.shells.pop(path, None)
    if shell is None:
        return
    col = _shell_collection()
    for name in shell.objects.values():
        if obj := _find(name, col):
            me = obj.data
            bpy.data.objects.remove(obj)
            if me and not me.users:
                bpy.data.meshes.remove(me)
    if shell.template and (me := bpy.data.meshes.get(shell.template)) and TEMPLATE_TAG in me and not me.users:
        bpy.data.meshes.remove(me)
    _State.maybe_changed = True
    _State.sig = None  # the next idle check runs in full
    _log(f"dropped simplified model of {shell.name} ({reason})")


def _start_job(path: str, sidecar: Path, stat: tuple) -> None:
    name = os.path.basename(path).removesuffix(".cache.blend")
    db = path.removesuffix(".blend") + ".sqlite"
    if os.path.exists(db):
        try:
            if not nav_sidecar.shell_guids(db):
                # No walls, roofs or floors at all (MEP): write the empty model directly, no Blender needed.
                nav_sidecar.write(sidecar, nav_sidecar.extract([]), stat)
                _log(f"{name} has no walls, roofs or floors: it hides completely while moving")
                return
        except Exception as e:
            _log(f"could not check {os.path.basename(db)}: {e}")
    command = [
        bpy.app.binary_path,
        "-b",
        "--factory-startup",
        path,
        "--python",
        nav_sidecar.__file__,
        "--",
        str(sidecar),
    ]
    _log(f"making the simplified model of {name} in a background Blender (once per link version)...")
    try:
        _State.job = (subprocess.Popen(command), path, stat, time.perf_counter())
    except OSError as e:
        _log(f"could not start the background Blender for {name}: {e}")
        _State.failed[path] = stat


def _poll_job() -> None:
    if _State.job is None:
        return
    proc, path, stat, started = _State.job
    code = proc.poll()
    if code is None:
        return
    _State.job = None
    name = os.path.basename(path).removesuffix(".cache.blend")
    took = time.perf_counter() - started
    if code == 0:
        _log(f"background Blender finished the simplified model of {name} in {took:.1f} s")
        _State.next_ensure = 0.0  # load it now
    else:
        _log(f"background Blender FAILED for {name} (exit code {code}, {took:.1f} s); not retried until it changes")
        _State.failed[path] = stat


def _collection_flags(col: bpy.types.Collection, out: list) -> None:
    for child in col.children:
        out.append(child.hide_viewport)
        _collection_flags(child, out)


def _signature(view_layer: bpy.types.ViewLayer) -> tuple:
    """Everything _sync reads that can change WITHOUT a change to library data: which link views are visible
    (view-layer hide, isolation instancers), where they are, the storey collections they show, excluded links,
    link_visibility's state and our own storey objects. Changes to library data (hidden chunks or elements)
    are noticed in depsgraph_update_post instead, which then clears _State.sig. Cheap: the view layer holds a
    few dozen objects, the links' collections a few hundred."""
    instancers = []
    for inst in _link_instancers(view_layer):
        col = inst.instance_collection
        flags: list = []
        _collection_flags(col, flags)
        instancers.append(
            (
                inst.as_pointer(),
                col.as_pointer(),
                tuple(v for row in inst.matrix_world for v in row),
                tuple(col.instance_offset),
                tuple(flags),
                # A link isolation collection is local: which chunks it holds is local data, not library data.
                len(col.all_objects) if col.library is None else -1,
            )
        )
    try:
        token = tool.Project.get_project_props().link_visibility_token
    except Exception:
        token = None
    col = _shell_collection()
    return (
        tuple(instancers),
        _excluded_libraries(),
        token,
        tuple((s.path, s.lib_ptr, len(s.objects)) for s in _State.shells.values()),
        len(col.objects) if col else -1,
    )


def _touches_link_data(depsgraph) -> bool:
    """True when a depsgraph update may have changed what a link shows: any library data block among the
    updates (a hidden chunk, element or storey of a link), or too many updates to look through cheaply."""
    if depsgraph is None:
        return True
    try:
        # One pass only: building depsgraph.updates walks every ID in the depsgraph (~2 ms on B311 with its
        # 22k linked objects, whatever the number of updates), so len() and a loop would pay it twice.
        for n, update in enumerate(depsgraph.updates):
            if n >= 300 or update.id.library is not None:  # many updates: decide at the idle check, as before
                return True
    except Exception:
        return True
    return False


def _needs_sync(view_layer: bpy.types.ViewLayer) -> bool:
    """False when nothing _sync reads has changed since the last full check (see _State.sig); the pending
    change notice is then cleared without touching the links. Martin's logs (2026-12-11..15): 84% of idle checks
    changed nothing and cost ~55-62 ms each on B311, felt as a hitch after clicks."""
    if _State.sig is None:
        return True
    try:
        same = _signature(view_layer) == _State.sig
    except Exception:
        return True
    if same:
        _State.maybe_changed = False
        _State.idle_skipped += 1
        return False
    return True


def _sync(context) -> None:
    """Brings the simplified objects in line with what the links show: hidden links, storeys, elements and
    link isolation. Only the storey objects whose set of shown elements changed get a new mesh, made from the
    sidecar data in memory; nothing is extracted again. Excluded links are hidden."""
    if not _State.shells:
        _State.maybe_changed = False
        return
    t0 = time.perf_counter()
    view_layer = context.view_layer
    # Links without walls, roofs or floors (MEP) have nothing to mirror: their chunks are skipped, which on
    # B311 was most of a 3 s first switch (tens of thousands of MEP chunks mapped for nothing).
    by_lib = {s.lib_ptr: s for s in _State.shells.values() if len(s.data["guids"])}
    masks = {s.path: np.zeros(len(s.data["guids"]), bool) for s in _State.shells.values()}
    placement: dict[str, bpy.types.Object] = {}
    t_map = time.perf_counter()
    for inst in _link_instancers(view_layer):
        lib = _instancer_library(inst)
        if lib is None or lib.as_pointer() not in by_lib:
            continue  # MEP link or a link whose simplified model isn't loaded: nothing to mirror
        for chunk in _visible_chunks(inst.instance_collection):
            shell = by_lib.get(chunk.library.as_pointer()) if chunk.library else None
            if shell is None:
                continue
            placement.setdefault(shell.path, inst)
            ids = shell.ids_for_chunk(chunk)
            if ids is None:
                continue
            hidden = _hidden_elements(chunk)
            if hidden:
                ids = ids.copy()
                ids[[h for h in hidden if h < len(ids)]] = -1
            masks[shell.path][ids[ids >= 0]] = True
    t_map = (time.perf_counter() - t_map) * 1000
    excluded = _excluded_libraries()
    collection = shell_col = _shell_collection()
    rebuilt = shown = 0
    for shell in _State.shells.values():
        mask = masks[shell.path]
        if shell.lib_ptr in excluded:
            mask[:] = False
        inst = placement.get(shell.path)
        matrix = inst.matrix_world @ Matrix.Translation(-inst.instance_collection.instance_offset) if inst else None
        for storey, elems in enumerate(shell.storey_elems):
            m = mask[elems]
            shell.wanted[storey] = bool(m.any())
            shown += shell.wanted[storey]
            obj = _find(shell.objects.get(storey), shell_col)
            if obj is None:
                obj = None  # made below, with its mesh, when this storey is shown
                shell.objects.pop(storey, None)
                shell.applied.pop(storey, None)
                if not shell.wanted[storey]:
                    continue
            previous = shell.applied.get(storey)
            if shell.wanted[storey] and (previous is None or not np.array_equal(previous, m)):
                if obj is None:
                    me = _piece_mesh(shell, storey, elems[m])
                    obj = bpy.data.objects.new(me.name, me)
                    obj[TAG] = True
                    obj[KEY_PROP] = f"{shell.name}|{shell.data['storeys'][storey]}"
                    obj.hide_select = True
                    (collection or _collection(context.scene)).objects.link(obj)
                    obj.hide_set(not _State.shell_on, view_layer=view_layer)
                    shell.objects[storey] = obj.name
                elif obj.data is not None and TAG in obj.data and obj.data.users == 1:
                    obj.data.clear_geometry()  # materials stay; geometry and its attributes go
                    _fill_mesh(obj.data, shell, elems[m])
                else:  # not our own mesh any more (should not happen): replace it
                    old = obj.data
                    obj.data = _piece_mesh(shell, storey, elems[m])
                    if old and TAG in old and not old.users:
                        bpy.data.meshes.remove(old)
                shell.applied[storey] = m.copy()
                rebuilt += 1
            if obj is not None and matrix is not None and obj.matrix_world != matrix:
                obj.matrix_world = matrix
    _State.maybe_changed = False
    _State.sig = _signature(view_layer)
    took = (time.perf_counter() - t0) * 1000
    if rebuilt or took > 30:
        _log(
            f"brought in line with the links in {took:.0f} ms (reading link visibility {t_map:.0f} ms): "
            f"{rebuilt} storey object(s) updated, {shown} shown"
        )


# --- switching ---------------------------------------------------------------------------------------


def _switch_on(context, trigger: str = "") -> bool:
    t0 = time.perf_counter()
    view_layer = context.view_layer
    instancers = _link_instancers(view_layer)
    if not instancers:
        _log(f"not simplified ({trigger}): no visible links")
        return False
    if (_State.maybe_changed and _needs_sync(view_layer)) or any(
        wanted and storey not in shell.objects
        for shell in _State.shells.values()
        for storey, wanted in shell.wanted.items()
    ):
        _sync(context)
    by_lib = {s.lib_ptr: s for s in _State.shells.values()}
    excluded = _excluded_libraries()
    to_hide, not_ready = [], []
    for inst in instancers:
        lib = _instancer_library(inst)
        if lib and (lib.as_pointer() in by_lib or lib.as_pointer() in excluded):
            to_hide.append(inst)
        else:
            not_ready.append(_short(inst.name))
    shell_col = _shell_collection()
    pieces = [
        obj
        for shell in _State.shells.values()
        for storey, name in shell.objects.items()
        if shell.wanted.get(storey) and (obj := _find(name, shell_col))
    ]
    hides_excluded = any((lib := _instancer_library(i)) and lib.as_pointer() in excluded for i in to_hide)
    if not to_hide or (not pieces and not hides_excluded):
        why = "simplified models not ready yet" if not to_hide else "nothing to show and no link excluded"
        _log(f"not simplified ({trigger}): {why}" + (f"; still being made: {not_ready}" if not_ready else ""))
        return False
    _State.hidden_by_us = []
    # hide_set deselects: a selected link handle is selected again when the full model is back.
    _State.reselect = [inst.name for inst in to_hide if inst.select_get(view_layer=view_layer)]
    _State.hidden_before = frozenset(inst.name for inst in to_hide if _hidden_by_others(inst))
    for inst in to_hide:
        inst.hide_set(True, view_layer=view_layer)
        _State.hidden_by_us.append(inst.name)
    _State.selection_after = frozenset(o.name for o in view_layer.objects.selected) if _State.reselect else frozenset()
    # Blender may store an undo step (or an autosave) while simplified, e.g. when a clip plane arrow is
    # released. Recording what we hid in that same state lets undo/recovery show the links again (_recover).
    context.scene[HIDDEN_PROP] = list(_State.hidden_by_us)
    for obj in pieces:
        if view_layer.objects.get(obj.name):
            obj.hide_set(False, view_layer=view_layer)
    _State.shell_on = True
    _settle(context)
    _State.switched_on_at = time.perf_counter()
    _log(
        f"SIMPLIFIED ({trigger}): {len(to_hide)} link view(s) hidden, {len(pieces)} storey object(s) shown, "
        f"switch took {(_State.switched_on_at - t0) * 1000:.0f} ms"
        + (f"; kept full because their simplified model is not ready: {not_ready}" if not_ready else "")
    )
    return True


def _hold_cut_fill() -> None:
    """Clipping plane cut fills are made from what is drawn, so one made while simplified misses the hidden
    links (released clip plane arrows schedule one 0.3 s later, during the hold). While simplified, a pending
    fill is put off; when the full model is back it is made (Clipping Plane Fill, clipping_plane_fill.py)."""
    try:
        from bonsai.bim.module.project import clipping_plane_fill

        if _State.shell_on:
            if bpy.app.timers.is_registered(clipping_plane_fill._on_timer):
                clipping_plane_fill.cancel_scheduled_regenerate()
                _State.fill_stale = True
        elif _State.fill_stale:
            _State.fill_stale = False
            props = tool.Project.get_project_props()
            if props.clipping_plane_fill and props.clipping_planes:
                clipping_plane_fill.schedule_regenerate()
                _log("cut fill put off while simplified: made again from the full model")
    except Exception:
        _log(f"could not put off the cut fill:\n{traceback.format_exc()}")


def switch_off(context=None, reason: str = "", settle: bool = True) -> None:
    """Show the real links again. Safe to call any time."""
    if not _State.shell_on:
        return
    t0 = time.perf_counter()
    context = context or bpy.context
    view_layer = context.view_layer
    # The selection is restored only if the user did not select something else meanwhile.
    reselect = bool(_State.reselect) and _State.selection_after == frozenset(
        o.name for o in view_layer.objects.selected
    )
    kept_hidden = []
    for name in _State.hidden_by_us:
        if obj := view_layer.objects.get(name):  # the view layer holds ~40 objects, the file ~25,000
            if name not in _State.hidden_before and _hidden_by_others(obj):
                kept_hidden.append(_short(name))  # the user hid this link meanwhile (Links panel, isolation)
                continue
            obj.hide_set(False, view_layer=view_layer)
            if reselect and name in _State.reselect:
                obj.select_set(True, view_layer=view_layer)
    for obj in _shell_objects():
        if view_layer.objects.get(obj.name):
            obj.hide_set(True, view_layer=view_layer)
    restored = len(_State.hidden_by_us) - len(kept_hidden)
    _State.hidden_by_us = []
    _State.reselect = []
    _State.hidden_before = frozenset()
    _State.shell_on = False
    if HIDDEN_PROP in context.scene:
        del context.scene[HIDDEN_PROP]
    if settle:
        _settle(context)
    _State.switched_off_at = time.perf_counter()
    held = _State.switched_off_at - _State.switched_on_at if _State.switched_on_at else 0.0
    _log(
        f"FULL MODEL back ({reason or 'view stopped'}): {restored} link view(s) shown after {held:.2f} s "
        f"simplified, switch took {(_State.switched_off_at - t0) * 1000:.0f} ms"
        + (f"; kept hidden because they were hidden meanwhile: {kept_hidden}" if kept_hidden else "")
    )
    _hold_cut_fill()  # a cut fill due while simplified is made now, from the full model


def _tick() -> Optional[float]:
    """Timer: does the switching outside of drawing."""
    try:
        enabled, _ = _prefs()
        context = bpy.context
        if not enabled or context.view_layer is None:
            switch_off(reason="turned off in Preferences")
            _State.switch_requested = False
            _State.timer_running = False
            return None
        if _State.shell_on:
            _hold_cut_fill()
            # Stay simplified until the view has been still for the hold time (Martin 2026-12-14: "a cooldown
            # [...] otherwise we have jumping back and forth hanging up the view"; 5 s first, then 3 s, 2 s, 1 s).
            if _navigating() or time.perf_counter() - _State.last_move <= _hold_s():
                return 0.05
            switch_off(context)
        if _State.switch_requested:
            _State.switch_requested = False
            if time.perf_counter() - _State.last_move < RECENT_S and _switch_on(context, "slow frames while moving"):
                return 0.05
        _State.timer_running = False
        return None
    except Exception:
        # A navigation aid must never get in the way: restore the real model and stop.
        _log_error("the switching timer")
        _State.shell_on and switch_off(reason="after an error", settle=False)
        _State.timer_running = False
        raise


def _ensure_timer(delay: float = 0.0) -> None:
    if not _State.timer_running:
        _State.timer_running = True
        bpy.app.timers.register(_tick, first_interval=delay)


def _active_clip_plane(context) -> bool:
    obj = context.object
    if not obj or not obj.name.startswith("ClippingPlane"):
        return False
    return any(sp.obj == obj for sp in tool.Project.get_project_props().clipping_planes)


def _clip_dragging() -> bool:
    """A clipping plane's arrow is being dragged (Martin 2026-12-13: simplify while dragging clip planes too)."""
    wm = bpy.context.window_manager
    running = bool(wm) and any(
        op is not None and op.bl_idname == CLIP_DRAG_OPERATOR for win in wm.windows for op in win.modal_operators
    )
    return running and _active_clip_plane(bpy.context)


def _clip_arrow_under_mouse() -> bool:
    from bonsai.bim.module.project.gizmo import ClippingPlane

    alive = []
    for group in ClippingPlane.instances:
        try:
            if group.gizmo.is_highlight:
                return True
            alive.append(group)
        except (ReferenceError, AttributeError):
            continue  # the gizmo group was freed (3D view closed, file loaded)
    ClippingPlane.instances[:] = alive
    return False


def _navigating() -> bool:
    wm = bpy.context.window_manager
    if bool(wm) and any(
        op is not None and op.bl_idname in NAV_OPERATORS for win in wm.windows for op in win.modal_operators
    ):
        return True
    return _clip_dragging()


_MOUSE_BUTTONS = frozenset(("LEFTMOUSE", "MIDDLEMOUSE", "RIGHTMOUSE", "BUTTON4MOUSE", "BUTTON5MOUSE"))
_NAV_IDNAMES = frozenset(("view3d.rotate", "view3d.move", "view3d.zoom", "view3d.dolly"))


def _read_triggers() -> frozenset:
    """Mouse buttons (with modifiers) that start mouse-held navigation in the user's own keymap."""
    triggers = set()
    keyconfig = bpy.context.window_manager.keyconfigs.user
    for name in ("3D View", "3D View Generic"):
        keymap = keyconfig.keymaps.get(name) if keyconfig else None
        for item in keymap.keymap_items if keymap else ():
            if item.active and item.idname in _NAV_IDNAMES and item.type in _MOUSE_BUTTONS:
                if item.any:
                    for mods in range(16):
                        triggers.add((item.type, *(bool(mods & b) for b in (1, 2, 4, 8))))
                else:
                    triggers.add((item.type, item.shift_ui, item.ctrl_ui, item.alt_ui, item.oskey_ui))
    # A plain left click must never trigger: that is how the user selects.
    triggers.discard(("LEFTMOUSE", False, False, False, False))
    return frozenset(triggers)


def _view3d_under_mouse(context, event) -> bool:
    screen = context.window.screen if context.window else None
    for area in screen.areas if screen else ():
        if area.type != "VIEW_3D":
            continue
        for region in area.regions:
            if (
                region.type == "WINDOW"
                and region.x <= event.mouse_x < region.x + region.width
                and region.y <= event.mouse_y < region.y + region.height
            ):
                return True
    return False


class BIM_OT_nav_simplify_listener(bpy.types.Operator):
    """Sees a navigation press before Blender's own navigation starts, and switches to the simplified links
    first. Blender's Auto Depth (orbit around the point under the mouse) then reads the depth of the
    simplified model, a few ms, instead of redrawing the full model (about 250 ms on the test laptop).
    Only events are watched; every event passes on unchanged."""

    bl_idname = "bim.nav_simplify_listener"
    bl_label = "Simplify Links While Navigating (listener)"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        self.started = time.perf_counter()
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if not _State.watching or time.perf_counter() - self.started > LISTENER_S:
            _State.listener_restart_at = time.perf_counter() + 0.2  # room for a pending autosave
            return {"FINISHED", "PASS_THROUGH"}
        if (
            event.value == "PRESS"
            and _State.slow
            and not _State.shell_on
            and (
                (event.type, event.shift, event.ctrl, event.alt, event.oskey) in _State.triggers
                or (event.type == "LEFTMOUSE" and _active_clip_plane(context) and _clip_arrow_under_mouse())
            )
        ):
            try:
                if _prefs()[0] and _view3d_under_mouse(context, event):
                    _State.last_move = time.perf_counter()
                    clip = event.type == "LEFTMOUSE"
                    if _switch_on(context, "clip plane arrow pressed" if clip else f"{event.type} pressed"):
                        context.evaluated_depsgraph_get()  # evaluated now, before Blender's navigation reads depth
                        _ensure_timer(0.05)
            except Exception:
                _log_error("the navigation press listener")
                _State.shell_on and switch_off(context, "after an error", settle=False)
        return {"PASS_THROUGH"}


def _ensure_listeners() -> None:
    if time.perf_counter() < _State.listener_restart_at:
        return
    wm = bpy.context.window_manager
    for win in wm.windows if wm else ():
        if any(op is not None and op.bl_idname == "BIM_OT_nav_simplify_listener" for op in win.modal_operators):
            continue
        area = next((a for a in win.screen.areas if a.type == "VIEW_3D"), None)
        if area is None:
            continue
        region = next((r for r in area.regions if r.type == "WINDOW"), None)
        with bpy.context.temp_override(window=win, area=area, region=region):
            bpy.ops.bim.nav_simplify_listener("INVOKE_DEFAULT")


def _watch() -> Optional[float]:
    """Persistent timer: switches to the simplified model the moment a navigation button is pressed (once the
    model is known to be slow), and keeps the simplified model current while the user is idle."""
    if not _State.watching:
        return None
    try:
        enabled, _ = _prefs()
        context = bpy.context
        if not enabled or context.view_layer is None:
            return 0.25
        now = time.perf_counter()
        _poll_job()
        if now >= _State.next_ensure and not _State.shell_on and not _navigating():
            _State.next_ensure = now + ENSURE_S
            _ensure_shells()
        if _State.slow:
            if not _State.triggers:
                _State.triggers = _read_triggers()
                _log(f"navigation buttons read from the keymap: {sorted(_State.triggers)}")
            _ensure_listeners()
        if _navigating():
            _State.last_move = now
            what = "clip plane drag" if _clip_dragging() else "navigation running"
            if _State.slow and not _State.shell_on and _switch_on(context, what):
                _ensure_timer(0.05)
            return WATCH_S
        # Idle means no navigation AND no scene changes: a G/R/S move changes the scene on every step, and
        # checking the links after each step (30-100 ms on B311) made a clip plane G-move hesitate
        # (Martin 2026-12-15). Now the check waits until the move has been over for IDLE_CHECK_S.
        quiet = now - _State.last_change
        if (
            not _State.slow
            and not _State.shell_on
            and now - _State.last_move > MEASURE_IDLE_S
            and quiet > MEASURE_IDLE_S
        ):
            _measure_at_idle(context)
        if (
            _State.maybe_changed
            and not _State.shell_on
            and now - _State.last_move > IDLE_CHECK_S
            and quiet > IDLE_CHECK_S
            and (_State.slow or _shell_objects())
            and _State.shells
        ):
            # Ready before the next navigation: mirror what the links show now (no extraction, data in memory).
            # A slow model gets its storey objects here, hidden, so the first orbit does not wait for them.
            if _needs_sync(context.view_layer):
                _sync(context)
                _settle(context)
        return WATCH_S if _State.slow else 0.25
    except Exception:
        _log_error("the watch timer")
        _State.shell_on and switch_off(reason="after an error", settle=False)
        return 0.25


def _loaded_key() -> tuple:
    try:
        return tuple(sorted(link.filepath for link in tool.Project.get_project_props().links if link.is_loaded))
    except Exception:
        return ()


def _biggest_view3d():
    best = None
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type != "VIEW_3D":
                continue
            for region in area.regions:
                if region.type == "WINDOW" and (best is None or region.width * region.height > best[3]):
                    best = (win, area, region, region.width * region.height)
    return best


def _measure_at_idle(context) -> None:
    """Time one full-model frame while the user is idle, so a slow model is simplified from the very first
    orbit (Martin 2026-12-14). Before, the first orbit after opening ran at full detail until two slow frames
    had been seen. Runs once per set of loaded links; costs one extra redraw (~0.3-0.8 s for B311 on the Linux
    laptop, a few ms on a fast PC)."""
    key = _loaded_key()
    if key == _State.measured_key:
        return
    now = time.perf_counter()
    if key != _State.seen_key:
        _State.seen_key, _State.seen_since = key, now
        return
    if now - _State.seen_since < MEASURE_IDLE_S:
        return
    _State.measured_key = key
    if not key or not _link_instancers(context.view_layer):
        return
    found = _biggest_view3d()
    if found is None:
        return
    win, area, region, _ = found
    _, threshold = _prefs()
    # Timed once: Blender's own first draw of the links (the expensive GPU upload) happened during the wait
    # above. Should a fast PC still be taken for slow, three fast full-model frames end simplifying again.
    t = time.perf_counter()
    with context.temp_override(window=win, area=area, region=region):
        bpy.ops.wm.redraw_timer(type="DRAW", iterations=1)
    frame = time.perf_counter() - t
    timed = f"{frame * 1000:.0f}"
    if frame > threshold:
        _State.slow = True
        _log(
            f"model is SLOW: full-model frame took {timed} ms while idle (threshold {threshold * 1000:.0f} ms); "
            "links will be simplified from the first orbit"
        )
    else:
        _log(f"model is fast enough: full-model frame took {timed} ms while idle; no simplifying")


def _on_draw() -> None:
    """3D-view draw handler: notices navigation and times its frames. Never changes data itself."""
    region, rv3d = bpy.context.region, bpy.context.region_data
    if region is None or rv3d is None:
        return
    key = region.as_pointer()
    now = time.perf_counter()
    view = tuple(map(tuple, rv3d.view_matrix))
    previous_view, previous_draw = _State.last_view.get(key), _State.last_draw.get(key)
    _State.last_view[key], _State.last_draw[key] = view, now
    if _State.switched_off_at is not None and not _State.shell_on:
        # First frame after switching back is a full-model frame: if those are fast, stop simplifying.
        full_frame = now - _State.switched_off_at
        _State.switched_off_at = None
        enabled, threshold = _prefs()
        if full_frame < threshold:
            _State.fast_run += 1
            if _State.fast_run >= 3 and _State.slow:
                _State.slow = False
                _log(
                    f"model is FAST again: first full frame after switching back took {full_frame * 1000:.0f} ms "
                    f"(threshold {threshold * 1000:.0f} ms), 3 times in a row; no more simplifying until slow again"
                )
        else:
            _State.fast_run = 0
    if previous_view is None or (view == previous_view and not _clip_dragging()):
        return
    _State.last_move = now
    if _State.shell_on:
        return
    enabled, threshold = _prefs()
    if not enabled:
        return
    gap = now - previous_draw
    if gap < MAX_GAP_S:  # consecutive navigation frames: gap is the full-model frame time
        if gap > threshold:
            _State.slow_run, _State.fast_run = _State.slow_run + 1, 0
            if _State.slow_run >= 2 and not _State.slow:
                _State.slow = True
                _log(
                    f"model is SLOW: 2 navigation frames in a row over {threshold * 1000:.0f} ms "
                    f"(last {gap * 1000:.0f} ms); links will be simplified while moving"
                )
        else:
            _State.slow_run, _State.fast_run = 0, _State.fast_run + 1
            if _State.fast_run >= 3 and _State.slow:
                _State.slow = False  # the model is fast now (fewer links shown, simpler view)
                _log(
                    f"model is FAST again: 3 navigation frames under {threshold * 1000:.0f} ms (last {gap * 1000:.0f} ms)"
                )
    if _State.slow:
        _State.switch_requested = True
        _ensure_timer()


# --- file handling -----------------------------------------------------------------------------------


def mark_changed() -> None:
    """Called when a link's setting changes, so the simplified copies are rebuilt before the next orbit."""
    _State.maybe_changed = True
    _State.sig = None  # the next idle check runs in full


class BIM_OT_toggle_link_nav_shell(bpy.types.Operator):
    bl_idname = "bim.toggle_link_nav_shell"
    bl_label = "Walls, Roofs and Floors While Navigating"
    bl_description = (
        "Only matters when orbiting is slow and links are simplified while navigating.\n"
        "On: this link keeps its walls, roofs and floors while the view moves.\n"
        "Off: the whole link hides while the view moves.\n"
        "With two or more links checked, changes all checked links"
    )
    bl_options = {"REGISTER", "UNDO"}

    link_index: bpy.props.IntProperty(name="Link Index", default=-1)

    def execute(self, context):
        props = tool.Project.get_project_props()
        if self.link_index < 0:  # bulk: every checked link follows the first one
            links = [l for l in props.links if l.selected]
        elif self.link_index < len(props.links):
            links = [props.links[self.link_index]]
        else:
            self.report({"ERROR"}, "Invalid link index")
            return {"CANCELLED"}
        if not links:
            self.report({"ERROR"}, "No links checked")
            return {"CANCELLED"}
        value = not links[0].nav_show_shell
        for link in links:
            link.nav_show_shell = value
        state = "keeps walls, roofs and floors" if value else "EXCLUDED, hides completely"
        _log(f"Links list: {', '.join(l.filepath for l in links)} now {state} while moving (no rebuild)")
        mark_changed()
        return {"FINISHED"}


@persistent
def save_pre(*_) -> None:
    """Files keep the storey objects, but empty: a few KB, and reused when the file opens. Removing them
    before each save and making them again afterwards cost ~4.3 s per save on B311 (Linux laptop); emptying
    and refilling costs ~0.4 s (Martin chose this 2026-12-14). Plain Bonsai shows them as an empty hidden
    collection; this fork reuses or removes them when the file opens."""
    switch_off(reason="saving", settle=False)
    emptied = 0
    for obj in _shell_objects():
        if obj.data is not None and TAG in obj.data and obj.data.users == 1 and len(obj.data.vertices):
            obj.data.clear_geometry()
            emptied += 1
    for shell in _State.shells.values():
        shell.applied.clear()  # refilled at the next check, a second after the save
    _State.maybe_changed = True
    _State.sig = None  # the next idle check runs in full
    if emptied:
        _log(f"emptied {emptied} simplified storey object(s) for saving; they are refilled after the save")


@persistent
def load_post(*_) -> None:
    _State.shell_on = False
    _State.hidden_by_us = []
    _State.slow = False
    _State.slow_run = _State.fast_run = 0
    _State.switch_requested = False
    _State.last_view.clear()
    _State.last_draw.clear()
    _State.switched_off_at = None
    _State.triggers = frozenset()  # keymaps may differ; the listeners died with the old file
    _State.shells.clear()  # the old file's library data is gone; the sidecars are read again (fast)
    _State.failed.clear()
    _State.damaged.clear()
    _State.link_libs_key, _State.link_libs = None, {}  # new library data; never compare old addresses
    _State.reselect, _State.hidden_before, _State.fill_stale = [], frozenset(), False
    _State.next_ensure = 0.0
    _State.measured_key = _State.seen_key = None
    _recover(bpy.context)
    # Templates belong to the shells just cleared. A real file open has none (they are never saved), so this
    # only matters when load_post runs again in the same file.
    for me in [m for m in bpy.data.meshes if TAG in m and TEMPLATE_TAG in m and m.library is None and not m.users]:
        bpy.data.meshes.remove(me)
    if not bpy.app.background:  # the link cache workers are background Blenders too: keep their output short
        _log("file opened: simplified models are loaded from their sidecar files, or made in the background")


@persistent
def undo_redo_post(*_) -> None:
    # Undo brings back the objects and visibility of an earlier state, possibly one stored while simplified.
    # The objects are reused (refilled at the next check); making them again would cost ~3 s on B311.
    _recover(bpy.context)
    for shell in _State.shells.values():
        shell.objects.clear()
        shell.applied.clear()
        _adopt(shell)


@persistent
def depsgraph_update_post(scene=None, depsgraph=None) -> None:
    if not _State.muted:
        now = time.perf_counter()
        # A burst (G/R/S move, one update per step) is looked through for its first few updates only, then the
        # next idle check runs in full as before 2026-12-16: looking costs ~2-4 ms per update on B311, which
        # every move step would otherwise pay (review 2026-12-16), while a full check after a move costs ~55 ms once.
        _State.burst = _State.burst + 1 if now - _State.last_change < BURST_S else 1
        _State.maybe_changed = True  # cheap: the check against the links happens later, when idle
        _State.last_change = now
        if _State.sig is not None and (_State.burst > BURST_SCAN or _touches_link_data(depsgraph)):
            _State.sig = None  # a link's own data may have changed: the idle check runs in full


def _recover(context) -> None:
    """After undo or opening a file: shows link views that were hidden by a simplified view stored in that
    state (undo step or autosave while simplified), and hides our storey objects. Our own state starts over."""
    _State.shell_on = False
    _State.hidden_by_us = []
    _State.maybe_changed = True
    _State.sig = None  # the next idle check runs in full
    scene, view_layer = context.scene, context.view_layer
    if scene is None or view_layer is None:
        return
    names = list(scene.get(HIDDEN_PROP, []))
    if names:
        del scene[HIDDEN_PROP]
        shown = 0
        for name in names:
            if (obj := view_layer.objects.get(str(name))) and obj.hide_get(view_layer=view_layer):
                obj.hide_set(False, view_layer=view_layer)
                shown += 1
        _log(f"showed {shown} link view(s) again that a simplified view had hidden in the restored state")
    for obj in _shell_objects():
        if view_layer.objects.get(obj.name) and not obj.hide_get(view_layer=view_layer):
            obj.hide_set(True, view_layer=view_layer)
    _hold_cut_fill()  # undone while a cut fill was put off: make it now, from the full model


def _settle(context) -> None:
    """Let Blender process our own hiding/showing right away, while its change notices are ignored.
    Without this, every switch back was followed by a needless check of all links (~60-130 ms on B311).
    The evaluation would happen at the next redraw anyway, so this moves the cost, it does not add it.
    A change the user made before the switch is still pending in maybe_changed and is not lost."""
    _State.muted = True
    try:
        context.evaluated_depsgraph_get()
    except Exception:
        pass  # no depsgraph in this context: the notices then simply arrive later and cause one extra check
    finally:
        _State.muted = False


class BIM_PT_simplified_geometry(bpy.types.Panel):
    """fork 2026-12-18 (Martin: "i need buttons"): the Simplify Links While Navigating settings, which otherwise
    only exist in Preferences > Add-ons > Bonsai. Same preference values: a change here applies to every file."""

    bl_label = "Simplified Geometry"
    bl_idname = "BIM_PT_simplified_geometry"
    bl_options = {"DEFAULT_CLOSED"}
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "scene"
    bl_parent_id = "BIM_PT_tab_project_setup"

    def draw(self, context):
        layout = self.layout
        prefs = tool.Blender.get_addon_preferences()
        layout.prop(prefs, "nav_simplify_links", text="Simplify Links While Navigating")
        col = layout.column(align=True)
        col.active = prefs.nav_simplify_links
        col.prop(prefs, "nav_simplify_threshold_ms", text="Slower Than (ms)")
        col.prop(prefs, "nav_simplify_hold_s", text="Stay (s)")
        col = layout.column(align=True)
        col.scale_y = 0.8
        col.label(text="Links: only walls, roofs, floors", icon="INFO")
        col.label(text="while moving, if frames are slow.", icon="BLANK1")
        col.label(text="Per link: icon in the Links list.", icon="BLANK1")
        col.label(text="Applies to all files.", icon="BLANK1")


def register() -> None:
    bpy.utils.register_class(BIM_OT_nav_simplify_listener)
    bpy.utils.register_class(BIM_OT_toggle_link_nav_shell)
    bpy.utils.register_class(BIM_PT_simplified_geometry)  # fork 2026-12-18
    bpy.app.handlers.save_pre.insert(0, save_pre)  # before other save handlers read link visibility
    bpy.app.handlers.load_post.append(load_post)
    bpy.app.handlers.undo_post.append(undo_redo_post)
    bpy.app.handlers.redo_post.append(undo_redo_post)
    if not bpy.app.background and _State.handler is None:
        _State.handler = bpy.types.SpaceView3D.draw_handler_add(_on_draw, (), "WINDOW", "POST_PIXEL")
        bpy.app.handlers.depsgraph_update_post.append(depsgraph_update_post)
        _State.watching = True
        bpy.app.timers.register(_watch, first_interval=1.0, persistent=True)


def is_quitting() -> bool:
    """Blender disables the add-ons when it ends, after it has let go of parts of the file. Reading the model then
    crashes it, and it can stand there instead of closing (2026-12-29, quit while the links were simplified)."""
    frame = sys._getframe()
    while frame is not None:
        if frame.f_code.co_name == "_on_exit":
            return True
        frame = frame.f_back
    return False


def unregister() -> None:
    try:
        if not is_quitting():
            switch_off(settle=False)
            remove_all()
    except Exception:
        pass
    if _State.handler is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_State.handler, "WINDOW")
        _State.handler = None
    for handlers, fn in (
        (bpy.app.handlers.save_pre, save_pre),
        (bpy.app.handlers.load_post, load_post),
        (bpy.app.handlers.undo_post, undo_redo_post),
        (bpy.app.handlers.redo_post, undo_redo_post),
    ):
        if fn in handlers:
            handlers.remove(fn)
    if bpy.app.timers.is_registered(_tick):
        bpy.app.timers.unregister(_tick)
    _State.watching = False  # running listeners see this and finish on their next event
    if bpy.app.timers.is_registered(_watch):
        bpy.app.timers.unregister(_watch)
    if depsgraph_update_post in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(depsgraph_update_post)
    for cls in (BIM_PT_simplified_geometry, BIM_OT_toggle_link_nav_shell, BIM_OT_nav_simplify_listener):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
