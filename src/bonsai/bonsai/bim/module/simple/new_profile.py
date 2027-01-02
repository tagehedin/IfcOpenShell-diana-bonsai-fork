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

"""New Column, Beam, Member or Pile Type, and the same window to change one: shape, size and material (fork).

In IFC such a type is a material with a profile. A cross has no profile class of its own there and is drawn by its
corners; it is read back from them."""

import bpy
import ifcopenshell.api.material
import ifcopenshell.api.root
import ifcopenshell.util.element
import ifcopenshell.util.unit

import bonsai.tool as tool
from bonsai.bim.module.layered_type import logic
from bonsai.bim.module.material import material_styles
from bonsai.bim.module.model import profile as profiles

from . import new_type

THINGS = {
    "COLUMN": ("IfcColumnType", "COLUMN"),
    "BEAM": ("IfcBeamType", "BEAM"),
    "MEMBER": ("IfcMemberType", "MEMBER"),
    "PILE": ("IfcPileType", "DRIVEN"),
}
SHAPES = (  # key, name, what is asked for
    ("RECT", "Rectangle", ("width", "depth")),
    ("ROUND", "Round", ("width",)),
    ("TUBE", "Square Tube", ("width", "depth", "wall")),
    ("PIPE", "Round Tube", ("width", "wall")),
    ("I", "I Beam", ("width", "depth", "wall", "flange")),
    ("CROSS", "Cross", ("width", "depth", "wall")),
)
ASKED = {key: asked for key, _name, asked in SHAPES}


class ForkNewProfileProps(bpy.types.PropertyGroup):
    thing: bpy.props.StringProperty()
    type_id: bpy.props.IntProperty()  # 0: a new one
    name: bpy.props.StringProperty(name="Name", description="Empty: named after its material and size")
    mark: bpy.props.StringProperty(name="Type Mark", description="The short name of the type on drawings and in lists")
    shape: bpy.props.EnumProperty(name="Shape", items=[(key, name, "") for key, name, _asked in SHAPES])
    width: bpy.props.FloatProperty(name="Width (mm)", default=100, min=1, precision=1, step=1000)
    depth: bpy.props.FloatProperty(name="Depth (mm)", default=100, min=1, precision=1, step=1000)
    wall: bpy.props.FloatProperty(name="Thickness (mm)", default=8, min=0.5, precision=1, step=100)
    flange: bpy.props.FloatProperty(name="Flange (mm)", default=12, min=0.5, precision=1, step=100)
    material: bpy.props.PointerProperty(type=new_type.Layer)


def props() -> ForkNewProfileProps:
    return bpy.context.window_manager.fork_new_profile


def _mm() -> float:
    return 0.001 / ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())


def _set_of(element_type):
    found = ifcopenshell.util.element.get_material(element_type)
    return found if found is not None and found.is_a("IfcMaterialProfileSet") else None


def has_profile(element_type) -> bool:
    """Can the type be changed here?"""
    found = _set_of(element_type)
    return bool(found and len(found.MaterialProfiles) == 1 and read(found.MaterialProfiles[0].Profile))


def read(profile) -> dict | None:
    """{shape and sizes in mm} of a profile that this window could have made."""
    if profile is None:
        return None
    mm, of_class = _mm(), profile.is_a()
    if of_class == "IfcRectangleProfileDef":
        found = ("RECT", profile.XDim, profile.YDim, None, None)
    elif of_class == "IfcCircleProfileDef":
        found = ("ROUND", profile.Radius * 2, None, None, None)
    elif of_class == "IfcRectangleHollowProfileDef":
        found = ("TUBE", profile.XDim, profile.YDim, profile.WallThickness, None)
    elif of_class == "IfcCircleHollowProfileDef":
        found = ("PIPE", profile.Radius * 2, None, profile.WallThickness, None)
    elif of_class == "IfcIShapeProfileDef":
        found = ("I", profile.OverallWidth, profile.OverallDepth, profile.WebThickness, profile.FlangeThickness)
    elif of_class == "IfcArbitraryClosedProfileDef" and profile.OuterCurve.is_a("IfcPolyline"):
        points = {tuple(round(abs(v), 6) for v in p.Coordinates) for p in profile.OuterCurve.Points}
        if len(profile.OuterCurve.Points) != 13 or len(points) != 3:
            return None
        x, y = max(p[0] for p in points), max(p[1] for p in points)
        half = min(p[0] for p in points)
        if points != {(x, half), (half, half), (half, y)}:
            return None
        found = ("CROSS", 2 * x, 2 * y, 2 * half, None)
    else:
        return None
    sizes = zip(("width", "depth", "wall", "flange"), found[1:])
    return {"shape": found[0], **{key: round(value / mm, 2) for key, value in sizes if value is not None}}


