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
"""Slå ihop BCF från Dalux: bring what others added in Dalux back into the loaded BCF (fork, batch 7b-22).

Matching is by topic GUID (Dalux keeps our GUIDs). Per topic that both files have:
- comments: theirs that we do not have are added (same GUID, or same author + date + text, counts as the same);
- viewpoints: theirs that we do not have are added (renamed when their file name is taken in our topic,
  Dalux names every first viewpoint "viewpoint.bcfv");
- status: theirs is taken when their topic was modified later than ours; otherwise ours stays and the
  difference is listed. A status outside the project's own list (extensions) is never written; it is listed.
Topics only they have are added whole. Nothing of ours is removed or overwritten silently: everything that changed
or was kept is in the summary. Both files must be the same BCF version. One Ctrl+Z undoes the whole merge.
"""

from __future__ import annotations

import copy
import hashlib
from dataclasses import dataclass, field

import bpy

import bonsai.tool as tool
from bonsai.bim.module.bcf2 import bcfstore
from bonsai.bim.module.bcf2.undo import Bcf2UndoStore

# Keep merged-in files' handlers readable until the next merge: their topics read snapshots lazily from that zip.
_keep_alive: list = []


@dataclass
class Summary:
    new_topics: list[str] = field(default_factory=list)
    comments: int = 0
    viewpoints: int = 0
    status_taken: list[str] = field(default_factory=list)
    status_kept: list[str] = field(default_factory=list)
    status_refused: list[str] = field(default_factory=list)

    def text(self) -> str:
        parts = [
            f"{len(self.new_topics)} new topics",
            f"{self.comments} new comments",
            f"{self.viewpoints} new viewpoints",
            f"{len(self.status_taken)} statuses taken from Dalux",
        ]
        if self.status_kept:
            parts.append(f"{len(self.status_kept)} kept ours (ours is newer)")
        if self.status_refused:
            parts.append(f"{len(self.status_refused)} not in the project's status list")
        return ", ".join(parts) + "."

    def lines(self) -> list[str]:
        out = [f"New: {t}" for t in self.new_topics]
        out += [f"Status: {s}" for s in self.status_taken]
        out += [f"Kept ours: {s}" for s in self.status_kept]
        out += [f"Not in the list: {s}" for s in self.status_refused]
        return out


def _version(bcfxml) -> str:
    return (bcfxml.version.version_id or "")[:1]


def _comment_key(c) -> tuple:
    text = (c.comment or "").strip()
    return (c.author or "", str(c.date or ""), hashlib.sha1(text.encode("utf-8")).hexdigest())


def _modified(topic):
    from bonsai.bim.module.bcf2.operator import _created_key

    return _created_key(getattr(topic, "modified_date", None) or getattr(topic, "creation_date", None))


def _load_all(handler) -> None:
    """Read everything of a topic into memory (markup, viewpoints with snapshots, snippet, files)."""
    handler.markup
    for vp in handler.viewpoints.values():
        vp.snapshot
    try:
        handler.bim_snippet
        handler.reference_files
    except Exception:
        pass


def _allowed_statuses(bcfxml) -> list[str]:
    from bonsai.bim.module.bcf2.operator import _allowed_values

    return _allowed_values(bcfxml, "topic_statuses", "topic_status")


