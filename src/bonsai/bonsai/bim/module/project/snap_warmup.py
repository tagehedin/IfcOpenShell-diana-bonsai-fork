# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 diana-bonsai-fork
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

"""Snap warm-up (diana-bonsai-fork, 2026-12-17): removes the 1-5 s hang of the very first G (grab) of a
session in a file with big IFC links.

Why the first G hangs (measured 2026-12-17, report BIM/reports/perf/first-g-measure.md): Blender's snapping
fills two caches on each linked mesh the first time it snaps, and keeps them for the rest of the session:
1. Vertex normals for EVERY visible linked mesh, even those off screen (Blender 5.2 computes them before it
   tests whether the mesh is anywhere near the mouse). This is the larger part: 65-80 % of the hang.
2. A search tree (BVH) for the meshes near the mouse.

What this module does: while the user is idle, it fills those same caches a little at a time (slices of about
15 ms, so the view stays responsive), right after a file opens and again after a link is reloaded, added or
shown differently (Work Area, storeys, hidden elements).
- Step 1, always: vertex normals for all visible linked meshes. Cheap in memory (at most 12 bytes per vertex).
- Step 2, guarded: search trees only for linked meshes inside the 3D view, and only while the computer has
  plenty of free memory. A tree costs about 110 bytes per triangle (B311 with everything in view: 3.2 GB), so it
  stops at the meshes nearest the view centre that fit, and skips single meshes so big that one tree would
  freeze the view for 0.1-0.35 s. Re-run for meshes that come into view ~2 s after the view stops moving.

It never changes the file or the IFC, never switches links to the simplified navigation model, and pauses
while the user works: during navigation and the simplified model, any modal tool (G/R/S, wall tool, clip
plane drag), right after any change, and while a background link reload waits to be swapped in.

It relies on Blender 5.2 internals (where snapping computes normals, and that Object.ray_cast fills the same
tree cache snapping reads). If a later Blender moves those, the warm-up only wastes some idle CPU; it does no
harm. Re-check after each Blender upgrade (first G with and without the warm-up).

Terminal output: "[Snap warm-up HH:MM:SS] ..." once per pass, never per slice.
"""

from __future__ import annotations

import os
import time
from typing import Optional

import bpy
import numpy as np
from bpy.app.handlers import persistent

import bonsai.tool as tool

BUDGET_S = 0.015  # work per timer tick; one mesh can take longer (it cannot be split)
NEXT_S = 0.001  # re-arm while there is work
PAUSE_S = 0.5  # re-check while paused
IDLE_S = 1.0  # nothing to do: look again this often
START_DELAY_S = 2.0  # after a file opens
QUIET_S = 1.0  # no scene change for this long before working
VIEW_IDLE_S = 2.0  # step 2 for newly visible meshes once the view has been still this long
NAV_MEASURE_WAIT_S = 15.0  # wait at most this long for the navigation model's one-off speed measurement
BVH_BYTES_PER_TRI = 110  # measured 99-110 B per triangle on B311
BVH_MAX_TRIS = 150_000  # bigger single meshes cost 0.1-0.35 s in one call: left to snapping itself
MIN_FREE_BYTES = 2 * 1024**3  # free memory that must remain after the trees are built
MAX_SHARE_OF_RAM = 0.15  # all trees built by the warm-up together stay under this share of physical memory
ALLOWED_MODALS = {
    "BIM_OT_fork_parallax_listener",
    "BIM_OT_nav_simplify_listener",
    "BIM_OT_refresh_clipping_planes",
}  # always running, not user work


