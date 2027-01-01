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

"""Add a storey, or change its name or height, from the ladder. The padlock beside Whole Building turns all of it off."""

import bpy
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
from mathutils import Matrix

import bonsai.tool as tool
from bonsai.bim.module.spatial import container_delete, next_storey, storey_field, storey_order

from . import card, storeys

LOCKED = "fork_storeys_locked"

editing: tuple[int, str] | None = None  # (storey, "NAME" or "HEIGHT") that is open for typing
text: str = ""
wrong: bool = False
fresh: bool = False  # nothing typed yet: the text is marked, and the first key takes its place


def forget() -> None:
    global editing, text, wrong, fresh
    editing, text, wrong, fresh = None, "", False, False


def is_locked(scene) -> bool:
    return getattr(scene, LOCKED, False)


def building():
    """Where a new storey goes: the building of the storey that is drawn on, else the first one."""
    ifc_file = tool.Ifc.get()
    try:
        found = next_storey.building_of(ifc_file.by_id(storeys.active_id()))
    except RuntimeError:
        found = None
    if found is None or not found.is_a("IfcBuilding"):
        found = next(iter(ifc_file.by_type("IfcBuilding")), None)
    return found


def _refusal(name: str, but: int = 0) -> str:
    """Storeys are told apart by their names, in the links too."""
    if not name.strip():
        return "A storey needs a name"
    if any(s.id() != but and (s.Name or "") == name.strip() for s in tool.Ifc.get().by_type("IfcBuildingStorey")):
        return f"There is a storey called {name.strip()} already"
    return ""


def write_elevation(storey) -> None:
    """Other programs read the height there, and not from where the storey is placed."""
    height = round(ifcopenshell.util.placement.get_storey_elevation(storey), 6)
    if storey.Elevation is None or abs(storey.Elevation - height) > 1e-6:
        tool.Ifc.run("attribute.edit_attributes", product=storey, attributes={"Elevation": height})


