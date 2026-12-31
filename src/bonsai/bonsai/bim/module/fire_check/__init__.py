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
"""Fire check for an architect: compartments, ways out and escape windows held against a country's rules, Sweden's BFS 2024:7 (Boverket's
fire regulation) first (fork, 2026-12-31).

rules/: what a country asks for, as data; sweden.py and its csv files. arithmetic.py: the sums, for any country.
fire_class.py: reads "EI2 30-S200", also for the drawings. walking.py: the distances.
compartments.py: a proposal from the rooms. read.py: the model, also in linked files. check.py: the rules against the model.
operator.py: the buttons. A check, never an approval."""

import bpy

from bonsai.bim.module.fire_check import operator
from bonsai.bim.module.fire_check.operator import card, way_of  # ruff: ignore[unused-import] - for the card and for drawing the ways

classes = operator.classes


def register():
    bpy.app.handlers.load_post.append(operator.forget)


def unregister():
    if operator.forget in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(operator.forget)
