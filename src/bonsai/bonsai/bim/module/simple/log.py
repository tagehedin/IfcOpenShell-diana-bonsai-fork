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

"""What Simple does, in the console: every button and key with its time, how long the view takes to draw and how much of
that is Simple's own, when the window stood still, and what goes on in the background. Only while a Simple mode is on
the screen."""

import contextlib
import functools
import time

import bpy

BEAT = 0.1  # s between two looks
STILL = 0.4  # s without a look: the window stood still
EVERY = 5.0  # s that are summed up in one line about drawing
WORTH = 1.0  # ms, a part of the drawing that is worth a mention

_depth = 0
_last = ""  # what was done last, to say it when the window stood still
_beat = 0.0
_drawn: list[float] = []  # ms of the whole view, for each time it was drawn
_parts: dict[str, float] = {}  # ms of Simple's own parts, summed up
_hovers = 0
_since = 0.0
_started = 0.0
_background = ""
_working = 0.0  # when Blender began to work out the scene
_handles: list = []


def say(text: str) -> None:
    now = time.time()
    clock = time.strftime("%H:%M:%S", time.localtime(now)) + f".{int(now % 1 * 1000):03d}"
    print(f"[Simple {clock}] {'  ' * _depth}{text}", flush=True)


def _ms(seconds: float) -> str:
    return f"{seconds:.2f} s" if seconds >= 1 else f"{seconds * 1000:.0f} ms"


@contextlib.contextmanager
def timed(what: str):
    """Says what begins, so that it is the last line if Blender crashes, and how long it took."""
    global _depth, _last
    _last = what
    say(what)
    start = time.perf_counter()
    _depth += 1
    try:
        yield
    finally:
        _depth -= 1
        say(f"{what}: {_ms(time.perf_counter() - start)}")


def _values(operator) -> str:
    names = [p.identifier for p in operator.bl_rna.properties if p.identifier not in {"rna_type", "name"}]
    try:
        return " ".join(f"{n}={getattr(operator, n)}" for n in names if operator.properties.is_property_set(n))[:120]
    except Exception:
        return ""


def watch(cls) -> None:
    """Every operator of Simple says when it is run. Blender counts the arguments, so each gets a function of its own."""
    if not issubclass(cls, bpy.types.Operator) or "_fork_watched" in cls.__dict__:
        return
    cls._fork_watched = True
    name = cls.bl_idname.removeprefix("bim.fork_simple_")

    def run(function, kind, self, *args):
        global _last
        start = time.perf_counter()
        result = function(self, *args)
        took = time.perf_counter() - start
        if result != {"PASS_THROUGH"} or took > 0.02:
            _last = f"{name} {_values(self)}".strip()
            say(f"{_last} ({kind}): {_ms(took)}, {' '.join(result).lower()}")
        return result

    if execute := getattr(cls, "execute", None):

        @functools.wraps(execute)
        def execute_(self, context):
            return run(execute, "done", self, context)

        cls.execute = execute_
    if invoke := getattr(cls, "invoke", None):

        @functools.wraps(invoke)
        def invoke_(self, context, event):
            return run(invoke, "asked for", self, context, event)

        cls.invoke = invoke_


# --- drawing ---------------------------------------------------------------------------------------------------


def part(name: str, function, *args) -> None:
    """Draw a part of Simple, and remember how long it took."""
    start = time.perf_counter()
    try:
        function(*args)
    finally:
        _parts[name] = _parts.get(name, 0.0) + (time.perf_counter() - start) * 1000


def hovered() -> None:
    global _hovers
    _hovers += 1


def _is_on() -> bool:
    from . import modes

    manager = bpy.context.window_manager
    return any(modes.mode_of(w.workspace) for w in manager.windows) if manager else False


def _before() -> None:
    global _started
    _started = time.perf_counter()


def _after() -> None:
    if _started and len(_drawn) < 10000:
        _drawn.append((time.perf_counter() - _started) * 1000)


