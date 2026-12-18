# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Dion Moult <dion@thinkmoult.com>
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
#
# This file was generated with the assistance of an AI coding tool.

"""Refresh every viewpoint's snapshot with the clash display currently shown.

Only the pictures change: each viewpoint is opened like Activate does (camera, clipping planes,
visibility), re-rendered with viewpoint_capture.snapshot_png (which draws the clash view into it),
and its snapshot replaced - camera, planes and visibility stored in the BCF stay exactly as they
were. It runs as a modal step machine because opening a viewpoint only takes full effect after
Blender has processed events (the clipping-plane refresh is itself a modal operator), so each
viewpoint gets a few timer ticks between opening and rendering. One undo step restores all the
old snapshots.
"""

import time

import bpy

import bonsai.tool as tool
from bonsai.bim.module.bcf2 import bcfstore, viewpoint_capture
from bonsai.bim.module.bcf2.undo import Bcf2UndoStore

TICK = 0.1  # seconds
SETTLE = 0.4  # seconds between opening a viewpoint and rendering it


class _SnapshotWalk:
    """Shared step machine of Refresh All Snapshots and Add Consecutive Snapshots to All. A plain class: Blender
    breaks a registered operator that another registered operator inherits from (its poll() goes missing)."""

    done_word = "Refreshed"

    @classmethod
    def poll(cls, context):
        if not bcfstore.Bcf2Store.get_bcfxml() or not len(tool.Bcf2.get_bcf_props().topics):
            cls.poll_message_set("Load a BCF project with topics first.")
            return False
        if not viewpoint_capture.find_view3d(context):
            cls.poll_message_set("No 3D viewport to render.")
            return False
        return True

    def _collect_items(self) -> list[tuple[int, str, str]]:
        """(topic index, topic guid, viewpoint key) to render: every viewpoint of every topic."""
        bcfxml = bcfstore.Bcf2Store.get_bcfxml()
        items = []
        for index, row in enumerate(tool.Bcf2.get_bcf_props().topics):
            topic = bcfxml.topics.get(row.name)
            if topic is not None:
                items += [(index, row.name, key) for key in tool.Bcf2.get_topic_viewpoint_names(topic)]
        return items

    def invoke(self, context, event):
        props = tool.Bcf2.get_bcf_props()
        self.items = self._collect_items()
        if not self.items:
            self.report({"INFO"}, "No viewpoints to refresh.")
            return {"CANCELLED"}
        self.view = viewpoint_capture.find_view3d(context)  # window, area, space, region
        self.restore_topic = props.active_topic_index
        self.old: dict[tuple[str, str], bytes] = {}
        self.new: dict[tuple[str, str], bytes] = {}
        self.missing: dict[tuple[str, str], bool] = {}  # had no snapshot file name in the markup
        self.position = 0
        self.render_at = None  # time the opened viewpoint gets rendered
        self.failed = 0
        self.started = time.time()
        from bonsai.bim.module.clash.decorator import ClashDecorator

        if not ClashDecorator.is_installed:
            self.report({"WARNING"}, "No clash view is shown - snapshots will have no clash highlights.")
        print(f"[BCF2] Refreshing {len(self.items)} viewpoint snapshot(s) with the current clash view...")
        self.timer = context.window_manager.event_timer_add(TICK, window=self.view[0])
        context.window_manager.modal_handler_add(self)
        self._status(context)
        return {"RUNNING_MODAL"}

    def _status(self, context) -> None:
        text = f"Refreshing BCF snapshots: {self.position}/{len(self.items)} - Esc to stop"
        if context.workspace:
            context.workspace.status_text_set(text)

    def _override(self) -> dict:
        window, area, _space, region = self.view
        return dict(window=window, area=area, region=region)

    def modal(self, context, event):
        try:
            return self._step(context, event)
        except Exception as e:
            # Leaving modal() with an exception cancels the operator without _finish: the timer and
            # status text would stay, the viewpoint stay open and the snapshots already replaced
            # get no undo step and no unsaved-changes flag.
            print(f"[BCF2] Snapshot refresh stopped by an error: {e!r}")
            return self._finish(context, cancelled=True)

    def _step(self, context, event):
        if event.type == "ESC":
            return self._finish(context, cancelled=True)
        # Any timer's tick drives the steps (Blender's events don't say which timer fired), timed by
        # the clock; everything is passed through so the clipping-plane refresh and others run.
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        if self.position >= len(self.items):
            return self._finish(context, cancelled=False)
        index, guid, key = self.items[self.position]
        if self.render_at is None:
            try:
                self._open(context, index, key)
            except Exception as e:  # e.g. a viewpoint that can't be opened: skip it, go on
                self.failed += 1
                self.position += 1
                print(f"[BCF2]   couldn't open {key} of topic {guid}: {e!r}")
                self._status(context)
                return {"PASS_THROUGH"}
            self.render_at = time.time() + SETTLE
            return {"PASS_THROUGH"}
        if time.time() < self.render_at:
            return {"PASS_THROUGH"}
        self.render_at = None
        self._render(context, guid, key)
        self.position += 1
        self._status(context)
        if self.position % 10 == 0 or self.position == len(self.items):
            print(
                f"[BCF2]   snapshots {self.position}/{len(self.items)}, {time.time() - self.started:.0f}s", flush=True
            )
        return {"PASS_THROUGH"}

    def _open(self, context, index: int, key: str) -> None:
        props = tool.Bcf2.get_bcf_props()
        if props.active_topic_index != index:
            props.active_topic_index = index
        with context.temp_override(**self._override()):
            bpy.ops.bcf2.activate_bcf_viewpoint(viewpoint_guid=key)

    def _render(self, context, guid: str, key: str) -> None:
        bcfxml = bcfstore.Bcf2Store.get_bcfxml()
        topic = bcfxml.topics[guid]
        try:
            viewpoint = topic.viewpoints[key]
            entry = next(vp for vp in tool.Bcf2.get_topic_viewpoints(topic) if vp.viewpoint == key)
            _window, _area, space, region = self.view
            context.view_layer.update()
            with context.temp_override(**self._override()):
                view, projection, width, height, _source = viewpoint_capture.view_matrices(bpy.context, space, region)
                snapshot = viewpoint_capture.snapshot_png(bpy.context, space, region, view, projection, width, height)
        except Exception as e:
            self.failed += 1
            print(f"[BCF2]   couldn't refresh {key} of topic {guid}: {e!r}")
            return
        self.old[(guid, key)] = viewpoint.snapshot
        self.missing[(guid, key)] = not entry.snapshot
        if not entry.snapshot:
            entry.snapshot = key.removesuffix(".bcfv") + ".png"
        viewpoint.snapshot = snapshot
        self.new[(guid, key)] = snapshot

    def _finish(self, context, cancelled: bool):
        context.window_manager.event_timer_remove(self.timer)
        if context.workspace:
            context.workspace.status_text_set(None)
        props = tool.Bcf2.get_bcf_props()
        try:
            with context.temp_override(**self._override()):
                if bpy.ops.bcf2.close_bcf_viewpoint.poll():
                    bpy.ops.bcf2.close_bcf_viewpoint()
        except Exception as e:  # still record what was refreshed (undo step + unsaved flag)
            print(f"[BCF2] Couldn't close the viewpoint after refreshing: {e!r}")
        if props.active_topic_index != self.restore_topic:
            props.active_topic_index = self.restore_topic
        if self.new:
            self._push_undo()
            bcfstore.Bcf2Store.dirty = True
        what = "Stopped" if cancelled else self.done_word
        message = (
            f"{what}: {len(self.new)}/{len(self.items)} snapshot(s) in {time.time() - self.started:.0f}s"
            + (f", {self.failed} failed (see terminal)" if self.failed else "")
            + (" - Save Current Project to keep them" if self.new else "")
        )
        print(f"[BCF2] {message}")
        self.report({"WARNING"} if cancelled or self.failed else {"INFO"}, message)
        return {"CANCELLED"} if cancelled and not self.new else {"FINISHED"}

    def _push_undo(self) -> None:
        # Everything the undo/redo callbacks need goes into `data`: they run long after this operator
        # instance is gone (touching `self` there raises ReferenceError).
        key = Bcf2UndoStore.push(
            _rollback, _commit, {"old": dict(self.old), "new": dict(self.new), "missing": dict(self.missing)}
        )
        tool.Bcf2.get_bcf_props().last_transaction = key
        Bcf2UndoStore.last_transaction = key
        # A modal operator's own undo push happens at the end - an explicit one gives Ctrl+Z a step
        # that matches last_transaction.
        bpy.ops.ed.undo_push(message="Refresh BCF Snapshots")


