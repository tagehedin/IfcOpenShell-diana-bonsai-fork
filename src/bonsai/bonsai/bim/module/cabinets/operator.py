"""Cabinets: operators and settings (fork, 2026-12-22)."""

from __future__ import annotations

import math

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree

import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.cabinets import builder, linked, logic, preview, row, row_window
from bonsai.bim.module.model import fork_start_from
from bonsai.bim.module.model.decorator import PolylineDecorator
from bonsai.bim.module.model.polyline import PolylineOperator

WALLS = ("IfcWall", "IfcPlate", "IfcMember", "IfcColumn", "IfcCovering")  # what a cabinet can stand against
FLOORS = ("IfcSlab", "IfcCovering", "IfcRoof")
FLOOR_FINISH = 0.06  # the thickest one that a linked slab is taken to lie under (m)


def _usual_sizes(self, context):
    if logic.KINDS[self.kind][0] != self.run:
        self.kind = logic.RUNS[self.run][4]  # which sets the sizes too
    else:
        self.underside, self.height, self.depth = logic.usual(self.kind)


def _kind_chosen(self, context):
    if self.run != logic.KINDS[self.kind][0]:
        self.run = logic.KINDS[self.kind][0]
    self.underside, self.height, self.depth = logic.usual(self.kind)


class ForkCabinetProperties(bpy.types.PropertyGroup):
    run: bpy.props.EnumProperty(
        name="Cabinets",
        items=[(key, value[0], f"{value[0]} cabinets") for key, value in logic.RUNS.items()],
        update=_usual_sizes,
    )
    kind: bpy.props.EnumProperty(
        name="Kind",
        description="What a new run is filled with. The list of its pieces can then have others among them",
        items=[(key, f"{logic.RUNS[value[0]][0]}: {value[1]}", value[2]) for key, value in logic.KINDS.items()],
        default="DRAWERS",
        update=_kind_chosen,
    )
    module: bpy.props.FloatProperty(
        name="Cabinet Width (mm)",
        description="A new run is filled with this width as often as it fits, then with 600 and 400 where they are "
        "smaller, and the rest becomes a filler",
        default=logic.MODULES[0],
        min=100,
        max=2000,
        precision=0,
        step=1000,
    )
    underside: bpy.props.FloatProperty(
        name="Underside (mm)", description="Above the floor", default=0, min=0, max=3000, precision=0
    )
    plinth_height: bpy.props.FloatProperty(name="Plinth Height (mm)", default=logic.PLINTH, min=0, max=400, precision=0)
    overhang: bpy.props.FloatProperty(
        name="Worktop Overhang (mm)",
        description="How far the worktop reaches in front of the cabinets. Below 0: their fronts stand out in front of it, "
        "-26 for a worktop of 600 over cabinets of 626",
        default=logic.WORKTOP_OVERHANG,
        min=-200,
        max=400,
        precision=0,
    )
    list_pieces: bpy.props.BoolProperty(
        name="List the Pieces",
        description="Show the new run as a list before it is built, to choose the kind and width of each piece",
        default=True,
    )
    depth: bpy.props.FloatProperty(name="Depth (mm)", default=600, min=100, max=1200, precision=0)
    height: bpy.props.FloatProperty(name="Height (mm)", default=870, min=100, max=3500, precision=0)
    worktop: bpy.props.BoolProperty(name="Worktop", default=True)
    filler_at_start: bpy.props.BoolProperty(
        name="Filler at the Start",
        description="What is left of the run goes where you begin to draw. Otherwise where you end",
    )
    front: bpy.props.StringProperty(name="Fronts", default="Vit lucka")
    carcass: bpy.props.StringProperty(name="Cabinet", default="Vit lucka")
    plinth: bpy.props.StringProperty(name="Plinth", default="Vit lucka")
    top: bpy.props.StringProperty(name="Worktop", default="Rostfritt stål")

    def to_settings(self) -> dict:
        names = {"front": self.front, "carcass": self.carcass, "plinth": self.plinth, "worktop": self.top}
        return {
            "depth": round(self.depth, 1),
            "height": round(self.height, 1),
            "worktop": self.worktop,
            "filler_at_start": self.filler_at_start,
            "kind": self.kind,
            "module": round(self.module, 1),
            "underside": round(self.underside, 1),
            "plinth": round(self.plinth_height, 1),
            "overhang": round(self.overhang, 1),
            "materials": {part: name.strip() or "Vit lucka" for part, name in names.items()},
        }


