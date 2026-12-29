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

"""Reload IFC links in the background (diana-bonsai-fork).

A link reload rebuilds the link's cache in a separate background Blender (IFC parse, geometry,
property database). LoadLink waits for that process, so Blender froze for the whole rebuild and
the old link was unloaded first, i.e. gone while waiting. Here the same process runs while the
user keeps working with the OLD link still loaded; when it has finished, the link is swapped for
the new cache at a calm moment (no tool or drag running, Object mode). Only that swap freezes
Blender, about a second.

Same pattern as the clash volumes (clash/volume_jobs.py): Popen + a bpy.app.timers tick, a status
bar line, cancel on file load / exit.

Rules:
- The worker writes the .blend to <link>.ifc.cache.tmp.blend; the real cache is replaced only at
  the swap, after the old library is unloaded. A failed worker leaves the old link and cache alone.
- The worker writes .cache.sqlite / .cache.json / .cache.storeys.json in place while the old link
  is still loaded (that's LoadLinkedProject's own behaviour). Bonsai opens the .sqlite only briefly
  per query, so this is safe on Linux; on Windows a replace can fail if a query has the file open at
  that moment, and the job then reports an error and keeps the old link. Untested on Windows.
- Jobs are keyed by the link's filepath, not its index: links can be added or removed meanwhile.
- The swap keeps the user's selection and active object (LoadLink would select the link empty)
  and pushes one undo step.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Optional

import bpy

import bonsai.tool as tool

TICK = 0.5  # seconds between checks
# Modal operators that run all the time and don't make a swap unsafe.
# fork: the listeners
ALWAYS_RUNNING_MODALS = {
    "BIM_OT_refresh_clipping_planes",
    "BIM_OT_nav_simplify_listener",
    "BIM_OT_fork_parallax_listener",
}


def _max_workers() -> int:
    """Each worker is a full Blender with the link's geometry: about 1-3 GB for our big MEP links.
    Two at a time only on machines with 32 GB or more."""
    total = 0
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
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            total = status.ullTotalPhys
        else:
            total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except Exception:
        pass
    return 2 if total >= 31 * 1024**3 else 1


class _Job:
    def __init__(self, filepath: str, name: str, query: str, detect: bool):
        self.filepath = filepath  # link.filepath as stored (key)
        self.name = name
        self.query = query
        self.detect = detect
        self.ifc_path: Optional[Path] = None
        self.tmp_blend: Optional[Path] = None
        self.process: Optional[subprocess.Popen] = None
        self.log_path: Optional[Path] = None
        self.log = None
        self.started = 0.0
        self.finished = 0.0
        self.stage = "waiting"
        self.log_pos = 0  # bytes of the worker's log already echoed to the console
        self.load_after = False  # the user asked to load this (unloaded) link while it was rebuilding


class LinkJobs:
    queued: list[_Job] = []
    running: list[_Job] = []
    ready: list[_Job] = []  # built, waiting for a calm moment to swap
    message: str = ""  # last result, shown in the status bar for a while
    message_until: float = 0.0
    timer_running = False

    # --- public -------------------------------------------------------------------------

    @classmethod
    def is_busy(cls, filepath: str) -> bool:
        return any(j.filepath == filepath for j in cls.queued + cls.running + cls.ready)

    @classmethod
    def stage_of(cls, filepath: str) -> Optional[str]:
        """fork 2026-12-18: what the Links list shows for a link reloading in the background, or None."""
        if any(j.filepath == filepath for j in cls.queued):
            return "waiting"
        if any(j.filepath == filepath for j in cls.running):
            return "reloading..."
        if any(j.filepath == filepath for j in cls.ready):
            return "ready, swaps when idle"
        return None

    @classmethod
    def queue(cls, link_indices: list[int]) -> int:
        """Queue background reloads for these links. Returns how many were queued."""
        props = tool.Project.get_project_props()
        n = 0
        for i in link_indices:
            if i < 0 or i >= len(props.links):
                continue
            link = props.links[i]
            if cls.is_busy(link.filepath):
                continue
            name = link.name.replace("\\", "/").rsplit("/", 1)[-1]
            cls.queued.append(_Job(link.filepath, name, link.query, link.detect_pipe_duct_profiles))
            n += 1
        if n:
            print(f"[Bonsai] Queued {n} link reload(s) in the background; keep working.", flush=True)
            cls._ensure_timer()
            _redraw()
        return n

    @classmethod
    def request_load(cls, filepath: str) -> bool:
        """Load All / Load Link on a link that is being rebuilt: loading now would read the cache files
        the worker is rewriting (or start a second rebuild on the same files). Instead the swap loads
        it when the new cache is ready. Returns True if the link is busy (and will load then)."""
        for job in cls.queued + cls.running + cls.ready:
            if job.filepath == filepath:
                job.load_after = True
                return True
        return False

    @classmethod
    def status(cls) -> str:
        parts = []
        now = time.time()
        for job in cls.running:
            parts.append(f"{job.name}: {job.stage} ({now - job.started:.0f} s)")
        for job in cls.ready:
            parts.append(f"{job.name}: ready, swapping when idle")
        if cls.queued:
            parts.append(f"{len(cls.queued)} waiting")
        if parts:
            return "Reloading links - " + " | ".join(parts)
        if cls.message and now < cls.message_until:
            return cls.message
        return ""

    @classmethod
    def cancel(cls) -> None:
        for job in cls.running:
            try:
                job.process.kill()
                job.process.wait(timeout=5)
            except Exception:
                pass
            cls._close(job)
            cls._remove_tmp(job)
        for job in cls.ready:
            cls._remove_tmp(job)
        if cls.queued or cls.running or cls.ready:
            print("[Bonsai] Background link reloads cancelled.", flush=True)
        cls.queued, cls.running, cls.ready = [], [], []
        # The tick timer is not persistent: Blender drops it when a file is loaded. Without this
        # reset, _ensure_timer() would think it still runs and later reloads would never start.
        if bpy.app.timers.is_registered(_tick_timer):
            bpy.app.timers.unregister(_tick_timer)
        cls.timer_running = False

    # --- internals ----------------------------------------------------------------------

    @classmethod
    def _ensure_timer(cls) -> None:
        if not cls.timer_running:
            cls.timer_running = True
            bpy.app.timers.register(_tick_timer, first_interval=TICK, persistent=False)

    @classmethod
    def _tick(cls) -> Optional[float]:
        try:
            cls._start_workers()
            cls._poll_workers()
            if cls.ready and cls._is_calm():
                cls._swap(cls.ready.pop(0))
        except Exception as e:
            import traceback

            traceback.print_exc()
            print(f"[Bonsai] Background link reload error: {e}", flush=True)
        _redraw_if_changed()
        if cls.queued or cls.running or cls.ready:
            return TICK
        cls.timer_running = False
        return None

    @classmethod
    def _start_workers(cls) -> None:
        from bonsai.bim.module.project.operator import build_link_cache_command

        while cls.queued and len(cls.running) < _max_workers():
            job = cls.queued.pop(0)
            ifc_path = Path(tool.Ifc.resolve_uri(job.filepath))
            if not ifc_path.is_absolute() and bpy.data.filepath:
                ifc_path = Path(bpy.data.filepath).parent / job.filepath
            if not ifc_path.exists():
                cls._finish_message(f"Link reload failed: file not found '{ifc_path}'")
                continue
            job.ifc_path = ifc_path
            job.tmp_blend = ifc_path.with_suffix(".ifc.cache.tmp.blend")
            cls._remove_tmp(job)
            command = build_link_cache_command(ifc_path, job.tmp_blend, job.query, job.detect)
            job.log_path = Path(bpy.app.tempdir or "/tmp") / f"bonsai_link_reload_{os.getpid()}_{ifc_path.stem}.log"
            job.log = open(job.log_path, "w", encoding="utf-8", errors="replace")
            # Lower priority than the user's Blender: on a 2-core laptop the worker otherwise
            # slows viewport frames by ~40% (145 -> 200 ms measured 2026-12-08).
            extra = {}
            if os.name == "nt":
                extra["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
            else:
                extra["preexec_fn"] = lambda: os.nice(10)
            job.started = time.time()
            job.process = subprocess.Popen(command, stdout=job.log, stderr=subprocess.STDOUT, **extra)
            job.stage = "starting Blender"
            cls.running.append(job)
            print(f"[Bonsai] Background reload started: {job.name} (log: {job.log_path})", flush=True)

    @classmethod
    def _poll_workers(cls) -> None:
        for job in list(cls.running):
            code = job.process.poll()
            cls._echo(job)
            if code is None:
                job.stage = cls._last_stage(job) or job.stage
                continue
            cls.running.remove(job)
            cls._close(job)
            cls._echo(job)
            job.finished = time.time()
            ok = code == 0 and job.tmp_blend.exists() and job.tmp_blend.stat().st_mtime >= job.started
            if ok:
                print(f"[Bonsai] Background reload built: {job.name} in {job.finished - job.started:.0f} s", flush=True)
                cls.ready.append(job)
            else:
                cls._remove_tmp(job)
                print(
                    f"[Bonsai] Background reload FAILED: {job.name} (exit code {code}); the old link is kept. "
                    f"Log: {job.log_path}",
                    flush=True,
                )
                cls._finish_message(f"Link reload failed: {job.name} (old link kept, see console)")

    @staticmethod
    def _echo(job: _Job) -> None:
        """Copy the worker's new output lines to the console, as the old (waiting) reload showed them."""
        try:
            if job.log:
                job.log.flush()
            with open(job.log_path, "rb") as f:
                f.seek(job.log_pos)
                data = f.read()
        except (OSError, ValueError, TypeError):
            return
        end = data.rfind(b"\n")
        if end < 0:
            return  # no complete line yet
        job.log_pos += end + 1
        for line in data[: end + 1].decode("utf-8", "replace").splitlines():
            if line.strip():
                print(f"  [{job.name}] {line}", flush=True)

    @staticmethod
    def _last_stage(job: _Job) -> str:
        """Last '[Bonsai] ...' line of the worker's output, shortened, as the stage text."""
        try:
            with open(job.log_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 4096))
                lines = f.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return ""
        for line in reversed(lines):
            if "[Bonsai]" in line:
                text = line.split("[Bonsai]", 1)[1].strip()
                return text[:60]
        return ""

    @staticmethod
    def _is_calm() -> bool:
        context = bpy.context
        if context.mode != "OBJECT":
            return False
        for window in context.window_manager.windows:
            for op in window.modal_operators:
                if op.bl_idname not in ALWAYS_RUNNING_MODALS:
                    return False
        # fork 2026-12-17: the simplified-navigation listener is always running on slow models, so it is in
        # ALWAYS_RUNNING_MODALS; wait instead while the simplified model is shown or the user is navigating.
        from bonsai.bim.module.project import nav_proxy

        if nav_proxy._State.shell_on or nav_proxy._navigating():
            return False
        return True

    @classmethod
    def _swap(cls, job: _Job) -> None:
        from bonsai.bim.module.project.operator import scan_outdated_links

        t0 = time.perf_counter()
        props = tool.Project.get_project_props()
        index = next((i for i, link in enumerate(props.links) if link.filepath == job.filepath), None)
        blend = job.ifc_path.with_suffix(".ifc.cache.blend")
        if index is None:
            # The link was removed while it was being rebuilt: keep the new cache, load nothing.
            cls._replace_cache(job, blend)
            from bonsai.bim.module.project import link_check

            link_check.commit_reload(job.ifc_path, job.name)
            return
        link = props.links[index]
        was_loaded = link.is_loaded
        load = was_loaded or job.load_after

        view_layer = bpy.context.view_layer
        selected = [o.name for o in view_layer.objects if o.select_get()]
        active = view_layer.objects.active.name if view_layer.objects.active else None

        override = tool.Blender.get_viewport_context()
        with bpy.context.temp_override(**override):
            if was_loaded:
                bpy.ops.bim.unload_link(link_index=index)
            cls._replace_cache(job, blend)
            if load:
                bpy.ops.bim.load_link(
                    link_index=index,
                    use_cache=True,
                    query=job.query,
                    detect_pipe_duct_profiles=job.detect,
                )
            # Give back the user's selection (load_link selects the new link empty).
            for obj in view_layer.objects:
                obj.select_set(obj.name in selected)
            view_layer.objects.active = view_layer.objects.get(active) if active else None
            scan_outdated_links()
            # Change report (what the consultant changed) and Link Check for this link; never raises.
            from bonsai.bim.module.project import link_check

            link_check.after_link_rebuilt(job.filepath, job.ifc_path, job.name)
            try:
                bpy.ops.ed.undo_push(message=f"Reload Link {job.name}")
            except RuntimeError:
                pass
        took = time.perf_counter() - t0
        total = time.time() - job.started
        print(f"[Bonsai] Link {job.name} swapped in {took:.1f} s (whole reload {total:.0f} s)", flush=True)
        cls._finish_message(f"Link reloaded: {job.name} ({total:.0f} s)")

    @staticmethod
    def _replace_cache(job: _Job, blend: Path) -> None:
        if blend.exists():
            os.remove(blend)
        job.tmp_blend.rename(blend)

    @staticmethod
    def _remove_tmp(job: _Job) -> None:
        try:
            if job.tmp_blend and job.tmp_blend.exists():
                os.remove(job.tmp_blend)
        except OSError:
            pass

    @staticmethod
    def _close(job: _Job) -> None:
        try:
            if job.log:
                job.log.close()
        except Exception:
            pass

    @classmethod
    def _finish_message(cls, text: str) -> None:
        cls.message = text
        cls.message_until = time.time() + 10


