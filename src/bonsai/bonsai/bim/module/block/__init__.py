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

import bpy

from . import draw_tool, ifc_store, manage, notes, operator, prop, selection, ui

classes = (
    operator.CreateBlock,
    operator.PlaceBlock,
    operator.DissolveBlock,
    operator.RemoveBlock,
    operator.EnterBlockEdit,
    operator.ExitBlockEdit,
    operator.MirrorBlockInstance,
    operator.SelectBlockDefinition,
    operator.SyncBlock,
    manage.AddToBlock,
    manage.RemoveFromBlock,
    manage.ExcludeFromBlockCopy,
    manage.RestoreBlockCopy,
    manage.SelectBlockCopies,
    manage.RenameBlock,
    manage.DuplicateBlock,
    manage.MakeBlockCopyUnique,
    draw_tool.ForkBlockProperties,
    draw_tool.DrawBlock,
    draw_tool.MoveOrigin,
    draw_tool.TurnBlock,
    notes.RepeatNotes,
    prop.BIMBlockDefinition,
    prop.BIMBlockProperties,
    ui.BIM_PT_blocks,
    ui.BIM_UL_blocks,
)


def register():
    bpy.types.Scene.BIMBlockProperties = bpy.props.PointerProperty(type=prop.BIMBlockProperties)
    bpy.types.WindowManager.fork_block = bpy.props.PointerProperty(type=draw_tool.ForkBlockProperties)
    # Blocks are stored in the IFC: restore them when a .blend with an IFC project is opened.
    # (Opening an .ifc is handled at the end of bim.load_project_elements.)
    bpy.app.handlers.load_post.append(ifc_store.load_post)
    # A click on a block copy selects the whole copy (message bus; cleared on every file load).
    bpy.app.handlers.load_post.append(_subscribe_selection)
    bpy.app.handlers.depsgraph_update_post.append(selection.forget_when_deselected)
    selection.subscribe()


@bpy.app.handlers.persistent
def _subscribe_selection(*args) -> None:
    selection.subscribe()


def unregister():
    if ifc_store.load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(ifc_store.load_post)
    if _subscribe_selection in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_subscribe_selection)
    if selection.forget_when_deselected in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(selection.forget_when_deselected)
    selection.unsubscribe()
    draw_tool.stop_showing()
    del bpy.types.WindowManager.fork_block
    del bpy.types.Scene.BIMBlockProperties