def _surfaces(context, classes: tuple[str, ...], lo: Vector, hi: Vector, hidden: bool = False) -> list:
    """Shown objects of these IFC classes that reach into a box in the model (metres). hidden: the others too."""
    out = []
    for ifc_class in classes:
        for element in tool.Ifc.get().by_type(ifc_class):
            obj = tool.Ifc.get_object(element)
            if not isinstance(obj, bpy.types.Object) or obj.type != "MESH" or not (hidden or obj.visible_get()):
                continue
            corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
            if all(min(c[i] for c in corners) <= hi[i] and max(c[i] for c in corners) >= lo[i] for i in range(3)):
                out.append(obj)
    if linked.any_loaded():
        out.append(linked.Faces(context, classes))
    return out


def _cast(objects: list, start: Vector, direction: Vector, distance: float):
    """(place, normal) of the nearest hit among these objects, or None. Asked one by one: a ray through the whole
    model stops at cabinets that are already there, and their backs and undersides lie exactly on wall and floor."""
    best = None
    for obj in objects:
        if isinstance(obj, linked.Faces):
            found = obj.cast(start, direction, distance)
            if found and (best is None or (found[0] - start).length < (best[0] - start).length):
                best = found
            continue
        inverse = obj.matrix_world.inverted()
        local = inverse.to_3x3() @ direction
        if obj.visible_get():
            hit, place, normal, _ = obj.ray_cast(inverse @ start, local.normalized(), distance=distance * local.length)
        else:  # Blender keeps no evaluated mesh for a hidden object, and ray_cast would raise an error
            tree = BVHTree.FromPolygons([v.co for v in obj.data.vertices], [p.vertices for p in obj.data.polygons])
            place, normal, _, _ = tree.ray_cast(inverse @ start, local.normalized(), distance * local.length)
            hit = place is not None
        if hit:
            place = obj.matrix_world @ place
            if best is None or (place - start).length < (best[0] - start).length:
                best = place, (inverse.transposed().to_3x3() @ normal).normalized()
    return best


def _around(points, margin: float) -> tuple[Vector, Vector]:
    reach = Vector((margin, margin, margin))
    return (
        Vector([min(p[i] for p in points) for i in range(3)]) - reach,
        Vector([max(p[i] for p in points) for i in range(3)]) + reach,
    )


def wall_beside(context, start: Vector, finish: Vector) -> tuple[bool, Vector, float] | None:
    """(is the room on the right of the drawn line, the wall's direction into the room, how far in front of the wall
    the start is), or None when it isn't clear which side the wall is on."""
    along = (finish - start).normalized()
    left = Vector((-along.y, along.x, 0.0))
    points = [start.lerp(finish, part) + Vector((0.0, 0.0, 1.2)) for part in (0.15, 0.5, 0.85)]
    objects = _surfaces(context, WALLS, *_around(points, 0.1))
    walls = {True: [], False: []}  # wall on the left?
    for point in points:
        for on_left, side in ((True, left), (False, -left)):
            found = _cast(objects, point - side * 0.03, side, 0.08)
            if found and found[1].dot(side) < -0.5:  # its face is turned towards the line
                walls[on_left].append(found)
    if len(walls[True]) == len(walls[False]):
        return None
    on_left = len(walls[True]) > len(walls[False])
    place, normal = walls[on_left][0]
    normal = Vector((normal.x, normal.y, 0.0)).normalized()
    return on_left, normal, (start - place).dot(normal)


def along_wall(start: Vector, finish: Vector, normal: Vector, gap: float) -> tuple[Vector, Vector]:
    """The drawn line laid exactly on the wall, when it was meant to be: within 3 degrees and 50 mm. Same length."""
    line = finish - start
    if abs(line.normalized().dot(normal)) > math.sin(math.radians(3)) or abs(gap) > 0.05:
        return start, finish
    direction = Vector((-normal.y, normal.x, 0.0))
    if direction.dot(line) < 0:
        direction.negate()
    start = start - normal * gap
    return start, start + direction * line.length


def lay_out(context, start: Vector, finish: Vector, other_side: bool = False) -> tuple[Vector, Vector, bool, bool]:
    """(start, finish, is the room on the right of the line, was no wall found) on the storey's level"""
    start.z = finish.z = tool.Root.get_default_container_elevation()
    wall, on_right = wall_beside(context, start, finish), True
    if wall:
        on_right, normal, gap = wall
        start, finish = along_wall(start, finish, normal, gap)
    return start, finish, on_right != other_side, wall is None


def floor_under(context, point: Vector, below: float = 0.8) -> float | None:
    """Height of the floor at a point given at the storey's level: floors a step up or down count too.

    A slab in a linked file is the structure, and the storey's level is the finished floor: where the slab lies only a
    floor finish below the level, things stand on the level, also before that finish is drawn."""
    top = point + Vector((0.0, 0.0, 0.8))
    objects = _surfaces(context, FLOORS, *_around([top, point - Vector((0.0, 0.0, below))], 0.0))
    found = _cast(objects, top, Vector((0.0, 0.0, -1.0)), 0.8 + below)
    if not found or found[1].z <= 0.99:
        return None
    height = round(found[0].z, 5)  # without the ray's own noise
    if 0.0 < point.z - height <= FLOOR_FINISH:
        own = [obj for obj in objects if not isinstance(obj, linked.Faces)]
        ours = _cast(own, top, Vector((0.0, 0.0, -1.0)), 0.8 + below)
        if not ours or ours[0].z < found[0].z - 1e-4:
            return round(point.z, 5)
    return height


