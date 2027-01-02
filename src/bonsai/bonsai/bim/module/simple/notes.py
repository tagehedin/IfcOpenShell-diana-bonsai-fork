# Bonsai - OpenBIM Blender Add-on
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


"""What is written on a drawing: dimensions, texts, tags, lines. A window at the right in Drawings, there as long as a
drawing is open; Annotate on the bar takes it away and brings it back. The tools are Bonsai's own and the fork's."""

import bpy
import ifcopenshell.util.element

import bonsai.tool as tool
from bonsai.bim.module.project import hidden_list

from .menus import Tile

FRAME = [(4, 4), (20, 4), (20, 20), (4, 20), (4, 4)]
TICKS = [[(3, 15), (21, 15)], [(5, 11), (5, 19)], [(19, 11), (19, 19)]]
# (heading, ((key, name, what it does, icon), ...)). In capitals: a kind of annotation, as Bonsai calls it
GROUPS = (
    (
        "Dimensions",
        (
            ("rooms", "All Rooms", "Dimension every room of this plan: length and width, doors and the ends of walls. Choose the whole plan or one apartment. Press again after changes: what you have drawn or moved yourself stays", [FRAME, [(12, 4), (12, 11)], [(6, 14), (18, 14)], [(7, 12), (7, 16)], [(17, 12), (17, 16)]]),
            ("chain", "Chain", "Dimension the selected walls: ends, openings and walls that meet them, outside the building. Only in plans", [[(3, 15), (21, 15)], [(4, 11), (4, 19)], [(10, 11), (10, 19)], [(14, 11), (14, 19)], [(20, 11), (20, 19)]]),
            ("DIMENSION", "Dimension", "Click two corners or faces, then where the line goes. M takes the middle of a thing, S measures to the studs. Select what it measures to type another distance", TICKS),
            ("grid", "Grid", "Dimension the grid of this plan, outside the building. Press again when the grid has changed", [[(7, 8), (7, 21)], [(17, 8), (17, 21)], [(3, 13), (21, 13)], ((7, 5), 3), ((17, 5), 3)]),
            ("walls", "Fit to Walls", "Give the selected dimensions a point at every wall, door and window beside them", [*TICKS, [(9, 4), (9, 19)], [(14, 4), (14, 19)]]),
            ("least", "Clear Space", "The least free space there must be, as min 1200. Click where it starts, then type the measure or click where it ends. Red when there is less", [[(3, 12), (21, 12)], [(3, 6), (3, 18)], [(21, 6), (21, 18)], [(7, 8), (3, 12), (7, 16)], [(17, 8), (21, 12), (17, 16)]]),
            ("LEVEL", "Level", "The height of a floor in a plan, or of a level in a section", [[(4, 19), (20, 19)], [(8, 11), (12, 18), (16, 11), (8, 11)]]),
            ("ANGLE", "Angle", "The angle between two lines", [[(4, 19), (20, 19)], [(4, 19), (16, 6)], [(13, 19), (12, 14), (10, 12)]]),
            ("RADIUS", "Radius", "The radius of something round", [[(12, 12), (18, 6)], ((12, 12), 9)]),
            ("DIAMETER", "Diameter", "The diameter of something round", [[(6, 18), (18, 6)], ((12, 12), 9)]),
        ),
    ),
    (
        "Texts",
        (
            ("TEXT", "Text", "A text. Edit Text on its card changes it", [[(5, 5), (19, 5)], [(12, 5), (12, 19)]]),
            ("TEXT_LEADER", "Leader", "A text with a line to what it is about", [[(3, 20), (10, 9), (21, 9)], [(12, 5), (20, 5)]]),
            ("tags", "Tags", "Mark doors, windows, rooms and walls with what the model says: choose which. Press again after changes", [[(5, 7), (14, 7), (20, 12), (14, 17), (5, 17), (5, 7)]]),
            ("copies", "To All Copies", "Write the notes of the selected block copy in its other copies too: dimensions, texts, tags and lines. Press again after changes", [[(4, 4), (13, 4), (13, 13), (4, 13), (4, 4)], [(8, 16), (8, 20), (20, 20), (20, 8), (16, 8)], [(6, 8), (11, 8)], [(11, 17), (17, 17)]]),
            ("callout", "Callout", "Draw a frame round a part and get it as a drawing in a larger scale", [[(4, 4), (15, 4), (15, 13), (4, 13), (4, 4)], [(15, 13), (21, 20)]]),
        ),
    ),
    (
        "Lines and Areas",
        (
            ("LINEWORK", "Line", "Lines that are only in this drawing", [[(4, 19), (20, 5)]]),
            ("turning", "Turning Circle", "A dashed circle where a wheelchair can turn, 1300 or what you type. Red when a wall is in the way", [((12, 12), 9), [(12, 10), (12, 14)], [(10, 12), (14, 12)]]),
            ("possible", "Possible Door", "A dashed door with its piece of wall, where an open room can be closed off one day", [[(3, 19), (8, 19)], [(17, 19), (21, 19)], [(8, 19), (8, 8)], [(8, 8), (13, 10), (16, 14), (17, 19)]]),
            ("FILL_AREA", "Filled Area", "An area with a pattern or a colour", [FRAME, [(4, 12), (12, 4)], [(4, 20), (20, 4)], [(12, 20), (20, 12)]]),
            ("BREAKLINE", "Break Line", "Shows that something goes on", [[(3, 12), (9, 12), (11, 5), (13, 19), (15, 12), (21, 12)]]),
            ("BATTING", "Insulation", "The wavy pattern of insulation along a line", [[(3, 17), (6, 7), (9, 17), (12, 7), (15, 17), (18, 7), (21, 17)]]),
            ("REVISION_CLOUD", "Revision Cloud", "Round what has been changed, with a few words. It belongs to the change memo (PM) that is open; Changes in Sheets issues it", [[(6, 17), (3, 13), (6, 9), (9, 5), (14, 6), (19, 7), (21, 12), (18, 17), (12, 19), (6, 17)]]),
            ("cloud_around", "Cloud Around", "A revision cloud round what is selected", [[(6, 17), (3, 13), (6, 9), (9, 5), (14, 6), (19, 7), (21, 12), (18, 17), (12, 19), (6, 17)], [(9, 10), (15, 10), (15, 14), (9, 14), (9, 10)]]),
            ("STAIR_ARROW", "Stair Arrow", "The way up. With a stair flight selected it follows that", [[(3, 19), (8, 19), (8, 14), (13, 14), (13, 9), (18, 9), (18, 4)]]),
            ("FALL", "Slope", "Which way it slopes, and how much", [[(4, 8), (20, 16)], [(14, 17), (20, 16), (17, 11)]]),
            ("IMAGE", "Picture", "A picture from a file", [FRAME, [(4, 17), (10, 10), (14, 15), (17, 12), (20, 15)]]),
        ),
    ),
)  # fmt: skip
TOOLS = {tool_[0]: tool_ for _name, tools in GROUPS for tool_ in tools}
is_open = True
WIDE = 310  # px that the window and what is right of it take of the view
box: dict[int, tuple] = {}  # region: (x0, y0, x1, y1) of the window, which the card of a note stands clear of


