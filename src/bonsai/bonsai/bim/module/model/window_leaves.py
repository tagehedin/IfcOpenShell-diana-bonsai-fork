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

"""Windows that open (fork, 2027-01-02): how each light of a parametric window opens, and to which side.

A light is one pane of the window with its sash. It is fixed or it opens, and then it has its hinges on one side. In a
plan the lights that are hung on a side are drawn as the office draws them: a dashed leaf, open 30 degrees, and a dashed
arc back to where it is closed. What is hung at the top or the bottom, or tilts, shows nothing in a plan.

Left and right
    As seen from outside, which is how one reads an elevation and how Bonsai's own window kinds count ("High Left"). In
    the file a window faces outwards along its own -Y and has its left end at x = 0. IFC says the same:
    SIDEHUNGLEFTHAND is a "panel that opens to the left when viewed from the outside", and its figures are "viewed from
    the outside (in direction of the positive y-axis)". So LEFT here is SIDEHUNGLEFTHAND there and has its hinges at the
    end nearest x = 0, whichever way the light opens. A door of the kind SINGLE_SWING_LEFT has them at the same end.

Inwards and outwards
    Inwards is towards +Y, as doors open. IFC has no word for it: there every light opens towards +Y. So it is only kept
    in the fork's own settings. Flip turns the whole window over, as it does a door.

Where it is stored
    In the window's BBIM_Window data: "lights", a word for each light in Bonsai's order (along the top from the left,
    then the next row), and "opens_outwards". For other programs also as one IfcWindowPanelProperties for each light on
    the window type (in IFC2X3 the window style), with its OperationType and PanelPosition.
    A window that has never been told how it opens has neither. It is drawn and read as fixed, and stays as it is: to
    write in the file that an old window can't be opened would be to claim what nobody has said.

Hinge side (H or V)
    As for doors: stand on the side the light opens towards. Hinges on your left: V (vänster), on your right: H (höger).
    So a light with its hinges on the left, seen from outside, is H when it opens inwards and V when it opens outwards.
    Only a window where one single light opens has a hand: with two nobody could tell which one is meant.

This module needs no Blender. The type that is hung the other way is found and made by door_hinge, as for doors."""

from __future__ import annotations

import json
import math
from typing import Any, NamedTuple

import ifcopenshell.api.owner
import ifcopenshell.api.pset
import ifcopenshell.guid
import ifcopenshell.util.element
from ifcopenshell.api.geometry.add_window_representation import DEFAULT_PANEL_SCHEMAS

PSET = "BBIM_Window"
LIGHTS, OUTWARDS = "lights", "opens_outwards"  # the names in the data
MOST = 3  # Bonsai's windows have at most three lights

KINDS = (  # key, name, about, what IFC calls it
    ("FIXED", "Fixed", "It can't be opened", "FIXEDCASEMENT"),
    ("LEFT", "Hinges Left", "Hinges on the left, seen from outside", "SIDEHUNGLEFTHAND"),
    ("RIGHT", "Hinges Right", "Hinges on the right, seen from outside", "SIDEHUNGRIGHTHAND"),
    ("TOP", "Top Hung", "Hinges at the top. Not drawn in plans", "TOPHUNG"),
    ("BOTTOM", "Bottom Hung", "Hinges at the bottom. Not drawn in plans", "BOTTOMHUNG"),
    ("TILT_LEFT", "Tilt and Turn, Left", "Tilts, and opens on hinges to the left. Not drawn in plans", "TILTANDTURNLEFTHAND"),
    ("TILT_RIGHT", "Tilt and Turn, Right", "Tilts, and opens on hinges to the right. Not drawn in plans", "TILTANDTURNRIGHTHAND"),
)  # fmt: skip
TO_IFC = {key: operation for key, _name, _about, operation in KINDS}
FROM_IFC = {operation: key for key, operation in TO_IFC.items()}
NAMES = {key: name for key, name, _about, _operation in KINDS}
OTHER_SIDE = {"LEFT": "RIGHT", "RIGHT": "LEFT", "TILT_LEFT": "TILT_RIGHT", "TILT_RIGHT": "TILT_LEFT"}
ON_THE_LEFT = ("LEFT", "TILT_LEFT")

