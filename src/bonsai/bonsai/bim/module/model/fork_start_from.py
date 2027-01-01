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
"""Starting at a distance from something that is there (B while drawing, fork 2027-01-01).

A wall rarely starts in a corner that can be snapped to; the drawing says 3012 from the concrete wall. B on a point makes
it the one that is measured from: a length is typed, or the next point clicked, and only there the drawing starts.
B once more measures on from there, as 3012 that way and then 4600 up."""

import bonsai.tool as tool

MARK = "fork_measured_from"
HINT = {"Start at a Distance from Here": {"icons": True, "keys": ["EVENT_B"]}}


def _points():
    data = tool.Model.get_polyline_props().insertion_polyline
    return data[0].polyline_points if data else None


def waiting() -> bool:
    """Is the only point so far one that is measured from, which the drawing does not start in?"""
    points = _points()
    return bool(points) and len(points) == 1 and bool(points[0].get(MARK))


def drop() -> None:
    """Called when a point has come: what it was measured from has done its work."""
    points = _points()
    if points and len(points) == 2 and points[0].get(MARK):
        points.remove(0)
        points[0].dim = points[0].angle = ""


def read(tool_, event) -> bool:
    """Is this event for us? Called before the tool gets to see it."""
    if event.type != "B" or event.ctrl or event.alt or event.oskey or tool_.tool_state.is_input_on:
        return False
    if event.value != "PRESS" or event.is_repeat:
        return True
    points = _points()
    if points and len(points) > 1:
        tool_.report({"INFO"}, "B is for where the drawing starts. It has started already")
        return True
    if waiting():  # another one instead
        points.remove(0)
    if not _points():
        tool.Polyline.insert_polyline_point(tool_.input_ui, tool_.tool_state)
    if points := _points():
        points[0][MARK] = 1
        tool_.report({"INFO"}, "Measured from here: type a length, or click where it starts")
    tool.Blender.update_viewport()
    return True
