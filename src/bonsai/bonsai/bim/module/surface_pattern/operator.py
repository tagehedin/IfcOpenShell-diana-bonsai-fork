# This file was generated with the assistance of an AI coding tool.

from __future__ import annotations

import math
import re

import bpy
import ifcopenshell.api.material
import ifcopenshell.api.style
import ifcopenshell.util.element
import ifcopenshell.util.representation
import numpy as np
from bpy_extras.view3d_utils import region_2d_to_origin_3d, region_2d_to_vector_3d
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.module.cabinets.operator import TwoClicks
from bonsai.bim.module.model.polyline import PolylineOperator
from bonsai.bim.module.surface_pattern import battens, core, linked, texture


def selected(context) -> list:
    """The selected surfaces; a room stands for its finishes."""
    from bonsai.bim.module.room_finish.operator import coverings_of

    out = []
    for element in filter(None, map(tool.Ifc.get_entity, context.selected_objects)):
        if element.is_a("IfcSpace"):
            out += coverings_of(element, "FLOORING")
        elif element.is_a("IfcElement") and core.takes_patterns(element):
            out.append(element)
    return out


def materials_of(element) -> list:
    """The materials that can be seen on a surface: a layered one's two outermost."""
    material = ifcopenshell.util.element.get_material(element, should_skip_usage=True)
    if material is not None and material.is_a("IfcMaterialLayerSet"):
        layers = material.MaterialLayers
        ends = [layers[-1].Material, layers[0].Material] if layers else []
    else:
        ends = ifcopenshell.util.element.get_materials(element)
    return list(dict.fromkeys(m for m in ends if m is not None))


def _place(file, element, place: core.Placement) -> None:
    """Occurrences that share one shape also share its UV map, so they get the same placement."""
    obj = tool.Ifc.get_object(element)
    alike = {element}
    if isinstance(obj, bpy.types.Object) and isinstance(obj.data, bpy.types.Mesh) and obj.data.users > 1:
        alike |= {e for o in bpy.data.objects if o.data == obj.data and (e := tool.Ifc.get_entity(o))}
    for one in alike:
        if one.is_a("IfcElement"):
            core.set_placement(file, one, place)


def _changed(material_name: str | None = None, elements=()) -> None:
    """What shows the patterns follows: the texture in the 3D view and the drawing on the screen."""
    from bonsai.bim.module.cad2 import drawing_view

    if texture.is_on():
        for element in elements:
            if isinstance(obj := tool.Ifc.get_object(element), bpy.types.Object):
                texture.update(obj, element)
        if material_name is not None:
            texture.update_all(material_name)
    drawing_view.request_refresh()


def give_colour(file, material) -> None:
    """A material without a colour gets a light one, so that its joints can show in the 3D view. Real IFC data."""
    if ifcopenshell.util.element.get_pset(material, core.MATERIAL_PSET) is None or material.HasRepresentation:
        return
    context = ifcopenshell.util.representation.get_context(file, "Model", "Body", "MODEL_VIEW")
    if context is None:
        return
    style = ifcopenshell.api.style.add_style(file, name=material.Name)
    grey = {"Name": None, "Red": 0.86, "Green": 0.85, "Blue": 0.82}
    shading = ifcopenshell.api.style.add_surface_style(
        file,
        style=style,
        ifc_class="IfcSurfaceStyleRendering",
        attributes={"SurfaceColour": grey, "ReflectanceMethod": "NOTDEFINED"},
    )
    ifcopenshell.api.style.assign_material_style(file, material=material, style=style, context=context)
    blender_material = bpy.data.materials.new(style.Name)  # as Bonsai's own Add Style does
    tool.Ifc.link(style, blender_material)
    blender_material.use_fake_user = True
    tool.Loader.create_surface_style_rendering(blender_material, shading)
    elements = set(ifcopenshell.util.element.get_elements_by_material(file, material))
    for element in list(elements):  # occurrences have it through their type
        if element.is_a("IfcTypeObject"):
            elements.update(ifcopenshell.util.element.get_types(element))
    objects = [tool.Ifc.get_object(e) for e in elements]
    objects = [o for o in objects if isinstance(o, bpy.types.Object) and isinstance(o.data, bpy.types.Mesh)]
    if objects:
        tool.Geometry.reload_representation(objects)


