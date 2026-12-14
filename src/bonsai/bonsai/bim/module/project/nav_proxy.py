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

How it is drawn: one local mesh object per visible link instancer (the link handle, or a link isolation
instancer), holding copies of the triangles of its IfcWall*, IfcCurtainWall, IfcRoof and IfcSlab*
elements with the link's materials, in a "BBIM Navigation Shell" collection. Classes come from each link's
element database (chunk["db"]). Ordinary objects mean Blender's own drawing handles lighting, clipping
planes and X-ray on every platform. The switch uses view-layer visibility (hide_set), which keeps the full
model's GPU buffers loaded, so switching is quick both ways; hide_viewport would drop them (1.5-2.7 s).

Visibility: the copies follow what is visible in the links. A chunk hidden with hide_viewport, a hidden
collection inside a link (storeys) and elements hidden with the link Mask modifier (``hidden_indices``)
are left out. Instancers the user had already hidden are left alone. The copies are rebuilt whenever that
changes (about 0.2 s for the test file).

Never saved: the copies are removed before every save and on load, and the instancers are restored first,
so a file never contains them or a hidden link.
"""

from __future__ import annotations

import os
import sqlite3
import time
import traceback
from typing import Optional

import bpy
import numpy as np
from bpy.app.handlers import persistent
from mathutils import Matrix

import bonsai.tool as tool

TAG = "bbim_nav_proxy"
COLLECTION_NAME = "BBIM Navigation Shell"
STOP_S = 0.35  # the real model returns this long after the view stopped moving
MAX_GAP_S = 1.0  # two draws further apart than this are not consecutive navigation frames
WATCH_S = 0.02  # how often to look for a pressed navigation button once the model is known to be slow
LISTENER_S = 30.0  # the press listener ends and restarts this often, so Blender's autosave can run in between
IDLE_CHECK_S = 1.0  # after this long without navigation, re-check (and if needed rebuild) the simplified model
# Mouse-held view navigation. Seeing one of these running means a button is pressed, before the view moves,
# so the simplified model can be shown for the very first frame (Martin 2026-12-13: the hitch at the
# start of every small adjustment was the annoying part). Walk/fly and wheel zoom use frame timing instead.
CLIP_DRAG_OPERATOR = "GIZMOGROUP_OT_gizmo_tweak"  # a gizmo drag; counts only when the active object is a clip plane
NAV_OPERATORS = frozenset(
    ("VIEW3D_OT_rotate", "VIEW3D_OT_move", "VIEW3D_OT_zoom", "VIEW3D_OT_dolly", "VIEW3D_OT_view_roll")
)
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
    switched_off_at: Optional[float] = None  # to time the first full-model frame after switching back
    maybe_changed = True  # something changed since the simplified model was last checked against the links
    watching = False
    triggers: frozenset = frozenset()  # (event type, shift, ctrl, alt, oskey) of mouse-held navigation
    listener_restart_at = 0.0
    switch_requested = False
    switched_on_at = 0.0
    timer_running = False
    shell_guids: dict[str, tuple[float, frozenset]] = {}  # element database -> (mtime, GlobalIds kept)
    built_signature: Optional[tuple] = None


def _prefs():
    prefs = tool.Blender.get_addon_preferences()
    return getattr(prefs, "nav_simplify_links", True), getattr(prefs, "nav_simplify_threshold_ms", 66.0) / 1000.0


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


def _excluded_libraries() -> frozenset:
    """Libraries of links whose "walls, roofs and floors while navigating" icon is off in the Links list:
    no copy is made of them, so they hide completely while the view moves (Martin 2026-12-14)."""
    try:
        props = tool.Project.get_project_props()
        return frozenset(
            col.library.as_pointer()
            for link in props.links
            if link.is_loaded
            and not link.nav_show_shell
            and (handle := tool.Project.get_link_empty_handle(link))
            and (col := handle.instance_collection)
            and col.library
        )
    except Exception:
        return frozenset()  # no project or a link without handle: exclude nothing rather than fail a draw


def _signature(instancers: list[bpy.types.Object]) -> tuple:
    """Changes whenever what the links show changes, so the copies are rebuilt to match."""
    parts = [_excluded_libraries()]
    for inst in instancers:
        chunks = tuple(
            (c.as_pointer(), tuple(sorted(_hidden_elements(c)))) for c in _visible_chunks(inst.instance_collection)
        )
        parts.append((inst.name, inst.instance_collection.as_pointer(), tuple(map(tuple, inst.matrix_world)), chunks))
    return tuple(parts)


def _shell_guids(db: str) -> frozenset:
    """GlobalIds of the walls, roofs and slabs in a link's element database (cached until the file changes)."""
    try:
        mtime = os.path.getmtime(db)
    except OSError:
        return frozenset()
    known = _State.shell_guids.get(db)
    if known and known[0] == mtime:
        return known[1]
    t0 = time.perf_counter()
    try:
        con = sqlite3.connect(db)
        try:
            marks = ",".join("?" * len(SHELL_CLASSES))
            rows = con.execute(f"SELECT global_id FROM elements WHERE ifc_class IN ({marks})", SHELL_CLASSES)
            guids = frozenset(r[0] for r in rows)
        finally:
            con.close()
    except sqlite3.Error as e:
        _log(f"  could not read element database {db}: {e}")
        guids = frozenset()
    _State.shell_guids[db] = (mtime, guids)
    _log(
        f"  read element database {os.path.basename(db)}: {len(guids)} walls/roofs/floors "
        f"in {(time.perf_counter() - t0) * 1000:.0f} ms"
    )
    return guids


