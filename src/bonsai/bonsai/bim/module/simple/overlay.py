# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2020, 2021 Dion Moult <dion@thinkmoult.com>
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

"""What is drawn over the 3D view. One gizmo holds it all: Blender then sends it the mouse only where it has a button,
and everything else in the view works as usual. While something is being drawn it steps aside, so that a click meant
for the building can never land on a button."""

import math
import time

import blf
import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector
from mathutils.geometry import tessellate_polygon

import bonsai.tool as tool
from bonsai.bim.module.draw_dimension import lock_view, values
from bonsai.bim.module.frame import operator as frame_operator
from bonsai.bim.module.painted_view import frame
from bonsai.bim.module.project import hidden_list
from bonsai.bim.module.railing import builder as railings
from bonsai.bim.module.town import reach

from . import (
    analysis_menu,
    answers,
    block_card,
    build,
    build_here,
    card,
    clash_menu,
    drawing_menu,
    explore_menu,
    find,
    flat_view,
    issues,
    keys,
    links,
    log,
    menus,
    modes,
    more,
    new_opening,
    new_profile,
    new_type,
    next_values,
    notes,
    palette,
    pieces,
    storey_edit,
    storeys,
    tab_through,
    welcome,
)

CARD = (0.13, 0.14, 0.15, 0.94)
HOVER = (0.27, 0.29, 0.31, 1.0)
HOVER_LESS = (0.19, 0.205, 0.22, 1.0)
TEXT = (0.93, 0.94, 0.93, 1.0)
DIM = (0.68, 0.71, 0.72, 1.0)
OFF = (0.42, 0.44, 0.45, 1.0)  # can be pressed, and says what is missing
LIGHT = (0.93, 0.94, 0.93, 1.0)
DARK = (0.0, 0.0, 0.0, 1.0)
HOT = (0.95, 0.31, 0.12, 1.0)
DRAWING = ("draw", "place", "polyline", "occurrence", "measure", "dimension", "add_opening", "move_pattern",
           "laser", "create_clipping", "slide_filling", "cut_hole", "crop_view", "simple_pick", "dim_tool", "xyz_tool", "z_tool", "block_origin")  # fmt: skip

_buttons: dict[int, list[tuple]] = {}  # region: (x0, y0, x1, y1, action)
_hover: tuple | None = None
_pressed: tuple = (None, 0.0)  # the button that was pressed last, and when
_first_row: dict[int, int] = {}  # ifc file: the uppermost storey shown in a ladder that does not fit


def forget() -> None:
    global _hover, _at, choosing_more
    _buttons.clear()
    _batches.clear()
    _icons.clear()
    _mouse.clear()
    choosing_more = False
    _at = ((), None)
    _first_row.clear()
    _hover = None
    card.forget()
    menus.forget()
    issues.forget()
    links.forget()
    notes.forget()
    answers.forget()


def over(region, x: float, y: float) -> bool:
    """Is there something of Simple here?"""
    found = _buttons.get(region.as_pointer(), ())  # the names of grid axes can be clicked, but hide nothing
    return any(x0 <= x <= x1 and y0 <= y <= y1 for x0, y0, x1, y1, a in found if a[0] != "axis")


def action_at(context, event) -> tuple | None:
    """The button under the pointer."""
    found = None
    for x0, y0, x1, y1, action in _buttons.get(context.region.as_pointer(), ()) if context.region else ():
        if x0 <= event.mouse_region_x <= x1 and y0 <= event.mouse_region_y <= y1:
            found = action  # the last one lies on top
    return found


MAKES = {
    *new_type.KINDS,
    *new_opening.PSETS,
    *new_profile.THINGS,
    "RAILING",
    "COVERING",
}  # these have a window of their own for new types


def make_type(thing: str, type_id: int = 0) -> None:
    """New type, or change this one."""
    if thing == "RAILING" and (not type_id or railings.design_of(tool.Ifc.get().by_id(type_id))):
        bpy.ops.bim.fork_railing_type("INVOKE_DEFAULT", type_id=type_id)
    elif thing == "COVERING" and not type_id:  # tiles are made where they are laid
        if bpy.ops.bim.fork_floor_area.poll():
            bpy.ops.bim.fork_floor_area("INVOKE_DEFAULT", finish="NEW")
        else:
            bpy.ops.bim.launch_type_manager("INVOKE_DEFAULT")
    elif thing in new_profile.THINGS and (not type_id or new_profile.has_profile(tool.Ifc.get().by_id(type_id))):
        bpy.ops.bim.fork_simple_new_profile("INVOKE_DEFAULT", thing=thing, type_id=type_id)
    else:
        bpy.ops.bim.fork_simple_new_type("INVOKE_DEFAULT", thing=thing, type_id=type_id)


def is_drawing(context) -> bool:
    """Is one of Bonsai's drawing tools waiting for points?"""
    running = getattr(context.window, "modal_operators", ())
    names = [o.bl_idname.lower() for o in running]
    return any(n.startswith("bim_ot_") and any(w in n for w in DRAWING) for n in names)


# --- shapes ----------------------------------------------------------------------------------------------------


_shader = None
_VERTEX = "void main(){ at = pos; a = ends.xy; b = ends.zw; r = shape; gl_Position = ModelViewProjectionMatrix * vec4(pos, 0.0, 1.0); }"
_FRAGMENT = """
void main(){
  float d;
  if (r.y > 1.5) {  /* a ring around a, as large as b is far away, r.x wide on each side */
    d = abs(length(at - a) - length(b - a)) - r.x;
  } else if (r.y > 0.5) {  /* a line from a to b, r.x wide on each side */
    vec2 l = b - a, p = at - a;
    d = length(p - l * clamp(dot(p, l) / max(dot(l, l), 1e-6), 0.0, 1.0)) - r.x;
  } else {  /* a card with the corners a and b, rounded by r.x */
    vec2 q = abs(at - (a + b) * 0.5) - (b - a) * 0.5 + r.x;
    d = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - r.x;
  }
  float cover = clamp(0.5 - d, 0.0, 1.0);
  if (cover <= 0.0) discard;
  colour = vec4(paint.rgb, paint.a * cover);
}"""


def _shapes():
    """One shader for cards and lines: every shape is a single triangle, so there are no seams, and has soft edges."""
    global _shader
    if _shader is None:
        info, out = gpu.types.GPUShaderCreateInfo(), gpu.types.GPUStageInterfaceInfo("fork_simple_interface")
        for kind, name in (("VEC2", "at"), ("VEC2", "a"), ("VEC2", "b"), ("VEC2", "r")):
            out.smooth(kind, name)
        info.push_constant("MAT4", "ModelViewProjectionMatrix")
        info.push_constant("VEC4", "paint")
        for i, (kind, name) in enumerate((("VEC2", "pos"), ("VEC4", "ends"), ("VEC2", "shape"))):
            info.vertex_in(i, kind, name)
        info.vertex_out(out)
        info.fragment_out(0, "VEC4", "colour")
        info.vertex_source(_VERTEX)
        info.fragment_source(_FRAGMENT)
        _shader = gpu.shader.create_from_info(info)
    return _shader


_batches: dict = {}  # what was drawn last: most of it is the same in the next picture
_icons: dict = {}  # (lines, place, size, filled): (its shapes, its surface)
MOST = 600


def _paint(shapes, colour) -> None:
    """shapes: (x0, y0, x1, y1, radius, 0 a card, 1 a line, 2 a ring around the first point through the second)"""
    if (batch := _batches.get(key := tuple(shapes))) is None:
        batch = _batches[key] = _batch_of(shapes)
        while len(_batches) > MOST:
            del _batches[next(iter(_batches))]  # the oldest
    gpu.state.blend_set("ALPHA")  # writing a text turns it off, and then all that is drawn after it has rough edges
    shader = _shapes()
    shader.bind()
    shader.uniform_float(
        "ModelViewProjectionMatrix", gpu.matrix.get_projection_matrix() @ gpu.matrix.get_model_view_matrix()
    )
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in colour[:3]]
    shader.uniform_float("paint", (*linear, colour[3]))  # as Blender's own shaders do
    batch.draw(shader)


def _batch_of(shapes):
    pos, ends, kinds = [], [], []
    for x0, y0, x1, y1, radius, kind in shapes:
        out = radius + 1 if kind else 1
        if kind == 2:
            out += math.hypot(x1 - x0, y1 - y0)
        left, low = min(x0, x1) - out, min(y0, y1) - out
        w, h = abs(x1 - x0) + 2 * out, abs(y1 - y0) + 2 * out
        pos += [(left, low), (left + 2 * w, low), (left, low + 2 * h)]  # covers the whole rectangle
        ends += [(x0, y0, x1, y1)] * 3
        kinds += [(radius, float(kind))] * 3
    return batch_for_shader(_shapes(), "TRIS", {"pos": pos, "ends": ends, "shape": kinds})


def _card(x0, y0, x1, y1, colour, radius) -> None:
    _paint([(round(x0), round(y0), round(x1), round(y1), radius, 0)], colour)


def _on_pixels(lines, x: float, y: float, k: float) -> list[list[tuple[float, float]]]:
    """Upright and level lines lie in the middle of a row of pixels, so they are sharp. Slanting ones stay as they are:
    moved to whole pixels, point by point, they get kinks."""
    out = []
    for line in lines:
        upright, level = set(), set()
        for i, ((ax, ay), (bx, by)) in enumerate(zip(line, line[1:])):
            if ax == bx:
                upright |= {i, i + 1}
            if ay == by:
                level |= {i, i + 1}
        if line[0] == line[-1]:  # closed: the first point is the last one
            for found in (upright, level):
                if found & {0, len(line) - 1}:
                    found |= {0, len(line) - 1}
        points = []
        for i, (px, py) in enumerate(line):
            at_x, at_y = x + px * k, y - py * k
            points.append(
                (math.floor(at_x) + 0.5 if i in upright else at_x, math.floor(at_y) + 0.5 if i in level else at_y)
            )
        out.append(points)
    return out


def _icon(lines, x, y, size, colour, filled: bool = False) -> None:
    """x, y: the upper left corner. A line of two points of which the second is a number is a ring: ((x, y), radius).
    filled: closed lines get a faint surface, which gives a small picture its shape."""
    key = (tuple(tuple(line) for line in lines), round(x), round(y), size, filled)
    if (kept := _icons.get(key)) is None:
        kept = _icons[key] = _icon_shapes(lines, round(x), round(y), size, filled)
        while len(_icons) > MOST:
            del _icons[next(iter(_icons))]
    shapes, surface = kept
    if surface is not None:
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        gpu.state.blend_set("ALPHA")
        shader.bind()
        shader.uniform_float("color", (*colour[:3], colour[3] * 0.12))
        surface.draw(shader)
    _paint(shapes, colour)