# where each light is, in the same order as the lights; IfcWindowPanelPositionEnum has the same words
POSITIONS = {
    "SINGLE_PANEL": ("NOTDEFINED",),  # the only one there is
    "DOUBLE_PANEL_VERTICAL": ("LEFT", "RIGHT"),
    "DOUBLE_PANEL_HORIZONTAL": ("TOP", "BOTTOM"),
    "TRIPLE_PANEL_VERTICAL": ("LEFT", "MIDDLE", "RIGHT"),
    "TRIPLE_PANEL_HORIZONTAL": ("TOP", "MIDDLE", "BOTTOM"),
    "TRIPLE_PANEL_BOTTOM": ("LEFT", "RIGHT", "BOTTOM"),
    "TRIPLE_PANEL_TOP": ("TOP", "LEFT", "RIGHT"),
    "TRIPLE_PANEL_LEFT": ("LEFT", "TOP", "BOTTOM"),
    "TRIPLE_PANEL_RIGHT": ("TOP", "RIGHT", "BOTTOM"),
}

PRESETS = (  # key, name, about: what most windows are
    ("FIXED", "Fixed", "No part of the window can be opened"),
    ("LEFT", "Left", "What is on the left opens, with its hinges on the outer side. Seen from outside"),
    ("RIGHT", "Right", "What is on the right opens, with its hinges on the outer side. Seen from outside"),
    ("OUTER", "Both Outer Sides", "The window opens from the middle, with hinges on both outer sides"),
    ("EACH", "Each Light", "Choose for every light of the window by itself, also top hung and tilting ones"),
)

WAYS = (
    ("IN", "Inwards", "The lights that open do so into the building"),
    ("OUT", "Outwards", "The lights that open do so out of the building"),
)

ANGLE = math.radians(30)  # how far open it is drawn
# On paper at 1:50 a dash is 1.5 mm and a gap 0.75 mm. They are real pieces of line, in metres, so that the view, the
# PDF and the DXF show the same without knowing any kind of line
DASH, GAP = 0.075, 0.0375
SPECK = 0.01  # a last dash shorter than this would only be a dot


class Opening(NamedTuple):
    lights: tuple[str, ...]  # a key of KINDS for each
    outwards: bool = False

    @property
    def opens(self) -> bool:
        return any(light != "FIXED" for light in self.lights)


# --- which light is where ------------------------------------------------------------------------------------------


def grid(window_type: str) -> tuple[int, int]:
    """How many panes stand beside each other, and above each other, where there are most."""
    schema = DEFAULT_PANEL_SCHEMAS[window_type]
    return len(schema[0]), len(schema)


def count(window_type: str) -> int:
    return len(POSITIONS[window_type])


def light_names(window_type: str) -> tuple[str, ...]:
    """What the lights are called in the interface."""
    if count(window_type) == 1:
        return ("Light",)
    return tuple(f"{position.title()} Light" for position in POSITIONS[window_type])


def _columns(window_type: str) -> dict[int, tuple[int, int]]:
    """light: (its first column, its last)."""
    found: dict[int, tuple[int, int]] = {}
    for row in DEFAULT_PANEL_SCHEMAS[window_type]:
        for column, light in enumerate(row):
            first, last = found.get(light, (column, column))
            found[light] = min(first, column), max(last, column)
    return found


def has_two_sides(window_type: str) -> bool:
    """Are there lights beside each other, so that one can open to the left and another to the right?"""
    return len(DEFAULT_PANEL_SCHEMAS[window_type][0]) > 1


