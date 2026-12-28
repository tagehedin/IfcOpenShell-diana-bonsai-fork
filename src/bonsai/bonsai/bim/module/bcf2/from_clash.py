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

"""Draft BCF topics from clash groups (fork, batch 7a-6, 2026-12-21).

One topic per smart group of the active clash set (at most MAX_PER_TOPIC clashes; a larger group is split), with
a title that says which models, classes and storey, a viewpoint framing the group's clashes (camera computed from
their contact points, looking the way the user's viewport looks; the viewport itself is never moved; normal
visibility, clash display included), the group's elements as Selection, and the clash keys in the Description, so
a re-run skips groups that already have a topic. The clash history remembers each clash's topic. One undo.
"""

from __future__ import annotations

import math
import os
import uuid
from collections import Counter
from typing import Optional

import bpy
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.bcf2 import bcfstore, viewpoint_capture
from bonsai.bim.module.bcf2.undo import Bcf2UndoStore

MAX_PER_TOPIC = 20
FOV = 45.0  # degrees, vertical
MARGIN = 1.0  # metres around the clash points
KEYS_PREFIX = "Krockar: "


def clash_key(clash) -> str:
    from bonsai.bim.module.clash.history import clash_key as key

    return key(clash.a_global_id, clash.b_global_id, clash.clash_type)


def groups_of_active_set(only_active_group: bool = False) -> list[tuple[str, list]]:
    """[(group number, [Clash prop, ...]), ...] from the active clash set's smart groups."""
    props = tool.Clash.get_clash_props()
    clash_set = props.active_clash_set
    if clash_set is None:
        return []
    by_pair = {(c.a_global_id, c.b_global_id): c for c in clash_set.clashes}
    groups = list(clash_set.smart_clash_groups)
    if only_active_group and 0 <= clash_set.active_smart_group_index < len(groups):
        groups = [groups[clash_set.active_smart_group_index]]
    out = []
    for group in groups:
        ids = [g.name for g in group.global_ids]
        clashes, seen = [], set()
        for a, b in zip(ids[0::2], ids[1::2]):
            clash = by_pair.get((a, b)) or by_pair.get((b, a))
            if clash is not None and id(clash) not in seen:
                seen.add(id(clash))
                clashes.append(clash)
        if clashes:
            out.append((group.number, clashes))
    return out


def split(clashes: list, size: int = MAX_PER_TOPIC) -> list[list]:
    return [clashes[i : i + size] for i in range(0, len(clashes), size)] or [[]]


def keys_in_topics(bcfxml) -> set[str]:
    """Clash keys already reported in a topic of the open BCF (from their Description)."""
    keys = set()
    for handler in bcfxml.topics.values():
        description = getattr(handler.topic, "description", None) or ""
        for line in description.splitlines():
            if line.startswith(KEYS_PREFIX):
                keys.update(k.strip() for k in line[len(KEYS_PREFIX) :].split(",") if k.strip())
    return keys


def _short(path: str) -> str:
    name = os.path.splitext(os.path.basename(path.replace("\\", "/")))[0]
    return name if len(name) <= 24 else name[:23] + "…"


def _source_names(clash_set) -> tuple[str, str]:
    def names(sources) -> str:
        return "+".join(_short(s.name) for s in sources) or "?"

    a = names(clash_set.a)
    b = names(clash_set.b) if len(clash_set.b) else a
    return a, b


def _storey_name(z: float) -> Optional[str]:
    """The storey whose elevation is the highest at or below z (own model's storeys), or None."""
    ifc_file = tool.Ifc.get()
    if ifc_file is None:
        return None
    from bonsai.bim.module.spatial import storey_order

    storeys = storey_order.sorted_storeys(ifc_file)
    if not storeys:
        return None
    import ifcopenshell.util.unit

    scale = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)  # elevations are in project units
    best = None
    for storey in storeys:
        elevation = storey_order._elevations.get(storey.id())
        if elevation is not None and elevation * scale <= z + 0.05:
            best = storey
    return (best or storeys[0]).Name


