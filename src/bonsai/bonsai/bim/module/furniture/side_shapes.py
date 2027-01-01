# This file was generated with the assistance of an AI coding tool.

"""Pieces that are drawn from the side: steel bars that cross, cushions that lean, a wavy curtain (fork, 2026-12-25).

A solid is as in logic.py, (part, outline, from, to, hole). With SIDE instead of a hole the outline is seen from the
side, (y, z), and from and to are along the piece's back. With FRONT it is seen from the front, (x, z), and from and to
are y: the round door of a washing machine."""

from __future__ import annotations

import math

SIDE, FRONT = "SIDE", "FRONT"
SOFT = ("LOUNGE_CHAIR", "OTTOMAN")


def is_side(solid) -> bool:
    return solid[4] == SIDE


def is_front(solid) -> bool:
    return solid[4] == FRONT


def flat(solid) -> tuple:
    """As it is seen from above, with its underside and top."""
    if is_front(solid):
        part, outline, y0, y1, _ = solid
        x, z = [p[0] for p in outline], [p[1] for p in outline]
        return part, _box(min(x), y0, max(x), y1), min(z), max(z), None
    if not is_side(solid):
        return solid
    part, outline, x0, x1, _ = solid
    y, z = [p[0] for p in outline], [p[1] for p in outline]
    seen = [(x0, min(y)), (x1, min(y)), (x1, max(y)), (x0, max(y))]
    return part, seen, min(z), max(z), None


def _bar(points, thick: float) -> list:
    """A bent bar with its middle along the points, thinner side in the drawing's plane."""
    left, right = [], []
    for i, (y, z) in enumerate(points):
        (y0, z0), (y1, z1) = points[max(i - 1, 0)], points[min(i + 1, len(points) - 1)]
        length = math.hypot(y1 - y0, z1 - z0)
        ny, nz = -(z1 - z0) / length * thick / 2, (y1 - y0) / length * thick / 2
        left.append((y + ny, max(z + nz, 0.0)))
        right.append((y - ny, max(z - nz, 0.0)))
    out = right + left[::-1]
    area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(out, out[1:] + out[:1]))
    return out if area > 0 else out[::-1]


def _bent(start, pull, end, steps: int = 12) -> list:
    """From start to end, drawn towards pull on the way."""
    out = []
    for i in range(steps + 1):
        t = i / steps
        out.append(tuple((1 - t) ** 2 * a + 2 * t * (1 - t) * b + t * t * c for a, b, c in zip(start, pull, end)))
    return out


def _cushion(a, b, thick: float) -> list:
    """Its upper side goes from a to b (from the front to the back, or from the foot to the top)."""
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    down = (b[1] - a[1]) / length * thick, -(b[0] - a[0]) / length * thick
    return [a, (a[0] + down[0], a[1] + down[1]), (b[0] + down[0], b[1] + down[1]), b]


def solids(kind: str, w: float, d: float, h: float) -> list[tuple]:
    x, wide, thick = w / 2, 35.0, 12.0
    if kind == "BENCH":  # a stone slab on blocks, for any length
        slab, side = min(100.0, h * 0.3), d * 0.12
        n = max(2, round(w / 1800) + 1)
        block = min(300.0, w / n / 2)
        step = (w - 2 * side - block) / (n - 1)
        out = [("main", _box(-x, -d, x, 0), h - slab, h, None)]
        starts = [-x + side + i * step for i in range(n)]
        return out + [("legs", _box(a, -d + side, a + block, -side), 0.0, h - slab, None) for a in starts]
    if kind == "MARKET_STALL":
        return _stall(w, d, h)
    if kind == "CURTAIN":  # folds of about 160 mm
        steps = max(8, round(w / 160) * 8)
        cloth = min(12.0, d / 4)
        reach = d / 2 - cloth
        middle = [
            (-x + w * i / steps, -d / 2 + reach * math.sin(2 * math.pi * round(w / 160) * i / steps))
            for i in range(steps + 1)
        ]
        near = [(px, py - cloth / 2) for px, py in middle]
        far = [(px, py + cloth / 2) for px, py in middle]
        return [("main", near + far[::-1], 0.0, h, None)]
    if kind == "SOLAR_PANEL":
        return [("main", _leaning(d, h, min(40.0, h)), -x, x, SIDE)]
    pad = 90.0 if kind == "OTTOMAN" else 100.0
    if kind == "OTTOMAN":
        top = h - pad - thick / 2
        one = _bent((-d + 15, thick / 2), (-d * 0.45, h * 0.32), (-15, top))
        other = _bent((-15, thick / 2), (-d * 0.55, h * 0.32), (-d + 15, top))
        cushions = [[(-d, h - pad), (0, h - pad), (0, h), (-d, h)]]
        carried = [(-d * 0.8, h - pad - thick), (-d * 0.2, h - pad - thick)]
    else:
        front, rear = (-d, h * 0.56), (-d * 0.22, h * 0.43)
        one = _bent((-d + 40, thick / 2), (-d * 0.30, h * 0.10), (-thick, h * 0.97))
        other = _bent((-20, thick / 2), (-d * 0.40, h * 0.42), (-d + 15, h * 0.56 - pad - thick))
        cushions = [_cushion(front, rear, pad), _cushion((-d * 0.32, h * 0.46), (-d * 0.12 - thick, h), pad)]
        carried = [(-d * 0.75, h * 0.52 - pad - thick * 1.5), (-d * 0.35, h * 0.45 - pad - thick)]
    if kind == "LOUNGE_CHAIR":  # the seat's thickness leans out in front of the piece's size
        cushions = [[(min(max(y, -d), 0.0), min(z, h)) for y, z in c] for c in cushions]
    out = []
    for a in (-x + 60, x - 60 - wide):
        out += [("legs", _bar(points, thick), a, a + wide, SIDE) for points in (one, other)]
    for y, z in carried:  # flat bars from side to side
        out.append(("legs", [(y - wide / 2, z), (y + wide / 2, z), (y + wide / 2, z + thick), (y - wide / 2, z + thick)],
                    -x + 60, x - 60, SIDE))  # fmt: skip
    for outline in cushions:
        area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(outline, outline[1:] + outline[:1]))
        out.append(("main", outline if area > 0 else outline[::-1], -x, x, SIDE))
    return out