class AddStorey(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_add_storey"
    bl_label = "New Storey"
    bl_description = "Add a storey to the building"
    bl_options = {"REGISTER", "UNDO"}

    name: bpy.props.StringProperty(name="Name")
    height: bpy.props.FloatProperty(name="Height", subtype="DISTANCE", description="Level of the storey's floor")

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and not is_locked(context.scene)

    def invoke(self, context, event):
        if (parent := building()) is None:
            self.report({"ERROR"}, "This project has no building to add a storey to")
            return {"CANCELLED"}
        self.name, self.height = next_storey.for_building(tool.Ifc.get(), parent)
        return context.window_manager.invoke_props_dialog(self, width=260, confirm_text="Add")

    def draw(self, context):
        self.layout.use_property_split = True
        self.layout.prop(self, "name")
        self.layout.prop(self, "height")
        if refusal := _refusal(self.name):
            self.layout.label(text=refusal, icon="ERROR")

    def _execute(self, context):
        if refusal := _refusal(self.name):
            self.report({"ERROR"}, refusal)
            return {"CANCELLED"}
        bpy.ops.bim.add_part_to_object(
            part_class="IfcBuildingStorey",
            part_name=self.name.strip(),
            element=building().id(),
            level=self.height,
            has_level=True,
        )
        write_elevation(next(s for s in tool.Ifc.get().by_type("IfcBuildingStorey") if s.Name == self.name.strip()))
        return {"FINISHED"}


class RemoveStorey(bpy.types.Operator, tool.Ifc.Operator):
    """The storey that is drawn on. What is on it: Bonsai's own window asks whether it moves or goes too."""

    bl_idname = "bim.fork_simple_remove_storey"
    bl_label = "Delete Storey"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and not is_locked(context.scene)

    def invoke(self, context, event):
        storey = tool.Root.get_default_container()
        if storey is None or not storey.is_a("IfcBuildingStorey"):
            self.report({"ERROR"}, "Click the storey first")
            return {"CANCELLED"}
        tree = container_delete.get_container_tree(storey)
        if len(tree) > 1 or container_delete.get_contents(tree):
            bpy.ops.bim.delete_container("INVOKE_DEFAULT", container=storey.id())
            return {"CANCELLED"}  # that one is a step of its own to undo
        return self.execute(context)

    def _execute(self, context):
        storey, name = tool.Root.get_default_container(), ""
        others = [s for s in tool.Ifc.get().by_type("IfcBuildingStorey") if s != storey]
        if storey is None or not storey.is_a("IfcBuildingStorey") or not others:
            return {"CANCELLED"}
        name, height = storey.Name, ifcopenshell.util.placement.get_storey_elevation(storey)
        nearest = min(others, key=lambda s: abs(ifcopenshell.util.placement.get_storey_elevation(s) - height))
        bpy.ops.bim.delete_container(container=storey.id())
        tool.Spatial.set_default_container(nearest)
        storey_field.sort_list_soon()
        self.report({"INFO"}, f"{name} is deleted. Nothing was on it")
        return {"FINISHED"}


class EditStorey(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_edit_storey"
    bl_label = "Edit Storey"
    bl_description = "Change the name or the height of a storey. What stands on it moves along"
    bl_options = {"REGISTER", "UNDO"}

    storey: bpy.props.IntProperty(options={"HIDDEN"})
    name: bpy.props.StringProperty(name="Name", options={"SKIP_SAVE"}, description="Empty: not changed")
    move: bpy.props.FloatProperty(name="Move", subtype="DISTANCE", options={"SKIP_SAVE"}, description="Upwards")

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and not is_locked(context.scene)

    def _execute(self, context):
        storey = tool.Ifc.get().by_id(self.storey)
        obj = tool.Ifc.get_object(storey)
        if self.name and self.name != storey.Name:
            tool.Spatial.edit_container_name(storey, self.name)
            tool.Root.set_object_name(obj, storey)
            tool.Collector.assign(obj)
        if abs(self.move) > 1e-6:
            count = move_storey(context, storey, self.move)
            self.report({"INFO"}, f"{storey.Name}: moved {self.move * 1000:+.0f} mm with {count} objects")
        storey_field.sort_list_soon()
        return {"FINISHED"}


def _depth(placement) -> int:
    depth = 0
    while placement := getattr(placement, "PlacementRelTo", None):
        depth += 1
    return depth


def move_storey(context, storey, up: float) -> int:
    """The storey and all that is on it. Things of other storeys stay, however the file has tied them together."""
    ifc_file = tool.Ifc.get()
    unit = ifcopenshell.util.unit.calculate_unit_scale(ifc_file)
    context.view_layer.update()
    contents = [e for e in ifcopenshell.util.element.get_decomposition(storey) if getattr(e, "ObjectPlacement", None)]
    contents.sort(key=lambda e: _depth(e.ObjectPlacement))
    height = lambda e: ifcopenshell.util.placement.get_local_placement(e.ObjectPlacement)[2][3] * unit
    before = {e.id(): height(e) for e in contents}

    ours = {storey.id(), *before}
    others, queue = [], [storey.ObjectPlacement]
    while queue:  # what the file places from this storey, whoever it belongs to
        for child in getattr(queue.pop(), "ReferencedByPlacements", ()):
            queue.append(child)
            others += [e for e in child.PlacesObject if e.id() not in ours]
    others = [(e, height(e)) for e in sorted(others, key=lambda e: _depth(e.ObjectPlacement))]

    def lift(element, metres: float) -> None:
        matrix = ifcopenshell.util.placement.get_local_placement(element.ObjectPlacement).copy()
        matrix[:3, 3] *= unit
        matrix[2][3] += metres
        tool.Ifc.run("geometry.edit_object_placement", product=element, matrix=matrix, should_transform_children=True)

    lift(storey, up)
    for element in contents:
        if abs(missing := before[element.id()] + up - height(element)) > 1e-6:
            lift(element, missing)
    for element, was in others:
        if abs(missing := was - height(element)) > 1e-6:
            lift(element, missing)

    count = 0
    for element in [storey, *contents]:
        obj = tool.Ifc.get_object(element)
        if not isinstance(obj, bpy.types.Object):
            continue
        obj.matrix_world = Matrix.Translation((0, 0, up)) @ obj.matrix_world
        count += element != storey
    context.view_layer.update()
    for element in [storey, *contents]:
        if isinstance(obj := tool.Ifc.get_object(element), bpy.types.Object):
            tool.Geometry.record_object_position(obj)
    write_elevation(storey)
    return count


class StoreyText(bpy.types.Operator):
    bl_idname = "bim.fork_simple_storey_text"
    bl_label = "Type in the Ladder"
    bl_options = {"INTERNAL"}

    storey: bpy.props.IntProperty()
    what: bpy.props.EnumProperty(items=[("NAME", "Name", ""), ("HEIGHT", "Height", "")])

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.area is not None and not is_locked(context.scene)

    def invoke(self, context, event):
        self.area, self.file = context.area, tool.Ifc.get()
        self.open(self.what)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def open(self, what: str) -> None:
        """What is there is marked: typing replaces it, an arrow or End goes on with it."""
        global editing, text, wrong, fresh
        editing, wrong, fresh = (self.storey, what), False, True
        storey = self.file.by_id(self.storey)
        storey_order.sorted_storeys(self.file)
        text = (storey.Name or "") if what == "NAME" else str(storeys._millimetres(storey_order.elevation(storey)))
        self.area.tag_redraw()

    def end(self, context):
        forget()
        self.area.tag_redraw()
        return {"FINISHED"}

    def cancel(self, context):
        forget()

    def apply(self) -> bool:
        global wrong
        if fresh:
            return True
        storey = self.file.by_id(self.storey)
        if editing[1] == "NAME":
            if text.strip() == (storey.Name or ""):
                return True
            if _refusal(text, self.storey):
                wrong = True
                return False
            bpy.ops.bim.fork_simple_edit_storey("EXEC_DEFAULT", True, storey=self.storey, name=text.strip())
        elif text:
            metres = card.metres(text, -1000)
            if metres is None:
                wrong = True
                return False
            storey_order.sorted_storeys(self.file)
            now = storey_order.elevation(storey) * ifcopenshell.util.unit.calculate_unit_scale(self.file)
            bpy.ops.bim.fork_simple_edit_storey("EXEC_DEFAULT", True, storey=self.storey, move=metres - now)
        return True

    def modal(self, context, event):
        global text, wrong, fresh
        if tool.Ifc.get() is not self.file or editing is None:
            return self.end(context)
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TIMER", "MOUSEMOVE"}:
            return {"PASS_THROUGH"}
        if event.value not in {"PRESS", "DOUBLE_CLICK"}:
            return {"RUNNING_MODAL"}
        if event.type in {"ESC", "RIGHTMOUSE"}:
            return self.end(context)
        if event.type in {"RET", "NUMPAD_ENTER", "LEFTMOUSE"}:
            return self.end(context) if self.apply() else {"RUNNING_MODAL"}
        if event.type == "TAB":
            if self.apply():
                self.open("HEIGHT" if editing[1] == "NAME" else "NAME")
        elif event.type == "BACK_SPACE":
            text, wrong, fresh = "" if event.ctrl or fresh else text[:-1], False, False
        elif event.type == "DEL" and fresh:
            text, wrong, fresh = "", False, False
        elif event.type in {"LEFT_ARROW", "RIGHT_ARROW", "HOME", "END"}:
            fresh = False
        elif event.type == "V" and event.ctrl:
            pasted = " ".join(context.window_manager.clipboard.split())[:60]
            text, wrong, fresh = ("" if fresh else text) + pasted, False, False
        elif event.unicode and event.unicode.isprintable() and not event.ctrl and not event.oskey:
            text, wrong, fresh = ("" if fresh else text) + event.unicode, False, False
        self.area.tag_redraw()
        return {"RUNNING_MODAL"}


class LockStoreys(bpy.types.Operator):
    bl_idname = "bim.fork_simple_lock_storeys"
    bl_label = "Lock Storeys"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        setattr(context.scene, LOCKED, not is_locked(context.scene))
        return {"FINISHED"}


def register() -> None:
    setattr(bpy.types.Scene, LOCKED, bpy.props.BoolProperty(options={"HIDDEN"}))


def unregister() -> None:
    forget()
    delattr(bpy.types.Scene, LOCKED)
