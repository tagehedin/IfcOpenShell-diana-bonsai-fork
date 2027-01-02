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
"""Railings that follow the stairs and floors they stand on (fork, 2026-12-31).

A railing remembers, for every part of its line, which side of a stair or which edge of a floor it lies on. When that is
changed or moved, the line is found again and the railing is built after it, at the end of the operator that made the
change, so that one undo takes both back. Nothing has to be chosen: the line is compared with the edges where it lies,
so railings that were drawn by hand or by an older version follow too. A railing that is moved by itself lets go."""

from __future__ import annotations

import json
import math
import zlib

import bpy
import ifcopenshell.util.element
import numpy as np
from bpy.app.handlers import persistent
from mathutils import Matrix, Vector

import bonsai.tool as tool
from bonsai.bim.module.railing import builder, edges, logic, stair_parts
from bonsai.bim.module.railing.edges import Side

HOSTS = ("IfcStairFlight", "IfcStair", "IfcRampFlight", "IfcRamp", "IfcSlab", "IfcRoof")
ON = 0.006  # m: a line this close to an edge lies on it
MEETS = 0.02  # m: ends this close are one point
FURTHEST = 3.0  # m: an edge that moved more in one go is another edge
STEP_ASIDE = 1.5  # m: the longest piece between a stair and a floor that have come apart

_seen: dict[str, int] = {}  # GlobalId of what is followed: how it looked last time
_adopted: dict[str, dict] = {}  # railings from before they could follow: found when the file was opened
_gated: dict = {}  # GlobalId of a railing with gates: where it was
_ours: tuple = (None, [])
_busy = False


class Apart(Exception):
    """The stair and the floor no longer meet. The text is shown as it is."""


# ---------------------------------------------------------------- the line, in pieces


def world_sides(matrix, line: dict) -> list[Side]:
    points = [tuple(matrix @ (Vector((*p, 0.0)[:3]) / 1000)) for p in line["path"]]
    if line["closed"]:
        points.append(points[0])
    steps = list(line["steps"] or []) + [None] * len(points)
    return [Side(a, b, s) for (a, b), s in zip(zip(points, points[1:]), steps)]


def _off(p, a, b) -> tuple[float, float]:
    """(to the left of the line a-b, along it) in plan."""
    way = np.array(b[:2], float) - a[:2]
    way /= max(float(np.linalg.norm(way)), 1e-9)
    rel = np.array(p[:2], float) - a[:2]
    return float(rel @ (-way[1], way[0])), float(rel @ way)


def _same_line(a: list, b: list, near: float = ON) -> bool:
    return len(a) == len(b) and all(math.dist(p, q) < near for p, q in zip(a, b))


def _climbs(sides: list[Side]) -> bool:
    return bool(sides[-1].b[2] > sides[0].a[2])


def _rise(sides: list[Side]) -> float:
    return abs(sides[-1].b[2] - sides[0].a[2])


def _part_of(sides: list[Side], whole: list[Side]) -> bool:
    """It climbs the same way between the same heights, and leaves or meets the whole side."""
    if _climbs(sides) != _climbs(whole):
        return False
    ends, others = sorted((sides[0].a[2], sides[-1].b[2])), sorted((whole[0].a[2], whole[-1].b[2]))
    if ends[0] < others[0] - 0.25 or ends[1] > others[1] + 0.25:
        return False
    return any(_near(p, _points(whole)) for p in (sides[0].a, sides[-1].b))


def _near(p, line: list) -> bool:
    for a, b in zip(line, line[1:]):
        a, way = np.array(a, float), np.array(b, float) - a
        t = float(np.clip((np.array(p) - a)[:2] @ way[:2] / max(float(way[:2] @ way[:2]), 1e-9), 0, 1))
        on = a + way * t
        if math.dist(on[:2], p[:2]) < 0.05 and abs(on[2] - p[2]) < 0.25:
            return True
    return False


def _points(sides: list[Side]) -> list:
    return [sides[0].a, *(s.b for s in sides)] if sides else []


def _back(sides: list[Side]) -> list[Side]:
    return [edges.turned(s) for s in sides[::-1]]