NEW = "NEW_MATERIAL"
_choices: list = []  # Blender needs the strings kept


def _material_items(self, context):
    global _choices
    names = []
    for element in selected(context):
        names += [m.Name for m in materials_of(element) if m.Name]
    _choices = [(n, n, "") for n in dict.fromkeys(names)] or [
        (NEW, "New, Named as the Type", "The surface has no material yet")
    ]
    return _choices


class SetSurfacePattern(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_surface_pattern"
    bl_label = "Material Pattern"
    bl_description = (
        "Give the material of the selected surface tiles or boards. Every surface with that material shows them, in "
        "plans, elevations and sections and as texture in the 3D view"
    )
    bl_options = {"REGISTER", "UNDO"}

    material: bpy.props.EnumProperty(name="Material", items=_material_items)
    kind: bpy.props.EnumProperty(
        name="Pattern",
        items=[("TILES", "Tiles", ""), ("BOARDS", "Boards", ""), ("NONE", "None", "Take the pattern away")],
    )
    width: bpy.props.FloatProperty(name="Width (mm)", default=100, min=10, max=5000, precision=1)
    height: bpy.props.FloatProperty(name="Height (mm)", default=100, min=10, max=5000, precision=1)
    joint: bpy.props.FloatProperty(name="Joint (mm)", default=0, min=0, max=50, precision=1)
    bond: bpy.props.EnumProperty(
        name="Bond",
        items=[("0", "Stack", "Joints in line"), ("0.5", "Half", ""), ("0.3333", "Third", "")],
    )

    across: bpy.props.EnumProperty(
        name="Direction",
        items=[
            ("ALONG", "Along", "Level on walls, along the longest side of floors"),
            ("ACROSS", "Upright", "Upright on walls, across the longest side of floors"),
        ],
    )

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not selected(context):
            cls.poll_message_set("Select a wall, slab, covering or roof first")
            return False
        return True

    def invoke(self, context, event):
        for _, now in core.sides(selected(context)[0]):
            self.across = "ACROSS" if now.across else "ALONG"
            if any(now.material == item[0] for item in _material_items(self, context)):
                self.material = now.material
            self.width, self.height, self.joint = now.width, now.height or self.height, now.joint
            self.kind = "TILES" if now.height else "BOARDS"
            self.bond = min(("0", "0.5", "0.3333"), key=lambda b: abs(float(b) - now.shift))
            break
        else:
            self._size_from_name(selected(context)[0])
        return context.window_manager.invoke_props_dialog(self, width=320)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "material")
        layout.prop(self, "kind", expand=True)
        if self.kind == "NONE":
            return
        col = layout.column(align=True)
        col.prop(self, "width")
        if self.kind == "TILES":
            col.prop(self, "height")
        col.prop(self, "joint")
        if self.kind == "TILES":
            layout.prop(self, "bond")
        layout.row().prop(self, "across", expand=True)

    def _size_from_name(self, element) -> None:
        """Most tiles are called what they measure: Klinker 300x300."""
        element_type = ifcopenshell.util.element.get_type(element)
        for name in (getattr(element_type, "Name", None), element.Name):
            if found := re.search(r"(\d{2,4})\s*[x×]\s*(\d{2,4})", name or ""):
                self.kind, self.width, self.height = "TILES", float(found[1]), float(found[2])
                return

    def _execute(self, context):
        file, elements = tool.Ifc.get(), selected(context)
        pattern = None
        if self.kind != "NONE":
            tiles = self.kind == "TILES"
            sizes = self.width, self.height if tiles else 0.0, self.joint, float(self.bond) if tiles else 0.0
            pattern = core.Pattern("", *sizes, across=self.across == "ACROSS")
        chosen = [m for e in elements for m in materials_of(e) if m.Name == self.material]
        if not chosen and pattern:  # a surface without a material: the type's name is what the user calls it
            for element in elements:
                if materials_of(element):
                    continue
                owner = ifcopenshell.util.element.get_type(element) or element
                name = owner.Name or "Tiles"
                found = next((m for m in file.by_type("IfcMaterial") if m.Name == name), None)
                found = found or ifcopenshell.api.material.add_material(file, name=name)
                ifcopenshell.api.material.assign_material(file, products=[owner], material=found)
                chosen.append(found)
        for element in elements:  # the first version kept it on the floor's type
            for owner in {element, ifcopenshell.util.element.get_type(element) or element}:
                old = ifcopenshell.util.element.get_pset(owner, core.FLOOR_PSET, should_inherit=False)
                if old and old.get("Tvärs") and pattern and not pattern.height:
                    for one in [element] if owner == element else ifcopenshell.util.element.get_types(owner):
                        at = core.placement_of(one)
                        core.set_placement(file, one, at._replace(angle=at.angle + 90.0))
                core._edit(file, owner, core.FLOOR_PSET, None)
        for material in dict.fromkeys(chosen):
            core.set_on_material(file, material, pattern)
            give_colour(file, material)
            _changed(material.Name)
        if pattern is None and not texture.is_on():
            _changed()
        elif pattern is None:
            texture.remove_all()
            texture.update_all()
        names = ", ".join(dict.fromkeys(m.Name for m in chosen))
        self.report({"INFO"}, f"Pattern {'set on' if pattern else 'removed from'} {names or 'the surface'}")
        return {"FINISHED"}