class RefreshBcf2Snapshots(_SnapshotWalk, bpy.types.Operator):
    """Re-render every viewpoint's snapshot with the clash display currently shown. Only the images
    change; cameras, clipping planes and visibility stay as stored. Esc stops; one undo restores"""

    bl_idname = "bcf2.refresh_all_snapshots"
    bl_label = "Refresh All Snapshots with Current Clashes"
    bl_options = {"REGISTER"}


def _apply(snapshots: dict, missing: dict | None) -> None:
    bcfxml = bcfstore.Bcf2Store.get_bcfxml()
    if not bcfxml:
        return
    for (guid, key), data in snapshots.items():
        topic = bcfxml.topics.get(guid)
        if topic is None or key not in topic.viewpoints:
            continue
        topic.viewpoints[key].snapshot = data
        if missing and missing.get((guid, key)):  # undo: it had no snapshot file name before
            entry = next((vp for vp in tool.Bcf2.get_topic_viewpoints(topic) if vp.viewpoint == key), None)
            if entry is not None:
                entry.snapshot = None


def _rollback(data) -> None:
    _apply(data["old"], data["missing"])
    print(f"[BCF2 undo] Restored {len(data['old'])} snapshot(s)")


def _commit(data) -> None:
    _apply(data["new"], None)
    print(f"[BCF2 redo] Re-applied {len(data['new'])} refreshed snapshot(s)")


