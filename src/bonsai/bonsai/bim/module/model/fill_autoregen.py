# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 Martin Hedin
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

"""Regenerate a filling's opening automatically when the user has finished moving or rotating it.

A filling is anything placed in a host's void (IfcRelFillsElement: windows, doors, hatches, grilles).
Upstream Bonsai only writes the filling's own placement after a move; the opening (the hole in the wall)
stays behind until the user presses Regen (Shift+G). This module does that Regen for them.

When is a move "finished"? G/R/S transforms are invisible to ``window.modal_operators`` and a
"has it stopped moving" timer fires on ordinary pauses mid-drag (both learnt the hard way, see memory
feedback_blender_modal_capture_debounce). The reliable edge is Blender's operator history: a transform
is appended to ``window_manager.operators`` only when it is confirmed, never during the drag, and a
cancelled transform restores the object. So: the depsgraph handler notes fillings whose transform
changed, a light timer waits until the history gains a new entry, and then every noted filling that
really differs from its IFC placement (``tool.Ifc.is_moved``) is regenerated with Bonsai's own
``bim.recalculate_fill``, in one batch.

Part 2 rules, applied by ``update_fillings`` before the Regen (Martin 2026-12-14):
- rotation: a filling may keep its orientation or turn 180 deg about the vertical (a flip); any other rotation
  (90 deg, tilt) is snapped back to the nearer of the two, since the hole would follow it and become a slot.
- a 180 deg turn is redone about the filling's own centre (a flip in place), not about its corner origin.
- leaving the host: not allowed (Revit rule, Martin 2026-12-14, replacing an earlier "detach"): a filling
  moved completely out of its host is put back at its last position.
- another wall (part 4, 2026-12-16, fill_rehost): a filling whose centre now lies in another wall moves into it.
- save: ``sync_before_save`` (called from bim.save_project) updates every moved filling first.

One move = one undo step (2026-12-16). Bonsai ties its IFC transactions to Blender's undo steps through
``BIMProperties.last_transaction``, which Blender saves with each undo step: on undo/redo Bonsai rolls the IFC
back or forward to the key stored in the step it lands on. Blender writes an undo step the moment an operator
finishes, so a Regen that runs later (from the timer) can only become a second step, and the first Ctrl+Z then
took the IFC back while the window stayed moved. So the Regen now runs inside the move itself, as the last step
of the macro the keys start (``UpdateFillingsAfterTransform``): Bonsai's G, Shift+D, Alt+D and Ctrl+Shift+D
macros (one line each in geometry/__init__.py) and the fork's R, S, Alt+G and Alt+R macros below. Blender then
writes one undo step after the Regen, and Bonsai's history holds both IFC transactions (the move's and the
Regen's) under that one step, so one Ctrl+Z / Ctrl+Shift+Z restores Blender and IFC together.

A drag of the selection moves nothing: it selects with a box.
The timer remains as a fallback for moves that do not come from those (the Move tool, its gizmo arrows, menu
entries, typing in the N panel). Moves by a plain Blender transform operator (``REPLAY_OPS``: the Move/Rotate/Scale
tools and their gizmos, the Transform menu) are replayed into one undo step (7b, 2026-12-22): the timer undoes the
move's step, checks that this put the moved windows back (else it redoes it and does the old two-step Regen), and
runs ``ReplayTransform``, which sets the same transforms again and regenerates in one operator, so one Ctrl+Z /
Ctrl+Shift+Z covers both. Remaining limits: other moves get the Regen as its own undo step (the first Ctrl+Z
restores the old hole with the window still moved, Bonsai's ordinary "moved, not yet regenerated" state, the
second restores the window); a move made without any operator (N panel) is regenerated at the user's next action,
and so is a redo (regenerating inside a redo would clear the rest of the redo stack); "Adjust Last Operation" (F9)
after a replayed move shows the replay, which has nothing to adjust.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

import bpy
import numpy as np
from bpy.app.handlers import persistent
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.window_trim import karm_box  # the box without a window type's trim

POLL_S = 0.1

_pending: set[str] = set()
# Every object whose transform changed while a Regen is pending (the replay restores all of them, not only windows).
_moved_all: set[str] = set()
_replay: dict[str, tuple] = {}
# Plain Blender transform operators whose undo step only moves objects: safe to undo and replay.
REPLAY_OPS = {
    "TRANSFORM_OT_translate",
    "TRANSFORM_OT_rotate",
    "TRANSFORM_OT_resize",
    "TRANSFORM_OT_transform",
    "TRANSFORM_OT_mirror",
    "TRANSFORM_OT_trackball",
}
_baseline: tuple[int, int] | None = None
_running = False


def _history_key() -> tuple[int, int]:
    ops = bpy.context.window_manager.operators
    return (len(ops), ops[-1].as_pointer()) if len(ops) else (0, 0)


def _is_filling(obj: bpy.types.Object) -> bool:
    element = tool.Ifc.get_entity(obj)
    return bool(element and getattr(element, "FillsVoids", None))


# Objects known NOT to be fillings, so a G/R/S drag of many elements does not ask the IFC again on every step
# (perf 2026-12-16: 2,000 moved walls cost ~30 ms per step here, ~8 ms with this set). Keyed by (object name, object
# pointer): the pointer stops a rename (which is no IFC operator) from handing a cached name to a window.
# Valid only for one IFC state: any IFC operator (a new IfcRelFillsElement, a re-host, a delete, a new object),
# an undo/redo, or another file changes _ifc_state_key() and empties it. Never filled while an IFC operator runs.
# Worst case if it were ever stale: a window's hole is not auto-regenerated (Regen and Save still fix it).
_not_filling: set[tuple[str, int]] = set()
_not_filling_key: tuple | None = None


def _ifc_state_key() -> tuple | None:
    from bonsai.bim.ifc import IfcStore

    if IfcStore.current_transaction:
        return None
    from bonsai.bim.file_token import file_token  # not id(): a new file can reuse a freed file's address

    return (file_token(IfcStore.file), IfcStore.last_transaction, len(IfcStore.history), len(IfcStore.future))


@persistent
def on_depsgraph_update(scene, depsgraph) -> None:
    global _baseline, _not_filling_key
    if _running or not tool.Ifc.get():
        return
    key = _ifc_state_key()
    if key is None or key != _not_filling_key:
        _not_filling.clear()
        _not_filling_key = key
    found = False
    if not bpy.app.timers.is_registered(_poll):
        _moved_all.clear()
    for update in depsgraph.updates:
        if not update.is_updated_transform or not isinstance(update.id, bpy.types.Object):
            continue
        obj = update.id.original
        try:
            if obj.library:  # linked-library objects are never elements of this IFC
                continue
            name = obj.name
            _moved_all.add(name)
            if name in _pending:
                continue
            cache_key = (name, obj.as_pointer())
            if cache_key in _not_filling:
                continue
            if _is_filling(obj):
                _pending.add(name)
                found = True
            elif key is not None:
                _not_filling.add(cache_key)
        except ReferenceError:
            continue
    if found and not bpy.app.timers.is_registered(_poll):
        _baseline = _history_key()
        bpy.app.timers.register(_poll, first_interval=POLL_S)


@persistent
def on_load(*args) -> None:
    reset()


@persistent
def on_undo_redo(*args) -> None:
    """An undo/redo is not a confirmed move. It also empties the operator history, which _poll took as one,
    and it ran right away, before the depsgraph had re-evaluated the restored objects: their matrix_world still
    read as the origin, so the window counted as moved and a Regen ran inside the undo, clearing Bonsai's redo
    history (found 2026-12-16). Wait for the user's next operator instead."""
    global _baseline
    if bpy.app.timers.is_registered(_poll):
        _baseline = None


