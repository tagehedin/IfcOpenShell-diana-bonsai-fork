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

"""Simple (diana-bonsai-fork): a calm workspace where the model fills the window.

overlay.py  the ladder of storeys, the bar of things to build and the switch between modes, drawn over the 3D view
build.py    the things on the bar: first press takes the tool, the next draws
card.py     the card beside the selected object; CARDS lists what it offers for each class
storeys.py  one click: draw on this storey, and hide what is above it
storey_edit.py  the plus, the padlock and typing in the ladder
modes.py    Model, Drawings, Sheets, Clashes: each a workspace, made when it is missing
keys.py     1 to 9 in Simple only; left alone where another add-on or the user has them
"""

import bpy

from . import build, card, keys, modes, overlay, storey_edit, storeys

classes = (
    build.Build,
    build.StepType,
    build.Settings,
    card.Number,
    card.ChangeType,
    card.Hide,
    card.ClipHere,
    storeys.GoToStorey,
    storey_edit.AddStorey,
    storey_edit.EditStorey,
    storey_edit.StoreyText,
    storey_edit.LockStoreys,
    modes.SwitchMode,
    overlay.Press,
    overlay.SimpleOverlay,
    overlay.SimpleOverlayGroup,
)


def register():
    bpy.types.VIEW3D_MT_editor_menus.append(modes.draw_header)
    storey_edit.register()
    keys.register()


def unregister():
    keys.unregister()
    modes.stop()
    overlay.forget()
    storey_edit.unregister()
    bpy.types.VIEW3D_MT_editor_menus.remove(modes.draw_header)