def _shifted(sides: list[Side], by: float) -> list[Side]:
    """Moved to the left, in metres."""
    if abs(by) < 1e-6 or not sides:
        return sides
    line = logic.Line({"path": [[c * 1000 for c in p] for p in _points(sides)], "closed": False})
    points = [tuple(c / 1000 for c in p) for p in line.beside(by * 1000)]
    return [Side(a, b, s.step) for a, b, s in zip(points, points[1:], sides)]


# ---------------------------------------------------------------- finding what it lies on


class Host:
    """The edges of one object, or of all flights and landings of a stair, read once."""

    def __init__(self, obj):
        self.obj = obj
        self.edges = stair_parts.edges_of(obj, bpy.context.evaluated_depsgraph_get())
        self._stairs = self._sides = self._flights = None

    def stairs(self) -> list[list[Side]]:
        """Every side of every stair in it, all the way."""
        if self._stairs is None:
            self._stairs, done = [], set()
            for i in range(len(self.edges.a)):
                if i in done or self.edges._sides_of_step(i):
                    continue  # the front of a step leads across the stair
                found = self.edges.stair(i)
                if not found and (one := self.edges.side(i)).step:
                    found = [one]
                if found:
                    done |= self._under(found)
                    self._stairs.append(found)
            whole: list = []  # from an edge between two steps one finds only a part of a side, or a way across a turn
            for found in sorted(
                self._stairs, key=lambda f: (-round(_rise(f), 2), -sum(math.dist(s.a, s.b) for s in f))
            ):
                if not any(_part_of(found, f) for f in whole):
                    whole.append(found)
            self._stairs = whole
        return self._stairs

    def flights(self) -> list[list[Side]]:
        """Every side of every flight by itself, from its first step to the landing."""
        if self._flights is None:
            found = {}
            for i in range(len(self.edges.a)):
                for side in self.edges.flight(i):
                    found.setdefault(side.key, [side])
            self._flights = list(found.values())
        return self._flights

    def all_climbs(self) -> list[tuple[str, list[Side]]]:
        return [("STAIR", s) for s in self.stairs()] + [("FLIGHT", s) for s in self.flights()]

    def _under(self, sides) -> set:
        """The edges that lie along these sides."""
        out = set()
        middle = (self.edges.a + self.edges.b) / 2
        for s in sides:
            a, b = np.array(s.a), np.array(s.b)
            way = b - a
            long = float(np.linalg.norm(way[:2]))
            if long < 1e-6:
                continue
            flat = way[:2] / long
            rel = middle[:, :2] - a[:2]
            along = rel @ flat
            high = np.abs(middle[:, 2] - a[2] - way[2] * np.clip(along / long, 0, 1))
            hit = (np.abs(rel @ (-flat[1], flat[0])) < ON) & (along > 0) & (along < long) & (high < 0.3)
            out |= set(np.flatnonzero(hit).tolist())
        return out

    def sides(self) -> list[Side]:
        """Every straight level or sloping side."""
        if self._sides is None:
            found = {}
            for i in range(len(self.edges.a)):
                side = self.edges._straight(i)
                found.setdefault(side.key, side)
            self._sides = list(found.values())
        return self._sides


def _read(read: dict, obj) -> Host:
    first = stair_parts.parts(obj)[0].name
    if first not in read:
        read[first] = Host(obj)
    return read[first]


def _hosts_near(sides: list[Side]) -> list:
    points = np.array(_points(sides))
    low, high = points.min(0) - 0.1, points.max(0) + 0.1
    out = []
    ifc_file = tool.Ifc.get()
    for ifc_class in HOSTS:
        for element in ifc_file.by_type(ifc_class, include_subtypes=False):
            obj = tool.Ifc.get_object(element)
            if not isinstance(obj, bpy.types.Object) or obj.type != "MESH" or not obj.data.polygons:
                continue
            box = np.array([obj.matrix_world @ Vector(c) for c in obj.bound_box])
            if (box.min(0) <= high).all() and (box.max(0) >= low).all():
                out.append((element, obj))
    return out


