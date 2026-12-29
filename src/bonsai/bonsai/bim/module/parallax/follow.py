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

"""Turns the view as the head moves, so that the screen is like a window with the model behind it.

The view turns around Blender's own focus, the point it orbits around (with Auto Depth: at the depth under the mouse
when the view was last turned). That point stands still on the screen; what is nearer and farther moves apart. It
turns as a turntable, so the horizon stays level, and leaning towards the screen zooms in on that point.

The user's own view is never lost: only a turn and a zoom are laid on top of it, and taken off again when the mode ends and before
a file is saved. It is laid on also while the user orbits, pans or walks. While a tool is running (moving, drawing a
wall) the view keeps the turn it has."""

import math
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import bpy
from bpy.app.handlers import persistent
from mathutils import Quaternion, Vector

import bonsai.tool as tool

from . import parts, window
from .calm import Calm

STEP = 1 / 60
IDLE = 1 / 15  # seconds between pictures while a navigation is held still
CLOSER = 0.0002  # and a smaller part of the distance
STILL = math.radians(0.003)  # a smaller turn is not drawn, so a head that is still costs nothing
MOST = math.radians(50)
FARTHER = 2.0  # times the threshold, towards the screen: there the camera sees less exactly
ZOOM = (0.15, 5.0)  # times the user's own distance
GONE = 1.5  # seconds without a face before the view goes back to the middle
QUIET = 0.25  # seconds after the user turned the view
NAVIGATES = (
    "view3d_ot_rotate",
    "view3d_ot_move",
    "view3d_ot_zoom",
    "view3d_ot_dolly",
    "view3d_ot_walk",
    "view3d_ot_fly",
)
AFTER_PRESS = 0.6  # and after anything was pressed, before the view is a window again
# operators that only listen; all others make the view wait
LISTEN = ("bim_ot_nav_simplify_listener", "bim_ot_refresh_clipping_planes", "bim_ot_fork_parallax_listener")

state = ""  # for the panel
running = False
trouble = (0.0, "")  # (when, why) it ended by itself
_program: subprocess.Popen | None = None
_lines: queue.SimpleQueue = queue.SimpleQueue()
_source = ""
camera = ""  # the name of the one that is used


class _Head:
    middle = None  # (x, y, z) that means straight ahead
    first: list = []  # places while the middle is being found
    now = None
    # smaller movements than 0.2 degrees or 1.2 % of the distance are the camera, not the head
    right = Calm(0.0, math.radians(0.2), math.radians(8))
    up = Calm(0.0, math.radians(0.2), math.radians(8))
    far = Calm(1.0, 0.012, 0.35, still=0.35, many=5)  # times the first distance; the least exact measure
    seen = 0.0  # when there last was a face
    smooth = [0.0, 0.0]  # radians to the right and up
    zoom = 1.0  # times the distance


class _View:
    screen = ""
    space = 0
    # what is laid on the user's view
    round = Quaternion()  # around the vertical
    tilt = Quaternion()  # around the view's own horizontal
    zoom = 1.0
    angles = (0.0, 0.0)
    written = None  # (rotation, distance) as Blender gave them back
    touched = 0.0  # when the user last turned it
    eye = 0.0  # the zoom the window shows
    upright = Calm(0.0, 0.0, 1.0)  # the pane is raised calmly when the view becomes a window
    raised = 0.0  # how far it is on the screen
    navigating = False
    laid = 1.0  # the distance of the view when it was last not walked in (then it is 0)
    drawn = 0.0  # when a picture was last asked for
    shown: tuple = ()  # what the last picture while navigating was made from
    own = None  # the rotation while navigating: drawing through a camera writes the camera's over it
    calm = True  # go out from the middle when the view becomes a window
    through = False  # the view is a window: see window.py


def _say(text: str) -> None:
    global state
    if text != state:
        state = text
        print(f"[Parallax {time.strftime('%H:%M:%S')}] {text}")
        for window in bpy.context.window_manager.windows:
            for area in window.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()


def _read(pipe) -> None:
    for line in pipe:
        _lines.put(line.strip())
    _lines.put("end")


def missing(source: str) -> str:
    """Why there is no camera to use, or "". Asked before anything is fetched from the internet."""
    try:
        said = subprocess.run(
            [sys.executable, "-I", str(Path(__file__).with_name("camera.py")), "", "", source],
            stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8", errors="replace", timeout=10, **_hidden(),
        ).stdout  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return ""  # the real start will tell
    return said[2:].strip() if said.startswith("!") else ""