def preset(window_type: str, name: str) -> tuple[str, ...]:
    """The lights of this kind of window when the whole window is said to open so. Lights above each other on that side
    open alike. One that is as wide as the window, above or below narrower ones, stays fixed."""
    columns, lights = _columns(window_type), ["FIXED"] * count(window_type)
    last = len(DEFAULT_PANEL_SCHEMAS[window_type][0]) - 1
    for light, (start, end) in columns.items():
        if last and (start, end) == (0, last):
            continue
        if name in ("LEFT", "OUTER") and start == 0:
            lights[light] = "LEFT"
        elif name in ("RIGHT", "OUTER") and end == last:
            lights[light] = "RIGHT"
    return tuple(lights)


def preset_of(window_type: str, lights) -> str:
    names = ("FIXED", "LEFT", "RIGHT", *(("OUTER",) if has_two_sides(window_type) else ()))
    return next((name for name in names if preset(window_type, name) == tuple(lights)), "EACH")


# --- the stored settings -------------------------------------------------------------------------------------------


def read(data: dict) -> Opening | None:
    """From the window's stored data. None: nobody has said how it opens."""
    if LIGHTS not in data:
        return None
    number = count(data.get("window_type") or "SINGLE_PANEL")
    lights = [light if light in TO_IFC else "FIXED" for light in data[LIGHTS]]
    return Opening(tuple((lights + ["FIXED"] * number)[:number]), bool(data.get(OUTWARDS)))


def data_of(element_type) -> dict | None:
    """The settings of a parametric window; one that was never told how it opens is fixed."""
    text = ifcopenshell.util.element.get_pset(element_type, PSET, "Data") if element_type else None
    if not text:
        return None
    data = json.loads(text)
    opening = read(data) or Opening(("FIXED",) * count(data.get("window_type") or "SINGLE_PANEL"))
    return {**data, LIGHTS: list(opening.lights), OUTWARDS: opening.outwards and opening.opens}


def of(props) -> Opening | None:
    """From Bonsai's window settings in Blender. None: nobody has said how it opens."""
    if not props.opening_is_known:
        return None
    opening = Opening(
        tuple(getattr(props, f"light_{i}") for i in range(count(props.window_type))), props.opens == "OUT"
    )
    return opening if opening.opens else opening._replace(outwards=False)


def stored(props) -> dict[str, Any]:
    """The same, as it stands in the data."""
    opening = of(props)
    return {LIGHTS: list(opening.lights), OUTWARDS: opening.outwards} if opening else {}


def give(props, opening: Opening | None) -> None:
    """Bonsai's window settings in Blender get this opening."""
    lights = (*(opening.lights if opening else ()), *["FIXED"] * MOST)[:MOST]
    for i, light in enumerate(lights):
        setattr(props, f"light_{i}", light)
    props.opens = "OUT" if opening and opening.outwards else "IN"
    props.opening_is_known = opening is not None  # last: a light that is changed by hand makes it known


def take(props, kwargs: dict[str, Any]) -> None:
    """The opening in data that is on its way to Bonsai's window settings, where the rest are lengths."""
    give(props, read({"window_type": kwargs.get("window_type"), **kwargs}))
    kwargs.pop(LIGHTS, None)
    kwargs.pop(OUTWARDS, None)


def words(data: dict) -> str:
    """For the window's panel: "Left Light: Hinges Left, Right Light: Fixed, Inwards"."""
    opening = read(data)
    if opening is None or not opening.opens:
        return NAMES["FIXED"]
    names = light_names(data.get("window_type") or "SINGLE_PANEL")
    lights = [f"{name}: {NAMES[light]}" for name, light in zip(names, opening.lights)]
    return ", ".join((*(lights if len(lights) > 1 else [NAMES[opening.lights[0]]]), "Outwards" if opening.outwards else "Inwards"))  # fmt: skip


# --- the same window in a mirror -----------------------------------------------------------------------------------


def _other_type(window_type: str) -> str:
    return {"TRIPLE_PANEL_LEFT": "TRIPLE_PANEL_RIGHT", "TRIPLE_PANEL_RIGHT": "TRIPLE_PANEL_LEFT"}.get(
        window_type, window_type
    )


