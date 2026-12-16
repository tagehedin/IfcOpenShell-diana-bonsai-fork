# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin (fork)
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
# GNU Lesser General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Bonsai.  If not, see <http://www.gnu.org/licenses/>.

"""Fork (perf batch 2026-12-16, rank 3): cheap "how many objects are selected" for gizmo polls.

Blender asks every gizmo group's ``poll`` on every 3D-view redraw (each orbit frame) and on mouse moves.
Many Bonsai polls only show their icons for exactly one or two selected objects, but found that out with
``len(tool.Blender.get_selected_objects())``, which builds a Python list and a set of the whole selection.
With a storey (2,000 objects) or everything (20,000) selected, each frame paid that 10-15 times.

``selected_count(cap)`` gives the same number as ``len(tool.Blender.get_selected_objects())`` when it is
``<= cap`` and ``cap + 1`` for anything larger, after looking at no more than ``cap + 1`` visible selected
objects. It walks ``view_layer.objects.selected`` (Blender's selection flag, in C) and keeps the ones that
are visible in this 3D view (``visible_get()``, the same test Blender uses for ``context.selected_objects``).
If many selected objects are hidden it stops looking and counts the old way, so it never gets much slower
than before.

Use it only where Blender itself calls (gizmo group polls, gizmo draw/visibility checks). Operator polls can run
under ``context.temp_override(selected_objects=[...])``; this function reads the view layer's real selection and
would not see such an override, so operator polls keep ``tool.Blender.get_selected_objects()``.
"""

from __future__ import annotations

import bpy

import bonsai.tool as tool

# After this many selected-but-hidden objects, count the old way instead (keeps the rare
# "big hidden selection" case at the old cost instead of one visible_get() per object).
HIDDEN_SCAN_LIMIT = 16


def _slow_count(cap: int) -> int:
    return min(len(tool.Blender.get_selected_objects()), cap + 1)


def selected_count(cap: int = 2) -> int:
    """``len(tool.Blender.get_selected_objects())`` when that is <= ``cap``, otherwise ``cap + 1``."""
    context = bpy.context
    view_layer = getattr(context, "view_layer", None)
    # No screen means no screen context, so maybe no ``selected_objects`` (get_selected_objects then counts only
    # the active object). Testing for selected_objects directly would build the list we want to avoid.
    if view_layer is None or getattr(context, "screen", None) is None:
        return _slow_count(cap)
    active = tool.Blender.get_active_object()
    count = 0
    active_counted = False
    hidden = 0
    for obj in view_layer.objects.selected:
        if not obj.visible_get():
            hidden += 1
            if hidden > HIDDEN_SCAN_LIMIT:
                return _slow_count(cap)
            continue
        count += 1
        if count > cap:
            return cap + 1
        if active is not None and obj == active:
            active_counted = True
    if active is not None and not active_counted:
        count += 1  # get_selected_objects() always adds the active object
    return min(count, cap + 1)