def _icon_shapes(lines, x: int, y: int, size: float, filled: bool) -> tuple:
    k, half, surface = size / 24, max(0.6, size / 36), None
    rings = [r for r in lines if not isinstance(r[1], tuple)]
    drawn = _on_pixels([line for line in lines if isinstance(line[1], tuple)], x, y, k)
    if filled:
        corners = []
        for line in drawn:
            if len(line) > 3 and line[0] == line[-1]:
                flat = [(px, py, 0.0) for px, py in line[:-1]]
                corners += [line[i] for triangle in tessellate_polygon([flat]) for i in triangle]
        if corners:
            shader = gpu.shader.from_builtin("UNIFORM_COLOR")
            surface = batch_for_shader(shader, "TRIS", {"pos": corners})
    shapes = [(*a, *b, half, 1) for line in drawn for a, b in zip(line, line[1:])]
    shapes += [(x + cx * k, y - cy * k, x + (cx + radius) * k, y - cy * k, half, 2) for (cx, cy), radius in rings]
    return shapes, surface


def _width(text: str, size: float) -> float:
    blf.size(0, size)
    return blf.dimensions(0, text)[0]


def _write(text: str, x, y, size, colour) -> None:
    blf.size(0, size)
    blf.color(0, *colour)
    blf.position(0, x, y, 0)
    blf.draw(0, text)


def _short(text: str, size: float, most: float) -> str:
    if _width(text, size) <= most:
        return text
    while text and _width(text + "...", size) > most:
        text = text[:-1]
    return text + "..."


# --- the parts -------------------------------------------------------------------------------------------------


class _Sheet:
    """Collects the buttons while the parts are drawn."""

    def __init__(self, context):
        self.region, self.u = context.region, context.preferences.system.ui_scale
        left, right, top, bottom = 0, self.region.width, self.region.height, 0
        for r in context.area.regions:  # Blender lays its own bars over the view
            if r.width <= 1 or r.height <= 1:
                continue
            if r.type == "TOOLS":
                left = max(left, r.x + r.width - self.region.x)
            elif r.type == "UI":
                right = min(right, r.x - self.region.x)
            elif r.type in ("HEADER", "TOOL_HEADER") and r.y - self.region.y > self.region.height / 2:
                top = min(top, r.y - self.region.y)
            elif r.type in ("HEADER", "TOOL_HEADER", "ASSET_SHELF", "ASSET_SHELF_HEADER"):
                bottom = max(bottom, r.y + r.height - self.region.y)
        self.left, self.right, self.top, self.bottom = left, right, top, bottom
        self.buttons = []
        self.files = 0  # how high the list of clash files at the left is

    def button(self, x0, y0, x1, y1, action, back=None) -> None:
        self.buttons.append((x0, y0, x1, y1, action))
        if back or _hover == action:
            _card(x0, y0, x1, y1, back or HOVER, 5 * self.u)


def _draw_modes(s: _Sheet, now: str, context) -> None:
    u, size = s.u, 12 * s.u
    widths = [_width(name, size) + 24 * u for name in modes.MODES.values()]
    total = sum(widths)
    x = (
        context.window.width / 2 - s.region.x - total / 2
    )  # over the middle of the window: in the same place in every mode
    x = max(s.left + 8 * u, min(x, s.right - total - 8 * u))
    y1 = s.top - 10 * u
    y0 = y1 - 28 * u
    _card(x - 3 * u, y0 - 3 * u, x + total + 3 * u, y1 + 3 * u, CARD, 8 * u)
    for (mode, name), w in zip(modes.MODES.items(), widths):
        s.button(x, y0, x + w, y1, ("mode", mode), LIGHT if mode == now else None)
        _write(name, x + 12 * u, y0 + 9 * u, size, DARK if mode == now else TEXT)
        x += w
    _draw_find(s, context, x + 11 * u, y0, y1)


SEARCH = [((10, 10), 6.5), [(14.8, 14.8), (20.5, 20.5)]]


def _beside_the_axes(s: _Sheet, context) -> float:
    """How far to the right there is room, left of Blender's axes."""
    x1 = s.right - 11 * s.u
    view, space = context.preferences.view, context.space_data
    if space.show_gizmo and space.show_gizmo_navigate and view.mini_axis_type != "NONE":
        x1 -= ((view.gizmo_size_navigate_v3d if view.mini_axis_type == "GIZMO" else 60) + 14) * s.u
    return x1


def _under_the_axes(s: _Sheet, context) -> tuple[float, float]:
    """The right and upper edge of a window in the corner: beside Blender's zoom, pan and camera buttons, below its
    axes and Do Anything. So it covers as little of the model as it can."""
    view, space = context.preferences.view, context.space_data
    right, down = 14, 90  # below the button for 2D
    if space.show_gizmo and space.show_gizmo_navigate:
        if view.show_navigate_ui:
            right = 47
        if view.mini_axis_type != "NONE":
            down = max(down, (view.gizmo_size_navigate_v3d if view.mini_axis_type == "GIZMO" else 60) + 18)
    return s.right - right * s.u, s.top - down * s.u


def _draw_find(s: _Sheet, context, least: float, y0: float, y1: float) -> None:
    """Do Anything in the upper right corner; only the glass where the view is narrow."""
    if tool.Ifc.get() is None:
        return
    u, size = s.u, 12 * s.u
    name, key = "Do Anything", "Ctrl F"
    x1 = _beside_the_axes(s, context)
    wide = _width(name, size) + _width(key, size) + 50 * u
    if x1 - wide < least:
        name, key, wide = "", "", 30 * u
    x0 = x1 - wide
    if x0 < least:
        return
    _card(x0 - 3 * u, y0 - 3 * u, x1 + 3 * u, y1 + 3 * u, CARD, 8 * u)
    s.button(x0, y0, x1, y1, ("find",))
    _icon(SEARCH, x0 + 7 * u, y1 - 6 * u, 16 * u, TEXT)
    if name:
        _write(name, x0 + 30 * u, y0 + 9 * u, size, TEXT)
        _write(key, x1 - 8 * u - _width(key, size), y0 + 9 * u, size, DIM)
    if flat_view.offered(context):
        flat_view.draw(s, context, x1, y0 - 9 * u)
    if words := block_card.finish_words():
        wide, top = _width(words, 11 * u) + 20 * u, y0 - (44 if flat_view.offered(context) else 9) * u
        _card(x1 - wide - 3 * u, top - 29 * u, x1 + 3 * u, top + 3 * u, CARD, 8 * u)
        s.button(x1 - wide, top - 26 * u, x1, top, ("finish_block",), HOT)
        _write(words, x1 - wide + 10 * u, top - 17 * u, 11 * u, DARK)
    elif frame_operator.alone(context):  # the way back when only the frames are seen
        words = "Show Building"
        wide, top = _width(words, 11 * u) + 20 * u, y0 - (44 if flat_view.offered(context) else 9) * u
        _card(x1 - wide - 3 * u, top - 29 * u, x1 + 3 * u, top + 3 * u, CARD, 8 * u)
        s.button(x1 - wide, top - 26 * u, x1, top, ("frames",), HOT)
        _write(words, x1 - wide + 10 * u, top - 17 * u, 11 * u, DARK)


def _draw_found(s: _Sheet) -> None:
    """The box of Do Anything: what is typed, and what that finds."""
    u, size, small, line = s.u, 13 * s.u, 11 * s.u, 28 * s.u
    wide = min(460 * u, s.right - s.left - 24 * u)
    x0 = (s.left + s.right - wide) / 2
    x1, y1 = x0 + wide, s.top - 56 * u
    y0 = y1 - 38 * u - line * len(find.found) - (8 * u if find.found else 0)
    s.buttons.clear()  # nothing else can be pressed meanwhile
    s.buttons.append((x0, y0, x1, y1, ("found", -1)))
    _card(x0, y0, x1, y1, (*CARD[:3], 1.0), 8 * u)
    _icon(SEARCH, x0 + 11 * u, y1 - 11 * u, 16 * u, DIM)
    words = find.text + "|"
    while len(words) > 2 and _width(words, size) > wide - 50 * u:
        words = words[1:]
    _write(words, x0 + 36 * u, y1 - 24 * u, size, TEXT)
    if not find.text:
        _write("Type what you want to do", x0 + 44 * u, y1 - 24 * u, size, OFF)
    y = y1 - 38 * u
    for i, entry in enumerate(find.found):
        y -= line
        on = i == find.marked
        s.buttons.append((x0 + 4 * u, y, x1 - 4 * u, y + line, ("found", i)))
        if on:
            _card(x0 + 4 * u, y, x1 - 4 * u, y + line, LIGHT, 5 * u)
        right = x1 - 12 * u
        if entry.key:
            right -= _width(entry.key, small)
            _write(entry.key, right, y + 9 * u, small, DARK if on else DIM)
            right -= 14 * u
        note = _short(entry.note, small, wide * 0.45)
        right -= _width(note, small)
        _write(note, right, y + 9 * u, small, OFF if on else DIM)
        _write(_short(entry.name, size, right - x0 - 24 * u), x0 + 12 * u, y + 9 * u, size, DARK if on else TEXT)


def _draw_welcome(s: _Sheet) -> None:
    u, size, small, line = s.u, 13 * s.u, 11 * s.u, 30 * s.u
    files = welcome.recent()
    wide = 340 * u
    tall = 58 * u + (len(files) * line + 26 * u if files else 0)
    x0 = (s.left + s.right - wide) / 2
    y1 = (s.top + s.bottom + tall) / 2
    _card(x0, y1 - tall, x0 + wide, y1, CARD, 9 * u)
    half = (wide - 24 * u) / 2
    for i, (key, name) in enumerate((("NEW", "New Project"), ("OPEN", "Open IFC"))):
        bx, by = x0 + 8 * u + i * (half + 8 * u), y1 - 48 * u
        s.button(bx, by, bx + half, by + 40 * u, ("welcome", key, ""), HOT if key == "NEW" else HOVER_LESS)
        _write(name, bx + (half - _width(name, size)) / 2, by + 15 * u, size, TEXT)
    y = y1 - 76 * u
    if files:
        _write("Recent", x0 + 14 * u, y + 6 * u, small, DIM)
    for path in files:
        y -= line
        s.button(x0 + 8 * u, y, x0 + wide - 8 * u, y + line, ("welcome", "RECENT", path))
        folder, name = path.replace("\\", "/").rpartition("/")[::2]
        _write(_short(name, size, wide * 0.55), x0 + 14 * u, y + 10 * u, size, TEXT)
        where = _short(folder.rpartition("/")[2], small, wide * 0.32)
        _write(where, x0 + wide - 14 * u - _width(where, small), y + 10 * u, small, DIM)


PLUS = [[(12, 5), (12, 19)], [(5, 12), (19, 12)]]
MINUS = [[(5, 12), (19, 12)]]
TWO_STOREYS = [  # one floor, and the same floor again above it
    [(4, 15), (16, 15), (20, 20), (8, 20), (4, 15)],
    [(4, 4), (16, 4), (20, 9), (8, 9), (4, 4)],
    [(12, 11.5), (12, 13.5)],
]
PADLOCK = [[(5, 11), (19, 11), (19, 21), (5, 21), (5, 11)]]
OPEN = PADLOCK + [[(8, 11), (8, 6), (10, 3), (14, 3), (16, 6), (16, 7)]]
SHUT = PADLOCK + [[(8, 11), (8, 6), (10, 3), (14, 3), (16, 6), (16, 11)]]