class _S:
    timer = False
    stage = "idle"  # idle | walk | normals | bvh
    not_before = 0.0  # no work before this time (after a file opens)
    load_time = 0.0
    last_change = 0.0  # last depsgraph update (any scene change by the user)
    changed = True  # something changed since the last signature check
    sig: Optional[tuple] = None  # the link visibility the last finished pass was made for
    gen: Optional[tuple] = None  # objects/libraries when the current pass started (a change restarts it)
    stack: list = []  # (collection, instancer world matrix as numpy 4x4) still to walk
    queue: list = []  # (original object, numpy 4x4 instancer matrix) still to give normals
    q_pos = 0
    seen: set = set()  # evaluated mesh pointers handled in this pass
    meshes: dict = {}  # evaluated mesh pointer -> [original object, triangles, list of world bbox corners (8x3)]
    bvh_done: dict = {}  # evaluated mesh pointer -> estimated bytes of the tree we built for it
    bvh_bytes = 0  # estimated bytes of our trees on meshes that still exist (see _finish_normals)
    bvh_plan: list = []  # mesh pointers to build in this step 2
    bvh_view: Optional[tuple] = None  # view the last step 2 was made for
    view_seen: Optional[tuple] = None  # last view seen, and when it last changed
    view_since = 0.0
    pass_started = 0.0
    pass_cpu = 0.0
    pass_ticks = 0
    pass_max_tick = 0.0
    pass_normals = 0
    pass_verts = 0
    pass_bvh = 0
    pass_bvh_tris = 0
    pass_bvh_skipped: dict = {}
    pause_reason = ""
    stats: dict = {}  # last finished pass (for the tests and the bench)
    passes = 0


def _log(message: str) -> None:
    print(f"[Snap warm-up {time.strftime('%H:%M:%S')}] {message}", flush=True)


def enabled() -> bool:
    return getattr(tool.Blender.get_addon_preferences(), "snap_warmup", True)


# --- memory --------------------------------------------------------------------------------------------


def _memory() -> Optional[tuple[int, int]]:
    """(available, total) physical memory in bytes, or None when it cannot be read (then step 2 is skipped).
    Linux: /proc/meminfo; Windows: GlobalMemoryStatusEx. No extra packages."""
    try:
        if os.name == "nt":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return None
            return int(status.ullAvailPhys), int(status.ullTotalPhys)
        values = {}
        with open("/proc/meminfo", "rb") as f:
            for line in f:
                key, _, rest = line.partition(b":")
                if key in (b"MemAvailable", b"MemTotal"):
                    values[key] = int(rest.split()[0]) * 1024
        if b"MemAvailable" in values and b"MemTotal" in values:
            return values[b"MemAvailable"], values[b"MemTotal"]
    except Exception:
        pass
    return None


def _fits(estimate: int, memory: Optional[tuple[int, int]]) -> bool:
    if memory is None:
        return False
    available, total = memory
    return available - estimate > MIN_FREE_BYTES and _S.bvh_bytes + estimate < MAX_SHARE_OF_RAM * total


# --- what is linked and shown --------------------------------------------------------------------------


def _has_links() -> bool:
    try:
        return any(link.is_loaded for link in tool.Project.get_project_props().links)
    except Exception:
        return False


def _instancers(view_layer) -> list:
    from bonsai.bim.module.project import nav_proxy

    return nav_proxy._link_instancers(view_layer)


def _signature(view_layer) -> tuple:
    """What the links show: libraries (a reload or a new link gives new ones), the visible link views and their
    storey collections, hidden elements (link_visibility's token) and the Work Area. Cheap: a few dozen objects."""
    from bonsai.bim.module.project import link_visibility, nav_proxy

    instancers = []
    for inst in _instancers(view_layer):
        flags: list = []
        nav_proxy._collection_flags(inst.instance_collection, flags)
        instancers.append((inst.as_pointer(), inst.instance_collection.as_pointer(), tuple(flags)))
    try:
        token = tool.Project.get_project_props().link_visibility_token
    except Exception:
        token = None
    return (
        tuple(lib.as_pointer() for lib in bpy.data.libraries),
        tuple(instancers),
        token,
        link_visibility.get_area(),
    )


def _generation() -> tuple:
    """Changes whenever objects or libraries are added, removed or reloaded: the pass then starts over, so it
    never uses an object reference from before the change."""
    return (tuple(lib.as_pointer() for lib in bpy.data.libraries), len(bpy.data.objects), len(bpy.data.meshes))


def _matrix(m) -> np.ndarray:
    return np.array([tuple(row) for row in m], dtype=np.float64)


# --- pause rules ---------------------------------------------------------------------------------------


def _modal_running() -> bool:
    wm = bpy.context.window_manager
    for win in wm.windows if wm else ():
        for op in win.modal_operators:
            if op is not None and op.bl_idname not in ALLOWED_MODALS:
                return True
    return False


