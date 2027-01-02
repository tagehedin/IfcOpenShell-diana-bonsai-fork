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

"""What is written in one copy of a block, written in its other copies too: dimensions, texts, tags and lines.

A drawing of ten alike apartments is dimensioned once. What is repeated is turned and mirrored as the copy is, but reads
from below or from the right; names of rooms always lie. A dimension then measures the walls of its own copy, and a tag
is about the door of its own copy.

Every note that came about this way has the property set BBIM_BlockNote, so that it is replaced the next time. What
somebody has drawn by hand in another copy stays."""

from __future__ import annotations

import json
import math

import bpy
import ifcopenshell.util.element
import numpy as np
from mathutils import Matrix, Vector

import bonsai.core.geometry
import bonsai.tool as tool

from . import draw_tool, guard, nested

PSET = "BBIM_BlockNote"
KEPT_OUT = {"DRAWING", "GRID", "SECTION", "ELEVATION", "SECTION_LEVEL", "REFERENCE", "IMAGE"}  # of the whole drawing
OWN_SETS = {PSET, "BBIM_Dimension", "BBIM_DimensionLock", "EPset_AutoTag"}  # written anew, or not repeated
BESIDE = 0.35  # m: a dimension goes to the far side of a wall that the block does not have
SAME = 0.003  # m
LINE = 4.13  # mm from line to line in a text


def source(context) -> bpy.types.Object | None:
    """The copy that is selected."""
    active = context.active_object
    if active is None or not active.select_get():
        return None
    anchor = guard.copy_anchor(active)
    return nested.meant(anchor, active) if anchor is not None else None


def _points(obj: bpy.types.Object) -> list[Vector]:
    """In the building."""
    m = obj.matrix_world
    if obj.type == "CURVE":
        return [m @ p.co.to_3d() for s in obj.data.splines for p in s.points]
    if obj.type == "MESH" and len(obj.data.vertices):
        return [m @ v.co for v in obj.data.vertices]
    return [m.translation.copy()]


class Copy:
    def __init__(self, tree: nested.Tree, anchor: bpy.types.Object):
        from .operator import _source_key

        self.anchor, self.design = anchor, draw_tool.design(anchor)
        self.back = self.design.inverted()
        self.by_key = tree.by_path(anchor, _source_key)
        self.key_of = {e.id(): k for k, o in self.by_key.items() if (e := tool.Ifc.get_entity(o)) is not None}

    def element(self, key: str):
        obj = self.by_key.get(key)
        return tool.Ifc.get_entity(obj) if obj is not None else None

    def box(self) -> tuple[np.ndarray, np.ndarray]:
        """What it takes up in plan, in the block's own axes."""
        corners = [self.back @ o.matrix_world @ Vector(c) for o in self.by_key.values() for c in o.bound_box]
        flat = np.array([c.xy for c in corners])
        return flat.min(axis=0) - BESIDE, flat.max(axis=0) + BESIDE

    def holds(self, box, points: list[Vector]) -> bool:
        flat = np.array([(self.back @ p).xy for p in points])
        return bool((flat >= box[0]).all() and (flat <= box[1]).all())


