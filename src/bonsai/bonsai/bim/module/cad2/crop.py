# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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
"""A drawing whose lines end at a rectangle inside its frame (fork 2027-01-02, for the sheets of rooms): the room from
wall to wall, with its dimensions and texts outside it. Kept as text on the drawing, in metres from the middle of its
frame: "left bottom right top", and for the plan of one room ";" and the room's corners: outside them only what the room is
enclosed by is drawn."""

from __future__ import annotations

import re
from dataclasses import dataclass

import ifcopenshell.util.element
import numpy as np

PSET, PROP = "EPset_Drawing", "Crop"
PLAIN = "PlainWalls"
PLAIN_COLOUR = "PlainWallsColour"
ENCLOSING = ("IfcWall", "IfcDoor", "IfcWindow", "IfcColumn", "IfcCurtainWall", "IfcPlate", "IfcMember")
BESIDE = 0.01  # metres outside the room that still are in it: a cabinet against the wall


@dataclass
class Crop:
    rectangle: tuple[float, float, float, float]
    room: np.ndarray | None = None  # (N, 2)


def of(drawing) -> Crop | None:
    text = ifcopenshell.util.element.get_pset(drawing, PSET, PROP) if drawing is not None else None
    if not isinstance(text, str):
        return None
    sides, _, corners = text.partition(";")
    try:
        x0, y0, x1, y1 = (float(v) for v in sides.split())
        room = np.array(corners.split(), float).reshape(-1, 2)
    except ValueError:
        return None
    return Crop((x0, y0, x1, y1), room if len(room) > 2 else None) if x1 > x0 and y1 > y0 else None


def text_of(rectangle, room=None) -> str:
    text = " ".join(f"{v:.4f}" for v in rectangle)
    return text if room is None else f"{text} ; " + " ".join(f"{v:.4f}" for v in np.asarray(room).ravel())


def is_plain(drawing) -> bool:
    """Walls, floors and columns as one white body, without their layers and fire boundaries."""
    return drawing is not None and ifcopenshell.util.element.get_pset(drawing, PSET, PLAIN) is True


def plain_colour(drawing) -> str | None:
    """What such a body is filled with; None: left white."""
    colour = ifcopenshell.util.element.get_pset(drawing, PSET, PLAIN_COLOUR) if drawing is not None else None
    return colour if isinstance(colour, str) and re.fullmatch("#[0-9a-fA-F]{6}", colour) else None


def inside(points: np.ndarray, rectangle, origin, axis_x, axis_y) -> np.ndarray:
    """Lines, two points (x, y, z) each, without what is outside the rectangle."""
    if not len(points):
        return points
    p = np.asarray(points, np.float64).reshape(-1, 2, 3)
    flat = (p - origin) @ np.stack((axis_x, axis_y), axis=1)
    start, way = flat[:, 0], flat[:, 1] - flat[:, 0]
    low, high = np.array(rectangle[:2]), np.array(rectangle[2:])
    with np.errstate(divide="ignore", invalid="ignore"):
        a, b = (low - start) / way, (high - start) / way
    still = np.abs(way) < 1e-12
    within = (start >= low) & (start <= high)
    enter = np.where(still, np.where(within, -np.inf, np.inf), np.minimum(a, b)).max(axis=1)
    leave = np.where(still, np.where(within, np.inf, -np.inf), np.maximum(a, b)).min(axis=1)
    enter, leave = np.clip(enter, 0.0, 1.0), np.clip(leave, 0.0, 1.0)
    keep = leave - enter > 1e-9
    p, enter, leave = p[keep], enter[keep, None], leave[keep, None]
    along = p[:, 1] - p[:, 0]
    out = np.stack((p[:, 0] + along * enter, p[:, 0] + along * leave), axis=1)
    return out.reshape(-1, 3).astype(points.dtype)


def _in_room(points: np.ndarray, room, origin, flat: np.ndarray) -> np.ndarray:
    """Lines without what is outside the room's outline."""
    import shapely

    p = np.asarray(points, np.float64).reshape(-1, 2, 3)
    on_paper = (p - origin) @ flat
    whole = shapely.covers(room, shapely.linestrings(on_paper))
    out = [p[whole]]
    for (a, b), (p0, p1) in zip(on_paper[~whole], p[~whole]):
        long = float((b - a) @ (b - a))
        if long < 1e-12:
            continue
        for part in shapely.get_parts(shapely.intersection(shapely.LineString((a, b)), room)):
            if part.geom_type == "LineString" and part.length > 1e-4:
                t = (np.array(part.coords)[[0, -1]] - a) @ (b - a) / long
                out.append((p0 + (p1 - p0) * t[:, None])[None])
    return np.concatenate(out).reshape(-1, 3).astype(points.dtype)


def apply(crop: Crop, origin, axis_x, axis_y, layers: dict, blocks: list | None, letters: list | None, fills) -> dict:
    """What is left of a drawing. blocks: (layer, lines in their own coordinates, place, name); one that is cut by the
    edge becomes ordinary lines."""
    import shapely

    rectangle = crop.rectangle
    args = rectangle, np.asarray(origin, float), np.asarray(axis_x, float), np.asarray(axis_y, float)
    flat = np.stack((args[2], args[3]), axis=1)
    layers = {k: inside(v, *args) for k, v in layers.items()}
    room = None
    if crop.room is not None:
        room = shapely.Polygon(crop.room).buffer(BESIDE, join_style="mitre")
        shapely.prepare(room)
        layers = {k: v if not len(v) or k.startswith(ENCLOSING) else _in_room(v, room, args[1], flat) for k, v in layers.items()}  # fmt: skip
    if blocks:
        whole = []
        for block in blocks:
            key, local, matrix, _name = block
            points = np.asarray(local, np.float64).reshape(-1, 3) @ matrix[:3, :3].T + matrix[:3, 3]
            left = inside(points, *args)
            if room is not None and len(left) and not key.startswith(ENCLOSING):
                left = _in_room(left, room, args[1], flat)
            if len(left) == len(points) and np.allclose(left, points, atol=1e-6):
                whole.append(block)
            elif len(left):
                there = layers.get(key)
                left = left.astype(np.float32)
                layers[key] = left if there is None else np.concatenate((there, left))
        blocks[:] = whole
    if letters:
        at = [(np.asarray(place, float) - args[1]) @ flat for _t, place, *_ in letters]
        x0, y0, x1, y1 = rectangle
        letters[:] = [
            one
            for one, (x, y) in zip(letters, at)
            if x0 <= x <= x1 and y0 <= y <= y1 and (room is None or room.contains(shapely.Point(x, y)))
        ]
    if fills is not None and (fills.areas or fills.inside):
        # the fills count from the point that the plane is given by
        dx, dy = (args[1] - fills.plane[0]) @ flat
        box = shapely.box(rectangle[0] + dx, rectangle[1] + dy, rectangle[2] + dx, rectangle[3] + dy)
        for among in (fills.areas, fills.inside):
            for colour, areas in among.items():
                cut = [shapely.intersection(a, box) for a in areas]
                among[colour] = [a for a in cut if not a.is_empty and a.area > 1e-9]
    return {k: v for k, v in layers.items() if len(v)}
