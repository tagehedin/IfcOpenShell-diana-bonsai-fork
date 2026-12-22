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
"""Uppställningar: door and window schedules with elevations, as SVG references for sheets (fork, larger items,
proposal 28, 2026-12-22). No bpy.

One SVG per category (dörrar, fönster), in millimetres on paper. For every type in use (Rivs left out), a column:
- its elevation at 1:50, drawn from the type's own body (the edges of the faces seen from the front, -Y in the
  type's frame, as Bonsai builds doors and windows), with overall width and height dimensions;
- its littera below, then its plan symbol;
- a table under all the columns: Typ, Littera, Antal, H/V, Bredd, Höjd, Brandklass, Ljudklass, Skyddsklass, Plan,
  Övrigt. Values come from the occurrences (sizes, hand, storeys) and from Pset_DoorCommon / Pset_WindowCommon.
Columns wrap into new bands below when the sheet width is used up. Nothing is placed in the model.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter

import ifcopenshell.geom
import ifcopenshell.util.element
import ifcopenshell.util.unit
import numpy as np

from bonsai.bim.module.type_legend import logic as legend

KINDS = {
    "DOORS": ("Dörrar", "uppstallning_dorrar.svg", ("IfcDoorType", "IfcDoorStyle"), "Pset_DoorCommon"),
    "WINDOWS": (
        "Fönster och partier",
        "uppstallning_fonster.svg",
        ("IfcWindowType", "IfcWindowStyle"),
        "Pset_WindowCommon",
    ),
}
SCALE = 50.0
COL_W = 42.0
LABEL_W = 24.0
BAND_W = 380.0  # paper width a band may use (A1/A0 sheets); more types wrap into the next band
TEXT = 2.5
SMALL = 2.0
ROWS = ("Typ", "Littera", "Antal", "H/V", "Bredd", "Höjd", "Brandklass", "Ljudklass", "Skyddsklass", "Plan", "Övrigt")


def littera(element_type) -> str:
    tag = getattr(element_type, "Tag", None)
    if tag:
        return str(tag)
    return (element_type.Name or "-").split(" ")[0]


def _mode(values):
    values = [v for v in values if v is not None]
    return Counter(values).most_common(1)[0][0] if values else None


def elevation_lines(element_type) -> list:
    """Edges of the type's body seen from the front (-Y), projected on its X/Z plane, in metres."""
    reps = [m.MappedRepresentation for m in (element_type.RepresentationMaps or [])]
    body = [r for r in reps if r.RepresentationIdentifier == "Body" and r.ContextOfItems.ContextType == "Model"]
    if not body:
        return []
    try:
        geom = ifcopenshell.geom.create_shape(legend._settings(), body[0])
    except Exception:
        return []
    v = np.array(geom.verts).reshape(-1, 3)
    f = np.array(geom.faces).reshape(-1, 3)
    if not len(f):
        return []
    n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    length = np.linalg.norm(n, axis=1)
    ok = length > 1e-12
    n[ok] /= length[ok, None]
    # Vertices welded by position, so edges shared by triangles find each other.
    key = np.round(v / 1e-5).astype(np.int64)
    _, weld = np.unique(key, axis=0, return_inverse=True)
    weld = weld.reshape(-1)
    edges: dict = {}
    for i, tri in enumerate(f):
        if not ok[i]:
            continue
        for a, b in ((tri[0], tri[1]), (tri[1], tri[2]), (tri[2], tri[0])):
            k = (min(weld[a], weld[b]), max(weld[a], weld[b]))
            edges.setdefault(k, [a, b, []])[2].append(i)
    out = []
    for (ka, kb), (a, b, faces) in edges.items():
        front = [i for i in faces if n[i, 1] < -0.01]
        if not front:
            continue
        if len(faces) == 1:
            keep = True  # an open edge
        else:
            normals = n[faces]
            # a crease (faces meet at an angle) or the outline of the front-facing part
            keep = len(front) < len(faces) or float(np.min(normals @ normals[0])) < 0.98
        if keep:
            p, q = v[a], v[b]
            if abs(p[0] - q[0]) + abs(p[2] - q[2]) > 1e-5:
                out.append(((float(p[0]), float(p[2])), (float(q[0]), float(q[2]))))
    return out


def prefixes(text: str) -> list[str]:
    return [p.strip().upper() for p in (text or "").replace(";", ",").split(",") if p.strip()]


def file_name(kind: str, prefix_text: str = "") -> str:
    base = KINDS[kind][1]
    # fork review 12-22: the prefix is typed by the user; keep only safe file-name characters (the title keeps it)
    tag = re.sub(r"[^A-Za-z0-9_-]", "", "_".join(prefixes(prefix_text)))
    return base.replace(".svg", f"_{tag}.svg") if tag else base