def reset() -> None:
    global _baseline, _not_filling_key
    _pending.clear()
    _moved_all.clear()
    _replay.clear()
    _not_filling.clear()
    _not_filling_key = None
    _baseline = None
    if bpy.app.timers.is_registered(_poll):
        bpy.app.timers.unregister(_poll)


def _poll():
    global _baseline
    if not _pending:
        return None
    if _baseline is None:  # set by on_undo_redo: count only operators run after the undo/redo
        _baseline = _history_key()
        return POLL_S
    if _history_key() == _baseline:
        return POLL_S  # the move (or whatever changed it) hasn't been confirmed yet
    _finalize()
    return None


def _finalize() -> None:
    names = list(_pending)
    _pending.clear()
    if not tool.Ifc.get():
        return
    from bonsai.bim.module.geometry import fork_apply_menu

    if fork_apply_menu.take_back():  # Blender's Apply is no move
        _moved_all.clear()
        return
    objs = moved_fillings(bpy.data.objects.get(n) for n in names)
    moved = list(_moved_all)
    _moved_all.clear()
    if objs and not _replay_move(objs, moved):
        # fork review 12-22: an undo inside the replay frees Object references: look them up again by name
        objs = moved_fillings(bpy.data.objects.get(n) for n in names)
        if objs:
            _run_update(objs)


