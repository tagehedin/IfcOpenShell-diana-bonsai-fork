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

"""The things on the bar. The first press takes the tool and shows the types to choose from, the next one draws; a type
that is clicked is drawn at once. Nothing has to be deselected first."""

import bpy
import ifcopenshell.api.material
import ifcopenshell.api.root
import ifcopenshell.util.element

import bonsai.bim.handler
import bonsai.tool as tool
from bonsai.bim.module.model import type_memory

# name, tool, type class (None: a tool of its own), operator, its panel, drawing on a 24 x 24 square (y down)
THINGS = {
    "EXPLORE": ("Explore", "bim.explore_tool", None, "", "", [((10, 10), 6.5), [(14.8, 14.8), (20.5, 20.5)]]),
    "WALL": ("Wall", "bim.wall_tool", "IfcWallType", "", "", [[(3, 8), (15, 12), (15, 21), (3, 17), (3, 8)], [(3, 8), (9, 4), (21, 8), (15, 12)], [(21, 8), (21, 17), (15, 21)]]),
    "FLOOR": ("Floor", "bim.slab_tool", "IfcSlabType", "", "", [[(2, 11), (12, 6), (22, 11), (12, 16), (2, 11)], [(2, 11), (2, 14), (12, 19), (22, 14), (22, 11)], [(12, 16), (12, 19)]]),
    "CEILING": ("Ceiling", "bim.covering_tool", "IfcCoveringType", "", "", [[(2, 8), (12, 3), (22, 8), (12, 13), (2, 8)], [(7, 5.5), (17, 10.5)], [(17, 5.5), (7, 10.5)], [(12, 21), (12, 16)], [(9.5, 18.5), (12, 16), (14.5, 18.5)]]),
    "DOOR": ("Door", "bim.door_tool", "IfcDoorType", "", "", [[(6, 21), (6, 3), (18, 3), (18, 21), (6, 21)], [(3, 21), (21, 21)], [(15, 11), (15, 14)]]),
    "WINDOW": ("Window", "bim.window_tool", "IfcWindowType", "", "", [[(4, 4), (20, 4), (20, 20), (4, 20), (4, 4)], [(12, 4), (12, 20)], [(4, 12), (20, 12)]]),
    "FURNITURE": ("Furniture", "builtin.select_box", None, "fork_furniture_place", "BIM_PT_fork_furniture", [[(5, 11), (5, 5), (19, 5), (19, 11)], [(2, 10), (5, 10), (5, 14), (19, 14), (19, 10), (22, 10), (22, 19), (2, 19), (2, 10)], [(4, 19), (4, 21)], [(20, 19), (20, 21)]]),
    "STAIR": ("Stair", "builtin.select_box", None, "fork_turning_stair_draw", "BIM_PT_fork_turning_stair", [[(3, 20), (3, 16), (8, 16), (8, 12), (13, 12), (13, 8), (18, 8), (18, 4), (22, 4), (22, 20), (3, 20)]]),
    "OTHER": ("More", "", None, "", "", [[(x, y), (x + 4, y), (x + 4, y + 4), (x, y + 4), (x, y)] for y in (4, 10, 16) for x in (4, 10, 16)]),
}  # fmt: skip
# what the last one shows as well, eight in a row, in the order they are used. To add a tool, add a line
OTHERS = {
    "INCLINE": ("Ramp", "builtin.select_box", None, "fork_ramp_draw", "BIM_PT_fork_ramp", [[(2, 20), (22, 20), (22, 9), (2, 20)], [(5, 11), (15, 5.5)], [(11, 4.5), (15, 5.5), (13.5, 9)]]),
    "GLASS": ("Curtain Wall", "builtin.select_box", None, "fork_curtain_wall_draw", "BIM_PT_fork_curtain_wall", [[(3, 4), (21, 4), (21, 20), (3, 20), (3, 4)], [(9, 4), (9, 20)], [(15, 4), (15, 20)], [(3, 12), (21, 12)]]),
    "GRID": ("Grid", "builtin.select_box", None, "fork_grid_draw", "", [[(7, 3), (7, 21)], [(16, 3), (16, 21)], [(3, 8), (21, 8)], [(3, 17), (21, 17)]]),
    "COLUMN": ("Column", "bim.column_tool", "IfcColumnType", "", "", [[(8, 3), (8, 21)], [(16, 3), (16, 21)], [(5, 3), (19, 3)], [(5, 21), (19, 21)]]),
    "PLANTS": ("Plants", "builtin.select_box", None, "fork_furniture_place", "BIM_PT_fork_furniture", [[(12, 21), (12, 10)], [(12, 13), (6, 11), (4, 6), (9, 6), (12, 10), (14, 4), (20, 4), (19, 10), (12, 13)], [(8, 21), (16, 21)]]),
    "POOL": ("Pool", "builtin.select_box", None, "fork_draw_pool", "BIM_PT_fork_pool", [[(3, 5), (21, 5), (21, 19), (3, 19), (3, 5)], [(6, 10), (9, 9), (12, 10), (15, 11), (18, 10)], [(6, 15), (9, 14), (12, 15), (15, 16), (18, 15)]]),
    "GROUND": ("Ground", "builtin.select_box", None, "fork_terrain_draw", "BIM_PT_fork_terrain", [[(2, 15), (7, 10), (11, 13), (16, 7), (22, 12)], [(2, 20), (22, 20)]]),
    "CABINETS": ("Cabinets", "builtin.select_box", None, "fork_cabinets_draw", "BIM_PT_fork_cabinets", [[(3, 6), (21, 6), (21, 20), (3, 20), (3, 6)], [(2, 6), (22, 6)], [(9, 6), (9, 20)], [(15, 6), (15, 20)], [(5, 9), (7, 9)], [(11, 9), (13, 9)], [(17, 9), (19, 9)]]),
    "UNDERLAY": ("Underlay", "builtin.select_box", None, "fork_underlay_start", "BIM_PT_underlag", [[(3, 7), (21, 7), (21, 21), (3, 21), (3, 7)], [(3, 18), (9, 12), (13, 16), (16, 13), (21, 18)], [(6, 4), (18, 4)]]),
    "BEAM": ("Beam", "bim.beam_tool", "IfcBeamType", "", "", [[(2, 8), (22, 8)], [(2, 16), (22, 16)], [(2, 5), (2, 19)], [(22, 5), (22, 19)]]),
    "RAILING": ("Railing", "bim.railing_tool", "IfcRailingType", "", "", [[(2, 6), (22, 6)], [(2, 19), (22, 19)], [(4, 6), (4, 19)], [(8, 6), (8, 19)], [(12, 6), (12, 19)], [(16, 6), (16, 19)], [(20, 6), (20, 19)]]),
    "SANITARY": ("Sanitary", "bim.sanitary_terminal_tool", "IfcSanitaryTerminalType", "", "", [[(3, 11), (21, 11), (19, 17), (15, 19), (9, 19), (5, 17), (3, 11)], [(12, 11), (12, 5), (16, 5), (16, 7)]]),
    "APPLIANCE": ("Appliance", "bim.electric_appliance_tool", "IfcElectricApplianceType", "", "", [[(5, 3), (19, 3), (19, 21), (5, 21), (5, 3)], [(5, 8), (19, 8)], [(8, 5.5), (12, 5.5)], [(9, 12), (15, 12), (15, 17), (9, 17), (9, 12)]]),
    "ROOF": ("Roof", "bim.roof_tool", "IfcRoofType", "", "", [[(2, 14), (12, 5), (22, 14)], [(5, 12), (5, 20), (19, 20), (19, 12)]]),
    "LIGHT": ("Light", "bim.light_fixture_tool", "IfcLightFixtureType", "", "", [[(12, 2), (12, 7)], [(6, 14), (9, 7), (15, 7), (18, 14), (6, 14)], [(8, 18), (7, 21)], [(12, 18), (12, 21)], [(16, 18), (17, 21)]]),
    "COVERING": ("Covering", "bim.covering_tool", "IfcCoveringType", "", "", [[(3, 4), (21, 4), (21, 20), (3, 20), (3, 4)], [(3, 12), (21, 12)], [(9, 4), (9, 12)], [(15, 4), (15, 12)], [(6, 12), (6, 20)], [(12, 12), (12, 20)], [(18, 12), (18, 20)]]),
    "FURNITURE_TYPE": ("Furniture Types", "bim.furniture_tool", "IfcFurnitureType", "", "", [[(7, 3), (7, 21)], [(7, 12), (17, 12), (17, 21)], [(7, 5), (9, 5), (9, 12)]]),
    "MEMBER": ("Member", "bim.member_tool", "IfcMemberType", "", "", [[(3, 18), (18, 3), (21, 6), (6, 21), (3, 18)]]),
    "PLATE": ("Plate", "bim.plate_tool", "IfcPlateType", "", "", [[(2, 14), (12, 8), (22, 14), (12, 20), (2, 14)], [(2, 10), (12, 4), (22, 10)]]),
    "RAMP": ("Ramp Flight", "bim.ramp_flight_tool", "IfcRampFlightType", "", "", [[(2, 19), (22, 19), (22, 8), (2, 19)], [(10, 11), (16, 7.5), (13, 6)]]),
    "FOOTING": ("Footing", "bim.footing_tool", "IfcFootingType", "", "", [[(9, 3), (9, 14), (3, 14), (3, 20), (21, 20), (21, 14), (15, 14), (15, 3)]]),
    "PILE": ("Pile", "bim.pile_tool", "IfcPileType", "", "", [[(9, 3), (15, 3), (15, 16), (12, 21), (9, 16), (9, 3)], [(3, 8), (7, 8)], [(17, 8), (21, 8)]]),
    "PIPE": ("Pipe", "bim.pipe_tool", "IfcPipeSegmentType", "", "", [[(3, 8), (13, 8), (16, 11), (16, 21)], [(3, 14), (10, 14), (10, 21)], [(3, 6), (3, 16)], [(8, 21), (18, 21)]]),
    "DUCT": ("Duct", "bim.duct_tool", "IfcDuctSegmentType", "", "", [[(3, 8), (16, 8), (16, 19), (3, 19), (3, 8), (8, 4), (21, 4), (16, 8)], [(21, 4), (21, 15), (16, 19)]]),
    "CABLE_CARRIER": ("Cable Carrier", "bim.cable_carrier_tool", "IfcCableCarrierSegmentType", "", "", [[(2, 8), (22, 8)], [(2, 16), (22, 16)], [(5, 8), (5, 16)], [(9.5, 8), (9.5, 16)], [(14, 8), (14, 16)], [(18.5, 8), (18.5, 16)]]),
    "VAULTS": ("Vaulted Roof", "builtin.select_box", None, "fork_vaulted_roof_draw", "BIM_PT_fork_vaulted_roof", [[(2, 16), (4, 10), (7, 8), (10, 11), (12, 16)], [(12, 16), (14, 7), (17, 4), (20, 8), (22, 16)], [(2, 20), (22, 20)]]),
    "TOWN": ("Town", "builtin.select_box", None, "fork_town_draw", "BIM_PT_fork_town", [[(3, 3), (10, 3), (10, 10), (3, 10), (3, 3)], [(14, 3), (21, 3), (21, 10), (14, 10), (14, 3)], [(3, 14), (10, 14), (10, 21), (3, 21), (3, 14)], [(14, 21), (21, 21), (21, 14), (14, 21)]]),
    "BASE_POINT": ("Base Point", "builtin.select_box", None, "fork_base_point", "", [[(12, 12), (3, 12), (4, 7.5), (6, 5), (12, 12)], [(12, 3), (12, 21)], [(12, 12), (21, 12)]]),
    "BLOCK": ("Block", "builtin.select_box", None, "fork_block_draw", "", [[(3, 9), (9, 9), (9, 21), (3, 21), (3, 9)], [(15, 9), (21, 9), (21, 21), (15, 21), (15, 9)], [(12, 3), (12, 6)], [(12, 9), (12, 12)], [(12, 15), (12, 18)]]),
    "ROOF_PARTS": ("On the Roof", "builtin.select_box", None, "fork_roof_part_draw", "BIM_PT_fork_roof_parts", [[(2, 18), (14, 4), (22, 14)], [(2, 18), (2, 21)], [(8, 14), (11, 10.5), (14, 13), (11, 16.5), (8, 14)]]),
}  # fmt: skip
ALL = {**THINGS, **OTHERS}
TWO_HANDED = ("DOOR", "WINDOW")  # one type may be the mirror image of another
MANAGE = "MANAGE"
CHIPS = 5
ALL_CHIPS = 7  # so many are all shown: a button for the rest would only hide one or two
ON_A_PAGE = 8
page = 0  # of the bar
current = ""  # the thing on the bar that was started last
bare = False  # the door tool cuts openings without a door
_before = ""  # the one that was put down last: Space takes it again
_first: dict[str, int] = {}  # thing: how many types are left out before the ones that are offered


