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

# This file was generated with the assistance of an AI coding tool.
"""A wall or floor type from one line of text (diana-bonsai-fork, 2026-12-24).

"18 Cederpanel, 18 Luft, 105 Regel, 12 Plywood" makes the type, its layers and the materials that are not in the
project yet. The button stands beside the type list of the wall and slab tools."""

from . import operator

classes = (operator.LayeredType,)


def register():
    pass


def unregister():
    pass