def _override() -> dict:
    override = {}
    window = bpy.context.window or next(iter(bpy.context.window_manager.windows), None)
    if window:
        override["window"] = window
        override["screen"] = window.screen
        area = next((a for a in window.screen.areas if a.type == "VIEW_3D"), None)
        if area:
            override["area"] = area
            override["region"] = next((r for r in area.regions if r.type == "WINDOW"), None)
    return override


def _basis(obj) -> tuple:
    return tuple(v for row in obj.matrix_basis for v in row)


def _replay_move(objs: list, moved_names: list) -> bool:
    """Undo the move's own step and redo it with the Regen as one step. True when done; False leaves everything
    as it was (the caller then runs the Regen as its own step)."""
    global _running
    if bpy.app.background:  # no undo stack without a window
        return False
    ops = bpy.context.window_manager.operators
    if not len(ops) or ops[-1].bl_idname not in REPLAY_OPS:
        return False
    after = {}
    for name in dict.fromkeys(moved_names + [o.name for o in objs]):
        obj = bpy.data.objects.get(name)
        if obj is not None and not obj.library:
            after[name] = _basis(obj)
    fillings = [o.name for o in objs]
    override = _override()
    if "window" not in override:
        return False
    _running = True
    undone = False
    try:
        with bpy.context.temp_override(**override):
            bpy.ops.ed.undo()
            undone = True
            back = {n for n, m in after.items() if (o := bpy.data.objects.get(n)) is not None and _basis(o) != m}
            if not any(n in back for n in fillings):
                # The step undone was not this move (or did not move the windows): put it back, no replay.
                bpy.ops.ed.redo()
                return False
            _replay.clear()
            _replay.update({n: after[n] for n in back})
            bpy.ops.bim.fork_replay_transform("EXEC_DEFAULT", True)
        return True
    except Exception as e:  # never let the replay break the session; the caller's plain Regen still runs
        print(f"Moved fillings: one-step replay failed: {e!r}")
        if undone:  # fork review 12-22: give the user's move back before the plain Regen runs
            try:
                with bpy.context.temp_override(**override):
                    bpy.ops.ed.redo()
            except Exception as e2:
                print(f"Moved fillings: redo after a failed replay failed too: {e2!r}")
        return False
    finally:
        _running = False
        _replay.clear()


def moved_fillings(candidates: Iterable[bpy.types.Object | None]) -> list[bpy.types.Object]:
    """Fillings among candidates whose Blender transform differs from their IFC placement."""
    objs = []
    for obj in candidates:
        try:
            if obj and _is_filling(obj) and tool.Ifc.is_moved(obj):
                objs.append(obj)
        except ReferenceError:
            continue
    return objs


def all_moved_fillings() -> list[bpy.types.Object]:
    ifc_file = tool.Ifc.get()
    if not ifc_file:
        return []
    return moved_fillings(tool.Ifc.get_object(r.RelatedBuildingElement) for r in ifc_file.by_type("IfcRelFillsElement"))