def merge(ours, theirs) -> tuple[Summary, dict]:
    """Merge `theirs` into `ours` in memory. Returns the summary and the undo data."""
    summary = Summary()
    undo = {"topics": {}, "comments": {}, "viewpoints": {}, "status": {}}
    allowed = _allowed_statuses(ours)
    for guid, their in theirs.topics.items():
        _load_all(their)
        mine = ours.topics.get(guid)
        if mine is None:
            ours.topics[guid] = their
            undo["topics"][guid] = their
            summary.new_topics.append(their.topic.title or guid)
            continue
        # comments
        have = {c.guid for c in mine.comments} | {_comment_key(c) for c in mine.comments}
        added = [c for c in their.comments if c.guid not in have and _comment_key(c) not in have]
        if added:
            undo["comments"][guid] = (list(mine.comments), list(mine.comments) + added)
            mine.comments = list(mine.comments) + added
            summary.comments += len(added)
        # viewpoints
        my_vps = list(tool.Bcf2.get_topic_viewpoints(mine) or [])
        my_guids = {vp.guid for vp in my_vps}
        my_names = {vp.viewpoint for vp in my_vps} | {vp.snapshot for vp in my_vps if vp.snapshot}
        new_vps, new_handlers = [], {}
        for vp in tool.Bcf2.get_topic_viewpoints(their) or []:
            if vp.guid in my_guids or not vp.viewpoint or vp.viewpoint not in their.viewpoints:
                continue
            entry = copy.copy(vp)
            if entry.viewpoint in my_names or (entry.snapshot and entry.snapshot in my_names):
                entry.viewpoint = f"{vp.guid}.bcfv"
                if entry.snapshot:
                    entry.snapshot = f"{vp.guid}.{entry.snapshot.rsplit('.', 1)[-1]}"
            new_vps.append(entry)
            new_handlers[entry.viewpoint] = their.viewpoints[vp.viewpoint]
        if new_vps:
            undo["viewpoints"][guid] = (my_vps, my_vps + new_vps, new_handlers)
            for name, handler in new_handlers.items():
                mine.viewpoints[name] = handler
            tool.Bcf2.set_topic_viewpoints(mine, my_vps + new_vps)
            summary.viewpoints += len(new_vps)
        # status
        mine_status, their_status = mine.topic.topic_status, their.topic.topic_status
        if their_status and their_status != mine_status:
            label = f"{mine.topic.title}: {mine_status or '-'} -> {their_status}"
            if allowed and their_status not in allowed:
                summary.status_refused.append(label)
            elif _modified(their.topic) > _modified(mine.topic):
                undo["status"][guid] = (mine_status, their_status)
                mine.topic.topic_status = their_status
                summary.status_taken.append(label)
            else:
                summary.status_kept.append(f"{mine.topic.title}: {mine_status} (Dalux: {their_status})")
    return summary, undo


def _apply(data, forward: bool) -> None:
    bcfxml = bcfstore.Bcf2Store.get_bcfxml()
    if bcfxml is None:
        return
    for guid, handler in data["topics"].items():
        if forward:
            bcfxml.topics[guid] = handler
        else:
            bcfxml.topics.pop(guid, None)
    for guid, (before, after) in data["comments"].items():
        if guid in bcfxml.topics:
            bcfxml.topics[guid].comments = list(after if forward else before)
    for guid, (before, after, handlers) in data["viewpoints"].items():
        if guid in bcfxml.topics:
            topic = bcfxml.topics[guid]
            for name, handler in handlers.items():
                if forward:
                    topic.viewpoints[name] = handler
                else:
                    topic.viewpoints.pop(name, None)
            tool.Bcf2.set_topic_viewpoints(topic, list(after if forward else before))
    for guid, (before, after) in data["status"].items():
        if guid in bcfxml.topics:
            bcfxml.topics[guid].topic.topic_status = after if forward else before


def _rollback(data) -> None:
    _apply(data, False)


def _commit(data) -> None:
    _apply(data, True)


def load_other(path: str):
    import bcf.bcfxml

    return bcf.bcfxml.load(path)


class MergeDaluxBcf(bpy.types.Operator):
    bl_idname = "bcf2.merge_bcf"
    bl_label = "Merge BCF from Dalux…"
    bl_description = (
        "Bring in what others added to these topics in Dalux (a BCF exported from Dalux): new comments, viewpoints, "
        "topics, and statuses changed later than ours. Nothing of ours is removed"
    )
    bl_options = {"REGISTER", "UNDO"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.bcf;*.bcfzip", options={"HIDDEN"})

    @classmethod
    def poll(cls, context):
        if bcfstore.Bcf2Store.get_bcfxml() is None:
            cls.poll_message_set("Load or start a BCF project first.")
            return False
        return True

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        ours = bcfstore.Bcf2Store.get_bcfxml()
        try:
            theirs = load_other(self.filepath)
        except Exception as e:
            self.report({"ERROR"}, f"Could not read {self.filepath}: {e}")
            return {"CANCELLED"}
        if theirs is None or _version(theirs) != _version(ours):
            self.report({"ERROR"}, "The file is another BCF version than the loaded project; nothing was merged.")
            return {"CANCELLED"}
        _keep_alive.append(theirs)
        summary, undo = merge(ours, theirs)
        if any(undo.values()):
            bcfstore.Bcf2Store.dirty = True
            key = Bcf2UndoStore.push(_rollback, _commit, undo)
            tool.Bcf2.get_bcf_props().last_transaction = key
            Bcf2UndoStore.last_transaction = key
        bpy.ops.bcf2.load_bcf_topics()
        for line in summary.lines()[:40]:
            print(f"[BCF2] merge: {line}")
        self.report({"INFO"}, "Merged: " + summary.text())
        lines = summary.lines()
        if lines and not bpy.app.background:  # a popup in a background Blender crashes it
            tool.Blender.show_info_message("\n".join([summary.text()] + lines[:25]), "INFO")
        return {"FINISHED"}