def _places(window_type: str) -> list[int]:
    """For each light, which one it is in the mirrored window."""
    rows, mirrored_rows = DEFAULT_PANEL_SCHEMAS[window_type], DEFAULT_PANEL_SCHEMAS[_other_type(window_type)]
    places = [0] * count(window_type)
    for row, other in zip(rows, mirrored_rows):
        for light, place in zip(row, reversed(other)):
            places[light] = place
    return places


def mirrored_lights(window_type: str, lights) -> tuple[str, tuple[str, ...]]:
    """(the kind of window, its lights) seen in a mirror."""
    out = ["FIXED"] * count(window_type)
    for light, place in zip(lights, _places(window_type)):
        out[place] = OTHER_SIDE.get(light, light)
    return _other_type(window_type), tuple(out)


def mirrored(data: dict) -> dict:
    """The settings of the same window seen in a mirror: its lights, and its posts where they are not in the middle."""
    window_type, width = data["window_type"], data["overall_width"]
    out = {**data, "lining_properties": {**data["lining_properties"]}, "panel_properties": {**data["panel_properties"]}}
    out["window_type"], lights = mirrored_lights(window_type, data[LIGHTS])
    out[LIGHTS] = list(lights)
    posts = ["first_mullion_offset", "second_mullion_offset"][: len(DEFAULT_PANEL_SCHEMAS[window_type][0]) - 1]
    if all(post in data["lining_properties"] for post in posts):
        for post, other in zip(posts, reversed(posts)):
            out["lining_properties"][post] = round(width - data["lining_properties"][other], 6)
    for name, values in data["panel_properties"].items():
        if isinstance(values, list) and len(values) >= count(window_type):
            out["panel_properties"][name] = list(values)
            for light, place in enumerate(_places(window_type)):
                out["panel_properties"][name][place] = values[light]
    return out


# --- standard IFC --------------------------------------------------------------------------------------------------


def store(element, opening: Opening | None, window_type: str, depths=(), thicknesses=()) -> None:
    """One IfcWindowPanelProperties for each light, on the type: IFC allows them nowhere else, so a window without a
    type only has its settings. Lengths in the file's unit. An opening that is not known leaves what there is alone."""
    element_type = element if element.is_a("IfcTypeObject") else ifcopenshell.util.element.get_type(element)
    if opening is None or element_type is None or element_type.is_a() not in ("IfcWindowType", "IfcWindowStyle"):
        return
    file = element_type.file
    if element_type.is_a("IfcWindowStyle"):  # the position of a light says nothing without the kind of window
        element_type.OperationType = window_type
    old = [p for p in element_type.HasPropertySets or () if p.is_a("IfcWindowPanelProperties")]
    if shared := [p for p in old if file.get_total_inverses(p) > 1]:  # another type has them too, and keeps them
        element_type.HasPropertySets = [p for p in element_type.HasPropertySets if p not in shared] or None
        old = [p for p in old if p not in shared]
    for panel in old[len(opening.lights) :]:
        ifcopenshell.api.pset.remove_pset(file, product=element_type, pset=panel)
    for i, (light, position) in enumerate(zip(opening.lights, POSITIONS[window_type])):
        if i < len(old):
            panel = old[i]
        else:
            panel = file.create_entity(
                "IfcWindowPanelProperties",
                GlobalId=ifcopenshell.guid.new(),
                OwnerHistory=ifcopenshell.api.owner.create_owner_history(file),
                OperationType=TO_IFC[light],
                PanelPosition=position,
            )
            element_type.HasPropertySets = (*(element_type.HasPropertySets or ()), panel)
        # project data, so in Swedish like "Karm", the name of the frame's properties
        panel.Name = f"Båge {i + 1}" if len(opening.lights) > 1 else "Båge"
        panel.OperationType, panel.PanelPosition = TO_IFC[light], position
        panel.FrameDepth = float(depths[i]) if i < len(depths) and depths[i] > 0 else None
        panel.FrameThickness = float(thicknesses[i]) if i < len(thicknesses) and thicknesses[i] > 0 else None