def _run_update(objs: list[bpy.types.Object]) -> None:
    global _running
    override = _override()
    _running = True
    try:
        with bpy.context.temp_override(**override):
            # undo=True: its own undo step. Without it, the IFC transaction of a timer-driven operator has
            # no Blender undo step and Bonsai rolls it back together with whatever step comes next, which
            # left Blender and IFC disagreeing after an undo (seen in a GUI test 2026-12-14).
            # (not in background Blender: an undo push without a window segfaults, found 2026-12-14)
            bpy.ops.bim.update_moved_fillings(
                "EXEC_DEFAULT", not bpy.app.background, names="\n".join(o.name for o in objs)
            )
    except Exception as e:  # never let a handler-driven update break the user's session
        print(f"Moved fillings: update failed: {e!r}")
    finally:
        _running = False


def sync_before_save() -> dict[str, int]:
    """Called from bim.save_project (inside its IFC transaction): no filling may be saved with a stale hole,
    e.g. after redo-then-save, where the deferred Regen would otherwise come after the save."""
    global _running
    objs = all_moved_fillings()
    if not objs:
        return {}
    _running = True
    try:
        return update_fillings(objs)
    finally:
        _running = False
        _pending.clear()


# ---------------------------------------------------------------------------------------------------------------------
# The rules applied to a moved filling


ROTATION_TOLERANCE = math.radians(0.5)
# A filling whose box overlaps its host by less than this on any host axis counts as outside the host
# (also the distance under which a flip counts as already turned about its centre).
OUTSIDE_TOLERANCE = 0.001

_RZ180 = np.diag([-1.0, -1.0, 1.0])


def _rotation_angle(a: np.ndarray, b: np.ndarray) -> float:
    return math.acos(max(-1.0, min(1.0, (np.trace(a.T @ b) - 1.0) / 2.0)))


def _last_ifc_matrix(obj: bpy.types.Object) -> Matrix | None:
    """World matrix (without scale) the object had when its placement was last written to IFC.
    Bonsai records it as location/rotation checksums on every placement commit; tool.Ifc.is_moved reads them too."""
    oprops = tool.Blender.get_object_bim_props(obj)
    if not oprops.location_checksum or not oprops.rotation_checksum:
        return None
    loc = tool.Blender.np_frombuffer_legacy(eval(oprops.location_checksum), 3).astype(np.float64)
    rot = tool.Blender.np_frombuffer_legacy(eval(oprops.rotation_checksum), 9).reshape(3, 3).astype(np.float64)
    m = Matrix(rot.tolist()).to_4x4()
    m.translation = Vector(loc.tolist())
    return m


def _with_scale(matrix: Matrix, obj: bpy.types.Object) -> Matrix:
    return matrix @ Matrix.Diagonal(obj.matrix_world.to_scale()).to_4x4()


def _without_scale(matrix: Matrix) -> Matrix:
    loc, rot, _ = matrix.decompose()
    return Matrix.LocRotScale(loc, rot, None)


def _reference_matrix(obj: bpy.types.Object, host_obj: bpy.types.Object | None = None) -> Matrix | None:
    """Where the filling would be now if it had only followed its host since the last IFC commit.

    The filling's last IFC placement, carried along by whatever move its host has made since its own last commit
    (a wall rotated together with its windows, or a Block instance rotated with its anchor). Without a moved host
    this is simply the filling's last IFC placement."""
    previous = _last_ifc_matrix(obj)
    if previous is None:
        return None
    if host_obj is None or not tool.Ifc.is_moved(host_obj):
        return previous
    host_previous = _last_ifc_matrix(host_obj)
    if host_previous is None:
        return previous
    return _without_scale(host_obj.matrix_world) @ host_previous.inverted() @ previous


