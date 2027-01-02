"""A dimension to the short face of a wall sets the length of the wall, as Extend does: that end goes there, the other
end and the doors and windows stay (fork, Martin 2026-12-30)."""

from __future__ import annotations

import json

import bpy
import ifcopenshell.util.element
from mathutils import Vector

import bonsai.tool as tool

from . import references

AT_THE_END = 0.002  # m
STRAIGHT = 0.999  # cosine
SHORTEST = 0.05  # m


def end_of(element, one: list, way: Vector) -> str | None:
    """Which end of the wall this point of a dimension is on, when the dimension goes along the wall."""
    from bonsai.bim.module.model import fill_rehost

    if not element.is_a("IfcWall") or (frame := fill_rehost.wall_frame(tool.Ifc.get_object(element))) is None:
        return None
    if tool.Model.get_usage_type(element) != "LAYER2":
        return None
    if abs((frame.matrix.to_3x3() @ Vector((1, 0, 0))).normalized().dot(way.normalized())) < STRAIGHT:
        return None
    xs = [corner[0] for corner in frame.obj.bound_box]
    for name, places in (("ATSTART", (frame.x0, min(xs))), ("ATEND", (frame.x1, max(xs)))):
        if any(abs(one[1] - x) < AT_THE_END for x in places):
            return name
    return None


def _is_joined(wall, end: str) -> bool:
    return any(
        rel.is_a("IfcRelConnectsPathElements") and rel.RelatingConnectionType == end for rel in wall.ConnectedTo or ()
    ) or any(
        rel.is_a("IfcRelConnectsPathElements") and rel.RelatedConnectionType == end for rel in wall.ConnectedFrom or ()
    )


def _holes(wall, frame) -> list[tuple[float, float, str]]:
    """Where along the wall its doors, windows and holes are, and their GlobalIds."""
    out = []
    for rel in wall.HasOpenings or ():
        opening = rel.RelatedOpeningElement
        things = [fills.RelatedBuildingElement for fills in opening.HasFillings or ()] or [opening]
        for thing in things:
            if (obj := tool.Ifc.get_object(thing)) is not None and obj.type == "MESH":
                xs = [(frame.inverse @ obj.matrix_world @ Vector(corner)).x for corner in obj.bound_box]
                out.append((min(xs), max(xs), thing.GlobalId))
    return out


def _measured(guid: str) -> dict[int, list]:
    """{annotation: its points} of every dimension to this wall, in all drawings."""
    out = {}
    for element in tool.Ifc.get().by_type("IfcAnnotation"):
        if ifcopenshell.util.element.get_predefined_type(element) == "DIMENSION":
            text = ifcopenshell.util.element.get_pset(element, references.PSET, references.NAME)
            if text and guid in text:
                try:
                    out[element.id()] = json.loads(text)
                except ValueError:
                    continue
    return out


def set_end(wall, end: str, step: Vector) -> str | None:
    """Moves that end of the wall by the step. Returns why it cannot be done."""
    from bonsai.bim.module.model import fill_rehost
    from bonsai.bim.module.model.wall import DumbWallJoiner, _resync_walls_after_mutation

    obj = tool.Ifc.get_object(wall)
    if fill_rehost.is_block_element(obj):
        return "The wall is part of a block: edit the block to change it"
    if tool.Geometry.is_locked(wall):
        return "The wall is locked"
    if _is_joined(wall, end):
        return "This end is joined to another wall. Move that wall instead"
    frame = fill_rehost.wall_frame(obj)
    along = (frame.matrix.to_3x3() @ Vector((1, 0, 0))).normalized()
    by, x = step.dot(along), frame.x0 if end == "ATSTART" else frame.x1
    low, high = (frame.x0 + by, frame.x1) if end == "ATSTART" else (frame.x0, frame.x1 + by)
    if high - low < SHORTEST:
        return "The wall would have no length left"
    if any(a < low - 1e-4 or b > high + 1e-4 for a, b, _guid in _holes(wall, frame)):
        return "A door, a window or a hole is in the way"
    places = {}  # where the points on this wall are: its own axes can begin somewhere else afterwards
    for annotation_id, points in _measured(wall.GlobalId).items():
        for i, one in enumerate(points):
            if one and one[0] == wall.GlobalId:
                at = obj.matrix_world @ Vector(one[1:4])
                places[annotation_id, i] = at + along * by if abs(one[1] - x) < AT_THE_END else at
    DumbWallJoiner().extend(obj, frame.matrix @ Vector((x, 0, 0)) + along * by, end)
    _resync_walls_after_mutation([obj])
    bpy.context.view_layer.update()
    for annotation_id, points in _measured(wall.GlobalId).items():
        for i in range(len(points)):
            if (annotation_id, i) in places:
                points[i] = references.note(wall, places[annotation_id, i])
        references.write(tool.Ifc.get().by_id(annotation_id), points)
    references.forget()
    return None
