"""The button below Do Anything. In a flat view (a drawing, or a plan or side view of Blender's own) it locks the view to
2D: orbiting pans instead. After orbiting away it says 2D, and goes back to where one was
(fork, Martin 2026-12-30). The lock is Blender's own, one for each 3D view."""

import bpy
from mathutils import Quaternion

import bonsai.tool as tool

from . import modes

FLAT = 0.99999  # cosine
CLOSED = [[(5, 11), (19, 11), (19, 21), (5, 21), (5, 11)], [(8, 11), (8, 7), (10, 4), (14, 4), (16, 7), (16, 11)]]
OPEN = [[(5, 11), (19, 11), (19, 21), (5, 21), (5, 11)], [(8, 11), (8, 6), (10, 3), (14, 3), (16, 6)]]
BACK = [[(9, 5), (4, 10), (9, 15)], [(4, 10), (15, 10), (20, 14), (20, 20)]]
_last: dict[int, tuple] = {}  # view: (rotation, location, distance) of the last flat view that is not a drawing


def forget() -> None:
    _last.clear()


def _drawing_camera():
    """The camera of the drawing that is open."""
    if not tool.Ifc.get() or not (active := tool.Drawing.get_document_props().active_drawing_id):
        return None
    element = tool.Ifc.get_entity_by_id(active)
    return tool.Ifc.get_object(element) if element else None


def is_flat(context) -> bool:
    view = context.region_data
    if view.view_perspective == "CAMERA":
        camera = context.scene.camera
        return camera is not None and camera.type == "CAMERA" and camera.data.type == "ORTHO"
    if view.view_perspective != "ORTHO":
        return False
    return max(abs(c) for c in view.view_rotation.to_matrix().col[2]) > FLAT


def state(context) -> str:
    """LOCKED, FLAT or AWAY."""
    view = context.region_data
    if view.lock_rotation:
        return "LOCKED"
    if not is_flat(context):
        return "AWAY"
    if view.view_perspective == "ORTHO":
        _last[view.as_pointer()] = view.view_rotation.copy(), view.view_location.copy(), view.view_distance
    return "FLAT"


def offered(context) -> bool:
    return modes.mode_of(context.workspace) not in ("SHEETS", "") and context.region_data is not None


def about(context) -> str:
    return {
        "LOCKED": "The view is locked to 2D: the middle button pans. Click to be able to orbit again",
        "FLAT": "Lock the view to 2D: the middle button pans instead of orbiting",
        "AWAY": "Go back to 2D",
    }[state(context)]


def press(context) -> None:
    view, now = context.region_data, state(context)
    if now == "LOCKED":
        view.lock_rotation = False
    elif now == "FLAT":
        view.lock_rotation = True
    elif modes.mode_of(context.workspace) == "DRAWINGS" and (camera := _drawing_camera()) is not None:
        context.scene.camera = camera
        view.view_perspective = "CAMERA"
    else:
        rotation, location, distance = _last.get(view.as_pointer(), (Quaternion(), None, 0.0))
        view.view_perspective = "ORTHO"
        view.view_rotation = rotation
        if location is not None:
            view.view_location, view.view_distance = location, distance
    view.update()
    context.area.tag_redraw()


class PanWhenLocked(bpy.types.Operator):
    """Where the view is locked to 2D, what else orbits pans, as Shift and the middle button do (Martin 2026-12-30)."""

    bl_idname = "bim.fork_simple_pan_when_locked"
    bl_label = "Pan"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):  # otherwise the press goes on to Blender's own orbiting
        view, space = context.region_data, context.space_data
        return bool(view and view.lock_rotation and space.type == "VIEW_3D" and not space.region_quadviews)

    def invoke(self, context, event):
        bpy.ops.view3d.move("INVOKE_DEFAULT")
        return {"FINISHED"}


def draw(s, context, x1: float, top: float) -> None:
    """x1, top: the lower right corner of Do Anything, with the room between them taken off."""
    from . import overlay as o

    now, u, size = state(context), s.u, 11 * s.u
    words = {"LOCKED": "2D Locked", "FLAT": "Lock 2D", "AWAY": "Back to 2D"}[now]
    wide = o._width(words, size) + 40 * u
    x0, y0 = x1 - wide, top - 26 * u
    on = now == "LOCKED"
    o._card(x0 - 3 * u, y0 - 3 * u, x1 + 3 * u, top + 3 * u, o.CARD, 8 * u)
    s.button(x0, y0, x1, top, ("flat",), o.HOT if on else None)
    colour = o.DARK if on else o.TEXT
    icon = {"LOCKED": CLOSED, "FLAT": OPEN, "AWAY": BACK}[now]
    o._icon(icon, x0 + 7 * u, top - 5 * u, 16 * u, colour)
    o._write(words, x0 + 29 * u, y0 + 9 * u, size, colour)