def _nav_wait(now: float) -> str:
    """Reason to wait for the navigation model, or ''. The warm-up must never make it switch: it pauses while
    the view moves (a slice between two orbit frames would look like a slow frame) and while it is shown."""
    from bonsai.bim.module.project import nav_proxy

    st = nav_proxy._State
    if st.shell_on:
        return "simplified links shown"
    if nav_proxy._navigating():
        return "navigating"
    if now - st.last_move < VIEW_IDLE_S:
        return "view moved"
    if (
        st.watching
        and not st.slow
        and st.measured_key != nav_proxy._loaded_key()
        and now - _S.load_time < NAV_MEASURE_WAIT_S
    ):
        return "waiting for the navigation speed measurement"
    return ""


def blocked(now: Optional[float] = None) -> str:
    """Why the warm-up must not work right now, or '' when it may."""
    now = time.perf_counter() if now is None else now
    context = bpy.context
    if context.view_layer is None or context.scene is None:
        return "no scene"
    if now < _S.not_before:
        return "just opened"
    if now - _S.last_change < QUIET_S:
        return "scene changed"
    if context.mode != "OBJECT":
        return "not in object mode"
    if _modal_running():
        return "tool running"
    try:
        from bonsai.bim.module.project.link_jobs import LinkJobs

        if LinkJobs.ready:
            return "link reload waiting to swap"
    except Exception:
        pass
    return _nav_wait(now)


# --- the pass ------------------------------------------------------------------------------------------


def _start_pass(view_layer, sig: tuple) -> None:
    _S.sig = sig
    _S.gen = _generation()
    _S.stack = []
    for inst in _instancers(view_layer):
        col = inst.instance_collection
        offset = np.eye(4)
        offset[:3, 3] = [-v for v in col.instance_offset]
        _S.stack.append((col, _matrix(inst.matrix_world) @ offset))
    _S.queue, _S.q_pos, _S.seen = [], 0, set()
    _S.meshes = {}
    _S.stage = "walk"
    _S.pass_started = time.perf_counter()
    _S.pass_cpu = _S.pass_max_tick = 0.0
    _S.pass_ticks = _S.pass_normals = _S.pass_verts = _S.pass_bvh = _S.pass_bvh_tris = 0
    _S.pass_bvh_skipped = {}


def _walk(deadline: float) -> None:
    """Collect the visible mesh objects of the shown links (as the 3D view draws them: hidden collections, e.g.
    hidden storeys, and objects switched off by the Work Area are skipped)."""
    while _S.stack and time.perf_counter() < deadline:
        col, mat = _S.stack.pop()
        try:
            for obj in col.objects:
                if obj.type == "MESH" and not obj.hide_viewport:
                    _S.queue.append((obj, mat))
            for child in col.children:
                if not child.hide_viewport:
                    _S.stack.append((child, mat))
        except ReferenceError:
            continue  # removed meanwhile; the generation check restarts the pass
    if not _S.stack:
        _S.stage = "normals"


def _normals(depsgraph, deadline: float) -> None:
    """Step 1: vertex normals on each evaluated mesh (the cache snapping fills for every visible mesh). A mesh
    that already has them costs microseconds, so a later pass simply touches all again."""
    while _S.q_pos < len(_S.queue) and time.perf_counter() < deadline:
        obj, mat = _S.queue[_S.q_pos]
        _S.q_pos += 1
        try:
            ob_eval = obj.evaluated_get(depsgraph)
            if not ob_eval.is_evaluated:
                continue
            me = ob_eval.data
            if me is None:
                continue
            key = me.as_pointer()
            corners = (np.c_[np.array(ob_eval.bound_box), np.ones(8)] @ (mat @ _matrix(obj.matrix_world)).T)[:, :3]
            if key in _S.seen:
                _S.meshes[key][2].append(corners)  # another instance of the same mesh
                continue
            _S.seen.add(key)
            n = len(me.vertices)
            if n:
                me.vertex_normals[0].vector  # reading one computes and caches all vertex normals
            _S.pass_normals += 1
            _S.pass_verts += n
            _S.meshes[key] = [obj, max(0, len(me.loops) - 2 * len(me.polygons)), [corners]]
        except ReferenceError:
            continue  # removed meanwhile; the generation check restarts the pass
    if _S.q_pos >= len(_S.queue):
        _S.queue = []
        _finish_normals()


