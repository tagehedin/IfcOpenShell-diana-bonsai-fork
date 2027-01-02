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

"""The card beside the object that is clicked: what is done to it most with the tool that is in hand. With Explore it is
looked at, measured and hidden, with a tool that builds it is changed.

To add or take away a choice, change CARDS, or EXPLORING for Explore. A new kind of choice is one line in ITEMS and the functions it names.
"""

import ast
import math
import operator
import re
import time
from collections.abc import Callable
from typing import Any, NamedTuple, Optional

import bpy
import bpy_extras.view3d_utils
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.representation
import ifcopenshell.util.type
import ifcopenshell.util.unit
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.curtain_wall import operator as glass
from bonsai.bim.module.frame import operator as frames
from bonsai.bim.module.rafters import operator as rafters
from bonsai.bim.module.railing import operator as railings
from bonsai.bim.module.roof_parts import walls as roof_walls
from bonsai.bim.module.roof_parts.builder import data_of as roof_part
from bonsai.bim.module.roof_parts.operator import THINGS as ROOF_PARTS

from . import block_card, build, build_here, cabinet_card, explore_menu, modes

NUMBER = "NUMBER"  # a length: a click opens it for typing
CHOICE = "CHOICE"  # a text: a click does something about it
FACT = "FACT"  # only shown
BUTTON = "BUTTON"


class Item(NamedTuple):
    label: str
    kind: str
    read: Optional[Callable[[bpy.types.Object, Any], Any]]  # metres or a text; None: not for this object
    do: Optional[Callable] = None  # NUMBER: (metres), the others: ()
    about: str = "Change this object"
    least: float = 0.001  # NUMBER: what may be typed


NOT_BUILT = "Not built yet: it only shows where the button will be"


def soon(label: str) -> Item:
    """A button that holds the place of something that is still to be built."""
    return Item(label, BUTTON, None, None, NOT_BUILT)


# --- reading ---------------------------------------------------------------------------------------------------


def _unit() -> float:
    return ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())


def _extrusion(element):
    body = ifcopenshell.util.representation.get_representation(element, "Model", "Body", "MODEL_VIEW")
    return tool.Model.get_extrusion(body) if body else None


def _wall_length(obj, element) -> float | None:
    from bonsai.bim.module.model import curved_wall

    if tool.Model.get_usage_type(element) != "LAYER2" or curved_wall.is_curved(element):
        return None
    start, end = tool.Model.get_wall_axis(obj)["reference"]
    return (end - start).length


def _wall_height(obj, element) -> float | None:
    if tool.Model.get_usage_type(element) != "LAYER2" or not (extrusion := _extrusion(element)):
        return None
    _x, y, z = extrusion.ExtrudedDirection.DirectionRatios
    return abs(extrusion.Depth * _unit() * math.cos(math.atan2(y, z)))


def _profile_length(obj, element) -> float | None:
    if tool.Model.get_usage_type(element) != "PROFILE" or not (extrusion := _extrusion(element)):
        return None
    return extrusion.Depth * _unit()


def _thickness(obj, element) -> float | None:
    if tool.Model.get_usage_type(element) != "LAYER3":
        return None
    return tool.Model.get_material_layer_parameters(element)["thickness"] or None


def _size(obj, element) -> str | None:
    width, height = element.OverallWidth, element.OverallHeight
    return f"{width * _unit() * 1000:.0f} x {height * _unit() * 1000:.0f}" if width and height else None


def _in_curtain_wall(element) -> bool:
    from bonsai.bim.module.curtain_wall import builder

    return builder.is_own_filling(element)


def _type_name(obj, element) -> str | None:
    if _in_curtain_wall(element) or not _types_for(element):
        return None
    of_type = ifcopenshell.util.element.get_type(element)
    return (of_type.Name or "Unnamed") if of_type else "None"


def _types_for(element) -> list:
    if of_type := ifcopenshell.util.element.get_type(element):
        return tool.Ifc.get().by_type(of_type.is_a())
    found = {}
    for name in ifcopenshell.util.type.get_applicable_types(element.is_a(), tool.Ifc.get_schema()):
        found.update({t.id(): t for t in tool.Ifc.get().by_type(name)})
    return list(found.values())


def _fills(obj, element) -> bool | None:
    return bool(element.FillsVoids) or None


def _spacing(obj, element) -> float | None:
    from bonsai.bim.module.model import fill_repeat

    return fill_repeat.spacing(obj) if _slides(obj, element) else None


def _repeat(metres: float) -> None:
    bpy.ops.bim.fork_repeat_filling("EXEC_DEFAULT", True, distance=metres * 1000)


def _slides(obj, element) -> bool | None:
    return bool(element.FillsVoids and not _in_curtain_wall(element)) or None


def _copies(obj, element) -> bool | None:
    return not _in_curtain_wall(element) or None


def _is_layered_wall(obj, element) -> bool | None:
    return tool.Model.get_usage_type(element) == "LAYER2" or None


def _above_storey(obj, element) -> float | None:
    storey = ifcopenshell.util.element.get_container(element)
    if storey is None or not storey.is_a("IfcBuildingStorey") or _in_curtain_wall(element):
        return None
    return obj.matrix_world.translation.z - ifcopenshell.util.placement.get_storey_elevation(storey) * _unit()


def _inset(obj, element) -> float | None:
    from bonsai.bim.module.model import fill_inset

    return None if _in_curtain_wall(element) else fill_inset.measure_inset(obj)


def _has_outline(obj, element) -> bool | None:
    return bool(tool.Model.get_usage_type(element) == "LAYER3" and _extrusion(element)) or None


def _piece(element) -> dict | None:
    """What a piece of furniture or a plant is made from."""
    from bonsai.bim.module.furniture import builder

    return builder.data_of(element) if element.is_a("IfcElement") else None


def _of_piece(prop: str) -> Callable:
    def read(obj, element):
        data = _piece(element)
        return data[prop] / 1000 if data else None

    return read


def _change_piece(prop: str) -> Callable:
    return lambda metres: bpy.ops.bim.fork_simple_piece_size("EXEC_DEFAULT", True, prop=prop, value=metres * 1000)


def alike(element) -> list[bpy.types.Object]:
    """The others of its type that can be seen, on any storey."""
    of_type = ifcopenshell.util.element.get_type(element)
    others = ifcopenshell.util.element.get_types(of_type) if of_type else ()
    found = [tool.Ifc.get_object(e) for e in others if e != element]
    return [o for o in found if o is not None and o.visible_get()]


def _thing_that_makes(element) -> str:
    """The tool on the bar that makes one more like this; empty when there is none."""
    from . import pieces

    if data := _piece(element):
        return next((thing for thing in pieces.FIRST if data["kind"] in dict(pieces.of(thing))), "")
    if (of_type := ifcopenshell.util.element.get_type(element)) is not None:
        return build.thing_of(of_type)
    return "GLASS" if element.is_a("IfcCurtainWall") else ""


def _can_have_another(obj, element):
    return True if _thing_that_makes(element) else None


def _another() -> None:
    """Take the tool that made it, with its type and its size, and start."""
    from . import pieces

    _obj, element = subject(bpy.context)
    thing, of_type = _thing_that_makes(element), ifcopenshell.util.element.get_type(element)
    if data := _piece(element):
        pieces.choose(thing, data["kind"])
        for prop in ("width", "depth", "height"):  # the kind has set its usual size
            if hasattr(pieces.props(), prop):
                setattr(pieces.props(), prop, data[prop])
        bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing=thing, draw=True)
        return
    typed = of_type is not None and bool(build.ALL[thing][2])
    bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing=thing, type_id=of_type.id() if typed else 0, draw=True)


def _plant() -> None:
    bpy.ops.bim.fork_simple_piece("INVOKE_DEFAULT", thing="PLANTS", kind="TREE")


def _has_alike(obj, element):
    return True if alike(element) else None


def _select_alike() -> None:
    context = bpy.context
    for obj in alike(subject(context)[1]):
        obj.select_set(True)


def _on_ground(kind: str) -> Callable:
    return lambda: bpy.ops.bim.fork_simple_piece(thing="GROUND", kind=kind)


def _is_ground(element) -> bool:
    from bonsai.bim.module.terrain import builder

    return element.is_a() in ("IfcGeographicElement", "IfcBuildingElementProxy") and bool(builder.data_of(element))


def _cloud_of(element) -> str | None:
    """The change memo of a revision cloud, "" when it has none. None: it is something else."""
    from bonsai.bim.module.revision import clouds, core

    if not clouds.is_ours(element):
        return None
    return core.label(memo) if (memo := clouds.memo_of(element)) else ""


def _plain_name(element) -> str:
    """What the user calls it, for objects that have no card of their own."""
    from bonsai.bim.module.furniture import logic

    if data := _piece(element):
        return logic.KINDS[data["kind"]][0]
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", element.is_a()[3:])


def _pool_data(element) -> dict | None:
    from bonsai.bim.module.pool import builder

    return builder.data_of(element)


def _of_pool(what: str) -> Callable:
    def read(obj, element) -> float | None:
        data = _pool_data(element)
        return data[what] / 1000 if data else None

    return read


def _change_pool(what: str) -> Callable:
    return lambda metres: bpy.ops.bim.fork_change_pool("EXEC_DEFAULT", True, what=what, value=metres * 1000)


def _block(element) -> dict | None:
    """What a block of a town is made of."""
    if element is None or not element.is_a("IfcBuildingElementProxy"):
        return None
    from bonsai.bim.module.town import builder

    data = builder.data_of(element)
    return data if data and data["role"] == "BLOCK" else None


def _of_block(what: str) -> Callable:
    def read(obj, element) -> float | str | None:
        from bonsai.bim.module.town import logic

        if (data := _block(element)) is None or (
            what in ("depth", "corner") and data["pattern"] in ("SOLID", "GARDEN")
        ):
            return None
        return logic.PATTERNS[data["pattern"]][0] if what == "pattern" else data[what]

    return read


def _change_block(what: str) -> Callable:
    return lambda metres: bpy.ops.bim.fork_town_change("EXEC_DEFAULT", True, what=what, value=metres * 1000)


FLATS = {"ROAD": "Road", "RAILWAY": "Railway", "PARK": "Park", "SEA": "Sea", "LAND": "Land"}


def _flat(element) -> dict | None:
    """What a road, a park, the sea or the land of a town is made of."""
    if element is None or not element.is_a("IfcElement") or element.is_a() not in (
        "IfcCivilElement", "IfcGeographicElement", "IfcBuildingElementProxy"
    ):  # fmt: skip
        return None
    from bonsai.bim.module.town import builder

    return builder.flat_of(element)


