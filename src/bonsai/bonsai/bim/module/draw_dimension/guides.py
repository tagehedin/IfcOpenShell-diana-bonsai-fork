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

"""Turning Circle and Possible Door: dashed lines that show what a home can be used for (fork, 2027-01-02).

A wheelchair must be able to turn in a hall and a bathroom: the circle is carried by the pointer and is red where a wall
is in its way. A possible door with its piece of wall shows how an open room can be closed off one day. Both are lines
of this drawing only; nothing is built. To All Copies puts them in every copy of a block."""

from __future__ import annotations

import math

import bpy
import ifcopenshell.api.pset
import numpy as np
from mathutils import Matrix

import bonsai.core.drawing
import bonsai.tool as tool

from . import references
from .clear_space import RED
from .on_paper import OnPaper
from .operator import ORANGE
from .snap import Place

CIRCLE, DOOR = "turning-circle", "possible-door"  # classes of the annotation, see drawing/dashes.py
# mm: a partition with its boards, the wall beside a door, its jamb, the play of its leaf, and what is between an opening
# and a wall in front of it
WALL, BESIDE, JAMB, PLAY, GAP_BEHIND = (95, 120, 70), 50.0, 57.5, 5.0, 55.0
DEFAULT = {CIRCLE: 1300, DOOR: 790}  # mm
_last: dict = {}  # what was typed last, per kind
_job: dict = {}


def size_of(kind: str) -> int:
    return _last.get(kind, DEFAULT[kind])


def wall() -> int:
    """How thick the wall of a possible door is."""
    return _last.get("wall", WALL[0])


def circle(radius: float, steps: int = 72) -> list[tuple[float, float]]:
    return [
        (radius * math.cos(2 * math.pi * i / steps), radius * math.sin(2 * math.pi * i / steps))
        for i in range(steps + 1)
    ]


def door(length: float, width: float, side: float, hung: float, back=False, lap=False, wall=95) -> list[list[tuple]]:
    """In mm: a piece of wall along x from 0 to length with a door in it. side: 1 when the door opens towards y; the
    wall lies on the other side of the line. hung: from the wall's end to the hinges; back: counted from the far end.
    lap: the wall stands in front of the opening and goes past its corners. Width 0: only the wall."""
    face, behind = (side * (GAP_BEHIND + wall), side * GAP_BEHIND) if lap else (0.0, -side * wall)
    shut = hung + width + PLAY

    def piece(end: float, jamb: float, beside: float, out: int) -> list[list[tuple]]:
        corner = [(end + out * wall, face), (end + out * wall, 0.0), (end, 0.0)] if lap else [(end, face)]
        return [
            [(end, behind), (jamb, behind), (jamb, face), *corner, (end, behind)],
            [(beside, behind), (beside, face)],
        ]

    if not width:
        return [[(0.0, behind), (length, behind), (length, face), (0.0, face), (0.0, behind)]]
    lines = piece(0.0, hung, hung - JAMB, -1) + piece(length, shut, shut + JAMB, 1)
    lines.append([(hung, face), (hung, face + side * width)])
    sweep = np.linspace(0, math.pi / 2, 25)
    lines.append([(hung + width * math.sin(a), face + side * width * math.cos(a)) for a in sweep])
    return [[(length - x, y) for x, y in line] for line in lines] if back else lines


class MakeGuide(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_make_guide"
    bl_label = "Dashed Guide"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def _execute(self, context):
        camera, ifc_file = references.active_camera(), tool.Ifc.get()
        obj = bonsai.core.drawing.add_annotation(
            tool.Ifc,
            tool.Collector,
            tool.Drawing,
            drawing=tool.Ifc.get_entity(camera),
            object_type="LINEWORK",
            relating_type=None,
            enable_editing=False,
        )
        context.view_layer.update()
        depth = (camera.matrix_world.inverted() @ obj.matrix_world.translation).z
        at, turn = _job["at"], _job["turn"]
        obj.matrix_world = camera.matrix_world @ Matrix.Translation((*at, depth)) @ Matrix.Rotation(turn, 4, "Z")
        vertices, edges = [], []
        for line in _job["lines"]:
            edges += [(len(vertices) + i, len(vertices) + i + 1) for i in range(len(line) - 1)]
            vertices += [(x / 1000, y / 1000, 0.0) for x, y in line]
        obj.data.clear_geometry()
        obj.data.from_pydata(vertices, edges, [])
        obj.data.update()
        context.view_layer.update()
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        tool.Geometry.run_geometry_update_representation(obj=obj)
        element = tool.Ifc.get_entity(obj)
        element.Name = _job["name"]
        pset = ifcopenshell.api.pset.add_pset(ifc_file, product=element, name="EPset_Annotation")
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"Classes": f"dashed {_job['kind']}"})
        references.forget()