def selected_cabinets(context) -> list:
    out = [tool.Ifc.get_entity(obj) for obj in context.selected_objects]
    return [e for e in out if e is not None and not e.is_a("IfcTypeObject") and builder.data_of(e)]


class TwoClicks(PolylineOperator):
    """Click two points with Bonsai's snapping, then build(). Also used by the Furniture tool.

    An operator using this needs its own __init__ (see DrawCabinets): Blender's comes first and doesn't call ours."""

    prompts = ("Click the Start", "Click the End")
    on_floor_seen = False  # free clicks land on the floor that is seen there, not on the storey's level
    floor_seen: float | None = None  # its height
    more_keys: dict = {}  # shown in the status bar

    def while_drawing(self, context, event) -> None:
        """Called for every event, for a preview or keys of the tool's own."""

    def stop_drawing(self) -> None:
        """Called when the tool is done or left."""

    def _click_on_floor(self, context, event, clicked, first: bool) -> None:
        """A garden lies below the storey's level: there the pointer's place on that level is another one than the
        place on the lawn that the user points at."""
        # also in a drawing, where the view's own ray begins somewhere inside the building
        origin, _, direction = tool.Raycast.get_viewport_ray_data(context, (event.mouse_region_x, event.mouse_region_y))
        place = None
        if first:
            level = tool.Root.get_default_container_elevation()
            hit, location, normal, _, obj, _ = tool.Raycast.visible_ray_cast(
                context, context.evaluated_depsgraph_get(), origin, direction
            )
            element = tool.Ifc.get_entity(obj.original) if hit and obj else None
            # not the roof over the storey, when it is seen from above
            if (
                element is not None
                and normal.z > 0.99
                and any(element.is_a(c) for c in FLOORS)
                and level - 1.5 <= location.z <= level + 0.8
            ):
                place, self.floor_seen = location, round(location.z, 5)
        elif self.floor_seen is not None and abs(direction.z) > 1e-6:  # the second click: at the height of the first
            distance = (self.floor_seen - origin.z) / direction.z
            place = origin + direction * distance if distance > 0 else None
        if place is not None:
            clicked.x, clicked.y = place.x, place.y

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None:
            cls.poll_message_set("Open an IFC project first.")
            return False
        return context.space_data is not None and context.space_data.type == "VIEW_3D"

    def _points(self):
        if fork_start_from.waiting():
            return []
        data = tool.Model.get_polyline_props().insertion_polyline
        return [Vector((p.x, p.y, 0.0)) for p in data[0].polyline_points] if data else []

    def modal(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="MODAL")

    def _modal(self, context, event):
        if self._handle_snap_timer(context, event):
            return {"RUNNING_MODAL"}
        PolylineDecorator.update(event, self.tool_state, self.input_ui, self.snapping_points[0])
        tool.Blender.update_viewport()
        self.handle_lock_axis(context, event)  # before any PASS_THROUGH
        if event.type == "MIDDLEMOUSE":
            self._is_navigating = event.value == "PRESS"
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self.handle_mouse_move(context, event)
            return {"PASS_THROUGH"}
        what = self.prompts[1 if self._points() else 0]
        self.handle_instructions(context, {what: {"icons": True, "keys": ["MOUSE_LMB"]}, **self.more_keys}, [])
        self.handle_mouse_move(context, event, should_round=True)
        self.while_drawing(context, event)
        self.choose_axis(event)
        self.handle_snap_selection(context, event)
        self.handle_keyboard_input(context, event)
        before, typed = len(self._points()), self.tool_state.is_input_on
        free = self.snapping_points[0]["type"] == "Plane"
        self.handle_inserting_polyline(context, event)
        points = self._points()
        if len(points) > before == 0:
            self.floor_seen = None  # the first point may be a new one, after Backspace
        if len(points) > before and free and not typed:
            # clicked in the open, on nothing: whole 10 mm. In the polyline itself, so typed lengths start from there
            last = tool.Model.get_polyline_props().insertion_polyline[0].polyline_points[-1]
            if self.on_floor_seen:
                self._click_on_floor(context, event, last, first=before == 0)
            last.x, last.y = round(last.x, 2), round(last.y, 2)
            points = self._points()
        if len(points) >= 2:
            self.tool_state.plane_method = None
            self.cleanup(context)
            self.stop_drawing()
            return self.build(context, points[0], points[1])
        cancel = self.handle_cancelation(context, event)
        if cancel is not None:
            self.stop_drawing()
        return cancel if cancel is not None else {"RUNNING_MODAL"}

    def invoke(self, context, event):
        return IfcStore.execute_ifc_operator(self, context, event, method="INVOKE")

    def _invoke(self, context, event):
        PolylineOperator.invoke(self, context, event)
        self.tool_state.use_default_container = True
        self.set_initial_plane_method(context, event, "XY")
        return {"RUNNING_MODAL"}


