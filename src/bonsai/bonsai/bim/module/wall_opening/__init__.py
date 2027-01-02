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
"""An opening in a wall without a door or a window (fork, 2027-01-02): a passage, a hatch. It is pointed at and measured
from the corner as a door is. builder.py: IFC. operator.py: drawing it, and taking it away."""

import bpy

from . import operator

classes = (operator.ForkWallOpeningProperties, operator.DrawWallOpening, operator.FillWallOpening)


def register():
    bpy.types.WindowManager.fork_wall_opening = bpy.props.PointerProperty(type=operator.ForkWallOpeningProperties)


def unregister():
    del bpy.types.WindowManager.fork_wall_opening