def _hidden() -> dict:
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def _open_camera() -> None:
    global _program, _lines
    _lines = queue.SimpleQueue()
    _program = subprocess.Popen(
        [sys.executable, "-I", str(Path(__file__).with_name("camera.py"))]
        + [str(parts.folder() / "lib"), str(parts.folder() / "face.onnx"), _source],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        encoding="utf-8",
        errors="replace",
        **_hidden(),
    )
    threading.Thread(target=_read, args=(_program.stdout,), daemon=True).start()


def start(source: str = "") -> None:
    """`source`: part of a camera's name, or the pictures of a film for a test."""
    global running, _source, camera
    if running:
        return
    running, _source, camera = True, source, ""
    _Head.smooth, _Head.zoom = [0.0, 0.0], 1.0
    _Head.right.start(0.0), _Head.up.start(0.0), _Head.far.start(1.0)
    _Head.now, _Head.seen = None, 0.0
    centre()
    _forget_view()
    window.begin()
    if not parts.there():
        parts.fetch()
    if not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=STEP)


def stop(why: str = "Off") -> None:
    global running, trouble
    running = False
    trouble = (time.time(), "" if why == "Off" else why)
    put_back()
    window.end()
    window.remove()
    _close_camera()
    _say(why)


def _close_camera() -> None:
    global _program
    if _program is not None:
        try:
            _program.stdin.close()  # it ends by itself, and lets go of the camera
        except OSError:
            pass
        try:
            _program.wait(0.5)
        except subprocess.TimeoutExpired:
            _program.kill()
        _program = None


def centre() -> None:
    """Where the head is now is straight ahead."""
    _Head.middle, _Head.first = None, []


# --- the view --------------------------------------------------------------------------------------------------


def _forget_view() -> None:
    _View.through = _View.navigating = False
    _View.calm = True
    _View.screen, _View.space, _View.written = "", 0, None
    _View.round, _View.tilt, _View.zoom, _View.angles = Quaternion(), Quaternion(), 1.0, (0.0, 0.0)


def _find():
    """(area, view) of the view that was turned last, if it is still there."""
    screen = bpy.data.screens.get(_View.screen)
    for area in screen.areas if screen else ():
        if area.type == "VIEW_3D" and area.spaces.active.as_pointer() == _View.space:
            return area, area.spaces.active.region_3d
    return None, None


def _differs(a, b) -> bool:
    """Both signs of a quaternion are the same rotation."""
    return min(max(abs(x - y) for x, y in zip(a, b)), max(abs(x + y) for x, y in zip(a, b))) > 1e-5


def wants_window() -> bool:
    """Not while a drawing is open: its lines and texts are drawn in every camera view."""
    if bpy.context.window_manager.fork_parallax.mode != "PARALLAX":
        return False
    return tool.Ifc.get() is None or not tool.Drawing.get_document_props().active_drawing_id


def step_aside() -> None:
    """From the window to the ordinary view of the same place, as near as the head has brought it."""
    if not _View.through:
        return
    _View.through = False
    area, view = _find()
    if view is None:
        return
    ours = window.is_through(area.spaces.active)
    window.leave(area.spaces.active)
    if ours:  # else the user has chosen another view, and that one is left as it is
        _View.round, _View.tilt, _View.angles = Quaternion(), Quaternion(), (0.0, 0.0)
        view.view_rotation = _View.written[0]  # the drawing has written the camera's
        view.view_distance = _View.written[1] / _View.zoom * _Head.zoom
        _View.zoom, _View.written = _Head.zoom, (view.view_rotation.copy(), view.view_distance)
    else:
        if view.view_perspective == "CAMERA" and area.spaces.active.camera is None:  # undone, with the camera in it
            view.view_perspective = "PERSP"
        _forget_view()


def _redraw(area) -> None:
    """Only the view itself: with the whole area the header and the side panel would be drawn anew for every picture."""
    for region in area.regions:
        if region.type == "WINDOW":
            region.tag_redraw()


def _due(now: float) -> bool:
    """Not more pictures for the head's sake than the user allows: each one draws the whole model."""
    rate = bpy.context.window_manager.fork_parallax.rate
    if now - _View.drawn < 1 / rate - STEP / 2:
        return False
    _View.drawn = now
    return True


