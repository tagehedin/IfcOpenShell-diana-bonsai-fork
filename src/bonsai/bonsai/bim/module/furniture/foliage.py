"""Low poly trees and plants with wide leaves (fork, 2026-12-22).

Pure Python, millimetres, in the same frame as logic.py: X along the back, Y from 0 at the back to -depth, Z up. A plant
is a list of (part, points, triangles, uvs). Every leaf is a bent, folded card of its own with uvs that fill a leaf
picture: U across the leaf, V from its stalk to its tip. Stalks lie on one spot in the middle of the picture, so they
stay solid when the picture is transparent round the leaf. The same size always gives the same plant, so the uvs need
not be in the IFC file: they are worked out again from the type's settings."""

from __future__ import annotations

import math
import random

SHAPE = 3  # raise when the shapes change: types drawn the old way are then not mixed with new ones
PERSON_SHAPE = 4  # people have their own, so that new people leave the trees of older projects as they are
TREE_SHAPE = 5  # leaves in their real size


def shape_of(kind: str) -> int:
    return {"PERSON": PERSON_SHAPE, "TREE": TREE_SHAPE, "SLIM_TREE": TREE_SHAPE, "FOREST_TREE": TREE_SHAPE}.get(
        kind, SHAPE
    )


MIDDLE = (0.5, 0.5)


class Mesh:
    def __init__(self):
        self.points, self.triangles, self.uvs = [], [], []

    def add(self, points, triangles, uvs=None):
        first = len(self.points)
        self.points += points
        self.uvs += uvs or [MIDDLE] * len(points)
        self.triangles += [tuple(first + i for i in t) for t in triangles]


def _direction(turn: float, pitch: float) -> tuple[float, float, float]:
    return math.cos(turn) * math.cos(pitch), math.sin(turn) * math.cos(pitch), math.sin(pitch)


def _along(point, direction, length):
    return tuple(p + d * length for p, d in zip(point, direction))


def leaf(mesh: Mesh, base, turn: float, pitch: float, length: float, width: float, droop: float, profile, fold=0.18):
    """turn: compass direction, pitch: how steeply it starts upwards, droop: how much it bends down on its way (radians).
    profile: ((part of the length, part of the full width), ...) between the stalk and the tip."""
    side = (-math.sin(turn), math.cos(turn), 0.0)
    rows, at, before = [], tuple(base), 0.0
    for t, wide in ((0.0, 0.0), *profile, (1.0, 0.0)):
        bend = pitch - droop * (before + t) / 2
        at = _along(at, _direction(turn, bend), length * (t - before))
        rows.append((t, wide, at, _direction(turn, bend + math.pi / 2)))
        before = t
    points, uvs, triangles = [rows[0][2]], [(0.5, 0.0)], []
    for t, wide, middle, up in rows[1:-1]:
        half = width / 2 * wide
        for sign in (-1, 0, 1):  # the edges stand up from the middle vein
            edge = _along(_along(middle, side, sign * half), up, abs(sign) * half * 2 * fold)
            points.append(edge)
            uvs.append((0.5 + sign * wide / 2, t))
    points.append(rows[-1][2])
    uvs.append((0.5, 1.0))
    triangles += [(0, 2, 1), (0, 3, 2)]
    for row in range(len(rows) - 3):
        a, b = 1 + row * 3, 4 + row * 3
        for i in (0, 1):
            triangles += [(a + i, a + i + 1, b + i + 1), (a + i, b + i + 1, b + i)]
    a, tip = 1 + (len(rows) - 3) * 3, len(points) - 1
    triangles += [(a, a + 1, tip), (a + 1, a + 2, tip)]
    mesh.add(points, triangles, uvs)


def tube(mesh: Mesh, path, sides: int):
    """path: ((point, radius), ...). Flat rings, closed at both ends."""
    points, triangles = [], []
    for (x, y, z), radius in path:
        points += [(x + radius * math.cos(2 * math.pi * i / sides), y + radius * math.sin(2 * math.pi * i / sides), z)
                   for i in range(sides)]  # fmt: skip
    for ring in range(len(path) - 1):
        for i in range(sides):
            a, b = ring * sides + i, ring * sides + (i + 1) % sides
            triangles += [(a, b, b + sides), (a, b + sides, a + sides)]
    last = (len(path) - 1) * sides
    triangles += [(0, i + 1, i) for i in range(1, sides - 1)]
    triangles += [(last, last + i, last + i + 1) for i in range(1, sides - 1)]
    mesh.add(points, triangles)


def _pot(mesh: Mesh, radius: float, height: float, sides: int = 14) -> None:
    """An open pot: outside, rim, inside down to the soil."""
    rings = ((0.8, 0.0), (1.0, 1.0), (0.88, 1.0), (0.86, 0.86))
    points = [(radius * f * math.cos(2 * math.pi * i / sides), radius * f * math.sin(2 * math.pi * i / sides), z * height)
              for f, z in rings for i in range(sides)]  # fmt: skip
    triangles = [(0, i + 1, i) for i in range(1, sides - 1)]
    for ring in range(len(rings) - 1):
        for i in range(sides):
            a, b = ring * sides + i, ring * sides + (i + 1) % sides
            triangles += [(a, b, b + sides), (a, b + sides, a + sides)]
    mesh.add(points, triangles)


