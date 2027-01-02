# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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

"""Dimensions that know what they measure (diana-bonsai-fork, Martin 2026-12-29).

Click two places in a drawing, then where the line goes. The places are found on what the drawing shows: corners and
faces, also in linked files (snap.py). Each point remembers its element and the place in it (references.py), so the
dimension follows what is moved, and with one of the elements selected its numbers can be typed: the element moves
(values.py). clear_space.py draws the arrows with the least free space, guides.py turning circles and possible doors. A padlock keeps a distance: one moves, the other follows (locks.py). Elements in linked files are measured, but they are not followed and cannot be moved from here.
"""

from . import clear_space, grid_lines, guides, lock_view, locks, operator, values

classes = (operator.MakeDimension, operator.DrawDimension, operator.FollowMoved, clear_space.MakeClearSpace, clear_space.DrawClearSpace, guides.MakeGuide, guides.DrawTurningCircle, guides.DrawPossibleDoor, grid_lines.DimensionGrid, values.MoveToDistance, values.TypeDistance, locks.LockDimension, locks.HoldLocks)  # fmt: skip


def register():
    pass


def unregister():
    locks.forget()
    lock_view.forget()