def title_for(clash_set, clashes: list, part: int = 0, parts: int = 1) -> str:
    """'<A model> vs <B model>, <A class>/<B class>, <storey>, <n> krockar'."""
    a, b = _source_names(clash_set)
    results = (tool.Clash.get_clash_set(clash_set.name) or {}).get("clashes") or {}
    classes = Counter()
    for c in clashes:
        r = results.get(f"{c.a_global_id}-{c.b_global_id}") or results.get(f"{c.b_global_id}-{c.a_global_id}") or {}
        pair = "/".join(x[3:] if x.startswith("Ifc") else x for x in (r.get("a_ifc_class"), r.get("b_ifc_class")) if x)
        if pair:
            classes[pair] += 1
    top = classes.most_common(1)[0][0] if classes else ""
    z = min(min(c.p1[2], c.p2[2]) for c in clashes) if clashes else 0.0
    storey = _storey_name(z)
    n = len(clashes)
    parts_text = f" ({part + 1}/{parts})" if parts > 1 else ""
    bits = [f"{a} vs {b}", top, storey, f"{n} krock" + ("ar" if n != 1 else "")]
    return ", ".join(x for x in bits if x) + parts_text


def frame_matrices(points: list[Vector], view_direction: Vector, aspect: float, width: int, height: int):
    """(view, projection, width, height, source) of a perspective camera looking along view_direction that
    frames all points with MARGIN around them."""
    lo = Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points)))
    hi = Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))
    centre = (lo + hi) / 2
    radius = max((hi - lo).length / 2 + MARGIN, 1.5)
    direction = view_direction.normalized()
    fov = math.radians(FOV)
    half = min(fov, 2 * math.atan(math.tan(fov / 2) * aspect)) / 2  # the narrower of the two
    distance = radius / math.sin(half)
    location = centre - direction * distance
    rotation = direction.to_track_quat("-Z", "Y").to_matrix().to_4x4()
    view = (Matrix.Translation(location) @ rotation).inverted()
    near, far = max(0.05, distance - radius * 4), distance + radius * 4
    f = 1.0 / math.tan(fov / 2)
    projection = Matrix(
        (
            (f / aspect, 0, 0, 0),
            (0, f, 0, 0),
            (0, 0, (far + near) / (near - far), 2 * far * near / (near - far)),
            (0, 0, -1, 0),
        )
    )
    return view, projection, width, height, "clash group"


def _rollback(data) -> None:
    bcfxml = bcfstore.Bcf2Store.get_bcfxml()
    if bcfxml is None:
        return
    for guid in data["topics"]:
        bcfxml.topics.pop(guid, None)
    _set_history_links(data["links"], remove=True)


def _commit(data) -> None:
    bcfxml = bcfstore.Bcf2Store.get_bcfxml()
    if bcfxml is None:
        return
    for guid, handler in data["topics"].items():
        bcfxml.topics[guid] = handler
    _set_history_links(data["links"], remove=False)


def _set_history_links(links: dict, remove: bool) -> None:
    """links: {clash set name: {clash key: {"topic_guid", "title", "file"}}}."""
    from bonsai.bim.module.clash import history

    for set_name, entries in links.items():
        try:
            data = history.load_to_change(set_name)
        except Exception:
            continue
        changed = False
        for key, link in entries.items():
            entry = data["clashes"].get(key)
            if entry is None:
                continue
            if remove:
                changed |= entry.pop("bcf", None) is not None
            else:
                entry["bcf"] = dict(link)
                changed = True
        if changed:
            history.save(set_name, data)


