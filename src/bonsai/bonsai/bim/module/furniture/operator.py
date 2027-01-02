"""Furniture: operators and settings (fork, 2026-12-22)."""

from __future__ import annotations

import math

import bpy
import ifcopenshell.util.element
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.cabinets import operator as cabinets
from bonsai.bim.module.furniture import builder, foliage, logic, symbols


def _usual(self, context):
    _, _, _, _, (self.width, self.depth, self.height), materials = logic.KINDS[self.kind]
    self.main, self.legs = materials["main"], materials.get("legs", "")
    self.above_floor = logic.ABOVE_FLOOR.get(self.kind, 0)
    self.spacing = self.width + (20 if self.kind == "SOLAR_PANEL" else 150)
    self.pot = logic.usually_potted(self.kind)


class ForkFurnitureProperties(bpy.types.PropertyGroup):
    kind: bpy.props.EnumProperty(
        name="Piece", items=[(key, value[0], "") for key, value in logic.KINDS.items()], update=_usual
    )
    width: bpy.props.FloatProperty(name="Width (mm)", default=2200, min=20, max=50000, precision=0)
    depth: bpy.props.FloatProperty(name="Depth (mm)", default=850, min=10, max=10000, precision=0)
    height: bpy.props.FloatProperty(name="Height (mm)", default=780, min=5, max=30000, precision=0)
    above_floor: bpy.props.FloatProperty(
        name="Above Floor (mm)",
        description="Its underside, such as that of the shade of a lamp, or of a shelf on the wall. A hob: the top of the worktop",
        min=0,
        max=8000,
        precision=0,
    )
    count: bpy.props.IntProperty(name="Number in a Row", default=1, min=1, max=50)
    spacing: bpy.props.FloatProperty(
        name="Spacing (mm)", description="From middle to middle", default=2350, min=100, max=20000, precision=0
    )
    people: bpy.props.IntProperty(name="People", description="In the area", default=12, min=1, max=300)
    pot: bpy.props.BoolProperty(
        name="In a Pot",
        description="Off: it grows in the ground and becomes landscape in the IFC file instead of furniture. "
        "Decided when it is placed",
        default=True,
    )
    main: bpy.props.StringProperty(name="Main", default="Grå textil")
    legs: bpy.props.StringProperty(name="Legs", default="Svart stål")

    def to_settings(self, kind: str) -> dict:
        usual = logic.KINDS[kind][5]
        materials = dict(usual, main=self.main.strip() or usual["main"])
        if "legs" in usual:
            materials["legs"] = self.legs.strip() or usual["legs"]
        return {
            "size": (round(self.width, 1), round(self.depth, 1), round(self.height, 1)),
            "above_floor": self.above_floor,
            "count": self.count,
            "spacing": self.spacing,
            "cord": 0.0,
            "pot": self.pot,
            "materials": materials,
        }


AGAINST_WALL = 0.05  # metres: clicked this close to a wall, the back goes exactly on it
SIDE_WALL = 0.15  # m: a shower corner this close to the wall on its left goes up to it
SHORT_CORD = 0.1  # m
LOOSE = (
    *logic.CENTRED,
    "HOB",
    "SOLAR_PANEL",
    "RUG",
    "STOOL",
    "LOUNGE_CHAIR",
    "OTTOMAN",
    "MARKET_STALL",
    "WHEELCHAIR",
)  # never pulled to a wall


def walls_near(context, point: Vector) -> list[tuple[float, float, float]]:
    """Directions out of the walls within 100 mm of a point, and how far in front of each the point is. Looked for at
    two heights: under a window and beside a low wall."""
    out = []
    for up in (1.2, 0.3):
        at = point + Vector((0.0, 0.0, up))
        objects = cabinets._surfaces(context, cabinets.WALLS, *cabinets._around([at], 0.1))
        for i in range(24):
            way = Vector((math.cos(i * math.pi / 12), math.sin(i * math.pi / 12), 0.0))
            found = cabinets._cast(objects, at - way * 0.03, way, 0.13)
            if found and found[1].dot(way) < -0.5 and abs(found[1].z) < 0.1:
                out.append((found[1].x, found[1].y, (at - found[0]).dot(found[1])))
    return out


def to_side_wall(context, kind: str, back: Vector, front: Vector, width: float) -> Vector:
    """Where the middle of a shower corner's back goes so that its left side stands against the wall it is near: the
    glass closes only the two other sides."""
    if kind != "SHOWER_CORNER":
        return back
    left = Vector((front.y, -front.x, 0.0))  # of somebody who stands in the room and looks at the back
    middle = back + front * 0.1 + Vector((0.0, 0.0, 1.2))
    objects = cabinets._surfaces(context, cabinets.WALLS, *cabinets._around([middle, middle + left * width], 0.3))
    found = cabinets._cast(objects, middle, left, width / 2 + SIDE_WALL)
    if not found or found[1].dot(left) > -0.999:
        return back
    gap = (found[0] - middle).length - width / 2
    return back + left * gap if abs(gap) <= SIDE_WALL else back