def _beside(own: list, theirs: list) -> float | None:
    """How far to the left of the other line this one lies, all the way, in metres."""
    if len(own) != len(theirs):
        return None
    off = _off(own[0], theirs[0], theirs[1])[0]
    if abs(off) > 0.4:
        return None
    line = logic.Line({"path": [[c * 1000 for c in p] for p in theirs], "closed": False})
    moved = [tuple(c / 1000 for c in p) for p in line.beside(off * 1000)]
    return off if _same_line(own, moved) else None


def _find_stair(sides: list[Side], at: int, hosts: list, read: dict) -> dict | None:
    """The stair whose side begins at this side of the line. It may stop short of the stair's own end."""
    for element, obj in hosts:
        host = _read(read, obj)
        for kind, stair in host.all_climbs():
            for back in (False, True):
                theirs = _back(stair) if back else stair
                own = sides[at : at + len(theirs)]
                if len(own) < len(theirs) or (off := _beside(_points(own), _points(theirs))) is None:
                    continue
                return {
                    "n": len(theirs),
                    "on": element.GlobalId,
                    "kind": kind,
                    "back": back,
                    "up": _climbs(stair),
                    "beside": round(float(off), 5),
                    "was": _local(obj, _points(stair)),
                }
    return None


def _find_edge(side: Side, hosts: list, read: dict) -> dict | None:
    """The edge of a floor that this side of the line lies on."""
    if side.step:
        return None
    for element, obj in hosts:
        host = _read(read, obj)
        for edge in host.sides():
            for back in (False, True):
                a, b = (edge.b, edge.a) if back else (edge.a, edge.b)
                (off_a, s0), (off_b, s1), long = _off(side.a, a, b), _off(side.b, a, b), math.dist(a[:2], b[:2])
                if max(abs(off_a), abs(off_b)) > ON or s1 <= s0 or s0 < -MEETS or s1 > long + MEETS:
                    continue
                rise = (b[2] - a[2]) / max(long, 1e-9)
                if abs(a[2] + rise * s0 - side.a[2]) > ON or abs(a[2] + rise * s1 - side.b[2]) > ON:
                    continue
                return {
                    "n": 1,
                    "on": element.GlobalId,
                    "kind": "EDGE",
                    "back": back,
                    "from": round(float(s0), 5),  # how far from the edge's own ends the railing begins and ends
                    "to": round(float(long - s1), 5),
                    "was": _local(obj, [edge.a, edge.b]),
                }
    return None


def _local(obj, points) -> list:
    back = obj.matrix_world.inverted()
    return [[round(c, 5) for c in back @ Vector(p)] for p in points]


def look(railing, line: dict) -> dict:
    """What every part of its line lies on now: {"place", "parts"}."""
    obj = tool.Ifc.get_object(railing)
    sides = world_sides(obj.matrix_world, line)
    hosts, read, parts, at = _hosts_near(sides), {}, [], 0
    while at < len(sides):
        part = _find_stair(sides, at, hosts, read) or _find_edge(sides[at], hosts, read) or {"n": 1, "on": ""}
        parts.append(part)
        at += part["n"]
    return {"place": builder._numbers(obj.matrix_world), "parts": parts}


# ---------------------------------------------------------------- finding it again


def _stair_again(part: dict, obj, host: Host) -> tuple[list[Side], list] | None:
    """The same side of the stair: what tells them apart is whether it climbs with the floor to the left."""
    was = np.mean([obj.matrix_world @ Vector(p) for p in part["was"]], axis=0)
    fits = [s for kind, s in host.all_climbs() if kind == part["kind"] and _climbs(s) == part["up"]]
    if not fits:
        return None
    if part["kind"] == "STAIR":
        most = max(math.dist(_points(s)[0], _points(s)[-1]) for s in fits)
        fits = [s for s in fits if math.dist(_points(s)[0], _points(s)[-1]) > most * 0.5]
    best = min(fits, key=lambda s: math.dist(np.mean(_points(s), axis=0), was))
    return _shifted(_back(best) if part["back"] else best, part["beside"]), _points(best)