def forget() -> None:
    global is_open
    is_open = True
    box.clear()


def show(on: bool) -> None:
    global is_open
    is_open = on


def _drawing():
    from . import drawing_menu

    return drawing_menu.active()


def _being_drawn(context):
    """The annotation whose points are open now."""
    obj = context.active_object
    if not context.mode.startswith("EDIT") or obj is None:
        return None
    if props := tool.Geometry.get_geometry_props():
        obj = props.representation_obj or obj
    element = tool.Ifc.get_entity(obj)
    return element if element and element.is_a("IfcAnnotation") else None


def start(context, key: str, operator) -> None:
    from . import drawing_menu, menus

    now = _drawing()
    if now is None:
        operator.report({"WARNING"}, "Open the drawing to write on first")
        return
    menus.show(drawing_menu.MODE, "")
    names = {"rooms": "fork_auto_dimension", "chain": "fork_dimension_chain", "grid": "fork_dimension_grid", "walls": "dimension_to_walls", "tags": "fork_simple_tags", "callout": "fork_callout_frame", "copies": "fork_block_notes", "DIMENSION": "fork_draw_dimension", "least": "fork_draw_clear_space", "turning": "fork_draw_turning_circle", "possible": "fork_draw_possible_door", "REVISION_CLOUD": "fork_draw_cloud", "cloud_around": "fork_draw_cloud"}  # fmt: skip
    if key in names:
        settings = {"around": True} if key == "cloud_around" else {}
        getattr(bpy.ops.bim, names[key])("INVOKE_DEFAULT", True, **settings)
        return
    if key == "LEVEL":
        key = "PLAN_LEVEL" if now[1] in drawing_menu.GROUPS["PLANS"] else "SECTION_LEVEL"
    tool.Drawing.get_annotation_props().object_type = key
    bpy.ops.wm.tool_set_by_id(name="bim.annotation_tool")
    bpy.ops.bim.annotation_hotkey("INVOKE_DEFAULT", True, hotkey="S_A")


def tiles() -> list[Tile]:
    """For Do Anything."""
    return [
        Tile(
            {"rooms": "Dimension All Rooms", "chain": "Dimension Chain", "grid": "Dimension the Grid"}.get(key, name),
            lambda context, operator, key=key: start(context, key, operator),
        )
        for key, (_key, name, _about, _icon) in TOOLS.items()
    ]


def finish() -> None:
    """Out of the points, and out of the parts of the shape, back to the drawing."""
    if bpy.context.mode != "OBJECT":
        bpy.ops.bim.override_mode_set_object("INVOKE_DEFAULT", True)
    if (note := tool.Geometry.get_geometry_props().representation_obj) is not None:
        tool.Geometry.disable_item_mode()
        tool.Blender.select_and_activate_single_object(bpy.context, note)


def about(action: tuple) -> str:
    return "Keep it as it is now. Tab does the same" if action[1] == "done" else TOOLS[action[1]][2]


