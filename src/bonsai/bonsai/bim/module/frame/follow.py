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
"""Frames that follow their walls and floors (fork, 2026-12-31). At the end of every operator, in the same undo step."""

from __future__ import annotations

import bpy
from bpy.app.handlers import persistent

import bonsai.tool as tool
from bonsai.bim.module.frame import builder, read
from bonsai.bim.module.frame.wall import CannotStand
from bonsai.bim.module.railing import follow as shared

_looks: dict = {}  # object name: how it looked last time
_file = None
_busy = False
_before = None


def _changed() -> bool:
    """Whether a wall, floor or roof looks different from last time. Quick, and nothing at all without frames."""
    global _file
    ifc_file = tool.Ifc.get()
    if ifc_file is None or not builder.all_frames():
        return False
    now = {}
    for ifc_class in ("IfcWall", "IfcSlab", "IfcRoof"):
        for element in ifc_file.by_type(ifc_class):
            obj = tool.Ifc.get_object(element)
            if read._mesh(obj) and not shared._editing(obj):
                kind = element.PredefinedType if hasattr(element, "PredefinedType") else ""
                now[element.id()] = (shared._look_of(obj), kind, len(element.HasOpenings or ()))
            elif element.id() in _looks:
                now[element.id()] = _looks[element.id()]
    first = _file is not ifc_file or not _looks
    different = now != _looks
    _file = ifc_file
    _looks.clear()
    _looks.update(now)
    return different and not first


def note() -> None:
    _changed()


def follow() -> list[str]:
    from bonsai.bim.module.frame import operator

    bpy.context.view_layer.update()
    if not _changed():
        return []
    told, house = [], None
    for assembly in list(builder.all_frames()):
        host, data = builder.host_of(assembly), builder.data_of(assembly)
        if host is None:  # its wall was deleted
            builder.remove(assembly)
            continue
        house = house or operator.open_house()
        try:
            if builder.seen(house, host) == data["seen"]:
                continue
            _assembly, new = builder.make(house, host, data["material"], data["posts"])
        except CannotStand as error:
            told.append(f"The frame of {builder.label(host)} was left as it was: {error}")
            continue
        if abs(new["price"] - data["price"]) >= 1:
            told.append(f"The frame of {builder.label(host)} was worked out again: {operator.kronor(data['price'])} became {operator.kronor(new['price'])}")  # fmt: skip
    from bonsai.bim.module.frame import tell

    tell.again()
    return told


class FramesFollow(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_frames_follow"
    bl_label = "Frames Follow"
    bl_description = "Work out the frames again whose wall or floor was moved"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def _execute(self, context):
        return {"FINISHED"}  # what is to be done is done at the end of every operator, so of this one too


def after_move() -> None:
    """The last step of every move by key: in the same undo step."""
    try:
        if _busy or not builder.all_frames():
            return
        bpy.context.view_layer.update()
        before = dict(_looks)
        if _changed():
            _looks.clear()
            _looks.update(before)
            bpy.ops.bim.fork_frames_follow()
    except Exception as error:
        print(f"[Frame] could not follow: {error!r}")


def before_end(operator) -> None:
    global _busy
    if _before:
        _before(operator)
    if _busy:
        return
    _busy = True
    try:
        for text in follow()[:3]:
            operator.report({"INFO"}, text)
    except Exception as error:  # what the user did must never fail because of a frame
        print(f"[Frame] could not follow: {error!r}")
    finally:
        _busy = False


@persistent
def _again(*_args) -> None:
    """A file was opened, or something was undone: what is there now is as it should be."""
    global _file
    _looks.clear()
    _file = None


@persistent
def _first(*_args) -> None:
    _again()
    bpy.context.window_manager.fork_frame_alone = any("fork_frame_hid" in o for o in bpy.data.objects)
    bpy.app.timers.register(_note_later, first_interval=2.0)


def _note_later() -> None:
    try:
        note()
    except Exception as error:
        print(f"[Frame] {error!r}")


@persistent
def _undone(*_args) -> None:
    _again()
    _note_later()


def _handlers():
    h = bpy.app.handlers
    return ((h.load_post, _first), (h.undo_post, _undone), (h.redo_post, _undone))


def install() -> None:
    global _before
    from bonsai.bim.ifc import IfcStore

    _before = IfcStore.before_end
    IfcStore.before_end = before_end
    for handlers, function in _handlers():
        if function not in handlers:
            handlers.append(function)


def uninstall() -> None:
    from bonsai.bim.ifc import IfcStore

    IfcStore.before_end = _before
    for handlers, function in _handlers():
        if function in handlers:
            handlers.remove(function)