class DrawTurningCircle(OnPaper, bpy.types.Operator):
    bl_idname = "bim.fork_draw_turning_circle"
    bl_label = "Turning Circle"
    bl_description = (
        "A dashed circle that shows where a wheelchair can turn. Type another diameter than 1300. Red: a wall is in "
        "the way"
    )

    poll = classmethod(lambda cls, context: bpy.ops.bim.fork_draw_dimension.poll())

    def ready(self, context) -> None:
        self.room = math.inf  # m from the middle to the nearest wall

    def words(self) -> list[str]:
        return ["Click the middle", f"Type another diameter than {size_of(CIRCLE)}", "Esc: done"]

    def size(self) -> int:
        return int(self.typed) if self.typed else size_of(CIRCLE)

    def act(self, context, event):
        if event.type == "LEFTMOUSE" and self.size() >= 100:
            _last[CIRCLE] = self.size()
            at = self.paper.on_paper(self.mouse)
            _job.clear()
            _job.update(kind=CIRCLE, at=at, turn=0.0, lines=[circle(self.size() / 2)], name=f"Vändcirkel {self.size()}")
            bpy.ops.bim.fork_make_guide("EXEC_DEFAULT", True)
            self.typed = ""
        elif event.type in {"ESC", "RIGHTMOUSE", "RET", "NUMPAD_ENTER", "SPACE"}:
            return "DONE"

    def moved(self, context) -> None:
        paper, at = self.paper, self.paper.on_paper(self.mouse)
        self.hover, self.room = None, math.inf  # its middle stands free in the room
        depsgraph, boxes = context.evaluated_depsgraph_get(), paper._boxes
        reach = self.size() / 2000
        if not len(boxes):
            return
        near = (boxes[:, :2] < at + reach).all(axis=1) & (boxes[:, 2:] > at - reach).all(axis=1)
        for i in np.flatnonzero(near):
            obj, matrix, _element = paper._things[i]
            pieces, _ = paper._cut(obj, matrix, depsgraph)
            if len(pieces):
                a, along = pieces[:, 0], pieces[:, 1] - pieces[:, 0]
                long = np.maximum((along * along).sum(axis=1), 1e-12)
                t = np.clip(((at - a) * along).sum(axis=1) / long, 0, 1)
                self.room = min(self.room, float(np.linalg.norm(a + along * t[:, None] - at, axis=1).min()))

    def draw(self, u):
        at, size = self.paper.on_paper(self.mouse), self.size()
        ring = [self.paper.on_screen(at + np.array(p) / 1000) for p in circle(size / 2)]
        lines = [p for i in range(0, 72, 3) for k in (i, i + 1) for p in (ring[k], ring[k + 1])]
        tight = self.room * 1000 < size / 2 - 0.6
        words = f"A wall is {self.room * 1000:.0f} from the middle" if tight else self.words()[0]
        return lines, RED if tight else ORANGE, (self.paper.on_screen(at), f"{self.typed or size}"), words


