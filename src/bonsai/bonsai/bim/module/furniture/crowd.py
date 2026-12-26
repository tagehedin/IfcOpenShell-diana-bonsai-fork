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
"""People spread over a place (fork, 2026-12-26): alone, in pairs and in small groups that face each other, never in
the furniture or in a wall. Each is an ordinary piece of the furniture tool and can be moved or deleted by itself."""

from __future__ import annotations

import math
import random

import bpy
import numpy as np
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.furniture import builder, logic
from bonsai.bim.module.pool.operator import DrawOutline

SIZES = ((540, 400, 1680), (560, 420, 1780), (530, 390, 1640), (580, 430, 1850), (550, 410, 1720), (520, 380, 1590),
         (570, 420, 1810), (545, 400, 1700), (430, 320, 1240), (400, 300, 1080))  # fmt: skip
SPACE = 0.45  # metres round everyone
KNEE, HEAD = 0.3, 1.7  # what is between these is in the way


def in_the_way(context, level: float):
    """What stands on the floor here, from above."""
    import shapely

    graph, out = context.evaluated_depsgraph_get(), []
    for obj in context.visible_objects:
        if (
            obj.type != "MESH"
            or not len(obj.data.polygons)
            or obj.name.startswith(("IfcSpace", "IfcOpening", "IfcGrid"))
        ):
            continue
        box = np.array([obj.matrix_world @ Vector(c) for c in obj.bound_box])
        if box[:, 2].max() < level + KNEE or box[:, 2].min() > level + HEAD:
            continue
        mesh = obj.evaluated_get(graph).data
        mesh.calc_loop_triangles()
        co = np.empty(len(mesh.vertices) * 3, np.float32)
        mesh.vertices.foreach_get("co", co)
        which = np.empty(len(mesh.loop_triangles) * 3, np.int32)
        mesh.loop_triangles.foreach_get("vertices", which)
        m = np.array(obj.matrix_world)
        tris = (co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3])[which.reshape(-1, 3)]
        tris = tris[(tris[:, :, 2].min(axis=1) < level + HEAD) & (tris[:, :, 2].max(axis=1) > level + KNEE)]
        if len(tris):
            flat = tris[:, :, :2].astype(float)
            if len(tris) < 4000:
                out.append(shapely.union_all(shapely.buffer(shapely.convex_hull(shapely.multipoints(flat)), 0.01)))
            else:  # a tree, or a stall full of fruit
                out.append(shapely.MultiPoint(flat.reshape(-1, 2)).convex_hull)
    return shapely.union_all(out) if out else shapely.Polygon()


def spread(place, count: int, seed: int) -> list[tuple[float, float, float]]:
    """(x, y, which way they face) of at most count people inside a shape."""
    import shapely

    dice, out = random.Random(seed), []
    if place.is_empty:
        return out
    shapely.prepare(place)
    x0, y0, x1, y1 = place.bounds
    tries = 0
    while len(out) < count and tries < 400 * count:
        tries += 1
        x, y = dice.uniform(x0, x1), dice.uniform(y0, y1)
        if not place.contains(shapely.Point(x, y)) or any(math.hypot(x - a, y - b) < 1.6 for a, b, _ in out):
            continue
        company = min(dice.choice((1, 1, 1, 2, 2, 3)), count - len(out))
        walks = company == 2 and dice.random() < 0.6  # side by side
        turn = dice.uniform(0, 2 * math.pi)
        group = []
        for i in range(company):
            if company == 1:
                group.append((x, y, turn))
            elif walks:
                off = (i - 0.5) * 0.75
                group.append((x - math.sin(turn) * off, y + math.cos(turn) * off, turn))
            else:
                a = turn + 2 * math.pi * i / company + dice.uniform(-0.2, 0.2)
                group.append((x + 0.55 * math.cos(a), y + 0.55 * math.sin(a), a + math.pi))
        out += [g for g in group if place.contains(shapely.Point(g[:2]))]
    return out


class PlaceCrowd(DrawOutline, bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_people"
    bl_label = "People in an Area"
    bl_description = "Click round a place, then press Enter: people are spread over it, never in furniture or walls"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.space_data is not None and context.space_data.type == "VIEW_3D"

    def build(self, context, points):
        import shapely

        props = context.window_manager.fork_furniture
        level = tool.Root.get_default_container_elevation()
        area = shapely.Polygon(points).buffer(0).difference(in_the_way(context, level).buffer(SPACE))
        places = spread(area, props.people, len(tool.Ifc.get().by_type("IfcProduct")))
        if not places:
            self.report({"ERROR"}, "There is no room for anyone here")
            return {"CANCELLED"}
        settings, dice, made = props.to_settings("PERSON"), random.Random(len(places)), []
        settings["materials"] = dict(logic.KINDS["PERSON"][5])
        for x, y, turn in places:
            size = dice.choice(SIZES)
            front = Vector((math.cos(turn), math.sin(turn), 0.0))
            back = Vector((x, y, level)) - front * size[1] / 2000
            made += builder.place("PERSON", back, front, {**settings, "size": size, "count": 1, "pot": False})
        for obj in context.selected_objects:
            obj.select_set(False)
        for element in made:
            obj = tool.Ifc.get_object(element)
            if obj is not None and context.view_layer.objects.get(obj.name):
                obj.select_set(True)
                context.view_layer.objects.active = obj
        less = f". There was no room for {props.people - len(made)} more" if len(made) < props.people else ""
        self.report({"INFO"}, f"{len(made)} people{less}")
        return {"FINISHED"}