def give_back() -> None:
    """The user's own view, for a navigation that is about to begin. The next step lays the head's part on it again."""
    area, view = _find()
    if view is None or _View.navigating:
        return
    if _View.through:
        _View.through = False
        if window.is_through(area.spaces.active):
            window.leave(area.spaces.active)
            view.view_rotation, view.view_distance = _View.written
    if _View.written is None or view.view_perspective != "PERSP":
        return
    view.view_rotation, view.view_distance = users_own(view)
    _View.round, _View.tilt, _View.zoom, _View.angles = Quaternion(), Quaternion(), 1.0, (0.0, 0.0)
    _View.written, _View.laid, _View.calm, _View.touched = None, view.view_distance, False, 0.0
    if not bpy.app.timers.is_registered(_at_once):
        bpy.app.timers.register(_at_once, first_interval=0.0)


def _at_once():
    """Before the next picture, or one would be seen without the head's part, and until `_tick` comes as often."""
    if running:
        try:
            _turn(time.perf_counter())
        except Exception as error:
            print("Parallax:", error)
            return None
        return 0.0 if _View.navigating else None
    return None


def own_rotation():
    return _View.own


def is_navigating(space) -> bool:
    return running and _View.navigating and space is not None and space.as_pointer() == _View.space


def _navigation() -> bool:
    return any(
        operator is not None and operator.bl_idname.lower().replace(".", "_ot_") in NAVIGATES
        for w in bpy.context.window_manager.windows
        for operator in w.modal_operators
    )


def _show(space, rotation, distance: float, right: float, up: float, focus=None) -> None:
    """Through the camera: `rotation` and `distance` are the user's own."""
    if wants_window():
        raised = _View.upright.value  # 0: three points
        turn = window.share_of_turn(rotation) * raised
    else:
        raised, turn = 0.0, 1.0
    around, tilt = _turntable(rotation, right * turn, up * turn)
    rest = 1 - turn
    seen = around @ rotation @ tilt
    window.look(space, seen, distance * _Head.zoom, right * rest, up * rest, raised * rest, focus)
    _View.raised, _View.angles, _View.eye = raised, (right, up), _Head.zoom


def _navigate(area, view) -> None:
    """One picture while Blender's operator moves the ordinary view.

    Giving the ordinary view back after a picture makes Blender ask for the next one, so there is always a next one, and
    each draws the whole model. When the user holds still, waiting here is what keeps the computer from working in vain;
    a press or a movement that comes meanwhile is handled right after."""
    place = (*view.view_rotation, *view.view_location, view.view_distance)
    head = (*_Head.smooth, _Head.zoom, _View.upright.value)
    if _View.navigating and _View.shown and place == _View.shown[0]:
        moved = max(abs(head[0] - _View.shown[1][0]), abs(head[1] - _View.shown[1][1])) >= STILL
        moved = moved or abs(head[2] / _View.shown[1][2] - 1) >= CLOSER or abs(head[3] - _View.shown[1][3]) > 1e-4
        pace = 1 / bpy.context.window_manager.fork_parallax.rate if moved else IDLE
        time.sleep(min(max(_View.drawn + pace - time.perf_counter(), 0.0), IDLE))
    _View.drawn = time.perf_counter()
    _View.shown = place, head
    _View.navigating, _View.through, _View.own = True, False, view.view_rotation.copy()
    far = view.view_distance > 1e-6
    laid = view.view_distance if far else _View.laid
    ahead = view.view_rotation @ Vector((0, 0, 1))
    focus = view.view_location.copy() if far else view.view_location - ahead * laid  # walking: the place of the eye
    rotation = _View.round.inverted() @ view.view_rotation @ _View.tilt.inverted()
    _show(area.spaces.active, rotation, laid / _View.zoom, *_Head.smooth, focus)
    _redraw(area)  # always: it is the drawing that gives the ordinary view back to the operator


def _navigated(area, view) -> None:
    """The operator has ended; its view is the user's own from now on."""
    _View.navigating, _View.shown = False, ()
    if view.view_perspective == "CAMERA":
        view.view_perspective, view.view_rotation = "PERSP", _View.own
    window.leave(area.spaces.active)
    _View.written, _View.touched = (view.view_rotation.copy(), view.view_distance), 0.0
    _View.angles = (99.0, 99.0)  # so that the turn is laid on again
    _View.calm = False
    window.pressed = 0.0