def _road_width(obj, element) -> float | None:
    data = _flat(element)
    return float(data["width"]) if data and "width" in data else None


def _set_road_width(metres: float) -> None:
    bpy.ops.bim.fork_town_width("EXEC_DEFAULT", True, value=metres * 1000)


def _road_length(obj, element) -> str | None:
    if not (data := _flat(element)) or "line" not in data:
        return None
    line = data["line"]
    return f"{sum(math.dist(a, b) for a, b in zip(line, line[1:])):,.0f} m".replace(",", " ")


def _flat_area(obj, element) -> str | None:
    if not (data := _flat(element)):
        return None
    from bonsai.bim.module.town import builder

    area = builder.outline_of(data).area
    return f"{area / 10000:,.1f} ha".replace(",", " ") if area > 10000 else f"{area:,.0f} m²".replace(",", " ")


def _next_pattern() -> None:
    """The one after that of the first selected block, for them all."""
    from bonsai.bim.module.town import logic, operator

    kinds = [k for k in logic.PATTERNS if k != "MIXED"]
    now = _block(operator.chosen_blocks(bpy.context)[0])["pattern"]
    pattern = kinds[(kinds.index(now) + 1) % len(kinds)]
    bpy.ops.bim.fork_town_change("EXEC_DEFAULT", True, what="pattern", pattern=pattern)


def _has_own_hole(obj, element) -> bool | None:
    from bonsai.bim.module.pool import operator

    return bool(_has_outline(obj, element) and operator.own_holes(element)) or None


def _glass_height(obj, element) -> float | None:
    from bonsai.bim.module.curtain_wall import builder

    data = builder.data_of(element)
    return float(data["settings"]["height"]) / 1000 if data else None


def _set_glass_height(metres: float) -> None:
    bpy.ops.bim.fork_simple_glass_height("EXEC_DEFAULT", True, height=metres * 1000)


def _pane(name: str, **settings) -> Callable:
    return lambda: getattr(bpy.ops.bim, name)("EXEC_DEFAULT", True, **settings)


def _all_panes() -> None:
    from bonsai.bim.module.curtain_wall import panels

    wall = subject(bpy.context)[1]
    panels.pick(wall, [p.key for p in panels.layout_of(wall).parts if p.grid])


def _leave_panes() -> None:
    from bonsai.bim.module.curtain_wall import panels

    panels.leave()


def panes(element) -> "Card | None":
    """While panes of a curtain wall are picked, the card is about them."""
    from bonsai.bim.module.curtain_wall import panels

    if not panels.is_running or not element.is_a("IfcCurtainWall") or (layout := panels.layout_of(element)) is None:
        return None
    picked = panels.picked(element)
    kinds = {p.kind for p in layout.parts if p.key in picked}
    keys = [k for k in PANES if not (len(kinds) == 1 and k == f"PANE_{next(iter(kinds))}")] if picked else []
    keys += ["PANE_MERGE"] if len(picked) > 1 else []
    keys += ["PANE_FLIP", "PANE_HINGES"] if any("DOOR" in kind for kind in kinds) else []
    keys += ["PANE_ALL", "PANE_DONE"]
    now = "Click a Pane" if not picked else f"{len(picked)} Panes" if len(picked) > 1 else "Pane"
    if len(kinds) == 1:
        now += f": {ITEMS[f'PANE_{next(iter(kinds))}'].label}"
    return Card(
        [tool.Ifc.get_object(element)], ("PANES", element.id()), now, [(k, ITEMS[k], True) for k in keys], beside=True
    )


def _is_free(obj, element) -> bool | None:
    """Can it be turned by itself? Not what sits in a wall or is drawn between points."""
    if any(element.is_a(c) for c in ("IfcCurtainWall", "IfcStair", "IfcRamp", "IfcRailing", "IfcRoof")):
        return None
    return not (element.FillsVoids or tool.Model.get_usage_type(element) in ("LAYER2", "LAYER3")) or None


def _is_handed(obj, element) -> bool | None:
    from bonsai.bim.module.furniture.operator import MirrorPiece

    return MirrorPiece.handed(obj, element) or None


def _can(name: str) -> Callable:
    """For a tool of its own that knows which objects it is for."""
    return lambda obj, element: getattr(bpy.ops.bim, name).poll() or None


def _is_roof_slab(element) -> bool:
    return element.is_a("IfcSlab") and ifcopenshell.util.element.get_predefined_type(element) == "ROOF"


def _is_of_stair(element) -> bool:
    whole = ifcopenshell.util.element.get_aggregate(element) or element
    return whole.is_a("IfcStair") or element.is_a("IfcStairFlight")


def _gets_a_sheet(element) -> bool:
    """Doors, windows and stairs have sheets of their own kind, and walls and floors are drawn as types."""
    others = ("IfcDoor", "IfcWindow", "IfcWall", "IfcSlab", "IfcCovering")
    if element.is_a("IfcSlab") and not _is_ground(element):
        above = ifcopenshell.util.element.get_aggregate(element)
        small = ifcopenshell.util.element.get_type(element) is None  # a canopy, a bench of concrete
        return small or (above is not None and above.is_a("IfcElement") and not _is_of_stair(element))
    return not (any(element.is_a(c) for c in others) or _is_of_stair(element) or _is_ground(element))


def _shown_view(element):
    """The drawing that a section or elevation mark stands for."""
    drawing = tool.Drawing.get_annotation_element(element)
    return drawing if drawing and _is_drawing(drawing) else None


def _is_drawing(element) -> bool:
    return element.is_a("IfcAnnotation") and element.ObjectType == "DRAWING"


def _leads_to_view(obj, element) -> bool | None:
    return bool(_shown_view(element)) or None


def _bubbles(obj, element) -> str | None:
    from bonsai.bim.module.axis_grid import bubbles

    return bubbles.ENDS[bubbles.ends_of(element)] if element.ObjectType == "GRID" else None


def _choose_bubbles() -> None:
    bpy.ops.wm.call_menu(name="BIM_MT_fork_grid_bubbles")


def _is_text(obj, element) -> bool | None:
    return ifcopenshell.util.element.get_predefined_type(element) in ("TEXT", "TEXT_LEADER") or None


def _linked_tag(obj, element) -> str | None:
    from bonsai.bim.module.drawing_tags import linked

    return linked.card(element)


def _is_cloud(obj, element) -> bool | None:
    from bonsai.bim.module.revision import clouds

    return clouds.is_ours(element) or None


# --- doing -----------------------------------------------------------------------------------------------------
# Only the object of the card is selected when these run. True: an undo step of its own.


def _set_wall_length(metres: float) -> None:
    bpy.ops.bim.change_layer_length("EXEC_DEFAULT", True, length=metres)


def _set_wall_height(metres: float) -> None:
    bpy.ops.bim.change_extrusion_depth("EXEC_DEFAULT", True, depth=metres)


def _set_profile_length(metres: float) -> None:
    bpy.ops.bim.change_profile_depth("EXEC_DEFAULT", True, depth=metres)


def _storey(obj, element) -> str | None:
    from . import to_storey

    return to_storey.name(obj, element)


def _choose_storey() -> None:
    from . import to_storey

    to_storey.choose()


def _choose_type() -> None:
    bpy.ops.bim.fork_simple_type("INVOKE_DEFAULT")


def type_to_edit(now) -> tuple[str, int] | None:
    """(thing, id of the type) behind Edit on the line of the type; None when the objects have different types."""
    elements = [tool.Ifc.get_entity(obj) for obj in now.objects]
    found = {ifcopenshell.util.element.get_type(e) for e in elements if e is not None}
    if len(found) != 1 or (element_type := found.pop()) is None:
        return None
    thing = build.thing_of(element_type)
    return (thing, element_type.id()) if thing else None


def _add_door() -> None:
    bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing="DOOR", again=False)


def _add_window() -> None:
    bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing="WINDOW", again=False)


def _set_above_storey(metres: float) -> None:
    tool.Model.get_model_props().wall_offset_from_level = metres
    bpy.ops.bim.change_wall_offset("EXEC_DEFAULT", True)


def _set_inset(metres: float) -> None:
    tool.Model.get_model_props().fill_inset = metres
    bpy.ops.bim.apply_fill_inset("EXEC_DEFAULT", True)


def _run(name: str, **settings) -> Callable:
    """A command of Bonsai that asks for what it needs."""
    return lambda: getattr(bpy.ops.bim, name)("INVOKE_DEFAULT", True, **settings)


def _roof_sizes() -> None:
    bpy.ops.bim.fork_roof_part_take("EXEC_DEFAULT", True)
    bpy.ops.bim.fork_simple_settings("INVOKE_DEFAULT", thing="ROOF_PARTS")


def _hotkey(key: str) -> Callable:
    return lambda: bpy.ops.bim.hotkey("INVOKE_DEFAULT", True, hotkey=key)


def _turn() -> None:
    obj = bpy.context.active_object
    if tool.Model.get_usage_type(tool.Ifc.get_entity(obj)) == "PROFILE":
        # round the upright one of its own axes: a column spins, a beam swings to another direction in the plan
        upright = max(range(3), key=lambda i: abs(obj.matrix_world.col[i].normalized().z))
        bpy.ops.bim.rotate_90("EXEC_DEFAULT", True, axis="XYZ"[upright])
        return
    place = tuple(obj.matrix_world.translation)
    bpy.ops.transform.rotate("EXEC_DEFAULT", True, value=math.pi / 2, orient_axis="Z", center_override=place)


def _open_view() -> None:
    if drawing := _shown_view(subject(bpy.context)[1]):
        bpy.ops.bim.activate_drawing("EXEC_DEFAULT", True, drawing=drawing.id())


def _flip() -> None:
    bpy.ops.bim.flip_fill("EXEC_DEFAULT", True)


def _has_hinges(obj, element) -> bool | None:
    """Every door has the button, and says so when it slides; of the windows only those it does something to."""
    from bonsai.bim.module.model import door_hinge

    return element.is_a("IfcDoor") or door_hinge.has_other_side(element) or None


def _hinges() -> None:
    bpy.ops.bim.fork_change_hinge_side("EXEC_DEFAULT", True)


def _clip() -> None:
    bpy.ops.bim.fork_simple_clip("EXEC_DEFAULT", True)


def _hide() -> None:
    bpy.ops.bim.fork_simple_hide("EXEC_DEFAULT", True)


def _hide_class() -> None:
    bpy.ops.bim.fork_simple_hide("EXEC_DEFAULT", True, whole_class=True)


