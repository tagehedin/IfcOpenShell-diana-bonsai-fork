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

"""Hiding storeys of linked models without waiting (fork).

A linked model is one object, its handle, that draws the whole link. A storey inside it could only be hidden with the
flag on its collection, and then Blender works out the whole scene again (1.3 s for one storey, 22,000 linked objects)
and sends the storey to the graphics card anew when it is shown (6 s for all). Hiding an object that draws a part of
the link costs 0.09 s and keeps everything on the card.

So the first time a storey of a link is hidden, the link is divided: the handle draws nothing any more, and one object
per storey, a child of the handle, draws that storey. The handle stays what it was for everybody else: the link's place,
its eye, its ``instance_collection``. The parts follow it (``follow``). Which storeys are hidden is a list of names on
the handle, so it is saved with the file and undone with Ctrl+Z, and is kept per link when a file is linked twice."""

import bpy
from bpy.app.handlers import persistent
from mathutils import Matrix

HIDDEN = "fork_hidden_storeys"  # on the handle: names of the hidden storey collections. There: the link is divided
PART = "fork_link_storey"  # on a part: the name of the storey collection it draws
COLLECTION = "BBIM Link Storeys"
LOOKS = ("display_type", "hide_select", "color", "show_in_front")

_busy = False


def is_part(obj) -> bool:
    return obj is not None and PART in obj


def is_divided(handle) -> bool:
    return handle is not None and HIDDEN in handle


def _all_parts() -> list:
    col = bpy.data.collections.get(COLLECTION)
    return [o for o in col.objects if PART in o] if col is not None and col.library is None else []


def parts(handle) -> dict:
    return {o[PART]: o for o in _all_parts() if o.parent == handle}


def hidden(handle) -> set[str]:
    """Names of the storey collections of this link that are hidden, whichever way."""
    found = set(handle.get(HIDDEN) or ())
    if col := handle.instance_collection:
        found.update(c.name for c in col.children if c.hide_viewport)
    return found


def is_hidden(handle, storey_col) -> bool:
    return storey_col.hide_viewport or storey_col.name in (handle.get(HIDDEN) or ())


def wants_hidden(part) -> bool:
    """A part is hidden with its storey, and with its link."""
    handle = part.parent
    return handle is None or part[PART] in (handle.get(HIDDEN) or ()) or _hide_get(handle)


def _hide_get(obj) -> bool:
    return obj.name in bpy.context.view_layer.objects and obj.hide_get()


def _divide(handle) -> bool:
    """False when it can't be: something in the link lies outside the storeys."""
    root = handle.instance_collection
    if root is None or not root.children or len(root.objects):
        return False
    col = bpy.data.collections.get(COLLECTION) or bpy.data.collections.new(COLLECTION)
    if bpy.context.scene.collection.children.get(col.name) is None:
        bpy.context.scene.collection.children.link(col)
    was = [c.name for c in root.children if c.hide_viewport]
    old = parts(handle)
    for storey in root.children:
        if (part := old.pop(storey.name, None)) is None:
            part = bpy.data.objects.new(f"{storey.name} ({handle.name})", None)
            part[PART] = storey.name
            col.objects.link(part)
        part.instance_type = "COLLECTION"
        part.instance_collection = storey
        part.empty_display_size = 0.01
        part.parent = handle
        part.matrix_parent_inverse = Matrix()
        part.matrix_basis = Matrix.Translation(storey.instance_offset - root.instance_offset)
        part.lock_location = part.lock_rotation = part.lock_scale = (True, True, True)
        if storey.hide_viewport:
            storey.hide_viewport = False
    for part in old.values():
        bpy.data.objects.remove(part)
    handle[HIDDEN] = was
    handle.instance_type = "NONE"
    return True


def divide(handles) -> None:
    """All of them in one go: every new object makes Blender work out the scene once more."""
    for handle in handles:
        if handle is not None and not is_divided(handle):
            _divide(handle)


def set_hidden(handle, change: dict[str, bool]) -> None:
    """{name of the storey collection: hidden}"""
    root = handle.instance_collection
    if root is None:
        return
    have = hidden(handle)
    want = (have | {n for n, h in change.items() if h}) - {n for n, h in change.items() if not h}
    if want == have:
        return
    if not is_divided(handle) and not _divide(handle):
        for storey in root.children:
            if storey.name in change and storey.hide_viewport != change[storey.name]:
                storey.hide_viewport = change[storey.name]
        return
    for storey in root.children:  # by a tool that knows only the collection's own flag
        if storey.hide_viewport:
            storey.hide_viewport = False
    handle[HIDDEN] = sorted(want)
    follow()


def forget(handle) -> None:
    """Before the link is unloaded."""
    for part in parts(handle).values():
        bpy.data.objects.remove(part)


def follow() -> None:
    """The parts do what the handle does: its eye, its looks. A click on a part selects the link."""
    global _busy
    if _busy or not (found := _all_parts()):
        return
    from bonsai.bim.module.project import nav_proxy

    _busy = True
    try:
        simplified, layer = nav_proxy._State.shell_on, bpy.context.view_layer
        for part in found:
            handle = part.parent
            if part.name not in layer.objects:
                continue
            if handle is None or HIDDEN not in handle:
                if not bpy.app.timers.is_registered(_clean):
                    bpy.app.timers.register(_clean, first_interval=0.0)
                continue
            for look in LOOKS:
                a, b = getattr(handle, look), getattr(part, look)
                if (tuple(a) != tuple(b)) if look == "color" else a != b:
                    setattr(part, look, a)
            if part.select_get():
                if layer.objects.active == part:
                    layer.objects.active = handle
                part.select_set(False)
                handle.select_set(True)
            if not simplified and part.hide_get() != (want := wants_hidden(part)):
                part.hide_set(want)
    finally:
        _busy = False


def _clean() -> None:
    """Parts whose link is gone."""
    for part in _all_parts():
        if part.parent is None or HIDDEN not in part.parent:
            bpy.data.objects.remove(part)


@persistent
def depsgraph_update_post(scene=None, depsgraph=None) -> None:
    follow()


def register() -> None:
    bpy.app.handlers.depsgraph_update_post.append(depsgraph_update_post)


def unregister() -> None:
    if depsgraph_update_post in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(depsgraph_update_post)