def size_text() -> str:
    p = props()
    return "x".join(f"{getattr(p, key):g}" for key in ASKED[p.shape])


def full_name() -> str:
    p = props()
    return p.name.strip() or f"{p.material.material.strip()} {size_text()}".strip()


def make(ifc_file):
    p, mm = props(), _mm()
    width, depth, wall, flange = p.width * mm, p.depth * mm, p.wall * mm, p.flange * mm
    settings = {"ProfileType": "AREA", "ProfileName": f"{size_text()}"}
    if p.shape == "CROSS":
        x, y, h = width / 2, depth / 2, wall / 2
        ring = [
            (h, h),
            (h, y),
            (-h, y),
            (-h, h),
            (-x, h),
            (-x, -h),
            (-h, -h),
            (-h, -y),
            (h, -y),
            (h, -h),
            (x, -h),
            (x, h),
        ]
        corners = [ifc_file.createIfcCartesianPoint(point) for point in ring]
        curve = ifc_file.createIfcPolyline([*corners, corners[0]])
        return ifc_file.create_entity("IfcArbitraryClosedProfileDef", OuterCurve=curve, **settings)
    if ifc_file.schema == "IFC2X3":  # has to be given there
        settings["Position"] = ifc_file.createIfcAxis2Placement2D(ifc_file.createIfcCartesianPoint((0.0, 0.0)))
    of_class, sizes = {
        "RECT": ("IfcRectangleProfileDef", {"XDim": width, "YDim": depth}),
        "ROUND": ("IfcCircleProfileDef", {"Radius": width / 2}),
        "TUBE": ("IfcRectangleHollowProfileDef", {"XDim": width, "YDim": depth, "WallThickness": wall}),
        "PIPE": ("IfcCircleHollowProfileDef", {"Radius": width / 2, "WallThickness": wall}),
        "I": (
            "IfcIShapeProfileDef",
            {"OverallWidth": width, "OverallDepth": depth, "WebThickness": wall, "FlangeThickness": flange},
        ),
    }[p.shape]
    return ifc_file.create_entity(of_class, **sizes, **settings)


def problems() -> list[str]:
    p, ifc_file, found = props(), tool.Ifc.get(), []
    if not p.material.material.strip():
        found.append("Choose or write a material")
    least = min(p.width, p.depth) if "depth" in ASKED[p.shape] else p.width
    if p.shape in ("TUBE", "PIPE") and p.wall * 2 >= least:
        found.append("The wall is too thick for the size")
    if p.shape == "CROSS" and p.wall >= least:
        found.append("The arms are thicker than the cross is wide")
    if p.shape == "I" and (p.wall >= p.width or p.flange * 2 >= p.depth):
        found.append("The web or the flanges are too thick for the size")
    others = [t for t in ifc_file.by_type(THINGS[p.thing][0]) if t.id() != p.type_id]
    if any(t.Name == full_name() for t in others):
        found.append(f"There is a type named {full_name()} already")
    return found