def _look_through(area, view, right: float, up: float) -> None:
    space = area.spaces.active
    if not _View.through:
        view.view_rotation, view.view_distance = users_own(view)
        _View.round, _View.tilt, _View.zoom, _View.angles = Quaternion(), Quaternion(), 1.0, (0.0, 0.0)
        _View.written, _View.through = (view.view_rotation.copy(), view.view_distance), True
        # from the middle, where the ordinary view is, and calmly out to where the head is
        if _View.calm:
            for calm in (_Head.right, _Head.up):
                calm.value = calm.speed = 0.0
            _View.upright.start(0.0)
            right = up = 0.0
        _View.calm = True
    rotation, distance = _View.written
    _show(space, rotation, distance, right, up)
    _redraw(area)


def users_own(view):
    """(rotation, distance) as the user set them, without what is laid on them."""
    rotation = _View.round.inverted() @ view.view_rotation @ _View.tilt.inverted()
    return rotation, view.view_distance / _View.zoom


def _touched(view) -> bool:
    rotation, distance = _View.written
    return _differs(view.view_rotation, rotation) or abs(view.view_distance / distance - 1) > 1e-5


def _turntable(user, right: float, up: float):
    """Around the vertical, and up or down but never over the top, so that the horizon stays level."""
    from_top = math.acos(max(-1.0, min(1.0, (user @ Vector((0, 0, 1))).z)))  # 0: straight down
    if (user @ Vector((0, 1, 0))).z < -1e-4:  # the view is upside down
        return Quaternion((0, 0, 1), -right), Quaternion((1, 0, 0), -up)
    edge = math.radians(0.5)
    if edge < from_top < math.pi - edge:
        up = max(from_top - math.pi + edge, min(from_top - edge, up))
    return Quaternion((0, 0, 1), right), Quaternion((1, 0, 0), -up)


def put_back() -> None:
    """The view as the user left it."""
    area, view = _find()
    if _View.navigating and view is not None:
        _navigated(area, view)
    step_aside()
    if view is not None and _View.written is not None:
        view.view_rotation, view.view_distance = users_own(view)
    _forget_view()


def _choose():
    """The largest 3D view of the window. Going to another workspace takes the turn off the view that is left."""
    windows = bpy.context.window_manager.windows
    screen = (bpy.context.window or windows[0]).screen if windows else None
    views = [a for a in screen.areas if a.type == "VIEW_3D"] if screen else []
    if not views:
        return None, None
    area = max(views, key=lambda a: a.width * a.height)
    space = area.spaces.active
    if (screen.name, space.as_pointer()) != (_View.screen, _View.space):
        put_back()
        _View.screen, _View.space = screen.name, space.as_pointer()
    return area, space.region_3d


def _busy() -> str:
    for window in bpy.context.window_manager.windows:
        for operator in window.modal_operators:
            if operator is not None and operator.bl_idname.lower().replace(".", "_ot_") not in LISTEN:
                return operator.name or operator.bl_idname
    return ""


def _turn(now: float) -> str:
    """Lays the turn on the view. Returns why it doesn't, if so."""
    area, view = _choose()
    if view is None:
        return "Waiting: no 3D view here"
    window.listen()
    if _navigation() and (view.view_perspective == "PERSP" or _View.navigating) and not view.lock_rotation:
        _navigate(area, view)
        return ""
    if _View.navigating:
        _navigated(area, view)
    _View.laid = view.view_distance
    through = wants_window()
    if _View.through:
        name = _busy()
        if name or not through or now - window.pressed < AFTER_PRESS or not window.is_through(area.spaces.active):
            step_aside()
            return f"Waiting for {name}" if name else ""
        right, up = _Head.smooth
        turned = max(abs(right - _View.angles[0]), abs(up - _View.angles[1])) >= STILL
        moved = turned or abs(_Head.zoom / _View.eye - 1) >= CLOSER or abs(_View.upright.value - _View.raised) > 1e-4
        if moved and _due(now):
            _look_through(area, view, right, up)
        return ""
    if view.view_perspective != "PERSP" or view.lock_rotation:
        put_back()
        return "Waiting: only in perspective (Numpad 5), not in flat views or through a camera"
    if _View.written is not None and _touched(view):
        # by the user, with our turn and zoom still on it
        _View.written, _View.touched = (view.view_rotation.copy(), view.view_distance), now
    if name := _busy():
        return f"Waiting for {name}"
    if now - _View.touched < QUIET:
        return ""
    right, up = _Head.smooth
    if through:
        if now - window.pressed >= AFTER_PRESS:
            _look_through(area, view, right, up)
        return ""
    turned = max(abs(right - _View.angles[0]), abs(up - _View.angles[1])) >= STILL
    if (not turned and abs(_Head.zoom / _View.zoom - 1) < CLOSER) or not _due(now):
        return ""
    user, distance = users_own(view)
    _View.round, _View.tilt = _turntable(user, right, up)
    _View.zoom, _View.angles = _Head.zoom, (right, up)
    view.view_rotation, view.view_distance = _View.round @ user @ _View.tilt, distance * _View.zoom
    _View.written = view.view_rotation.copy(), view.view_distance
    _redraw(area)
    return ""


