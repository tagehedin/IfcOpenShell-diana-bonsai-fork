# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Dion Moult <dion@thinkmoult.com>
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
"""Publish Drawing Set (diana-bonsai-fork, audit 2612 proposal 7): rebuild drawings, build sheets, one PDF per
sheet in the right font, a merged PDF, DXF per drawing and a ritningsförteckning, into one timestamped folder.
Logic in publish.py, PDF printing in pdf.py; a bolt-on module so upstream merges never touch it."""

import bpy

from . import operator, prop, ui

classes = (
    prop.BIMPublishSetProperties,
    operator.PublishDrawingSet,
    operator.OpenPublishFolder,
    ui.BIM_PT_publish_drawing_set,
)


def register():
    bpy.types.Scene.BIMPublishSetProperties = bpy.props.PointerProperty(type=prop.BIMPublishSetProperties)


def unregister():
    del bpy.types.Scene.BIMPublishSetProperties