class AddConsecutiveBcf2Snapshots(_SnapshotWalk, bpy.types.Operator):
    """Add a new viewpoint to every topic: the topic's newest viewpoint opened as stored, re-rendered with the
    clash view currently shown, and saved as the next viewpoint. The old viewpoints are kept as a history.
    Esc stops; one undo removes the added viewpoints"""

    # fork 2026-12-18 (Martin): Dalux keeps showing a viewpoint's first picture when a re-imported BCF replaces it
    # (Refresh All Snapshots), but shows viewpoints that are new. So this adds one instead of replacing.
    bl_idname = "bcf2.add_consecutive_snapshots"
    bl_label = "Add Consecutive Snapshots to All"
    bl_options = {"REGISTER"}
    done_word = "Added"

    def _collect_items(self) -> list[tuple[int, str, str]]:
        """Only each topic's newest viewpoint (the last in its markup): one new viewpoint per topic."""
        bcfxml = bcfstore.Bcf2Store.get_bcfxml()
        items = []
        for index, row in enumerate(tool.Bcf2.get_bcf_props().topics):
            topic = bcfxml.topics.get(row.name)
            names = tool.Bcf2.get_topic_viewpoint_names(topic) if topic is not None else []
            if names:
                items.append((index, row.name, names[-1]))
        return items

    def invoke(self, context, event):
        self.added: list[tuple[str, str]] = []  # (topic guid, new viewpoint key)
        self.handlers: dict[tuple[str, str], object] = {}
        self.entries: dict[tuple[str, str], object] = {}
        return _SnapshotWalk.invoke(self, context, event)

    def _status(self, context) -> None:
        text = f"Adding BCF snapshots: {self.position}/{len(self.items)} - Esc to stop"
        if context.workspace:
            context.workspace.status_text_set(text)

    def _render(self, context, guid: str, key: str) -> None:
        bcfxml = bcfstore.Bcf2Store.get_bcfxml()
        topic = bcfxml.topics[guid]
        try:
            source = topic.viewpoints[key]
            _window, _area, space, region = self.view
            context.view_layer.update()
            with context.temp_override(**self._override()):
                view, projection, width, height, _source = viewpoint_capture.view_matrices(bpy.context, space, region)
                snapshot = viewpoint_capture.snapshot_png(bpy.context, space, region, view, projection, width, height)
            new_key, handler, entry = _append_copy(bcfxml, topic, source, snapshot)
        except Exception as e:
            self.failed += 1
            print(f"[BCF2]   couldn't add a snapshot after {key} of topic {guid}: {e!r}")
            return
        self.added.append((guid, new_key))
        self.handlers[(guid, new_key)] = handler
        self.entries[(guid, new_key)] = entry
        self.new[(guid, new_key)] = snapshot  # counted in the report, and marks the run as having changed something

    def _finish(self, context, cancelled: bool):
        result = _SnapshotWalk._finish(self, context, cancelled)
        props = tool.Bcf2.get_bcf_props()
        props.refresh_topic(context)  # the viewpoint list of the active topic shows the new ones
        return result

    def _push_undo(self) -> None:
        data = {"added": list(self.added), "handlers": dict(self.handlers), "entries": dict(self.entries)}
        key = Bcf2UndoStore.push(_remove_added, _readd, data)
        tool.Bcf2.get_bcf_props().last_transaction = key
        Bcf2UndoStore.last_transaction = key
        bpy.ops.ed.undo_push(message="Add Consecutive BCF Snapshots")