def limit_rotation(obj: bpy.types.Object, host_obj: bpy.types.Object | None = None) -> str | None:
    """Allow only the filling's previous orientation in its host or a 180 deg turn about the vertical (a flip).

    - A flip is redone as a turn about the filling's own centre, like Revit's "flip facing": Blender rotates
      about the object origin, which for a window is a corner, so R Z 180 would swing it out of the wall.
    - Any other rotation (90 deg, tilts) is snapped back to the previous orientation, keeping the position.

    The reference is the filling's own last IFC placement, not its opening's axes: openings exported by other
    tools often have axes that differ from the filling's by design. If the host has moved too (rotated together
    with the filling, or as part of a Block), the reference follows the host, so a filling that turned with its
    wall counts as unchanged (audit DW-01, 2026-12-15). Returns "flipped", "snapped" or None."""
    previous = _reference_matrix(obj, host_obj)
    if previous is None:
        return None
    prev_rot = np.array(previous.to_3x3(), dtype=np.float64)
    current = np.array(obj.matrix_world.to_3x3().normalized(), dtype=np.float64)
    keep = _rotation_angle(prev_rot, current)
    flip = _rotation_angle(_RZ180 @ prev_rot, current)
    if keep <= ROTATION_TOLERANCE:
        return None
    if flip <= ROTATION_TOLERANCE:
        # the karm's centre: a window type's trim (bänk, bleck) must not shift the turn (2026-12-17, review R1)
        centre = previous @ (sum(karm_box.local_corners(obj), Vector()) / 8)
        turned = Matrix.Translation(centre) @ Matrix.Rotation(math.pi, 4, "Z") @ Matrix.Translation(-centre) @ previous
        if (turned.translation - obj.matrix_world.translation).length <= OUTSIDE_TOLERANCE:
            return None  # already turned about its centre
        obj.matrix_world = _with_scale(turned, obj)
        return "flipped"
    loc = obj.matrix_world.translation.copy()
    restored = previous.copy()
    restored.translation = loc
    obj.matrix_world = _with_scale(restored, obj)
    return "snapped"


def restore_last_position(obj: bpy.types.Object, host_obj: bpy.types.Object | None = None) -> bool:
    """Put the filling back where it was in its host (following the host if the host has moved too)."""
    previous = _reference_matrix(obj, host_obj)
    if previous is None:
        return False
    obj.matrix_world = _with_scale(previous, obj)
    return True


def get_host_obj(element) -> bpy.types.Object | None:
    for rel in element.FillsVoids or ():
        for void in rel.RelatingOpeningElement.VoidsElements or ():
            return tool.Ifc.get_object(void.RelatingBuildingElement)
    return None


def is_outside_host(obj: bpy.types.Object, host_obj: bpy.types.Object) -> bool:
    """True if the filling's box no longer overlaps its host's box at all (both boxes in the host's own axes,
    so a straight wall's box is tight). A filling partly past the end of the wall still counts as inside."""
    to_host = host_obj.matrix_world.inverted()
    pts = [to_host @ (obj.matrix_world @ Vector(c)) for c in obj.bound_box]
    host = [Vector(c) for c in host_obj.bound_box]
    for i in range(3):
        overlap = min(max(p[i] for p in pts), max(h[i] for h in host)) - max(
            min(p[i] for p in pts), min(h[i] for h in host)
        )
        # In a plan drawing a door is its flat symbol, without height: lying in the wall's extent is enough then.
        flat = max(p[i] for p in pts) - min(p[i] for p in pts) < OUTSIDE_TOLERANCE
        if overlap < (-OUTSIDE_TOLERANCE if flat else OUTSIDE_TOLERANCE):
            return True
    return False


