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

"""Links checked against an IDS in the background (diana-bonsai-fork, batch 2, proposal 5).

A link's IFC is never opened in the user's Blender (a 200 MB consultant model would take minutes and gigabytes).
One link at a time is checked by ids_worker.py in a separate process, run by Blender's own Python interpreter
(no Blender start, no add-ons, so the shared extension folder is never touched). A bpy.app.timers tick polls the
process; results land in save_guard.Results.links and the Modellkontroll panel redraws. One worker at a time:
an ifctester run on a large MEP link takes a lot of memory.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

import bpy

import bonsai.tool as tool
from bonsai.bim.module.health.save_guard import Results

WORKER = os.path.join(os.path.dirname(__file__), "ids_worker.py")


class Job:
    def __init__(self, link_filepath: str, name: str, ifc_path: Path, ids_path: str):
        self.link_filepath = link_filepath
        self.name = name
        self.ifc_path = ifc_path
        self.ids_path = ids_path
        self.process: Optional[subprocess.Popen] = None
        self.dir = ""
        self.out = ""
        self.log = None
        self.started = 0.0


class IdsJobs:
    queued: list[Job] = []
    running: Optional[Job] = None
    timer = False

    @classmethod
    def busy(cls) -> bool:
        return cls.running is not None or bool(cls.queued)

    @classmethod
    def start(cls, ids_path: str, links: list) -> int:
        count = 0
        for link in links:
            ifc_path = tool.Project.get_link_ifc_path(link.filepath)
            if any(j.link_filepath == link.filepath for j in cls.queued) or (
                cls.running and cls.running.link_filepath == link.filepath
            ):
                continue
            if not ifc_path.exists():
                Results.links[link.filepath] = {
                    "name": link.name or ifc_path.name,
                    "state": "failed",
                    "error": f"The file {ifc_path} was not found.",
                }
                continue
            Results.links[link.filepath] = {"name": link.name or ifc_path.name, "state": "queued", "ids": ids_path}
            cls.queued.append(Job(link.filepath, link.name or ifc_path.name, ifc_path, ids_path))
            count += 1
        if count and not cls.timer:
            cls.timer = True
            bpy.app.timers.register(cls._tick_timer, first_interval=0.2)
        return count

    @classmethod
    def cancel(cls) -> None:
        for job in cls.queued:
            Results.links.pop(job.link_filepath, None)
        cls.queued = []
        if cls.running and cls.running.process and cls.running.process.poll() is None:
            cls.running.process.kill()
            try:
                cls.running.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            Results.links[cls.running.link_filepath] = {
                "name": cls.running.name,
                "state": "failed",
                "error": "Cancelled.",
            }
        if cls.running:
            cls._close(cls.running)
        cls.running = None

    @classmethod
    def reset(cls) -> None:
        """Another file was opened (Blender drops this module's timer then) or Blender quits: stop the worker and
        forget the queue, so a later Check Links starts a fresh timer instead of waiting forever."""
        cls.cancel()
        if bpy.app.timers.is_registered(cls._tick_timer):
            bpy.app.timers.unregister(cls._tick_timer)
        cls.timer = False

    @classmethod
    def _launch(cls, job: Job) -> None:
        import ifcopenshell
        import ifctester

        job.dir = tempfile.mkdtemp(prefix="bonsai_ids_")
        job.out = os.path.join(job.dir, "result.json")
        # ifcopenshell and ifctester first, then this Blender's other module folders (xmlschema, numpy ...)
        paths = [str(Path(ifcopenshell.__file__).parent.parent), str(Path(ifctester.__file__).parent.parent)]
        paths += [p for p in sys.path if p and p not in paths and os.path.isdir(p)]
        job_file = os.path.join(job.dir, "job.json")
        with open(job_file, "w", encoding="utf-8") as f:
            json.dump({"paths": paths, "ifc": str(job.ifc_path), "ids": job.ids_path, "out": job.out}, f)
        job.log = open(os.path.join(job.dir, "worker.log"), "w", encoding="utf-8", errors="replace")
        extra = {}
        if os.name == "nt":
            extra["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
        else:
            extra["preexec_fn"] = lambda: os.nice(10)
        # sys.executable inside Blender is Blender's bundled Python interpreter
        job.process = subprocess.Popen(
            [sys.executable, "-I", WORKER, job_file], stdout=job.log, stderr=subprocess.STDOUT, **extra
        )
        job.started = time.time()
        Results.links[job.link_filepath] = {"name": job.name, "state": "running", "ids": job.ids_path}

    @staticmethod
    def _tick_timer() -> Optional[float]:
        return IdsJobs._tick()

    @classmethod
    def _close(cls, job: Job) -> None:
        if job.log:
            job.log.close()
            job.log = None
        if job.dir:  # job.json, the result and the log: read already, or no longer wanted
            shutil.rmtree(job.dir, ignore_errors=True)
            job.dir = ""

    @classmethod
    def _tick(cls) -> Optional[float]:
        try:
            if cls.running is None:
                if not cls.queued:
                    cls.timer = False
                    return None
                job = cls.queued.pop(0)
                try:
                    cls._launch(job)
                    cls.running = job
                except OSError as error:
                    cls._close(job)
                    Results.links[job.link_filepath] = {"name": job.name, "state": "failed", "error": str(error)}
                _redraw()
                return 0.5
            job = cls.running
            if job.process.poll() is None:
                return 0.5
            cls.running = None
            entry = {"name": job.name, "ids": job.ids_path, "seconds": round(time.time() - job.started, 1)}
            try:
                with open(job.out, encoding="utf-8") as f:
                    result = json.load(f)
            except (OSError, ValueError):
                log = ""
                try:
                    log = Path(job.dir, "worker.log").read_text(errors="replace")[-400:]
                except OSError:
                    pass
                result = {"ok": False, "error": f"The check stopped without a result. {log}".strip()}
            cls._close(job)
            if result.get("ok"):
                entry.update(state="done", specs=result.get("specs", []))
            else:
                entry.update(state="failed", error=result.get("error", "unknown error"))
            Results.links[job.link_filepath] = entry
            _redraw()
            return 0.2
        except Exception as error:  # a timer must not die silently
            print(f"Bonsai IDS link check: {error}")
            if cls.running and cls.running.process and cls.running.process.poll() is None:
                cls.running.process.kill()
            cls.running = None
            cls.queued = []
            cls.timer = False
            return None


def _redraw() -> None:
    for window in getattr(bpy.context.window_manager, "windows", ()):
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


@bpy.app.handlers.persistent
def stop_on_exit(*args) -> None:
    """Blender quits: no worker may keep running on its own."""
    IdsJobs.reset()
