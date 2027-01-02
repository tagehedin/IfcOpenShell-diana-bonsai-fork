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

"""Numbers of rooms, apartments and doors on another storey. Pure rules, no model."""

from __future__ import annotations

import re


def storey_number(name: str) -> str:
    """PLAN 11 -> 11, Plan 2 -> 2, 03 Våning -> 03. Empty: the name has no number."""
    found = re.findall(r"\d+", name or "")
    return found[-1] if found else ""


def renumber(text: str, old: str, new: str) -> str:
    """1101-2 on storey 11 is 1201-2 on storey 12. What does not begin with the storey's number and go on with a figure is
    no number of that kind, and stays."""
    if not text or not old or not new or not re.match(re.escape(old) + r"\d", text):
        return text
    return new + text[len(old) :]


def is_door_number(text: str, old: str) -> bool:
    """1101-A or 1101. An element's Tag can also be the number another program gave it, 1123456: that one stays."""
    return bool(old and text and re.fullmatch(re.escape(old) + r"\d{1,2}(\D.*)?", text))


def swap_ids(text: str, ids: dict[str, str]) -> str:
    """Data that points at something that was copied too points at the copy of it."""
    return re.sub(
        r"(?<![0-9A-Za-z_$])[0-9A-Za-z_$]{22}(?![0-9A-Za-z_$])", lambda m: ids.get(m.group(0), m.group(0)), text
    )
