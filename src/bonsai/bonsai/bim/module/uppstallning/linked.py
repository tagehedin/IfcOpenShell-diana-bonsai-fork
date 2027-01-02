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
"""Linked models as data: which are placed where, their IFC opened once, and their coordinates in the 3D view (fork).

Martin 2026-12-23: every tool works with linked models, there is no central file."""

from __future__ import annotations

import json
import mmap
import os
import re
from collections import Counter
from dataclasses import dataclass

import ifcopenshell
import ifcopenshell.util.geolocation as geolocation
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool

_files: dict[str, tuple] = {}  # path -> (stamp, {pattern: found}, file)


@dataclass
class Placement:
    """A linked model, once for every time it is placed."""

    name: str
    path: str
    key: str  # the same every time the project is opened
    moved: np.ndarray

    @property
    def mirrored(self) -> bool:
        return bool(np.linalg.det(self.moved[:3, :3]) < 0)


def placements() -> list[Placement]:
    """The linked models that are drawn."""
    out, times = [], Counter()
    for link in tool.Project.get_project_props().links:
        path = str(tool.Project.get_link_ifc_path(link.filepath))
        times[path] += 1
        if not link.include_in_drawings:
            continue
        reference = tool.Project.get_link_reference(link)
        numbers = (reference[1] if reference is not None else link.transformation) or ""
        try:
            moved = np.array([float(n) for n in numbers.split(",")]).reshape(4, 4)
        except ValueError:  # not moved: no matrix, or the reference is only a number
            moved = np.eye(4)
        name = os.path.basename(path)
        key = f"{name}#{reference.id()}" if reference is not None else f"{name}-{times[path]}"
        out.append(Placement(name, path, key, moved))
    return out


def open_file(path: str, classes: str):
    """The linked file, read once and again when it has changed. None when it has none of the classes
    ("IFCDOORTYPE|IFCSPACE"): a big model is not opened for nothing."""
    stat = os.stat(path)
    stamp = stat.st_mtime_ns, stat.st_size
    if path not in _files or _files[path][0] != stamp:
        _files[path] = stamp, {}, None
    _stamp, looked, file = _files[path]
    if file is None:
        if classes not in looked:
            looked[classes] = True
            if path.lower().endswith(".ifc") and stat.st_size:
                with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as text:
                    looked[classes] = re.search(rb"\b(?:%s)\s*\(" % classes.encode(), text) is not None
        if not looked[classes]:
            return None
        file = ifcopenshell.open(path)
        _files[path] = stamp, looked, file
    return file


def to_view(place: Placement, file) -> np.ndarray:
    """The file's own coordinates (metres) -> the 3D view. As tool.Project.calculate_link_matrix, for coordinates
    straight from the IFC instead of from the link's cache."""
    from bonsai.bim.module.project import link_place

    project, cache = link_place.ours(), _cache(place.path)
    scale = ifcopenshell.util.unit.calculate_unit_scale(file)
    zero = [c * scale for c in geolocation.auto_xyz2enh(file, 0, 0, 0, should_return_in_map_units=False)]
    by_map = link_place.on_map(project), link_place.origin(*zero, geolocation.get_grid_north(file))
    if cache is not None and not np.allclose(link_place.bases(project, cache, place.moved)[0], by_map[0]):
        return np.linalg.inv(link_place.on_axes(project)) @ place.moved
    return np.linalg.inv(by_map[0]) @ place.moved @ by_map[1]


def _cache(path: str) -> dict | None:
    """What the link's cache says about where the model is, None when it has never been loaded."""
    try:
        with open(f"{path}.cache.json", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def forget() -> None:
    _files.clear()