def _finish_normals() -> None:
    took = time.perf_counter() - _S.pass_started
    _log(
        f"vertex normals ready for {_S.pass_normals:,} linked meshes ({_S.pass_verts:,} vertices): "
        f"{_S.pass_cpu * 1000:.0f} ms of work in {_S.pass_ticks} slices over {took:.1f} s, "
        f"longest slice {_S.pass_max_tick * 1000:.0f} ms"
    )
    # Trees live on the evaluated meshes: those of a reloaded link, a hidden storey or re-evaluated chunks were
    # freed with their mesh. Only trees on meshes still shown count against the 15 % share, else a few link
    # reloads would use up the share with trees that no longer exist (review 2026-12-17).
    _S.bvh_done = {k: _S.meshes[k][1] * BVH_BYTES_PER_TRI for k in _S.bvh_done if k in _S.meshes}
    _S.bvh_bytes = sum(_S.bvh_done.values())
    _S.stage = "bvh"
    _S.bvh_plan = []
    _plan_bvh()


def _view() -> Optional[tuple[np.ndarray, tuple]]:
    """(perspective matrix, key) of the biggest 3D view, or None (no 3D view, e.g. headless)."""
    from bonsai.bim.module.project import nav_proxy

    try:
        found = nav_proxy._biggest_view3d()
    except Exception:
        return None
    if found is None:
        return None
    _, area, region, _ = found
    rv3d = area.spaces.active.region_3d if area.spaces.active else None
    if rv3d is None:
        return None
    persp = _matrix(rv3d.perspective_matrix)
    return persp, (tuple(persp.ravel().round(6)), region.width, region.height)


def _in_view(persp: np.ndarray) -> list[tuple[float, int]]:
    """(distance from the view centre, mesh pointer) of meshes whose bounding box reaches into the view."""
    keys, boxes = [], []
    for key, (_, _, corners) in _S.meshes.items():
        for c in corners:
            keys.append(key)
            boxes.append(c)
    if not boxes:
        return []
    pts = np.array(boxes)  # n x 8 x 3
    clip = np.c_[pts.reshape(-1, 3), np.ones(len(pts) * 8)] @ persp.T
    clip = clip.reshape(len(pts), 8, 4)
    w = clip[..., 3]
    front = w > 1e-6
    ndc = clip[..., :2] / np.where(front, w, 1.0)[..., None]
    big = 1e9
    lo = np.where(front[..., None], ndc, big).min(axis=1)
    hi = np.where(front[..., None], ndc, -big).max(axis=1)
    any_front = front.any(axis=1)
    mixed = any_front & ~front.all(axis=1)  # the box reaches behind the eye: it surrounds or touches it
    visible = any_front & ((lo[:, 0] <= 1) & (hi[:, 0] >= -1) & (lo[:, 1] <= 1) & (hi[:, 1] >= -1) | mixed)
    centre = np.where(mixed[:, None], 0.0, (np.clip(lo, -1, 1) + np.clip(hi, -1, 1)) / 2)
    dist = np.hypot(centre[:, 0], centre[:, 1])
    best: dict[int, float] = {}
    for key, ok, d in zip(keys, visible, dist):
        if ok and d < best.get(key, 9.0):
            best[key] = float(d)
    return sorted((d, k) for k, d in best.items())


def _plan_bvh() -> None:
    """Step 2's list: meshes in view without a tree from us, nearest the view centre first, as many as the
    memory guard allows."""
    view = _view()
    if view is None:
        _S.pass_bvh_skipped["no 3D view"] = len(_S.meshes)
        _S.bvh_view = None
        return
    persp, key = view
    _S.bvh_view = key
    memory = _memory()
    estimate = 0
    plan = []
    skipped = _S.pass_bvh_skipped
    for _, mesh_key in _in_view(persp):
        tris = _S.meshes[mesh_key][1]
        if tris > BVH_MAX_TRIS:
            skipped["too big for one slice"] = skipped.get("too big for one slice", 0) + 1
            continue
        if mesh_key in _S.bvh_done:
            # Touched again, at no memory cost: a ray cast on a built tree takes microseconds, and should the
            # address belong to a new mesh now (freed and reused), its tree is built after all.
            plan.append(mesh_key)
            continue
        cost = tris * BVH_BYTES_PER_TRI
        if not _fits(estimate + cost, memory):
            reason = "memory could not be read" if memory is None else "memory guard"
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        estimate += cost
        plan.append(mesh_key)
    _S.bvh_plan = plan


