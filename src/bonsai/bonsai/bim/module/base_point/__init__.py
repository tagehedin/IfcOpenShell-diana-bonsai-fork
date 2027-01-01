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

"""A base point: the slice of pie that shows that the models of a project lie right (fork, 2027-01-01)."""

import bpy

from bonsai.bim.module.base_point import operator

classes = (operator.ForkBasePointProperties, operator.PutBasePoint, operator.PlaceOnMap)


def register():
    bpy.types.WindowManager.fork_base_point = bpy.props.PointerProperty(type=operator.ForkBasePointProperties)


def unregister():
    del bpy.types.WindowManager.fork_base_point
