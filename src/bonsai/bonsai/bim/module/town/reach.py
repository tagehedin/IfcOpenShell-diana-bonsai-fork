# Bonsai - OpenBIM Blender Add-on
# This file is part of Bonsai.
#
# Bonsai is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

"""How far the 3D views see. Blender cuts everything beyond 1 km, which is most of a town (fork, 2026-12-26)."""

import bpy


def see(metres: float) -> None:
    """All 3D views see things of this size as a whole. Never less far than before."""
    if metres < 300:
        return
    end = max(1000.0, metres * 10)
    for screen in bpy.data.screens:
        for area in screen.areas:
            for space in area.spaces:
                if space.type == "VIEW_3D" and space.clip_end < end:
                    space.clip_end = end
                    # The farther it sees, the less it can tell surfaces near each other apart, unless it starts later.
                    space.clip_start = max(space.clip_start, min(1.0, end / 50000))