def _fit(meshes: list[Mesh], width: float, depth: float, low: float, height: float) -> None:
    """Stretch what grows above `low` to the wanted size. The middle stays where it is."""
    points = [p for m in meshes for p in m.points]
    reach = [(max(1.0, -min(p[i] for p in points)), max(1.0, max(p[i] for p in points))) for i in (0, 1)]
    top = max(p[2] for p in points)
    for m in meshes:
        m.points = [
            (
                *(p[i] * half / reach[i][p[i] > 0] for i, half in ((0, width / 2), (1, depth / 2))),
                low + (p[2] - low) * (height - low) / (top - low) if p[2] > low else p[2],
            )
            for p in m.points
        ]


LEAF = 95.0  # millimetres from stalk to tip: as birch, hornbeam and small maples
SLIM_LEAF = 80.0  # as weeping fig
FOREST_LEAF = 130.0  # as maple, lime and red oak
MOST_LEAVES = 8000  # two triangles each


def _small_leaf(mesh: Mesh, base, turn: float, pitch: float, long: float, roll: float) -> None:
    """A leaf in its real size: two triangles, folded a little along the middle vein."""
    ahead, up = _direction(turn, pitch), _direction(turn, pitch + math.pi / 2)
    flat = (-math.sin(turn), math.cos(turn), 0.0)
    middle, points = _along(base, ahead, long * 0.42), [base]
    for sign in (-1, 1):
        side = tuple(f * math.cos(roll) + u * math.sin(roll) for f, u in zip(flat, up))
        lift = tuple(u * math.cos(roll) - f * math.sin(roll) for f, u in zip(flat, up))
        points.append(_along(_along(middle, side, sign * long * 0.33), lift, long * 0.09))
    points.append(_along(base, ahead, long))
    mesh.add(points, [(0, 2, 3), (0, 3, 1)], [(0.5, 0.0), (0.0, 0.42), (1.0, 0.42), (0.5, 1.0)])


def _between(path, t: float):
    """The point at a part (0-1) of a path of points, and the direction there."""
    k = min(len(path) - 2, int(t * (len(path) - 1)))
    f, (a, b) = t * (len(path) - 1) - k, path[k : k + 2]
    return tuple(p + (q - p) * f for p, q in zip(a, b)), tuple(q - p for p, q in zip(a, b))


def _hang(leaves: Mesh, twigs, long: float, count: float, dice: random.Random) -> None:
    """Leaves in their real size along the twigs (start, end), about count of them in all."""
    for start, end in twigs:
        way = math.atan2(end[1] - start[1], end[0] - start[0])
        number = int(count / len(twigs) + dice.random())
        for k in range(number):
            t = 0.12 + 0.9 * (k + dice.random()) / number
            loose = long * 0.9
            base = tuple(a + (b - a) * t + dice.uniform(-loose, loose) for a, b in zip(start, end))
            turn = way + (-1) ** k * dice.uniform(0.3, 1.5)
            _small_leaf(leaves, base, turn, dice.uniform(-0.95, 0.25), long * dice.uniform(0.7, 1.2), dice.uniform(-0.5, 0.5))  # fmt: skip


def _tree(w: float, h: float, dice: random.Random):
    """A small broad-leaved tree: a trunk, limbs, branches and twigs, and on the twigs leaves in their real size."""
    leaves, wood, r = Mesh(), Mesh(), w / 2
    golden, thick = math.pi * (3 - math.sqrt(5)), max(16.0, min(w, h) * 0.017)
    middle, tall = h * 0.63, h * 0.35  # the crown: its middle height and half its height

    def inside(point, most=1.0):
        """Pull a point in to the crown when it is outside."""
        far = math.sqrt((point[0] / r) ** 2 + (point[1] / r) ** 2 + ((point[2] - middle) / tall) ** 2)
        f = min(1.0, most / max(far, 1e-6))
        return point[0] * f, point[1] * f, middle + (point[2] - middle) * f

    sway = [(dice.uniform(-1, 1) * w * 0.018, dice.uniform(-1, 1) * w * 0.018) for _ in range(7)]
    trunk = [(x * min(1, i), y * min(1, i), h * 0.9 * i / 6) for i, (x, y) in enumerate(sway)]
    tube(wood, ((trunk[0], thick * 1.7), ((0.0, 0.0, h * 0.025), thick * 1.15),
                *((p, thick * (1 - 0.14 * i)) for i, p in enumerate(trunk) if i)), 7)  # fmt: skip

    twigs, limbs = [], 15
    for i in range(limbs):
        t = (i + 0.5) / limbs
        start, _ = _between(trunk, 0.3 + 0.62 * t)
        turn, steep = i * golden + dice.uniform(-0.3, 0.3), 0.35 + 0.75 * t + dice.uniform(-0.12, 0.12)
        limb, at = [start], start
        for k in range(4):  # it rises, and levels out towards its end
            way = _direction(turn + dice.uniform(-0.2, 0.2), steep * (1.15 - 0.25 * k))
            at = inside(_along(at, way, r * (0.3 - 0.09 * t)), 0.9)
            limb.append(at)
        first = thick * (0.5 - 0.22 * t)
        tube(wood, [(p, first * (1 - 0.21 * k)) for k, p in enumerate(limb)], 5)
        for j in range(6):
            at, (dx, dy, _) = _between(limb, min(0.999, 0.3 + 0.14 * j))
            way = math.atan2(dy, dx) + (-1) ** j * dice.uniform(0.6, 1.25) * (j < 5)
            end = inside(_along(at, _direction(way, dice.uniform(-0.45, 0.95)), r * dice.uniform(0.3, 0.52)), 0.95)
            branch = [at, tuple((a + b) / 2 + (c == 2) * r * 0.03 for c, (a, b) in enumerate(zip(at, end))), end]
            tube(wood, ((branch[0], first * 0.34), (branch[1], first * 0.24), (branch[2], first * 0.1)), 3)
            for k in range(5):
                at, (dx, dy, _) = _between(branch, min(0.999, 0.3 + 0.175 * k))
                way = math.atan2(dy, dx) + (-1) ** k * dice.uniform(0.5, 1.2) * (k < 4)
                end = _along(at, _direction(way, dice.uniform(-0.8, 0.8)), r * dice.uniform(0.15, 0.27))
                twigs.append((at, inside(end)))
    for start, end in twigs:
        tube(wood, ((start, thick * 0.055), (end, thick * 0.03)), 3)

    long = min(LEAF, w * 0.045)
    crown = math.pi * w * tall * 2 * 0.85  # about its surface
    _hang(leaves, twigs, long, min(MOST_LEAVES, crown * 0.42 / (long * long * 0.33)), dice)
    return leaves, wood