def _edge_again(part: dict, obj, host: Host) -> tuple[list[Side], list] | None:
    a, b = (tuple(obj.matrix_world @ Vector(p)) for p in part["was"])
    way, long = np.array(b) - a, math.dist(a[:2], b[:2])
    best, least = None, FURTHEST
    for edge in host.sides():
        own = np.array(edge.b) - edge.a
        if float(own[:2] @ way[:2]) < 0.985 * float(np.linalg.norm(own[:2]) * np.linalg.norm(way[:2])):
            continue
        (off, s0), (_o, s1) = _off(edge.a, a, b), _off(edge.b, a, b)
        apart = max(0.0, s0 - long, -s1)
        far = abs(off) + apart + abs(edge.a[2] - a[2]) + 0.02 * (abs(s0) + abs(s1 - long))
        if far < least:
            best, least = edge, far
    if best is None:
        return None
    p, q = (best.b, best.a) if part["back"] else (best.a, best.b)
    whole = math.dist(p[:2], q[:2])
    if whole - part["from"] - part["to"] < 0.05:
        return [Side(p, q)], [best.a, best.b]
    cut = [tuple(x + (y - x) * t for x, y in zip(p, q)) for t in (part["from"] / whole, 1 - part["to"] / whole)]
    return [Side(*cut)], [best.a, best.b]


def _meet(a: Side, b: Side) -> tuple | None:
    """Where two level sides cross when they are made longer. None: they are parallel."""
    u, v = np.array(a.b[:2]) - a.a[:2], np.array(b.b[:2]) - b.a[:2]
    cross = float(u[0] * v[1] - u[1] * v[0])
    if abs(cross) < 0.05 * float(np.linalg.norm(u) * np.linalg.norm(v)):
        return None
    w = np.array(b.a[:2]) - a.a[:2]
    t = float(w[0] * v[1] - w[1] * v[0]) / cross
    return tuple(np.array(a.a) + (np.array(a.b) - a.a) * t)


def _foot(p, side: Side) -> tuple:
    """The nearest place on the side's line."""
    _aside, along = _off(p, side.a, side.b)
    t = along / max(math.dist(side.a[:2], side.b[:2]), 1e-9)
    return tuple(x + (y - x) * t for x, y in zip(side.a, side.b))


def join(before: Side, after: Side) -> tuple[Side, list[Side], Side]:
    """(before, what comes between, after) so that they meet. The ends of a stair stay where they are."""
    if math.dist(before.b, after.a) < MEETS * 0.1:
        return before, [], Side(before.b, after.b, after.step) if not after.step else after
    if not before.step and not after.step:
        corner = _meet(before, after)
        if corner is not None and abs(before.b[2] - after.a[2]) < MEETS:
            if math.dist(corner[:2], before.b[:2]) > FURTHEST and math.dist(corner[:2], after.a[:2]) > FURTHEST:
                raise Apart("Two edges it follows no longer meet.")
            return Side(before.a, corner), [], Side(corner, after.b)
        p, q = before.b, after.a
    elif before.step and after.step:
        p, q = before.b, after.a
    elif before.step:
        p, q = before.b, _foot(before.b, after)
        after = Side(q, after.b)
    else:
        p, q = _foot(after.a, before), after.a
        before = Side(before.a, p)
    far, high = math.dist(p[:2], q[:2]), abs(p[2] - q[2])
    if far < MEETS and high < MEETS:  # as good as together
        if not after.step:
            return before, [], Side(p, after.b)
        return (before if before.step else Side(before.a, q)), [], after
    if high > MEETS and (far < 0.05 or high > far):
        raise Apart(f"The stair and the floor it follows are {high * 1000:.0f} mm apart in height.")
    beside = before if before.step else after
    ahead = (np.array(q) - p)[:2] @ (np.array(beside.b) - beside.a)[:2]
    if (before.step or after.step) and ahead < -0.7 * far * math.dist(beside.a[:2], beside.b[:2]):
        raise Apart(f"The floor it follows reaches {far * 1000:.0f} mm in over the stair.")
    if far > STEP_ASIDE:
        raise Apart(f"The stair and the floor it follows are {far * 1000:.0f} mm apart.")
    return before, [Side(p, q)], after


