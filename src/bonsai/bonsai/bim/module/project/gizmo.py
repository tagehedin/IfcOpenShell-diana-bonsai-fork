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


import bpy
from bpy.types import GizmoGroup
from mathutils import Matrix

import bonsai.tool as tool
from bonsai.bim.module.project import clipping_plane_fill
from bonsai.bim.module.project.operator import RefreshClippingPlanes


def _matrices_close(a: Matrix, b: Matrix, tolerance: float = 1e-5) -> bool:
    return all(abs(x - y) <= tolerance for row_a, row_b in zip(a, b) for x, y in zip(row_a, row_b))


class ClippingPlane(GizmoGroup):
    bl_idname = "OBJECT_GGT_bim_clipping_plane"
    bl_label = "Clipping Plane"
    bl_space_type = "VIEW_3D"
    bl_region_type = "WINDOW"
    bl_options = {"3D", "PERSISTENT"}

    # 2026-09-08: fill regeneration on drag-end is triggered directly from
    # here, not inferred by RefreshClippingPlanes.modal() polling
    # window.modal_operators on every tick (which it still does, but only to
    # suppress fill *during* a drag - see operator.py). That polling-based
    # approach was found live to sometimes fire in rapid, sub-millisecond
    # bursts (over 1000 calls/sec at times, confirmed via a caller-tracking
    # diagnostic), each burst able to trigger real ~4s regenerate() runs
    # back to back - this is a much more direct source of truth: this
    # GizmoGroup is the one place that actually owns the arrow gizmo's drag,
    # so it doesn't need to infer anything, only notice its own state
    # changed.
    _GIZMO_DRAG_OPERATOR = "GIZMOGROUP_OT_gizmo_tweak"

    @classmethod
    def poll(cls, context):
        obj = context.object
        props = tool.Project.get_project_props()
        return (
            context.selected_objects
            and obj
            and obj.name.startswith("ClippingPlane")
            and obj in [sp.obj for sp in props.clipping_planes]
        )

    def setup(self, context):
        self.obj = None
        self.offset = 0
        self.mw = Matrix()
        self._was_dragging = False

        self.gizmo = self.gizmos.new("GIZMO_GT_arrow_3d")

        def move_get_x():
            return self.offset

        def move_set_x(value):
            # diana-bonsai-fork 2026-12-09: during the drag only the cut follows the arrow; the plane
            # object stays put and moves once on release (_commit_move). Moving the object every mouse
            # step cost a full depsgraph update each time: 22-52 ms per step with big links shown,
            # 0.2 ms without (measured on Linux), while navigating never pays it.
            self.offset = value
            if self.obj:
                RefreshClippingPlanes.matrix_override[self.obj.name] = self._target_matrix()
                RefreshClippingPlanes.refresh_clipping_planes(None, bpy.context)

        self.gizmo.target_set_handler("offset", get=move_get_x, set=move_set_x)

    def _target_matrix(self) -> Matrix:
        target = self.mw.copy()
        target.col[3] = self.mw.col[3] + self.mw.normalized().col[2] * self.offset
        return target

    def _commit_move(self) -> None:
        """Release: move the plane object once to where the cut already is. Deferred to a one-shot timer
        because refresh() runs while the viewport is drawing, where data must not be written."""
        if not self.obj:
            return
        name, target = self.obj.name, self._target_matrix()

        def commit():
            RefreshClippingPlanes.matrix_override.pop(name, None)
            obj = bpy.data.objects.get(name)
            if obj:
                obj.matrix_world = target
                try:
                    bpy.ops.ed.undo_push(message="Move Clipping Plane")
                except Exception:
                    pass
            if tool.Project.get_project_props().clipping_plane_fill:
                clipping_plane_fill.schedule_regenerate()
            return None

        bpy.app.timers.register(commit, first_interval=0.0)

    def refresh(self, context):
        # Tolerant comparison: a plane whose matrix was assigned with an arbitrary rotation (e.g. one
        # created from a BCF viewpoint) reads back ~1e-8 different after Blender re-derives it from
        # loc/rot/scale. An exact != then looked like "moved by someone else" on every redraw and
        # re-based the drag mid-drag - big jumps, sometimes the wrong way.
        # The object does not move during a drag (see move_set_x), so self.mw is the drag start and
        # the arrow sits at self.mw + offset; once the object has moved (commit or by the user),
        # re-base on its new matrix.
        if self.obj != context.object or not _matrices_close(self.mw, context.object.matrix_world):
            self.obj = context.object
            self.offset = 0
            self.mw = context.object.matrix_world.copy()
        self.gizmo.matrix_basis = self.mw.normalized()

        # window.modal_operators (not self.gizmo.is_modal, which was found
        # live earlier this session to flicker False/True several times
        # mid-drag on longer drags, some internal re-arm in the arrow
        # gizmo) - this is called during every redraw while this group is
        # active, including the few redraws Blender does immediately after
        # a drag ends (its own highlight-fade), so it reliably sees the
        # transition without needing any timer of its own.
        window = context.window
        is_dragging = bool(window) and any(op.bl_idname == self._GIZMO_DRAG_OPERATOR for op in window.modal_operators)
        if self._was_dragging and not is_dragging:
            if abs(self.offset) > 1e-9:
                self._commit_move()  # also schedules the fill, after the move
            elif self.obj:
                # Cancelled (right-click/Esc) or no movement. The gizmo's cancel already set the offset
                # back to 0 through move_set_x, which re-cut at the start position, so only drop the
                # override. (Never write the cut from a bpy.app.timers callback: the viewport may not
                # repaint, see memory feature_clipping_plane_fill.)
                RefreshClippingPlanes.matrix_override.pop(self.obj.name, None)
        self._was_dragging = is_dragging