def is_chosen(context, thing: str) -> bool:
    """Is this the thing on the bar whose tool is in hand? Another tool may have been taken since."""
    if not thing or thing != current:
        return False
    in_hand = context.workspace.tools.from_space_view3d_mode("OBJECT", create=False)
    return in_hand is not None and in_hand.idname == ALL[thing][1]


def class_of(thing: str) -> str:
    """The class of its types in this project: doors and windows have styles instead in IFC2X3."""
    of_class = ALL[thing][2] or ""
    if of_class in ("IfcDoorType", "IfcWindowType") and tool.Ifc.get_schema() == "IFC2X3":
        return of_class.replace("Type", "Style")
    return of_class


def is_ceiling(element_type) -> bool:
    return ifcopenshell.util.element.get_predefined_type(element_type) == "CEILING"


def thing_of(element_type) -> str:
    """The thing on the bar this is a type of; empty when there is none."""
    of_class = element_type.is_a()
    found = [t for t in ALL if ALL[t][2] and class_of(t) == of_class]
    if len(found) > 1:  # ceilings are coverings too
        return "CEILING" if is_ceiling(element_type) else next(t for t in found if t != "CEILING")
    return found[0] if found else ""


def all_types(thing: str) -> list[tuple[int, str]]:
    """(id, name) of every type this can be made of, by name."""
    if not (ifc_file := tool.Ifc.get()) or not (of_class := class_of(thing)):
        return []
    return sorted(
        ((t.id(), t.Name or "Unnamed") for t in ifc_file.by_type(of_class) if thing != "CEILING" or is_ceiling(t)),
        key=lambda t: t[1].lower(),
    )