def columns(ifc_file, kind: str, prefix_text: str = "") -> list[dict]:
    """One column per type in use; with prefix_text ("DT" or "YD, YGP") only types whose littera starts so."""
    from bonsai.bim.module.rooms import door_core

    title, _f, classes, pset = KINDS[kind]
    scale_mm = ifcopenshell.util.unit.calculate_unit_scale(ifc_file) * 1000.0
    out = []
    wanted = prefixes(prefix_text)
    # Types sharing a littera (a left and a right hand variant of one door) are one column, as on the office's
    # sheets: counts and hands added up, drawn from the first of them.
    groups: dict = {}
    for t, occ in sorted(
        legend._in_use(ifc_file, classes).items(), key=lambda kv: (littera(kv[0]).lower(), kv[0].Name or "")
    ):
        if wanted and not any(littera(t).upper().startswith(p) for p in wanted):
            continue
        groups.setdefault(littera(t), []).append((t, occ))
    for lit, members in groups.items():
        t = members[0][0]
        occ = [o for _t, os_ in members for o in os_]
        widths = [round(float(o.OverallWidth) * scale_mm) for o in occ if getattr(o, "OverallWidth", None)]
        heights = [round(float(o.OverallHeight) * scale_mm) for o in occ if getattr(o, "OverallHeight", None)]
        hands = Counter()
        if kind == "DOORS":
            for o in occ:
                try:
                    h = door_core.door_hand(o)
                except Exception:
                    h = None
                if h:
                    hands[h] += 1
        storeys = sorted(
            {s.Name for o in occ if (s := ifcopenshell.util.element.get_container(o)) is not None and s.Name},
            key=lambda n: (len(n), n),
        )
        common = ifcopenshell.util.element.get_pset(t, pset) or {}
        for o in occ[:1]:
            common = {**(ifcopenshell.util.element.get_pset(o, pset) or {}), **{k: v for k, v in common.items() if v}}
        lines = elevation_lines(t)
        w, h = _mode(widths), _mode(heights)
        out.append(
            {
                "littera": lit,
                "values": {
                    "Typ": t.Name or "-",
                    "Littera": lit,
                    "Antal": str(len(occ)),
                    "H/V": "/".join(f"{n}{k.lower()}" for k, n in sorted(hands.items())) if hands else "-",
                    "Bredd": str(w) if w else "-",
                    "Höjd": str(h) if h else "-",
                    "Brandklass": str(common.get("FireRating") or "-"),
                    "Ljudklass": str(common.get("AcousticRating") or "-"),
                    "Skyddsklass": str(common.get("SecurityRating") or "-"),
                    "Plan": ", ".join(storeys) or "-",
                    "Övrigt": str(t.Description or "-"),
                },
                "width": (w or 0) / 1000.0,
                "height": (h or 0) / 1000.0,
                "elevation": lines,
                "plan": legend.symbol_lines(ifc_file, t),
            }
        )
    return out


def _dim(g, x0, y0, x1, y1, text, vertical=False):
    """A dimension line with ticks, its value above (or left of) it."""
    st = "fill:none;stroke:#000;stroke-width:0.13"
    ET.SubElement(g, "line", x1=f"{x0:.2f}", y1=f"{y0:.2f}", x2=f"{x1:.2f}", y2=f"{y1:.2f}", style=st)
    for x, y in ((x0, y0), (x1, y1)):
        ET.SubElement(
            g,
            "line",
            x1=f"{x - 0.8:.2f}",
            y1=f"{y + 0.8:.2f}",
            x2=f"{x + 0.8:.2f}",
            y2=f"{y - 0.8:.2f}",
            style="stroke:#000;stroke-width:0.25",
        )
    if vertical:
        cx, cy = x0 - 0.8, (y0 + y1) / 2
        t = legend._text(g, cx, cy, text, SMALL)
        t.set("transform", f"rotate(-90 {cx:.2f} {cy:.2f})")
        t.set("text-anchor", "middle")
    else:
        t = legend._text(g, (x0 + x1) / 2, y0 - 0.8, text, SMALL)
        t.set("text-anchor", "middle")


def _path(g, lines, ox, oy, k, flip=True, width=0.18):
    d = []
    for (ax, ay), (bx, by) in lines:
        ay2 = oy - ay * k if flip else oy + ay * k
        by2 = oy - by * k if flip else oy + by * k
        d.append(f"M{ox + ax * k:.2f},{ay2:.2f}L{ox + bx * k:.2f},{by2:.2f}")
    if d:
        ET.SubElement(g, "path", d="".join(d), style=f"fill:none;stroke:#000;stroke-width:{width}")


def _wrap(text: str, chars: int) -> list[str]:
    import textwrap

    return textwrap.wrap(text, chars) or [""]