def _bvh(depsgraph, deadline: float) -> None:
    while _S.bvh_plan and time.perf_counter() < deadline:
        key = _S.bvh_plan.pop(0)
        entry = _S.meshes.get(key)
        if entry is None:
            continue
        obj, tris = entry[0], entry[1]
        done = key in _S.bvh_done
        # Free memory is read again before each tree: other programs may have taken it meanwhile.
        if not done and not _fits(tris * BVH_BYTES_PER_TRI, _memory()):
            n = 1 + sum(1 for k in _S.bvh_plan if k not in _S.bvh_done)
            _S.pass_bvh_skipped["memory guard"] = _S.pass_bvh_skipped.get("memory guard", 0) + n
            _S.bvh_plan = []
            break
        try:
            ob_eval = obj.evaluated_get(depsgraph)
            if not ob_eval.is_evaluated or ob_eval.data is None or ob_eval.data.as_pointer() != key:
                continue  # evaluated again meanwhile; a later pass picks it up
            box = np.array(ob_eval.bound_box)
            centre = (box.min(axis=0) + box.max(axis=0)) / 2
            # A ray that starts inside the bounding box makes Blender build the mesh's tree (the same cache
            # snapping uses); a ray that misses the box builds nothing.
            ob_eval.ray_cast(tuple(centre), (0.0, 0.0, 1.0), distance=1e-4)
        except ReferenceError:
            continue
        if done:
            continue
        _S.bvh_done[key] = tris * BVH_BYTES_PER_TRI
        _S.bvh_bytes += tris * BVH_BYTES_PER_TRI
        _S.pass_bvh += 1
        _S.pass_bvh_tris += tris
    if not _S.bvh_plan:
        _finish_pass()


def _finish_pass() -> None:
    took = time.perf_counter() - _S.pass_started
    skipped = ", ".join(f"{n} skipped ({why})" for why, n in _S.pass_bvh_skipped.items())
    if _S.pass_bvh or skipped:
        _log(
            f"snap search trees for meshes in view: {_S.pass_bvh} built ({_S.pass_bvh_tris:,} triangles, about "
            f"{_S.pass_bvh_tris * BVH_BYTES_PER_TRI / 1024**2:.0f} MB)" + (f", {skipped}" if skipped else "")
        )
    _S.stats = {
        "normals": _S.pass_normals,
        "verts": _S.pass_verts,
        "bvh": _S.pass_bvh,
        "bvh_tris": _S.pass_bvh_tris,
        "skipped": dict(_S.pass_bvh_skipped),
        "ticks": _S.pass_ticks,
        "cpu_ms": _S.pass_cpu * 1000,
        "max_tick_ms": _S.pass_max_tick * 1000,
        "wall_s": took,
    }
    _S.passes += 1
    _log(
        f"done: {_S.pass_cpu * 1000:.0f} ms of work in {_S.pass_ticks} slices over {took:.1f} s, "
        f"longest slice {_S.pass_max_tick * 1000:.0f} ms"
    )
    _S.stage = "idle"


def _abort(reason: str) -> None:
    if _S.stage != "idle":
        _log(f"pass stopped ({reason}); it starts again when the scene is quiet")
    _S.stage = "idle"
    _S.stack, _S.queue, _S.bvh_plan = [], [], []
    _S.sig = None  # the next quiet moment starts a full pass


# --- timer ---------------------------------------------------------------------------------------------


def tick(now: Optional[float] = None) -> float:
    """One slice of work. Returns the delay until the next call (the timer's return value)."""
    if not enabled():
        _abort("switched off in the preferences")
        return IDLE_S
    if not _has_links():
        _S.stage, _S.sig = "idle", None
        return IDLE_S
    reason = blocked(now)
    _S.pause_reason = reason
    if reason:
        return PAUSE_S
    context = bpy.context
    if _S.stage == "idle":
        libraries_changed = _S.gen is not None and _generation()[0] != _S.gen[0]
        if _S.changed or _S.sig is None or libraries_changed:
            _S.changed = False
            sig = _signature(context.view_layer)
            if sig != _S.sig:
                _start_pass(context.view_layer, sig)
                _log("started: preparing snapping to the shown links while you are idle")
        if _S.stage == "idle":
            # Objects of the user's own model were added or removed, the links are the same: keep the list of
            # linked meshes (an object removed meanwhile is skipped by its ReferenceError).
            _S.gen = _generation()
            return _maybe_new_view()
    elif _generation() != _S.gen:
        _abort("objects or links changed")
        return PAUSE_S
    t0 = time.perf_counter()
    deadline = t0 + BUDGET_S
    try:
        if _S.stage == "walk":
            _walk(deadline)
        if _S.stage in ("normals", "bvh") and time.perf_counter() < deadline:
            depsgraph = context.evaluated_depsgraph_get()
            if _S.stage == "normals":
                _normals(depsgraph, deadline)
            if _S.stage == "bvh" and time.perf_counter() < deadline:
                _bvh(depsgraph, deadline)
    except Exception as e:
        import traceback

        traceback.print_exc()
        _abort(f"error: {e!r}")
        _S.sig = _signature(context.view_layer)  # do not retry the same state in a loop
        return IDLE_S
    took = time.perf_counter() - t0
    _S.pass_cpu += took
    _S.pass_ticks += 1
    _S.pass_max_tick = max(_S.pass_max_tick, took)
    return NEXT_S if _S.stage != "idle" else IDLE_S