# --- the shell objects -------------------------------------------------------------------------------


def _chunk_shell(chunk: bpy.types.Object, keep: frozenset, materials: dict, stats: Optional[dict] = None):
    """Triangles of the kept elements of one chunk, in the instance's coordinates, plus a material index per
    triangle into `materials` (which grows as new materials are met). None when the chunk has none."""
    guids = list(chunk["guids"])
    hidden = _hidden_elements(chunk)
    selected = [i for i, g in enumerate(guids) if g in keep and i not in hidden]
    if stats is not None:
        stats["elements"] += len(guids)
        stats["kept"] += len(selected)
        stats["hidden"] += sum(1 for i, g in enumerate(guids) if g in keep and i in hidden)
    if not selected:
        return None
    me = chunk.data
    nf, nl = len(me.polygons), len(me.loops)
    if stats is not None:
        stats["chunk_tris"] += nf
    if nl != 3 * nf:
        _log(f"  chunk {chunk.name} skipped: not triangulated ({nf} faces, {nl} corners)")
        return None  # baked link chunks are triangulated; anything else is not a link chunk we know
    ends = np.minimum(np.asarray(chunk["guid_ids"], np.int64), nf)
    starts = np.concatenate(([0], ends[:-1]))
    ranges = [np.arange(starts[i], ends[i]) for i in selected if i < len(ends) and ends[i] > starts[i]]
    if not ranges:
        return None
    faces = np.concatenate(ranges)
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.attributes["position"].data.foreach_get("vector", co)
    corner_vert = np.empty(nl, np.int32)
    me.attributes[".corner_vert"].data.foreach_get("value", corner_vert)
    face_mat = np.zeros(nf, np.int32)
    if "material_index" in me.attributes:
        me.attributes["material_index"].data.foreach_get("value", face_mat)
    slots = [materials.setdefault(s.material, len(materials)) for s in chunk.material_slots if s.material]
    lut = np.array(slots or [materials.setdefault(None, len(materials))], np.int32)
    tris = corner_vert.reshape(-1, 3)[faces]
    used, local = np.unique(tris, return_inverse=True)
    points = co.reshape(-1, 3)[used]
    if not chunk.matrix_world.is_identity:
        m = np.array(chunk.matrix_world, np.float32)
        points = points @ m[:3, :3].T + m[:3, 3]
    return points, local.reshape(-1, 3).astype(np.int32), lut[np.minimum(face_mat[faces], len(lut) - 1)]