def joined(groups: list[list[Side]], closed: bool) -> list[tuple[list[Side], list[Side]]]:
    """[(the group, what comes between it and the next)], with their ends together."""
    groups = [list(g) for g in groups]
    out = [(g, []) for g in groups]
    for k in range(len(groups) if closed else len(groups) - 1):
        a, b = groups[k], groups[(k + 1) % len(groups)]
        a[-1], between, b[0] = join(a[-1], b[0])
        out[k][1].extend(between)
    for g in groups:
        if any(not s.step and math.dist(s.a[:2], s.b[:2]) < 0.001 for s in g):
            raise Apart("One of its sides would have no length.")
    return out


def _editing(obj) -> bool:
    """Its shape is being tried out: wait until that is done."""
    if obj.mode != "OBJECT":
        return True
    for get in ("get_stair_props", "get_roof_props"):
        try:
            if getattr(getattr(tool.Model, get)(obj), "is_editing", False):
                return True
        except AttributeError:
            pass
    return False


def new_line(sides: list[Side], line: dict, follows: dict, read: dict) -> tuple[list[Side], list, bool]:
    """(the line where its hosts are now, its parts, was any host found)."""
    groups, parts, at = [], [], 0
    for part in follows["parts"]:
        own, found = sides[at : at + part["n"]], None
        at += part["n"]
        if part.get("between"):  # it only filled a gap: made again when it is still needed
            continue
        obj = _object_of(part["on"])
        if obj is not None:
            found = (_edge_again if part["kind"] == "EDGE" else _stair_again)(part, obj, _read(read, obj))
        if found:
            part = dict(part, was=_local(obj, found[1]), found=True)
        groups.append(found[0] if found else own)
        parts.append(part)
    out, said = [], []
    for part, (group, between) in zip(parts, joined(groups, line["closed"])):
        out += [*group, *between]
        said.append({**{k: v for k, v in part.items() if k != "found"}, "n": len(group)})
        said += [{"n": 1, "on": "", "between": True} for _ in between]
    return out, said, any(p.get("found") for p in parts)


# ---------------------------------------------------------------- in the file


def _object_of(guid: str):
    if not guid:
        return None
    try:
        element = tool.Ifc.get().by_guid(guid)
    except RuntimeError:
        return None
    obj = tool.Ifc.get_object(element)
    return obj if isinstance(obj, bpy.types.Object) and obj.type == "MESH" and obj.data.polygons else None


def _railings() -> list:
    """The railings made here. Files from other programs can hold thousands that are not."""
    global _ours
    ifc_file = tool.Ifc.get()
    every = ifc_file.by_type("IfcRailing")
    key = (id(ifc_file), tuple(r.id() for r in every))
    if _ours[0] != key:
        _ours = key, [r.id() for r in every if ifcopenshell.util.element.get_pset(r, builder.LINE_PSET)]
    return [ifc_file.by_id(i) for i in _ours[1]]


def follows_of(railing, line: dict) -> dict | None:
    return line["follows"] or _adopted.get(railing.GlobalId)


def _look_of(obj) -> int:
    """A number for how it looks and where it is, with the other flights and landings of the same stair."""
    look = 0
    for part in stair_parts.parts(obj):
        mesh = part.data
        points = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", points)
        place = np.array(part.matrix_world, dtype=np.float64).round(5) + 0.0
        look = zlib.crc32(place.tobytes(), zlib.crc32((points.round(5) + 0.0).tobytes(), look + len(mesh.polygons)))
    return look


def write(railing, line: dict) -> None:
    ifc_file = tool.Ifc.get()
    text = ifc_file.createIfcText(json.dumps(line))
    builder.shared._set_pset(ifc_file, railing, builder.LINE_PSET, {"Data": text})


def note(railing) -> None:
    """A railing was made or drawn again: remember what it stands on. Never in the way of the railing itself."""
    line = builder.line_of(railing)
    if not line or not line["follow"]:
        return
    try:
        line["follows"] = look(railing, line)
    except Exception as error:
        print(f"[Railing] what it stands on was not found: {error!r}")
        return
    _adopted.pop(railing.GlobalId, None)
    for part in line["follows"]["parts"]:
        if obj := _object_of(part["on"]):
            _seen[part["on"]] = _look_of(obj)
    write(railing, line)


