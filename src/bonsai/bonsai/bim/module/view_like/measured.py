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

"""A dimension that came along from another plan is right only where the same walls stand here. Where a flat has been
rebuilt on this storey it would tell the other storey's figures in the open air: such dimensions are left out, and the
rooms they went through are measured anew."""

from __future__ import annotations

import json

import ifcopenshell.util.element
import numpy as np
import shapely

import bonsai.tool as tool
from bonsai.bim.module.auto_dimension import gather
from bonsai.bim.module.draw_dimension import references
from bonsai.bim.module.drawing_tags import autotag

from . import core

ON = 0.0015  # m: this close to the line of a face a point is on it
BEYOND = 0.05  # m: a dimension may stand this much further past the end of its wall than it did
ALONG = 0.9  # cosine: a face that runs the same way as the dimension is not what it measures


class _Faces:
    """Everything a plan cuts that can be measured."""

    def __init__(self, context, drawing, lines: dict):
        points = np.concatenate([world for _o, world in lines.values()])
        plan = gather.read(context, tool.Ifc.get_object(drawing), True, gather.homes(drawing), points)
        self.paper, self.homes = plan.paper, plan.homes
        groups = [(b.key[0], pieces) for b in plan.bodies for pieces in (b.outline, b.faces)]
        groups += [(None, pieces) for pieces in (*plan.filled, *plan.fittings)]
        groups = [(owner, np.asarray(pieces, float).reshape(-1, 2, 2)) for owner, pieces in groups if len(pieces)]
        self.owner = [owner for owner, pieces in groups for _p in pieces]
        pieces = np.concatenate([p for _o, p in groups]) if groups else np.zeros((0, 2, 2))
        step = pieces[:, 1] - pieces[:, 0]
        self.length = np.linalg.norm(step, axis=1)
        self.start, self.way = pieces[:, 0], step / np.maximum(self.length, 1e-9)[:, None]

    def at(self, point, way) -> tuple[float, int] | None:
        """(how far past the end of the face, which face) of the nearest face whose line goes through the point."""
        off = point - self.start
        across = np.abs(off[:, 0] * self.way[:, 1] - off[:, 1] * self.way[:, 0])
        along = (off * self.way).sum(axis=1)
        past = np.maximum(np.maximum(-along, along - self.length), 0.0)
        past[(across > ON) | (np.abs(self.way @ way) > ALONG) | (self.length < ON)] = np.inf
        if not len(past) or not np.isfinite(past.min()):
            return None
        nearest = np.flatnonzero(past <= past.min() + 1e-6)
        return float(past.min()), int(next((i for i in nearest if self.owner[i] is not None), nearest[0]))

    def of(self, world) -> tuple[np.ndarray, np.ndarray]:
        flat = self.paper.flat(world)
        way = flat[-1] - flat[0]
        return flat, way / np.linalg.norm(way)


def _lines(annotations) -> dict:
    """{dimension: (its object, its points in the building)}"""
    out = {}
    for one in annotations:
        if ifcopenshell.util.element.get_predefined_type(one) == "DIMENSION" and (there := references.line(one.id())):
            out[one] = there
    return out


def _measures(annotation) -> list:
    try:
        return json.loads(ifcopenshell.util.element.get_pset(annotation, references.PSET, references.NAME) or "[]")
    except ValueError:
        return []


def read(context, source) -> dict[str, list]:
    """The open plan. {GlobalId of a dimension: for each point how far past the end of a face it is, None on no face}"""
    lines = _lines(core.notes(source))
    if not lines:
        return {}
    faces, out = _Faces(context, source, lines), {}
    for annotation, (_obj, world) in lines.items():
        flat, way = faces.of(world)
        out[annotation.GlobalId] = [at[0] if (at := faces.at(p, way)) else None for p in flat]
    return out


def settle(context, source, drawing, told: dict[str, list]) -> tuple[int, set[str]]:
    """The other plan, open now. (how many were left out, the apartments they went through; "" is outside them all)"""
    ifc_file, copies = tool.Ifc.get(), {}
    for annotation in core.notes(drawing):
        said = ifcopenshell.util.element.get_pset(annotation, core.COPY) or {}
        if said.get("From") == source.GlobalId and said.get("Of") in told and core.is_untouched(annotation, said):
            copies[annotation] = said["Of"]
    lines = _lines(copies)
    if not lines:
        return 0, set()
    faces, gone, homes = _Faces(context, drawing, lines), 0, set()
    for annotation, (_obj, world) in lines.items():
        was, of = told[copies[annotation]], _measures(ifc_file.by_guid(copies[annotation]))
        of = [None if references.is_linked(one) else one for one in of]  # another storey has others, if any
        now = _measures(annotation)
        if not len(was) == len(world) == len(now) == len(of):
            continue
        flat, way = faces.of(world)
        fits, changed = True, False
        for i, point in enumerate(flat):
            if was[i] is None:  # the middle of something, or a place in the open
                fits = of[i] is None or now[i] is not None
            elif (at := faces.at(point, way)) is None or at[0] > was[i] + BEYOND:
                fits = False
            elif now[i] is None and (owner := faces.owner[at[1]]) is not None:
                now[i], changed = references.note(owner, world[i]), True  # another kind of wall with its face there
            if not fits:
                break
        if not fits:
            run = shapely.linestrings(flat)
            homes |= {h.name for h in faces.homes if any(r.shape.intersection(run).length > 0.1 for r in h.rooms)}
            autotag.remove_tag(annotation)
            gone += 1
        elif changed:
            references.write(annotation, now)
    references.forget()
    return gone, homes