def _broad(w: float, h: float, low: float, dice: random.Random):
    """Stalks from the pot, each with one broad leaf (like a calathea)."""
    leaves, count = Mesh(), 15
    for i in range(count):
        out = (i + 0.5) / count  # the inner leaves stand up, the outer ones lie down
        turn = i * math.pi * (3 - math.sqrt(5)) + dice.uniform(-0.2, 0.2)
        long = w * 0.42 * dice.uniform(0.85, 1.1)
        up = low + (h - low) * (0.62 - 0.42 * out) * dice.uniform(0.9, 1.1)
        reach = w * (0.03 + 0.12 * out)
        top = (reach * math.cos(turn), reach * math.sin(turn), up)
        foot = (reach * 0.2 * math.cos(turn), reach * 0.2 * math.sin(turn), low * 0.86)
        thin = max(4.0, w * 0.008)
        tube(leaves, ((foot, thin * 1.3), (top, thin)), 3)
        leaf(
            leaves,
            top,
            turn,
            1.15 - 0.95 * out,
            long,
            long * 0.52,
            0.55 + 0.75 * out,
            ((0.25, 0.82), (0.58, 1.0), (0.84, 0.6)),
        )
    return leaves


def _long(w: float, h: float, low: float, dice: random.Random):
    """A rosette of long arching leaves (like a young banana or bird's nest fern)."""
    leaves, count = Mesh(), 13
    for i in range(count):
        out = (i + 0.5) / count
        turn = i * math.pi * (3 - math.sqrt(5)) + dice.uniform(-0.2, 0.2)
        long = ((h - low) * (1 - out) + w * 0.72 * out) * dice.uniform(0.85, 1.05)
        foot = (w * 0.015 * math.cos(turn), w * 0.015 * math.sin(turn), low * 0.86)
        leaf(leaves, foot, turn, 1.5 - 0.45 * out, long, min(long * 0.27, w * 0.24), 0.35 + 1.75 * out,
             ((0.16, 0.22), (0.38, 0.8), (0.62, 1.0), (0.84, 0.72)), 0.2)  # fmt: skip
    return leaves


def _slim(w: float, h: float, dice: random.Random):
    """A tall thin tree for a stairwell: small leaves in loose clusters on short twigs, nearly all the way down."""
    leaves, wood, r, thick = Mesh(), Mesh(), w / 2, max(14.0, h * 0.006)
    path = [(w * 0.03 * math.sin(i * 2.1), w * 0.03 * math.cos(i * 1.7), h * 0.9 * i / 6) for i in range(7)]
    tube(wood, [(p, thick * (1 - 0.11 * i)) for i, p in enumerate(path)], 6)
    golden, twigs = math.pi * (3 - math.sqrt(5)), []
    limbs = max(26, min(44, int(h / 130)))
    for i in range(limbs):
        t = (i + 0.5) / limbs
        turn = i * golden + dice.uniform(-0.3, 0.3)
        far = r * (0.45 + 0.5 * math.sin(math.pi * min(1.0, t * 0.8 + 0.2))) * dice.uniform(0.6, 1.0)
        start, _ = _between(path, min(0.999, (0.12 + 0.79 * t) / 0.9))
        end = (far * math.cos(turn), far * math.sin(turn), start[2] + far * dice.uniform(0.15, 0.6))
        middle = tuple((a + b) / 2 - (c == 2) * far * 0.05 for c, (a, b) in enumerate(zip(start, end)))
        limb = [start, middle, end]
        tube(wood, [(p, thick * k) for p, k in zip(limb, (0.35, 0.24, 0.1))], 3)
        for k in range(7):
            at, _ = _between(limb, min(0.999, 0.3 + 0.115 * k))
            way = turn + (-1) ** k * dice.uniform(0.5, 1.2) * (k < 6)
            tip = _along(at, _direction(way, dice.uniform(-0.6, 0.7)), r * dice.uniform(0.2, 0.36))
            tube(wood, ((at, thick * 0.07), (tip, thick * 0.04)), 3)
            twigs.append((at, tip))
    long = min(SLIM_LEAF, w * 0.06)
    _hang(leaves, twigs, long, min(MOST_LEAVES * 0.6, math.pi * w * h * 0.8 * 0.5 / (long * long * 0.33)), dice)
    return leaves, wood