def _maybe_new_view() -> float:
    """Step 2 again for meshes that came into view, once the view has been still for VIEW_IDLE_S."""
    if not _S.meshes or _generation() != _S.gen:
        return IDLE_S
    view = _view()
    if view is None:
        return IDLE_S
    now = time.perf_counter()
    if view[1] != _S.view_seen:
        _S.view_seen, _S.view_since = view[1], now
        return IDLE_S
    if view[1] == _S.bvh_view or now - _S.view_since < VIEW_IDLE_S:
        return IDLE_S
    _S.pass_started = now
    _S.pass_cpu = _S.pass_max_tick = 0.0
    _S.pass_ticks = _S.pass_normals = _S.pass_verts = _S.pass_bvh = _S.pass_bvh_tris = 0
    _S.pass_bvh_skipped = {}
    _S.stage = "bvh"
    _plan_bvh()
    if not _S.bvh_plan:
        _S.stage = "idle"
        return IDLE_S
    return NEXT_S


def _timer() -> Optional[float]:
    if not _S.timer:
        return None
    try:
        return tick()
    except Exception:
        import traceback

        traceback.print_exc()
        return IDLE_S


# --- handlers ------------------------------------------------------------------------------------------


@persistent
def load_post(*_) -> None:
    _S.stage, _S.sig, _S.gen = "idle", None, None
    _S.stack, _S.queue, _S.bvh_plan, _S.meshes = [], [], [], {}
    _S.bvh_done = {}
    _S.bvh_bytes = 0
    _S.bvh_view = _S.view_seen = None
    _S.changed = True
    _S.load_time = time.perf_counter()
    _S.not_before = _S.load_time + START_DELAY_S


@persistent
def undo_redo_post(*_) -> None:
    # Undo may bring back other objects: the pass starts over, and a cheap check decides whether the links
    # show something new. Caches on unchanged linked meshes survive undo (they are not re-read).
    if _S.stage != "idle":
        _abort("undo")
    _S.changed = True
    _S.last_change = time.perf_counter()


@persistent
def depsgraph_update_post(*_) -> None:
    # Cheap on purpose: a G-move sends one update per step. The signature is compared later, when quiet.
    _S.last_change = time.perf_counter()
    _S.changed = True


def register() -> None:
    bpy.app.handlers.load_post.append(load_post)
    bpy.app.handlers.undo_post.append(undo_redo_post)
    bpy.app.handlers.redo_post.append(undo_redo_post)
    # Not in background Blenders (link cache workers, scripts): nobody snaps there.
    if not bpy.app.background and not _S.timer:
        bpy.app.handlers.depsgraph_update_post.append(depsgraph_update_post)
        _S.timer = True
        _S.load_time = time.perf_counter()
        _S.not_before = _S.load_time + START_DELAY_S
        bpy.app.timers.register(_timer, first_interval=START_DELAY_S, persistent=True)


def unregister() -> None:
    _S.timer = False
    if bpy.app.timers.is_registered(_timer):
        bpy.app.timers.unregister(_timer)
    for handlers, fn in (
        (bpy.app.handlers.load_post, load_post),
        (bpy.app.handlers.undo_post, undo_redo_post),
        (bpy.app.handlers.redo_post, undo_redo_post),
        (bpy.app.handlers.depsgraph_update_post, depsgraph_update_post),
    ):
        if fn in handlers:
            handlers.remove(fn)