def turn(railing, on: bool) -> None:
    """Begin or stop to follow."""
    write(railing, dict(builder.line_of(railing), follow=on, follows=None))
    _adopted.pop(railing.GlobalId, None)
    note(railing)


def words(railing) -> str:
    """What it follows, for the window."""
    line = builder.line_of(railing)
    follows = follows_of(railing, line) if line["follow"] else None
    if not follows:
        return "It stays where it is"
    kinds = [p["kind"] for p in follows["parts"] if _object_of(p["on"])]
    stairs, floors = len(kinds) - kinds.count("EDGE"), kinds.count("EDGE")
    said = [f"{n} {what}{'s' if n > 1 else ''}" for n, what in ((stairs, "stair side"), (floors, "floor edge")) if n]
    return "Follows " + " and ".join(said) if said else "It does not lie on a stair or a floor edge"


def adopt() -> None:
    """Find what the railings from before stand on. Kept in memory: the file is not changed by opening it."""
    if tool.Ifc.get() is None:
        return
    for railing in _railings():
        if railing.GlobalId in _adopted or tool.Ifc.get_object(railing) is None:
            continue
        line = builder.line_of(railing)
        if line and line["follow"] and not line["follows"] and builder.type_of(railing):
            try:
                _adopted[railing.GlobalId] = look(railing, line)
            except Exception as error:
                print(f"[Railing] what it stands on was not found: {error!r}")


def changed() -> list:
    """[(railing, its line, what it follows)] of those that may have to be built again. Quick when nothing happened."""
    if tool.Ifc.get() is None or not (railings := _railings()):
        return []
    out, looks = [], {}
    for railing in railings:
        obj, line = tool.Ifc.get_object(railing), builder.line_of(railing)
        if obj is None or not line or not line["follow"] or not (follows := follows_of(railing, line)):
            continue
        moved = not builder._is_near(builder._numbers(obj.matrix_world), follows["place"])
        for guid in {p["on"] for p in follows["parts"] if p["on"]}:
            if guid not in looks:
                host = _object_of(guid)
                looks[guid] = None if host is None or _editing(host) else _look_of(host)
            moved |= looks[guid] is not None and looks[guid] != _seen.get(guid)
        if moved and builder.type_of(railing):
            out.append((railing, line, follows))
    _seen.update({k: v for k, v in looks.items() if v is not None})
    return out


def gates_changed() -> bool:
    """Whether a gate or a railing with a gate was moved, deleted or copied."""
    if tool.Ifc.get() is None:
        return False
    gates, inside, out = builder._gates(), set(), False
    for railing in _railings():
        line = builder.line_of(railing)
        if not line or not line["gates"]:
            continue
        obj = tool.Ifc.get_object(railing)
        inside |= {g["gate"] for g in line["gates"]}
        place = None if obj is None else builder._numbers(obj.matrix_world)
        out |= place is not None and _gated.get(railing.GlobalId, place) != place
        out |= obj is not None and len(builder._own_gates(railing, line)) != len(line["gates"])
        if place is not None:
            _gated[railing.GlobalId] = place
    for gate in gates:
        if (obj := tool.Ifc.get_object(gate)) is not None:
            data = builder.gate_of(gate)
            out |= not builder._is_near(builder._numbers(obj.matrix_world), data["place"])
    return bool(out)


def _same_path(a: list[Side], b: list[Side], near: float = 0.0006) -> bool:
    def steps(s):
        return [round(c, 1) for c in s.step[:3]] if s.step else None

    return _same_line(_points(a), _points(b), near) and all(steps(p) == steps(q) for p, q in zip(a, b))