def _banana(w: float, h: float, low: float, dice: random.Random):
    """A thick stem with few very large leaves that arch over."""
    leaves, count, tall = Mesh(), 9, h - low
    stem = low + tall * 0.3
    tube(leaves, (((0, 0, low * 0.86), w * 0.05), ((0, 0, stem), w * 0.032)), 7)
    for i in range(count):
        out = (i + 0.5) / count
        turn = i * math.pi * (3 - math.sqrt(5)) + dice.uniform(-0.2, 0.2)
        reach = w * (0.03 + 0.09 * out)
        top = (reach * math.cos(turn), reach * math.sin(turn), stem + tall * 0.2 * (1 - out))
        tube(leaves, (((0, 0, stem - tall * 0.08), w * 0.016), (top, w * 0.01)), 4)
        long = w * 0.62 * dice.uniform(0.85, 1.1)
        leaf(leaves, top, turn, 1.4 - 0.9 * out, long, long * 0.36, 0.7 + 0.9 * out,
             ((0.07, 0.6), (0.25, 0.95), (0.5, 1.0), (0.76, 0.86), (0.93, 0.45)), 0.16)  # fmt: skip
    return leaves


def _upright(w: float, h: float, low: float, dice: random.Random):
    """Stiff pointed leaves up along a short stem (like a croton)."""
    leaves, count, tall = Mesh(), 20, h - low
    tube(leaves, (((0, 0, low * 0.86), w * 0.02), ((0, 0, low + tall * 0.5), w * 0.012)), 5)
    for i in range(count):
        up = (i + 0.5) / count  # the lowest leaves point outwards, the top ones up
        turn = i * math.pi * (3 - math.sqrt(5)) + dice.uniform(-0.2, 0.2)
        long = (w * 0.5 * (1 - up) + tall * 0.5 * up) * dice.uniform(0.85, 1.1)
        leaf(leaves, (0.0, 0.0, low + tall * (0.06 + 0.44 * up)), turn, 0.45 + 0.95 * up, long, long * 0.27, 0.45,
             ((0.3, 0.85), (0.6, 1.0)), 0.25)  # fmt: skip
    return leaves


def _low(w: float, h: float, low: float, dice: random.Random):
    """Large round leaves close to the ground."""
    leaves, count, tall = Mesh(), 14, h - low
    for i in range(count):
        out = (i + 0.5) / count
        turn = i * math.pi * (3 - math.sqrt(5)) + dice.uniform(-0.2, 0.2)
        reach, long = w * (0.02 + 0.2 * out), w * 0.36 * dice.uniform(0.85, 1.1)
        top = (reach * math.cos(turn), reach * math.sin(turn), low + tall * (0.6 - 0.35 * out))
        tube(leaves, (((0, 0, low * 0.86), w * 0.008), (top, w * 0.006)), 3)
        leaf(
            leaves, top, turn, 0.85 - 0.6 * out, long, long * 0.72, 0.6, ((0.16, 0.7), (0.45, 1.0), (0.78, 0.78)), 0.12
        )
    return leaves


