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

"""Clear Space: an arrow with the least free space there must be, "min 1200" (fork, 2027-01-02).

Click where it starts, a face or anywhere, and where it ends; or type the measure after the first click. While it is
drawn the free way to the next wall is measured, and the arrow is red when there is less room than it asks for."""

from __future__ import annotations

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
import numpy as np
from mathutils import Vector

import bonsai.tool as tool

from . import references
from .on_paper import OnPaper
from .operator import ORANGE, add_dimension
from .snap import Paper, Place

CLASS = "clear-space"  # of the annotation, for the style sheet and the DXF
LEAST = "Least"  # mm, in BBIM_Dimension
RED = (0.85, 0.05, 0.05, 1.0)
FAR = 20.0  # m
STEP = 5  # mm: what is not typed is rounded down to this
_job: dict = {}


def least_of(element) -> float | None:
    return ifcopenshell.util.element.get_pset(element, references.PSET, LEAST)


def free_way(paper: Paper, start: np.ndarray, way: np.ndarray, depsgraph) -> float:
    """Metres from a place to the next thing that is cut in that direction."""
    across, best = np.array((-way[1], way[0])), FAR
    boxes = paper._boxes
    if not len(boxes):
        return best
    corners = np.stack([boxes[:, [i, j]] for i in (0, 2) for j in (1, 3)], axis=1) - start
    along, side = corners @ way, corners @ across
    those = (along.max(1) > 0.005) & (along.min(1) < best) & (side.min(1) < 0) & (side.max(1) > 0)
    for i in np.flatnonzero(those):
        obj, matrix, _element = paper._things[i]
        pieces, _ = paper._cut(obj, matrix, depsgraph)
        if not len(pieces):
            continue
        s, a = (pieces - start) @ across, (pieces - start) @ way
        over = (s[:, 0] > 0) != (s[:, 1] > 0)
        if over.any():
            t = s[over, 0] / (s[over, 0] - s[over, 1])
            at = a[over, 0] + t * (a[over, 1] - a[over, 0])
            if len(at := at[at > 0.005]):
                best = min(best, float(at.min()))
    return best


class MakeClearSpace(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_make_clear_space"
    bl_label = "Clear Space"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def _execute(self, context):
        obj = add_dimension(context, references.active_camera(), _job["points"], _job["measures"])
        element, ifc_file = tool.Ifc.get_entity(obj), tool.Ifc.get()
        least = _job["least"]
        element.Description = f"min {least:.0f}"
        pset = ifc_file.by_id(ifcopenshell.util.element.get_pset(element, references.PSET)["id"])
        ifcopenshell.api.pset.edit_pset(
            ifc_file, pset=pset, properties={LEAST: float(least), "ShowDescriptionOnly": True}
        )
        found = ifcopenshell.util.element.get_pset(element, "EPset_Annotation")
        pset = (
            ifc_file.by_id(found["id"])
            if found
            else ifcopenshell.api.pset.add_pset(ifc_file, product=element, name="EPset_Annotation")
        )
        kept = [c for c in ((found or {}).get("Classes") or "").split() if c != CLASS]
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"Classes": " ".join([*kept, CLASS])})
        _job["made"] = obj.name


class DrawClearSpace(OnPaper, bpy.types.Operator):
    bl_idname = "bim.fork_draw_clear_space"
    bl_label = "Clear Space"
    bl_description = (
        "An arrow with the least free space there must be, as min 1200. Click where it starts, then type the measure "
        "or click where it ends. Red: there is not that much room"
    )

    poll = classmethod(lambda cls, context: bpy.ops.bim.fork_draw_dimension.poll())

    def ready(self, context) -> None:
        self.start: Place | None = None
        self.free = FAR

    def words(self) -> list[str]:
        if self.start is None:
            return ["Click where the free space starts", "Esc: done"]
        return ["Type the measure, or click where it ends", "Backspace: one back", "Esc: start again"]

    def takes_figures(self) -> bool:
        return self.start is not None

    def act(self, context, event):
        enter = event.type in {"RET", "NUMPAD_ENTER", "SPACE"}
        if event.type == "LEFTMOUSE" and self.start is None:
            self.start, self.typed = self.hover, ""
        elif event.type == "LEFTMOUSE" or enter and self.start is not None:
            self.make(context)
        elif event.type in {"ESC", "RIGHTMOUSE"} or enter:
            if self.start is None:
                return "DONE"
            self.start, self.typed = None, ""

    def moved(self, context) -> None:
        if self.start is not None:
            self.free = free_way(self.paper, np.array(self.start.at), self.way(), context.evaluated_depsgraph_get())

    def way(self) -> np.ndarray:
        """Straight out from the face it starts at, otherwise along the paper, towards the pointer."""
        out = self.paper.on_paper(self.mouse) - np.array(self.start.at)
        if self.start.along is not None:
            way = np.array((-self.start.along[1], self.start.along[0]))
            return way if out @ way >= 0 else -way
        if abs(out[0]) >= abs(out[1]):
            return np.array((1.0 if out[0] >= 0 else -1.0, 0.0))
        return np.array((0.0, 1.0 if out[1] >= 0 else -1.0))

    def least(self) -> int:
        """In mm: what is typed, or the room there is up to what is pointed at."""
        if self.typed:
            return int(self.typed)
        at = self.hover.at if self.hover and self.hover.found else self.paper.on_paper(self.mouse)
        return int((np.array(at) - np.array(self.start.at)) @ self.way() * 1000 / STEP + 0.02) * STEP

    def make(self, context) -> None:
        if (least := self.least()) < 1:
            return
        start, way = np.array(self.start.at), self.way()
        a, b = start, start + way * least / 1000
        measures = [references.note(self.start.element, Vector(self.paper.world(start))), None]
        if way[0] < -1e-6 or (abs(way[0]) <= 1e-6 and way[1] < 0):  # read from below or from the right
            a, b = b, a
            measures.reverse()
        _job.clear()
        points = [Vector(self.paper.world(p)) for p in (a, b)]
        _job.update(points=points, least=least, measures=measures)
        bpy.ops.bim.fork_make_clear_space("EXEC_DEFAULT", True)
        if self.free * 1000 < least - 0.6:
            self.report({"WARNING"}, f"There is only {self.free * 1000:.0f} free here, not {least}")
        self.start, self.typed = None, ""

    def draw(self, u):
        if self.start is None:
            return [], ORANGE, None, self.words()[0]
        lines, colour, words, least, way = [], ORANGE, self.words()[0], self.least(), self.way()
        a, b = (self.paper.on_screen(p) for p in (self.start.at, np.array(self.start.at) + way * least / 1000))
        if (long := np.linalg.norm(b - a)) > 1:
            w = (b - a) / long * 9 * u
            side = np.array((-w[1], w[0]))
            lines = [a, b, a, a + w + side, a, a + w - side, b, b - w + side, b, b - w - side]
        if self.free * 1000 < least - 0.6:
            colour, words = RED, f"Only {self.free * 1000:.0f} free here"
        return lines, colour, ((a + b) / 2, f"min {self.typed or least}"), words