def _shell_mesh(name: str, parts: list, materials: dict) -> bpy.types.Mesh:
    offsets = np.cumsum([0] + [len(p) for p, _, _ in parts])
    points = np.concatenate([p for p, _, _ in parts])
    tris = np.concatenate([t + offsets[i] for i, (_, t, _) in enumerate(parts)])
    mats = np.concatenate([m for _, _, m in parts])
    me = bpy.data.meshes.new(name)
    me[TAG] = True
    me.vertices.add(len(points))
    me.attributes["position"].data.foreach_set("vector", points.astype(np.float32).ravel())
    me.loops.add(tris.size)
    me.polygons.add(len(tris))
    me.polygons.foreach_set("loop_start", np.arange(0, tris.size, 3, dtype=np.int32))
    me.attributes[".corner_vert"].data.foreach_set("value", tris.ravel())
    # Flat shading like the real links (Martin 2026-12-13: smooth shading made walls look rounded).
    me.attributes.new("sharp_face", "BOOLEAN", "FACE").data.foreach_set("value", np.ones(len(tris), bool))
    me.update(calc_edges=True)
    for material in sorted(materials, key=materials.get):
        me.materials.append(material)
    if len(materials) > 1:
        me.attributes.new("material_index", "INT", "FACE").data.foreach_set("value", mats)
    return me


def _collection(scene: bpy.types.Scene) -> bpy.types.Collection:
    col = bpy.data.collections.get(COLLECTION_NAME)
    if col is None or col.library or TAG not in col:
        col = bpy.data.collections.new(COLLECTION_NAME)
        col[TAG] = True
        col.hide_select = True
    if col.name not in scene.collection.children:
        scene.collection.children.link(col)
    return col


def _build(
    scene: bpy.types.Scene, view_layer: bpy.types.ViewLayer, instancers: list[bpy.types.Object], reason: str = ""
) -> None:
    t_start = time.perf_counter()
    _log(f"BUILD started ({reason or 'no reason given'}): {len(instancers)} visible link(s)")
    remove_all(quiet=True)
    col = _collection(scene)
    excluded = _excluded_libraries()
    total_tris = total_verts = made = 0
    for inst in instancers:
        t_link = time.perf_counter()
        name = _short(inst.name)
        parts, materials = [], {}
        stats = dict(
            chunks=0, skipped_excluded=0, no_db=0, no_shell=0, bad=0, elements=0, kept=0, hidden=0, chunk_tris=0
        )
        for chunk in _visible_chunks(inst.instance_collection):
            stats["chunks"] += 1
            if chunk.library and chunk.library.as_pointer() in excluded:
                stats["skipped_excluded"] += 1
                continue  # excluded in the Links list: this link hides completely while navigating
            db = chunk.get("db")
            if not db:
                stats["no_db"] += 1
                continue
            keep = _shell_guids(db)
            if not keep:
                stats["no_shell"] += 1
                continue
            try:
                part = _chunk_shell(chunk, keep, materials, stats)
            except (KeyError, ValueError) as e:
                stats["bad"] += 1
                _log(f"  chunk {chunk.name} skipped, unusable data: {e!r}")
                continue  # a chunk without usable data
            if part is not None:
                parts.append(part)
        if stats["skipped_excluded"]:
            _log(f"  {name}: EXCLUDED in the Links list, hides completely while moving ({stats['chunks']} chunks)")
            continue
        if not parts:
            why = "no element database" if stats["no_db"] == stats["chunks"] else "no walls, roofs or floors"
            _log(f"  {name}: nothing kept ({why}; {stats['chunks']} chunks), hides completely while moving")
            continue  # nothing of this link stays visible while navigating (e.g. an MEP link)
        t_mesh = time.perf_counter()
        me = _shell_mesh(inst.name, parts, materials)
        obj = bpy.data.objects.new(f"Navigation Shell {inst.name}", me)
        obj[TAG] = True
        obj.hide_select = True
        obj.matrix_world = inst.matrix_world @ Matrix.Translation(-inst.instance_collection.instance_offset)
        col.objects.link(obj)
        obj.hide_set(True, view_layer=view_layer)
        made += 1
        total_tris += len(me.polygons)
        total_verts += len(me.vertices)
        now = time.perf_counter()
        share = 100.0 * len(me.polygons) / stats["chunk_tris"] if stats["chunk_tris"] else 0.0
        _log(
            f"  {name}: kept {stats['kept']} of {stats['elements']} elements"
            + (f" ({stats['hidden']} walls/floors skipped because hidden)" if stats["hidden"] else "")
            + f", {len(me.polygons):,} triangles ({share:.1f}% of those chunks), {len(me.vertices):,} vertices,"
            f" {len(materials)} material(s), {len(parts)} of {stats['chunks']} chunks;"
            f" copy {(t_mesh - t_link) * 1000:.0f} ms + mesh {(now - t_mesh) * 1000:.0f} ms"
        )
    _State.built_signature = _signature(instancers)
    _log(
        f"BUILD done in {(time.perf_counter() - t_start) * 1000:.0f} ms: {made} simplified link(s), "
        f"{total_tris:,} triangles, {total_verts:,} vertices"
    )