def press(context, key: str, operator) -> None:
    from . import menus

    if key == "done":
        finish()
    else:
        menus.run(context, Tile(TOOLS[key][1], lambda c, o: start(c, key, o)), operator)


def draw(s, context, right: float, top: float) -> None:
    box.pop(s.region.as_pointer(), None)
    if (element := _being_drawn(context)) is not None:
        _draw_hints(s, element, right, top)
    elif context.mode == "OBJECT" and is_open and _drawing() is not None:
        _draw_tools(s, right, top)


def _window(s, x0: float, y0: float, x1: float, y1: float) -> None:
    from . import overlay as o

    u = s.u
    o._card(x0 - 3 * u, y0 - 3 * u, x1 + 3 * u, y1 + 3 * u, (*o.CARD[:3], 0.97), 9 * u)
    s.buttons.append((x0 - 3 * u, y0 - 3 * u, x1 + 3 * u, y1 + 3 * u, ("nothing",)))
    box[s.region.as_pointer()] = (x0 - 3 * u, y0 - 3 * u, x1 + 3 * u, y1 + 3 * u)


def _draw_tools(s, right: float, top: float) -> None:
    from . import overlay as o

    u, size, small = s.u, 11 * s.u, 10 * s.u
    wide, head, gap = 252 * u, 20 * u, 6 * u
    rows = sum((len(tools) + 1) // 2 for _name, tools in GROUPS)
    low = max(s.bottom + 60 * u, hidden_list.tops.get(s.region.as_pointer(), 0.0) + 10 * u)
    x0 = right - wide
    if any(b[2] > x0 - 8 * u and b[1] < low + 90 * u and b[4][0] in ("bar", "strip", "tile") for b in s.buttons):
        low = max(low, *(b[3] + 14 * u for b in s.buttons if b[2] > x0 - 8 * u and b[4][0] in ("bar", "strip", "tile")))
    room = top - low - len(GROUPS) * (head + gap) - 4 * u
    high = max(18 * u, min(28 * u, room / rows))  # closer together in a low view
    tall = rows * high + len(GROUPS) * (head + gap) + 4 * u
    _window(s, x0, top - tall, right, top)
    y, half = top, (wide - 12 * u) / 2
    for heading, tools in GROUPS:
        o._write(heading, x0 + 12 * u, y - 15 * u, small, o.DIM)
        y -= head
        for i, (key, name, _about, icon) in enumerate(tools):
            x, y1 = x0 + 6 * u + i % 2 * half, y - i // 2 * high
            s.button(x + u, y1 - high + u, x + half - u, y1 - u, ("note", key))
            colour = o.TEXT if _usable(key) else o.OFF
            o._icon(icon, x + 6 * u, y1 - high / 2 + 9 * u, 18 * u, colour)
            o._write(o._short(name, size, half - 36 * u), x + 30 * u, y1 - high / 2 - 4 * u, size, colour)
        y -= (len(tools) + 1) // 2 * high + gap


def _usable(key: str) -> bool:
    """Is what it needs selected? It can be pressed all the same, and says what is missing."""
    if key == "copies":
        from bonsai.bim.module.block import notes

        return notes.source(bpy.context) is not None
    if key == "rooms":
        return (_drawing() or ("", ""))[1] == "PLAN_VIEW"
    if key not in ("chain", "walls", "cloud_around"):
        return True
    selected = [e for obj in bpy.context.selected_objects[:200] if (e := tool.Ifc.get_entity(obj))]
    if key == "cloud_around":
        return bool(selected)
    if key == "walls":
        return any(
            e.is_a("IfcAnnotation") and ifcopenshell.util.element.get_predefined_type(e) == "DIMENSION"
            for e in selected
        )
    now = _drawing()
    return now is not None and now[1] == "PLAN_VIEW" and any(e.is_a("IfcWall") for e in selected)


def _draw_hints(s, element, right: float, top: float) -> None:
    """While its points are open Blender's own keys are used: here is what they are."""
    from . import overlay as o

    u, size = s.u, 11 * s.u
    kind = ifcopenshell.util.element.get_predefined_type(element)
    kind = "LEVEL" if kind in ("PLAN_LEVEL", "SECTION_LEVEL") else kind
    name = TOOLS[kind][1] if kind in TOOLS else "Annotation"
    lines = (("Click", "choose a point"), ("G", "move it, hold Ctrl to snap"), ("E", "one more point from it"), ("X", "take it away"))  # fmt: skip
    wide, tall = 252 * u, (30 + 19 * len(lines) + 42) * u
    x0 = right - wide
    _window(s, x0, top - tall, right, top)
    o._write(name, x0 + 12 * u, top - 20 * u, 12 * u, o.TEXT)
    y = top - 30 * u
    for key, what in lines:
        o._write(key, x0 + 12 * u, y - 14 * u, size, o.TEXT)
        o._write(what, x0 + 54 * u, y - 14 * u, size, o.DIM)
        y -= 19 * u
    s.button(x0 + 8 * u, y - 36 * u, right - 8 * u, y - 6 * u, ("note", "done"), o.HOT)
    o._write("Done", x0 + (wide - o._width("Done", size)) / 2, y - 25 * u, size, o.TEXT)
