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

"""Locked dimensions (fork, Martin 2026-12-30): what is measured keeps its distance. One moves, the other follows.

Every lock is one linear equation in how far the elements move. What was moved by the user is given; what else has to
move is solved from the locks, as little as possible. So there is nothing to guess and no order that matters:
 - a lock that the others already decide is refused when it is set, so the locks can never contradict each other
 - a move the locks do not allow is found before anything else has moved, and what was moved goes back

How things move: a wall across itself and up, never along itself; its free ends along it; a door or window along its
wall and with it; all else freely. What is in another file, in a block or locked in Blender stands still.
The lock is kept beside the measures of the dimension, so it holds also when its drawing is not open."""

from __future__ import annotations

import json
import time

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.geolocation
import ifcopenshell.util.unit
import numpy as np
from mathutils import Matrix, Vector

import bonsai.tool as tool

from . import references, wall_length

NAME = "Locks"  # [[point, point, distance in m, direction, place of the first if it is on nothing, of the second]]
CLOSE = 0.0002  # m
SHOWN = 5.0  # s
_known: tuple = (None, {})
lit: tuple[float, frozenset, str] = (0.0, frozenset(), "")  # (until, locks that stop something, why)


class Refused(Exception):
    def __init__(self, why: str, those=()):
        super().__init__(why)
        self.those = frozenset(those)


def forget() -> None:
    global _known, lit
    _known, lit = (None, {}), (0.0, frozenset(), "")


def read_again() -> None:
    """After every change to a dimension: the file has the same state until the operator is done."""
    global _known
    _known = (None, {})


def show(why: str, those=()) -> None:
    """Lights up those locks for a while."""
    global lit
    lit = (time.time() + SHOWN, frozenset(those), why)
    bpy.app.timers.register(_redraw, first_interval=SHOWN + 0.1)
    _redraw()


def _redraw() -> None:
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


# ---- in the file


def of_file() -> dict[int, tuple[list, list]]:
    """{annotation: (what its points measure, its locks)}, in all drawings. Read only when the file has changed."""
    global _known
    if tool.Ifc.get() is None:
        return {}
    if _known[0] == (state := references._state()[:-1]):
        return _known[1]
    out = {}
    for element in tool.Ifc.get().by_type("IfcAnnotation"):
        if ifcopenshell.util.element.get_predefined_type(element) == "DIMENSION" and (
            pset := ifcopenshell.util.element.get_pset(element, references.PSET)
        ):
            try:
                measured, locks = json.loads(pset.get(references.NAME) or "[]"), json.loads(pset.get(NAME) or "[]")
            except ValueError:
                continue
            if locks and all(max(lock[:2]) < len(measured) for lock in locks):
                out[element.id()] = measured, locks
    _known = state, out
    return out


def write(annotation, locks: list) -> None:
    ifc_file = tool.Ifc.get()
    pset = ifc_file.by_id(ifcopenshell.util.element.get_pset(annotation, references.PSET)["id"])
    text = ifc_file.create_entity("IfcText", json.dumps(locks, separators=(",", ":")))
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={NAME: text})
    read_again()


def reordered(annotation, order: list[int]) -> None:
    """The points of the dimension have changed places: order[new] is the old number."""
    if found := of_file().get(annotation.id()):
        new = {old: i for i, old in enumerate(order)}
        write(annotation, [[new[lock[0]], new[lock[1]], *lock[2:]] for lock in found[1]])


def _changed_origin(matrix: np.ndarray, back: bool) -> np.ndarray:
    """Between the building in Blender and in the file: a project can be shown at another origin next time."""
    props = tool.Georeference.get_georeference_props()
    if not props.has_blender_offset:
        return matrix
    unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    way = ifcopenshell.util.geolocation.global2local if back else ifcopenshell.util.geolocation.local2global
    offset = [float(v) * unit for v in (props.blender_offset_x, props.blender_offset_y, props.blender_offset_z)]
    return np.array(way(matrix, *offset, float(props.blender_x_axis_abscissa), float(props.blender_x_axis_ordinate)))