def _turns_over(type_id: int) -> bool:
    """Does F find the twin of this type? A window has a hinge side only when it is known how it opens. One that is
    fixed can have a mirrored version all the same, made for a block: those stay two things to choose, or there would be
    no way to get the other one."""
    from bonsai.bim.module.model import door_hinge

    element_type = tool.Ifc.get().by_id(type_id)
    return "Window" not in element_type.is_a() or door_hinge.turned(element_type) is not None


def _one_hand(found: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """A door or window and its mirrored twin are one thing to choose: F turns it over at the mouse."""
    from bonsai.bim.module.model import door_hinge

    chosen, by_name, out = chosen_type(), {name: i for i, name in found}, []
    for i, name in found:
        twin = by_name.get(door_hinge.twin_name(name)) if door_hinge.MARK in door_hinge.twin_name(name) + name else None
        if twin is not None and not _turns_over(i):
            twin = None
        # of two, the one that is chosen, else the one that is not called mirrored
        if twin is None or i == chosen or (twin != chosen and not name.endswith(f"({door_hinge.MARK})")):
            out.append((i, name))
    return out


def types(thing: str) -> list[tuple[int, str]]:
    """The types to offer above the bar. The row moves along, no further than needed, to keep the chosen one in it."""
    found = _one_hand(all_types(thing)) if thing in TWO_HANDED else all_types(thing)
    if len(found) <= ALL_CHIPS:
        return found
    ids, chosen = [i for i, _name in found], chosen_type()
    first = _first.get(thing, 0)
    if chosen in ids:
        first = min(max(first, ids.index(chosen) - CHIPS + 1), ids.index(chosen))
    first = _first[thing] = max(0, min(first, len(found) - CHIPS))
    return found[first : first + CHIPS]


def chosen_type() -> int:
    chosen = tool.Blender.get_enum_safe(tool.Model.get_model_props(), "relating_type_id")
    return int(chosen) if chosen and chosen.isdigit() else 0


def own_railing(type_id: int) -> bool:
    """Is it a type of the Railing tool? Bonsai's own railing types are drawn as before."""
    from bonsai.bim.module.railing import builder

    try:
        return bool(type_id and builder.design_of(tool.Ifc.get().by_id(type_id)))
    except RuntimeError:
        return False


def list_types(of_class: str) -> None:
    """Bonsai lists the types of the tool that was used last until its header is drawn again."""
    from bonsai.bim.module.model.data import AuthoringData

    AuthoringData.load(of_class)
    props = tool.Model.get_model_props()
    if AuthoringData.data["ifc_classes"] and tool.Blender.get_enum_safe(props, "ifc_class") != of_class:
        props.ifc_class = of_class


def keep_types_listed(thing: str) -> None:
    """In Model the header of Blender's tool lists the types again after every change; in a drawing that header is not
    shown, so the bar does it. Without it the chosen type is forgotten and no height or base can be set."""
    from bonsai.bim.module.model.data import AuthoringData

    of_class = class_of(thing)
    if of_class and (not AuthoringData.is_loaded or AuthoringData.data.get("ifc_element_type") != of_class):
        AuthoringData.load(of_class)


def pages() -> list[list[str]]:
    """The rows the bar can show, eight things at most in each: one's own first, then the usual ones and the others."""
    from . import palette

    return [*(row for row in palette.own if row), *usual_pages()]


def usual_pages() -> list[list[str]]:
    usual, others = [t for t in THINGS if t != "OTHER"], list(OTHERS)
    return [usual, *(others[i : i + ON_A_PAGE] for i in range(0, len(others), ON_A_PAGE))]


def on_bar() -> list[str]:
    """What the keys 1 to 8 mean now."""
    found = pages()
    return found[page] if page < len(found) else found[0]


def is_finish(element_type) -> bool:
    """A floor finish, such as tiles, that gets its shape from a room: it has no thickness and no shape of its own."""
    if ifcopenshell.util.element.get_predefined_type(element_type) != "FLOORING" or element_type.RepresentationMaps:
        return False
    material = ifcopenshell.util.element.get_material(element_type)
    return material is None or not material.is_a("IfcMaterialLayerSet")


def put_down() -> None:
    """Nothing in hand, and the usual things on the bar again."""
    global current, page, _before, bare
    from . import explore_menu, next_values

    _before = current or _before
    explore_menu.show(explore_menu.CLOSED)
    next_values.keep(current)  # taken again it stands where it stood
    current, page, bare = "", 0, False
    bpy.ops.wm.tool_set_by_id(name="builtin.select_box")


class Build(bpy.types.Operator):
    bl_idname = "bim.fork_simple_build"
    bl_label = "Build"
    bl_description = "Take this tool and choose a type. Once it is taken: start drawing, as Space does"
    bl_options = {"INTERNAL"}

    thing: bpy.props.EnumProperty(items=[(k, v[0], "") for k, v in ALL.items()])
    type_id: bpy.props.IntProperty(default=0, options={"SKIP_SAVE"})
    draw: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"}, description="Also when it was not in hand")
    again: bpy.props.BoolProperty(default=True, options={"SKIP_SAVE"}, description="Draw when it is in hand already")
    bare: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"}, description="With Door: an opening without one")

    @classmethod
    def poll(cls, context):
        from . import build_here

        if not build_here.can_build(context) or context.mode != "OBJECT":
            return False
        return tool.Ifc.get() is not None and context.space_data is not None and context.space_data.type == "VIEW_3D"

    def invoke(self, context, event):
        global current, page, bare
        from . import palette

        if self.thing == "OTHER":  # what is in hand stays there
            palette.toggle()
            context.area.tag_redraw()
            return {"FINISHED"}
        palette.close()
        if self.thing not in on_bar():  # a tool can be in several rows: the one that is shown stays
            page = next(i for i, things in enumerate(pages()) if self.thing in things)
        name, tool_id, of_class, operator, _panel, _icon = ALL[self.thing]
        for obj in context.selected_objects:
            obj.select_set(False)
        from . import explore_menu, next_values, pieces

        explore_menu.show(explore_menu.GROUPS if self.thing == "EXPLORE" else explore_menu.CLOSED)
        draw = self.draw or self.bare or bool(self.type_id) or (self.again and is_chosen(context, self.thing))
        bare = self.thing == "DOOR" and not self.type_id and (self.bare or (bare and current == "DOOR"))
        before, current = current, self.thing
        if set(type_memory.STANDING).intersection({of_class, ALL[before][2] if before else ""}):
            type_memory.restore_height()  # not that of a selected element
        next_values.change_tool(before, current)
        context.area.tag_redraw()
        bpy.ops.wm.tool_set_by_id(name=tool_id)
        if pieces.of(self.thing):
            pieces.choose(self.thing)
        if not of_class:
            if not draw or not operator:  # Explore opens a row of its own
                return {"FINISHED"}
            start, settings = getattr(bpy.ops.bim, operator), pieces.settings(self.thing)
            if not start.poll():
                self.report({"WARNING"}, f"{name} cannot be drawn right now")
                return {"CANCELLED"}
            start("INVOKE_DEFAULT", **settings)
            return {"FINISHED"}
        if bare:  # needs no type
            list_types(class_of(self.thing))
            if draw:
                bpy.ops.bim.fork_wall_opening_draw("INVOKE_DEFAULT")
            return {"FINISHED"}
        offered, of_class = [i for i, _name in types(self.thing)], class_of(self.thing)
        list_types(of_class)
        if not offered and not draw:  # the row above the bar says Make a Type
            return {"FINISHED"}
        if not offered:
            from . import overlay

            self.report({"WARNING"}, f"This project has no types for {name.lower()} yet. Make one first")
            if self.thing in overlay.MAKES:
                overlay.make_type(self.thing)
            else:
                bpy.ops.bim.launch_type_manager("INVOKE_DEFAULT")
            return {"CANCELLED"}
        props = tool.Model.get_model_props()
        type_memory.restore_slope()  # that of a selected roof is not that of the new element
        wanted = self.type_id
        if not wanted:  # as Bonsai remembers it for this class
            wanted = int(type_memory._wanted() or 0) or chosen_type()
            if wanted not in [i for i, _name in all_types(self.thing)]:
                wanted = offered[0]
        if chosen_type() != wanted:
            props.relating_type_id = str(wanted)
        if draw and self.thing == "COVERING" and is_finish(tool.Ifc.get().by_id(wanted)):
            if not bpy.ops.bim.fork_floor_area.poll():
                self.report({"WARNING"}, "A floor finish lies in a room, and this storey has none yet. See Spaces")
                return {"CANCELLED"}
            from bonsai.bim.module.room_finish import operator as finishes

            thick = finishes.thickness_of(tool.Ifc.get().by_id(wanted)) or 10.0
            bpy.ops.bim.fork_floor_area_draw("INVOKE_DEFAULT", finish=str(wanted), thickness_mm=thick)
        elif draw and self.thing == "RAILING" and own_railing(wanted):
            bpy.ops.bim.fork_railing_draw("INVOKE_DEFAULT", type_id=wanted)
        elif draw:
            bpy.ops.bim.hotkey("INVOKE_DEFAULT", hotkey="S_A")
        return {"FINISHED"}


def has_tool(context) -> bool:
    """Is there a tool in hand that builds? Then Space draws with it."""
    from . import card

    return Build.poll(context) and card.in_hand(context) not in ("", "EXPLORE")


class Draw(bpy.types.Operator):
    bl_idname = "bim.fork_simple_draw"
    bl_label = "Draw"
    bl_description = "Start drawing with the tool and the type that are chosen"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        # Blender's Space plays the animation: in a building that looks as if the program hangs. It only stops it here
        from . import card

        if not Build.poll(context) or context.screen.is_animation_playing:
            return False
        return (
            card.in_hand(context) == "EXPLORE" or has_tool(context) or not bpy.ops.bim.direct_profile_edit.poll()
        )  # edits what is selected

    def invoke(self, context, event):
        global current
        from . import card, overlay

        if overlay.is_drawing(context):
            return {"FINISHED"}
        thing = card.in_hand(context)  # it may have been taken from Blender's toolbar
        if not thing:  # the one that was put down last, once more
            thing = _before
        if thing in ("", "EXPLORE", "OTHER"):
            self.report({"INFO"}, "Choose what to draw first: 1 to 9")
            return {"FINISHED"}
        current = thing
        bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing=current, draw=True)
        return {"FINISHED"}