class DrawPossibleDoor(OnPaper, bpy.types.Operator):
    bl_idname = "bim.fork_draw_possible_door"
    bl_label = "Possible Door"
    bl_description = (
        "A dashed door with its piece of wall, where an open room can be closed off one day. Click where the wall "
        "begins and ends, then where the door has its hinges, on the side it opens to. Type another width than 790"
    )

    poll = classmethod(lambda cls, context: bpy.ops.bim.fork_draw_dimension.poll())

    def ready(self, context) -> None:
        self.ends: list[Place] = []
        self.lap = self.other = False

    def words(self) -> list[str]:
        step = ("Click where the wall begins", "Click where it ends", "Click by the hinges, on the side it opens to")
        out = [step[len(self.ends)], f"Type another width than {size_of(DOOR)}, 0: only the wall", f"T: wall {wall()}"]
        if len(self.ends) == 2:
            out += ["F: hinges on the other side", "L: wall past the corners" + (" (on)" if self.lap else "")]
        return [*out, "Esc: one step back"]

    def size(self) -> int:
        return int(self.typed) if self.typed else size_of(DOOR)

    def act(self, context, event):
        enter = event.type in {"RET", "NUMPAD_ENTER", "SPACE"}
        if event.type in {"ESC", "RIGHTMOUSE"} or enter and not self.ends:
            if not self.ends:
                return "DONE"
            self.ends.pop()
        elif event.type == "L":
            self.lap = not self.lap
        elif event.type == "T":
            _last["wall"] = WALL[(WALL.index(wall()) + 1) % len(WALL)]
        elif event.type == "F":
            self.other = not self.other
        elif event.type == "LEFTMOUSE" or enter:
            if len(self.ends) < 2:
                if self.hover and (not self.ends or self.length(self.hover.at) > 100):
                    self.ends.append(self.hover)
                    self.other = False
            elif self.fits():
                self.make()

    def length(self, at) -> float:
        return float(np.linalg.norm(np.array(at) - np.array(self.ends[0].at))) * 1000

    def fits(self) -> bool:
        return not self.size() or self.length(self.ends[1].at) >= self.size() + PLAY + 2 * JAMB - 1

    def shape(self) -> tuple[np.ndarray, float, list]:
        """(where it starts, its angle, its lines in mm)."""
        start, pointer = np.array(self.ends[0].at), self.paper.on_paper(self.mouse)
        end = np.array(self.ends[1].at) if len(self.ends) > 1 else np.array(self.hover.at if self.hover else pointer)
        way = (end - start) * 1000
        long = max(float(np.linalg.norm(way)), 1e-6)
        way /= long
        along, across = (float(v) for v in ((pointer - start) @ way * 1000, (pointer - start) @ (-way[1], way[0])))
        takes = self.size() + PLAY + JAMB  # from the hinges to the end of the other jamb
        least = JAMB + min(BESIDE, max(long - JAMB - takes, 0.0))  # by the wall's end
        back = (along > long / 2) != self.other
        hung = long - along if back else along
        near = max(40.0, 8000 / self.paper.px)  # mm
        hung = least if hung < least + near else min(round(hung / 10) * 10, max(long - takes, least))
        side = 1.0 if across >= 0 else -1.0
        return start, math.atan2(way[1], way[0]), door(long, self.size(), side, hung, back, self.lap, wall())

    def make(self) -> None:
        _last[DOOR] = self.size() or size_of(DOOR)
        at, turn, lines = self.shape()
        _job.clear()
        _job.update(
            kind=DOOR,
            at=at,
            turn=turn,
            lines=lines,
            name=f"Möjlig dörr {self.size()}" if self.size() else "Möjlig vägg",
        )
        bpy.ops.bim.fork_make_guide("EXEC_DEFAULT", True)
        self.ends, self.typed = [], ""

    def draw(self, u):
        if not self.ends:
            return [], ORANGE, None, self.words()[0]
        at, turn, lines = self.shape()
        c, s = math.cos(turn), math.sin(turn)
        flat = [
            [self.paper.on_screen(at + np.array((x * c - y * s, x * s + y * c)) / 1000) for x, y in line]
            for line in lines
        ]
        pairs = [p for line in flat for a, b in zip(line, line[1:]) for p in (a, b)]
        label = (sum(flat[-2]) / 2, str(self.size())) if self.size() else None
        if len(self.ends) > 1 and not self.fits():
            return pairs, RED, label, f"Only {self.length(self.ends[1].at) - PLAY - 2 * JAMB:.0f} wide here"
        return pairs, ORANGE, label, self.words()[0]