def _show_only() -> None:
    bpy.ops.bim.fork_simple_hide("EXEC_DEFAULT", True, others=True)


def _show_only_class() -> None:
    bpy.ops.bim.fork_simple_hide("EXEC_DEFAULT", True, whole_class=True, others=True)


def _read() -> None:
    from bonsai.bim.module.project import hidden_list

    obj, element = subject(bpy.context)
    again = hidden_list.queried(bpy.context.scene) == element.GlobalId
    hidden_list.query(bpy.context, None if again else obj)
    tool.Blender.set_active_object(obj)  # the card stays


def _vaulted(element) -> dict | None:
    """What a vaulted roof or an arch is made of."""
    if element is None or not (element.is_a("IfcRoof") or element.is_a("IfcBeam")):
        return None
    from bonsai.bim.module.vaulted_roof import builder

    data = builder.data_of(element)
    return data if data and data["role"] in ("ROOF", "ARCH") else None


def _roof_line(data: dict) -> int:
    return min(bpy.context.window_manager.fork_vaulted_roof.line, len(data["lines"]) - 1)


def _of_vaulted(what: str) -> Callable:
    def read(obj, element) -> float | str | None:
        from bonsai.bim.module.vaulted_roof import builder, operator

        data = _vaulted(element)
        if not data:
            return None
        if data["role"] == "ARCH":
            return data.get(what)
        at, count = _roof_line(data), len(data["lines"])
        if what == "line":
            return f"{at + 1} of {count}"
        if what == "mosaic":
            return operator.MOSAICS[data["mosaic"]] if count > 1 else None
        if what == "colour":
            return data.get("colour", builder.PLAIN).capitalize() if count > 1 and data["mosaic"] == "PLAIN" else None
        if what == "rise" and at == count - 1:  # nothing spans from the last one
            return None
        if what in data["lines"][at]:
            value = data["lines"][at][what]
            return operator.CURVES[value] if what == "curve" else value
        return data.get(what)

    return read


def _change_vaulted(what: str) -> Callable:
    return lambda metres: bpy.ops.bim.fork_vaulted_roof_change("EXEC_DEFAULT", True, what=what, value=metres * 1000)


def _next_roof_line() -> None:
    props = bpy.context.window_manager.fork_vaulted_roof
    data = _vaulted(tool.Ifc.get_entity(bpy.context.active_object))
    props.line = (_roof_line(data) + 1) % len(data["lines"])
    forget_seen()


def _next_vaulted(what: str) -> Callable:
    def do() -> None:
        from bonsai.bim.module.vaulted_roof import builder, operator

        data = _vaulted(tool.Ifc.get_entity(bpy.context.active_object))
        names = list(operator.MOSAICS if what == "mosaic" else operator.CURVES)
        now = data[what] if what == "mosaic" else data["lines"][_roof_line(data)][what]
        choice = names[(names.index(now) + 1) % len(names)]
        if choice == "PICTURE" and not builder.has_picture(data):
            choice = names[(names.index(choice) + 1) % len(names)]
        bpy.ops.bim.fork_vaulted_roof_change("EXEC_DEFAULT", True, what=what, choice=choice)

    return do