def svg(kind: str, cols: list[dict], prefix_text: str = "") -> str:
    title = KINDS[kind][0] + (f" ({', '.join(prefixes(prefix_text))})" if prefixes(prefix_text) else "")
    root = ET.Element("svg", xmlns="http://www.w3.org/2000/svg")
    top_g = ET.SubElement(root, "g", {"class": "annotation uppstallning"})
    legend._text(top_g, 0, 6.0, f"Uppställning – {title}", 3.5, "bold")
    k = 1000.0 / SCALE  # metres -> mm on paper

    def col_width(c):
        ew = c["width"] * k
        if c["elevation"]:
            pts = np.array([p for seg in c["elevation"] for p in seg], dtype=float)
            ew = (pts.max(0)[0] - pts.min(0)[0]) * k
        return max(COL_W, ew + 12.0)  # room for the height dimension on the left

    bands, current, used = [], [], LABEL_W
    for c in cols:
        cw = col_width(c)
        if current and used + cw > BAND_W:
            bands.append(current)
            current, used = [], LABEL_W
        current.append((c, cw))
        used += cw
    if current:
        bands.append(current)
    y = 12.0
    width = 0.0
    for band in bands:
        g = ET.SubElement(top_g, "g")
        tallest = max((c["height"] for c, _w in band), default=0.0) * k
        base = y + 6.0 + tallest  # elevations stand on one line
        xs = []
        x = LABEL_W
        for c, cw in band:
            xs.append((x, cw))
            w = c["width"] * k
            lines = c["elevation"]
            if lines:
                pts = np.array([p for seg in lines for p in seg], dtype=float)
                lo = pts.min(0)
                ew, eh = (pts.max(0) - lo) * k
                left = x + (cw - ew) / 2 + 2.0
                _path(g, lines, left - lo[0] * k, base + lo[1] * k, k)
                w = ew
            else:
                left = x + (cw - w) / 2 + 2.0
                ET.SubElement(
                    g,
                    "rect",
                    x=f"{left:.2f}",
                    y=f"{base - c['height'] * k:.2f}",
                    width=f"{w:.2f}",
                    height=f"{c['height'] * k:.2f}",
                    style="fill:none;stroke:#000;stroke-width:0.18",
                )
            if c["width"]:
                _dim(g, left, base + 3.5, left + w, base + 3.5, c["values"]["Bredd"])
            if c["height"]:
                _dim(g, left - 2.5, base, left - 2.5, base - c["height"] * k, c["values"]["Höjd"], vertical=True)
            t = legend._text(g, x + cw / 2, base + 9.0, c["littera"], TEXT, "bold")
            t.set("text-anchor", "middle")
            plan = c["plan"]
            if plan:
                pts = np.array([p for seg in plan for p in seg], dtype=float)
                lo, hi = pts.min(0), pts.max(0)
                pw = (hi[0] - lo[0]) * k
                ph = (hi[1] - lo[1]) * k
                f = min(1.0, (cw - 4) / max(pw, 1e-6), 18.0 / max(ph, 1e-6))
                _path(g, plan, x + (cw - pw * f) / 2 - lo[0] * k * f, base + 12.0 + ph * f + lo[1] * k * f, k * f)
            x += cw
        right = x
        ty = base + 33.0
        for label in [r for r in ROWS if not (kind == "WINDOWS" and r == "H/V")]:  # windows have no hand
            texts = [_wrap(c["values"][label], int((cw - 2) / (0.55 * SMALL))) for c, cw in band]
            h = 3.2 * max(len(t) for t in texts) + 0.8
            legend._text(g, 0.5, ty + 2.6, label, SMALL, "bold")
            for (cx, _cw), t in zip(xs, texts):
                for j, line in enumerate(t):
                    legend._text(g, cx + 1.0, ty + 2.6 + 3.2 * j, line, SMALL)
            ET.SubElement(
                g,
                "line",
                x1="0",
                y1=f"{ty:.2f}",
                x2=f"{right:.2f}",
                y2=f"{ty:.2f}",
                style="stroke:#000;stroke-width:0.13",
            )
            ty += h
        ET.SubElement(
            g, "line", x1="0", y1=f"{ty:.2f}", x2=f"{right:.2f}", y2=f"{ty:.2f}", style="stroke:#000;stroke-width:0.25"
        )
        for cx in [cx for cx, _cw in xs] + [right]:
            ET.SubElement(
                g,
                "line",
                x1=f"{cx:.2f}",
                y1=f"{base + 31.0:.2f}",
                x2=f"{cx:.2f}",
                y2=f"{ty:.2f}",
                style="stroke:#000;stroke-width:0.13",
            )
        width = max(width, right)
        y = ty + 10.0
    root.set("width", f"{width:.1f}mm")
    root.set("height", f"{y:.1f}mm")
    root.set("viewBox", f"0 0 {width:.1f} {y:.1f}")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")


def build(ifc_file, kind: str, prefix_text: str = "") -> tuple[str, int]:
    cols = columns(ifc_file, kind, prefix_text)
    return svg(kind, cols, prefix_text), len(cols)