class NewProfileType(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_simple_new_profile"
    bl_label = "New Type"
    bl_description = "Make a new type: shape, size and material in one window"
    bl_options = {"UNDO", "INTERNAL"}

    thing: bpy.props.StringProperty(options={"SKIP_SAVE"})
    type_id: bpy.props.IntProperty(options={"SKIP_SAVE"})  # 0: a new one

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None

    def invoke(self, context, event):
        from . import build

        p, ifc_file = props(), tool.Ifc.get()
        p.thing, p.type_id, p.name, p.mark = self.thing, self.type_id, "", ""
        source = self.type_id or build.chosen_type()  # a new one starts from the one that is chosen
        element_type = ifc_file.by_id(source) if source else None
        if element_type is not None and element_type.is_a(THINGS[self.thing][0]) and has_profile(element_type):
            part = _set_of(element_type).MaterialProfiles[0]
            for key, value in read(part.Profile).items():
                setattr(p, key, value)
            p.material.how = p.material.source = ""
            p.material.material = part.Material.Name if part.Material else ""
        if self.type_id:
            p.name, p.mark = element_type.Name or "", new_type._mark_of(element_type)
        name = build.ALL[self.thing][0]
        title, confirm = (f"Edit {name} Type", "Save Type") if self.type_id else (f"New {name} Type", "Create Type")
        return context.window_manager.invoke_props_dialog(self, width=460, title=title, confirm_text=confirm)

    def draw(self, context):
        p, layout = props(), self.layout
        layout.prop(p, "name", placeholder=full_name())
        layout.prop(p, "mark")
        if p.type_id:
            count = len(ifcopenshell.util.element.get_types(tool.Ifc.get().by_id(p.type_id)))
            text = f"{count} in this file {'has' if count == 1 else 'have'} this type and will change with it"
            layout.label(text=text if count else "Nothing in this file has this type yet", icon="INFO")
        box = layout.box().column()
        box.grid_flow(row_major=True, columns=3, even_columns=True, align=True).prop(p, "shape", expand=True)
        row = box.row(align=True)
        for key in ASKED[p.shape]:
            row.prop(p, key, text="Diameter (mm)" if p.shape in ("ROUND", "PIPE") and key == "width" else None)
        row = layout.row(align=True)
        row.alert = not p.material.material.strip()
        row.prop(p.material, "material", icon="MATERIAL", placeholder="Choose or write a name")
        if p.material.material.strip():
            swatch = row.row(align=True)
            swatch.ui_units_x = 1.6
            swatch.prop(p.material, "colour", text="")
        wrong = problems()  # the line is always there: one that comes and goes moves the fields while one types
        layout.label(text=wrong[0] if wrong else "", icon="ERROR" if wrong else "BLANK1")

    def _execute(self, context):
        p, ifc_file = props(), tool.Ifc.get()
        if wrong := problems():
            self.report({"ERROR"}, wrong[0])
            return {"CANCELLED"}
        name, colour = full_name(), tuple(p.material.colour)
        changed = any(abs(a - b) > 1e-4 for a, b in zip(colour, p.material.colour_was))
        material = logic.get_material(ifc_file, p.material.material.strip())
        material_styles.ensure_style(ifc_file, material)
        if changed:
            new_type._set_colour(ifc_file, new_type._style_of(material), colour)
        if p.type_id:
            element_type = ifc_file.by_id(p.type_id)
            self.change(ifc_file, element_type, material)
        else:
            of_class, predefined = THINGS[p.thing]
            if ifc_file.schema == "IFC2X3" and p.thing in ("MEMBER", "PILE"):
                predefined = "NOTDEFINED"
            element_type = ifcopenshell.api.root.create_entity(ifc_file, ifc_class=of_class, predefined_type=predefined)
            ifcopenshell.api.material.assign_material(ifc_file, products=[element_type], type="IfcMaterialProfileSet")
            ifcopenshell.api.material.add_profile(
                ifc_file, profile_set=_set_of(element_type), material=material, profile=make(ifc_file)
            )
            obj = bpy.data.objects.new(name, None)
            tool.Ifc.link(element_type, obj)
            tool.Collector.assign(obj)
        element_type.Name = name
        if hasattr(element_type, "Tag"):
            element_type.Tag = p.mark.strip() or None
        if (found := _set_of(element_type)) is not None and hasattr(found, "Name"):
            found.Name = name
        if obj := tool.Ifc.get_object(element_type):
            tool.Root.set_object_name(obj, element_type)
        new_type.NewType.offer(element_type)
        self.report({"INFO"}, f"{name} is {'saved' if p.type_id else 'made'}")
        return {"FINISHED"}

    @staticmethod
    def change(ifc_file, element_type, material) -> None:
        if not has_profile(element_type):
            return
        part, p = _set_of(element_type).MaterialProfiles[0], props()
        old, now = part.Profile, read(part.Profile)
        wanted = {"shape": p.shape, **{key: round(getattr(p, key), 2) for key in ASKED[p.shape]}}
        if now == wanted and part.Material == material:
            return
        part.Material = material
        if now != wanted:
            part.Profile = make(ifc_file)
            if not ifc_file.get_total_inverses(old):
                ifcopenshell.util.element.remove_deep2(ifc_file, old)
        profiles.DumbProfileRegenerator().regenerate_from_profile_def(part.Profile)


def register() -> None:
    bpy.types.WindowManager.fork_new_profile = bpy.props.PointerProperty(type=ForkNewProfileProps)


def unregister() -> None:
    del bpy.types.WindowManager.fork_new_profile