# --- the head --------------------------------------------------------------------------------------------------


def _listen(now: float) -> str:
    """Takes what the camera program said. Returns its complaint, if any."""
    global camera
    while not _lines.empty():
        line = _lines.get()
        if line.startswith("="):
            camera = line[2:]
            print(f"[Parallax {time.strftime('%H:%M:%S')}] camera: {camera}")
            continue
        if line == "end":
            return "The camera program ended"
        if line.startswith("!"):
            return line[2:]
        if line == "-":
            if not _Head.seen:
                _Head.seen = -1.0  # the camera is on
            continue
        try:
            x, y, z = map(float, line.split())
        except ValueError:
            continue
        _Head.now, _Head.seen = (x, y, z), now
        if _Head.middle is None:
            _Head.first.append(_Head.now)
            if len(_Head.first) >= 10:  # a third of a second; the middle one of each, so one bad picture does nothing
                _Head.middle = tuple(sorted(v)[5] for v in zip(*_Head.first))
        else:
            _measured(now)
    return ""


def _measured(now: float) -> None:
    props = bpy.context.window_manager.fork_parallax
    x, y, z = _Head.now
    hold = props.threshold
    _Head.far.measured(max(z, 150.0) / _Head.middle[2], now, hold * FARTHER / _Head.middle[2])
    away = _Head.far.even * _Head.middle[2]  # the calm distance: the turn would shake with the measured one
    for calm, value, middle in ((_Head.right, x, _Head.middle[0]), (_Head.up, y, _Head.middle[1])):
        calm.measured(
            max(-MOST, min(MOST, math.atan2(value - middle, away) * props.strength)), now, hold / away * props.strength
        )


def _follow(now: float, passed: float) -> None:
    props = bpy.context.window_manager.fork_parallax
    if _Head.middle is None or now - _Head.seen > GONE:
        _Head.right.rest(0.0), _Head.up.rest(0.0), _Head.far.rest(1.0)
    _Head.smooth = [_Head.right.step(passed, props.smoothness), _Head.up.step(passed, props.smoothness)]
    far = _Head.far.step(passed, props.smoothness)
    _View.upright.goal = 1.0 if props.points == "TWO" else 0.0
    _View.upright.step(passed, props.smoothness)
    _Head.zoom = max(ZOOM[0], min(ZOOM[1], max(far, 0.05) ** props.zoom))


_last = 0.0


def _tick():
    global _last
    if not running:
        return None
    try:
        now = time.perf_counter()
        passed, _last = min(now - _last, 0.1), now
        if _program is None:
            if parts.busy():
                _say(parts.doing or "Fetching")
                return 0.2
            if not parts.there():
                stop("Could not be fetched: " + (parts.failed or "unknown reason"))
                return None
            _open_camera()
            _say("Opening the camera")
        if complaint := _listen(now):
            stop(complaint)
            return None
        if not _Head.seen:
            return STEP
        _follow(now, passed)
        why = _turn(now)
        if why:
            _say(why)
        elif _Head.now is None or now - _Head.seen > GONE:
            _say("No face in the picture")
        else:
            _say("Follows your head")
    except Exception as error:
        import traceback

        traceback.print_exc()
        stop(f"Stopped by a fault: {error}")
        return None
    return 0.0 if _View.navigating else STEP  # before every picture


@persistent
def before_save(*_) -> None:
    if running:
        put_back()  # the next step lays it on again


@persistent
def after_load(*_) -> None:
    if not running:
        window.remove()  # the file was saved while the view was a window


@persistent
def before_load(*_) -> None:
    if running:
        stop("Off: another file was opened")


def register() -> None:
    bpy.app.handlers.save_pre.append(before_save)
    bpy.app.handlers.load_pre.append(before_load)
    bpy.app.handlers.load_post.append(after_load)


def unregister() -> None:
    from bonsai.bim.module.project import nav_proxy

    if nav_proxy.is_quitting():  # the model is partly gone; only the camera has to go off
        _close_camera()
    elif running:
        stop()
    bpy.app.handlers.save_pre.remove(before_save)
    bpy.app.handlers.load_pre.remove(before_load)
    bpy.app.handlers.load_post.remove(after_load)