class Job:
    def __init__(self, drawing, anchor: bpy.types.Object):
        from bonsai.bim.module.drawing_tags import autotag

        self.drawing, self.name = drawing, anchor.get("bim_block") or ""
        self.camera = tool.Ifc.get_object(drawing)
        self.frame = autotag.Frame(self.camera, drawing)
        self.group = tool.Drawing.get_drawing_group(drawing)
        tree = nested.Tree()
        self.copies_seen: set[str] = set()
        level = anchor.matrix_world.translation.z
        self.source = Copy(tree, anchor)
        self.others = [
            Copy(tree, a)
            for a in tree.copies(self.name)
            if a != anchor and abs(a.matrix_world.translation.z - level) < 0.01 and not guard.is_being_edited(a)
        ]
        self.box = self.source.box()
        self.made, self.left_out = [], 0
        self._walls: list | None = None

    # --- what there is ---------------------------------------------------------------------------------------

    def read(self) -> None:
        """The notes of the copy, the tags in all copies, and what was repeated before."""
        from bonsai.bim.module.drawing_tags import autotag, linked

        self.notes: list[tuple] = []  # (annotation, object, kind of tag or None, key of what it is about)
        self.tags: dict[tuple[int, str], list] = {}
        self.earlier: list[tuple] = []  # (annotation, its points)
        for annotation in tool.Drawing.get_group_elements(self.group):
            if (
                not annotation.is_a("IfcAnnotation")
                or ifcopenshell.util.element.get_predefined_type(annotation) in KEPT_OUT
            ):
                continue
            obj = tool.Ifc.get_object(annotation)
            if not isinstance(obj, bpy.types.Object):
                continue
            kind, product = autotag.tag_category(annotation), tool.Drawing.get_assigned_product(annotation)
            if kind and linked.said_by(annotation):  # what is in a linked model is in no block
                continue
            if kind and product is not None:
                self.tags.setdefault((product.id(), kind), []).append(annotation)
                if key := self.source.key_of.get(product.id()):
                    self.notes.append((annotation, obj, kind, key))
                continue
            points = _points(obj)
            if product is not None and product.id() in self.source.key_of or self.source.holds(self.box, points):
                key = self.source.key_of.get(product.id()) if product is not None else None
                self.notes.append((annotation, obj, None, key))
            elif ifcopenshell.util.element.get_pset(annotation, PSET, "Block") == self.name:
                self.earlier.append((annotation, points))

    def run(self) -> int:
        from bonsai.bim.module.drawing_tags import autotag

        self.read()
        if not self.notes or not self.others:
            return 0
        kinds = {kind for _a, _o, kind, _key in self.notes if kind}
        read = [self._read_note(*note) for note in self.notes]
        for copy in self.others:
            for annotation, points in list(self.earlier):
                if copy.holds(self.box, points):
                    autotag.remove_tag(annotation)
                    self.earlier.remove((annotation, points))
            for product in copy.key_of:
                for kind in kinds:
                    for annotation in self.tags.pop((product, kind), ()):
                        autotag.remove_tag(annotation)
            way = copy.design @ self.source.back
            for note in read:
                self._write_note(note, copy, way)
        for annotation, _obj, kind, _key in self.notes:
            if kind is None:
                self._mark(annotation)
        if self.made:
            tool.Ifc.run("group.assign_group", group=self.group, products=self.made)
            autotag.show_in_drawing(self.camera, self.made)
        return len(self.made)

    def _mark(self, annotation) -> None:
        if ifcopenshell.util.element.get_pset(annotation, PSET, "Block") != self.name:
            pset = ifcopenshell.util.element.get_pset(annotation, PSET)
            pset = tool.Ifc.get().by_id(pset["id"]) if pset else tool.Ifc.run("pset.add_pset", product=annotation, name=PSET)  # fmt: skip
            tool.Ifc.run("pset.edit_pset", pset=pset, properties={"Block": self.name})

    # --- one note --------------------------------------------------------------------------------------------

    def _read_note(self, annotation, obj, kind, key) -> dict:
        from bonsai.bim.module.draw_dimension import references

        representation = tool.Drawing.get_annotation_representation(annotation)
        items = list(representation.Items) if representation else []
        texts = [i for i in items if i.is_a("IfcTextLiteral")]
        measures = ifcopenshell.util.element.get_pset(annotation, references.PSET, references.NAME)
        sets = ifcopenshell.util.element.get_psets(annotation, psets_only=True, should_inherit=False)
        return {
            "annotation": annotation,
            "obj": obj,
            "kind": kind,
            "key": key,
            "representation": representation,
            "texts": [t.Literal for t in texts],
            "align": getattr(texts[0], "BoxAlignment", None) or "bottom-left" if texts else "",
            "type": ifcopenshell.util.element.get_type(annotation),
            "measures": json.loads(measures) if measures else None,
            "sets": {n: {k: v for k, v in p.items() if k != "id"} for n, p in sets.items() if n not in OWN_SETS},
        }

    def _write_note(self, note: dict, copy: Copy, way: Matrix) -> None:
        product = copy.element(note["key"]) if note["key"] else None
        if note["key"] and product is None:
            return  # this copy has not got the door
        if note["texts"]:
            made = self._write_text(note, product, way)
        elif note["obj"].type == "CURVE":
            made = self._write_line(note, copy, way)
        else:
            made = None
        if made is None:
            self.left_out += 1
            return
        for name, properties in note["sets"].items():
            if properties:
                pset = tool.Ifc.run("pset.add_pset", product=made, name=name)
                tool.Ifc.run("pset.edit_pset", pset=pset, properties=properties)
        if note["kind"] is None:
            self._mark(made)
        self.made.append(made)

    def _plane(self, way: Matrix, x: float, y: float) -> Vector:
        """Where a place on the paper comes."""
        return Vector(self.frame.to_plane(way @ self.frame.tag_matrix((x, y), 0.0).translation)[:2])

    def _write_text(self, note: dict, product, way: Matrix):
        from bonsai.bim.module.drawing_tags import autotag, white

        frame, mm = self.frame, 1.0 / (1000.0 * self.frame.scale)
        x, y, angle = frame.plane_xy_angle(note["obj"])
        here, right = Vector((x, y)), Vector((math.cos(angle), math.sin(angle)))
        about = note["obj"] and tool.Drawing.get_assigned_product(note["annotation"])
        words = [tool.Drawing.replace_text_literal_variables(t, about) for t in note["texts"]] if about else note["texts"]  # fmt: skip
        wide = max((white.text_width(w) for w in words), default=0.0) * mm
        rows = sum(len(w.replace("\\n", "\n").split("\n")) for w in words if w)
        down = Vector((0.0, -(rows - 1) * LINE * mm / 2))
        align = note["align"]
        side = Vector((wide / 2 if "left" in align else -wide / 2 if "right" in align else 0.0, 0.0))
        side.y = 1.25 * mm if "bottom" in align else -1.25 * mm if "top" in align else 0.0

        def turned(v: Vector, r: Vector) -> Vector:
            return r * v.x + Vector((-r.y, r.x)) * v.y

        middle = here + turned(side + down, right)
        middle = self._plane(way, *middle)
        lies = about is not None and about.is_a("IfcSpace")
        if not lies:
            angle = autotag.readable_angle(self._plane(way, x + right.x, y + right.y) - self._plane(way, x, y))
            right = Vector((math.cos(angle), math.sin(angle)))
        first = middle - turned(down, right)
        line = []
        if note["obj"].type == "CURVE":
            points = [frame.to_plane(way @ p) for p in _points(note["obj"])]
            start, line = Vector(points[0][:2]), [tuple(p[:2]) for p in points[1:]]
            out = first - start
            across, up = out.dot(right), out.dot(Vector((-right.y, right.x)))
            if abs(across) > abs(up):
                align = "middle-left" if across > 0 else "middle-right"
            elif abs(up) > 1e-4:
                align = "bottom-middle" if up > 0 else "top-middle"
            first = start
        else:
            first = first - turned(side, right)
        target = autotag.Target(product, note["kind"] or "", note["texts"], tuple(first), angle, line=line, align=align)
        return autotag.create_tag(frame, self.drawing, note["representation"].ContextOfItems, note["type"], target)

    def _write_line(self, note: dict, copy: Copy, way: Matrix):
        """A dimension or another line of straight pieces."""
        from bonsai.bim.module.draw_dimension import references

        ifc_file, frame, old = tool.Ifc.get(), self.frame, note["obj"]
        if any(s.type != "POLY" or not len(s.points) for s in old.data.splines) or not note["representation"]:
            return None
        rows = [[way @ old.matrix_world @ p.co.to_3d() for p in s.points] for s in old.data.splines]
        closed, measures = [s.use_cyclic_u for s in old.data.splines], note["measures"]
        if measures is not None:
            measures = [self._measure(one, copy, way) for one in measures]
        ends = frame.to_plane(rows[0][-1]), frame.to_plane(rows[0][0])
        along = Vector((ends[0][0] - ends[1][0], ends[0][1] - ends[1][1]))
        if (
            ifcopenshell.util.element.get_predefined_type(note["annotation"]) == "DIMENSION"
            and len(rows) == 1
            and not _reads(along)
        ):
            rows[0].reverse()
            measures = measures[::-1] if measures is not None else None
        origin = frame.to_plane(rows[0][0])
        matrix = frame.tag_matrix(tuple(origin[:2]), 0.0)
        matrix.translation = rows[0][0]
        back = matrix.inverted()
        curve = old.data.copy()
        curve.splines.clear()
        lines = []
        for row, ring in zip(rows, closed):
            spline = curve.splines.new("POLY")
            spline.points.add(len(row) - 1)
            spline.use_cyclic_u = ring
            flat = [back @ p for p in row]
            for p, at in zip(spline.points, flat):
                p.co = (*at, 1.0)
            places = [tuple(c / frame.unit_scale for c in at) for at in (flat + flat[:1] if ring else flat)]
            lines.append(ifc_file.createIfcPolyline([ifc_file.createIfcCartesianPoint(p) for p in places]))
        obj = bpy.data.objects.new(old.name.split(".")[0], curve)
        obj.matrix_world = matrix
        (tool.Blender.get_object_bim_props(self.camera).collection or bpy.context.scene.collection).objects.link(obj)
        source = note["annotation"]
        made = tool.Ifc.run("root.create_entity", ifc_class="IfcAnnotation", predefined_type=ifcopenshell.util.element.get_predefined_type(source), name=source.Name)  # fmt: skip
        tool.Root.set_object_name(obj, made)
        tool.Ifc.link(made, obj)
        r = note["representation"]
        new = ifc_file.createIfcShapeRepresentation(
            r.ContextOfItems, r.RepresentationIdentifier, "Annotation3D", [ifc_file.createIfcGeometricCurveSet(lines)]
        )
        tool.Ifc.run("geometry.assign_representation", product=made, representation=new)
        curve.name = tool.Loader.get_mesh_name(new)
        tool.Ifc.link(new, curve)
        bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
        if note["type"]:
            tool.Ifc.run("type.assign_type", related_objects=[made], relating_type=note["type"])
        if measures is not None and any(measures):
            references.write(made, measures)
        return made

    # --- what a dimension measures ---------------------------------------------------------------------------

    def _measure(self, one: list | None, copy: Copy, way: Matrix) -> list | None:
        """The same place on the same wall of the other copy, or on the wall that stands there."""
        from bonsai.bim.module.draw_dimension import references

        if not one:
            return None
        try:
            element = tool.Ifc.get().by_guid(one[0])
        except RuntimeError:
            return None
        obj = tool.Ifc.get_object(element)
        if not isinstance(obj, bpy.types.Object):
            return None
        at = way @ obj.matrix_world @ Vector(one[1:])
        key = self.source.key_of.get(element.id())
        found = copy.element(key) if key else self._at(element, at)
        return references.note(found, at) if found is not None else None

    def _at(self, like, at: Vector):
        if self._walls is None:
            classes = ("IfcWall", "IfcDoor", "IfcWindow", "IfcColumn", "IfcCurtainWall")
            pairs = [(e, tool.Ifc.get_object(e)) for c in classes for e in tool.Ifc.get().by_type(c)]
            self._walls = [
                (e, o.matrix_world.inverted(), Vector(o.bound_box[0]), Vector(o.bound_box[6]))
                for e, o in pairs
                if isinstance(o, bpy.types.Object) and o.type == "MESH" and o.visible_get()
            ]
        for element, inverse, low, high in self._walls:
            p = inverse @ at
            if element.is_a() == like.is_a() and all(low[i] - SAME <= p[i] <= high[i] + SAME for i in range(3)):
                return element
        return None