def _choose_colour() -> None:
    from bonsai.bim.module.vaulted_roof import logic

    def draw(menu, context):
        row = menu.layout.row()
        columns = row.column(), row.column()
        for i, name in enumerate(logic.PALETTE):
            column = columns[i * 2 // len(logic.PALETTE)]
            change = column.operator("bim.fork_vaulted_roof_change", text=name.capitalize())
            change.what, change.choice = "colour", name

    bpy.context.window_manager.popup_menu(draw, title="Colour of the Tiles")


def _base_point(element) -> dict | None:
    from bonsai.bim.module.base_point import builder

    return builder.data_of(element)


def _choose_discipline() -> None:
    from bonsai.bim.module.base_point import logic

    def draw(menu, context):
        for letter, (about, _eighth, _colour) in logic.DISCIPLINES.items():
            menu.layout.operator("bim.fork_base_point", text=f"{letter}  {about}").discipline = letter

    bpy.context.window_manager.popup_menu(draw, title="Whose Model")


def _renew_base_point() -> None:
    _obj, element = subject(bpy.context)
    bpy.ops.bim.fork_base_point("EXEC_DEFAULT", True, discipline=_base_point(element)["Discipline"])


def _of_base_point(key: str, form: str = "{}") -> Callable:
    def read(obj, element) -> str | None:
        found = (_base_point(element) or {}).get(key)
        return None if found is None else form.format(found)

    return read


def _axis_name(obj, element) -> str:
    return element.AxisTag or "-"


def _axis_distance(way: int) -> Callable:
    """To the next axis; the last one has only the one before it."""

    def read(obj, element) -> float | None:
        from bonsai.bim.module.axis_grid import builder

        found = builder.distance(element)
        return found[0] if found and found[1] == way else None

    return read


def _axis_past(end: int) -> Callable:
    def read(obj, element) -> float | None:
        from bonsai.bim.module.axis_grid import builder

        found = builder.past(element)[end]
        return found[1] if found else None

    return read


def _axis_past_name(end: int) -> Callable:
    def read(obj, element) -> str:
        from bonsai.bim.module.axis_grid import builder

        found = builder.past(element)[end]
        return f"Past {found[0]}" if found else "Past"

    return read


_AXIS_ENDS = {"AXIS_START": 0, "AXIS_END": 1}


def _set_axis_past(what: str) -> Callable:
    return lambda metres: bpy.ops.bim.fork_grid_change("EXEC_DEFAULT", True, what=what, value=metres * 1000)


def _change_axis(what: str) -> Callable:
    return lambda: bpy.ops.bim.fork_grid_change("EXEC_DEFAULT", True, what=what)


def _set_axis_distance(metres: float) -> None:
    bpy.ops.bim.fork_grid_change("EXEC_DEFAULT", True, what="DISTANCE", value=metres * 1000)


def _has_pattern(obj, element) -> bool | None:
    from bonsai.bim.module.surface_pattern import core

    return True if any(core.sides(element)) else None


def _read_grid() -> None:
    """An axis is no object of its own in IFC: what is known is known about its grid."""
    from bonsai.bim.module.axis_grid import builder
    from bonsai.bim.module.project import hidden_list

    obj, element = subject(bpy.context)
    grid = builder.grid_of(element)
    again = hidden_list.queried(bpy.context.scene) == grid.GlobalId
    hidden_list.query(bpy.context, None if again else tool.Ifc.get_object(grid))
    tool.Blender.select_and_activate_single_object(bpy.context, obj)


def _identity(element):
    """An axis has no GlobalId."""
    return element.id() if element.is_a("IfcGridAxis") else element.GlobalId


def forget_seen() -> None:
    global _seen
    _seen = (None, 0.0, None)


def _open_measuring() -> None:
    global measuring
    found = subject(bpy.context)
    measuring = "" if not found or measuring == found[1].GlobalId else found[1].GlobalId


def _measure(index: int) -> Callable:
    def do() -> None:
        found = subject(bpy.context)
        explore_menu.start(explore_menu.MEASURE, index)
        if found:  # some of the tools let go of it; the card is wanted again afterwards
            found[0].select_set(True)

    return do


# --- the choices -----------------------------------------------------------------------------------------------


SEEN = "Look at the building. Nothing in the project changes"
# as often as they are used
PANE_ORDER = ("GLASS", "DOOR", "DOUBLE_DOOR", "WINDOW", "SOLID", "FROSTED", "SOLID_DOOR", "OPEN", "BLOCKS", "GRATING")
ITEMS = {
    "BLOCK_NAME": Item("Block", CHOICE, None, lambda: block_card.rename(), "Give it another name. Every copy follows"),
    "BLOCK_COPIES": Item("Used", CHOICE, None, _run("select_block_copies"), "Select every copy of it"),
    "BLOCK_INSIDE": Item("In Block", FACT, None),
    "BLOCK_LIES": Item("Lies", FACT, None),
    "BLOCK_EDIT": Item("Edit Block", BUTTON, None, _run("enter_block_edit"), "Change this copy with the usual tools. Every copy follows when you finish (Tab)"),
    "BLOCK_MIRROR": Item("Mirror", BUTTON, None, _run("mirror_block_instance"), "Turn the copy into its mirror image, where it stands"),
    "BLOCK_TURN": Item("Turn 90", BUTTON, None, _run("fork_block_turn"), "A quarter about the point it is held by"),
    "BLOCK_ANOTHER": Item("Put Down Another", BUTTON, None, lambda: block_card.another(), "Take the Block tool with this one, turned and mirrored as it is here"),
    "BLOCK_UNIQUE": Item("Make Unique", BUTTON, None, _run("make_block_copy_unique"), "Make a block of its own of this copy. The others stay as they are"),
    "BLOCK_ALIKE": Item("Link Alike", BUTTON, None, _run("fork_link_alike"), "Find what is the same already, on all storeys, and make copies of this block of it. Nothing moves"),
    "BLOCK_ORIGIN": Item("Move Origin", BUTTON, None, _run("fork_block_origin"), "Click the point it is held by when it is put down. Nothing that is built moves"),
    "BLOCK_DISSOLVE": Item("Dissolve", BUTTON, None, _run("dissolve_block"), "Make ordinary things of this copy. They no longer follow the others"),
    "BLOCK_LEAVE_OUT": Item("Leave Out Here", BUTTON, None, _run("exclude_from_block_copy"), "Take it away in this copy only. The other copies keep it"),
    "BLOCK_MAKE": Item("Make Block", BUTTON, None, _run("create_block", at_corner=True), "Keep them together, to be repeated. Change one copy and all follow"),
    "LENGTH": Item("Length", NUMBER, _wall_length, _set_wall_length),
    "HEIGHT": Item("Height", NUMBER, _wall_height, _set_wall_height),
    "COLUMN_HEIGHT": Item("Height", NUMBER, _profile_length, _set_profile_length),
    "BEAM_LENGTH": Item("Length", NUMBER, _profile_length, _set_profile_length),
    "ABOVE": Item("Base", NUMBER, _above_storey, _set_above_storey, least=-1000),
    "LEVEL": Item("Level", NUMBER, _above_storey, _set_above_storey, "Height of its top above the storey", least=-1000),
    "SILL": Item("Sill", NUMBER, _above_storey, _set_above_storey, least=-1000),
    "INSET": Item("Inset", NUMBER, _inset, _set_inset, least=-10),
    "THICKNESS": Item("Thickness", FACT, _thickness),
    "SIZE": Item("Size", FACT, _size),
    "TYPE": Item("Type", CHOICE, _type_name, _choose_type, "Choose another type"),
    "STOREY": Item("Storey", CHOICE, _storey, _choose_storey, "Move it to another storey. The base stays the same"),
    "DOOR": Item("Add Door", BUTTON, None, _add_door, "Take the Door tool and put one in this wall"),
    "WINDOW": Item("Add Window", BUTTON, None, _add_window, "Take the Window tool and put one in this wall"),
    "FLIP_WALL": Item(
        "Flip Side", BUTTON, _is_layered_wall, _run("fork_flip_wall"), "Turn the wall over to the other side of its line"
    ),
    "FLIP": Item("Flip Side", BUTTON, _fills, _flip, "Let it face the other side of the wall"),
    "HINGES": Item("Hinge Side", BUTTON, _has_hinges, _hinges, "Hang it on the other side"),
    "SLIDE": Item("Slide", BUTTON, _slides, _run("slide_filling"), "Move it along the wall with the mouse, or type mm"),
    "REPEAT": Item("Repeat Every", NUMBER, _spacing, _repeat, "Type a distance from middle to middle: the wall is filled with more of it", 0.05),
    "OUTLINE": Item("Edit Outline", BUTTON, _has_outline, _run("enable_editing_extrusion_profile"), "Move, add and take away corners. Tab when done"),
    "ROOF": Item("Slope Into Roof", BUTTON, _can("fork_slope_into_roof"), _run("fork_slope_into_roof")),
    "ROOF_MEET": Item("Meet in a Hip", BUTTON, _can("fork_roof_meet"), _run("fork_roof_meet"), "Move the nearest side of each to the line where both have the same height: a hip, a valley or a ridge"),
    "ROOF_PART": Item("Sizes", BUTTON, _can("fork_roof_part_take"), _roof_sizes, "Take its tool and its sizes, and show them. Change them there, for it and for the next ones"),
    "EDIT_STAIR": Item("Edit Stair", BUTTON, _can("fork_turning_stair_edit"), _run("fork_turning_stair_edit")),
    "TURN_STAIR": Item("Turn Other Way", BUTTON, _can("fork_turning_stair_flip"), _run("fork_turning_stair_flip")),
    "STAIR_SHEET": Item(
        "Stair Sheet",
        BUTTON,
        lambda obj, element: _is_of_stair(element) or None,
        _run("fork_stair_sheets", selected=True),
        "A section through the whole stairwell and a plan of every storey, with measures, on a sheet",
    ),
    "OBJECT_SHEET": Item(
        "Object Sheet",
        BUTTON,
        lambda obj, element: _gets_a_sheet(element) or None,
        _run("fork_object_sheet"),
        "A plan, a view from the front and a section of it, with measures, on a sheet",
    ),
    "EDIT_RAMP": Item("Edit Ramp", BUTTON, _can("fork_ramp_edit"), _run("fork_ramp_edit")),
    "EDIT_RAIL": Item("Edit Rail", BUTTON, _can("fork_bent_rail_edit"), _run("fork_bent_rail_edit")),
    "FRAME": Item("Frame", CHOICE, lambda obj, element: frames.words(element), _run("fork_frame"), "Work out what holds it up: sizes and price of a frame of timber or concrete"),
    "RAFTERS": Item("Rafters", CHOICE, lambda obj, element: rafters.words(element), _run("fork_rafters"), "Size, spacing and rows of the rafters of this slope. They follow the roof"),
    "RAFTERS_REMOVE": Item("Remove Rafters", BUTTON, _can("fork_rafters_remove"), _run("fork_rafters_remove"), "Take away all rafters of the slope. The roof stays"),
    "RAFTERS_LIST": Item("Timber List", BUTTON, _can("fork_rafters_list"), _run("fork_rafters_list"), "Number and lengths of all roof timbers, in Excel beside the project"),
    "RAFTER_LENGTH": Item("Length", FACT, lambda obj, element: rafters.length_words(element)),
    "FRAME_SHOW": Item("Show Frames", BUTTON, lambda obj, element: frames.has_frame(element), _run("fork_frame_show"), "Hide everything but the frames, or show the building again"),
    "FRAME_USE": Item("Used", FACT, lambda obj, element: frames.use_words(element)),
    "FRAME_PRICE": Item("Price", FACT, lambda obj, element: frames.part_price(element)),
    "RAILING_LENGTH": Item("Length", NUMBER, lambda obj, element: railings.length_of(element), lambda metres: bpy.ops.bim.fork_railing_length("EXEC_DEFAULT", True, length=metres), least=0.05),
    "RAILING_RULES": Item("Rules", CHOICE, lambda obj, element: railings.rules_words(element), _run("fork_railing_rules"), "What the Swedish building rules say about this railing"),
    "RAILING_STRETCH": Item("Longer, Shorter", BUTTON, _can("fork_railing_edit"), _run("fork_railing_stretch"), "Click an end and move it. On a stair it keeps following the steps"),
    "RAILING_EXTEND": Item("Extend Handrail", BUTTON, _can("fork_railing_edit"), _run("fork_handrail_extend"), "Let the handrail go on 300 mm, in a piece of its own"),
    "EXTENSION_LENGTH": Item("Length", NUMBER, lambda obj, element: railings.extension_length(element), lambda metres: bpy.ops.bim.fork_handrail_extension_length("EXEC_DEFAULT", True, length=metres), least=0.01),
    "EXTENSION_GOES": Item("Goes", CHOICE, lambda obj, element: railings.extension_words(element), _run("fork_handrail_extension"), "Straight on, round a corner, turned in or down"),
    "EXTENSION_LINE": Item("Draw Line", BUTTON, _can("fork_handrail_extension"), _run("fork_railing_draw", extension=True), "Click the line it follows, from the end of the handrail"),
    "RAILING_GATE": Item("Add Gate", BUTTON, _can("fork_railing_edit"), _run("fork_railing_gate_add"), "Click where a gate comes in the railing. Type its width"),
    "GATE_WIDTH": Item("Width", NUMBER, lambda obj, element: railings.gate_width(element), lambda metres: bpy.ops.bim.fork_railing_gate_width("EXEC_DEFAULT", True, width=metres), least=0.3),
    "GATE_OPENS": Item("Gate", CHOICE, lambda obj, element: railings.gate_words(element), _run("fork_railing_gate"), "One leaf or two, how it hangs and opens, and where it stands"),
    "GATE_HINGE": Item("Hinge Side", BUTTON, _can("fork_railing_gate"), _run("fork_railing_gate_turn", what="hinge"), "Hang it on the other side"),
    "GATE_TURN": Item("Opens Other Way", BUTTON, _can("fork_railing_gate"), _run("fork_railing_gate_turn", what="opens"), "Let it open to the other side of the railing"),
    "RAILING_ENDS": Item("Ends, Position", BUTTON, _can("fork_railing_edit"), _run("fork_railing_edit"), "Posts at its ends, and how far it stands from its line"),
    "RAILING_LINE": Item("Redraw Line", BUTTON, _can("fork_railing_edit"), _run("fork_railing_draw", again=True), "Click a new line for this railing"),
    "RAILING_FLIP": Item("Flip Side", BUTTON, _can("fork_railing_flip"), _run("fork_railing_flip"), "Turn it over to the other side of its line"),
    "PANELS": Item("Panes, Doors", BUTTON, _can("fork_curtain_wall_panels"), _run("fork_curtain_wall_panels"), "Pick single panes and doors. Esc goes out"),
    "EDIT_GLASS": Item("Grid, Frame", BUTTON, _can("fork_curtain_wall_edit"), _run("fork_curtain_wall_edit")),
    "TURN": Item("Turn 90", BUTTON, _is_free, _turn),
    "PIECE_MIRROR": Item("Mirror", BUTTON, _is_handed, _run("fork_piece_mirror"), "Turn it into its mirror image, where it stands"),
    "PIECE_RENEW": Item("Rounded Shape", BUTTON, _can("fork_piece_renew"), _run("fork_piece_renew"), "All WCs and wash basins get the new, rounded shape"),
    "COPY": Item("Copy", BUTTON, _copies, _run("override_object_duplicate_move_macro"), "Make a copy and move it with the mouse"),
    "JOIN": Item("Join Corner", BUTTON, None, _hotkey("S_T"), "Let the two walls meet in a corner"),
    "MERGE": Item("Merge", BUTTON, None, _run("merge_wall"), "Make one wall of two in line"),
    "UNJOIN": Item("Unjoin", BUTTON, None, _run("unjoin_walls")),
    "HOLE": Item("Cut a Hole", BUTTON, _has_outline, _run("fork_cut_hole"), "Click round a hole through the floor, then Enter"),
    "FILL_OPENING": Item("Fill an Opening", BUTTON, _can("fork_wall_opening_fill"), _run("fork_wall_opening_fill"), "Take away the opening without a door that was made last"),
    "FILL_HOLE": Item("Fill a Hole", BUTTON, _has_own_hole, _run("fork_fill_hole"), "Take away the hole that was cut last"),
    "POOL_DEPTH": Item("Depth", NUMBER, _of_pool("depth"), _change_pool("depth"), least=0.05),
    "POOL_WATER": Item("Water", NUMBER, _of_pool("water"), _change_pool("water"), "How far below the floor the water lies", 0.0),
    "BLOCK_PATTERN": Item("Pattern", CHOICE, _of_block("pattern"), _next_pattern, "Where the buildings of the block stand. Click for the next pattern"),
    "BLOCK_HEIGHT": Item("Height", NUMBER, _of_block("height"), _change_block("height"), "Of the buildings", 2.0),
    "BLOCK_DEPTH": Item("Depth", NUMBER, _of_block("depth"), _change_block("depth"), "From the street to the garden", 4.0),
    "ROAD_WIDTH": Item("Width", NUMBER, _road_width, _set_road_width, "On both sides of its middle. Blocks in the way are cut", 2.0),
    "ROAD_LENGTH": Item("Length", FACT, _road_length, None, "Along its middle"),
    "FLAT_AREA": Item("Area", FACT, _flat_area, None, "Of the whole piece"),
    "BLOCK_CORNER": Item("Cut Corner", NUMBER, _of_block("corner"), _change_block("corner"), "Width of the cut across a corner", 0.0),
    "VAULT_LINE": Item("Line", CHOICE, _of_vaulted("line"), _next_roof_line, "The orange one: the values below are its own. Click for the next line"),
    "VAULT_START": Item("Start", NUMBER, _of_vaulted("start"), _change_vaulted("start"), "Height of the line where it starts", -100),
    "VAULT_MIDDLE": Item("Middle", NUMBER, _of_vaulted("middle"), _change_vaulted("middle"), "Height of the line half way", -100),
    "VAULT_END": Item("End", NUMBER, _of_vaulted("end"), _change_vaulted("end"), "Height of the line where it ends", -100),
    "VAULT_RISE": Item("Vault Rise", NUMBER, _of_vaulted("rise"), _change_vaulted("rise"), "Of the vault from this line to the next. Below 0: it hangs down", -50),
    "VAULT_CURVE": Item("Curve", CHOICE, _of_vaulted("curve"), _next_vaulted("curve"), "Soft or straight through its points"),
    "VAULT_MOSAIC": Item("Mosaic", CHOICE, _of_vaulted("mosaic"), _next_vaulted("mosaic"), "Colours of the tiles. With a picture under the model they can be taken from it"),
    "VAULT_COLOUR": Item("Colour", CHOICE, _of_vaulted("colour"), _choose_colour, "Of all the tiles"),
    "VAULT_TILE": Item("Tile", NUMBER, _of_vaulted("tile"), _change_vaulted("tile"), "Width of the tiles", 0.3),
    "VAULT_THICKNESS": Item("Thickness", NUMBER, _of_vaulted("thickness"), _change_vaulted("thickness"), least=0.02),
    "VAULT_RIBS": Item("Ribs Every", NUMBER, lambda obj, element: (_vaulted(element) or {}).get("ribs", 0.0), _change_vaulted("ribs"), "Timber arches under the vaults. 0: none", 0),
    "VAULT_BEAMS": Item("Seam Beams", BUTTON, None, lambda: bpy.ops.bim.fork_vaulted_roof_change("EXEC_DEFAULT", True, what="beams"), "Steel under every seam. It follows the roof. Again: away"),
    "VAULT_REMOVE": Item("Take Line Away", BUTTON, None, lambda: bpy.ops.bim.fork_vaulted_roof_change("EXEC_DEFAULT", True, what="remove"), "The orange line. The vaults beside it become one"),
    "ARCH_SPAN": Item("Span", FACT, lambda obj, element: f"{(_vaulted(element) or {}).get('span', 0) * 1000:.0f}"),
    "ARCH_RISE": Item("Rise", NUMBER, _of_vaulted("rise"), _change_vaulted("rise"), "From the feet to the top", 0.2),
    "ARCH_DEPTH": Item("Depth", NUMBER, _of_vaulted("deep"), _change_vaulted("deep"), "Between its two pipes", 0.2),
    "BASE_DISCIPLINE": Item("Discipline", CHOICE, _of_base_point("Discipline"), _choose_discipline, "Whose model this is. Each has its own eighth of the pie"),
    "BASE_DATE": Item("Date", FACT, _of_base_point("Date")),
    "BASE_EAST": Item("East", FACT, _of_base_point("Easting", "{:.3f}")),
    "BASE_NORTH": Item("North", FACT, _of_base_point("Northing", "{:.3f}")),
    "BASE_TURN": Item("Turned", FACT, _of_base_point("North", "{:.2f}°")),
    "BASE_MAP": Item("Place on the Map", BUTTON, None, _run("fork_base_point_map"), "Where on the map the origin is, and where north is"),
    "BASE_RENEW": Item("Bring Up to Date", BUTTON, None, _renew_base_point, "Today's date, and north and the place on the map as the project has them now"),
    "AXIS_NAME": Item("Name", CHOICE, _axis_name, _run("fork_grid_rename"), "Change its name, here and in the drawings"),
    "AXIS_NEXT": Item("To Next", NUMBER, _axis_distance(1), _set_axis_distance, "Between this axis and the next. Those after it move along. Walls and columns stay"),
    "AXIS_BEFORE": Item("To Previous", NUMBER, _axis_distance(-1), _set_axis_distance, "Between this axis and the one before it. Walls and columns stay"),
    "AXIS_START": Item("Past the First", NUMBER, _axis_past(0), _set_axis_past("START"), "How far it goes on past the first axis it crosses. Below zero: it stops before that one. Several selected: they end in line", -1000.0),
    "AXIS_END": Item("Past the Last", NUMBER, _axis_past(1), _set_axis_past("END"), "How far it goes on past the last axis it crosses. Below zero: it stops before that one. Several selected: they end in line", -1000.0),
    "AXIS_ADD": Item("Add Axis", BUTTON, None, _change_axis("ADD"), "One more after this one: half way to the next, or as far on as the one before"),
    "AXIS_COLUMNS": Item("Add Columns", BUTTON, None, lambda: bpy.ops.bim.fork_grid_columns("EXEC_DEFAULT", True), "Place the column type that was chosen last wherever this grid's axes cross"),
    "AXIS_REMOVE": Item("Take Axis Away", BUTTON, None, _change_axis("REMOVE"), "Only this one"),
    "GRID_REMOVE": Item("Take Grid Away", BUTTON, None, _run("fork_grid_remove"), "All its axes. Asks first"),
    "GRID_READ": Item("Info", BUTTON, None, _read_grid, "Show what the project says about the grid, bottom left. Again: away"),
    "GROUND_LINE": Item("Height Line", BUTTON, None, _on_ground("LINE"), "Draw a line where the ground has the height in the row"),
    "GROUND_AREA": Item("Level Ground", BUTTON, None, _on_ground("AREA"), "Draw round a level piece: a street, a lawn, a terrace"),
    "GROUND_STREAM": Item("Stream", BUTTON, None, _on_ground("STREAM"), "Draw water that runs over the ground"),
    "GROUND_FIT": Item("Fit to Building", BUTTON, None, lambda: bpy.ops.bim.fork_terrain_fit("INVOKE_DEFAULT", True), "The ground goes in under the building instead of up through its floors"),
    "GROUND_TREE": Item("Plant a Tree", BUTTON, None, _plant, "Put trees on the ground. The row above the bar has the other plants"),
    "ANOTHER": Item("Another", BUTTON, _can_have_another, _another, "Take the tool that makes it, with the same type, and start"),
    "ALIKE": Item("Select Alike", BUTTON, _has_alike, _select_alike, "Select all of the same type, to change them together"),
    "CABINET": Item("Front", CHOICE, cabinet_card.kind_of, cabinet_card.choose, "Drawers, a door, a sink, an oven or open shelves"),
    "CABINET_ROW": Item("Edit Row", BUTTON, cabinet_card.is_in_a_row, cabinet_card.edit_row, "The row it stands in as a list: kinds and widths, add, remove and move"),
    "LETTER": Item("Letter", CHOICE, cabinet_card.letter_of, cabinet_card.write_letter, "What plans write on it: K, DM, TM. Nothing written: no letter"),
    "PIECE_WIDTH": Item("Width", NUMBER, _of_piece("width"), _change_piece("width"), least=0.02),
    "PIECE_DEPTH": Item("Depth", NUMBER, _of_piece("depth"), _change_piece("depth"), least=0.01),
    "PIECE_HEIGHT": Item("Height", NUMBER, _of_piece("height"), _change_piece("height"), least=0.005),
    "GLASS_HEIGHT": Item("Height", NUMBER, _glass_height, _set_glass_height, least=0.2),
    "PANE_ALL": Item("All Panes", BUTTON, None, _all_panes, "Pick every pane of this wall (A)"),
    "PANE_MERGE": Item("Merge", BUTTON, None, _pane("fork_curtain_wall_merge"), "Make one of the picked panes"),
    "PANE_FLIP": Item("Open Other Way", BUTTON, None, _pane("fork_curtain_wall_flip", what="SIDE"), "The door opens to the other side"),
    "PANE_HINGES": Item("Swap Hinges", BUTTON, None, _pane("fork_curtain_wall_flip", what="HAND"), "The hinges go to the other post"),
    "PANE_DONE": Item("Done", BUTTON, None, _leave_panes, "Out of the wall again (Esc)"),
    "FLOOR_WITHIN": Item("Fill Between", BUTTON, None, _hotkey("S_A"), "Make one of the chosen type inside these walls"),
    "PATTERN": Item("Tiles or Boards", BUTTON, None, _run("fork_surface_pattern"), "The size of the tiles or boards. Every surface of this material shows them, also in drawings"),
    "PATTERN_AT": Item("Move Pattern", BUTTON, _has_pattern, _run("fork_surface_pattern_place"), "Click where a tile's corner shall be, then the way the courses run"),
    "CUT_BY": Item(
        "Walls Cut by It",
        BUTTON,
        None,
        _run("fork_walls_cut_by_roof"),
        "Take away what goes up through the slope. The walls keep their height where there is room for it",
    ),
    "STAND_ON": Item(
        "Walls Stand on It",
        BUTTON,
        None,
        _run("fork_walls_on_roof"),
        "Let the walls end down against the slope, such as the sides of a dormer. Each finds the slope beside it",
    ),
    "OFF_ROOF": Item(
        "Let Go of the Roof", BUTTON, None, _run("fork_walls_off_roof"), "The wall has its own base and top again"
    ),
    "UP_TO": Item("Walls Up to It", BUTTON, None, _run("extend_walls_to_underside"), "Let the walls end against the underside"),
    "OPEN_VIEW": Item("Open View", BUTTON, _leads_to_view, _open_view, "Go to the drawing this mark stands for"),
    "BUBBLES": Item("Bubbles", CHOICE, _bubbles, _choose_bubbles, "The round mark with its name: at which end"),
    "TEXT": Item("Edit Text", BUTTON, _is_text, _run("edit_text_popup")),
    "LINKED_TAG": Item("Marks", FACT, _linked_tag, None, "Something in a linked model. Tags gives its type another mark; Edit Text changes this one only"),
    "CLOUD": Item("Edit Words", BUTTON, _is_cloud, _run("fork_cloud_words"), "What has been changed. Also in the change memo"),
    "READ": Item("Info", BUTTON, None, _read, "Show what the project says about it, bottom left. Again: away"),
    "HIDE": Item("Hide", BUTTON, None, _hide, SEEN),
    "HIDE_CLASS": Item("Hide IFC Class", BUTTON, None, _hide_class, SEEN),
    "ONLY": Item("Show Only This", BUTTON, None, _show_only, SEEN),
    "ONLY_CLASS": Item("Show Only Class", BUTTON, None, _show_only_class, SEEN),
    "CLIP": Item("Clip Here", BUTTON, None, _clip, "Cut the view open at this object"),
    "MEASURE": Item("Measure", BUTTON, None, _open_measuring, "Show the measuring tools"),
}  # fmt: skip
MEASURING = {
    f"MEASURE_{i}": Item(name, BUTTON, None, _measure(i), "Measure in the model. The object is not changed")
    for i, (name, _do) in enumerate(explore_menu.MENU[explore_menu.MEASURE][2])
}
ITEMS.update(MEASURING)
WORKED_OUT = {"DAYLIGHT": "Daylight", "ENERGY": "Energy", "FIRE": "Fire", "COST": "Price"}  # see answers.on_card
ITEMS.update({f"OUT_{kind}": Item(name, FACT, None) for kind, name in WORKED_OUT.items()})
ITEMS["OUT_WINDOW"] = Item(
    "U / g / LT",
    CHOICE,
    None,
    _run("fork_window_values"),
    "What it lets through: heat, the sun's heat and light. Press to type them for the whole type",
)
PANES = {
    f"PANE_{kind}": Item(name, BUTTON, None, _pane("fork_curtain_wall_panel", kind=kind), about)
    for kind, name, about in sorted(glass.KIND_ITEMS, key=lambda i: PANE_ORDER.index(i[0]))
}
ITEMS.update(PANES)

# What can be changed, in the order it is used most (counted while houses were built): what is said first stands nearest
# the mouse. X deletes, with a question, so that is not here. The first class that fits decides.
# each only for its own objects
OWN = ("EDIT_STAIR", "TURN_STAIR", "STAIR_SHEET", "EDIT_RAMP", "EDIT_RAIL", "PANELS", "EDIT_GLASS")
PIECE = ("PIECE_WIDTH", "PIECE_DEPTH", "PIECE_HEIGHT")  # furniture and plants
FLAT = ("ROAD_WIDTH", "ROAD_LENGTH", "FLAT_AREA")
BLOCK = ("BLOCK_PATTERN", "BLOCK_HEIGHT", "BLOCK_DEPTH", "BLOCK_CORNER")
VAULTS = ("VAULT_LINE", "VAULT_START", "VAULT_MIDDLE", "VAULT_END", "VAULT_RISE", "VAULT_CURVE", "VAULT_MOSAIC",
          "VAULT_COLOUR", "VAULT_TILE", "VAULT_THICKNESS", "VAULT_RIBS", "VAULT_BEAMS", "VAULT_REMOVE")  # fmt: skip
ARCH = ("ARCH_RISE", "ARCH_DEPTH", "ARCH_SPAN", "ABOVE", "COPY")
AXIS = (
    "AXIS_NAME",
    "AXIS_NEXT",
    "AXIS_BEFORE",
    "AXIS_START",
    "AXIS_END",
    "AXIS_ADD",
    "AXIS_REMOVE",
    "GRID_REMOVE",
    "GRID_READ",
)
BASE_POINT = ("BASE_DISCIPLINE", "BASE_DATE", "BASE_EAST", "BASE_NORTH", "BASE_TURN", "BASE_MAP", "BASE_RENEW")
GROUND = ("GROUND_LINE", "GROUND_AREA", "GROUND_STREAM", "GROUND_TREE", "GROUND_FIT")
CARDS = (
    (
        "IfcWall",
        "Wall",
        (
            "LENGTH",
            "HEIGHT",
            "TYPE",
            "STOREY",
            "ABOVE",
            "FRAME",
            "FLIP_WALL",
            "DOOR",
            "WINDOW",
            "FILL_OPENING",
            "FRAME_SHOW",
            "COPY",
        ),
    ),
    ("IfcDoor", "Door", ("TYPE", "SIZE", "INSET", "REPEAT", "FLIP", "HINGES", "SLIDE", "COPY")),
    ("IfcWindow", "Window", ("TYPE", "SILL", "INSET", "SIZE", "REPEAT", "FLIP", "HINGES", "SLIDE", "COPY")),
    (
        "IfcSlab",
        "Floor",
        (
            "POOL_DEPTH",
            "POOL_WATER",
            "TYPE",
            "STOREY",
            "LEVEL",
            "THICKNESS",
            "FRAME",
            *OWN,
            "OUTLINE",
            "HOLE",
            "FILL_HOLE",
            "ROOF",
            "FRAME_SHOW",
            "COPY",
        ),
    ),
    (
        "IfcCovering",
        "Covering",
        ("TYPE", "STOREY", "ABOVE", "THICKNESS", "OUTLINE", "HOLE", "FILL_HOLE", "PATTERN", "PATTERN_AT", "COPY"),
    ),
    ("IfcCurtainWall", "Curtain Wall", ("GLASS_HEIGHT", "PANELS", "EDIT_GLASS", "STOREY", "COPY")),
    (
        "IfcColumn",
        "Column",
        ("COLUMN_HEIGHT", "TYPE", "FRAME_USE", "FRAME_PRICE", "STOREY", "ABOVE", "TURN", "FRAME_SHOW", "COPY"),
    ),
    (
        "IfcBeam",
        "Beam",
        ("BEAM_LENGTH", "TYPE", "FRAME_USE", "FRAME_PRICE", "STOREY", "ABOVE", "TURN", "FRAME_SHOW", "COPY"),
    ),
    (
        "IfcMember",
        "Member",
        ("BEAM_LENGTH", "TYPE", "FRAME_USE", "FRAME_PRICE", "STOREY", "ABOVE", "TURN", "FRAME_SHOW", "COPY"),
    ),
    (
        "IfcRailing",
        "Railing",
        (
            "RAILING_LENGTH",
            "GATE_WIDTH",
            "GATE_OPENS",
            "EXTENSION_LENGTH",
            "EXTENSION_GOES",
            "TYPE",
            "RAILING_RULES",
            "STOREY",
            *OWN,
            "RAILING_STRETCH",
            "RAILING_EXTEND",
            "RAILING_GATE",
            "GATE_HINGE",
            "GATE_TURN",
            "EXTENSION_LINE",
            "RAILING_ENDS",
            "RAILING_LINE",
            "RAILING_FLIP",
            "COPY",
        ),
    ),
    (
        "IfcElement",
        "",
        (
            "CABINET",
            *PIECE,
            "LETTER",
            "TYPE",
            "STOREY",
            *OWN,
            "CABINET_ROW",
            "TURN",
            "PIECE_MIRROR",
            "PIECE_RENEW",
            "COPY",
        ),
    ),
    ("IfcGridAxis", "Grid Axis", AXIS),
    ("IfcAnnotation", "Note", ("OPEN_VIEW", "BUBBLES", "LINKED_TAG", "TEXT", "CLOUD", "COPY")),
)
# With Explore in hand: the numbers and texts of CARDS, only to read, and these
EXPLORING = ("MEASURE_0", "READ", "HIDE", "HIDE_CLASS", "CLIP", "ONLY", "ONLY_CLASS", *list(MEASURING)[1:])
LOOKING = (
    "ANOTHER",
    "ALIKE",
    "READ",
    "HIDE",
    "HIDE_CLASS",
    "CLIP",
    "OBJECT_SHEET",
    "MEASURE",
)  # added when no tool is in hand
ONLY_WITH = {"DOOR": ("", "WALL", "DOOR"), "WINDOW": ("", "WALL", "WINDOW")}  # with other tools these are left out

measuring: str = ""  # GlobalId of the object whose card shows the measuring tools
typing: str = ""  # the NUMBER that is open for typing
text: str = ""  # what has been typed in it
wrong: bool = False
_seen: tuple = (None, 0.0, None)


def own_selection(context) -> tuple[list[bpy.types.Object], bpy.types.Object | None]:
    """(what is selected, the active one of it). A linked model that came along with a box or a Shift click is left
    out: nothing here is done to it."""
    selected, active = context.selected_objects, context.active_object
    if len(selected) < 2 or len(selected) > 500:
        return selected, active

    def is_link(obj) -> bool:
        return obj.type == "EMPTY" and (e := tool.Ifc.get_entity(obj)) is not None and e.is_a("IfcDocumentReference")

    own = [o for o in selected if not is_link(o)]
    if not own or len(own) == len(selected):
        return selected, active
    return own, active if active in own else own[0]


def subjects(context) -> list[tuple[bpy.types.Object, Any]]:
    """What is selected, the active one first, when all of it is part of the building. In Drawings: one note."""
    selected, active = own_selection(context)
    if context.mode != "OBJECT" or not 1 <= len(selected) <= 500 or active not in selected:
        return []
    found = []
    for obj in (active, *(o for o in selected if o != active)):
        element = tool.Ifc.get_entity(obj)
        if element is None or element.is_a("IfcFeatureElement"):
            return []
        if modes.mode_of(context.workspace) == "DRAWINGS" and not (
            build_here.now(context) and not element.is_a("IfcAnnotation")
        ):
            if not element.is_a("IfcAnnotation") or _is_drawing(element) or len(selected) > 1:
                return []
        elif not element.is_a("IfcElement") and not element.is_a("IfcGridAxis"):
            return []
        if found and element.is_a("IfcGridAxis") != found[0][1].is_a("IfcGridAxis"):
            return []  # axes have nothing in common with what is built
        found.append((obj, element))
    return found


def subject(context) -> tuple[bpy.types.Object, Any] | None:
    """The one object that is selected."""
    found = subjects(context) if len(context.selected_objects) == 1 else []
    return found[0] if found else None


def in_hand(context) -> str:
    """The thing on the bar whose tool is in hand, also when it was not taken with the bar; "" for any other tool."""
    if not build_here.can_build(context):
        return ""
    if build.is_chosen(context, build.current):
        return build.current
    now = context.workspace.tools.from_space_view3d_mode("OBJECT", create=False)
    if now is None or now.idname.startswith("builtin."):
        return ""
    return next((thing for thing, about in build.ALL.items() if about[1] == now.idname), "")


def choices(keys: tuple, thing: str, element) -> list[tuple[str, Item]]:
    """What the card has room for with this tool in hand."""
    if element.is_a("IfcAnnotation"):
        return [(k, ITEMS[k]) for k in keys]
    if element.is_a("IfcGridAxis"):
        if thing == "EXPLORE":
            return [(k, ITEMS[k]._replace(kind=FACT)) for k in keys if ITEMS[k].kind != BUTTON] + [
                ("GRID_READ", ITEMS["GRID_READ"])
            ]
        first = ["AXIS_COLUMNS"] if thing == "COLUMN" else []  # that is what it was taken for
        return [(k, ITEMS[k]) for k in (*first, *keys)]
    if thing == "EXPLORE":
        read = [(k, ITEMS[k]._replace(kind=FACT)) for k in keys if ITEMS[k].kind != BUTTON]
        return read + [(k, ITEMS[k]) for k in EXPLORING]
    keys = [k for k in keys if thing in ONLY_WITH.get(k, (thing,))]
    if thing in keys:  # the Door or Window tool on a wall: that is what it was taken for
        keys.remove(thing)
        keys.insert(0, thing)
    if not thing:
        keys += LOOKING
        keys += MEASURING if measuring == element.GlobalId else ()
    else:
        keys.append("READ")
    return [(k, ITEMS[k]) for k in keys]


def choices_for_several(found: list, thing: str) -> tuple[str, list[tuple[str, Item]]]:
    """(title, choices) when more than one is selected."""
    elements = [e for _o, e in found]
    walls = [e for o, e in found if tool.Model.get_usage_type(e) == "LAYER2"]
    of_class = next((title for c, title, _k in CARDS if all(e.is_a(c) for e in elements)), "")
    title = f"{len(found)} {of_class + 's' if of_class else 'Objects'}"
    if thing == "EXPLORE":
        keys = ("MEASURE_0", "HIDE", "ONLY", *list(MEASURING)[1:])
        return title, [(k, ITEMS[k]) for k in keys]
    if all(e.is_a("IfcGridAxis") for e in elements):
        return f"{len(found)} Axes", [(k, ITEMS[k]) for k in _AXIS_ENDS] if thing != "EXPLORE" else []
    keys = []
    if len(walls) == len(found):
        keys = ["FLOOR_WITHIN"] if thing in ("FLOOR", "CEILING") and len(found) > 2 else []
        keys += ["HEIGHT", *(("JOIN", "MERGE") if len(found) == 2 else ()), "FLIP_WALL", "UNJOIN"]
        keys += ["OFF_ROOF"] if any(roof_walls.stands_on(e) for e in walls) else []
    elif walls and thing in ("", "WALL", "FLOOR", "CEILING"):
        keys = ["UP_TO", *(["CUT_BY", "STAND_ON"] if any(_is_roof_slab(e) for e in elements) else [])]
    elif all(e.is_a("IfcDoor") or e.is_a("IfcWindow") for e in elements):
        keys = ["INSET", "FLIP"]
        keys += [*(() if all(e.is_a("IfcDoor") for e in elements) else ("SILL",)), "HINGES"]
    elif len(elements) == 2 and all(_is_roof_slab(e) for e in elements):
        title, keys = "2 Roofs", ["RAFTERS", "ROOF_MEET"]
    elif all(_is_roof_slab(e) for e in elements):
        title, keys = f"{len(found)} Roofs", ["RAFTERS"]
    elif all(rafters.builder.group_of(e) for e in elements):
        return f"{len(found)} Rafters", [(k, ITEMS[k]) for k in ("RAFTERS", "TYPE", "RAFTERS_LIST", "RAFTERS_REMOVE")]
    kinds = {(_piece(e) or {}).get("kind") for e in elements}
    if None not in kinds:
        keys += PIECE
        title = f"{len(found)} {_plain_name(elements[0])}s" if len(kinds) == 1 else title
    if all(cabinet_card.kind_of(None, e) for e in elements):
        keys.append("CABINET")
    if all(cabinet_card.letter_of(None, e) is not None for e in elements):
        keys.append("LETTER")
    if all(cabinet_card.is_in_a_row(None, e) for e in elements):
        keys.append("CABINET_ROW")
    if all(_block(e) for e in elements):
        return f"{len(found)} Blocks", [(k, ITEMS[k]) for k in (*BLOCK, "COPY", *(() if thing else ("HIDE",)))]
    if len({e.is_a() for e in elements}) == 1:
        keys.insert(0 if not keys or keys[0] != "FLOOR_WITHIN" else 1, "TYPE")
    keys.insert(keys.index("TYPE") + 1 if "TYPE" in keys else len(keys), "STOREY")
    keys += ["COPY", *(() if thing else ("BLOCK_MAKE", "HIDE", "OBJECT_SHEET"))]
    return title, [(k, ITEMS[k]) for k in keys]


def rows(obj: bpy.types.Object, element, others: tuple = ()) -> tuple[str, list[tuple[str, Item, Any]]]:
    """(title, [(key, item, value)]) for the card. Read again at most five times a second while the view is turned."""
    global _seen
    thing = in_hand(bpy.context)
    what = (thing, tool.Ifc.get(), element.id(), obj.data and obj.data.name, tuple(map(tuple, obj.matrix_world)))
    what = (*what, measuring, tuple(e.id() for _o, e in others))
    if _seen[0] == what and time.monotonic() - _seen[1] < (1.0 if others else 0.2):
        return _seen[2]
    if others:
        title, chosen = choices_for_several([(obj, element), *others], thing)
    else:
        title, keys = next((title, keys) for of_class, title, keys in CARDS if element.is_a(of_class))
        if _is_ground(element):
            title, keys = "Ground", list(GROUND)
        elif _block(element):
            alone = element.ObjectType == "BUILDING"
            title = "Building" if alone else "Block"
            keys = [k for k in (*BLOCK, "COPY") if not (alone and k == "BLOCK_PATTERN")]
        elif _base_point(element):
            title, keys = "Base Point", list(BASE_POINT)
        elif flat := _flat(element):
            title, keys = FLATS[flat["role"]], list(FLAT)
        elif vaulted := _vaulted(element):
            title, keys = ("Arch", list(ARCH)) if vaulted["role"] == "ARCH" else ("Vaulted Roof", list(VAULTS))
        elif title == "Railing" and railings.is_part(element):  # these look like the railing: they have no type
            title = "Gate" if railings.gate_width(element) else "Handrail"
            keys = [k for k in keys if k != "TYPE"]
        elif title == "Note" and (memo := _cloud_of(element)) is not None:
            title = f"Revision Cloud {memo}".strip()
        elif part := roof_part(element):
            title = ROOF_PARTS[part["what"]][0]
            keys = [
                "ROOF_PART",
                *(("TYPE",) if part["what"] in ("WINDOW", "HATCH", "VENT", "ANCHOR") else ()),
                "STOREY",
                "COPY",
            ]
        elif title == "Covering" and build.is_ceiling(element):
            title = "Ceiling"
        elif title == "Floor" and _pool_data(element):
            title, keys = "Pool", [k for k in keys if k != "TYPE"]
        elif _is_roof_slab(element):
            title = "Roof"
            keys = [*keys[: keys.index("TYPE") + 1], "RAFTERS", *keys[keys.index("TYPE") + 1 :]]
        elif title == "Member" and rafters.builder.group_of(element):
            title, keys = rafters.title_of(element), ["RAFTER_LENGTH", "RAFTERS", "TYPE", "COPY"]
        elif title == "Wall" and roof_walls.stands_on(element):
            keys = [*keys, "OFF_ROOF"]
        chosen = choices(keys, thing, element)
    found, every = [], ((obj, element), *others)
    from . import to_storey

    moving = to_storey.leading(every) if others else every
    for key, item in chosen:
        values = []
        for one, its_element in moving if key == "STOREY" else every:
            try:
                value = item.read(one, its_element) if item.read else True
            except Exception as error:  # an unusual object: the rest of the card still works
                print(f"Simple: {item.label} of {its_element} can't be read: {error!r}")
                value = None
            values.append(value)
            if value is None:
                break
        if None in values:
            continue
        if key in _AXIS_ENDS:
            item = item._replace(label=_axis_past_name(_AXIS_ENDS[key])(obj, element))
        same = all(abs(v - values[0]) < 1e-5 if isinstance(v, float) else v == values[0] for v in values)
        found.append((key, item, values[0] if same else "differs"))
    result = (title or _plain_name(element), found)
    _seen = (what, time.monotonic(), result)
    return result


class Card(NamedTuple):
    objects: list[bpy.types.Object]
    ids: tuple  # the same as long as it is for the same things
    title: str
    items: list[tuple[str, Item, Any]]
    one: Any = None  # the element, when it is one part of the building: there is more to show about it
    beside: bool = False  # not where the mouse is, but beside the object: it is worked on
    clear: bool = False  # never over the object: on a sheet it is read while it is changed


def shown(context) -> Card | None:
    """The card for what is selected now. In Analysis and Cost Estimation it begins with what was worked out for it."""
    now = _shown(context)
    if now is None or (mode := modes.mode_of(context.workspace)) not in ("ANALYSIS", "COSTS"):
        return now
    from . import answers

    elements = [tool.Ifc.get_entity(obj) for obj in now.objects]
    if not elements or None in elements:
        return now
    found = answers.on_card(mode, elements[0]) if len(elements) == 1 else answers.on_card_of_several(mode, elements)
    return now._replace(items=[(k, ITEMS[k], text) for k, text in found] + now.items) if found else now


def _shown(context) -> Card | None:
    if modes.mode_of(context.workspace) == "SHEETS":
        from . import sheet_menu

        return sheet_menu.shown(context)
    if (now := modes.mode_of(context.workspace)) in ("SPACES", "ANALYSIS", "COSTS"):
        from . import spaces_menu

        if (room := spaces_menu.shown(context)) or now == "SPACES":
            return room
    if block := block_card.shown(context):
        return block
    if not (found := subjects(context)):
        return None
    if len(found) == 1 and (picking := panes(found[0][1])):
        return picking
    ids = tuple(sorted(element.id() for _obj, element in found))
    one = found[0][1] if len(found) == 1 and found[0][1].is_a("IfcElement") else None
    return block_card.inside(context, Card([o for o, _e in found], ids, *rows(*found[0], tuple(found[1:])), one))


def forget() -> None:
    global typing, text, wrong, _seen
    typing, text, wrong, _seen = "", "", False, (None, 0.0, None)


def extent(context, obj) -> tuple[float, float, float, float] | None:
    """Where the object is on the screen (left, bottom, right, top); None when it is out of sight."""
    region, view = context.region, context.region_data
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    seen = [bpy_extras.view3d_utils.location_3d_to_region_2d(region, view, c) for c in corners]
    seen = [p for p in seen if p]
    if not seen:
        return None
    x0, x1 = min(p.x for p in seen), max(p.x for p in seen)
    y0, y1 = min(p.y for p in seen), max(p.y for p in seen)
    if x1 < 0 or x0 > region.width or y1 < 0 or y0 > region.height:
        return None
    return x0, y0, x1, y1


def do(context, key: str) -> None:
    global _seen
    item = ITEMS[key]
    if item.kind == NUMBER:
        bpy.ops.bim.fork_simple_number("INVOKE_DEFAULT", key=key)
    elif item.do:
        item.do()
    _seen = (None, 0.0, None)
    block_card.forget()


# --- operators -------------------------------------------------------------------------------------------------


def typed(context, event) -> str:
    """What a key press adds to a length: a character, or what Ctrl V pastes."""
    if event.type == "V" and (event.ctrl or event.oskey):
        new = " ".join(context.window_manager.clipboard.split())[:40]
    else:
        new = event.ascii
    return new if all(c in "0123456789.,+-*/() m" for c in new) else ""


def metres(written: str, least: float = 0.001) -> float | None:
    """1200, 1,2 m or 2400/2: millimetres when nothing else is said."""

    def value(node) -> float:
        if isinstance(node, ast.Constant):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            return -value(node.operand) if isinstance(node.op, ast.USub) else value(node.operand)
        if isinstance(node, ast.BinOp) and type(node.op) in _MATHS:
            return _MATHS[type(node.op)](value(node.left), value(node.right))
        raise ValueError

    written = re.sub(r"(?<=\d)\s+(?=\d)", "", written)  # 3 500
    millimetres = re.sub(
        r"(\d*\.?\d+|\d+\.)\s*(mm|m)", lambda m: m[1] if m[2] == "mm" else f"({m[1]}*1000)", written.replace(",", ".")
    )
    try:
        found = value(ast.parse(millimetres.strip(), mode="eval").body) / 1000
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, RecursionError):
        return None
    return found if least <= found <= 10000 else None


