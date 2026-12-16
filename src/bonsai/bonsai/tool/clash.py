# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2024 Dion Moult <dion@thinkmoult.com>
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

from __future__ import annotations

import json
import os
import re
import tempfile
import zlib
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Union

import bpy
import numpy as np
from ifcclash import ifcclash
from ifcclash.ifcclash import ClashSource
from mathutils import Matrix, Vector

import bonsai.core.tool
import bonsai.tool as tool

if TYPE_CHECKING:
    from bonsai.bim.module.clash.prop import BIMClashProperties


class Clash(bonsai.core.tool.Clash):
    @classmethod
    def get_clash_props(cls) -> BIMClashProperties:
        # On a hidden Text datablock, not the Scene - see bim/module/clash/storage.py.
        from bonsai.bim.module.clash import storage

        return storage.get_clash_props()

    @classmethod
    def get_clash_json_path(cls, clash_set_name: str) -> Path:
        """Where ExecuteBlenderClash writes (and LoadExecutedClash reads) a clash
        set's results: ``<ifc-or-blend-file-dir>/clashes/<clash_set_name>.json``.

        Characters that can't be in a file name (on Windows too) become "_": a "/" made a subfolder
        and ":" or "?" fail on Windows. Results saved before under the raw name are still found.
        An unsaved file without an IFC has no folder of its own: Blender's temp folder, never the
        folder Blender happened to be started from (Execute asks for the file to be saved first)."""
        if base := cls.get_results_folder():
            base = Path(base)
        else:
            base = Path(bpy.app.tempdir or tempfile.gettempdir())
        safe = re.sub(r"[^\w .()+,=@&#-]", "_", clash_set_name).strip(" .") or "clash set"
        path = base / "clashes" / f"{safe}.json"
        if safe != clash_set_name and not path.exists():
            legacy = base / "clashes" / f"{clash_set_name}.json"
            try:
                if legacy.is_file():
                    return legacy
            except (OSError, ValueError):
                pass
        return path

    @classmethod
    def get_smart_groups_json_path(cls, clash_set_name: str) -> Path:
        path = cls.get_clash_json_path(clash_set_name)
        return path.with_name(f"{path.stem}_smartgroups.json")

    @classmethod
    def get_results_folder(cls) -> str:
        """The folder whose clashes/ subfolder holds the results: the IFC's, else the saved .blend's,
        else "" (unsaved file without an IFC)."""
        if ifc_path := tool.Blender.get_bim_props().ifc_file:
            return str(Path(ifc_path).parent)
        if bpy.data.filepath:
            return os.path.dirname(bpy.data.filepath)
        return ""

    ClashSourceGroup = Literal["a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l"]
    CLASH_SOURCE_GROUP_LITERALS = ("a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l")

    @classmethod
    def export_clash_sets(cls) -> list[ifcclash.ClashSet]:
        clash_sets: list[ifcclash.ClashSet] = []
        props = cls.get_clash_props()
        for clash_set in props.clash_sets:
            groups: dict[str, list[ClashSource]] = {g: [] for g in cls.CLASH_SOURCE_GROUP_LITERALS}
            for group, group_data in clash_set.get_clash_sources().items():
                for data in group_data:
                    clash_source: ClashSource = {"file": bpy.path.abspath(data.name)}
                    query = tool.Search.export_filter_query(data.filter_groups)
                    if query and data.mode != "a":
                        clash_source["selector"] = query
                        clash_source["mode"] = data.mode
                    groups[group].append(clash_source)
            clash_set_data: dict = {"name": clash_set.name, "mode": clash_set.mode, "a": groups["a"], "b": groups["b"]}
            for g in cls.CLASH_SOURCE_GROUP_LITERALS[2:]:
                if groups[g]:
                    clash_set_data[g] = groups[g]
            rules = {}
            for g in cls.CLASH_SOURCE_GROUP_LITERALS:
                rule = clash_set.get_group_rule(g)
                if not groups[g] or not rule.is_active():
                    continue
                rules[g] = {}
                if rule.has_filter():  # fork: classes and/or a Where query
                    rules[g]["mode"] = rule.filter_mode.lower()
                    rules[g]["classes"] = [c.name for c in rule.classes]
                    if rule.query.strip():
                        rules[g]["query"] = rule.query.strip()
                if rule.use_clearance:
                    rules[g]["clearance"] = rule.clearance
            if rules:
                clash_set_data["group_rules"] = rules
            if skipped := clash_set.get_skipped_pairs():
                clash_set_data["skip_pairs"] = sorted(skipped)
            pair_rules = {}
            for rule in clash_set.pair_rules:
                if rule.mode == "HARD":
                    pair_rules[rule.name] = {"mode": "hard"}
                elif rule.mode == "CLEARANCE":
                    pair_rules[rule.name] = {"mode": "clearance", "clearance": rule.clearance}
            if pair_rules:
                clash_set_data["pair_rules"] = pair_rules
            # fork: ignore rules and the duplicate check (clash/rules.py)
            ignore = [
                {"name": r.name, "a": r.query_a.strip(), "b": r.query_b.strip(), "enabled": r.enabled}
                for r in clash_set.ignore_rules
            ]
            if ignore:
                clash_set_data["ignore_rules"] = ignore
            if clash_set.find_duplicates:
                clash_set_data["duplicates"] = {"min_overlap": round(clash_set.duplicate_overlap / 100.0, 4)}
            if clash_set.mode == "intersection":
                clash_set_data["tolerance"] = clash_set.tolerance
                clash_set_data["check_all"] = clash_set.check_all
            elif clash_set.mode == "collision":
                clash_set_data["allow_touching"] = clash_set.allow_touching
            elif clash_set.mode == "clearance":
                clash_set_data["clearance"] = clash_set.clearance
                clash_set_data["check_all"] = clash_set.check_all
            clash_sets.append(clash_set_data)
        return clash_sets

    @classmethod
    def apply_clash_set_config(cls, clash_set, data: dict) -> None:
        """Restore a clash set's settings, group files and group rules from its saved/exported dict
        (the same dict export_clash_sets writes and Execute Blender Clash saves with the results)."""
        clash_set.mode = data.get("mode", clash_set.mode)
        if clash_set.mode == "intersection":
            clash_set.tolerance = data.get("tolerance", clash_set.tolerance)
            clash_set.check_all = data.get("check_all", clash_set.check_all)
        elif clash_set.mode == "collision":
            clash_set.allow_touching = data.get("allow_touching", clash_set.allow_touching)
        elif clash_set.mode == "clearance":
            clash_set.clearance = data.get("clearance", clash_set.clearance)
            clash_set.check_all = data.get("check_all", clash_set.check_all)
        clash_set.skipped_pairs = ",".join(data.get("skip_pairs", []))
        clash_set.pair_rules.clear()
        for pair, saved in (data.get("pair_rules") or {}).items():
            rule = clash_set.pair_rules.add()
            rule.name = pair
            rule.mode = saved.get("mode", "default").upper()
            if "clearance" in saved:
                rule.clearance = saved["clearance"]
        # fork: ignore rules and the duplicate check (clash/rules.py). Sets saved before them had neither.
        clash_set.ignore_rules.clear()
        for saved in data.get("ignore_rules") or []:
            item = clash_set.ignore_rules.add()
            item.name = saved.get("name", "Ignore rule")
            item.query_a = saved.get("a", "")
            item.query_b = saved.get("b", "")
            item.enabled = saved.get("enabled", True)
        clash_set.find_duplicates = bool(data.get("duplicates"))
        if data.get("duplicates"):
            clash_set.duplicate_overlap = float(data["duplicates"].get("min_overlap", 0.9)) * 100.0
        rules = data.get("group_rules", {}) or {}

        def key(path: str) -> str:
            return os.path.normcase(os.path.normpath(bpy.path.abspath(path))) if path else ""

        for g in cls.CLASH_SOURCE_GROUP_LITERALS:
            sources = clash_set.get_clash_sources_group(g)
            # The saved file is absolute (export_clash_sets); keep the user's own "//relative" spelling
            # of the same file, so the set still works after the project folder is moved.
            spelling = {key(s.name): s.name for s in sources if s.name}
            sources.clear()
            for clash_source in data.get(g) or []:
                new_source = sources.add()
                new_source.name = spelling.get(key(clash_source["file"]), clash_source["file"])
                if "selector" in clash_source:
                    tool.Search.import_filter_query(clash_source["selector"], new_source.filter_groups)
                    new_source.mode = clash_source["mode"]
            rule = clash_set.get_group_rule(g)
            saved = rules.get(g) or {}
            rule.classes.clear()
            rule.filter_mode = saved.get("mode", "all").upper()
            for name in saved.get("classes", []):
                rule.classes.add().name = name
            rule.query = saved.get("query", "")  # fork
            rule.use_clearance = "clearance" in saved
            if "clearance" in saved:
                rule.clearance = saved["clearance"]

    @classmethod
    def get_clash(
        cls, clash_set: ifcclash.ClashSet, a_global_id: str, b_global_id: str
    ) -> Union[ifcclash.ClashResult, None]:
        clashes = clash_set.get("clashes", None)
        if not clashes:
            return
        return clashes.get(f"{a_global_id}-{b_global_id}", None)

    @classmethod
    def write_cached_intersection(cls, clash_prop, geometry: tuple[list[Vector], list[tuple[int, int, int]]]) -> None:
        """Cache a computed intersection volume onto its ``Clash`` PropertyGroup
        entry - see the comment above ``has_cached_intersection`` in clash/prop.py.
        ``clash_prop`` is one row of ``ClashSet.clashes`` (real, persisted)."""
        positions = np.asarray([tuple(p) for p in geometry[0]], dtype=np.float32).reshape(-1, 3)
        triangles = np.asarray(geometry[1], dtype=np.int32).reshape(-1, 3)
        header = np.array((len(positions), len(triangles)), dtype=np.uint32).tobytes()
        clash_prop.cached_intersection = zlib.compress(header + positions.tobytes() + triangles.tobytes(), 1)
        if len(clash_prop.cached_intersection_verts) or len(clash_prop.cached_intersection_tris):
            clash_prop.cached_intersection_verts.clear()  # old per-item format
            clash_prop.cached_intersection_tris.clear()
        clash_prop.has_cached_intersection = True

    @classmethod
    def read_cached_intersection(cls, clash_prop) -> tuple[list[Vector], list[tuple[int, int, int]]]:
        """The read-side counterpart to write_cached_intersection - only call
        when ``clash_prop.has_cached_intersection`` is True."""
        if blob := clash_prop.cached_intersection:
            data = zlib.decompress(blob)
            n_verts, n_tris = np.frombuffer(data[:8], dtype=np.uint32)
            positions = np.frombuffer(data, dtype=np.float32, count=n_verts * 3, offset=8).reshape(-1, 3)
            triangles = np.frombuffer(data, dtype=np.int32, count=n_tris * 3, offset=8 + n_verts * 12).reshape(-1, 3)
            return positions, triangles
        # Files saved before the packed format
        positions = [Vector(v.co) for v in clash_prop.cached_intersection_verts]
        triangle_indices = [(t.v0, t.v1, t.v2) for t in clash_prop.cached_intersection_tris]
        return positions, triangle_indices

    @classmethod
    def get_clash_set(cls, name: str) -> Union[ifcclash.ClashSet, None]:
        for clash_set in ClashStore.clash_sets:
            if clash_set["name"] == name:
                return clash_set

    @classmethod
    def get_clash_sets(cls) -> list[ifcclash.ClashSet]:
        return ClashStore.clash_sets

    @classmethod
    def import_active_clashes(cls, reuse_cache: bool = True) -> None:
        """``reuse_cache=False`` (used by "Execute Blender Clash") always wipes
        every intersection cache unconditionally - a fresh detection run should
        be a guaranteed clean slate, not rely on the p1/p2/distance heuristic
        below. "Load Executed Clash" (the default) re-reads results already on
        disk rather than recomputing anything, so the heuristic is safe there."""
        props = cls.get_clash_props()
        clash_set = props.active_clash_set
        if not clash_set:
            return

        # Snapshot cached intersections (keyed by GUID pair) before clearing, so a
        # reload that finds this exact pair's contact point and distance unchanged
        # can carry its cached intersection over instead of forcing a recompute -
        # safe because matching p1/p2/distance is strong evidence the underlying
        # geometry (and thus the intersection volume) hasn't moved either.
        result = tool.Clash.get_clash_set(clash_set.name)
        assert result is not None
        # Results (and the volumes cached from them) made before BlenderClash used the links'
        # placement are in another frame when a link is moved: never carry those volumes over.
        link_placement = bool(result.get("link_placement"))
        old_cache: dict[tuple[str, str], tuple] = {}
        if reuse_cache and ((link_placement and clash_set.results_link_placement) or not cls.has_moved_link()):
            for old_clash in clash_set.clashes:
                if old_clash.has_cached_intersection:
                    key = (old_clash.a_global_id, old_clash.b_global_id)
                    old_cache[key] = (
                        tuple(old_clash.p1),
                        tuple(old_clash.p2),
                        old_clash.distance,
                        tool.Clash.read_cached_intersection(old_clash),
                    )

        clash_set.clashes.clear()
        clash_set.results_link_placement = link_placement

        # Restore the group files and rules from the saved JSON - export_clash_sets() writes them into
        # the same dict as the results (see issue_load_executed_clash_missing_groups).
        tool.Clash.apply_clash_set_config(clash_set, result)

        if "clashes" not in result:
            return
        for clash in sorted(result["clashes"].values(), key=lambda x: x["distance"]):
            blender_clash = clash_set.clashes.add()
            blender_clash.a_global_id = clash["a_global_id"]
            blender_clash.b_global_id = clash["b_global_id"]
            blender_clash.a_name = "{}/{}".format(clash["a_ifc_class"], clash["a_name"])
            blender_clash.b_name = "{}/{}".format(clash["b_ifc_class"], clash["b_name"])
            blender_clash.clash_type = clash["type"]
            blender_clash.clash_pair = clash.get("pair", "ab")
            blender_clash.status = False if not "status" in clash else clash["status"]
            blender_clash.p1 = clash["p1"]
            blender_clash.p2 = clash["p2"]
            blender_clash.distance = clash["distance"]
            blender_clash.clearance = clash.get("clearance", 0.0)
            blender_clash.clearance_grow_a = clash.get("clearance_side") == "a"

            old = old_cache.get((blender_clash.a_global_id, blender_clash.b_global_id))
            if (
                old is not None
                and old[0] == tuple(blender_clash.p1)
                and old[1] == tuple(blender_clash.p2)
                and old[2] == blender_clash.distance
            ):
                tool.Clash.write_cached_intersection(blender_clash, old[3])
        clash_set.clashes_loaded = True

    @classmethod
    def has_moved_link(cls) -> bool:
        """Is any link shown away from its own coordinates (its empty moved, rotated or offset)?
        Then results that don't include the links' placement show in the wrong place."""
        from bonsai.bim.module.clash.blenderclash import link_instance_matrix

        identity = Matrix.Identity(4)
        for link in tool.Project.get_project_props().links:
            handle = tool.Project.get_link_empty_handle(link)
            if handle is None or not handle.instance_collection:
                continue
            matrix = link_instance_matrix(handle)
            if any(abs(matrix[i][j] - identity[i][j]) > 1e-6 for i in range(4) for j in range(4)):
                return True
        return False

    @classmethod
    def stale_link_placement_message(cls, clash_set) -> str:
        """A warning when the set's loaded results don't follow moved links, else ''."""
        if clash_set and clash_set.clashes_loaded and len(clash_set.clashes):
            if not clash_set.results_link_placement and cls.has_moved_link():
                return "These results don't include the links' placement: run Execute Blender Clash again"
        return ""

    @classmethod
    def clear_active_clash_set_results(cls) -> None:
        props = cls.get_clash_props()
        clash_set = props.active_clash_set
        if not clash_set:
            return
        clash_set.clashes.clear()
        clash_set.property_unset("clashes_loaded")

    @classmethod
    def load_clash_sets(cls, fn: str) -> None:
        """
        :param fn: .json filepath to load clash results from.
        """
        with open(fn) as f:
            ClashStore.clash_sets = json.load(f)

    @classmethod
    def look_at(cls, target: Vector, location: Vector) -> None:
        camera_location = location
        space = tool.Blender.get_view3d_space()
        assert space and space.region_3d
        space.region_3d.view_location = target
        space.region_3d.view_rotation = (camera_location - target).to_track_quat("Z", "Y")
        space.region_3d.view_distance = (camera_location - target).length
        space.shading.show_xray = True


class ClashStore:
    clash_sets: list[ifcclash.ClashSet] = []

    @staticmethod
    def purge():
        ClashStore.clash_sets = []