def _place(point, back: bool) -> np.ndarray:
    matrix = np.eye(4)
    matrix[:3, 3] = point
    return _changed_origin(matrix, back)[:3, 3]


def _direction(way, back: bool) -> np.ndarray:
    return _place(way, back) - _place((0, 0, 0), back)


# ---- how things can move


class Thing:
    """An element and the ways it can move."""

    def __init__(self, element):
        from bonsai.bim.module.model import fill_rehost

        self.element, self.guid, self.obj = element, element.GlobalId, tool.Ifc.get_object(element)
        self.host, self.frame, self.kind = None, None, "FIXED"
        if self.obj is None or fill_rehost.is_block_element(self.obj):
            return
        if any(self.obj.lock_location) or tool.Geometry.is_locked(element):
            return
        if fills := getattr(element, "FillsVoids", None):
            self.host = fills[0].RelatingOpeningElement.VoidsElements[0].RelatingBuildingElement
            self.frame = fill_rehost.wall_frame(tool.Ifc.get_object(self.host))
            self.kind = "FILLING"
        elif element.is_a("IfcWall") and tool.Model.get_usage_type(element) == "LAYER2":
            self.frame = fill_rehost.wall_frame(self.obj)
            self.kind = "WALL" if self.frame else "FREE"
        else:
            self.kind = "FREE"
        if self.frame:
            axes = np.array(self.frame.matrix.to_3x3())
            self.along, self.across, self.up = axes[:, 0], axes[:, 1], axes[:, 2]


class Moves:
    """The unknowns: how far things move."""

    def __init__(self, given: dict[str, np.ndarray], ends: dict[tuple, float], back: bool = False):
        """given: {guid: step} and ends: {(guid, end): length}, what the user moved. back: only that can move."""
        self.given, self.ends, self.back = dict(given), ends, back
        self.things: dict[str, Thing | None] = {}
        self.columns: list[tuple] = []
        for guid in tuple(given):
            thing = self.thing(guid)
            if not back and thing and thing.kind == "FILLING" and thing.host.GlobalId not in given:
                self.given[thing.host.GlobalId] = np.zeros(3)  # a door does not pull its wall along

    def thing(self, guid: str) -> Thing | None:
        if guid not in self.things:
            element = references._element(guid)
            self.things[guid] = Thing(element) if element is not None else None
        return self.things[guid]

    def _column(self, key: tuple) -> int:
        if key not in self.columns:
            self.columns.append(key)
        return self.columns.index(key)

    def of(self, guid: str, end: str | None) -> tuple[np.ndarray, dict[int, np.ndarray]]:
        """How a point on this moves: (the part that is given, {unknown: its direction})."""
        thing, still = self.thing(guid), np.zeros(3)
        if self.back:
            return self._going_back(thing)
        if thing is None:
            return still, {}
        if thing.kind == "FILLING":
            if guid in self.given:
                return self.given[guid], {}
            step, ways = self.of(thing.host.GlobalId, None)
            return step, {**ways, self._column((guid, "ALONG")): thing.along} if thing.frame else ways
        if guid in self.given:
            step, ways = self.given[guid], {}
        elif thing.kind == "FIXED":
            return still, {}
        elif thing.kind == "WALL":
            step = still
            ways = {self._column((guid, "ACROSS")): thing.across, self._column((guid, "UP")): thing.up}
        else:
            return still, {self._column((guid, "XYZ"[i])): np.eye(3)[i] for i in range(3)}
        if end and thing.kind == "WALL":
            if (guid, end) in self.ends:
                step = step + thing.along * self.ends[guid, end]
            else:
                ways[self._column((guid, end))] = thing.along
        return step, ways

    def _going_back(self, thing: Thing | None):
        still = np.zeros(3)
        if thing is None or thing.kind == "FIXED":
            return still, {}
        if thing.guid in self.given:
            if thing.kind == "FILLING":
                return still, {self._column((thing.guid, "ALONG")): thing.along} if thing.frame else {}
            return still, {self._column((thing.guid, "XYZ"[i])): np.eye(3)[i] for i in range(3)}
        return self._going_back(self.thing(thing.host.GlobalId)) if thing.kind == "FILLING" else (still, {})

    def owners(self, guid: str) -> set[str]:
        thing = self.thing(guid)
        if thing is None:
            return set()
        if thing.kind == "FILLING":
            return {guid, thing.host.GlobalId}
        return {guid} if thing.kind != "FIXED" or guid in self.given else set()