def _leaning(d: float, h: float, thick: float) -> list:
    """A board with its high edge at the back that is d deep and h high as it stands there."""
    low, high = 0.0, math.pi / 2  # its slope: d sin - h cos + thick cos 2a = 0
    for _ in range(50):
        a = (low + high) / 2
        if d * math.sin(a) - h * math.cos(a) + thick * math.cos(2 * a) < 0:
            low = a
        else:
            high = a
    y, z = thick * math.sin(a), thick * math.cos(a)
    return [(-d + y, 0.0), (0.0, h - z), (-y, h), (-d, z)]


def _stall(w: float, d: float, h: float) -> list[tuple]:
    """A row of shops back to back: sloping counters along both sides, a wall between them, a roof that lifts at the
    edges. One shop is about 3 m."""
    x, t, post = w / 2, min(40.0, h / 20), min(80.0, d / 10)
    counter, reach = min(1000.0, h * 0.4), min(1100.0, d * 0.3)
    edge = post + 20.0  # the counter stands inside the posts
    roof, lift = h - t, min(400.0, h * 0.14)
    out = [("main", _box(-x + edge, -d / 2 - t, x - edge, -d / 2 + t), 0.0, roof - lift, None)]
    for side in (1, -1):  # the front, then the same turned round

        def seen(*points):
            outline = [(-d + y, z) if side == 1 else (-y, z) for y, z in points]
            area = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(outline, outline[1:] + outline[:1]))
            return outline if area > 0 else outline[::-1]

        low, high = counter * 0.7, counter
        shapes = (
            ("main", ((edge + 80, 0), (edge + reach, 0), (edge + reach, high), (edge, low), (edge, low - 120))),
            (
                "legs",  # the crates; what lies in them: goods.py
                (
                    (edge + 40, low + 6),
                    (edge + reach - 60, high - 38),
                    (edge + reach - 60, high + 10),
                    (edge + 40, low + 54),
                ),
            ),  # fmt: skip
            ("glass", ((edge, low), (edge + 12, low), (edge + 12, low + counter * 0.45), (edge, low + counter * 0.45))),
        )
        out += [(part, seen(*points), -x + edge, x - edge, SIDE) for part, points in shapes]
        out.append(("legs", seen((0, roof), (d / 2, roof - lift), (d / 2, h - lift), (0, h)), -x, x, SIDE))
        n = max(2, round(w / 3000) + 1)
        for i in range(n):
            a = -x + (w - post) * i / (n - 1)
            y0 = -d if side == 1 else -post
            out.append(("legs", _box(a, y0, a + post, y0 + post), 0.0, roof - lift * post / (d / 2), None))
    return out


def crates(w: float, d: float, h: float) -> tuple[tuple[float, float, float, float], float]:
    """Where the goods lie on the stall's counters, and how much is free at its ends. See goods.meshes."""
    post = min(80.0, d / 10)
    counter, reach, edge = min(1000.0, h * 0.4), min(1100.0, d * 0.3), post + 20.0
    return (edge + 50, counter * 0.7 + 54, edge + reach - 70, counter + 8), edge + 30


def _box(x0, y0, x1, y1) -> list:
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


KINDS = ("SOLAR_PANEL", "LOUNGE_CHAIR", "OTTOMAN", "BENCH", "CURTAIN", "MARKET_STALL")
