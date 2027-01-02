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
"""Rafters that follow their roof (fork, 2027-01-02): laid again when the slope, one beside it or a hole in it changes, at
the end of the same operator, so that one undo takes both back. What was moved or deleted by hand stays as it is."""

from __future__ import annotations

import bpy
from bpy.app.handlers import persistent

import bonsai.tool as tool
from bonsai.bim.module.rafters import builder
from bonsai.bim.module.rafters.logic import RoofError
from bonsai.bim.module.railing import follow as shared

_looks: dict = {}  # id of a slope: how it looked last time
_file = None
_busy = False
_before = None


def _look() -> dict:
    now = {}
    for element in tool.Ifc.get().by_type("IfcSlab"):
        if not builder.is_slope(element):
            continue
        obj = tool.Ifc.get_object(element)
        if obj.data.polygons and not shared._editing(obj):
            # a hole under a thing that fills it all is in the mesh as well; the count is for one not cut yet
            now[element.id()] = shared._look_of(obj), len(getattr(element, "HasOpenings", None) or ())
        elif element.id() in _looks:
            now[element.id()] = _looks[element.id()]
    return now


def _changed() -> bool:
    """Whether a slope looks different from last time. Nothing at all is done without rafters."""
    global _file
    ifc_file = tool.Ifc.get()
    if ifc_file is None or not builder.groups():
        return False
    now = _look()
    first = _file is not ifc_file or not _looks
    different = now != _looks
    _file = ifc_file
    _looks.clear()
    _looks.update(now)
    return different and not first


def note() -> None:
    """What is there now is as it should be."""
    _changed()


def name_of(group) -> str:
    where = ""
    container = builder.ifcopenshell.util.element.get_container(group)
    if container is not None and container.Name:
        where = f" on {container.Name}"
    return f"the rafters{where}"


def again(only=None) -> list[str]:
    """Lay those anew whose roof looks different from when they were made. Returns what there is to tell."""
    told, every, maker = [], None, None
    for group in list(builder.groups()):
        if only is not None and group.id() not in only:
            continue
        data = builder.data_of(group)
        hosts = builder.hosts_of(data)
        if not hosts:
            builder.remove(group)
            told.append("The rafters went with their roof")
            continue
        if not builder.parts_of(group) and data["made"]:  # all of them were deleted: they are not wanted
            builder.remove(group)
            continue
        every = every if every is not None else builder.read_all()
        own = [every[h.id()] for h in hosts if h.id() in every]
        if len(own) < len(hosts):
            told.append(f"The roof's outline can't be read: {name_of(group)} stay as they were")
            continue
        settings = builder.settings_of(data)
        try:
            _timbers, seen = builder.layout(own, settings, every, data, group)
            if seen == data["seen"]:
                continue
            maker = maker or builder.Maker()
            done = builder.make(own, settings, every, group, maker=maker)
        except RoofError as error:
            told.append(f"{name_of(group).capitalize()} stay as they were: {error}")
            continue
        words = f"{done['count']} rafters laid again after the roof"
        if done["by_hand"]:
            words += f". {done['by_hand']} moved or deleted by hand stay as you left them"
        told.append(words)
    return told


def follow() -> list[str]:
    if not builder.groups():
        return []
    bpy.context.view_layer.update()
    return again() if _changed() else []


class RaftersFollow(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_rafters_follow"
    bl_label = "Rafters Follow"
    bl_description = "Lay the rafters again whose roof was moved"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def _execute(self, context):
        return {"FINISHED"}  # what is to be done is done at the end of every operator, so of this one too


def after_move() -> None:
    """The last step of every move by key: in the same undo step."""
    try:
        if _busy or not builder.groups():
            return
        bpy.context.view_layer.update()
        before = dict(_looks)
        if _changed():
            _looks.clear()
            _looks.update(before)
            bpy.ops.bim.fork_rafters_follow()
    except Exception as error:
        print(f"[Rafters] could not follow: {error!r}")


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
    except Exception as error:  # what the user did must never fail because of a rafter
        print(f"[Rafters] could not follow: {error!r}")
    finally:
        _busy = False


@persistent
def _again(*_args) -> None:
    """A file was opened, or something was undone: what is there now is as it should be."""
    global _file
    _looks.clear()
    _file = None
    builder._groups = (None, [])


@persistent
def _first(*_args) -> None:
    from bonsai.bim.module.rafters import select

    _again()
    select.subscribe()
    bpy.app.timers.register(_note_later, first_interval=2.0)


def _note_later() -> None:
    try:
        note()
    except Exception as error:
        print(f"[Rafters] {error!r}")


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