def remove_all(quiet: bool = False, reason: str = "") -> None:
    """Delete every shell object, mesh and the collection, so nothing is left in the file."""
    objs = [o for o in bpy.data.objects if TAG in o and o.library is None]
    if objs and not quiet:
        _log(f"removed {len(objs)} simplified link(s){f' ({reason})' if reason else ''}")
    for obj in objs:
        bpy.data.objects.remove(obj)
    for me in [m for m in bpy.data.meshes if TAG in m and m.library is None and not m.users]:
        bpy.data.meshes.remove(me)
    for col in [c for c in bpy.data.collections if TAG in c and c.library is None]:
        bpy.data.collections.remove(col)
    _State.built_signature = None


def _shell_objects() -> list[bpy.types.Object]:
    return [o for o in bpy.data.objects if TAG in o and o.library is None]


# --- switching ---------------------------------------------------------------------------------------


def _switch_on(context, trigger: str = "") -> bool:
    t0 = time.perf_counter()
    view_layer = context.view_layer
    instancers = _link_instancers(view_layer)
    if not instancers:
        _log(f"not simplified ({trigger}): no visible links")
        return False
    # built_signature is None until the first build and after a removal (save, load, undo), so a build that
    # made nothing (only excluded or MEP links) is not repeated on every orbit.
    if _State.built_signature is None:
        _build(context.scene, view_layer, instancers, "first orbit since the file was opened, saved or undone")
    elif _State.maybe_changed and _State.built_signature != _signature(instancers):
        _build(context.scene, view_layer, instancers, "what the links show changed")
    _State.maybe_changed = False
    shell = _shell_objects()
    if not shell:
        # No walls, roofs or floors to show. Switch anyway when a visible link is excluded in the Links list:
        # Martin chose that it always hides while navigating (2026-12-14), even if the view is then empty.
        # Without such a link, hiding everything would help no one (e.g. only MEP links shown).
        excluded = _excluded_libraries()
        if not any(
            c.library and c.library.as_pointer() in excluded
            for inst in instancers
            for c in _visible_chunks(inst.instance_collection)
        ):
            _log(f"not simplified ({trigger}): the visible links have no walls, roofs or floors and none is excluded")
            return False
    _State.hidden_by_us = []
    for inst in instancers:
        inst.hide_set(True, view_layer=view_layer)
        _State.hidden_by_us.append(inst.name)
    for obj in shell:
        obj.hide_set(False, view_layer=view_layer)
    _State.shell_on = True
    _State.switched_on_at = time.perf_counter()
    _log(
        f"SIMPLIFIED ({trigger}): {len(instancers)} link(s) hidden, {len(shell)} shown as walls/roofs/floors, "
        f"switch took {(_State.switched_on_at - t0) * 1000:.0f} ms"
    )
    return True