class Lock:
    """One locked distance, now."""

    def __init__(self, key: tuple, measured: list, lock: list):
        self.key, self.distance = key, float(lock[2])
        self.way = _direction(lock[3], True)
        self.points = []
        for one, place in zip((measured[lock[0]], measured[lock[1]]), lock[4:6]):
            element = references._element(one[0]) if one else None
            obj = tool.Ifc.get_object(element) if element is not None else None
            if obj is not None:
                self.points.append((one, np.array(obj.matrix_world @ Vector(one[1:4])), element))
            elif one is None and place is not None:
                self.points.append((None, _place(place, True), None))
        self.lives = len(self.points) == 2  # not when what it measured to is deleted

    def now(self) -> float:
        return float((self.points[1][1] - self.points[0][1]) @ self.way)

    def fits(self) -> bool:
        return abs(self.now() - self.distance) < CLOSE

    def guids(self) -> list[str]:
        return [one[0] for one, _at, _element in self.points if one]

    def row(self, moves: Moves) -> tuple[dict[int, float], float]:
        """({unknown: factor}, how much further apart they have to come)."""
        factors: dict[int, float] = {}
        rest = self.distance - self.now()
        for sign, (one, _at, element) in zip((-1, 1), self.points):
            if one is None:
                continue
            end = wall_length.end_of(element, one, Vector(self.way))
            step, ways = moves.of(one[0], end)
            rest -= sign * float(step @ self.way)
            for column, way in ways.items():
                factors[column] = factors.get(column, 0.0) + sign * float(way @ self.way)
        return {c: v for c, v in factors.items() if abs(v) > 1e-6}, rest


def all_locks() -> list[Lock]:
    found = [
        Lock((annotation_id, *lock[:2]), measured, lock)
        for annotation_id, (measured, locks) in of_file().items()
        for lock in locks
    ]
    return [lock for lock in found if lock.lives]


def _concerned(locks: list[Lock], moves: Moves, guids) -> list[Lock]:
    """Those that something moving can reach, from lock to lock."""
    reached, left, out = set(guids), list(locks), []
    while more := [k for k in left if any(moves.owners(g) & reached for g in k.guids())]:
        for lock in more:
            left.remove(lock)
            out.append(lock)
            for guid in lock.guids():
                reached |= moves.owners(guid)
    return out


def followers(guids: set[str]) -> set[str]:
    """What would move along with these."""
    moves = Moves({}, {})
    out = {g for lock in _concerned(all_locks(), moves, guids) for g in lock.guids()} if of_file() else set()
    return {g for g in out - guids if (thing := moves.thing(g)) and thing.kind != "FIXED"}


def _table(rows: list[tuple], wide: int) -> tuple[np.ndarray, np.ndarray]:
    table = np.zeros((len(rows), wide))
    for i, (factors, _rest) in enumerate(rows):
        for column, factor in factors.items():
            table[i, column] = factor
    return table, np.array([rest for _factors, rest in rows])


def _solved(rows: list[tuple], wide: int) -> np.ndarray | None:
    table, rest = _table(rows, wide)
    if not wide:
        return np.zeros(0) if not len(rest) or np.abs(rest).max() < CLOSE else None
    found = np.linalg.lstsq(table, rest, rcond=1e-6)[0]
    return found if not len(rest) or np.abs(table @ found - rest).max() < CLOSE else None