def _typed(s: _Sheet, x: float, y: float, right: float, size: float) -> None:
    """What is being typed in the ladder; the end of it when it is long."""
    words, u = storey_edit.text + ("" if storey_edit.fresh else "|"), s.u
    while len(words) > 2 and _width(words, size) > right - x - 4 * u:
        words = words[1:]
    _card(x - 4 * u, y - 4 * u, right, y + size, HOT if storey_edit.wrong else DARK, 3 * u)
    if storey_edit.fresh:  # marked: the first key takes its place
        _card(x - 2 * u, y - 3 * u, x + _width(words, size) + 2 * u, y + size - u, HOT, 1 * u)
    _write(words, x, y, size, TEXT)


EYE = [
    [(2, 12), (7, 7), (12, 5), (17, 7), (22, 12), (17, 17), (12, 19), (7, 17), (2, 12)],
    [(12, 9), (15, 12), (12, 15), (9, 12), (12, 9)],
]
BOX = [
    [(12, 3), (20, 7), (20, 17), (12, 21), (4, 17), (4, 7), (12, 3)],
    [(4, 7), (12, 11), (20, 7)],
    [(12, 11), (12, 21)],
]
CROSSED = [[(3, 21), (21, 3)]]


def _draw_clash_files(s: _Sheet) -> None:
    """The files of the clash set: an eye for the whole linked model, as in the Outliner, and at the right two switches,
    for its clashes and for its own coloured objects. It takes the lower part of the left side; the storeys are laid out in what is left above it."""
    groups = clash_menu.file_rows()
    if not groups:
        return
    u, size, high = s.u, 11 * s.u, 24 * s.u
    rows = [(i == 0, name, *group) for group in groups for i, name in enumerate(group[1])]
    fit = max(3, int((s.top - s.bottom - 190 * u) * 0.45 // high))
    first = max(0, min(_first_row.get("files", 0), len(rows) - fit))
    _first_row["files"] = first
    shown = rows[first : first + fit]
    more = 18 * u if len(rows) > fit else 0
    wide = min(284 * u, max(_width(r[1][0], size) for r in rows) + 106 * u)
    tall = 26 * u + len(shown) * high + 2 * more
    x0, y = s.left + 12 * u, s.bottom + 84 * u + tall
    _card(x0 - 3 * u, y - tall - 3 * u, x0 + wide + 3 * u, y + 3 * u, CARD, 8 * u)
    s.button(x0, y - tall, x0 + wide, y, ("nothing",), CARD)
    _write("Files", x0 + 10 * u, y - 17 * u, size, DIM)
    y -= 26 * u
    if more:
        if first:
            s.button(x0, y - more, x0 + wide, y, ("scroll_files", -1))
            _write(f"{first} more above", x0 + 10 * u, y - 13 * u, 10 * u, DIM)
        y -= more
    for i, (leads, (name, path), group, _names, colour, clashes, objects) in enumerate(shown):
        there = clash_menu.is_file_shown(path)
        if there is not None:
            s.button(x0 + 4 * u, y - 23 * u, x0 + 26 * u, y - 1 * u, ("link_eye", path))
            _icon(EYE if there else EYE + CROSSED, x0 + 7.5 * u, y - 4.5 * u, 15 * u, TEXT if there else DIM)
        if leads or i == 0:  # the files of a group share their switches
            _card(
                x0 + 32 * u, y - 17 * u, x0 + 42 * u, y - 7 * u, (*colour, 1.0 if clashes and objects else 0.35), 2 * u
            )
            for place, (what, mark, on) in enumerate((("CLASHES", EYE, clashes), ("OBJECTS", BOX, objects))):
                action, left = ("clash_file", group, what), x0 + wide - (48 - 23 * place) * u
                s.button(left, y - 23 * u, left + 22 * u, y - 1 * u, action)
                _icon(mark if on else mark + CROSSED, left + 3.5 * u, y - 4.5 * u, 15 * u, TEXT if on else DIM)
        _write(_short(name, size, wide - 102 * u), x0 + 49 * u, y - 16 * u, size, DIM if there is False else TEXT)
        y -= high
    if more and first + fit < len(rows):
        s.button(x0, y - more, x0 + wide, y, ("scroll_files", 1))
        _write(f"{len(rows) - first - fit} more below", x0 + 10 * u, y - 13 * u, 10 * u, DIM)
    s.files = tall + 14 * u


def _draw_ladder(s: _Sheet, scene, rows) -> None:
    if not rows:
        return
    u, size, small, high = s.u, 12 * s.u, 10 * s.u, 38 * s.u
    wide = min(190 * u, max([_width(r[1], size) for r in rows] + [_width("Whole Building", size) + 36 * u]) + 44 * u)
    under = s.bottom + s.files  # above the clash files
    room = s.top - under - 190 * u
    fit = max(3, int((room - 60 * u) // high))
    key = id(tool.Ifc.get())
    first = 0
    if len(rows) > fit:
        first = _first_row.get(key)
        if first is None:  # around the storey that is drawn on
            first = next((i for i, r in enumerate(rows) if r[3]), 0) - fit // 2
        first = _first_row[key] = max(0, min(first, len(rows) - fit))
    shown = rows[first : first + fit]
    more = 18 * u if len(rows) > fit else 0
    tall = 28 * u + len(shown) * high + 2 * more
    x0, y = s.left + 12 * u, (s.top + s.bottom + tall) / 2
    if s.files:
        y = max(y, under + 84 * u + tall)
    _card(x0 - 3 * u, y - tall - 3 * u, x0 + wide + 3 * u, y + 3 * u, CARD, 8 * u)
    everything = all(r[4] for r in rows)
    s.button(x0, y - 26 * u, x0 + wide, y, ("storey", 0, "ALL"))
    _write("Whole Building", x0 + 10 * u, y - 17 * u, size, TEXT if everything else DIM)
    locked = storey_edit.is_locked(scene)
    small_buttons = [(("lock",), SHUT if locked else OPEN)] + ([] if locked else [(("add_storey",), PLUS)])
    if not locked and len(rows) > 1 and any(r[3] for r in rows):
        small_buttons.append((("remove_storey",), MINUS))
    for i, (action, mark) in enumerate(small_buttons):
        right = x0 + wide - 2 * u - i * 22 * u
        s.button(right - 21 * u, y - 24 * u, right, y - 2 * u, action)
        _icon(mark, right - 18 * u, y - 5 * u, 15 * u, TEXT if _hover == action else DIM)
    y -= 28 * u
    if more:
        if first:
            s.button(x0, y - more, x0 + wide, y, ("scroll", -1))
            _write(f"{first} more above", x0 + 10 * u, y - 13 * u, small, DIM)
        y -= more
    for storey, name, height, active, visible in shown:
        only = ("storey", storey, "ONLY")
        s.button(x0, y - high + 2 * u, x0 + wide, y, ("storey", storey, "HERE"), LIGHT if active else None)
        colour = DARK if active else TEXT if visible else DIM
        _write(_short(name, size, wide - (62 if active else 38) * u), x0 + 10 * u, y - 15 * u, size, colour)
        _write(height, x0 + 10 * u, y - 29 * u, small, colour if active else DIM)
        if storey_edit.editing == (storey, "NAME"):
            _typed(s, x0 + 10 * u, y - 15 * u, x0 + wide - 4 * u, size)
        elif storey_edit.editing == (storey, "HEIGHT"):
            _typed(s, x0 + 10 * u, y - 29 * u, x0 + wide - 4 * u, small)
        ex = x0 + wide - 26 * u  # a small square: only this storey
        s.button(ex, y - 28 * u, ex + 22 * u, y - 6 * u, only)
        if active and _hover != only or _hover in (only, ("storey", storey, "HERE")):
            mark = [[(4, 8), (20, 8), (20, 16), (4, 16), (4, 8)], [(7, 3), (17, 3)], [(7, 21), (17, 21)]]
            _icon(mark, ex + 3 * u, y - 9 * u, 16 * u, TEXT if _hover == only or not active else DARK)
        if active:  # and a button to copy it
            copy = ("copy_storey",)
            s.button(ex - 24 * u, y - 28 * u, ex - 2 * u, y - 6 * u, copy)
            _icon(TWO_STOREYS, ex - 21 * u, y - 9 * u, 16 * u, TEXT if _hover == copy else DARK)
        y -= high
    if more and first + fit < len(rows):
        s.button(x0, y - more, x0 + wide, y, ("scroll", 1))
        _write(f"{len(rows) - first - fit} more below", x0 + 10 * u, y - 13 * u, small, DIM)


def _rows(mode: str) -> list[tuple]:
    from . import spaces_menu

    return spaces_menu.rows() if mode == "SPACES" or spaces_menu.is_on() else storeys.rows()


def bar_place(s: _Sheet) -> tuple[float, float, float, float]:
    """(left, width of a tool, bottom, top)"""
    u, size = s.u, 11 * s.u
    names = [v[0] for v in build.ALL.values()]  # as wide on every page, so that 9 is where it was
    w = max(_width(n, size) for n in names) + 14 * u
    w = min(w, (s.right - s.left - 24 * u) / 9)
    y0 = s.bottom + 14 * u
    return (s.left + s.right - w * 9) / 2, w, y0, y0 + 58 * u


def _draw_bar(s: _Sheet, context) -> None:
    u, size, small = s.u, 11 * s.u, 9.5 * s.u
    x, w, y0, y1 = bar_place(s)
    s.buttons.append((x, y0, x + w * 9, y1, ("nothing",)))  # a row that is not full is still a wall
    _card(x - 4 * u, y0 - 4 * u, x + w * 9 + 4 * u, y1 + 4 * u, CARD, 9 * u)
    things = [*build.on_bar(), *[""] * build.ON_A_PAGE][: build.ON_A_PAGE]
    for place, thing in zip(build.THINGS, [*things, "OTHER"]):
        if not thing:  # the last page is not full
            x += w
            continue
        name = "Close" if thing == "OTHER" and palette.is_open else build.ALL[thing][0]
        on = build.is_chosen(context, thing)
        s.button(x, y0, x + w, y1, ("build", thing, 0), HOT if on else None)
        colour, middle = DARK if on else TEXT, x + w / 2
        key = keys.label(place)
        up = 0 if key else -6 * u
        _icon(build.ALL[thing][5], middle - 12 * u, y1 - 3 * u + up, 24 * u, colour, True)
        name = _short(name, size, w - 4 * u)
        _write(name, middle - _width(name, size) / 2, y0 + 18 * u + up, size, colour)
        if key:
            _write(key, middle - _width(key, small) / 2, y0 + 5 * u, small, colour if on else DIM)
        x += w
    if build.is_chosen(context, build.current):
        if build_here.now(context):
            build.keep_types_listed(build.current)
        if not palette.is_open:
            _draw_chips(s, y1 + 14 * u)


def _draw_done(s: _Sheet, context) -> None:
    """In which drawing one builds, dimensions, and the way back. Below the modes, out of the way of the tools."""
    u, size, element = s.u, 11 * s.u, build_here.drawing()
    name = f"Building in {element.Name or 'Unnamed'}" if element else "Building"
    offered = ((name, ("built_in",)), ("Dimension", ("note", "DIMENSION")), ("Done", ("built",)))
    wide = [_width(label, size) + (40 if action == ("built_in",) else 24) * u for label, action in offered]
    x = context.window.width / 2 - s.region.x - sum(wide) / 2
    y0 = s.top - 78 * u
    _card(x - 3 * u, y0 - 3 * u, x + sum(wide) + 3 * u, y0 + 29 * u, CARD, 8 * u)
    left = x
    for (label, action), width in zip(offered, wide):
        s.button(x, y0, x + width, y0 + 26 * u, action)
        if _hover == action:
            _card(x + 1 * u, y0 + 1 * u, x + width - 1 * u, y0 + 25 * u, HOVER, 6 * u)
        _write(label, x + 12 * u, y0 + 9 * u, size, TEXT)
        if action == ("built_in",):
            arrow = [(6, 14), (12, 8), (18, 14)] if build_here.is_list_open else [(6, 9), (12, 15), (18, 9)]
            _icon([arrow], x + width - 24 * u, y0 + 21 * u, 16 * u, TEXT)
        x += width
    if build_here.is_list_open:
        _draw_other_drawings(s, left, y0 - 9 * u, element)


def _draw_other_drawings(s: _Sheet, left: float, top: float, element) -> None:
    """Every drawing one can build on in: a column each for plans, sections and elevations, more when they are many."""
    u, size, row = s.u, 11 * s.u, 24 * s.u
    longest = max(int((top - 190 * u) / row) - 1, 4)  # not down over the bar
    columns = []
    for group, title in (("PLANS", "Plans"), ("SECTIONS", "Sections"), ("ELEVATIONS", "Elevations")):
        found = [(name, ("built_go", i)) for i, _view, name in drawing_menu.drawings(group)]
        columns += [(title if n == 0 else "", found[n : n + longest]) for n in range(0, len(found), longest)]
    if not columns:
        return
    wide = [
        min(max(_width(t, size) for t in (title, *(n for n, _a in rows))) + 24 * u, 220 * u) for title, rows in columns
    ]
    left = max(min(left, s.region.width - sum(wide) - 12 * u), 12 * u)
    low = top - (max(len(rows) for _title, rows in columns) + 1) * row
    _card(left - 3 * u, low - 5 * u, left + sum(wide) + 3 * u, top + 2 * u, CARD, 8 * u)
    s.buttons.append((left, low, left + sum(wide), top, ("nothing",)))  # between the names: not the wall behind them
    for (title, rows), width in zip(columns, wide):
        _write(title, left + 12 * u, top - row + 8 * u, size, DIM)
        for n, (name, action) in enumerate(rows, 2):
            on, y = element is not None and action[1] == element.id(), top - n * row
            s.button(left, y, left + width, y + row - 2 * u, action, HOT if on else None)
            _write(_short(name, size, width - 20 * u), left + 12 * u, y + 7 * u, size, DARK if on else TEXT)
        left += width


def _draw_axes(s: _Sheet, context) -> None:
    """The names at the ends of grid axes can be clicked; the thin line itself is hard to hit and often hidden."""
    half = 13 * s.u
    for row in tool.Spatial.get_grid_props().grid_axes:
        obj = row.obj
        if obj is None or obj.type != "MESH" or len(obj.data.vertices) < 2 or not obj.visible_get():
            continue
        axis = tool.Ifc.get_entity(obj)
        if axis is None:
            continue
        for vertex in obj.data.vertices[:2]:
            at = view3d_utils.location_3d_to_region_2d(
                context.region, context.region_data, obj.matrix_world @ vertex.co
            )
            if at is None or not (0 <= at.x <= context.region.width and 0 <= at.y <= context.region.height):
                continue
            action, size = ("axis", axis.id()), 12 * s.u
            s.buttons.append((at.x - half, at.y - half, at.x + half, at.y + half, action))
            if _hover == action:
                _card(at.x - half, at.y - half, at.x + half, at.y + half, HOT, half)
                _write(axis.AxisTag or "-", at.x - _width(axis.AxisTag or "-", size) / 2, at.y - 4 * s.u, size, TEXT)


def _draw_chips(s: _Sheet, y0: float) -> None:
    """What the chosen thing can be made of. A click starts drawing with it."""
    u, size, thing = s.u, 11 * s.u, build.current
    if thing == "EXPLORE":
        if explore_menu.is_open(bpy.context):
            _draw_explore(s, y0)
        return
    chosen = build.chosen_type()
    bare = thing == "DOOR" and build.bare
    chips = [(name, ("build", thing, i), i == chosen and not bare) for i, name in build.types(thing)]
    if choices := pieces.row(thing):
        chips = [(name, ("piece", thing, kind), kind == pieces.chosen(thing)) for kind, name in choices]
        if thing in pieces.FIRST and len(pieces.of(thing)) > pieces.SHOWN:
            chips.append(("All Blocks" if thing == "BLOCK" else "All Pieces", ("pieces", thing), False))
    if thing in ("STAIR", "INCLINE"):  # two ways up, beside each other
        chips = [(build.ALL[t][0], ("build", t, 0), t == thing) for t in ("STAIR", "INCLINE")]
    if thing == "UNDERLAY":
        pass
    elif not build.ALL[thing][2] and not build.ALL[thing][4]:  # nothing to set beforehand
        chips.append((f"Add {build.ALL[thing][0]}", ("build", thing, 0), False))
    elif not chips and thing in MAKES:
        chips.append(("Make a Type", ("new_type", thing), False))
    else:
        chips.append(
            (
                "Settings" if not build.ALL[thing][2] else "All Types" if chips else "Make a Type",
                ("settings", thing),
                False,
            )
        )
        if chosen and chosen in [i for i, _name in build.types(thing)]:
            chips.insert(0, ("Edit", ("edit_type", thing, chosen), False))
            chips.append(("Delete", ("delete_type", thing, chosen), False))
        if thing in MAKES:
            chips.append(("+", ("new_type", thing), False))
        if thing == "COLUMN" and chosen and len(tool.Spatial.get_grid_props().grid_axes):
            chips.append(("On Every Crossing", ("crossings",), False))
        if thing == "RAILING" and build.own_railing(chosen):
            chips.append(("Along Edges", ("railing_edges",), False))
    if thing == "BLOCK" and not pieces.of(thing):
        chips = [("No blocks yet. Select what belongs together, then Make Block", ("nothing",), False)]
    if thing == "DOOR":  # a choice of its own, after the types
        after = sum(1 for _name, action, _on in chips if action[0] in ("build", "edit_type"))
        chips.insert(after, ("Opening", ("opening",), bare))
    values = next_values.of_thing(thing) if chosen or bare or not build.ALL[thing][2] else ()
    parts = [(v, f"{v.label} " if v.label else "", next_values.shown(v)) for v in values]
    room = sum(_width(label + value, size) + 20 * u for _v, label, value in parts)
    most = min(170 * u, (s.right - s.left - 24 * u - room) / len(chips))
    chips = [(_short(name, size, most - 20 * u), action, on) for name, action, on in chips]
    widths = [_width(name, size) + 20 * u for name, _a, _o in chips]
    total = sum(widths) + room
    x = (s.left + s.right - total) / 2
    _card(x - 3 * u, y0 - 3 * u, x + total + 3 * u, y0 + 29 * u, CARD, 8 * u)
    for (name, action, on), w in zip(chips, widths):
        s.button(x, y0, x + w, y0 + 26 * u, action)
        if on:
            _card(x + 8 * u, y0 + 2 * u, x + w - 8 * u, y0 + 4.5 * u, HOT, 1.2 * u)
        _write(
            name,
            x + 10 * u,
            y0 + 9 * u,
            size,
            TEXT if action[0] in ("build", "piece", "opening") or len(chips) == 1 else DIM,
        )
        x += w
    for v, label, value in parts:
        w = _width(label + value, size) + 20 * u
        s.button(x, y0, x + w, y0 + 26 * u, ("next", thing, v.prop))
        open_ = next_values.typing == v.prop
        if open_:
            _card(x + 2 * u, y0 + 2 * u, x + w - 2 * u, y0 + 24 * u, HOT if next_values.wrong else LIGHT, 4 * u)
        _write(label, x + 10 * u, y0 + 9 * u, size, OFF if open_ else DIM)
        _write(value, x + 10 * u + _width(label, size), y0 + 9 * u, size, DARK if open_ else TEXT)
        x += w


def _draw_explore(s: _Sheet, y0: float) -> None:
    """The groups, and above them the tools of the one that is open. The numbers stand on the row the keys mean."""
    u, size, level = s.u, 11 * s.u, explore_menu.level
    colours = [bpy.context.preferences.themes[0].strip_color[g[1] - 1].color for g in explore_menu.MENU]
    rows = [[(g[0], ("explore", i, -1), i == level, colours[i]) for i, g in enumerate(explore_menu.MENU)]]
    if level >= 0:
        tools = explore_menu.MENU[level][2]
        rows.append([(t[0], ("explore", level, i), False, colours[level]) for i, t in enumerate(tools)])
    for number, row in enumerate(rows):
        live = number == len(rows) - 1
        most = min(170 * u, (s.right - s.left - 24 * u) / len(row))
        names = [_short(r[0], size, most - 42 * u) for r in row]
        widths = [_width(name, size) + 42 * u for name in names]
        x, y = (s.left + s.right - sum(widths)) / 2, y0 + number * 38 * u
        _card(x - 3 * u, y - 3 * u, x + sum(widths) + 3 * u, y + 29 * u, CARD, 8 * u)
        for i, ((_name, action, on, colour), name, w) in enumerate(zip(row, names, widths), 1):
            s.button(x, y, x + w, y + 26 * u, action)
            _card(x + 8 * u, y + 6 * u, x + 22 * u, y + 20 * u, (*colour, 1.0), 2 * u)
            if live:
                _write(str(i), x + 15 * u - _width(str(i), 10 * u) / 2, y + 9.5 * u, 10 * u, DARK)
            _write(name, x + 28 * u, y + 9 * u, size, TEXT if live or on else DIM)
            if on:
                _card(x + 8 * u, y + 1.5 * u, x + w - 8 * u, y + 3.5 * u, (*colour, 1.0), 1 * u)
            x += w


def _draw_menu(s: _Sheet, context, now: str) -> None:
    """The bar of Drawings or Clashes and the tiles that are open over it."""
    u, size, small = s.u, 11 * s.u, 9.5 * s.u
    module, live, numbers = menus.module(now), menus.opened(now), menus.has_numbers(now)
    w = max(_width(name, size) for _k, name, _i in module.BAR) + 14 * u
    w = min(w, (s.right - s.left - 24 * u) / len(module.BAR))
    x = (s.left + s.right - w * len(module.BAR)) / 2
    y0 = s.bottom + 14 * u
    y1 = y0 + 58 * u
    _card(x - 4 * u, y0 - 4 * u, x + w * len(module.BAR) + 4 * u, y1 + 4 * u, CARD, 9 * u)
    for number, (key, name, icon) in enumerate(module.BAR, 1):
        window = (
            key == "ISSUES"
            and issues.is_open
            or key == "ANNOTATE"
            and notes.is_open
            and module.ready(context, key)
            or hasattr(module, "shows")
            and module.shows(context, key)
        )
        on = key == live or window
        s.button(x, y0, x + w, y1, ("bar", key), HOT if on else None)
        usable = not key.startswith(menus.SOON) and module.ready(context, key)
        colour, middle = DARK if on else TEXT if usable else OFF, x + w / 2
        if not on and hasattr(module, "urgent") and module.urgent(key):
            colour = HOT
        _icon(icon, middle - 12 * u, y1 - 3 * u, 24 * u, colour, True)
        name = _short(name, size, w - 4 * u)
        _write(name, middle - _width(name, size) / 2, y0 + (18 if numbers else 13) * u, size, colour)
        if numbers and not live:  # the numbers stand where the keys go
            _write(str(number), middle - _width(str(number), small) / 2, y0 + 5 * u, small, DIM)
        x += w
    y0 = y1 + 14 * u
    if live:
        _draw_tiles(s, y0, now, module.tiles(context, live))
    elif len(strip := menus.strip_of(context, now)) > 1:
        wide = sum(_width(t.name, size) + 24 * u for t in strip)
        x = (s.left + s.right - wide) / 2
        _card(x - 3 * u, y0 - 3 * u, x + wide + 3 * u, y0 + 29 * u, CARD, 8 * u)
        for i, tile in enumerate(strip):
            w = _width(tile.name, size) + 24 * u
            s.button(x, y0, x + w, y0 + 26 * u, ("strip", i))
            if _hover == ("strip", i):
                _card(x + 1 * u, y0 + 1 * u, x + w - 1 * u, y0 + 25 * u, HOVER, 6 * u)
            _write(tile.name, x + 12 * u, y0 + 9 * u, size, HOT if tile.on else DIM if i else TEXT)
            x += w
    elif strip:
        tile = strip[0]
        text = f"{tile.name}      {tile.note}" if tile.note else tile.name
        wide = _width(text, size) + 24 * u
        x = (s.left + s.right - wide) / 2
        _card(x - 3 * u, y0 - 3 * u, x + wide + 3 * u, y0 + 29 * u, CARD, 8 * u)
        s.button(x, y0, x + wide, y0 + 26 * u, ("strip", 0))
        _write(tile.name, x + 12 * u, y0 + 9 * u, size, TEXT)
        _write(tile.note, x + 12 * u + _width(f"{tile.name}      ", size), y0 + 9 * u, size, DIM)


def _draw_tiles(s: _Sheet, y0: float, now: str, tiles: list) -> None:
    u, size, small = s.u, 11 * s.u, 9.5 * s.u
    notes = any(t.note for t in tiles)
    high = (40 if notes else 28) * u
    room = s.right - s.left - 60 * u
    texts = [max(_width(t.name, size), _width(t.note, small)) for t in tiles]
    wide = min(max([90 * u, *texts]) + 40 * u, 230 * u, room)
    across = max(1, min(int(room // wide), 5 if len(tiles) > 6 and notes else 9, len(tiles)))
    most = across * max(1, int((s.top - y0 - 110 * u) // high))
    first = min(menus.first.get(now, 0), max(0, (len(tiles) - 1) // across * across))
    shown = tiles[first : first + most]
    lines = (len(shown) + across - 1) // across
    more = 20 * u if len(tiles) > most else 0
    x0, tall = (s.left + s.right - across * wide) / 2, lines * high + more
    _card(x0 - 3 * u, y0 - 3 * u, x0 + across * wide + 3 * u, y0 + tall + 3 * u, CARD, 8 * u)
    s.buttons.append((x0 - 3 * u, y0 - 3 * u, x0 + across * wide + 3 * u, y0 + tall + 3 * u, ("nothing",)))
    for i, tile in enumerate(shown):
        x, y = x0 + i % across * wide, y0 + tall - (i // across + 1) * high
        s.button(x + u, y + u, x + wide - u, y + high - u, ("tile", first + i), LIGHT if tile.on else None)
        colour = OFF if tile.do is menus.not_built else DARK if tile.on else TEXT
        middle = y + high / 2 - 4 * u
        if i < 9 and menus.has_numbers(now):
            _write(str(i + 1), x + 10 * u, middle, small, colour if tile.on else HOT)
        up = 7 * u if tile.note else 0
        _write(_short(tile.name, size, wide - 34 * u), x + 24 * u, middle + up, size, colour)
        if tile.note:
            _write(
                _short(tile.note, small, wide - 34 * u), x + 24 * u, middle - 8 * u, small, colour if tile.on else DIM
            )
    if more:
        for text, step, x in (("Earlier", -most, x0 + 10 * u), ("More", most, x0 + across * wide - 50 * u)):
            if 0 <= first + step < len(tiles) or (step < 0 < first):
                s.button(x - 6 * u, y0, x + 44 * u, y0 + more - 2 * u, ("tiles", max(0, first + step)))
                _write(text, x, y0 + 6 * u, small, TEXT)


WITH_CARDS = ("MODEL", "SPACES", "DRAWINGS", "SHEETS", "ANALYSIS", "COSTS")
DOCK = [[(3, 5), (21, 5), (21, 19), (3, 19), (3, 5)], [(14, 5), (14, 19)], [(16, 9), (19, 9)], [(16, 12), (19, 12)]]


def at_the_right() -> bool:
    """Does the card stay at the right edge, instead of opening beside what is selected?"""
    return getattr(tool.Blender.get_addon_preferences(), "fork_simple_card_at_the_right", False)


def _swap_place(context) -> None:
    tool.Blender.get_addon_preferences().fork_simple_card_at_the_right = not at_the_right()
    context.preferences.is_dirty = True  # Blender saves it when it closes


def _clear_of_the_bar(s: _Sheet, x0: float, y: float) -> float:
    """The lowest place, from y, for something between x0 and the right edge: above the bar and its rows, if they
    reach that far."""
    low = s.bottom + 260 * s.u
    tops = [b[3] for b in s.buttons if b[2] > x0 - 8 * s.u and b[3] < low and b[4][0] not in ("room", "dock")]
    return max([y, *(top + 12 * s.u for top in tops)])


def _draw_dock(s: _Sheet) -> None:
    """The switch in the lower right corner."""
    u, on, action = s.u, at_the_right(), ("dock",)
    x0 = s.right - 40 * u
    y0 = _clear_of_the_bar(s, x0, s.bottom + 12 * u)
    _card(x0 - 2 * u, y0 - 2 * u, x0 + 30 * u, y0 + 30 * u, CARD, 7 * u)
    s.button(x0, y0, x0 + 28 * u, y0 + 28 * u, action, LIGHT if on else None)
    _icon(DOCK, x0 + 5 * u, y0 + 23 * u, 18 * u, DARK if on else TEXT)


def _docked_place(s: _Sheet, broad: float, tall: float) -> tuple[float, float]:
    """(left, top) of the card at the right edge: above what is hidden, and the switch in the corner."""
    x0 = s.right - broad - 18 * s.u
    low = max(s.bottom + 52 * s.u, hidden_list.tops.get(s.region.as_pointer(), 0.0) + 8 * s.u)
    y = min(_clear_of_the_bar(s, x0, low) + tall, s.top - 50 * s.u)
    if y > s.top - 215 * s.u:  # as high as Blender's own icons
        x0 -= 42 * s.u
    return x0, y


_hover_in = 0  # the region the pointer is in
_mouse: dict[int, tuple[float, float]] = {}  # region: where the mouse was seen last
_at: tuple = ((), None)  # what the card is for, and the point in the model it was opened at
choosing_more = False  # Shift is down: the card would lie on what is to be clicked next
_drew = False  # one of the drawing tools was at work until now
_folded: tuple = ()  # what was just drawn: its card is one line, not to lie in the way of the next one


def _card_place(context, now: card.Card) -> tuple[float, float, bool] | None:
    """(x, y, was it clicked): where the mouse was when it was selected, so that the way to the card is short. The
    point goes with the model when the view is turned. Selected in another way: beside the object."""
    global _at
    region, view = context.region, context.region_data
    boxes = [b for obj in now.objects if (b := card.extent(context, obj))]
    if not boxes:
        return None  # out of sight
    if _pressed[0] == ("card", "ALIKE") and _at[1] is not None and set(_at[0]) < set(now.ids):
        _at = (now.ids, _at[1])  # grown from its own button: it stays under the mouse
    if _at[0] != now.ids:
        x, y = _mouse.get(region.as_pointer(), (-1.0, -1.0))
        point = None
        near = 14 * bpy.context.preferences.system.ui_scale  # a grid axis is clicked on the name at its end
        if not now.beside and any(
            x0 - near <= x <= x1 + near and y0 - near <= y <= y1 + near for x0, y0, x1, y1 in boxes
        ):
            obj = now.objects[0]
            middle = obj.matrix_world @ (sum((Vector(c) for c in obj.bound_box), Vector()) / 8)
            point = view3d_utils.region_2d_to_location_3d(region, view, (x, y), middle)
        _at = (now.ids, point)
    if _at[1] is not None and (at := view3d_utils.location_3d_to_region_2d(region, view, _at[1])):
        return at.x, at.y, True
    x0, y0, x1, y1 = min(b[0] for b in boxes), boxes[0][1], max(b[2] for b in boxes), boxes[0][3]
    if x1 + 260 * bpy.context.preferences.system.ui_scale > region.width and x0 > 0:  # no room to the right of it
        x1 = x0 - 250 * bpy.context.preferences.system.ui_scale
    return x1, (max(y0, 0) + min(y1, region.height)) / 2, False


def beside(box: tuple, size: tuple, room: tuple, near: tuple, gap: float) -> tuple[float, float] | None:
    """(left, top) of a card of that size that lies beside the box and not over it: on the side that is nearest to a
    point. box and room: (left, bottom, right, top). None when no side has room."""
    (x0, y0, x1, y1), (wide, tall), (left, low, right, high), (x, y) = box, size, room, near
    if wide > right - left or tall > high - low:
        return None
    level, column = min(max(y + tall / 2, low + tall), high), min(max(x - wide / 2, left), right - wide)
    sides = [(x1 + gap, level), (x0 - gap - wide, level), (column, y0 - gap), (column, y1 + gap + tall)]
    fits = [(a, b) for a, b in sides if left <= a <= right - wide and low + tall <= b <= high]
    return min(fits, key=lambda p: (p[0] + wide / 2 - x) ** 2 + (p[1] - tall / 2 - y) ** 2, default=None)


def _clear_place(s: _Sheet, context, now: card.Card, near: tuple, broad: float, tall: float) -> tuple[float, float]:
    """Beside all that is selected; at the right edge when it takes the whole view."""
    u, boxes = s.u, [b for obj in now.objects if (b := card.extent(context, obj))]
    box = min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)
    room = s.left + 14 * u, s.bottom + 165 * u, s.right - 60 * u, s.top - 50 * u
    return beside(box, (broad, tall), room, near, 16 * u) or _docked_place(s, broad, tall)


def _at_the_object(now: card.Card) -> None:
    global _at
    _at = (now.ids, None)


def _draw_folded(s: _Sheet, now: card.Card, place: tuple) -> bool:
    """One line for what was just drawn: its first number, to correct it at once, and the way to the whole card."""
    u, size = s.u, 11 * s.u
    number = next((i for i in now.items if i[1].kind == card.NUMBER and not isinstance(i[2], str)), None)
    parts = [(now.title, TEXT, None)]
    if number:
        parts.append((f"{number[1].label} {round(number[2] * 1000)}", TEXT, ("card", number[0])))
    parts.append(("Change", DIM, ("unfold",)))
    wide = sum(_width(text, size) + 18 * u for text, _c, _a in parts)
    x = max(s.left + 170 * u, min(place[0] + 14 * u, s.right - wide - 60 * u))
    y = max(s.bottom + 165 * u, min(place[1] - 13 * u, s.top - 80 * u))
    _card(x - 3 * u, y - 2 * u, x + wide + 3 * u, y + 28 * u, CARD, 8 * u)
    for text, colour, action in parts:
        w = _width(text, size) + 18 * u
        s.button(x, y, x + w, y + 26 * u, action or ("nothing",))
        if action and _hover == action:
            _card(x + 1 * u, y + 2 * u, x + w - 1 * u, y + 24 * u, HOVER, 5 * u)
        _write(text, x + 9 * u, y + 9 * u, size, colour)
        x += w
    return True


def _draw_object(s: _Sheet, context) -> None:
    """The card for what is selected: numbers and texts one to a line, buttons two."""
    global _drew, _folded
    docked = at_the_right()
    if choosing_more and not docked:  # there it is not in the way
        return
    now = card.shown(context)
    if _drew and now and now.one is not None and now.ids != _at[0]:  # not after measuring, nor for a line on a sheet
        _folded = now.ids
        _at_the_object(now)
    _drew = False
    if not now:
        _folded = ()  # chosen again it is what one wants to change
    if not now or not (place := (0.0, 0.0, False) if docked else _card_place(context, now)):
        return
    if docked or card.typing or more.depth or now.ids != _folded:
        _folded = ()
    if _folded and _draw_folded(s, now, place):
        return
    items = now.items
    u, size, small, high, wide = s.u, 12 * s.u, 11 * s.u, 27 * s.u, 212 * s.u
    lines = [i for i in items if i[1].kind != card.BUTTON]
    buttons = [i for i in items if i[1].kind == card.BUTTON]
    tall = 26 * u + len(lines) * high + (len(buttons) + 1) // 2 * high + 6 * u
    # below the buttons: More, All IFC Data and what they show
    line, broad, below, left_out = 19 * u, wide, [], 0
    if now.one is not None:
        tall += high
        if below := more.rows(now.one):
            broad = 330 * u if more.depth == more.ALL else 250 * u
            room = int((s.top - 50 * u - s.bottom - 165 * u - tall - 8 * u) // line)
            room = max(3, room)
            below, left_out = more.part(below, room)
            tall += (room if left_out else len(below)) * line + 8 * u  # does not jump while the lines are turned
    x0 = max(
        s.left + 170 * u, min(place[0] + 18 * u, s.right - broad - 60 * u)
    )  # clear of the storeys and Blender's icons
    thing = card.in_hand(context)
    top = place[1] + tall / 2
    if place[2]:  # what is used first is at the height of the mouse
        first = len(lines) if buttons and (thing == "EXPLORE" or buttons[0][0] == thing) else 0
        top = place[1] + 26 * u + (first + 0.5) * high
    y = max(s.bottom + 165 * u + tall, min(top, s.top - 50 * u))
    if docked:
        x0, y = _docked_place(s, broad, tall)
    elif now.clear:
        x0, y = _clear_place(s, context, now, place[:2], broad, tall)
    if not docked and (numbers := values.boxes(context, u)):  # the distances one can type stay in sight
        if any(b[0] < x0 + broad + 6 * u and b[2] > x0 - 6 * u and b[1] < y and b[3] > y - tall for b in numbers):
            numbers += [b for obj in now.objects if (b := card.extent(context, obj))]
            box = [f(b[i] for b in numbers) for i, f in enumerate((min, min, max, max))]
            room = s.left + 14 * u, s.bottom + 165 * u, s.right - 60 * u, s.top - 50 * u
            x0, y = beside(tuple(box), (broad, tall), room, (x0, y), 16 * u) or _docked_place(s, broad, tall)
    if beside_ := notes.box.get(s.region.as_pointer()) or answers.box(s.region):  # what stands there keeps its place
        if x0 + broad + 6 * u > beside_[0] and y > beside_[1]:
            x0 = beside_[0] - broad - 14 * u
    _card(x0 - 6 * u, y - tall - 2 * u, x0 + broad + 6 * u, y + 4 * u, CARD, 9 * u)
    s.buttons.append((x0 - 6 * u, y - tall - 2 * u, x0 + broad + 6 * u, y + 4 * u, ("nothing",)))
    _write(_short(now.title, size, wide - 16 * u), x0 + 8 * u, y - 17 * u, size, TEXT)
    if thing:  # why the card has these choices
        name = build.ALL[thing][0]
        _write(name, x0 + wide - 8 * u - _width(name, small), y - 17 * u, small, DIM)
    y -= 26 * u
    for key, item, value in lines:
        y0, y1, middle = y - high + 2 * u, y, x0 + 78 * u
        open_ = card.typing == key
        end = x0 + wide
        if item.kind != card.FACT:
            if edit := card.type_to_edit(now) if key == "TYPE" else None:
                end -= _width("Edit", small) + 16 * u
            s.button(x0, y0, end, y1, ("card", key))
            if edit:
                s.button(end + 2 * u, y0 + 1 * u, x0 + wide - 2 * u, y1 - 1 * u, ("edit_type", *edit), HOVER_LESS)
                if _hover == ("edit_type", *edit):
                    _card(end + 2 * u, y0 + 1 * u, x0 + wide - 2 * u, y1 - 1 * u, HOVER, 5 * u)
                _write("Edit", end + 8 * u, y0 + 9 * u, small, TEXT)
        _write(item.label, x0 + 8 * u, y0 + 8 * u, small, DIM)
        if open_:
            _card(middle - 6 * u, y0 + 1 * u, x0 + wide - 4 * u, y1 - 1 * u, HOT if card.wrong else LIGHT, 4 * u)
        words = card.text + "|" if open_ else value if isinstance(value, str) else f"{round(value * 1000)} mm"
        if open_ and not card.text:
            words = f"| {value}" if isinstance(value, str) else f"| {round(value * 1000)}"
        _write(_short(words, size, end - 10 * u - middle), middle, y0 + 8 * u, size, DARK if open_ else TEXT)
        y -= high
    y -= 2 * u
    for i, (key, item, _value) in enumerate(buttons):
        half = wide / 2
        bx, by = x0 + (i % 2) * half, y - (i // 2 + 1) * high
        s.button(bx + 2 * u, by + 2 * u, bx + half - 2 * u, by + high - 2 * u, ("card", key), HOVER_LESS)
        if _hover == ("card", key):
            _card(bx + 2 * u, by + 2 * u, bx + half - 2 * u, by + high - 2 * u, HOVER, 5 * u)
        if key == "MEASURE" or key in card.MEASURING:  # the same coloured square as in Explore's rows
            strip = explore_menu.MENU[explore_menu.MEASURE][1] - 1
            colour = (*bpy.context.preferences.themes[0].strip_color[strip].color, 1.0)
            _card(bx + 7 * u, by + 7 * u, bx + 19 * u, by + 19 * u, colour, 2 * u)
            if key == "MEASURE" and any(k in card.MEASURING for k, _i, _v in buttons):
                _card(bx + 7 * u, by + 1.5 * u, bx + half - 7 * u, by + 3.5 * u, colour, 1 * u)
            _write(_short(item.label, small, half - 28 * u), bx + 24 * u, by + 9 * u, small, TEXT)
        else:
            colour = OFF if item.about == card.NOT_BUILT else TEXT
            _write(item.label, bx + (half - _width(item.label, small)) / 2, by + 9 * u, small, colour)
    if now.one is not None:
        _draw_more(s, x0, y - (len(buttons) + 1) // 2 * high, wide, broad, below, left_out)


def _draw_more(s: _Sheet, x0: float, y: float, wide: float, broad: float, below: list, left_out: int) -> None:
    """More and All IFC Data, and the rows they open."""
    u, small, high, line, half = s.u, 11 * s.u, 27 * s.u, 19 * s.u, wide / 2
    names = [("MORE", "Less" if more.depth else "More")]
    if more.depth:
        names.append(("ALL", "Hide IFC Data" if more.depth == more.ALL else "All IFC Data"))
    for i, (what, name) in enumerate(names):
        bx, by, action = x0 + i * half, y - high, ("more", what, "", 0)
        s.button(
            bx + 2 * u, by + 2 * u, bx + half - 2 * u, by + high - 2 * u, action, None if _hover != action else HOVER
        )
        _write(name, bx + (half - _width(name, small)) / 2, by + 9 * u, small, DIM)
    y -= high + 4 * u
    middle = x0 + (130 if more.depth == more.ALL else 88) * u
    for row in below:
        y -= line
        if row.press:
            action = ("more", "OPEN", row.press, 0)
            s.button(x0, y, x0 + broad, y + line, action, HOVER if _hover == action else None)
            _write(_short(row.label, small, broad - 34 * u), x0 + 8 * u, y + 5 * u, small, TEXT)
            sign = "–" if more.opened == row.press else "+"
            _write(sign, x0 + broad - 16 * u, y + 5 * u, small, DIM)
            continue
        at = x0 + (18 if row.within else 8) * u
        _write(_short(row.label, small, (middle - at - 6 * u) if row.value else broad), at, y + 5 * u, small, DIM)
        _write(_short(row.value, small, x0 + broad - 8 * u - middle), middle, y + 5 * u, small, TEXT)
    if left_out:
        y -= line
        action = ("more", "TURN", "", len(below))
        s.button(x0, y, x0 + broad, y + line, action, HOVER if _hover == action else None)
        _write(f"{left_out} more lines", x0 + 8 * u, y + 5 * u, small, DIM)


def _draw_rooms(s: _Sheet, context) -> None:
    """In Spaces every room says what it is, where it lies, and in Analysis what was worked out about it."""
    from . import spaces_menu

    analysis = modes.mode_of(context.workspace) == "ANALYSIS"

    u, size, small = s.u, 12 * s.u, 11 * s.u
    for label in spaces_menu.labels():
        try:
            if not label.obj.visible_get():
                continue
            at = view3d_utils.location_3d_to_region_2d(s.region, context.region_data, spaces_menu.middle_of(label.obj))
        except ReferenceError:  # deleted since they were looked up
            spaces_menu.look_again()
            return
        if at is None:
            continue
        note, ink = label.note, DIM
        if analysis:
            note, state = analysis_menu.said_of(label.guid) or ("", "")
            ink = answers.COLOURS.get(state, DIM)
        wide = max(_width(label.name, size), _width(note, small)) + 16 * u
        tall = (36 if note else 22) * u
        x0, y0, action = at.x - wide / 2, at.y - tall / 2, ("room", label.id)
        chosen = label.obj.select_get()
        s.button(x0, y0, x0 + wide, y0 + tall, action, HOT if chosen else HOVER if _hover == action else CARD)
        _write(label.name, at.x - _width(label.name, size) / 2, y0 + tall - 15 * u, size, TEXT)
        if note:
            _write(note, at.x - _width(note, small) / 2, y0 + 7 * u, small, TEXT if chosen else ink)


# --- Blender's side --------------------------------------------------------------------------------------------


def _says_enough(action: tuple | None) -> bool:
    """The name on the button is all there is to say."""
    if action and action[0] == "issue" and (issues.typing or action[1] in ("edit", "choose", "look", "pick")):
        return True
    if action and action[:2] in (("links", "choose"), ("palette", "take"), ("answer", "fold")):
        return True
    return bool(action) and (action[0] in ("mode", "bar") or action[0] == "build" and not action[2])


NO_WALLS = ("room", "axis", "crossings")  # lie in the model: the explanation doesn't make way for them


def _draw_explanation(s: _Sheet, context) -> None:
    """What the button under the pointer does. It stands in the middle, above the bar and its rows: Blender's own
    tooltip opens at the pointer and covers what is pointed at."""
    if _hover_in != s.region.as_pointer() or _says_enough(_hover) or not context.preferences.view.show_tooltips:
        return
    u, size = s.u, 11 * s.u
    most, lines = min(520 * u, s.right - s.left - 60 * u), []
    for paragraph in Press.description(context, None).split("\n"):
        line = ""
        for word in paragraph.split():
            if line and _width(f"{line} {word}", size) > most:
                lines.append(line)
                line = word
            else:
                line = f"{line} {word}".strip()
        if line:
            lines.append(line)
    if not lines:
        return
    wide, tall = max(_width(line, size) for line in lines) + 24 * u, (len(lines) * 16 + 12) * u
    x0, y = (s.left + s.right - wide) / 2, s.bottom + 14 * u
    walls = [b for b in s.buttons if b[2] > x0 - 6 * u and b[0] < x0 + wide + 6 * u and b[4][0] not in NO_WALLS]
    for _left, low, _right, top, _action in sorted(walls, key=lambda b: b[1]):
        if low < y + tall + 6 * u and top + 12 * u > y:
            y = top + 12 * u
    if y + tall > s.top - 50 * u:
        return
    _card(x0, y, x0 + wide, y + tall, (*CARD[:3], 0.97), 7 * u)
    for i, line in enumerate(lines):
        _write(line, x0 + 12 * u, y + tall - (18 + 16 * i) * u, size, TEXT)


def covers(context, x0: float, y0: float, x1: float, y1: float) -> bool:
    """Does a window or button of Simple lie here? Blender writes the labels in the model after them, so a label that
    is behind one would be read in the middle of its text. Whoever writes labels asks this first."""
    if not modes.mode_of(context.workspace):
        return False
    return any(
        b[0] < x1 and b[2] > x0 and b[1] < y1 and b[3] > y0 and b[4][0] not in NO_WALLS
        for b in _buttons.get(context.region.as_pointer(), ())
    )


class SimpleOverlay(bpy.types.Gizmo):
    bl_idname = "BIM_GT_fork_simple"

    def draw(self, context):
        now, key = modes.mode_of(context.workspace), context.region.as_pointer()
        building = build_here.now(context)
        if not now or is_drawing(context):
            global _drew
            _drew = bool(now)
            _buttons[key] = []
            return
        new = answers.notice(now) if now in answers.OF_MODE and tool.Ifc.get() is not None else ""
        if new and now == "ANALYSIS" and not bpy.app.timers.is_registered(analysis_menu.arrived):
            bpy.app.timers.register(analysis_menu.arrived, first_interval=0.01)
        if now in ("SPACES", "ANALYSIS") and tool.Ifc.get() is not None:
            from . import spaces_menu

            spaces_menu.keep_cut(context.region_data)
        gpu.state.blend_set("ALPHA")
        gpu.state.depth_test_set("NONE")
        s = _Sheet(context)
        try:
            if now == "MODEL" and context.mode == "OBJECT" and tool.Ifc.get() is not None:
                log.part("axes", _draw_axes, s, context)  # the first ones: everything else lies on top of them
            log.part("modes", _draw_modes, s, now, context)
            bar = ""
            if tool.Ifc.get() is not None and now == "LINKS":
                log.part("links", links.draw, s, context)  # the rows of the bar lie on top of it
            if bar := menus.mode(context):
                log.part("menu", _draw_menu, s, context, bar)
            if tool.Ifc.get() is None:
                _draw_welcome(s)
            if tool.Ifc.get() is not None and (now == "SPACES" or now == "ANALYSIS" and analysis_menu.has_rooms()):
                log.part("rooms", _draw_rooms, s, context)
            if tool.Ifc.get() is not None and now in ("MODEL", "SPACES", "CLASHES", "ANALYSIS", "COSTS"):
                if now == "CLASHES":
                    log.part("clash files", _draw_clash_files, s)
                log.part("storeys", _draw_ladder, s, context.scene, _rows(now))
                if now == "MODEL" and context.mode == "OBJECT":
                    log.part("bar", _draw_bar, s, context)
            if tool.Ifc.get() is not None and (
                bar == "DRAWINGS" or building or now == "DRAWINGS" and context.mode != "OBJECT"
            ):
                if not frame.is_open(context):
                    log.part("distances", values.draw, s, context)
                    if not building:
                        log.part("notes", notes.draw, s, context, *_under_the_axes(s, context))
                    else:
                        notes.box.clear()
                        log.part("bar", _draw_bar, s, context)
                        _draw_done(s, context)
            else:
                notes.box.clear()
            if tool.Ifc.get() is not None and now in answers.OF_MODE:
                log.part("answer", answers.draw, s, context, *_under_the_axes(s, context), now)
            if tool.Ifc.get() is not None and now in WITH_CARDS:
                log.part("dock", _draw_dock, s)
                log.part("card", _draw_object, s, context)
            if tool.Ifc.get() is not None and now == "CLASHES":
                log.part("issues", issues.draw, s, context, *_under_the_axes(s, context))
            if find.is_open(context.region):
                _draw_found(s)
            if tool.Ifc.get() is not None:
                tab_through.draw(s, context)
                if now == "MODEL" and context.mode == "OBJECT" or building:
                    log.part("palette", palette.draw, s, context)  # over all that is there
            log.part("explanation", _draw_explanation, s, context)
        finally:
            _buttons[key] = s.buttons
            gpu.state.blend_set("NONE")

    def test_select(self, context, location):
        global _hover, _hover_in
        x, y = _mouse[context.region.as_pointer()] = tuple(location)
        before, _hover = _hover, None
        _hover_in = context.region.as_pointer()
        for x0, y0, x1, y1, action in _buttons.get(context.region.as_pointer(), ()):
            if x0 <= x <= x1 and y0 <= y <= y1:
                _hover = action  # the last one lies on top
        if _hover != before:
            log.hovered()
            context.region.tag_redraw()
        return 0 if _hover else -1  # one part: Blender ties the operator to the part's number


class SimpleOverlayGroup(bpy.types.GizmoGroup):
    bl_idname = "BIM_GGT_fork_simple"
    bl_label = "Simple"
    bl_space_type = "VIEW_3D"
    bl_region_type = "WINDOW"
    bl_options = {"PERSISTENT", "SCALE"}

    @classmethod
    def poll(cls, context):
        return bool(modes.mode_of(context.workspace))

    def setup(self, context):
        gizmo = self.gizmos.new(SimpleOverlay.bl_idname)
        gizmo.target_set_operator("bim.fork_simple_press")
        gizmo.use_draw_modal = True
        gizmo.use_tooltip = False  # _draw_explanation tells instead

    def draw_prepare(self, context):
        reach.start_with_the_distance(context.space_data)


class ChooseMore(bpy.types.Operator):
    """Runs as long as Shift is down. It looks at every event, so that a release nobody saw doesn't leave the card away."""

    bl_idname = "bim.fork_simple_choose_more"
    bl_label = "Choose More"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        return (
            not choosing_more
            and bool(modes.mode_of(context.workspace))
            and context.mode == "OBJECT"
            and bool(context.selected_objects)
            and not card.typing
            and not is_drawing(context)
        )

    def invoke(self, context, event):
        global choosing_more
        self.area = context.area
        choosing_more = True
        context.window_manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {"RUNNING_MODAL", "PASS_THROUGH"}

    def modal(self, context, event):
        if event.shift and event.type != "WINDOW_DEACTIVATE" and choosing_more:
            return {"PASS_THROUGH"}
        self.cancel(context)
        return {"FINISHED", "PASS_THROUGH"}

    def cancel(self, context):
        global choosing_more
        choosing_more = False
        self.area.tag_redraw()


class Press(bpy.types.Operator):
    bl_idname = "bim.fork_simple_press"
    bl_label = "Simple"
    bl_options = {"INTERNAL"}

    @classmethod
    def description(cls, context, properties):
        if _hover and _hover[0] == "card":
            return card.ITEMS[_hover[1]].about
        if _hover and _hover[0] == "issue":
            return issues.about(_hover)
        if _hover and _hover[0] == "palette":
            return palette.about(_hover)
        if _hover and _hover[0] == "links":
            return links.about(_hover)
        if _hover and _hover[0] == "answer":
            return answers.about(context, _hover)
        if _hover and _hover[0] in ("padlock", "lock_fit"):
            return lock_view.about(_hover)
        if _hover and _hover[0] == "distance":
            return "Type another distance: the selected object moves"
        if _hover and _hover[0] == "note":
            return notes.about(_hover)
        if _hover and _hover[0] == "flat":
            return flat_view.about(context)
        if _hover and _hover[0] == "finish_block":
            return "Every copy of the block gets the changes"
        if _hover and _hover[0] == "frames":
            return "Show the whole building again, not only its frames"
        if _hover and _hover[0] == "tile":
            now = menus.mode(context)
            tell = getattr(menus.module(now), "about_tile", None)
            return tell(menus.opened(now), _hover[1]) if tell else ""
        if _hover and _hover[0] == "next":  # next_values says what each is
            return next(v.about for v in next_values.of_thing(_hover[1]) if v.prop == _hover[2])
        if _hover and _hover[0] == "link_eye":
            return "Show or hide this linked model, as the eye in the Outliner does"
        if _hover and _hover[0] == "clash_file":
            if _hover[2] == "CLASHES":
                return "Show or hide all clashes this file is part of"
            return "Show or hide the coloured objects of this file. The other file's stay"
        if _hover and _hover[0] == "strip" and len(found := menus.strip_of(context, menus.mode(context))) > 1:
            return found[_hover[1]].note if _hover[1] < len(found) else ""
        return {
            "room": "Choose this room. Shift: one more",
            "opening": "An opening in a wall without a door or a window",
            "delete_type": "Delete the chosen type. One that something has stays, and it says how many have it",
            "storey": (
                "Show every storey. Double click to change the name of the project"
                if _hover and _hover[2:] == ("ALL",)
                else "Draw on this storey. The small square: show only this storey, and again: show all.\n"
                "Double click its name or height to change it"
            ),
            "welcome": "Start a project, or open one",
            "find": "Type what you want to do: a tool, a type, a storey, a drawing, or something with what is selected",
            "lock": "Lock the storeys, or open them for changes: add one, or double click a name or a height",
            "add_storey": "Add a storey",
            "remove_storey": "Delete the storey you are on. If something is on it you are asked where that goes",
            "copy_storey": "Copy what is selected, or everything on the storey you are on, to other storeys",
            "scroll": "Show more storeys",
            "scroll_files": "Show more files",
            "dock": "Keep the card at the right edge, or let it open beside what is selected",
            "build": "Draw with this type",
            "settings": "More choices",
            "new_type": "Make a new type in one window",
            "more": "Show or hide more of what the project says about it",
            "edit_type": "Change the type, and everything that has it",
            "piece": "Place this one. Ctrl and the wheel go through all of them",
            "pieces": "Choose among all of them",
            "axis": "Change this axis of the grid. With Shift: one more, to let them end in line",
            "railing_edges": "Click the edges of floors and stairs that get a railing. Edges that meet become one",
            "crossings": "Place the chosen column wherever the axes of the grids cross",
            "unfold": "Show all that can be changed",
            "strip": "Change its name and settings",
            "others": "Choose another of the tools that are not on the bar",
            "explore": "Look at the building. Esc puts Explore down",
            "tiles": "Show the others",
            "built": "Back to the bar of Drawings",
            "built_in": "Build on in another drawing, with the same tool in hand",
            "built_go": "Build on in this drawing",
        }.get(_hover[0] if _hover else "", "")

    @staticmethod
    def is_storey_text(context) -> bool:
        return _hover[0] == "storey" and _hover[2] == "HERE" and not storey_edit.is_locked(context.scene)

    def invoke(self, context, event):
        global _pressed
        if not _hover:
            return {"PASS_THROUGH"}
        if _hover == ("nothing",):  # between the lines of the card: the wall behind it must not be clicked
            return {"FINISHED"}
        if _hover[:2] == ("issue", "bar"):  # is pulled as long as the button is down
            if event.value == "PRESS":
                bpy.ops.bim.fork_simple_issue_scroll("INVOKE_DEFAULT", part=_hover[2])
            return {"FINISHED"}
        if _hover[:2] in (("palette", "hold"), ("palette", "bar")):  # so are these
            if event.value == "PRESS" and _hover[1] == "hold":
                bpy.ops.bim.fork_palette_drag("INVOKE_DEFAULT")
            elif event.value == "PRESS":
                bpy.ops.bim.fork_palette_scroll("INVOKE_DEFAULT")
            return {"FINISHED"}
        self.action, self.more = _hover, event.shift
        before, _pressed = _pressed, (_hover, time.monotonic())
        within = context.preferences.inputs.mouse_double_click_time / 1000
        if before[0] == _hover and _pressed[1] - before[1] <= within and self.is_storey_text(context):
            top = next(b[3] for b in _buttons[context.region.as_pointer()] if b[4] == _hover)
            low = top - event.mouse_region_y > 19 * context.preferences.system.ui_scale
            what = "HEIGHT" if low else "NAME"
            bpy.ops.bim.fork_simple_storey_text("INVOKE_DEFAULT", storey=_hover[1], what=what)
            return {"FINISHED"}
        if before[0] == _hover == ("storey", 0, "ALL") and _pressed[1] - before[1] <= within:
            bpy.ops.bim.fork_simple_project_name("INVOKE_DEFAULT")
            return {"FINISHED"}
        if event.value != "PRESS":
            return self.act(context)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        """Waits until the button is let go: the drawing tools take that for their first point otherwise."""
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            x, y = event.mouse_region_x, event.mouse_region_y
            for x0, y0, x1, y1, action in _buttons.get(context.region.as_pointer(), ()) if context.region else ():
                if action == self.action and x0 <= x <= x1 and y0 <= y <= y1:
                    return self.act(context)
            return {"CANCELLED"}  # slid off the button: changed their mind
        if event.type in {"ESC", "RIGHTMOUSE", "WINDOW_DEACTIVATE"}:
            return {"CANCELLED"}
        return {"RUNNING_MODAL"}

    def act(self, context):
        with log.timed("button " + " ".join(str(a) for a in self.action)):
            return self._act(context)

    def _act(self, context):
        global _folded
        what, *rest = self.action
        if what == "mode":
            bpy.ops.bim.fork_simple_mode(mode=rest[0])
        elif what == "storey":
            from . import spaces_menu

            in_spaces = modes.mode_of(context.workspace) == "SPACES" or spaces_menu.is_on()
            show = "ONLY" if in_spaces and rest[1] == "HERE" else rest[1]  # one plan at a time
            if in_spaces:
                spaces_menu.go(context, rest[0], show)
            else:
                bpy.ops.bim.fork_simple_storey("EXEC_DEFAULT", True, storey=rest[0], show=show)
        elif what == "room":
            from . import spaces_menu

            spaces_menu.choose(context, rest[0], self.more)
        elif what == "welcome":
            if rest[0] == "NEW":
                bpy.ops.bim.fork_simple_new_project("INVOKE_DEFAULT")
            elif rest[0] == "OPEN":
                bpy.ops.bim.load_project("INVOKE_DEFAULT")
            else:
                bpy.ops.bim.load_project("EXEC_DEFAULT", filepath=rest[1])
            return {"FINISHED"}
        elif what == "flat":
            flat_view.press(context)
        elif what == "finish_block":
            bpy.ops.bim.exit_block_edit("INVOKE_DEFAULT")
        elif what == "frames":
            bpy.ops.bim.fork_frame_show("INVOKE_DEFAULT")
        elif what == "find":
            bpy.ops.bim.fork_simple_find("INVOKE_DEFAULT")
        elif what == "lock":
            bpy.ops.bim.fork_simple_lock_storeys()
        elif what == "add_storey":
            bpy.ops.bim.fork_simple_add_storey("INVOKE_DEFAULT")
        elif what == "copy_storey":
            bpy.ops.bim.fork_copy_to_storeys("INVOKE_DEFAULT", True)
        elif what == "remove_storey":
            bpy.ops.bim.fork_simple_remove_storey("INVOKE_DEFAULT", True)
        elif what == "scroll":
            key = id(tool.Ifc.get())
            _first_row[key] = _first_row.get(key, 0) + 3 * rest[0]
        elif what == "palette":
            palette.press(rest[0], rest[1:], self)
        elif what == "answer":
            answers.press(context, rest[0], rest[1:], self)
        elif what == "links":
            links.press(context, rest[0], rest[1:], self.more, self)
        elif what in ("padlock", "lock_fit"):
            lock_view.press(context, (what, *rest), self)
        elif what == "distance":
            bpy.ops.bim.fork_type_distance("INVOKE_DEFAULT", annotation=rest[0], part=rest[1])
        elif what == "note":
            notes.press(context, rest[0], self)
        elif what == "issue":
            issues.press(context, rest[0], rest[1:], self)
        elif what == "built":
            build_here.stop()
        elif what == "built_in":
            build_here.is_list_open = not build_here.is_list_open
        elif what == "built_go":
            build_here.go_to(context, self, rest[0])
        elif what == "dock":
            _swap_place(context)
        elif what == "scroll_files":
            _first_row["files"] = _first_row.get("files", 0) + 3 * rest[0]
        elif what == "link_eye":
            clash_menu.switch_file(rest[0])
        elif what == "clash_file":
            clash_menu.switch(*rest)
        elif what == "build":
            bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing=rest[0], type_id=rest[1])
        elif what == "new_type":
            make_type(rest[0])
        elif what == "more":
            more.press(*rest)
        elif what == "edit_type":
            make_type(rest[0], rest[1])
        elif what == "opening":
            bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing="DOOR", bare=True)
        elif what == "delete_type":
            bpy.ops.bim.fork_simple_delete_type("EXEC_DEFAULT", True, type_id=rest[1])
        elif what == "next":
            bpy.ops.bim.fork_simple_next("INVOKE_DEFAULT", thing=rest[0], prop=rest[1])
        elif what == "bar":
            menus.press_bar(context, rest[0], self)
        elif what == "tile":
            menus.press_tile(context, rest[0], self)
        elif what == "tiles":
            menus.first[menus.mode(context)] = rest[0]
        elif what == "strip":
            found = menus.strip_of(context, menus.mode(context))
            if rest[0] < len(found):
                menus.run(context, found[rest[0]], self)
        elif what == "explore":
            if rest[1] < 0:
                explore_menu.show(rest[0])
            else:
                explore_menu.start(*rest, self)
        elif what == "settings":
            if build.ALL[rest[0]][2]:
                bpy.ops.bim.fork_simple_all_types("INVOKE_DEFAULT", thing=rest[0])
            else:
                bpy.ops.bim.fork_simple_settings("INVOKE_DEFAULT", thing=rest[0])
        elif what == "piece":
            bpy.ops.bim.fork_simple_piece(thing=rest[0], kind=rest[1])
        elif what == "pieces":
            pieces.show_all(rest[0])
        elif what == "axis":
            if obj := tool.Ifc.get_object(tool.Ifc.get().by_id(rest[0])):
                if self.more and context.mode == "OBJECT":  # with Shift: one more
                    obj.select_set(True)
                    context.view_layer.objects.active = obj
                else:
                    tool.Blender.select_and_activate_single_object(context, obj)
        elif what == "railing_edges":
            for obj in context.selected_objects:
                obj.select_set(False)
            bpy.ops.bim.fork_railing_place_edges("INVOKE_DEFAULT", type_id=build.chosen_type())
        elif what == "crossings":
            for obj in context.selected_objects:
                obj.select_set(False)
            bpy.ops.bim.fork_grid_columns("EXEC_DEFAULT", True)
        elif what == "unfold":
            _folded = ()
        elif what == "card" and card.shown(context):
            if card.ITEMS[rest[0]].about == card.NOT_BUILT:
                self.report({"INFO"}, f"{card.ITEMS[rest[0]].label} is not built yet")
            else:
                card.do(context, rest[0])
        if context.area:
            context.area.tag_redraw()
        return {"FINISHED"}
