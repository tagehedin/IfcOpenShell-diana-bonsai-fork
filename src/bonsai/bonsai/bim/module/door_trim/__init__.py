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
"""Door foder that can follow the wall, in the door type, with type variants per wall (diana-bonsai-fork,
2026-12-17). The karm depth is always the type's own. A bolt-on module; see logic.py for the design."""

from . import operator, ui

classes = (
    operator.EnableDoorFoder,
    operator.DisableDoorFoder,
    operator.SetDoorFoderSides,
    operator.FitDoorFoder,
    operator.CreateDoorFoderVariant,
    operator.RebuildDoorFoder,
    operator.SelectMismatchedDoors,
    ui.BIM_PT_door_foder,
)


def register():
    pass


def unregister():
    pass