def plan(given: dict, ends: dict | None = None, distances: dict | None = None, back: bool = False) -> dict:
    """{(guid, way): how far} of all that has to follow. distances: {lock: its new distance}. Raises Refused."""
    if not of_file():
        return {}
    moves, locks = Moves(given, ends or {}, back), all_locks()
    for lock in locks:
        lock.distance = (distances or {}).get(lock.key, lock.distance)
    locks = _concerned(locks, moves, {*given, *(guid for guid, _end in ends or {})})
    rows = [lock.row(moves) for lock in locks]
    if all(abs(rest) < CLOSE for _factors, rest in rows):
        return {}
    wide = len(moves.columns)
    if (found := _solved(rows, wide)) is None:
        those = [k.key for i, k in enumerate(locks) if _solved(rows[:i] + rows[i + 1 :], wide) is not None]
        raise Refused("A locked dimension does not allow it", those or [k.key for k in locks])
    out = {key: float(v) for key, v in zip(moves.columns, found) if abs(v) > 1e-6}
    if not back:
        _check(out, moves, locks)
    return out


def _check(out: dict, moves: Moves, locks: list[Lock]) -> None:
    """Raises Refused if a wall or a door cannot do its part."""
    walls = {}
    for guid, way in out:
        if way in ("ATSTART", "ATEND"):
            walls[guid] = moves.thing(guid).element
        elif way == "ALONG":
            walls[moves.thing(guid).host.GlobalId] = moves.thing(guid).host
    for guid, wall in walls.items():
        those = [k.key for k in locks if guid in {o for g in k.guids() for o in moves.owners(g)}]
        by = {end: out.get((guid, end), 0.0) + moves.ends.get((guid, end), 0.0) for end in ("ATSTART", "ATEND")}
        for end in by:
            if (guid, end) in out and wall_length._is_joined(wall, end):
                raise Refused(f"{wall.Name or 'A wall'} is locked at an end that is joined to another wall", those)
        thing = moves.thing(guid)
        frame = thing.frame if thing else None
        if frame is None:
            raise Refused("The locks move something that cannot move", those)
        low, high = frame.x0 + by["ATSTART"], frame.x1 + by["ATEND"]
        if high - low < wall_length.SHORTEST:
            raise Refused(f"{wall.Name or 'A wall'} would have no length left", those)
        for a, b, hole in wall_length._holes(wall, frame):
            step = out.get((hole, "ALONG"), 0.0)
            if a + step < low - 1e-4 or b + step > high + 1e-4:
                raise Refused("A door, a window or a hole would leave its wall", those)


def carry_out(moves: dict) -> int:
    """Moves what has to follow. Must run inside an IFC operator. Returns how many elements it moved."""
    from bonsai.bim.module.model import fill_autoregen

    if not moves:
        return 0
    things = {guid: Thing(references._element(guid)) for guid, _way in moves}
    steps, walls, doors = {}, [], []
    for (guid, way), by in moves.items():
        thing, step = things[guid], None
        if way in ("ACROSS", "UP"):
            step = (thing.across if way == "ACROSS" else thing.up) * by
        elif way in ("X", "Y", "Z"):
            step = np.eye(3)["XYZ".index(way)] * by
        if step is not None:
            steps[guid] = steps.get(guid, np.zeros(3)) + step
    for guid, step in steps.items():
        thing = things[guid]
        fillings = [
            tool.Ifc.get_object(fills.RelatedBuildingElement)
            for rel in getattr(thing.element, "HasOpenings", None) or ()
            for fills in rel.RelatedOpeningElement.HasFillings or ()
        ]
        for obj in dict.fromkeys(o for o in (thing.obj, *fillings) if o is not None):
            obj.matrix_world = Matrix.Translation(Vector(step)) @ obj.matrix_world
        bpy.context.view_layer.update()
        if thing.element.is_a("IfcWall"):
            walls.append(thing.obj)
        else:
            for obj in filter(None, (thing.obj, *fillings)):
                tool.Geometry.commit_placement_if_moved(obj)
    if walls:
        tool.Model.recalculate_walls(walls)  # with the walls they are joined to
        bpy.context.view_layer.update()
    lengths = [
        (by if way == "ATEND" else -by, guid, way, by)
        for (guid, way), by in moves.items()
        if way in ("ATSTART", "ATEND")
    ]

    def set_ends(longer: bool) -> None:
        for grows, guid, way, by in lengths:
            if (grows > 0) == longer:
                if reason := wall_length.set_end(things[guid].element, way, Vector(things[guid].along * by)):
                    print(f"Locked dimensions: {reason}")

    set_ends(True)  # room for the doors first
    for (guid, way), by in moves.items():
        if way == "ALONG":
            obj = things[guid].obj
            obj.matrix_world = Matrix.Translation(Vector(things[guid].along * by)) @ obj.matrix_world
            doors.append(obj)
    if doors:
        bpy.context.view_layer.update()
        fill_autoregen.update_fillings(doors, allow_rehost=False)
        bpy.context.view_layer.update()
    set_ends(False)
    bpy.context.view_layer.update()
    return len(things)