class AddOpening(bpy.types.Operator):
    bl_idname = "bim.fork_simple_opening"
    bl_label = "Add Opening"
    bl_description = (
        "An opening in a wall without a door or a window. With a wall and shapes selected: the shapes cut the wall"
    )
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, context):
        from . import modes

        return context.mode == "OBJECT" and bool(modes.mode_of(context.workspace))

    def invoke(self, context, event):
        if not Build.poll(context):  # not where one builds: nothing, rather than Blender's menu for the same key
            return {"CANCELLED"}
        if len(context.selected_objects) > 1:
            return bpy.ops.bim.add_opening("EXEC_DEFAULT", True)
        return bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing="DOOR", bare=True)


class StepType(bpy.types.Operator):
    bl_idname = "bim.fork_simple_step_type"
    bl_label = "Next Type"
    bl_description = "Choose the next or the previous type of the tool in hand"
    bl_options = {"INTERNAL"}

    step: bpy.props.IntProperty(default=1)

    @classmethod
    def poll(cls, context):
        from . import overlay, pieces

        if not Build.poll(context) or not is_chosen(context, current):
            return False
        if not ALL[current][2] and not pieces.of(current):
            return False  # Blender's own use of the wheel goes on
        return not overlay.is_drawing(context)

    def execute(self, context):
        from . import pieces

        if pieces.of(current):
            pieces.step(current, self.step)
            context.area.tag_redraw()
            return {"FINISHED"}
        ids = [i for i, _name in (_one_hand(all_types(current)) if current in TWO_HANDED else all_types(current))]
        if not ids:
            return {"CANCELLED"}
        for obj in context.selected_objects:  # the choice is for what is drawn next, not for what is selected
            obj.select_set(False)
        list_types(class_of(current))
        now = chosen_type()
        global bare
        bare = False
        wanted = ids[max(0, min(ids.index(now) + self.step, len(ids) - 1))] if now in ids else ids[0]
        if wanted != now:
            tool.Model.get_model_props().relating_type_id = str(wanted)
        context.area.tag_redraw()
        return {"FINISHED"}