class PlaceSurfacePattern(TwoClicks, bpy.types.Operator):
    bl_idname = "bim.fork_surface_pattern_place"
    bl_label = "Move Pattern"
    bl_description = (
        "Click where a tile's corner shall be, then the way the courses run. Ctrl turns snapping on and off. "
        "The drawings and the texture follow"
    )
    bl_options = {"REGISTER", "UNDO"}
    prompts = ("Click a Tile's Corner", "Click the Way the Courses Run")

    def __init__(self, *args, **kwargs):
        bpy.types.Operator.__init__(self, *args, **kwargs)
        PolylineOperator.__init__(self)

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        obj = context.active_object
        element = tool.Ifc.get_entity(obj) if obj and obj.select_get() else None
        if element is None or not core.sides(element):
            cls.poll_message_set("Select a surface whose material has a pattern first")
            return False
        return True

    def _points(self):
        data = tool.Model.get_polyline_props().insertion_polyline
        return [Vector((p.x, p.y, p.z)) for p in data[0].polyline_points] if data else []

    on_floor_seen = True  # free clicks: _click_on_floor below

    def _invoke(self, context, event):
        PolylineOperator.invoke(self, context, event)
        level = any(face.level for face in self._facing(context, context.active_object))
        self.tool_state.use_default_container = level
        self.set_initial_plane_method(context, event, "XY" if level else None)  # points in space on a wall
        return {"RUNNING_MODAL"}

    def _click_on_floor(self, context, event, clicked, first: bool) -> None:
        """A click in the open lands on the surface that is seen there."""
        mouse = (event.mouse_region_x, event.mouse_region_y)
        origin = region_2d_to_origin_3d(context.region, context.region_data, mouse)
        direction = region_2d_to_vector_3d(context.region, context.region_data, mouse)
        obj = context.active_object
        inverse = obj.matrix_world.inverted()
        start, way = np.array(inverse @ origin), np.array(inverse.to_3x3() @ direction)
        hits = []
        for face in self._facing(context, obj):
            slope = way @ face.normal
            for offset, flat in face.planes():
                place = start + way * ((offset - start @ face.normal) / slope)
                low, high = flat.reshape(-1, 2).min(axis=0), flat.reshape(-1, 2).max(axis=0)
                beside = np.maximum(np.maximum(low - face.flatten(place), face.flatten(place) - high), 0.0)
                hits.append((round(float(np.linalg.norm(beside)), 3), float((place - start) @ way), place))
        if hits:  # the surface under the pointer; beside all of them, the nearest one's plane
            clicked.x, clicked.y, clicked.z = obj.matrix_world @ Vector(min(hits, key=lambda h: h[:2])[2])

    def _facing(self, context, obj) -> list:
        co, tris, _ = texture._mesh(obj)
        view = context.region_data.view_rotation @ Vector((0, 0, 1))
        view = np.array(obj.matrix_world.inverted().to_3x3() @ view)
        return [f for f in core.faces(tool.Ifc.get_entity(obj), co, tris) if f.normal @ view > 0.1]

    def build(self, context, start, towards):
        obj = context.active_object
        element = tool.Ifc.get_entity(obj)
        inverse = obj.matrix_world.inverted()
        first, second = np.array(inverse @ start), np.array(inverse @ towards)
        facing = self._facing(context, obj)
        if not facing:
            self.report({"ERROR"}, "Turn the view so that you see the patterned side")
            return {"CANCELLED"}
        face = min(facing, key=lambda f: np.abs(f.offset - first @ f.normal).min())
        a, b = face.flatten(first), face.flatten(second)
        if np.linalg.norm(b - a) < 0.01:
            self.report({"ERROR"}, "Click two different places on the surface")
            return {"CANCELLED"}
        place = texture.place_at(face, element, a, math.atan2(*(b - a)[::-1]))
        square = round(place.angle / 90.0) * 90.0
        if abs(place.angle - square) < 5.0:  # by eye along or across the surface means exactly so
            place = texture.place_at(
                face, element, a, face.turn + math.radians(square - core.placement_of(element).angle)
            )
        _place(tool.Ifc.get(), element, place)
        _changed(elements=[element])
        self.report(
            {"INFO"}, f"Moved {place.u:.0f}, {place.v:.0f} mm from the corner, turned {place.angle:.1f} degrees"
        )
        return {"FINISHED"}