# ---- after a move with G, R or S


def _moved() -> dict[str, np.ndarray]:
    """What the user has just moved: it is where it should be."""
    out = {}
    for obj in bpy.context.selected_objects:
        for one in (obj, *obj.children_recursive):
            if (element := tool.Ifc.get_entity(one)) is not None and hasattr(element, "GlobalId"):
                if not element.is_a("IfcAnnotation"):
                    out[element.GlobalId] = np.zeros(3)
    return out


def broken_by(moved: dict) -> bool:
    if not moved or not of_file():
        return False
    moves, locks = Moves({}, {}), all_locks()
    near = set(moved) | {g for k in locks for g in k.guids() if moves.owners(g) & set(moved)}
    return any(not k.fits() for k in locks if set(k.guids()) & near)


def _join_again(moved: dict) -> None:
    """The walls that are joined to the one the user moved reach it again, as they reach those that followed."""
    walls = [references._element(guid) for guid in moved]
    if walls := [tool.Ifc.get_object(w) for w in walls if w is not None and w.is_a("IfcWall")]:
        tool.Model.recalculate_walls([w for w in walls if w is not None])
        bpy.context.view_layer.update()


def hold(moved: dict) -> tuple[str, str]:
    """Must run inside an IFC operator. Returns what to tell the user."""
    try:
        if count := carry_out(plan(moved)):
            _join_again(moved)
        return ("INFO", f"Locked dimensions: {count} followed") if count else ("INFO", "")
    except Refused as no:
        show(str(no), no.those)
        try:
            carry_out(plan(moved, back=True))
        except Refused:
            return "WARNING", f"{no}, and it does not fit any more: undo, or open a lock"
        return "WARNING", f"{no}: it went back"