def follow() -> list[str]:
    """Build the railings again whose stair or floor was changed. Must run inside an IFC operator. Returns what to
    tell the user."""
    told, read = [], {}
    bpy.context.view_layer.update()
    if gates_changed():
        told += builder.settle_gates(_railings())
    for railing, line, follows in changed():
        obj = tool.Ifc.get_object(railing)
        place = Matrix([follows["place"][i : i + 4] for i in (0, 4, 8, 12)])
        there, here = world_sides(place, line), world_sides(obj.matrix_world, line)
        alone = not builder._is_near(builder._numbers(obj.matrix_world), follows["place"])
        try:
            new, parts, found = new_line(there, line, follows, read)
            if _same_path(new, here):  # nothing to do, or all were moved together
                if alone:
                    note(railing)
                continue
            if alone and (not found or _same_path(new, there)):  # only the railing was moved, or it is a copy
                note(railing)
                continue
            if _same_path(new, there):
                continue
            _redraw(railing, line, parts, new)
        except Apart as error:
            told.append(f"{railing.Name}: {error} The railing was left as it was")
        except logic.RailingError as error:
            told.append(f"{railing.Name} could not follow: {error}")
    return told


def _redraw(railing, line: dict, parts: list, sides: list[Side]) -> None:
    points = _points(sides)
    matrix, path = builder.frame_of(points[:-1] if line["closed"] else points)
    line = dict(
        line,
        path=path,
        steps=[[float(c) for c in s.step] if s.step else None for s in sides],
        follows={"place": builder._numbers(matrix), "parts": parts},
    )
    line["gates"] = builder.gates_on(railing, line, matrix)
    geometry = logic.Railing(builder.design_of(builder.type_of(railing)), dict(line, bare=_bare(railing)))
    obj, before = tool.Ifc.get_object(railing), builder._attached(railing)
    obj.matrix_world = matrix
    bpy.context.view_layer.update()
    builder.bonsai.core.geometry.edit_object_placement(tool.Ifc, tool.Geometry, tool.Surveyor, obj=obj)
    builder.rebuild(railing, line, geometry=geometry, attached=before)
    _adopted.pop(railing.GlobalId, None)


def _bare(railing) -> list:
    return sorted(data["key"] for _extension, data in builder._attached(railing))


# ---------------------------------------------------------------- when


class RailingsFollow(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_railings_follow"
    bl_label = "Railings Follow"
    bl_description = "Build the railings again whose stair or floor was moved"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    def _execute(self, context):
        return {"FINISHED"}  # what is to be done is done at the end of every operator, so of this one too


def before_end(operator) -> None:
    """The last thing in every operator that changes the IFC file, still in its undo step."""
    global _busy
    if _busy:
        return
    _busy = True
    try:
        for text in follow():
            operator.report({"WARNING"}, text)
        if operator.bl_idname.startswith(("BIM_OT_load_", "bim.load_")):
            adopt()
    except Exception as error:  # what the user did must never fail because of a railing
        print(f"[Railing] could not follow: {error!r}")
    finally:
        _busy = False


def after_move() -> None:
    """The last step of every move by key: in the same undo step."""
    try:
        if not _busy and changed_place():
            bpy.ops.bim.fork_railings_follow()
    except Exception as error:
        print(f"[Railing] could not follow: {error!r}")


def changed_place() -> bool:
    """As changed(), without taking note of it."""
    if tool.Ifc.get() is None or not _railings():
        return False
    bpy.context.view_layer.update()
    before, gated = dict(_seen), dict(_gated)
    found = gates_changed() or bool(changed())
    _gated.clear()
    _gated.update(gated)
    _seen.clear()
    _seen.update(before)
    return found


def _once() -> None:
    try:
        adopt()
    except Exception as error:
        print(f"[Railing] {error!r}")


@persistent
def _opened(*_args) -> None:
    _seen.clear()
    _gated.clear()
    _adopted.clear()
    bpy.app.timers.register(_once, first_interval=1.0)


@persistent
def _undone(*_args) -> None:
    _seen.clear()  # what is as before is found to be so, and nothing is built
    _gated.clear()


def install() -> None:
    from bonsai.bim.ifc import IfcStore

    IfcStore.before_end = before_end
    for handlers, function in _handlers():
        if function not in handlers:
            handlers.append(function)


def uninstall() -> None:
    from bonsai.bim.ifc import IfcStore

    IfcStore.before_end = None
    for handlers, function in _handlers():
        if function in handlers:
            handlers.remove(function)


def _handlers():
    h = bpy.app.handlers
    return ((h.load_post, _opened), (h.undo_post, _undone), (h.redo_post, _undone))