class EditPatternPlacement(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_surface_pattern_numbers"
    bl_label = "Placement in Numbers"
    bl_description = "How far the pattern is moved from the surface's corner, and turned. All 0: back to the corner"
    bl_options = {"REGISTER", "UNDO"}

    u: bpy.props.FloatProperty(name="Along (mm)", precision=1)
    v: bpy.props.FloatProperty(name="Across (mm)", precision=1)
    angle: bpy.props.FloatProperty(name="Turned (degrees)", min=-360, max=360, precision=2)

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not any(core.sides(e) for e in selected(context)):
            cls.poll_message_set("Select a surface whose material has a pattern first")
            return False
        return True

    def invoke(self, context, event):
        self.u, self.v, self.angle = core.placement_of(next(e for e in selected(context) if core.sides(e)))
        return context.window_manager.invoke_props_dialog(self, width=260)

    def _execute(self, context):
        elements = [e for e in selected(context) if core.sides(e)]
        for element in elements:
            _place(tool.Ifc.get(), element, core.Placement(self.u, self.v, self.angle))
        _changed(elements=elements)
        return {"FINISHED"}


class PatternFromUV(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_surface_pattern_from_uv"
    bl_label = "Take Placement from UV Map"
    bl_description = (
        "After moving or turning the UV map 'AS Pattern' in Blender's UV editor: the drawings follow. "
        "The tile's size stays the material's"
    )
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        objects = [o for o in context.selected_objects if isinstance(o.data, bpy.types.Mesh)]
        if tool.Ifc.get() is None or not any(o.data.uv_layers.get(texture.UV) for o in objects):
            cls.poll_message_set("Select a surface that shows its pattern in the 3D view first")
            return False
        return True

    def _execute(self, context):
        done = []
        for element in selected(context):
            obj = tool.Ifc.get_object(element)
            if obj and obj.mode != "EDIT" and (place := texture.placement_from_uv(obj, element)) is not None:
                _place(tool.Ifc.get(), element, place)
                done.append(element)
        _changed(elements=done)
        self.report({"INFO"}, f"{len(done)} surfaces placed after their UV map")
        return {"FINISHED"}


def _board_items(self, context):
    global _boards
    names = [p.material for e in selected(context) for _, p in core.sides(e) if not p.height and _stands(e)]
    _boards = [(n, n, "") for n in dict.fromkeys(names)] or [("NONE", "None", "")]
    return _boards


_boards: list = []  # Blender needs the strings kept


def _stands(element) -> bool:
    return element.is_a("IfcWall") or element.is_a("IfcCovering")


class BattensOnJoints(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_battens"
    bl_label = "Battens on Joints"
    bl_description = (
        "Put real battens on the board joints of the selected walls, one object per wall. They stop at windows, doors "
        "and the roof. Run it again when a wall or the pattern has changed. Width 0 takes them away"
    )
    bl_options = {"REGISTER", "UNDO"}

    material: bpy.props.EnumProperty(name="On", items=_board_items)
    width: bpy.props.FloatProperty(name="Width (mm)", default=45, min=0, max=500, precision=0)
    depth: bpy.props.FloatProperty(name="Depth (mm)", default=30, min=2, max=300, precision=0)
    ends: bpy.props.BoolProperty(name="At the Ends Too", default=False)

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or not any(
            not p.height for e in selected(context) if _stands(e) for _, p in core.sides(e)
        ):
            cls.poll_message_set("Select walls whose material has a board pattern first")
            return False
        return True

    def invoke(self, context, event):
        for element in selected(context):
            for covering in battens.battens_of(element):
                if data := battens.settings_of(covering):
                    self.width, self.depth, self.ends = data["width"], data["depth"], data["ends"]
                    if any(item[0] == data["material"] for item in _board_items(self, context)):
                        self.material = data["material"]
                    return context.window_manager.invoke_props_dialog(self)
        return context.window_manager.invoke_props_dialog(self)

    def _execute(self, context):
        done, changed = 0, False
        for element in selected(context):
            obj = tool.Ifc.get_object(element)
            if not _stands(element) or obj is None or obj.mode == "EDIT":
                continue
            changed = changed or bool(battens.battens_of(element))
            if self.width < 1:
                done += battens.remove(element)
            elif any(p.material == self.material and not p.height for _, p in core.sides(element)):
                done += battens.build(element, self.material, self.width, self.depth, self.ends) is not None
        self.report({"INFO"}, f"Battens {'removed from' if self.width < 1 else 'on'} {done} walls")
        # also when old battens went and no joint is left for new ones: Blender keeps no undo step of a cancelled tool
        return {"FINISHED"} if done or changed else {"CANCELLED"}


class ToggleSurfaceTexture(bpy.types.Operator):
    bl_idname = "bim.fork_surface_pattern_texture"
    bl_label = "Patterns in the 3D View"
    bl_description = "Show the joints on the surfaces themselves, in Material Preview and renders. Not saved in the IFC"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def execute(self, context):
        if texture.is_on():
            texture.remove_all()
            return {"FINISHED"}
        count = texture.update_all()
        if not count:
            self.report({"INFO"}, "No surface has a material with a pattern yet")
            return {"CANCELLED"}
        self.report({"INFO"}, f"{count} surfaces show their pattern: see it in Material Preview")
        return {"FINISHED"}


class PatternInDrawing(bpy.types.PropertyGroup):
    shown: bpy.props.BoolProperty(default=True)


def active_drawing(context):
    return tool.Ifc.get_entity(context.scene.camera) if tool.Drawing.is_drawing_active() else None


class PatternsInDrawing(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_surface_patterns_shown"
    bl_label = "Material Patterns in This Drawing"
    bl_description = "Choose which materials show their pattern in the active drawing. A view template can control it"
    bl_options = {"REGISTER", "UNDO"}

    shown: bpy.props.BoolProperty(name="Show Material Patterns", default=True)
    materials: bpy.props.CollectionProperty(type=PatternInDrawing)

    @classmethod
    def poll(cls, context):
        if tool.Ifc.get() is None or active_drawing(context) is None:
            cls.poll_message_set("Activate a drawing first")
            return False
        return True

    def invoke(self, context, event):
        drawing = active_drawing(context)
        self.shown, hidden = core.is_shown(drawing), core.hidden_materials(drawing)
        self.materials.clear()
        names = {m.Name or "" for m in tool.Ifc.get().by_type("IfcMaterial") if core.of_material(m)}
        links = tool.Project.get_project_props().links
        names |= linked.materials(str(tool.Project.get_link_ifc_path(link.filepath)) for link in links)
        for name in sorted(names - {""}):
            item = self.materials.add()
            item.name, item.shown = name, name not in hidden
        return context.window_manager.invoke_props_dialog(self, width=320)

    def draw(self, context):
        from bonsai.bim.module.drawing_template.ui import draw_template_warning

        layout = self.layout
        draw_template_warning(layout, tool.Ifc.get(), active_drawing(context), "patterns")
        layout.prop(self, "shown")
        col = layout.column(align=True)
        col.enabled = self.shown
        for item in self.materials:
            col.prop(item, "shown", text=item.name)

    def _execute(self, context):
        hidden = {item.name for item in self.materials if not item.shown}
        core.set_shown(tool.Ifc.get(), active_drawing(context), self.shown, hidden)
        _changed()
        return {"FINISHED"}