class DrawCabinets(bpy.types.Operator, TwoClicks, tool.Ifc.Operator):
    prompts = ("Click the Start of the Run", "Click the End of the Run")
    bl_idname = "bim.fork_cabinets_draw"
    bl_label = "Draw Cabinets"
    bl_description = (
        "Click where the run starts and ends along the wall. It is filled with cabinets of one width, and what is left "
        "becomes a filler; then a list of the pieces opens, where each of them can be changed. The backs go against "
        "the wall, and the orange line shows where the fronts will be. F puts them on the other side. Ctrl turns "
        "snapping on and off, type lengths with D"
    )
    bl_options = {"REGISTER", "UNDO"}

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    more_keys = {"Other Side": {"icons": True, "keys": ["EVENT_F"]}}
    other_side = False
    _shown = None

    def while_drawing(self, context, event) -> None:
        if event.type == "F" and event.value == "PRESS" and not self.tool_state.is_input_on:
            self.other_side = not self.other_side
        points = self._points()
        if len(points) != 1 or not (mouse := tool.Model.get_polyline_props().snap_mouse_point):
            preview.hide()
            self._shown = None
            return
        start, finish = points[0], Vector((mouse[0].x, mouse[0].y, 0.0))
        now = (round(finish.x, 3), round(finish.y, 3), self.other_side)
        if now == self._shown or (finish - start).length < 0.05:
            return
        self._shown = now
        start, finish, on_right, _ = lay_out(context, start, finish, self.other_side)
        along = (finish - start).normalized()
        room = Vector((along.y, -along.x, 0.0)) * (1 if on_right else -1)
        settings = context.window_manager.fork_cabinets
        underside = settings.underside / 1000
        joints = logic.joints((finish - start).length * 1000, settings.filler_at_start, on_right, settings.module)
        high = underside + settings.height / 1000
        preview.show(start, finish, room, settings.depth / 1000, underside, high, [x / 1000 for x in joints])

    def stop_drawing(self) -> None:
        preview.hide()

    def build(self, context, start, finish):
        props = context.window_manager.fork_cabinets
        start, finish, on_right, unclear = lay_out(context, start, finish, self.other_side)
        along = (finish - start).normalized()
        room = Vector((along.y, -along.x, 0.0)) * (0.3 if on_right else -0.3)
        floor = floor_under(context, start.lerp(finish, 0.5) + room)
        if floor is not None:
            start.z = finish.z = floor
        settings = props.to_settings()
        try:
            if props.list_pieces and not bpy.app.background:
                row_window.begin(props.run, start, finish, on_right, settings)
                row_window.open_soon()
                return {"CANCELLED"}  # nothing is built yet: the window does it, as one step to undo
            elements = builder.make_run(props.run, start, finish, on_right, settings)
        except logic.CabinetError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        row_window.select(context, elements)
        text = logic.text((finish - start).length * 1000, props.module)
        if unclear and not self.other_side:
            self.report({"WARNING"}, f"{text}. No wall found: the fronts face the right side of your line")
        else:
            self.report({"INFO"}, text)
        return {"FINISHED"}


class ChangeCabinet(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_cabinets_change"
    bl_label = "Change Cabinet"
    bl_description = "Change the selected cabinets to this kind. Size and materials stay"
    bl_options = {"REGISTER", "UNDO"}

    kind: bpy.props.EnumProperty(items=[(key, value[1], "") for key, value in logic.KINDS.items()])

    def _execute(self, context):
        changed = 0
        for obj in context.selected_objects:
            element = tool.Ifc.get_entity(obj)
            if element is None or element.is_a("IfcTypeObject") or not builder.data_of(element):
                continue
            had_bowls = builder.data_of(element)["kind"] == "SINK_BOWLS"
            if builder.change(element, self.kind):
                changed += 1
                if had_bowls or self.kind == "SINK_BOWLS":
                    row.fit_worktop(tool.Ifc.get_entity(obj))
        if not changed:
            self.report({"INFO"}, "Nothing to change among the selected cabinets")
            return {"CANCELLED"}
        self.report({"INFO"}, f"Changed {changed} cabinet{'s' if changed > 1 else ''}")
        return {"FINISHED"}
