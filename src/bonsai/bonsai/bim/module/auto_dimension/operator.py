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

"""Dimension the Rooms: the chains of logic.py in the open plan, for an apartment or all of it. Press again after
changes: its own chains are made anew. One that somebody has moved, changed or drawn stays, and isn't said twice."""

from __future__ import annotations

import json

import bpy
import ifcopenshell.api.geometry
import ifcopenshell.api.group
import ifcopenshell.api.pset
import ifcopenshell.api.root
import ifcopenshell.util.element
import ifcopenshell.util.shape_builder
import ifcopenshell.util.unit
import numpy as np

import bonsai.tool as tool
from bonsai.bim.module.draw_dimension import references

from . import gather, logic

AUTOMATIC, HOME = "Automatic", "AutomaticHome"  # in BBIM_Dimension: where its line was put, and for which rooms
NAME = "Måttkedja"
LINES = 9.0  # mm on paper from one line to the next
MOVED = 0.002  # m
ALL, OUTSIDE = "ALL", "OUTSIDE"
_places: list[tuple] = []  # the texts of a dynamic list must be kept by Python


def _plan(context):
    from bonsai.bim.module.dim_chain.operator import _active_plan

    return _active_plan(context)


def _homes(self, context):
    return _places or [(ALL, "The Whole Plan", "")]


def dimensions(drawing) -> list:
    group = tool.Drawing.get_drawing_group(drawing)
    return [
        e
        for e in (tool.Drawing.get_group_elements(group) if group else ())
        if e.is_a("IfcAnnotation") and ifcopenshell.util.element.get_predefined_type(e) == "DIMENSION"
    ]


def is_ours(annotation) -> bool:
    """Made by this tool, and nobody has moved it since."""
    pset = ifcopenshell.util.element.get_pset(annotation, references.PSET) or {}
    if not pset.get(AUTOMATIC) or (there := references.line(annotation.id())) is None:
        return False
    if annotation.Description or pset.get("TextPrefix") or pset.get("TextSuffix"):
        return False
    try:
        placed = json.loads(pset[AUTOMATIC])
        if len(there[1]) != placed["points"]:
            return False
        a, b = (np.array(p, float) for p in placed["line"])
    except (ValueError, KeyError):
        return False
    way = (b - a) / max(float(np.linalg.norm(b - a)), 1e-9)
    off = there[1][:, :2] - a
    return bool(np.abs(off @ np.array((-way[1], way[0]))).max() < MOVED)


def home_of(annotation) -> str:
    return ifcopenshell.util.element.get_pset(annotation, references.PSET, HOME) or ""


class Dimension(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_auto_dimension"
    bl_label = "Dimension All Rooms"
    bl_description = (
        "The length and width of every room, and where its walls, doors and free wall ends are, in the open plan. "
        "Press again after changes. What you have drawn or moved yourself stays"
    )
    bl_options = {"REGISTER", "UNDO"}

    where: bpy.props.EnumProperty(
        name="Where",
        description="All rooms of this plan, or those of one apartment",
        items=_homes,
        options={"SKIP_SAVE"},
    )
    lengths: bpy.props.BoolProperty(
        name="Rooms and Walls",
        description="The length and width of every room, with the thickness of its partitions",
        default=True,
        options={"SKIP_SAVE"},
    )
    doors: bpy.props.BoolProperty(
        name="Doors and Wall Ends",
        description="Where the openings of partitions are, and where partitions end in a room",
        default=True,
        options={"SKIP_SAVE"},
    )
    studs: bpy.props.BoolProperty(
        name="Partitions to the Studs",
        description="Measure partitions to their studs and not to the boards on them. Concrete and outer walls are "
        "measured to their surface",
        default=True,
        options={"SKIP_SAVE"},
    )

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or _plan(context) is None:
            cls.poll_message_set("Open a plan first")
            return False
        return True

    def invoke(self, context, event):
        found = gather.homes(_plan(context))
        if not found:
            self.report({"WARNING"}, "There are no rooms in this plan. Place them in Spaces first")
            return {"CANCELLED"}
        _places[:] = [(ALL, "The Whole Plan", "")]
        _places.extend((f"HOME {name}", f"Apartment {name}", "") for name in found if name)
        if "" in found and len(found) > 1:
            _places.append((OUTSIDE, "Outside the Apartments", ""))
        return context.window_manager.invoke_props_dialog(self, width=340, confirm_text="Dimension")

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "where")
        column = layout.column(heading="Write")
        column.prop(self, "lengths")
        column.prop(self, "doors")
        row = layout.column(heading="Measure")
        row.active = self.lengths or self.doors
        row.prop(self, "studs")
        layout.label(
            text="What you have drawn or moved stays."
            if self.lengths or self.doors
            else "Takes away what this tool has made."
        )

    def _execute(self, context):
        made, gone, astray, tidied = dimension(
            context, _plan(context), self.where, self.lengths, self.doors, self.studs
        )
        if made:
            told = f"{made} dimensions" + (f", {gone} earlier ones taken away" if gone else "")
        else:
            told = f"{gone} dimensions taken away" if gone else "Nothing to dimension that isn't dimensioned already"
        told += f". {tidied}" if tidied else ""
        if astray:
            names = ", ".join(f"{e.Name or ''} {e.LongName or ''}".strip() for e in astray[:3])
            more = f" and {len(astray) - 3} more" if len(astray) > 3 else ""
            told += f". These rooms don't reach their walls, press Update in Spaces and then again here: {names}{more}"
        self.report({"WARNING"} if astray else {"INFO"}, told)
        return {"FINISHED"}