def create_topics(context, only_active_group: bool = False) -> tuple[int, int, str]:
    """Make the topics. Returns (topics made, groups skipped as already reported, message)."""
    from bonsai.bim.module.bcf2 import operator as bcf_operator

    bcfxml = bcfstore.Bcf2Store.get_bcfxml()
    props = tool.Bcf2.get_bcf_props()
    clash_set = tool.Clash.get_clash_props().active_clash_set
    groups = groups_of_active_set(only_active_group)
    if not groups:
        return 0, 0, "No smart groups: run Smart Group Clashes first."
    bcf_v2 = (bcfxml.version.version_id or "").startswith("2")
    import bcf.v2.model
    import bcf.v3.model

    mdl = bcf.v2.model if bcf_v2 else bcf.v3.model
    found = viewpoint_capture.find_view3d(context)
    if not found:
        return 0, 0, "No 3D viewport to capture."
    _window, _area, space, region = found
    rv3d = space.region_3d
    view_direction = (rv3d.view_rotation @ Vector((0.0, 0.0, -1.0))).normalized()
    if view_direction.z > -0.2:  # looking level or up: tilt down a little, as an overview does
        view_direction = Vector((view_direction.x, view_direction.y, -0.6)).normalized()
    width, height = viewpoint_capture._fit(region.width / region.height, region.width, region.height)
    aspect = width / height

    topic_type = bcf_operator._extension_default(bcfxml, "topic_types", "topic_type", "Clash")
    topic_status = bcf_operator._newest_topic_value(
        bcfxml, "topic_status", bcf_operator._allowed_values(bcfxml, "topic_statuses", "topic_status")
    ) or bcf_operator._extension_default(bcfxml, "topic_statuses", "topic_status", "Open")
    reported = keys_in_topics(bcfxml)
    bcf_file = os.path.basename(props.bcf_file) if props.bcf_file else ""

    made: dict = {}
    links: dict = {clash_set.name: {}}
    skipped = 0
    for _number, clashes in groups:
        keys = [clash_key(c) for c in clashes]
        if all(k in reported for k in keys):
            skipped += 1
            continue
        clashes = [c for c, k in zip(clashes, keys) if k not in reported]
        chunks = split(clashes)
        for part, chunk in enumerate(chunks):
            title = title_for(clash_set, chunk, part, len(chunks))
            chunk_keys = [clash_key(c) for c in chunk]
            description = KEYS_PREFIX + ", ".join(chunk_keys)
            handler = bcfxml.add_topic(title, description, props.author, topic_type, topic_status)
            handler.topic.creation_date = bcf_operator._now()
            points = [Vector(c.p1) for c in chunk] + [Vector(c.p2) for c in chunk]
            matrices = frame_matrices(points, view_direction, aspect, width, height)
            guids = sorted({g for c in chunk for g in (c.a_global_id, c.b_global_id)})
            vizinfo, _summary = bcf_operator._capture_viewpoint(
                context, bcf_v2, str(uuid.uuid4()), matrices=matrices, selection_guids=guids
            )
            handler.viewpoints[vizinfo.guid + ".bcfv"] = vizinfo
            viewpoints = tool.Bcf2.get_topic_viewpoints(handler)
            viewpoints.append(
                mdl.ViewPoint(
                    viewpoint=vizinfo.guid + ".bcfv", guid=vizinfo.guid, snapshot=vizinfo.guid + ".png", index=0
                )
            )
            tool.Bcf2.set_topic_viewpoints(handler, viewpoints)
            made[handler.guid] = handler
            for key in chunk_keys:
                links[clash_set.name][key] = {"topic_guid": handler.guid, "title": title, "file": bcf_file}
                reported.add(key)
    if made:
        _set_history_links(links, remove=False)
        bcfstore.Bcf2Store.dirty = True  # Ctrl+S / Save must write them (only operator.py's operators mark it)
        key = Bcf2UndoStore.push(_rollback, _commit, {"topics": dict(made), "links": links})
        props.last_transaction = key
        Bcf2UndoStore.last_transaction = key
    bpy.ops.bcf2.load_bcf_topics()
    text = f"{len(made)} BCF topics made from clash groups"
    if skipped:
        text += f", {skipped} groups skipped (already in a topic)"
    return len(made), skipped, text + "."


class Bcf2TopicsFromClashes(bpy.types.Operator):
    bl_idname = "bcf2.topics_from_clashes"
    bl_label = "Topics from Clash Groups"
    bl_description = (
        "Make one BCF topic per smart group of the active clash set (at most 20 clashes each): title with "
        "models, classes and storey, a viewpoint framing the clashes with their elements selected, and the "
        "clash keys in the description. Groups already in a topic are skipped. Your view is not moved. One undo"
    )
    bl_options = {"REGISTER", "UNDO"}

    only_active_group: bpy.props.BoolProperty(name="Only the Active Group", default=False)

    @classmethod
    def poll(cls, context):
        if bcfstore.Bcf2Store.get_bcfxml() is None:
            cls.poll_message_set("Open or create a BCF project in BCF Project 2 first.")
            return False
        if not tool.Bcf2.get_bcf_props().author:
            cls.poll_message_set("Set the BCF author first (BCF Project 2).")
            return False
        clash_set = tool.Clash.get_clash_props().active_clash_set
        if clash_set is None or not len(clash_set.smart_clash_groups):
            cls.poll_message_set("Run the clash and Smart Group Clashes first.")
            return False
        if not viewpoint_capture.find_view3d(context):
            cls.poll_message_set("No 3D viewport to capture.")
            return False
        return True

    def execute(self, context):
        made, skipped, text = create_topics(context, self.only_active_group)
        self.report({"INFO"} if made or skipped else {"WARNING"}, text)
        return {"FINISHED"} if made else {"CANCELLED"}
