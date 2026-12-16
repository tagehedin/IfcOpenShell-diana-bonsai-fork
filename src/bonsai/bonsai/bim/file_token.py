# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin (diana-bonsai-fork)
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

"""diana-bonsai-fork: a cache key for "which IFC file is this", safe against address reuse.

Several fork caches used ``id(ifc_file)`` to notice that another IFC was loaded. Python reuses the address of a
freed object, so a newly loaded file can get the same id as the one before it (seen in the perf round 2 review:
the profile list showed the previous file's profiles). ``file_token`` gives every file object its own number that
is never handed out again. The file is held only weakly, so a closed model is not kept in memory.
"""

from __future__ import annotations

import itertools
import weakref

import ifcopenshell

_tokens: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_counter = itertools.count(1)


def file_token(ifc_file: ifcopenshell.file | None) -> int:
    """0 for no file; otherwise a number unique to this file object for the whole Blender session."""
    if ifc_file is None:
        return 0
    try:
        token = _tokens.get(ifc_file)
        if token is None:
            token = _tokens[ifc_file] = next(_counter)
        return token
    except TypeError:  # not weak-referenceable (never seen); fall back to the old behaviour
        return id(ifc_file)
