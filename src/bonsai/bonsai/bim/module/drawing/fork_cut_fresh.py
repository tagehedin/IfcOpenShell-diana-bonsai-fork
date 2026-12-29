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
"""What an open drawing cuts follows every change of the model. Bonsai keeps each element's cut until it is selected or
the camera moves, so a new door had no hole and a removed one left its hole behind (fork).

Selected objects are cut again for every picture as it is, so while one of them is moved nothing else is done over."""

import bpy
from bpy.app.handlers import persistent

import bonsai.tool as tool


def _forget_all() -> None:
    from .data import DecoratorData

    for cache in (DecoratorData.cut_cache, DecoratorData.slice_cache, DecoratorData.fill_cache):
        cache.clear()
    DecoratorData.cut_assembled = None


@persistent
def after_change(scene, depsgraph) -> None:
    from .data import DecoratorData
    from .decoration import CutDecorator

    if not CutDecorator.installed or DecoratorData.cut_assembled is None and not DecoratorData.cut_cache:
        return
    for update in depsgraph.updates:
        obj = update.id
        if not isinstance(obj, bpy.types.Object) or not (update.is_updated_geometry or update.is_updated_transform):
            continue
        if obj.type != "MESH" or not (element_id := tool.Blender.get_ifc_definition_id(obj.original)):
            continue
        for cache in _caches(DecoratorData):
            cache.pop(element_id, None)
        if not obj.original.select_get():  # also when Bonsai has emptied the caches: it leaves what was put together
            DecoratorData.cut_assembled = None


def _caches(data) -> tuple[dict, ...]:
    return data.cut_cache, data.slice_cache, data.fill_cache


@persistent
def after_undo(*_args) -> None:
    from .decoration import CutDecorator

    if CutDecorator.installed:
        _forget_all()


def register() -> None:
    bpy.app.handlers.depsgraph_update_post.append(after_change)
    bpy.app.handlers.undo_post.append(after_undo)
    bpy.app.handlers.redo_post.append(after_undo)


def unregister() -> None:
    bpy.app.handlers.depsgraph_update_post.remove(after_change)
    bpy.app.handlers.undo_post.remove(after_undo)
    bpy.app.handlers.redo_post.remove(after_undo)