def ceiling_over(context, point: Vector) -> float | None:
    """Hidden slabs count too: the one above is often hidden or isolated away to see into the room."""
    top = point + Vector((0.0, 0.0, 8.0))
    objects = cabinets._surfaces(context, cabinets.FLOORS, *cabinets._around([point, top], 0.0), hidden=True)
    found = cabinets._cast(objects, point, Vector((0.0, 0.0, 1.0)), 8.0)
    return found[0].z if found else None


class PlaceFurniture(bpy.types.Operator, cabinets.TwoClicks, tool.Ifc.Operator):
    prompts = ("Click the Middle of the Back", "Click Where It Faces")
    on_floor_seen = True
    bl_idname = "bim.fork_furniture_place"
    bl_label = "Place Furniture"
    bl_description = (
        "Click where the middle of the piece's back goes (plants and lamps: its middle), then the way it faces. Close to a wall it squares "
        "itself and stands against the wall. Ctrl turns snapping on and off"
    )
    bl_options = {"REGISTER", "UNDO"}

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        cabinets.PolylineOperator.__init__(self)

    def _invoke(self, context, event):
        if context.window_manager.fork_furniture.kind in logic.CENTRED:
            self.prompts = ("Click the Middle", "Click Where It Faces")
        return super()._invoke(context, event)

    def build(self, context, back, towards):
        props = context.window_manager.fork_furniture
        settings = props.to_settings(props.kind)
        back.z = tool.Root.get_default_container_elevation()
        direction = towards - back
        if Vector((direction.x, direction.y)).length < 0.01:
            self.report({"ERROR"}, "Click two different places: the middle of the back, then the way it faces")
            return {"CANCELLED"}
        floor = self.floor_seen
        if floor is None:  # looked for a little out in the room: the point itself may lie on the edge of the floor
            out = back + Vector((direction.x, direction.y, 0.0)).normalized() * 0.1
            floor = cabinets.floor_under(context, out)
            if floor is None:  # outdoors the ground may lie further down
                floor = cabinets.floor_under(context, out, below=1.5)
        if floor is None and props.kind in logic.CENTRED and props.kind not in logic.HANGING:
            from bonsai.bim.module.terrain import builder as terrain

            floor = terrain.height_at(back)  # on a slope there is no floor
            if floor is not None and abs(floor - back.z) > 1.5:
                floor = None  # far below: something on a slab that was not found
        if floor is not None and props.kind != "LIFT":  # it stops at the storey; its shaft goes further down
            back.z = floor
        walls = walls_near(context, back)
        front = Vector((*logic.facing((direction.x, direction.y), [w[:2] for w in walls]), 0.0))
        if props.kind not in LOOSE:
            gaps = [w[2] for w in walls if front.x * w[0] + front.y * w[1] > 0.999 and abs(w[2]) <= AGAINST_WALL]
            if gaps:
                back -= front * min(gaps)
                back = to_side_wall(context, props.kind, back, front, settings["size"][0] / 1000)
        if props.kind in logic.HANGING:  # here the point is the middle of the lamp, and the cord goes to the ceiling
            shade_top = back.z + (settings["above_floor"] + settings["size"][2]) / 1000
            ceiling = ceiling_over(context, Vector((back.x, back.y, shade_top)))
            if ceiling is None:  # a tall lamp may reach through it: then it hangs lower, on a short cord
                foot = back.z + settings["above_floor"] / 1000
                ceiling = ceiling_over(context, Vector((back.x, back.y, foot)))
                if ceiling is not None:
                    shade_top = ceiling - SHORT_CORD
                    above = (shade_top - back.z) * 1000 - settings["size"][2]
                    if above < 0:
                        self.report({"ERROR"}, "The lamp is taller than the room")
                        return {"CANCELLED"}
                    settings["above_floor"] = round(above, 1)
                    self.report({"INFO"}, f"Hung {above:.0f} mm above the floor, as the room is no higher")
            settings["cord"] = round((ceiling - shade_top) * 1000, 1) if ceiling is not None else 500.0
        if props.kind in logic.CENTRED:
            back = back - front * (settings["size"][1] / 2000)
        try:
            elements = builder.place(props.kind, back, front, settings)
        except logic.FurnitureError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        for obj in context.selected_objects:
            obj.select_set(False)
        for element in elements:
            obj = tool.Ifc.get_object(element)
            if obj is not None and context.view_layer.objects.get(obj.name):
                obj.select_set(True)
                context.view_layer.objects.active = obj
        return {"FINISHED"}