def _sum_up(now: float) -> None:
    global _since, _hovers
    if _drawn:
        own = sum(_parts.values()) / len(_drawn)
        parts = sorted(((ms / len(_drawn), name) for name, ms in _parts.items()), reverse=True)
        tell = ", ".join(f"{name} {ms:.0f}" for ms, name in parts if ms >= WORTH)
        say(
            f"view drawn {len(_drawn)} times in {now - _since:.0f} s: {sum(_drawn) / len(_drawn):.0f} ms each,"
            f" at most {max(_drawn):.0f}; Simple's own part {own:.0f} ms{f' ({tell})' if tell else ''}"
            + (f"; {_hovers} because the pointer came to another button" if _hovers else "")
        )
    _drawn.clear()
    _parts.clear()
    _hovers, _since = 0, now


@bpy.app.handlers.persistent
def _scene_before(*_args) -> None:
    global _working
    _working = time.perf_counter()


@bpy.app.handlers.persistent
def _scene_after(*_args) -> None:
    """Hiding a collection or an object with the screen icon makes Blender go through every object, also the linked ones;
    the eye does not. This line tells which button did it."""
    global _working
    took, _working = time.perf_counter() - _working if _working else 0.0, 0.0
    if took > 0.05 and _is_on():
        say(f"Blender worked out the whole scene again: {_ms(took)}; last done: {_last or 'nothing'}")


# --- in the background -----------------------------------------------------------------------------------------


def _going_on() -> str:
    """Without the seconds, so that it is only told when something changes."""
    from bonsai.bim import geometry_warmup
    from bonsai.bim.module.project.link_jobs import LinkJobs

    found = [f"{job.name}: {job.stage}" for job in LinkJobs.running]
    found += [f"{job.name}: ready, swapped in when idle" for job in LinkJobs.ready]
    if LinkJobs.queued:
        found.append(f"{len(LinkJobs.queued)} links waiting")
    if geometry_warmup._thread is not None and geometry_warmup._thread.is_alive():
        found.append("the geometry library is being loaded")
    return "; ".join(found)


def _look() -> float:
    global _beat, _background, _since
    if not _is_on():
        _beat = 0.0
        return 1.0
    now = time.perf_counter()
    if _beat == 0.0:
        _since = now
        _drawn.clear()
        _parts.clear()
    elif (still := now - _beat - BEAT) > STILL:
        drew = f"; {_ms(max(_drawn) / 1000)} of it to draw the view" if _drawn and max(_drawn) > 200 else ""
        say(f"the window stood still for {_ms(still)}{drew}; last done: {_last or 'nothing'}")
    try:
        going_on = _going_on()
    except Exception:  # a log must never be what fails
        going_on = ""
    if going_on != _background:
        _background = going_on
        say(f"in the background: {going_on or 'nothing any more'}")
    if now - _since >= EVERY:
        _sum_up(now)
    _beat = time.perf_counter()
    return BEAT


def register() -> None:
    if bpy.app.background:
        return
    view = bpy.types.SpaceView3D
    _handles.append(view.draw_handler_add(_before, (), "WINDOW", "PRE_VIEW"))
    _handles.append(view.draw_handler_add(_after, (), "WINDOW", "POST_PIXEL"))
    bpy.app.handlers.depsgraph_update_pre.append(_scene_before)
    bpy.app.handlers.depsgraph_update_post.insert(0, _scene_after)  # before what others do then
    bpy.app.timers.register(_look, first_interval=1.0, persistent=True)


def unregister() -> None:
    global _beat
    _beat = 0.0
    if bpy.app.timers.is_registered(_look):
        bpy.app.timers.unregister(_look)
    for handlers, ours in (
        (bpy.app.handlers.depsgraph_update_pre, _scene_before), (bpy.app.handlers.depsgraph_update_post, _scene_after)
    ):  # fmt: skip
        if ours in handlers:
            handlers.remove(ours)
    while _handles:
        bpy.types.SpaceView3D.draw_handler_remove(_handles.pop(), "WINDOW")
