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
"""Rafters and other timbers of a roof slope (fork, 2027-01-02).

logic.py: where they lie and how they are cut, without Blender. builder.py: IFC. follow.py: they follow the roof.
select.py: one click takes all of a slope. operator.py: the window. Nothing here works out what a timber carries."""

import bpy

from bonsai.bim.module.rafters import follow, operator, select

classes = (*operator.classes, follow.RaftersFollow)


def register():
    bpy.types.WindowManager.fork_rafters = bpy.props.PointerProperty(type=operator.ForkRafterProperties)
    follow.install()
    select.subscribe()


def unregister():
    select.unsubscribe()
    follow.uninstall()
    del bpy.types.WindowManager.fork_rafters