def _reads(along: Vector) -> bool:
    """From below or from the right."""
    return along.x > 1e-4 * along.length or abs(along.x) <= 1e-4 * along.length and along.y > 0


class RepeatNotes(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_block_notes"
    bl_label = "Notes to All Copies"
    bl_description = (
        "Write the dimensions, texts, tags and lines of the selected block copy in its other copies in this drawing. "
        "What was repeated before is replaced. What you have written by hand in the others stays"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        if not tool.Ifc.get() or not tool.Drawing.is_drawing_active():
            cls.poll_message_set("Open the drawing first")
            return False
        if source(context) is None:
            cls.poll_message_set("Click the block copy that has the notes first")
            return False
        return True

    def _execute(self, context):
        from bonsai.bim.module.draw_dimension import references

        anchor = source(context)
        job = Job(tool.Ifc.get_entity(context.scene.camera), anchor)
        if not job.others:
            self.report({"WARNING"}, f'"{job.name}" has no other copy on this storey')
            return {"CANCELLED"}
        if not job.run():
            self.report({"WARNING"}, f'There is nothing written in this copy of "{job.name}" yet')
            return {"CANCELLED"}
        references.forget()
        told = f"{len(job.notes) - job.left_out // len(job.others)} notes repeated in {len(job.others)} copies"
        if job.left_out:
            told += f". {job.left_out} were left out: areas and pictures are not repeated"
        self.report({"INFO"}, told)
        return {"FINISHED"}