def dimension(
    context,
    drawing,
    where: str = ALL,
    lengths: bool = True,
    doors: bool = True,
    studs: bool = True,
    names: set[str] | None = None,
) -> tuple[int, int, list, str]:
    """The open plan; names: only these apartments, "" is what lies outside them all. (how many made, how many earlier ones taken away, rooms that don't fit their walls, what was tidied)"""
    camera = tool.Ifc.get_object(drawing)
    found = gather.homes(drawing)
    if where == OUTSIDE:
        found = {k: v for k, v in found.items() if not k}
    elif where.startswith("HOME "):
        found = {k: v for k, v in found.items() if k == where[5:]}
    if names is not None:
        found = {k: v for k, v in found.items() if k in names}
    gone = 0
    drawn = []
    for annotation in dimensions(drawing):
        if is_ours(annotation):
            if where == ALL and names is None or home_of(annotation) in found:
                _delete(annotation)
                gone += 1
                continue
        if there := references.line(annotation.id()):
            drawn.append(there[1])
    made, astray = 0, []
    if lengths or doors:
        made, astray = make(context, drawing, camera, found, drawn, lengths, doors, studs)
    references.forget()
    from bonsai.bim.module.readable import operator as readable

    return made, gone, astray, readable.arrange(drawing) if made or gone else ""


def make(
    context, drawing, camera, homes: dict, drawn: list, lengths: bool, doors: bool, studs: bool
) -> tuple[int, list]:
    """(how many, the rooms that don't fit the walls any more)"""
    from bonsai.bim.module.dim_chain.operator import _scale_denominator

    plan = gather.read(context, camera, studs, homes)
    between = LINES / 1000.0 * _scale_denominator(drawing)
    lines = [plan.paper.flat(points) for points in drawn]
    made = []
    for home in plan.homes:
        for chain in chains_of(plan, home, between, lines, lengths, doors):
            made.append((home.name, chain))
            lines.append(chain.points())
    write(drawing, camera, plan.paper, made)
    return len(made), gather.astray(plan)


def chains_of(plan, home, between: float, drawn: list, lengths: bool, doors: bool) -> list:
    import shapely

    near = shapely.union_all([r.shape for r in home.rooms]).buffer(0.6)
    shapely.prepare(near)
    bodies = [b for b in plan.bodies if near.intersects(shapely.multilinestrings(b.outline))]
    filled = [f for f in plan.filled if near.intersects(shapely.multilinestrings(f))]
    fittings = [f for f in plan.fittings if near.intersects(shapely.multilinestrings(f))]
    return logic.chains(bodies, home.rooms, filled, between, drawn, lengths, doors, fittings)


def write(drawing, camera, paper, made: list[tuple]) -> None:
    """Straight into the file, and then into the view all at once: one by one takes Blender much longer."""
    ifc_file = tool.Ifc.get()
    unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    where = tool.Drawing.get_annotation_context("PLAN_VIEW", "DIMENSION")
    where = where or tool.Drawing.create_annotation_context("PLAN_VIEW", "DIMENSION")
    builder = ifcopenshell.util.shape_builder.ShapeBuilder(ifc_file)
    group = tool.Drawing.get_drawing_group(drawing)
    from bonsai.bim.module.drawing.annotation import Annotator
    from bonsai.bim.module.provision.operator import _to_project

    height = float(Annotator.get_placeholder_coords(camera)[0].z)
    annotations = []
    for home, chain in made:
        world = np.array([paper.world(p) for p in chain.points()])
        m = np.eye(4)
        m[:3, 3] = world[0][0], world[0][1], height
        local = (world[:, :2] - world[0][:2]) / unit
        dimension = ifcopenshell.api.root.create_entity(
            ifc_file, ifc_class="IfcAnnotation", predefined_type="DIMENSION", name=f"{NAME} {home}".strip()
        )
        curve = builder.polyline([tuple(map(float, p)) for p in local])
        items = [ifc_file.createIfcGeometricCurveSet([curve])]
        shape = ifc_file.createIfcShapeRepresentation(where, "Annotation", "Annotation2D", items)
        ifcopenshell.api.geometry.assign_representation(ifc_file, product=dimension, representation=shape)
        tool.Ifc.run("geometry.edit_object_placement", product=dimension, matrix=_to_project(m), is_si=True)
        measures = [
            references.note(s.body.key[0], (*p, height)) if s.body is not None else None
            for s, p in zip(chain.stops, world[:, :2])
        ]
        placed = {"points": len(world), "line": np.round(world[[0, -1], :2], 5).tolist()}
        pset = ifcopenshell.api.pset.add_pset(ifc_file, product=dimension, name=references.PSET)
        values = {
            references.NAME: ifc_file.create_entity("IfcText", json.dumps(measures, separators=(",", ":"))),
            AUTOMATIC: ifc_file.create_entity("IfcText", json.dumps(placed, separators=(",", ":"))),
        }
        if home:
            values[HOME] = home
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties=values)
        annotations.append(dimension)
    if annotations:
        ifcopenshell.api.group.assign_group(ifc_file, products=annotations, group=group)
        tool.Drawing.import_annotations_in_group(group)
    from bonsai.bim.module.draw_dimension import locks

    locks.read_again()


def _delete(annotation) -> None:
    from bonsai.bim.module.drawing_tags.autotag import remove_tag

    remove_tag(annotation)