class HoldLocks(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_hold_locks"
    bl_label = "Hold the Locked Dimensions"
    bl_options = {"INTERNAL"}

    told = ("INFO", "")

    def _execute(self, context):
        HoldLocks.told = hold(_moved())


def after_move() -> tuple[str, str] | None:
    """The last step but one of every move, in the same undo step. Returns what to tell the user."""
    if not tool.Ifc.get() or not broken_by(_moved()):
        return None
    HoldLocks.told = ("INFO", "")
    bpy.ops.bim.fork_hold_locks()
    return HoldLocks.told if HoldLocks.told[1] else None


# ---- the padlock


def _on_the_wall_there(one: list, way: np.ndarray) -> list:
    """The end of a wall that is joined to another is where that other wall is: that one is what it measures."""
    element = references._element(one[0])
    if element is None or not (end := wall_length.end_of(element, one, Vector(way))):
        return one
    for rel in (*(element.ConnectedTo or ()), *(element.ConnectedFrom or ())):
        if rel.is_a("IfcRelConnectsPathElements"):
            mine = rel.RelatingConnectionType if rel.RelatingElement == element else rel.RelatedConnectionType
            other = rel.RelatedElement if rel.RelatingElement == element else rel.RelatingElement
            if mine == end and tool.Ifc.get_object(other) is not None:
                return references.note(other, tool.Ifc.get_object(element).matrix_world @ Vector(one[1:4]))
    return one


def is_locked(annotation_id: int, part: int) -> bool:
    return any(lock[:2] == [part, part + 1] for lock in of_file().get(annotation_id, ((), ()))[1])


def close(annotation_id: int, part: int) -> None:
    """Locks this part of the dimension. Must run inside an IFC operator. Raises Refused."""
    measured, now = references.of_drawing().get(annotation_id), references.line(annotation_id)
    if measured is None or now is None or len(now[1]) != len(measured):
        raise Refused("This dimension does not know what it measures. Draw it again")
    ends = now[1][part : part + 2]
    way = (ends[1] - ends[0]) / np.linalg.norm(ends[1] - ends[0])
    # what is in another file can't be moved from here: a lock holds to the place where it is now
    pair = [None if references.is_linked(one) else one for one in measured[part : part + 2]]
    pair = [_on_the_wall_there(one, way) if one else None for one in pair]
    if pair[0] and pair[1] and pair[0][0] == pair[1][0]:
        raise Refused("That is the size of the thing itself, and nothing between two things")
    places = [None if one else [round(v, 5) for v in _place(at, False)] for one, at in zip(pair, ends)]
    way_ = [round(float(v), 9) for v in _direction(way, False)]
    lock = [part, part + 1, 0.0, way_, *places]
    measured = [*measured[:part], *pair, *measured[part + 2 :]]
    new = Lock((annotation_id, part, part + 1), measured, lock)
    if not new.lives:
        raise Refused("What it measured to is gone")
    new.distance = lock[2] = round(new.now(), 6)
    moves, others = Moves({}, {}), all_locks()
    mine = new.row(moves)
    if not mine[0]:
        raise Refused("Neither of the two can move that way, so there is nothing to hold")
    rows = [k.row(moves) for k in others]
    table, _rest = _table([*rows, mine], len(moves.columns))
    if len(others):
        share = np.linalg.lstsq(table[:-1].T, table[-1], rcond=1e-6)[0]
        if np.abs(table[:-1].T @ share - table[-1]).max() < 1e-5:
            raise Refused("Already fixed by these", [k.key for k, s in zip(others, share) if abs(s) > 1e-5])
    annotation = tool.Ifc.get().by_id(annotation_id)
    before = of_file().get(annotation_id, ((), []))[1]
    references.write(annotation, measured)
    write(annotation, [*before, lock])


def open_(annotation_id: int, part: int) -> None:
    locks = of_file()[annotation_id][1]
    write(tool.Ifc.get().by_id(annotation_id), [lock for lock in locks if lock[:2] != [part, part + 1]])


def set_distance(annotation_id: int, part: int, distance: float) -> None:
    locks = [[*k[:2], distance, *k[3:]] if k[:2] == [part, part + 1] else k for k in of_file()[annotation_id][1]]
    write(tool.Ifc.get().by_id(annotation_id), locks)


class LockDimension(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_lock_dimension"
    bl_label = "Lock the Dimension"
    bl_description = "Keep this distance: when one of the two moves, the other follows. Click again to open the lock"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    annotation: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})
    part: bpy.props.IntProperty(options={"HIDDEN", "SKIP_SAVE"})

    def _execute(self, context):
        try:
            if is_locked(self.annotation, self.part):
                open_(self.annotation, self.part)
            else:
                close(self.annotation, self.part)
        except Refused as no:
            show(str(no), no.those)
            self.report({"WARNING"}, str(no))
            return {"CANCELLED"}
        references.forget()
        return {"FINISHED"}