def _append_copy(bcfxml, topic, source, snapshot: bytes):
    """Append a copy of viewpoint `source` (same camera, clipping planes, visibility) with a new GUID and this
    snapshot to the topic. Returns (new key, handler, markup entry)."""
    import copy
    import uuid

    import bcf.v2.model
    import bcf.v2.visinfo
    import bcf.v3.model
    import bcf.v3.visinfo

    bcf_v2 = (bcfxml.version.version_id or "").startswith("2")
    mdl = bcf.v2.model if bcf_v2 else bcf.v3.model
    guid = str(uuid.uuid4())
    info = copy.deepcopy(source.visualization_info)
    info.guid = guid
    handler_module = bcf.v2.visinfo if bcf_v2 else bcf.v3.visinfo
    handler = handler_module.VisualizationInfoHandler(
        visualization_info=info,
        snapshot=snapshot,
        bitmaps=dict(getattr(source, "bitmaps", None) or {}),
        xml_handler=None if bcf_v2 else viewpoint_capture.bcf3_xml_handler(),
    )
    new_key = guid + ".bcfv"
    topic.viewpoints[new_key] = handler
    viewpoints = tool.Bcf2.get_topic_viewpoints(topic)
    entry = mdl.ViewPoint(viewpoint=new_key, guid=guid, snapshot=guid + ".png", index=len(viewpoints))
    viewpoints.append(entry)
    tool.Bcf2.set_topic_viewpoints(topic, viewpoints)
    return new_key, handler, entry


def _remove_added(data) -> None:
    bcfxml = bcfstore.Bcf2Store.get_bcfxml()
    if not bcfxml:
        return
    for guid, key in data["added"]:
        topic = bcfxml.topics.get(guid)
        if topic is None:
            continue
        topic.viewpoints.pop(key, None)
        viewpoints = [vp for vp in tool.Bcf2.get_topic_viewpoints(topic) if vp.viewpoint != key]
        tool.Bcf2.set_topic_viewpoints(topic, viewpoints)
    tool.Bcf2.get_bcf_props().refresh_topic(bpy.context)
    print(f"[BCF2 undo] Removed {len(data['added'])} added viewpoint(s)")


def _readd(data) -> None:
    bcfxml = bcfstore.Bcf2Store.get_bcfxml()
    if not bcfxml:
        return
    for guid, key in data["added"]:
        topic = bcfxml.topics.get(guid)
        if topic is None or key in topic.viewpoints:
            continue
        topic.viewpoints[key] = data["handlers"][(guid, key)]
        viewpoints = tool.Bcf2.get_topic_viewpoints(topic)
        viewpoints.append(data["entries"][(guid, key)])
        tool.Bcf2.set_topic_viewpoints(topic, viewpoints)
    tool.Bcf2.get_bcf_props().refresh_topic(bpy.context)
    print(f"[BCF2 redo] Re-added {len(data['added'])} viewpoint(s)")