def _tick_timer() -> Optional[float]:
    # A module-level function (not the bound classmethod) so bpy.app.timers.is_registered finds it.
    return LinkJobs._tick()


def _redraw(area_types=frozenset({"STATUSBAR", "PROPERTIES"})) -> None:
    # Only the status bar line and the Links panels (Properties editor) show job state. The 3D view is not
    # tagged: the swap's own unload/load redraws it. Before 2026-12-16 every 0.5 s tick also tagged every 3D
    # view, i.e. two full viewport frames per second (33-290 ms each with links on the Linux laptop) for the
    # whole reload, which made editing feel sticky while a worker already used one of its two cores.
    try:
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type in area_types:
                    area.tag_redraw()
    except Exception:
        pass


class _Shown:
    status: Optional[str] = None  # status bar text at the last redraw
    jobs: Optional[tuple] = None  # which links were queued / running / ready at the last redraw


def _redraw_if_changed() -> None:
    """Each tick: redraw the status bar only when its text changed (elapsed seconds, stage), and the
    Properties editor only when a job was queued, started, built or finished."""
    status = LinkJobs.status()
    jobs = tuple(tuple(j.filepath for j in group) for group in (LinkJobs.queued, LinkJobs.running, LinkJobs.ready))
    areas = set()
    if status != _Shown.status:
        areas.add("STATUSBAR")
    if jobs != _Shown.jobs:
        areas.update(("STATUSBAR", "PROPERTIES"))
        from bonsai.bim.module.simple import links

        links.redraw()  # its list tells how far each one is; no other 3D view does
    _Shown.status, _Shown.jobs = status, jobs
    if areas:
        _redraw(frozenset(areas))


def draw_status(self, context) -> None:
    if text := LinkJobs.status():
        self.layout.label(text=text, icon="FILE_REFRESH")


@bpy.app.handlers.persistent
def cancel_on_load(*args) -> None:
    LinkJobs.cancel()


@bpy.app.handlers.persistent
def cancel_on_exit(*args) -> None:
    # Persistent: without it, opening a file drops this handler and a worker outlives Blender.
    LinkJobs.cancel()


def register() -> None:
    bpy.types.STATUSBAR_HT_header.append(draw_status)
    if cancel_on_load not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(cancel_on_load)
    if cancel_on_exit not in bpy.app.handlers.exit_pre:
        bpy.app.handlers.exit_pre.append(cancel_on_exit)


def unregister() -> None:
    LinkJobs.cancel()
    try:
        bpy.types.STATUSBAR_HT_header.remove(draw_status)
    except Exception:
        pass
    if cancel_on_load in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(cancel_on_load)
    if cancel_on_exit in bpy.app.handlers.exit_pre:
        bpy.app.handlers.exit_pre.remove(cancel_on_exit)
