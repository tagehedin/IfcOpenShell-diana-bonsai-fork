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
"""Daylight (fork, 2026-12-31): the daylight factor of every room, straight from the model.

rays.py: rays against triangles. factor.py: the arithmetic. model.py: rooms, glass and shade from the IFC files.
rules/: what a country asks for. judge.py: the answer. operator.py: the button. An early estimate, no proof."""

from bonsai.bim.module.daylight import operator

card = operator.card
classes = operator.classes


def register():
    pass


def unregister():
    operator.model.forget()
