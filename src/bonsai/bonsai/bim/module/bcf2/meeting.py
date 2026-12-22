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
"""Mötesläge: walk through BCF topics in a coordination meeting with the keyboard (fork, batch 7b-22).

PgDn / PgUp: next / previous topic, its first viewpoint opens. 1-9: set the status (the project's statuses in
their order, shown in the header). Tab: write a comment. I: show only the topic's elements (Blender's local view),
again to leave it. Esc: end. Everything else (navigation, selection, G/R/S) passes through to Blender.
After each status or comment the BCF is saved to our own copy (Ctrl+S's rule: a received file is never overwritten),
so a crash during the meeting loses nothing. Works on the loaded BCF only; no connection to anything outside.
"""

from __future__ import annotations

import bpy

import bonsai.tool as tool
from bonsai.bim.module.bcf2 import bcfstore

KEYS_STATUS = ("ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT", "NINE")


def statuses(context) -> list[str]:
    from bonsai.bim.module.bcf2.operator import _allowed_values
    from bonsai.bim.module.bcf2.prop import get_extensions_items

    try:
        values = list(get_extensions_items(tool.Bcf2.get_bcf_props(), context, "", "topic_statuses"))
    except Exception:
        values = []
    bcfxml = bcfstore.Bcf2Store.get_bcfxml()
    # Without the project's own list (a Dalux export has none) the file only shows the statuses in use - often
    # just "Open" - so a topic could never be closed in the meeting: offer Open and Closed too.
    if bcfxml is not None and not _allowed_values(bcfxml, "topic_statuses", "topic_status"):
        values += [v for v in ("Open", "Closed") if v not in values]
    return values[:9]


def _view3d(context):
    if context.area and context.area.type == "VIEW_3D":
        return context.area
    areas = [a for a in context.window.screen.areas if a.type == "VIEW_3D"] if context.window else []
    return max(areas, key=lambda a: a.width * a.height) if areas else None


def _autosave(op) -> None:
    try:
        level, msg = bcfstore.save_own_copy()
    except Exception as e:
        level, msg = "ERROR", f"BCF save failed, the file on disk was not changed: {e!r}"
    if msg and level != "INFO":
        op.report({level}, msg)


class MeetingComment(bpy.types.Operator):
    bl_idname = "bcf2.meeting_comment"
    bl_label = "Kommentar"
    bl_description = "Add a comment to the active topic and save the BCF"
    bl_options = {"REGISTER", "UNDO"}

    text: bpy.props.StringProperty(name="Kommentar")

    @classmethod
    def poll(cls, context):
        return tool.Bcf2.get_bcf_props().active_topic is not None

    def invoke(self, context, event):
        self.text = ""
        return context.window_manager.invoke_props_dialog(self, width=520)

    def execute(self, context):
        if not self.text.strip():
            return {"CANCELLED"}
        props = tool.Bcf2.get_bcf_props()
        props.comment = self.text.strip()
        try:
            old_related = props.has_related_viewpoint
            props.has_related_viewpoint = False
        except Exception:
            old_related = None
        try:
            bpy.ops.bcf2.add_bcf_comment()
        finally:
            props.comment = ""
            if old_related is not None:
                props.has_related_viewpoint = old_related
        _autosave(self)
        return {"FINISHED"}


class MeetingMode(bpy.types.Operator):
    bl_idname = "bcf2.meeting_mode"
    bl_label = "Mötesläge"
    bl_description = (
        "Walk through the topics with the keyboard: PgDn/PgUp next/previous, 1-9 status, Tab comment, "
        "I show only the topic's elements, Esc end"
    )

    @classmethod
    def poll(cls, context):
        props = tool.Bcf2.get_bcf_props()
        if bcfstore.Bcf2Store.get_bcfxml() is None or not len(props.topics):
            cls.poll_message_set("Load a BCF with topics first.")
            return False
        if _view3d(context) is None:
            cls.poll_message_set("Needs a 3D view in this window.")
            return False
        return True

    def invoke(self, context, event):
        self.statuses = statuses(context)
        self.area = _view3d(context)
        props = tool.Bcf2.get_bcf_props()
        if props.active_topic_index < 0 or props.active_topic_index >= len(props.topics):
            props.active_topic_index = 0
        self._open()
        context.window_manager.modal_handler_add(self)
        self._header(context)
        return {"RUNNING_MODAL"}

    def _open(self) -> None:
        from bonsai.bim.module.bcf2.operator import _open_first_viewpoint

        props = tool.Bcf2.get_bcf_props()
        region = next((r for r in self.area.regions if r.type == "WINDOW"), None)
        try:
            with bpy.context.temp_override(area=self.area, region=region):
                _open_first_viewpoint(self, props.topics[props.active_topic_index])
        except Exception as e:
            self.report({"WARNING"}, f"Could not open the viewpoint: {e}")

    def _header(self, context) -> None:
        props = tool.Bcf2.get_bcf_props()
        topic = props.topics[props.active_topic_index]
        keys = "  ".join(f"{i + 1} {s}" for i, s in enumerate(self.statuses))
        text = (
            f"Möte {props.active_topic_index + 1}/{len(props.topics)}: {topic.title}  [{topic.status or '-'}]"
            f"    PgDn/PgUp  {keys}  Tab kommentar  I isolera  Esc avsluta"
        )
        if self.area:
            self.area.header_text_set(text)

    def _set_status(self, context, status: str) -> None:
        props = tool.Bcf2.get_bcf_props()
        topic = props.topics[props.active_topic_index]
        if topic.status == status:
            return
        topic.status = status
        bpy.ops.bcf2.edit_bcf_topic()
        _autosave(self)

    def _end(self, context):
        if self.area:
            self.area.header_text_set(None)
        return {"FINISHED"}

    def modal(self, context, event):
        props = tool.Bcf2.get_bcf_props()
        if bcfstore.Bcf2Store.get_bcfxml() is None or not len(props.topics):
            return self._end(context)
        if event.value != "PRESS":
            return {"PASS_THROUGH"}
        if event.type == "ESC":
            return self._end(context)
        if event.type in ("PAGE_DOWN", "PAGE_UP"):
            step = 1 if event.type == "PAGE_DOWN" else -1
            new = props.active_topic_index + step
            if 0 <= new < len(props.topics):
                props.active_topic_index = new
                self._open()
            self._header(context)
            return {"RUNNING_MODAL"}
        if event.type in KEYS_STATUS and not (event.ctrl or event.alt or event.shift):
            i = KEYS_STATUS.index(event.type)
            if i < len(self.statuses):
                self._set_status(context, self.statuses[i])
                self._header(context)
                return {"RUNNING_MODAL"}
            return {"PASS_THROUGH"}
        if event.type == "TAB" and not (event.ctrl or event.alt or event.shift):
            bpy.ops.bcf2.meeting_comment("INVOKE_DEFAULT")
            return {"RUNNING_MODAL"}
        if event.type == "I" and not (event.ctrl or event.alt or event.shift):
            region = next((r for r in self.area.regions if r.type == "WINDOW"), None)
            with context.temp_override(area=self.area, region=region):
                if context.selected_objects or self.area.spaces.active.local_view:
                    bpy.ops.view3d.localview(frame_selected=False)
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}