def _fern(w: float, h: float, low: float, dice: random.Random):
    """Arching fronds with leaflets on both sides. One leaf picture covers a whole frond."""
    leaves, count, pairs = Mesh(), 15, 11
    for i in range(count):
        out = (i + 0.5) / count
        turn = i * math.pi * (3 - math.sqrt(5)) + dice.uniform(-0.2, 0.2)
        long = w * 0.62 * dice.uniform(0.85, 1.1)
        pitch, droop, wide = 1.45 - 0.75 * out, 1.0 + 0.9 * out, long * 0.32
        side = (-math.sin(turn), math.cos(turn), 0.0)
        spine, at = [], (0.0, 0.0, low * 0.86)
        for k in range(pairs + 2):
            spine.append(at)
            at = _along(at, _direction(turn, pitch - droop * k / (pairs + 1)), long / (pairs + 1))
        points, uvs, triangles = [], [], []
        for k in range(1, pairs + 1):
            t, step = k / (pairs + 1), 1 / (pairs + 1)
            half = 0.5 * math.sin(math.pi * min(1.0, 0.18 + 0.85 * t)) ** 0.7
            for sign in (-1, 1):
                n = len(points)
                tip = _along(
                    _along(spine[k], side, sign * wide * half), _direction(turn, pitch - droop * t), long * step * 0.8
                )
                points += [spine[k], spine[k + 1], tip]
                uvs += [(0.5, t), (0.5, t + step), (0.5 + sign * half, min(1.0, t + step * 0.8))]
                triangles.append((n, n + 1, n + 2) if sign < 0 else (n + 1, n, n + 2))
        leaves.add(points, triangles, uvs)
        tube(leaves, tuple((spine[k], w * r) for k, r in ((0, 0.006), (pairs // 2, 0.004), (pairs + 1, 0.001))), 3)
    return leaves


def _fan(w: float, h: float, low: float, dice: random.Random):
    """A fan palm: every leaf is a ring of narrow blades. One leaf picture covers a whole fan."""
    leaves, count, blades, tall = Mesh(), 9, 13, h - low
    for i in range(count):
        out = (i + 0.5) / count
        turn = i * math.pi * (3 - math.sqrt(5)) + dice.uniform(-0.2, 0.2)
        reach, size = w * (0.05 + 0.22 * out), w * 0.27 * dice.uniform(0.9, 1.1)
        hub = (reach * math.cos(turn), reach * math.sin(turn), low + tall * (0.72 - 0.45 * out))
        tube(leaves, (((0, 0, low * 0.86), w * 0.009), (hub, w * 0.006)), 3)
        pitch = 1.1 - 0.9 * out
        ahead, side = _direction(turn, pitch), (-math.sin(turn), math.cos(turn), 0.0)
        up = _direction(turn, pitch + math.pi / 2)
        points, uvs, triangles = [hub], [MIDDLE], []
        for b in range(blades):
            a = math.radians(-135 + 270 * b / (blades - 1))
            n = len(points)
            for turned, far, lift in ((-0.13, 0.55, 0.05), (0.0, 0.55, 0.0), (0.13, 0.55, 0.05), (0.0, 1.0, -0.12)):
                x, y = far * math.sin(a + turned), far * math.cos(a + turned)
                points.append(_along(_along(_along(hub, side, size * x), ahead, size * y), up, size * lift))
                uvs.append((0.5 + x / 2, 0.5 + y / 2))
            triangles += [(0, n + 1, n), (0, n + 2, n + 1), (n, n + 1, n + 3), (n + 1, n + 2, n + 3)]
        leaves.add(points, triangles, uvs)
    return leaves


def _spray(wood: Mesh, twigs: list, start, end, radius: float, flat: float, thick: float, dice: random.Random):
    """The end of a limb: branches that spread to all sides from its outer part, each with a few twigs."""
    golden, count = math.pi * (3 - math.sqrt(5)), 9
    for j in range(count):
        z = 1 - 1.6 * (j + 0.5) / count
        a, out = j * golden + dice.uniform(-0.4, 0.4), math.sqrt(1 - z * z) * dice.uniform(0.75, 1.05)
        tip = (end[0] + radius * out * math.cos(a), end[1] + radius * out * math.sin(a), end[2] + radius * flat * z)
        at, _ = _between([start, end], dice.uniform(0.6, 0.99))
        tube(wood, ((at, thick * 0.07), (tip, thick * 0.025)), 3)
        for k in range(3):
            base, _ = _between([at, tip], 0.35 + 0.3 * k)
            way = a + (-1) ** k * dice.uniform(0.5, 1.3) * (k < 2)
            twigs.append(
                (base, _along(base, _direction(way, dice.uniform(-0.6, 0.6)), radius * dice.uniform(0.35, 0.6)))
            )


def _forest(w: float, h: float, dice: random.Random):
    """A tall tree of the woods: a bare trunk, limbs that rise and fork, and round their ends twigs with leaves in their real size."""
    leaves, wood, r = Mesh(), Mesh(), w / 2
    thick = max(40.0, h * 0.0125)
    bend = [(dice.uniform(-1, 1) * w * 0.03, dice.uniform(-1, 1) * w * 0.03) for _ in range(7)]
    tall = h * 0.86
    path = [((bend[i][0] * i / 3, bend[i][1] * i / 3, tall * i / 6), thick * (1.0 - 0.14 * i)) for i in range(7)]
    foot = [((0.0, 0.0, 0.0), thick * 1.7), ((0.0, 0.0, h * 0.02), thick * 1.15)]  # it widens at the ground
    tube(wood, (*foot, *path[1:]), 8)
    golden, limbs, twigs = math.pi * (3 - math.sqrt(5)), 15, []
    for i in range(limbs):
        t = (i + 0.5) / limbs  # from the lowest limb to the top
        z0 = h * (0.34 + 0.48 * t)
        k = min(5, int(z0 / (tall / 6)))
        f = z0 / (tall / 6) - k
        start = tuple(a + (b - a) * f for a, b in zip(path[k][0], path[k + 1][0]))
        turn = i * golden + dice.uniform(-0.3, 0.3)
        far = r * (0.74 * math.sin(math.pi * (0.24 + 0.68 * t)) + 0.04) * dice.uniform(0.8, 1.05)
        rise = h * dice.uniform(0.05, 0.12)
        middle = (start[0] + far * 0.5 * math.cos(turn), start[1] + far * 0.5 * math.sin(turn), z0 + rise * 0.35)
        for fork in (-0.42, 0.42):
            way = turn + fork * dice.uniform(0.6, 1.2)
            end = (
                middle[0] + far * 0.5 * math.cos(way),
                middle[1] + far * 0.5 * math.sin(way),
                min(h * 0.92, z0 + rise * dice.uniform(0.7, 1.3)),
            )
            if fork < 0:
                tube(wood, ((start, thick * 0.4), (middle, thick * 0.24), (end, thick * 0.07)), 4)
            else:
                tube(wood, ((middle, thick * 0.2), (end, thick * 0.07)), 3)
            _spray(wood, twigs, middle, end, r * dice.uniform(0.33, 0.46), 0.62, thick, dice)
    top = path[-1][0]
    _spray(wood, twigs, path[-2][0], (top[0], top[1], h * 0.9), r * 0.42, 0.75, thick, dice)
    long = min(FOREST_LEAF, w * 0.045)
    _hang(leaves, twigs, long, min(MOST_LEAVES, math.pi * w * h * 0.62 * 0.42 / (long * long * 0.33)), dice)
    return leaves, wood


def _conifer(w: float, h: float, dice: random.Random):
    """A forest conifer (like a hemlock): layers of long drooping branches, thinning to a leaning tip."""
    leaves, wood, r = Mesh(), Mesh(), w / 2
    thick = max(35.0, h * 0.012)
    tube(wood, (((0, 0, 0), thick * 1.5), ((0, 0, h * 0.03), thick), ((w * 0.01, 0, h * 0.6), thick * 0.55),
                ((w * 0.03, w * 0.01, h * 0.985), thick * 0.06)), 7)  # fmt: skip
    golden, count = math.pi * (3 - math.sqrt(5)), 74
    for i in range(count):
        t = (i + 0.5) / count
        z = h * (0.1 + 0.87 * t**0.92)
        far = r * ((1 - t) ** 0.72 * 0.96 + 0.05) * dice.uniform(0.72, 1.08)
        if t < 0.12:
            far *= 0.45 + t * 4  # the lowest are shaded out
        turn = i * golden + dice.uniform(-0.25, 0.25)
        pitch, droop = 0.18 + 0.5 * t, 0.75
        spine, at, steps = [], (0.0, 0.0, z), 6
        for k in range(steps + 1):
            spine.append(at)
            at = _along(at, _direction(turn, pitch - droop * k / steps), far / steps)
        tube(wood, ((spine[0], thick * 0.16), (spine[3], thick * 0.08), (spine[-1], thick * 0.02)), 3)
        for k in range(1, steps + 1):  # flat sprays to both sides, hanging a little
            long = (far * 0.42 + h * 0.012) * math.sin(math.pi * min(1.0, 0.28 + 0.62 * k / steps))
            for sign in (-1, 1):
                way = turn + sign * dice.uniform(0.75, 1.1)
                leaf(leaves, spine[k], way, -0.12 + dice.uniform(-0.18, 0.1), long, long * 0.42, 0.55,
                     ((0.3, 0.9), (0.65, 0.7)), 0.1)  # fmt: skip
        leaf(leaves, spine[-2], turn, pitch - droop, far * 0.34, far * 0.15, 0.4, ((0.4, 0.9),), 0.1)
    return leaves, wood


def _bush(w: float, h: float, dice: random.Random):
    """A broad evergreen bush (like a rhododendron): stems from the ground, a rosette of long leaves at every tip."""
    leaves, wood, tips = Mesh(), Mesh(), 120
    golden = math.pi * (3 - math.sqrt(5))
    lobes = [dice.uniform(0.78, 1.08) for _ in range(5)]  # not a ball: it grows out more to some sides
    for i in range(tips):
        z = 1 - 0.97 * (i + 0.5) / tips
        turn, flat = i * golden + dice.uniform(-0.25, 0.25), math.sqrt(max(0.0, 1 - z * z))
        side = (turn % (2 * math.pi)) / (2 * math.pi) * 5
        lobe = lobes[int(side) % 5] * (1 - side % 1) + lobes[(int(side) + 1) % 5] * (side % 1)
        near = dice.uniform(0.6, 1.0) * lobe
        tip = (
            w * 0.43 * flat * near * math.cos(turn),
            w * 0.43 * flat * near * math.sin(turn),
            h * (0.06 + 0.82 * z * near),
        )
        if i % 10 == 0:
            tube(wood, (((tip[0] * 0.1, tip[1] * 0.1, 0.0), w * 0.012), (tip, w * 0.004)), 4)
        for j in range(8):
            way = j * 2 * math.pi / 8 + dice.uniform(-0.25, 0.25)
            long = (w * 0.075 + h * 0.035) * dice.uniform(0.85, 1.2)
            leaf(leaves, tip, way, 0.6 * z + dice.uniform(-0.3, 0.15), long, long * 0.34, 0.7, ((0.45, 1.0),), 0.15)
    return leaves, wood


def _undergrowth(w: float, h: float, dice: random.Random):
    """Knee-high growth of the forest floor: tufts of blades and small round leaves, wider than it is tall."""
    leaves, golden = Mesh(), math.pi * (3 - math.sqrt(5))
    for i in range(11):
        far = w * 0.4 * math.sqrt((i + 0.5) / 11)
        x, y = far * math.cos(i * golden), far * math.sin(i * golden)
        if i % 3 == 2:
            for _ in range(8):
                way, long = dice.uniform(0, 2 * math.pi), h * dice.uniform(0.3, 0.5)
                at = (
                    x + dice.uniform(-1, 1) * w * 0.07,
                    y + dice.uniform(-1, 1) * w * 0.07,
                    h * dice.uniform(0.15, 0.5),
                )
                leaf(leaves, at, way, dice.uniform(-0.1, 0.4), long, long * 0.8, 0.5, ((0.45, 1.0),), 0.1)
        else:
            for _ in range(9):
                way, long = dice.uniform(0, 2 * math.pi), h * dice.uniform(0.75, 1.25)
                leaf(leaves, (x, y, 0.0), way, dice.uniform(0.8, 1.4), long, h * 0.07, 1.1, ((0.4, 1.0),), 0.2)
    return leaves, Mesh()


def _boulder(w: float, h: float, dice: random.Random):
    """A rounded stone with a few flat sides, a little of it under the ground."""
    stone, rings, sides = Mesh(), 6, 9
    cuts = [(dice.uniform(0, 2 * math.pi), dice.uniform(-0.2, 0.9), dice.uniform(0.62, 0.85)) for _ in range(6)]
    points = []
    for i in range(rings + 1):
        up = -math.pi / 2 + math.pi * i / rings
        for j in range(sides):
            turn = 2 * math.pi * (j + 0.5 * (i % 2)) / sides
            p = [math.cos(up) * math.cos(turn), math.cos(up) * math.sin(turn), math.sin(up)]
            for a, b, far in cuts:  # split along flat faces
                n = _direction(a, b)
                over = sum(x * y for x, y in zip(p, n)) - far
                if over > 0:
                    p = [x - y * over for x, y in zip(p, n)]
            if 0 < i < rings:
                p = [x * dice.uniform(0.95, 1.05) for x in p]
            points.append((p[0] * w / 2, p[1] * w / 2, h * (0.5 + p[2] / 2)))
    points = [points[0], *points[sides:-sides], points[-sides]]
    triangles = [(0, 1 + (j + 1) % sides, 1 + j) for j in range(sides)]
    for i in range(rings - 2):
        for j in range(sides):
            a, b = 1 + i * sides + j, 1 + i * sides + (j + 1) % sides
            triangles += (
                [(a, b, b + sides), (a, b + sides, a + sides)]
                if i % 2
                else [(a, b, a + sides), (b, b + sides, a + sides)]
            )
    last, top = 1 + (rings - 2) * sides, len(points) - 1
    triangles += [(last + j, last + (j + 1) % sides, top) for j in range(sides)]
    stone.add(points, triangles)
    return stone, Mesh()


def _ledge(w: float, h: float, dice: random.Random):
    """A split outcrop of bedded rock (like sandstone): flat layers with broken edges, stepping back and out."""
    stone, sides, z = Mesh(), 11, 0.0
    shape = [dice.uniform(0.68, 1.0) for _ in range(sides)]
    weights = [dice.uniform(0.6, 1.5) for _ in range(5)]
    for layer, weight in enumerate(weights):
        thick = h * weight / sum(weights)
        size = (1.0 - 0.1 * layer) * dice.uniform(0.86, 1.02)
        dx, dy = dice.uniform(-1, 1) * w * 0.09, dice.uniform(-1, 1) * w * 0.09
        ring = []
        for i in range(sides):
            a = 2 * math.pi * (i + dice.uniform(-0.25, 0.25)) / sides
            f = shape[i] * size * dice.uniform(0.82, 1.06) / max(abs(math.cos(a)), abs(math.sin(a))) ** 0.55
            ring.append((w * 0.42 * f * math.cos(a) + dx, w * 0.42 * f * math.sin(a) + dy))
        tilt = dice.uniform(-0.03, 0.03)
        points = [(x, y, z) for x, y in ring]
        points += [(x * 1.02, y * 1.02, z + thick * 0.8 + x * tilt) for x, y in ring]
        points += [(x * 0.96, y * 0.96, z + thick + x * tilt) for x, y in ring]
        triangles = [(0, i + 1, i) for i in range(1, sides - 1)]
        for r in (0, sides):
            for i in range(sides):
                a, b = r + i, r + (i + 1) % sides
                triangles += [(a, b, b + sides), (a, b + sides, a + sides)]
        triangles += [(2 * sides, 2 * sides + i, 2 * sides + i + 1) for i in range(1, sides - 1)]
        stone.add([(x, y, max(0.0, c)) for x, y, c in points], triangles)
        z += thick * 0.93
    return stone, Mesh()


def _loft(mesh: Mesh, rings, sides: int) -> None:
    """rings: ((x, y, z, across, deep), ...) half sizes of level ellipses, closed at both ends."""
    first = len(mesh.points)
    tube(mesh, [((0, 0, 0), 1.0)] * len(rings), sides)
    for k, (x, y, z, across, deep) in enumerate(rings):
        for i in range(sides):
            px, py, _ = mesh.points[first + k * sides + i]
            mesh.points[first + k * sides + i] = (x + px * across, y + py * deep, z)


def _person(w: float, h: float, dice: random.Random):
    """Somebody for scale: standing or walking, in a coat, a jacket or a skirt, with or without a bag, by the size, so
    that a few sizes make a mixed company."""
    body, small = Mesh(), h < 1400
    k = h / 1750
    head = 1.28 if small else 1.0  # a child's head is larger for its length
    wears = dice.choice(("TROUSERS", "TROUSERS", "COAT", "SKIRT"))
    step = dice.choice((35, 190, 270))
    swing = dice.choice((-1, 1))
    broad = min(1.12, max(0.82, w / 560))
    parts = []
    for side in (-1, 1):
        ahead = side * swing * step
        rear = max(0.0, -ahead) * 0.22  # the heel lifts
        parts.append((((78 * side, ahead + 62, rear * 0.2, 44, 128), (78 * side, ahead + 56, rear * 0.4 + 40, 42, 118),
                       (78 * side, ahead + 5, rear + 92, 38, 52), (79 * side, ahead - 6, rear + 260, 50, 58),
                       (80 * side, ahead * 0.62 + 4, 470, 60, 68), (82 * side, ahead * 0.30, 690, 74, 84),
                       (80 * side, 0, 900, 90, 98)), 9))  # fmt: skip
        hand = -ahead * 0.72
        parts.append((((236 * side, hand + 26, 760, 20, 30), (240 * side, hand + 16, 815, 30, 40),
                       (240 * side, hand * 0.9 + 4, 870, 30, 33), (238 * side, hand * 0.34 - 14, 1120, 43, 46),
                       (212 * side, -4, 1330, 52, 56), (182 * side, 0, 1425, 40, 50)), 8))  # fmt: skip
    hem = {"TROUSERS": ((800, 178, 126),), "COAT": ((560, 214, 172), (800, 186, 138)), "SKIRT": ((500, 206, 168), (820, 172, 124))}[wears]  # fmt: skip
    parts.append((((0, 0, hem[0][0] - 4, hem[0][1] * 0.94, hem[0][2] * 0.94), *((0, 0, z, a, d) for z, a, d in hem),
                   (0, 0, 960, 166, 114), (0, 2, 1080, 150, 102), (0, 4, 1220, 168, 114), (0, 2, 1340, 188, 112),
                   (0, 0, 1405, 184, 96), (0, 0, 1448, 128, 74), (0, 2, 1476, 66, 60), (0, 8, 1530, 53, 56)), 16))  # fmt: skip
    for rings, sides in parts:
        _loft(body, [(x * k * broad, y * k, z * k, a * k * broad, d * k) for x, y, z, a, d in rings], sides)
    neck, top = 1500, 1750
    skull = ((0.0, 44, 46, 14), (0.10, 56, 70, 20), (0.26, 68, 84, 16), (0.45, 77, 95, 8), (0.64, 79, 97, 2),
             (0.82, 67, 82, -2), (0.94, 42, 52, -4), (1.0, 14, 18, -4))  # fmt: skip
    low = top - (top - neck) * head
    _loft(body, [(0, y * k, (low + (top - low) * t) * k, a * k * head, d * k * head) for t, a, d, y in skull], 14)
    if wears == "SKIRT" or dice.random() < 0.25:  # longer hair
        _loft(body, [(0, y * k, z * k, a * k, d * k) for y, z, a, d in ((-52, 1410, 66, 26), (-46, 1520, 86, 50), (-26, 1640, 88, 76), (-14, 1725, 58, 62))], 10)  # fmt: skip
    if not small and dice.random() < 0.45:  # a bag in the hand
        side, x = dice.choice((-1, 1)), 0
        hand = side * swing * step * -0.72
        x = side * 262 * broad
        _loft(body, [(x * k, (hand + 20) * k, z * k, a * k, d * k) for z, a, d in ((400, 52, 150), (420, 60, 165), (690, 48, 170), (700, 12, 60), (775, 8, 30))], 10)  # fmt: skip
    return body, Mesh()


TREES = {
    "PERSON": _person,
    "TREE": _tree,
    "SLIM_TREE": _slim,
    "FOREST_TREE": _forest,
    "CONIFER": _conifer,
    "BUSH": _bush,
    "UNDERGROWTH": _undergrowth,
    "BOULDER": _boulder,
    "ROCK_LEDGE": _ledge,
}
PLANTS = {
    "PLANT": _broad,
    "LONG_LEAF": _long,
    "BANANA": _banana,
    "FAN_PALM": _fan,
    "FERN": _fern,
    "UPRIGHT": _upright,
    "LOW_PLANT": _low,
}
KINDS = (*TREES, *PLANTS)


def meshes(kind: str, w: float, d: float, h: float, pot: bool) -> list[tuple[str, list, list, list]]:
    """pot: in a pot with soil. Otherwise it grows out of the ground at height 0."""
    dice, vessel, soil = random.Random(f"{kind} {w:.0f} {d:.0f} {h:.0f}"), Mesh(), Mesh()
    low = 0.0
    if pot:
        tree = kind in TREES
        low, radius = min(600.0 if tree else 400.0, h * (0.15 if tree else 0.28)), min(350.0, min(w, d) * 0.24)
        _pot(vessel, radius, low)
        tube(soil, (((0, 0, low * 0.8), radius * 0.84), ((0, 0, low * 0.88), radius * 0.84)), 14)
    if kind in TREES:
        leaves, wood = TREES[kind](w, h - low, dice)
        for m in (leaves, wood):
            m.points = [(x, y, z + low * 0.86) for x, y, z in m.points]
        _fit([leaves, wood], w, d, low, h)
        soil.add(wood.points, wood.triangles, wood.uvs)  # the same material
    else:
        leaves = PLANTS[kind](w, h, low, dice)
        lowest = min(p[2] for p in leaves.points)
        if lowest < 0:  # a hanging tip must not go through the floor
            leaves.points = [
                (x, y, z if z >= low else low * (z - lowest) / (low - lowest)) for x, y, z in leaves.points
            ]
        _fit([leaves], w, d, low, h)
    # whole tenths of a millimetre, so builder.add_uvs finds every corner again
    return [
        (part, [(round(x, 1), round(y - d / 2, 1), round(z, 1)) for x, y, z in m.points], m.triangles, m.uvs)
        for part, m in (("main", leaves), ("legs", soil), ("pot", vessel))
        if m.triangles
    ]