def opening_of(window) -> Opening | None:
    """How a window opens, from its type: what the fork stored, else what another program wrote in the standard way.
    None when the file does not say."""
    element_type = ifcopenshell.util.element.get_type(window) or window
    if text := ifcopenshell.util.element.get_pset(element_type, PSET, "Data"):
        return read(json.loads(text))
    panels = [p for p in getattr(element_type, "HasPropertySets", None) or () if p.is_a("IfcWindowPanelProperties")]
    operations = [p.OperationType for p in panels]
    if not operations or "NOTDEFINED" in operations:
        return None
    return Opening(tuple(FROM_IFC.get(operation, "OTHER") for operation in operations))


def hand(window, side: str | None = None) -> str | None:
    """H or V of a window where one single light opens and has its hinges on a side, else None.

    side: as for rooms.door_core.door_hand. The project's rule for which side the hand of a door is read from holds for
    windows too: one drawing can't have two."""
    from bonsai.bim.module.rooms import door_core

    opening = opening_of(window)
    opened = [light for light in opening.lights if light != "FIXED"] if opening else []
    if len(opened) != 1 or opened[0] not in OTHER_SIDE:
        return None
    x, y = door_core.world_axes(window)
    if x is None:
        return None
    swing = "SINGLE_SWING_LEFT" if opened[0] in ON_THE_LEFT else "SINGLE_SWING_RIGHT"
    seen = door_core.hand_from_axes(x, -y if opening.outwards else y, swing)
    return door_core.seen_from(side or door_core.hand_side(window.file), seen)


# --- the plan symbol -----------------------------------------------------------------------------------------------


def _dashes(length: float, dash: float, gap: float, speck: float) -> list[tuple[float, float]]:
    """(from, to) of every dash along a line. It starts with a whole one; the last one is what is left."""
    found, at = [], 0.0
    while length - at > speck:
        found.append((at, min(at + dash, length)))
        at += dash + gap
    return found


def swing(hinge: tuple[float, float], length: float, to_right: bool, up: bool, unit: float) -> list[list[tuple]]:
    """The dashes of one leaf that stands open, and of the arc from its tip to where it is closed."""
    sx, sy = (1 if to_right else -1), (1 if up else -1)
    dash, gap, speck = DASH / unit, GAP / unit, SPECK / unit

    def at(distance: float, angle: float) -> tuple[float, float]:
        return hinge[0] + sx * distance * math.cos(angle), hinge[1] + sy * distance * math.sin(angle)

    lines = [[at(a, ANGLE), at(b, ANGLE)] for a, b in _dashes(length, dash, gap, speck)]
    for a, b in _dashes(length * ANGLE, dash, gap, speck):
        # bent in its middle: on paper that is the true arc to about 0.01 mm, and a line in IFC2X3 can hold no arc
        lines.append([at(length, ANGLE - s / length) for s in (a, (a + b) / 2, b)])
    return lines


def plan_lines(
    opening: Opening | None,
    window_type: str,
    width: float,
    jamb: float,
    posts: list[tuple[float, float]],
    y0: float,
    y1: float,
    unit: float,
) -> list[list[tuple]]:
    """What a plan shows of the lights that open, in the file's unit. posts: (x0, x1) of each post from the left; y0, y1:
    the outer and the inner face of the frame. The leaf goes from the one side of its light to the other, and hangs on
    the face of the frame on the side it opens towards. Lights above each other that open alike are drawn once."""
    if opening is None:
        return []
    last = len(DEFAULT_PANEL_SCHEMAS[window_type][0]) - 1
    lines, drawn = [], set()
    for light, (start, end) in _columns(window_type).items():
        hung = opening.lights[light]
        left = posts[start - 1][1] if start else jamb
        right = posts[end][0] if end < last else width - jamb
        if hung not in ("LEFT", "RIGHT") or right <= left or (start, end, hung) in drawn:
            continue
        drawn.add((start, end, hung))
        hinge = (left if hung == "LEFT" else right, y0 if opening.outwards else y1)
        lines += swing(hinge, right - left, hung == "LEFT", not opening.outwards, unit)
    return lines