_choices: list[tuple[str, str, str]] = []  # Blender needs the texts of a list to stay in memory


def _every_type(self, context):
    global _choices
    _choices = [(str(i), name, "") for i, name in all_types(self.thing)]
    _choices.append((MANAGE, "Type Manager...", "Copy, rename and remove types"))
    return _choices


class ChooseType(bpy.types.Operator):
    bl_idname = "bim.fork_simple_all_types"
    bl_label = "All Types"
    bl_description = "Every type this can be made of, by name. Type a few letters to find one"
    bl_options = {"INTERNAL"}
    bl_property = "type_id"

    thing: bpy.props.EnumProperty(items=[(k, v[0], "") for k, v in ALL.items()], options={"HIDDEN"})
    type_id: bpy.props.EnumProperty(name="Type", items=_every_type, options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        if not all_types(self.thing):
            return bpy.ops.bim.fork_simple_settings("INVOKE_DEFAULT", thing=self.thing)
        context.window_manager.invoke_search_popup(self)
        return {"FINISHED"}

    def execute(self, context):
        if self.type_id == MANAGE:
            return bpy.ops.bim.fork_simple_settings("INVOKE_DEFAULT", thing=self.thing)
        return bpy.ops.bim.fork_simple_build("INVOKE_DEFAULT", thing=self.thing, type_id=int(self.type_id))


def _both_hands(element_type) -> list:
    """The type, and the same door or window hung on its other side: one thing to choose, so one to delete."""
    from bonsai.bim.module.model import door_hinge

    twin = door_hinge.find_twin(element_type) if thing_of(element_type) in TWO_HANDED else None
    return [element_type] + ([twin] if twin is not None and _turns_over(element_type.id()) else [])


class DeleteType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_delete_type"
    bl_label = "Delete Type"
    bl_description = "Delete the chosen type. One that something in the project has stays"
    bl_options = {"UNDO", "INTERNAL"}

    type_id: bpy.props.IntProperty(options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def _execute(self, context):
        from bonsai.bim.module.type.operator import RemoveType

        ifc_file = tool.Ifc.get()
        try:
            element_type = ifc_file.by_id(self.type_id)
        except RuntimeError:
            return {"CANCELLED"}
        name, thing, both = element_type.Name or "The type", thing_of(element_type), _both_hands(element_type)
        used = sum(len(ifcopenshell.util.element.get_types(t)) for t in both)
        if used:
            self.report(
                {"WARNING"}, f"{name} stays: {used} {'has' if used == 1 else 'have'} it. Give them another type first"
            )
            return {"CANCELLED"}
        for one in both:
            layers = ifcopenshell.util.element.get_material(one, should_inherit=False)
            RemoveType._detach_type_material_set(one)  # others may share its layers
            if (obj := tool.Ifc.get_object(one)) is not None:
                tool.Geometry.delete_ifc_object(obj)
            else:
                ifcopenshell.api.root.remove_product(ifc_file, product=one)
            is_set = layers is not None and layers.is_a() in ("IfcMaterialLayerSet", "IfcMaterialProfileSet")
            if is_set and not ifc_file.get_total_inverses(layers):
                ifcopenshell.api.material.remove_material_set(ifc_file, material=layers)
        bonsai.bim.handler.refresh_ui_data()
        if thing:
            list_types(class_of(thing))
            left = [i for i, _name in types(thing)]
            if left and chosen_type() not in left:
                tool.Model.get_model_props().relating_type_id = str(left[0])
        tool.Blender.update_viewport()
        self.report({"INFO"}, f"{name} is deleted")
        return {"FINISHED"}


def _close_when_drawing(window) -> None:
    """A form closes when the pointer leaves it, but not when its own Draw button has started a tool, which gets the
    pointer's moves instead: the form then stayed on top of what one draws. Showing the same screen again closes it."""
    from . import overlay

    looks = 1200  # two minutes: the form is long gone

    def look():
        nonlocal looks
        looks -= 1
        if looks <= 0 or window not in list(bpy.context.window_manager.windows):
            return None
        with bpy.context.temp_override(window=window):
            if not overlay.is_drawing(bpy.context):
                return 0.1
        window.screen = window.screen
        return None

    bpy.app.timers.register(look, first_interval=0.1)


class Settings(bpy.types.Operator):
    bl_idname = "bim.fork_simple_settings"
    bl_label = "Settings"
    bl_description = "More about what is being drawn"
    bl_options = {"INTERNAL"}

    thing: bpy.props.EnumProperty(items=[(k, v[0], "") for k, v in ALL.items()])

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        _name, tool_id, of_class, _operator, panel, _icon = ALL[self.thing]
        if not of_class:
            if self.thing in ("STAIR", "INCLINE"):  # the panel shows a selected one, and this is about the next
                for obj in context.selected_objects:
                    obj.select_set(False)
            _close_when_drawing(context.window)
            return bpy.ops.wm.call_panel("INVOKE_DEFAULT", name=panel, keep_open=True)
        for obj in context.selected_objects:
            obj.select_set(False)
        bpy.ops.wm.tool_set_by_id(name=tool_id)
        list_types(class_of(self.thing))
        return bpy.ops.bim.launch_type_manager("INVOKE_DEFAULT")