class ChangeFurniture(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_furniture_change"
    bl_label = "Apply to Selected"
    bl_description = (
        "Give the selected pieces of this kind the size and materials above. Pendant cords reach the ceiling again"
    )
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        props, changed = context.window_manager.fork_furniture, 0
        for obj in context.selected_objects:
            element = tool.Ifc.get_entity(obj)
            if element is None or element.is_a("IfcTypeObject"):
                continue
            data = builder.data_of(element)
            if data and data["kind"] == props.kind:
                settings = dict(props.to_settings(props.kind), cord=data.get("cord", 0.0))
                if props.kind in logic.HANGING:  # the shade stays where it is, the cord reaches the ceiling again
                    height = settings["size"][2]
                    shade_top = obj.matrix_world @ Vector((0.0, -data["depth"] / 2000, height / 1000))
                    ceiling = ceiling_over(context, shade_top)
                    if ceiling is not None:
                        settings["cord"] = round((ceiling - shade_top.z) * 1000, 1)
                try:
                    changed += builder.change(element, settings)
                except logic.FurnitureError as error:
                    self.report({"ERROR"}, str(error))
                    return {"CANCELLED"}
        if not changed:
            self.report({"INFO"}, f"Nothing to change: no other selected {logic.KINDS[props.kind][0].lower()}")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Changed {changed}")
        return {"FINISHED"}


EITHER_WAY = (*foliage.KINDS, "CURTAIN", "PAPER_LAMP", "COAT_SHELF")  # not alike, but nobody asks for the other one


class MirrorPiece(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_piece_mirror"
    bl_label = "Mirror"
    bl_description = "Turn the selected pieces into their mirror image, where they stand"
    bl_options = {"REGISTER", "UNDO"}

    @staticmethod
    def handed(obj, element) -> bool:
        """A piece of ours that is not alike on both sides."""
        from bonsai.bim.module.block import mirrored_types

        element_type = ifcopenshell.util.element.get_type(element) if element is not None else None
        data = builder.data_of(element_type) if element_type not in (None, element) else None
        if data is None or data["kind"] in EITHER_WAY:
            return False
        return mirrored_types.is_handed(obj, element_type)

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and any(
            cls.handed(o, tool.Ifc.get_entity(o)) for o in context.selected_objects
        )

    def _execute(self, context):
        from bonsai.bim.module.block import mirrored_types

        swap = mirrored_types.Swap()
        for obj in context.selected_objects:
            element = tool.Ifc.get_entity(obj)
            if self.handed(obj, element):
                swap.add(obj, element)
        names = {e: (e.Name, ifcopenshell.util.element.get_type(e).Name) for p in swap.by_type.values() for _o, e in p}
        if swap.run():
            self.report({"WARNING"}, "Some have a shape of their own and were left as they are")
        for element, (name, of_type) in names.items():  # a name of its own stays
            if name == of_type:
                element.Name = ifcopenshell.util.element.get_type(element).Name
                tool.Root.set_object_name(tool.Ifc.get_object(element), element)
        return {"FINISHED"}


class RenewPieces(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_piece_renew"
    bl_label = "Rounded Shape"
    bl_description = (
        "This one was made with an older, square shape. Gives all WCs and wash basins in the project the rounded one, "
        "in the model and in drawings. They stay where they are and keep their size"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        element = tool.Ifc.get_entity(context.active_object) if tool.Ifc.get() and context.active_object else None
        return element is not None and builder.has_older_shape(ifcopenshell.util.element.get_type(element))

    def _execute(self, context):
        older = [t for t in tool.Ifc.get().by_type("IfcTypeProduct") if builder.has_older_shape(t)]
        for element_type in older:
            builder.renew(element_type)
        self.report({"INFO"}, f"{len(older)} type{'s have' if len(older) > 1 else ' has'} the rounded shape now")
        return {"FINISHED"}


class StoreFurnitureShapes(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_furniture_shapes"
    bl_label = "Add Missing 2D Shapes"
    bl_description = (
        "Store a light silhouette for drawings on every furniture, cabinet and plant type of these tools that has "
        "none: in plans, and for plants in elevations and sections too. Shapes that are already there are kept"
    )
    bl_options = {"REGISTER", "UNDO"}

    def _execute(self, context):
        file = tool.Ifc.get()
        loose = [e for e in file.by_type("IfcFurnishingElement") if not ifcopenshell.util.element.get_type(e)]
        found = (*file.by_type("IfcTypeProduct"), *loose)  # fillers and worktops have no type
        added = sum(symbols.store(file, element_type) for element_type in found)
        if not added:
            self.report({"INFO"}, "Every type has its 2D shapes already")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Added 2D shapes to {added} types and loose pieces")
        return {"FINISHED"}