def _refresh_header(objs) -> None:
    """Show the moved active element's new Offset and Inset in the tool header (Bonsai only re-reads on selection).

    Both fields ignore a value equal to the element's real one, so this never triggers an apply."""
    active = bpy.context.view_layer.objects.active
    if active not in objs:
        return
    from bonsai.bim.module.model import fill_inset, offset_live

    props = tool.Model.get_model_props()
    if (inset := fill_inset.measure_inset(active)) is not None:
        props.fill_inset = round(inset, 5) + 0.0
    if (offset := offset_live.get_offset_from_storey(active)) is not None:
        props.wall_offset_from_level = offset
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def update_fillings(objs: list[bpy.types.Object], allow_rehost: bool = True) -> dict[str, int]:
    """Apply the rules to moved fillings, then regenerate their openings. Must run inside an IFC operator.

    allow_rehost: a filling whose centre now lies in another wall moves into that wall (part 4, fill_rehost);
    messages for the user are left in fill_rehost.messages."""
    from bonsai.bim.module.model import curved_wall, fill_rehost  # fill_rehost imports this module

    stats = {"re-hosted": 0, "flipped": 0, "rotation restored": 0, "kept in host": 0, "regenerated": 0}
    fill_rehost.messages.clear()
    from bonsai.bim.module.curtain_wall import builder as curtain_wall

    regen = []
    rehosted = []
    objs = curtain_wall.keep_in_grid(objs, stats, fill_rehost.messages)  # a curtain wall's doors stand in its grid
    for obj in objs:
        element = tool.Ifc.get_entity(obj)
        if not element or not element.FillsVoids:
            continue
        host_obj = get_host_obj(element)
        # Part 4 (2026-12-16): moved into another wall -> re-host there, before the rotation rule (the new wall
        # decides the orientation). If refused, the filling goes back to where it was in its own wall.
        if allow_rehost and host_obj and (target := fill_rehost.find_target_wall(obj, host_obj)):
            reason = fill_rehost.rehost_moved(obj, host_obj, target)
            if reason is None:
                stats["re-hosted"] += 1
                rehosted.append(obj)
                fill_rehost.messages.append(f"{obj.name} moved into {target.name}")
                continue
            fill_rehost.messages.append(reason)
            if restore_last_position(obj, host_obj):
                stats["kept in host"] += 1
                bpy.context.view_layer.update()
                if not tool.Ifc.is_moved(obj):
                    continue
        curved = host_obj is not None and curved_wall.is_curved(tool.Ifc.get_entity(host_obj))
        if curved:
            result = curved_wall.follow_curve(obj, host_obj, _reference_matrix(obj, host_obj))
        else:
            result = limit_rotation(obj, host_obj)
        if result == "left":
            if restore_last_position(obj, host_obj):
                stats["kept in host"] += 1
                bpy.context.view_layer.update()
                if not tool.Ifc.is_moved(obj):
                    continue
        elif result == "flipped":
            stats["flipped"] += 1
        elif result == "snapped":
            stats["rotation restored"] += 1
            print(f"Moved fillings: {obj.name}: only a 180 deg turn is allowed in a host; rotation restored")
        if host_obj and not curved:
            bpy.context.view_layer.update()
            if is_outside_host(obj, host_obj):
                # Martin 2026-12-14 (Revit rule): a filling cannot leave its host; put it back where it was.
                if restore_last_position(obj, host_obj):
                    stats["kept in host"] += 1
                    print(f"Moved fillings: {obj.name} cannot leave {host_obj.name}; moved back")
                    if not tool.Ifc.is_moved(obj):
                        continue
        regen.append(obj)
    if regen:
        with bpy.context.temp_override(selected_objects=regen, active_object=regen[0], object=regen[0]):
            bpy.ops.bim.recalculate_fill()
        stats["regenerated"] = len(regen)
        from bonsai.bim.module.model import fill_inset  # imports this module

        bpy.context.view_layer.update()
        for obj in regen:
            fill_inset.write_inset_pset(obj)
    if regen or rehosted:
        _refresh_header(regen + rehosted)
        # fork 2026-12-16: window trim is part of the window type; a window that no longer fits is only flagged
        from bonsai.bim.module.window_trim import logic as window_trim

        if note := window_trim.mismatch_note([tool.Ifc.get_entity(o) for o in regen + rehosted]):
            fill_rehost.messages.append(note)
    return stats


