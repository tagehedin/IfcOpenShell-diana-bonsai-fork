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

# This file was generated with the assistance of an AI coding tool.
"""Where a linked model stands (fork, 2027-01-02).

Two models that both have map coordinates are placed by the map, and two that have none by their own axes. When only
one of them has map coordinates there is no map in common. Bonsai then took the other one's own axes for the map, and a
structural model without map coordinates landed thousands of kilometres away the next time it was loaded, as soon as
the project had been given its place on the map. Some models are drawn in map coordinates without saying so; they belong
by the map. So: by the map, unless that puts the model far away and the two models' own axes don't."""

from math import radians

import ifcopenshell.util.geolocation as geolocation
import ifcopenshell.util.shape_builder
import numpy as np

FAR = 10000.0  # metres: no two models of one project stand so far from each other


def origin(e: float, n: float, h: float, north: float) -> np.ndarray:
    m = np.array(ifcopenshell.util.shape_builder.np_rotation_matrix(radians(-north), 4, "Z"), float)
    m[:3, 3] = e, n, h
    return m


def _numbers(text) -> list[float]:
    return [float(v) for v in str(text or "0,0,0").split(",")]


def on_map(data: dict) -> np.ndarray:
    """A model's 3D view -> the map, metres. data: what a link's .ifc.cache.json says, or ours()."""
    return origin(*_numbers(data.get("model_origin_si")), float(data.get("model_project_north") or 0.0))


def on_axes(data: dict) -> np.ndarray:
    """A model's 3D view -> the file's own axes, metres."""
    if not data.get("model_is_georeferenced"):
        return on_map(data)  # the same thing
    if not data.get("has_blender_offset"):
        return np.eye(4)
    offset = [float(data.get(f"blender_offset_{axis}") or 0.0) * float(data.get("scale") or 1.0) for axis in "xyz"]
    x, y = float(data.get("blender_x_axis_abscissa") or 1.0), float(data.get("blender_x_axis_ordinate") or 0.0)
    return origin(*offset, geolocation.xaxis2angle(x, y))


def ours() -> dict:
    """What the open project says about itself, as a link's cache does."""
    import ifcopenshell.util.unit

    import bonsai.tool as tool

    props, file = tool.Georeference.get_georeference_props(), tool.Ifc.get()
    names = ("model_is_georeferenced", "model_origin_si", "model_project_north", "has_blender_offset")
    names += ("blender_offset_x", "blender_offset_y", "blender_offset_z")
    names += ("blender_x_axis_abscissa", "blender_x_axis_ordinate")
    data = {name: getattr(props, name) for name in names}
    data["scale"] = ifcopenshell.util.unit.calculate_unit_scale(file) if file else 1.0
    return data


def _with_scale(link: dict) -> dict:
    """A cache has the origin in metres and in the file's units, which gives the scale of its offset."""
    if "scale" in link:
        return link
    pairs = zip(_numbers(link.get("model_origin_si")), _numbers(link.get("model_origin")))
    metres, units = max(pairs, key=lambda p: abs(p[1]))
    return {**link, "scale": metres / units if units else 1.0}


def bases(project: dict, link: dict, moved: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(the project's 3D view -> common coordinates, the link's 3D view -> the same). moved: what the user has moved the
    link by, in the common coordinates."""
    by_map = on_map(project), on_map(link)
    if bool(project.get("model_is_georeferenced")) == bool(link.get("model_is_georeferenced")):
        return by_map
    by_axes = on_axes(project), on_axes(_with_scale(link))
    moved = np.eye(4) if moved is None else moved
    away = [float(np.linalg.norm((np.linalg.inv(a) @ moved @ b)[:3, 3])) for a, b in (by_map, by_axes)]
    return by_axes if away[0] > FAR and away[1] < away[0] else by_map


def matrix(project: dict, link: dict, moved: np.ndarray | None = None) -> np.ndarray:
    """Where the link's own 3D view stands in the project's."""
    a, b = bases(project, link, moved)
    return np.linalg.inv(a) @ (np.eye(4) if moved is None else moved) @ b


def moved_by(project: dict, link: dict, now: np.ndarray) -> np.ndarray | None:
    """What to store when the user has put the link there. None: where it stands by itself."""
    a, b = bases(project, link)
    if np.allclose(now, np.linalg.inv(a) @ b, atol=1e-5):
        return None
    return a @ now @ np.linalg.inv(b)