_MATHS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


class Number(bpy.types.Operator):
    bl_idname = "bim.fork_simple_number"
    bl_label = "Type a Length"
    bl_options = {"INTERNAL"}

    key: bpy.props.StringProperty(options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == "VIEW_3D" and bool(subjects(context))

    def invoke(self, context, event):
        self.area = context.area
        self.guids = {_identity(e) for _o, e in subjects(context)}
        self.open(self.key)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def open(self, key: str) -> None:
        global typing, text, wrong
        typing, text, wrong = key, "", False
        self.area.tag_redraw()

    def apply(self) -> bool:
        """What was typed is used. Nothing typed: nothing changes."""
        global wrong
        if text:
            typed = metres(text, ITEMS[typing].least)
            wrong = typed is None
            if wrong:
                return False
            ITEMS[typing].do(typed)
            _forget_values()
        return True

    def end(self, context):
        forget()
        self.area.tag_redraw()
        return {"FINISHED"}

    def cancel(self, context):  # Blender ends it: another file, the window closed
        forget()

    def modal(self, context, event):
        global text, wrong
        if {_identity(e) for _o, e in subjects(context)} != self.guids:
            return self.end(context)
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TIMER", "MOUSEMOVE"}:
            return {"PASS_THROUGH"}
        if event.value != "PRESS":
            return {"RUNNING_MODAL"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            return self.end(context)
        if event.type in {"RET", "NUMPAD_ENTER", "LEFTMOUSE"}:
            if not self.apply():
                return {"RUNNING_MODAL"}
            from . import overlay

            action = overlay.action_at(context, event) if event.type == "LEFTMOUSE" else None
            if action and action[0] == "card" and ITEMS[action[1]].kind == NUMBER:
                self.open(action[1])  # a click on another number goes on there
                return {"RUNNING_MODAL"}
            return self.end(context)
        if event.type == "TAB":
            if self.apply() and (after := shown(context)):
                numbers = [key for key, item, _value in after.items if item.kind == NUMBER]
                if typing in numbers:
                    self.open(numbers[(numbers.index(typing) + (-1 if event.shift else 1)) % len(numbers)])
        elif event.type == "BACK_SPACE":
            text, wrong = text[:-1], False
        elif new := typed(context, event):
            text, wrong = text + new, False
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}


class GlassHeight(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_glass_height"
    bl_label = "Height of the Curtain Wall"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    height: bpy.props.FloatProperty(description="mm")

    def _execute(self, context):
        from bonsai.bim.module.curtain_wall import builder, logic

        wall = subject(context)[1]
        data = builder.data_of(wall)
        try:
            _new, dropped, notes = builder.resize(wall, dict(data, settings=dict(data["settings"], height=self.height)))
        except logic.LayoutError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        for note in (*dropped, *notes):
            self.report({"WARNING"}, note)
        return {"FINISHED"}


class PieceSize(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_piece_size"
    bl_label = "Size of the Piece"
    bl_options = {"REGISTER", "UNDO", "INTERNAL"}

    prop: bpy.props.StringProperty(options={"HIDDEN"})
    value: bpy.props.FloatProperty(description="mm")

    def _execute(self, context):
        from bonsai.bim.module.furniture import builder, logic

        for _obj, element in subjects(context):
            if (data := _piece(element)) is None:
                continue
            size = [self.value if p == self.prop else data[p] for p in ("width", "depth", "height")]
            if self.prop == "width" and data["kind"] in logic.CENTRED and data["width"] == data["depth"]:
                size[1] = self.value  # what is round stays round
            try:
                builder.change(element, {"size": size, "cord": data["cord"], "materials": data["materials"]})
            except logic.FurnitureError as error:
                self.report({"ERROR"}, str(error))
                return {"CANCELLED"}
        return {"FINISHED"}


def _forget_values() -> None:
    global _seen
    _seen = (None, 0.0, None)


_choices: list[tuple[str, str, str]] = []  # Blender needs the texts of a list to stay in memory


def _type_choices(self, context):
    global _choices
    found = subjects(context)
    types = _types_for(found[0][1]) if found else []
    _choices = [(str(t.id()), t.Name or "Unnamed", "") for t in sorted(types, key=lambda t: (t.Name or "").lower())]
    return _choices


class ChangeType(bpy.types.Operator):
    bl_idname = "bim.fork_simple_type"
    bl_label = "Change Type"
    bl_description = "Give this object another type"
    bl_options = {"INTERNAL"}
    bl_property = "type_id"

    type_id: bpy.props.EnumProperty(name="Type", items=_type_choices, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return bool(subjects(context))

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {"FINISHED"}

    def execute(self, context):
        now = {getattr(ifcopenshell.util.element.get_type(e), "id", int)() for _o, e in subjects(context)}
        if now != {int(self.type_id)}:
            bpy.ops.bim.assign_type("EXEC_DEFAULT", True, relating_type=int(self.type_id))  # all that is selected
        _forget_values()
        return {"FINISHED"}


class Hide(bpy.types.Operator):
    bl_idname = "bim.fork_simple_hide"
    bl_label = "Hide"
    bl_description = "Hide this object, or every object of its IFC class. The cross at the bottom right shows it again"
    bl_options = {"REGISTER", "UNDO"}

    whole_class: bpy.props.BoolProperty(name="Whole IFC Class", options={"SKIP_SAVE"})
    others: bpy.props.BoolProperty(name="Hide the Others Instead", options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return bool(subjects(context) or block_card.shown(context))

    def execute(self, context):
        from bonsai.bim.module.project import hidden_list

        elements = [e for _o, e in subjects(context)] or block_card.elements(context)
        element = elements[0]
        if len(elements) > 1 and not self.whole_class:
            what = f"{len(elements)} objects"
            if self.others:
                hidden_list.isolate(context, elements, what)
            else:
                hidden_list.hide_elements(context, elements, what)
        elif self.others:
            of_class, name = element.is_a(), element.Name or element.GlobalId
            keep = tool.Ifc.get().by_type(of_class, include_subtypes=False) if self.whole_class else [element]
            what = f"{of_class} (all {len(keep)})" if self.whole_class else f"{of_class} {name}"
            hidden_list.isolate(context, keep, what)
        elif self.whole_class:
            hidden_list.hide_class(context, element.is_a())
        else:
            hidden_list.hide_element(context, element)
        return {"FINISHED"}


class ClipHere(bpy.types.Operator):
    bl_idname = "bim.fork_simple_clip"
    bl_label = "Clip Here"
    bl_description = (
        "Cut the view open at this object: it and what is in front of it are hidden. The plane can be moved"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.region_data is not None and subject(context) is not None

    def execute(self, context):
        from bonsai.bim.module.project import operator as project

        planes = tool.Project.get_project_props().clipping_planes
        for i in reversed(range(len(planes))):
            if not planes[i].obj or planes[i].obj.name not in context.scene.objects:
                planes.remove(i)
        if len(planes) >= 6:
            self.report({"WARNING"}, "Blender can show six clipping planes at most. Remove one first")
            return {"CANCELLED"}
        obj = subject(context)[0]
        place, normal = clip_place(context, obj)
        half = 0.5
        mesh = bpy.data.meshes.new("ClippingPlane")
        mesh.from_pydata([(-half, -half, 0), (half, -half, 0), (half, half, 0), (-half, half, 0)], [], [(0, 1, 2, 3)])
        plane = bpy.data.objects.new("ClippingPlane", mesh)
        plane.show_in_front, plane.display_type = True, "WIRE"
        project._get_clipping_plane_collection(context).objects.link(plane)
        plane.matrix_world = Vector((0, 0, 1)).rotation_difference(normal).to_matrix().to_4x4()
        plane.matrix_world.translation = place
        planes.add().obj = plane
        obj.select_set(False)
        tool.Blender.set_active_object(plane)
        project.ClippingPlaneDecorator.install(context)
        if not project.RefreshClippingPlanes.is_running:
            bpy.ops.bim.refresh_clipping_planes("INVOKE_DEFAULT")
        return {"FINISHED"}


def clip_place(context, obj) -> tuple[Vector, Vector]:
    """(point, normal towards the viewer) of the far side of the object: walls and floors through their thickness,
    other things through the side that faces the viewer most."""
    corners = [Vector(c) for c in obj.bound_box]
    low = Vector([min(c[i] for c in corners) for i in range(3)])
    high = Vector([max(c[i] for c in corners) for i in range(3)])
    middle = (low + high) / 2
    turn = obj.matrix_world.to_3x3()
    axes = [(turn @ Vector([float(i == k) for k in range(3)])).normalized() for i in range(3)]
    view = context.region_data
    towards = view.view_rotation @ Vector((0, 0, 1))
    if view.is_perspective:
        towards = (view.view_matrix.inverted().translation - obj.matrix_world @ middle).normalized()
    usage = tool.Model.get_usage_type(tool.Ifc.get_entity(obj))
    axis = {"LAYER2": 1, "LAYER3": 2}.get(usage)
    if axis is None:
        axis = max(range(3), key=lambda i: abs(axes[i].dot(towards)))
    normal = axes[axis] if axes[axis].dot(towards) >= 0 else -axes[axis]
    place = max(
        (obj.matrix_world @ Vector([end[i] if i == axis else middle[i] for i in range(3)]) for end in (low, high)),
        key=lambda p: -p.dot(normal),
    )
    return place - normal * 0.011, normal  # what is up to 1 cm in front of a clipping plane still shows