class UpdateMovedFillings(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.update_moved_fillings"
    bl_label = "Update Moved Fillings"
    bl_description = "Regenerate the openings of moved windows/doors; limit their rotation and keep them in their host"
    bl_options = {"REGISTER", "UNDO"}

    names: bpy.props.StringProperty(options={"SKIP_SAVE"})

    def _execute(self, context):
        objs = moved_fillings(bpy.data.objects.get(n) for n in self.names.split("\n") if n)
        if not objs:
            return {"CANCELLED"}
        stats = update_fillings(objs)
        parts = [f"{v} {k}" for k, v in stats.items() if v]
        if parts:
            self.report({"INFO"}, "Moved fillings: " + ", ".join(parts))
        from bonsai.bim.module.model import fill_rehost

        for message in fill_rehost.messages:
            self.report({"INFO"} if " moved into " in message else {"WARNING"}, message)
        return {"FINISHED"}


class ReplayTransform(bpy.types.Operator, tool.Ifc.Operator):
    """The Move/Rotate/Scale tool's move again, with the moved windows' openings regenerated, as one undo step.
    Run only by the timer, right after it undid the move (_replay holds the transforms to set)."""

    bl_idname = "bim.fork_replay_transform"
    bl_label = "Transform"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def _execute(self, context):
        for name, values in _replay.items():
            obj = bpy.data.objects.get(name)
            if obj is not None:
                obj.matrix_basis = Matrix([values[0:4], values[4:8], values[8:12], values[12:16]])
        context.view_layer.update()
        objs = moved_fillings(bpy.data.objects.get(n) for n in _replay)
        if objs:
            stats = update_fillings(objs)
            parts = [f"{v} {k}" for k, v in stats.items() if v]
            if parts:
                self.report({"INFO"}, "Moved fillings: " + ", ".join(parts))
            from bonsai.bim.module.model import fill_rehost

            for message in fill_rehost.messages:
                self.report({"INFO"} if " moved into " in message else {"WARNING"}, message)
        return {"FINISHED"}


class UpdateFillingsAfterTransform(bpy.types.Operator, tool.Ifc.Operator):
    """Last step of the move/rotate/scale macros: regenerate moved fillings before Blender writes the undo step.

    Always returns FINISHED: a macro whose last step is cancelled writes no undo step at all, which would leave
    the move itself without one. Starts no IFC transaction when there is nothing to do (the usual case)."""

    bl_idname = "bim.update_fillings_after_transform"
    bl_label = "Update Moved Fillings"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        self._fillings(context)
        from bonsai.bim.module.draw_dimension import references
        from bonsai.bim.module.drawing import section_line
        from bonsai.bim.module.frame import follow as frames_follow
        from bonsai.bim.module.rafters import follow as rafters_follow
        from bonsai.bim.module.railing import follow

        follow.after_move()  # railings follow the stairs and floors that were moved
        frames_follow.after_move()  # and frames their walls
        rafters_follow.after_move()  # and rafters their roof
        if told := section_line.after_move(context):  # a section goes where its line in the plan went
            self.report({"INFO"}, told)

        if told := references.after_move():  # dimensions hold and follow what they measure, in the same undo step
            self.report({told[0]}, told[1])
        return {"FINISHED"}

    def _fillings(self, context):
        global _running
        if _running or not tool.Ifc.get():
            return {"FINISHED"}
        names = set(_pending)
        candidates = []
        # Elements the depsgraph handler already found not to be fillings during this drag (same IFC state).
        not_filling = _not_filling if _ifc_state_key() == _not_filling_key else ()
        for obj in context.selected_objects:
            name = obj.name
            names.discard(name)
            if obj.library or (name, obj.as_pointer()) in not_filling:
                continue
            element = tool.Ifc.get_entity(obj)
            if element is None:
                # A non-IFC parent such as a Block copy's origin moves its elements with it.
                if obj.children:
                    candidates += [c for c in obj.children_recursive if not c.select_get() and _is_filling(c)]
            elif getattr(element, "FillsVoids", None):
                candidates.append(obj)
        candidates += [obj for n in names if (obj := bpy.data.objects.get(n)) and _is_filling(obj)]
        candidates = list(dict.fromkeys(candidates))
        if not candidates:
            return {"FINISHED"}
        _running = True  # our own depsgraph updates below must not queue the same fillings for the timer
        try:
            # Children of moved objects and constraint targets get their matrix_world only in the depsgraph pass.
            context.view_layer.update()
            self.objs = moved_fillings(candidates)
            if self.objs:
                from bonsai.bim.ifc import IfcStore

                try:
                    IfcStore.execute_ifc_operator(self, context)
                except Exception as e:  # never let a failed Regen cancel the macro (no undo step for the move)
                    print(f"Moved fillings: update failed: {e!r}")
                    self.report({"WARNING"}, f"Moved fillings: update failed ({e})")
        finally:
            _running = False
            _pending.difference_update(o.name for o in candidates)
        return {"FINISHED"}

    def _execute(self, context):
        stats = update_fillings(self.objs)
        parts = [f"{v} {k}" for k, v in stats.items() if v]
        if parts:
            self.report({"INFO"}, "Moved fillings: " + ", ".join(parts))
        from bonsai.bim.module.model import fill_rehost

        for message in fill_rehost.messages:
            self.report({"INFO"} if " moved into " in message else {"WARNING"}, message)
        return {"FINISHED"}


AFTER_TRANSFORM_STEP = "BIM_OT_update_fillings_after_transform"


class RotateMacro(bpy.types.Macro):
    bl_idname = "bim.fork_rotate_macro"
    bl_label = "Rotate"
    bl_description = "Rotate selected items; moved windows and doors get their openings updated in the same undo step"
    bl_options = {"REGISTER", "UNDO"}


class ResizeMacro(bpy.types.Macro):
    bl_idname = "bim.fork_resize_macro"
    bl_label = "Resize"
    bl_description = "Scale selected items; moved windows and doors get their openings updated in the same undo step"
    bl_options = {"REGISTER", "UNDO"}


class ClearLocationMacro(bpy.types.Macro):
    bl_idname = "bim.fork_clear_location_macro"
    bl_label = "Clear Location"
    bl_description = "Clear the location of selected items; windows and doors stay in their host, in the same undo step"
    bl_options = {"REGISTER", "UNDO"}


class ClearRotationMacro(bpy.types.Macro):
    bl_idname = "bim.fork_clear_rotation_macro"
    bl_label = "Clear Rotation"
    bl_description = "Clear the rotation of selected items; moved windows and doors are updated in the same undo step"
    bl_options = {"REGISTER", "UNDO"}


# (macro, Blender operator it wraps, key, alt) - Object Mode keys taken over like Bonsai's own G macro.
_MACROS = (
    (RotateMacro, "TRANSFORM_OT_rotate", "R", False),
    (ResizeMacro, "TRANSFORM_OT_resize", "S", False),
    (ClearLocationMacro, "OBJECT_OT_location_clear", "G", True),
    (ClearRotationMacro, "OBJECT_OT_rotation_clear", "R", True),
)
_keymaps: list = []


def _select_mouse(wm) -> str:
    prefs = getattr(wm.keyconfigs.active, "preferences", None)
    return "RIGHTMOUSE" if getattr(prefs, "select_mouse", "LEFT") == "RIGHT" else "LEFTMOUSE"


def _install_macros() -> None:
    for macro, wrapped, _key, _alt in _MACROS:
        macro.define(wrapped)
        macro.define(AFTER_TRANSFORM_STEP)
    wm = bpy.context.window_manager
    if wm.keyconfigs.addon:
        km = wm.keyconfigs.addon.keymaps.new(name="Object Mode", space_type="EMPTY")
        for macro, _wrapped, key, alt in _MACROS:
            _keymaps.append((km, km.keymap_items.new(macro.bl_idname, key, "PRESS", alt=alt)))
        # A drag never moves anything (Martin, 2026-12-25): that is what G is for. Blender moves the selection when the
        # tool in hand (Explore, Tweak) has no use for the drag, so it selects with a box instead, as with other tools.
        _keymaps.append((km, km.keymap_items.new("view3d.select_box", _select_mouse(wm), "CLICK_DRAG")))
        # The Move tool (its drag-anywhere item and gizmo arrows) and the Transform menu are left to the timer,
        # which replays their move as one undo step (_replay_move); their keys are not taken over.


def _uninstall_macros() -> None:
    for km, kmi in _keymaps:
        try:
            km.keymap_items.remove(kmi)
        except (ReferenceError, RuntimeError):
            pass
    _keymaps.clear()


def install() -> None:
    _install_macros()
    if on_depsgraph_update not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(on_depsgraph_update)
    if on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(on_load)
    for handlers in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if on_undo_redo not in handlers:
            handlers.append(on_undo_redo)


def uninstall() -> None:
    _uninstall_macros()
    reset()
    if on_depsgraph_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(on_depsgraph_update)
    if on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load)
    for handlers in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if on_undo_redo in handlers:
            handlers.remove(on_undo_redo)