def switch_off(context=None, reason: str = "") -> None:
    """Show the real links again. Safe to call any time."""
    if not _State.shell_on:
        return
    t0 = time.perf_counter()
    context = context or bpy.context
    view_layer = context.view_layer
    for name in _State.hidden_by_us:
        if (obj := bpy.data.objects.get(name)) and view_layer.objects.get(name):
            obj.hide_set(False, view_layer=view_layer)
    for obj in _shell_objects():
        if view_layer.objects.get(obj.name):
            obj.hide_set(True, view_layer=view_layer)
    restored = len(_State.hidden_by_us)
    _State.hidden_by_us = []
    _State.shell_on = False
    _State.switched_off_at = time.perf_counter()
    held = _State.switched_off_at - _State.switched_on_at if _State.switched_on_at else 0.0
    _log(
        f"FULL MODEL back ({reason or 'view stopped'}): {restored} link(s) shown after {held:.2f} s simplified, "
        f"switch took {(_State.switched_off_at - t0) * 1000:.0f} ms"
    )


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
            if _navigating() or time.perf_counter() - _State.last_move <= STOP_S:
                return 0.05
            switch_off(context)
        if _State.switch_requested:
            _State.switch_requested = False
            if time.perf_counter() - _State.last_move < STOP_S and _switch_on(context, "slow frames while moving"):
                return 0.05
        _State.timer_running = False
        return None
    except Exception:
        # A navigation aid must never get in the way: restore the real model and stop.
        _log_error("the switching timer")
        _State.shell_on and switch_off(reason="after an error")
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
                _State.shell_on and switch_off(context, "after an error")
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
        if (
            _State.slow
            and _State.maybe_changed
            and not _State.shell_on
            and now - _State.last_move > IDLE_CHECK_S
            and _shell_objects()
        ):
            # Ready before the next navigation: rebuild now if what the links show has changed.
            instancers = _link_instancers(context.view_layer)
            if instancers and _State.built_signature != _signature(instancers):
                _build(context.scene, context.view_layer, instancers, "what the links show changed, rebuilt while idle")
            _State.maybe_changed = False
        return WATCH_S if _State.slow else 0.25
    except Exception:
        _log_error("the watch timer")
        _State.shell_on and switch_off(reason="after an error")
        return 0.25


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


class BIM_OT_toggle_link_nav_shell(bpy.types.Operator):
    bl_idname = "bim.toggle_link_nav_shell"
    bl_label = "Walls, Roofs and Floors While Navigating"
    bl_description = (
        "Only matters when orbiting is slow and links are simplified while navigating.\n"
        "On: this link keeps its walls, roofs and floors while the view moves.\n"
        "Off: the whole link hides while the view moves, and no simplified copy is made of it.\n"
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
        _log(f"Links list: {', '.join(l.filepath for l in links)} now {state} while moving; rebuilt before next orbit")
        mark_changed()
        return {"FINISHED"}


@persistent
def save_pre(*_) -> None:
    switch_off(reason="saving")
    remove_all(reason="before saving, files never contain them")


@persistent
def load_post(*_) -> None:
    _State.shell_on = False
    _State.hidden_by_us = []
    _State.slow = False
    _State.slow_run = _State.fast_run = 0
    _State.switch_requested = False
    _State.last_view.clear()
    _State.last_draw.clear()
    _State.shell_guids.clear()
    _State.switched_off_at = None
    _State.maybe_changed = True
    _State.triggers = frozenset()  # keymaps may differ; the listeners died with the old file
    remove_all(reason="file opened")
    _log("file opened: state reset; the simplified model is built at the first slow orbit")


@persistent
def undo_redo_post(*_) -> None:
    # Undo may bring back or drop shell objects and instancer visibility; start clean.
    if _State.shell_on or _State.built_signature is not None:
        _log("undo/redo: will rebuild at the next slow orbit")
    _State.shell_on = False
    _State.hidden_by_us = []
    _State.built_signature = None
    _State.maybe_changed = True


@persistent
def depsgraph_update_post(*_) -> None:
    _State.maybe_changed = True  # cheap: the 20 ms check against the links happens later, when idle


def register() -> None:
    bpy.utils.register_class(BIM_OT_nav_simplify_listener)
    bpy.utils.register_class(BIM_OT_toggle_link_nav_shell)
    bpy.app.handlers.save_pre.insert(0, save_pre)  # before other save handlers read link visibility
    bpy.app.handlers.load_post.append(load_post)
    bpy.app.handlers.undo_post.append(undo_redo_post)
    bpy.app.handlers.redo_post.append(undo_redo_post)
    if not bpy.app.background and _State.handler is None:
        _State.handler = bpy.types.SpaceView3D.draw_handler_add(_on_draw, (), "WINDOW", "POST_PIXEL")
        bpy.app.handlers.depsgraph_update_post.append(depsgraph_update_post)
        _State.watching = True
        bpy.app.timers.register(_watch, first_interval=1.0, persistent=True)


def unregister() -> None:
    try:
        switch_off()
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
    for cls in (BIM_OT_toggle_link_nav_shell, BIM_OT_nav_simplify_listener):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
