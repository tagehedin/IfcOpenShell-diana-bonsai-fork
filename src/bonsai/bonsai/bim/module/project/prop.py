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

from collections.abc import Generator
from typing import TYPE_CHECKING, Literal, Union, assert_never, get_args

import bpy
import ifcopenshell.util.element
import ifcopenshell.util.placement
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import PropertyGroup

import bonsai.bim.helper
import bonsai.tool as tool
from bonsai.bim.ifc import IfcStore
from bonsai.bim.module.project.data import ProjectData, ProjectLibraryData
from bonsai.bim.prop import Attribute, ObjProperty


def get_export_schema(self: "BIMProjectProperties", context: bpy.types.Context) -> list[tuple[str, str, str]]:
    if not ProjectData.is_loaded:
        ProjectData.load()
    return ProjectData.data["export_schema"]


def update_export_schema(self: "BIMProjectProperties", context: bpy.types.Context) -> None:
    # Avoid breaking empty enum.
    self["template_file"] = 0


def get_template_file(self: "BIMProjectProperties", context: bpy.types.Context) -> list[tuple[str, str, str]]:
    if not ProjectData.is_loaded:
        ProjectData.load()
    return ProjectData.data["template_file"][self.export_schema]


def get_library_file(self: "BIMProjectProperties", context: bpy.types.Context) -> list[tuple[str, str, str]]:
    if not ProjectData.is_loaded:
        ProjectData.load()
    return ProjectData.data["library_file"]


def update_library_file(self: "BIMProjectProperties", context: bpy.types.Context) -> None:
    if self.library_file != "0":
        filepath = next(p for p in tool.Blender.get_data_dir_paths("libraries", "*.ifc") if p.name == self.library_file)
        bpy.ops.bim.select_library_file(filepath=filepath.__str__())
        ProjectLibraryData.load()
        props = tool.Project.get_project_props()
        library_file = IfcStore.library_file
        assert library_file
        project_library = next(iter(library_file.by_type("IfcProjectLibrary")), None)
        props.selected_project_library = str(project_library.id()) if project_library else "-"


def update_selected_project_library(self: "BIMProjectProperties", context: bpy.types.Context) -> None:
    # Ensure `.is_declared` up to date.
    tool.Project.update_current_library_page()


def get_project_libaries(self: "BIMProjectProperties", context: bpy.types.Context) -> list[tuple[str, str, str]]:
    if not ProjectLibraryData.is_loaded:
        ProjectLibraryData.load()
    return ProjectLibraryData.data["project_libraries_enum"]


def show_library_tree_update(self: "BIMProjectProperties", context: bpy.types.Context) -> None:
    bpy.ops.bim.refresh_library()


def is_editing_project_library_update(self: "BIMProjectProperties", context: bpy.types.Context) -> None:
    if self.is_editing_project_library:
        library_file = IfcStore.library_file
        assert library_file
        self.editing_project_library_id = int(self.selected_project_library)
        project_library = library_file.by_id(int(self.selected_project_library))
        self.project_library_attributes.clear()
        bonsai.bim.helper.import_attributes(project_library, self.project_library_attributes)
        if parent_library := tool.Project.get_parent_library(project_library):
            self.parent_library = str(parent_library.id())
        ProjectLibraryData.load()  # Show edit icon in enum.
        return

    del self["is_editing_project_library"]
    del self["editing_project_library_id"]
    self.project_library_attributes.clear()
    del self["parent_library"]
    ProjectLibraryData.load()  # Hide edit icon in enum.


def get_parent_libaries(self: "BIMProjectProperties", context: bpy.types.Context) -> list[tuple[str, str, str]]:
    if not ProjectLibraryData.is_loaded:
        ProjectLibraryData.load()
    edited_library = str(self.editing_project_library_id)
    # Prevent assigning library to itself.
    enum_items = [i for i in ProjectLibraryData.data["parent_libraries_enum"] if i[0] != edited_library]
    return enum_items


def update_filter_mode(self: "BIMProjectProperties", context: bpy.types.Context) -> None:
    self.filter_categories.clear()
    if self.filter_mode == "NONE":
        return
    file = tool.Ifc.get()
    if self.filter_mode == "DECOMPOSITION":
        if file.schema == "IFC2X3":
            elements = file.by_type("IfcSpatialStructureElement")
        else:
            elements = file.by_type("IfcSpatialElement")
        elements = [(e, ifcopenshell.util.placement.get_storey_elevation(e)) for e in elements]
        elements = sorted(elements, key=lambda e: e[1])
        for element in elements:
            element = element[0]
            new = self.filter_categories.add()
            new.name = "{}/{}".format(element.is_a(), element.Name or "Unnamed")
            new.ifc_definition_id = element.id()
            new.total_elements = sum([len(r.RelatedElements) for r in element.ContainsElements])
    elif self.filter_mode == "IFC_CLASS":
        for ifc_class in sorted(list({e.is_a() for e in file.by_type("IfcElement")})):
            new = self.filter_categories.add()
            new.name = ifc_class
            new.total_elements = len(file.by_type(ifc_class, include_subtypes=False))
    elif self.filter_mode == "IFC_TYPE":
        for ifc_type in sorted(file.by_type("IfcElementType"), key=lambda e: e.Name or "Unnamed"):
            new = self.filter_categories.add()
            new.name = ifc_type.is_a() + "/" + (ifc_type.Name or "Unnamed")
            new.ifc_definition_id = ifc_type.id()
            new.total_elements = len(ifcopenshell.util.element.get_types(ifc_type))


def update_library_element_name(self: "LibraryElement", context: bpy.types.Context) -> None:
    library_file = IfcStore.library_file
    assert library_file

    if self.element_type == "CLASS":
        raise Exception("Unexpected element type for rename: 'CLASS'.")

    def update_element_name(ifc_definition_id: int, name: str) -> None:
        element = library_file.by_id(ifc_definition_id)
        attr_name = tool.Project.get_library_element_attr_name(element)
        previous_name = getattr(element, attr_name)
        if name == previous_name:
            return
        setattr(element, attr_name, name)

    if self.element_type == "ASSET":
        update_element_name(self.ifc_definition_id, self.name)
    elif self.element_type == "LIBRARY":
        assert self.ifc_definition_id, "Renaming for unassigned elements library is not supported."
        update_element_name(self.ifc_definition_id, self.name)
    else:
        assert_never(self.element_type)


LibraryElementType = Literal["ASSET", "CLASS", "LIBRARY"]


class LibraryElement(PropertyGroup):
    name: StringProperty(name="Name", update=update_library_element_name)
    element_type: EnumProperty(items=[(i, i, "") for i in get_args(LibraryElementType)], name="Element Type")
    # Asset group.
    asset_count: IntProperty(name="Asset Count")
    # Asset library.
    has_sublibraries: BoolProperty(name="Has Sublibraries", default=False)
    # Asset.
    ifc_definition_id: IntProperty(name="IFC Definition ID")
    is_declared: BoolProperty(name="Is Declared", default=False)
    is_appended: BoolProperty(name="Is Appended", default=False)
    is_declarable: BoolProperty(
        name="Is Declarable",
        description="Whether element support being declared as part of IfcProjectLibrary",
        default=False,
    )

    if TYPE_CHECKING:
        name: str
        element_type: LibraryElementType
        asset_count: int
        has_sublibraries: bool
        ifc_definition_id: int
        is_declared: bool
        is_appended: bool
        is_declarable: bool


class FilterCategory(PropertyGroup):
    name: StringProperty(name="Name")
    ifc_definition_id: IntProperty(name="IFC Definition ID")
    is_selected: BoolProperty(name="Is Selected", default=False)
    total_elements: IntProperty(name="Total Elements")

    if TYPE_CHECKING:
        name: str
        ifc_definition_id: int
        is_selected: bool
        total_elements: int


_SB11_PART_ITEMS: list[tuple[str, str, str]] = []


def _sb11_part_items(self, context) -> list[tuple[str, str, str]]:
    # Dynamic (imported on first use, not at registration) and cached, as Blender needs for enum strings.
    if not _SB11_PART_ITEMS:
        from bonsai.bim.module.cad2 import layer_standard

        _SB11_PART_ITEMS.append(("AUTO", "Auto", "Guess from the file name"))
        _SB11_PART_ITEMS.extend((code, f"{code} {name}", name) for code, name in layer_standard.PARTS.items())
    return _SB11_PART_ITEMS


class Link(PropertyGroup):
    name: StringProperty(name="Name")
    filepath: StringProperty(
        name="Filepath",
        description="Filepath to linked .ifc file, stored in posix format (could be relative to .ifc file, not to .blend)",
    )
    transformation: StringProperty(
        name="Transformation",
        description="4x4 matrix transformation as a flattened comma separated list for the linked model",
        default="",
    )
    georeferenced: EnumProperty(
        name="Georeferenced",
        description="Georeferencing status, compatibility between host and linked model",
        items=[
            ("NONE", "No Georef", "Linked model has no georeferencing", "QUESTION", 0),
            ("NOT_COMPATIBLE", "Not Compatible", "Has geo data but CRS differ from host", "ERROR", 1),
            ("FULL_COMPATIBLE", "Full Compatible", "Both CRS name and vertical datum match host", "WORLD", 2),
        ],
        default="NONE",
    )
    has_transformation: BoolProperty(
        name="Has Transformation",
        description="Whether there is a transformation from its global coordinates",
        default=False,
    )
    is_loaded: BoolProperty(name="Is Loaded", default=False)
    is_editing: BoolProperty(name="Is Editing", description="Whether the link is being transformed", default=False)
    selected: BoolProperty(
        name="Selected",
        description="Check to include this link in bulk actions (Unload, Reload, Unlink, visibility toggles)",
        default=False,
    )
    is_selectable: BoolProperty(name="Is Selectable", default=True)
    is_wireframe: BoolProperty(name="Is Wireframe", default=False)
    is_hidden: BoolProperty(name="Is Hidden", default=False)
    generate_cut_fills: BoolProperty(
        name="Generate Cut Fills",
        description="Include this link's geometry when computing Clipping Plane Fill. Off by default - "
        "excluded links are skipped entirely, including from the fill calculation itself, not just hidden",
        default=False,
    )
    nav_show_shell: BoolProperty(
        name="Walls, Roofs and Floors While Navigating",
        description="When orbiting is slow and links are simplified (Preferences: Simplify Links While "
        "Navigating), keep this link's walls, roofs and floors visible. Off: the whole link hides while the "
        "view moves, and no simplified copy is made of it",
        default=True,
    )
    include_in_drawings: BoolProperty(name="Include in Drawings", default=True, options=set())
    # diana-bonsai-fork 2026-12-09 (Martin): one print colour for a whole link, e.g. MEP in grey.
    drawing_color: IntProperty(
        name="Print Colour",
        description="DXF colour (ACI 1-255) for every line of this link in drawings, printed with that colour's "
        "office pen. 0 = the normal layer colours",
        min=0,
        max=255,
        default=0,
        options=set(),
    )
    # diana-bonsai-fork 2026-12-09 (Martin): only the outer outline of each element of this link, as few
    # lines as possible in DXF. Replaces June's OBB / Trace Silhouette / Projection Union modes.
    use_silhouette: BoolProperty(
        name="Silhouette",
        description="Draw each element of this link as its outline only (seen from the drawing), no inner lines. "
        "Cut lines stay as they are. Hidden lines are still removed. CAD2 linework and the CAD View",
        default=False,
        options=set(),
    )
    # diana-bonsai-fork 2026-12-10 (Martin): one silhouette for the whole link, like our Trace Silhouette
    # 2D representation does for one object.
    silhouette_whole_link: BoolProperty(
        name="Whole Link",
        description="Silhouette: one outline for the whole link instead of one per element. Touching elements "
        "(a pipe, its bends and insulation) merge into one shape with no lines between them. Fewest lines",
        default=False,
        options=set(),
    )
    # diana-bonsai-fork 2026-12-10 (Martin): SB11 DXF layer names start with the responsible party.
    sb11_part: EnumProperty(
        name="SB11 Part",
        description="Who is responsible for this link: the first two characters of its SB11 DXF layer names. "
        "Auto guesses it from the file name (K-20-V-0001.ifc -> K-)",
        items=_sb11_part_items,
        options=set(),
    )
    empty_handle: PointerProperty(
        name="Empty Object Handle",
        description="Storage for empty handle. Used in non-IFC scenarios or temporarily during link creation",
        type=bpy.types.Object,
    )
    ifc_definition_id: IntProperty(
        name="IFC Definition ID",
        description="STEP ID of the IfcDocumentReference when linked to a parent IFC project. Zero when no parent IFC exists",
        default=0,
    )
    query: StringProperty(
        name="Query",
        description="Selector query used to filter elements when loading the linked model",
        default="",
    )
    detect_pipe_duct_profiles: BoolProperty(
        name="Detect Pipe/Duct Profiles",
        description="Scan the link for circular/rectangular pipe and duct cross-sections so BMeasure can snap to their center — costs extra time on load for MEP-heavy files (roughly doubles it), off by default, turn on when you need it",
        default=False,
        options=set(),
    )

    if TYPE_CHECKING:
        name: str
        filepath: str
        transformation: str
        georeferenced: Literal["NONE", "NOT_COMPATIBLE", "FULL_COMPATIBLE"]
        has_transformation: bool
        is_loaded: bool
        is_editing: bool
        is_selectable: bool
        is_wireframe: bool
        is_hidden: bool
        generate_cut_fills: bool
        nav_show_shell: bool
        include_in_drawings: bool
        drawing_color: int
        use_silhouette: bool
        silhouette_whole_link: bool
        sb11_part: str
        empty_handle: Union[bpy.types.Object, None]
        ifc_definition_id: int
        query: str
        detect_pipe_duct_profiles: bool


class EditedObj(PropertyGroup):
    obj: PointerProperty(type=bpy.types.Object)

    if TYPE_CHECKING:
        obj: Union[bpy.types.Object, None]


# Measurement widget persistence — Explore Tool's Laser/Measure XYZ/Aligned
# Dimension/XYZ Point/Elevation tools keep their committed widgets in plain
# Python class attributes on their decorators (see project/decorator.py),
# which never survive a Blender restart. These PropertyGroups mirror those
# widget shapes 1:1 as real bpy.props so they save/load with the .blend;
# project/decorator.py syncs to them at each decorator's existing commit/
# delete_last/clear chokepoints, and a load_post handler rebuilds the
# decorators' in-memory lists from them on file load. All fields here are
# plain Vectors/floats/strings — never live object references — so this is
# a pure serialization mirror, not a new data model.


class MeasureLaserAxis(PropertyGroup):
    pt_a: FloatVectorProperty(size=3, subtype="XYZ")
    pt_b: FloatVectorProperty(size=3, subtype="XYZ")
    color: FloatVectorProperty(size=3, subtype="COLOR")

    if TYPE_CHECKING:
        pt_a: tuple[float, float, float]
        pt_b: tuple[float, float, float]
        color: tuple[float, float, float]


class MeasureLaserWidget(PropertyGroup):
    origin: FloatVectorProperty(size=3, subtype="XYZ")
    axes: CollectionProperty(type=MeasureLaserAxis)

    if TYPE_CHECKING:
        origin: tuple[float, float, float]
        axes: bpy.types.bpy_prop_collection_idprop[MeasureLaserAxis]


class MeasureBMeasureWidget(PropertyGroup):
    p1: FloatVectorProperty(size=3, subtype="XYZ")
    p2: FloatVectorProperty(size=3, subtype="XYZ")
    # World-space face normal at p1, used to derive the local X/Y measurement
    # axes (X along the face horizontally, Y horizontal into/out of the face,
    # Z always global) - has_* flag since it's "or None" (e.g. a grid/axis
    # snap with no face behind it), same convention as the pipe/duct fields.
    has_p1_normal: BoolProperty(default=False)
    p1_normal: FloatVectorProperty(size=3, subtype="XYZ")
    # Pipe/duct metadata mirrors tool.Raycast.get_pipe_center_radius /
    # get_duct_center_dims's optional-tuple return - a has_* flag stands in
    # for "or None" since bpy.props has no native optional/union type.
    has_p1_pipe: BoolProperty(default=False)
    p1_pipe_radius: FloatProperty()
    p1_pipe_axis: FloatVectorProperty(size=3, subtype="XYZ")
    has_p2_pipe: BoolProperty(default=False)
    p2_pipe_radius: FloatProperty()
    p2_pipe_axis: FloatVectorProperty(size=3, subtype="XYZ")
    has_p1_duct: BoolProperty(default=False)
    p1_duct_width: FloatProperty()
    p1_duct_height: FloatProperty()
    p1_duct_axis: FloatVectorProperty(size=3, subtype="XYZ")
    p1_duct_ortho: FloatVectorProperty(size=3, subtype="XYZ")
    has_p2_duct: BoolProperty(default=False)
    p2_duct_width: FloatProperty()
    p2_duct_height: FloatProperty()
    p2_duct_axis: FloatVectorProperty(size=3, subtype="XYZ")
    p2_duct_ortho: FloatVectorProperty(size=3, subtype="XYZ")
    # Pipe/duct + insulation size text (mep_sizes.py); empty = plain measured size.
    p1_mep_text: StringProperty(default="")
    p2_mep_text: StringProperty(default="")
    # Insulation outside the measured surface (m), for the free distance "df" (0 = none / hit on insulation).
    p1_mep_offset: FloatProperty(default=0.0)
    p2_mep_offset: FloatProperty(default=0.0)

    if TYPE_CHECKING:
        p1: tuple[float, float, float]
        p2: tuple[float, float, float]
        has_p1_normal: bool
        p1_normal: tuple[float, float, float]
        has_p1_pipe: bool
        p1_pipe_radius: float
        p1_pipe_axis: tuple[float, float, float]
        has_p2_pipe: bool
        p2_pipe_radius: float
        p2_pipe_axis: tuple[float, float, float]
        has_p1_duct: bool
        p1_duct_width: float
        p1_duct_height: float
        p1_duct_axis: tuple[float, float, float]
        p1_duct_ortho: tuple[float, float, float]
        has_p2_duct: bool
        p2_duct_width: float
        p2_duct_height: float
        p2_duct_axis: tuple[float, float, float]
        p2_duct_ortho: tuple[float, float, float]


class MeasureVec3(PropertyGroup):
    co: FloatVectorProperty(size=3, subtype="XYZ")

    if TYPE_CHECKING:
        co: tuple[float, float, float]


class MeasureDimWidget(PropertyGroup):
    points: CollectionProperty(type=MeasureVec3)

    if TYPE_CHECKING:
        points: bpy.types.bpy_prop_collection_idprop[MeasureVec3]


class MeasureLabeledPoint(PropertyGroup):
    co: FloatVectorProperty(size=3, subtype="XYZ")
    label: StringProperty()

    if TYPE_CHECKING:
        co: tuple[float, float, float]
        label: str


BreadcrumbType = Literal["LIBRARY", "CLASS"]


class LibraryBreadcrumb(PropertyGroup):
    breadcrumb_type: EnumProperty(items=[(i, i, "") for i in get_args(BreadcrumbType)])
    library_id: IntProperty(description="IFC Definition ID for libraries.")

    if TYPE_CHECKING:
        breadcrumb_type: BreadcrumbType
        library_id: int


class PendingOpeningRecut(PropertyGroup):
    """One element whose ``HasOpenings`` exceeded ``void_limit`` at load time
    and was imported without opening subtractions. The user can later apply
    them on demand from the Project panel banner."""

    ifc_definition_id: IntProperty(name="IFC Definition ID")

    if TYPE_CHECKING:
        ifc_definition_id: int


class PendingArrayRepair(PropertyGroup):
    """One array parent whose ``BBIM_Array.Data`` references at least one
    child GUID that does not resolve in the current IFC file. The user can
    select these parents from the Project panel banner to inspect them."""

    ifc_definition_id: IntProperty(name="IFC Definition ID")

    if TYPE_CHECKING:
        ifc_definition_id: int


class BIMProjectProperties(PropertyGroup):
    is_editing: BoolProperty(name="Is Editing", default=False)
    is_loading: BoolProperty(name="Is Loading", default=False)
    mvd: StringProperty(name="MVD")
    author_name: StringProperty(name="Author")
    author_email: StringProperty(name="Author Email")
    organisation_name: StringProperty(name="Organisation")
    organisation_email: StringProperty(name="Organisation Email")
    authorisation: StringProperty(name="Authoriser")
    library_breadcrumb: CollectionProperty(name="Library Breadcrumb", type=LibraryBreadcrumb)
    library_elements: CollectionProperty(name="Library Elements", type=LibraryElement)
    active_library_element_index: IntProperty(name="Active Library Element Index")
    filter_mode: bpy.props.EnumProperty(
        items=[
            ("NONE", "None", "No filtering is performed"),
            ("DECOMPOSITION", "Decomposition", "Filter objects by decomposition"),
            ("IFC_CLASS", "IFC Class", "Filter objects by class"),
            ("IFC_TYPE", "IFC Type", "Filter objects by type"),
            ("WHITELIST", "Whitelist", "Filter objects using a custom whitelist query"),
            ("BLACKLIST", "Blacklist", "Filter objects using a custom blacklist query"),
        ],
        name="Filter Mode",
        update=update_filter_mode,
    )
    total_elements: IntProperty(name="Total Elements", default=0)
    filter_categories: CollectionProperty(name="Filter Categories", type=FilterCategory)
    active_filter_category_index: IntProperty(name="Active Filter Category Index")
    filter_query: StringProperty(name="Filter Query")
    should_filter_spatial_elements: BoolProperty(name="Filter Spatial Elements", default=False)
    geometry_library: bpy.props.EnumProperty(
        items=[
            ("opencascade", "OpenCASCADE", "Best for stability and accuracy"),
            ("cgal", "CGAL", "Best for speed"),
            ("cgal-simple", "CGAL Simple", "CGAL without booleans"),
            ("hybrid-cgal-simple-opencascade", "Hybrid CGAL-OCC", "First CGAL then fallback to OCC"),
        ],
        name="Geometry Library",
        default="hybrid-cgal-simple-opencascade",
    )
    should_use_cpu_multiprocessing: BoolProperty(name="CPU Multiprocessing", default=True)
    should_merge_materials_by_colour: BoolProperty(name="Merge Materials by Colour", default=False)
    should_load_geometry: BoolProperty(name="Load Geometry", default=True)
    should_clean_mesh: BoolProperty(
        name="Clean Meshes",
        description=(
            "Convert all triangles to quads for meshes. "
            "By default Bonsai is importing meshes triangulated (even if they are not stored as triangulated in IFC)."
        ),
        default=False,
    )
    deflection_tolerance: FloatProperty(name="Deflection Tolerance", default=0.05)
    angular_tolerance: FloatProperty(name="Angular Tolerance", default=0.5)
    void_limit: IntProperty(
        name="Void Limit",
        default=30,
        description="Maxium number of openings that object can have. If object has more openings, it will be loaded without openings",
    )
    pending_opening_recut: CollectionProperty(name="Pending Opening Recut", type=PendingOpeningRecut)
    pending_array_repair: CollectionProperty(name="Pending Array Repair", type=PendingArrayRepair)
    style_limit: IntProperty(
        name="Style Limit",
        default=300,
        description="Maxium number of styles before styles are automatically merged",
    )
    distance_limit: FloatProperty(name="Distance Limit", default=1000, subtype="DISTANCE")
    false_origin_mode: bpy.props.EnumProperty(
        items=[
            (
                "AUTOMATIC",
                "Automatic",
                "An automatic false origin will be detected from geometry with large coordinates",
            ),
            ("MANUAL", "Manual", "You can specify the false origin coordinates"),
            ("DISABLED", "Disabled", "The model in original local coordinates will be shown as is"),
        ],
        name="False Origin Mode",
        default="AUTOMATIC",
    )
    false_origin_keep_height: BoolProperty(
        name="Keep Real Heights",
        description=(
            "Automatic false origin only shifts X/Y, so storeys keep their real heights in Blender. "
            "Heights are never large enough to cause precision problems"
        ),
        default=True,
    )
    false_origin: StringProperty(
        name="False Origin",
        description="False origin in project units that the Blender origin will correlate to",
        default="0,0,0",
    )
    project_north: StringProperty(
        name="Angle to Grid North",
        description="The angle (postive is anticlockwise) pointing to grid north relative to project north",
        default="0",
    )
    element_limit_mode: bpy.props.EnumProperty(
        items=[
            ("UNLIMITED", "Load Everything", "Load all elements"),
            ("RANGE", "Load Subset of Elements", "Only load the first N elements"),
        ],
        name="Element limit",
        default="UNLIMITED",
    )
    element_offset: IntProperty(name="Element Offset", default=0)
    element_limit: IntProperty(name="Element Offset", default=30000)
    load_indexed_maps: BoolProperty(
        name="Load Indexed Maps",
        description="Load indexed maps (UV and color maps)",
        default=False,  # Very slow and hackishly implemented
    )
    links: CollectionProperty(name="Links", type=Link)
    active_link_index: IntProperty(name="Active Link Index")
    export_schema: EnumProperty(items=get_export_schema, name="IFC Schema", update=update_export_schema)
    template_file: EnumProperty(
        items=get_template_file,
        name="Template File",
        description=(
            "Template to use for a new project. All types from the template will be appended to a new project."
        ),
    )

    # Project library UI.
    library_file: EnumProperty(items=get_library_file, name="Library File", update=update_library_file)
    selected_project_library: EnumProperty(
        items=get_project_libaries,
        name="Selected Project Library",
        description="Selected project library to edit or to assign elements to",
        update=update_selected_project_library,
    )
    show_library_tree: BoolProperty(
        name="Show Library Tree",
        description="Show project libraries hierarchy or just show the assets classes.",
        default=True,
        update=show_library_tree_update,
    )
    is_editing_project_library: BoolProperty(
        name="Is Editing Project Library",
        description="Toggle editing for currently selected project library",
        update=is_editing_project_library_update,
    )
    editing_project_library_id: IntProperty(
        description="Needed to keep track of currently edited library when user changes currently selected library in dropdown."
    )
    project_library_attributes: CollectionProperty(name="Project Library Attributes", type=Attribute)
    parent_library: EnumProperty(
        name="Parent Library",
        description="Parent library that library is assigned to (either IfcProject or IfcProjectLibrary).",
        items=get_parent_libaries,
    )

    use_relative_project_path: BoolProperty(name="Use Relative Project Path", default=False)
    should_save_metadata_for_this_file: BoolProperty(
        name="Save Session Data for This File",
        description="Enable saving session data (window layout, settings) to a metadata blend file for this specific IFC file",
        default=False,
    )
    queried_obj: bpy.props.PointerProperty(type=bpy.types.Object)
    queried_obj_root: bpy.props.PointerProperty(type=bpy.types.Object)
    queried_guid: bpy.props.StringProperty()
    # Undo bridge for linked-element visibility - plain tracked string, see link_visibility.py.
    link_visibility_token: bpy.props.StringProperty()
    # fork: Work Area (work_area.py): how far around the selected objects linked models stay shown.
    work_area_margin: bpy.props.FloatProperty(
        name="Margin",
        description="How far around the selected objects linked models stay shown when you set a Work Area",
        default=5.0,
        min=0.0,
        subtype="DISTANCE",
        unit="LENGTH",
        options=set(),
    )
    clipping_planes: bpy.props.CollectionProperty(type=ObjProperty)
    clipping_planes_active_index: bpy.props.IntProperty(min=0, default=0, max=5)
    clipping_plane_fill: bpy.props.BoolProperty(
        name="Clipping Plane Fill",
        description=(
            "Generate solid fills where clipping planes cut through walls, slabs, roofs, "
            "columns, beams and other structural elements. Follows the clipping planes as they move"
        ),
        default=False,
    )
    edited_objs: bpy.props.CollectionProperty(type=EditedObj)
    # Persisted mirrors of the Explore Tool measurement decorators' widget
    # lists - see the comment above MeasureLaserAxis for why these exist.
    laser_widgets: CollectionProperty(type=MeasureLaserWidget)
    bmeasure_widgets: CollectionProperty(type=MeasureBMeasureWidget)
    dim_widgets: CollectionProperty(type=MeasureDimWidget)
    xyz_points: CollectionProperty(type=MeasureLabeledPoint)
    z_points: CollectionProperty(type=MeasureLabeledPoint)

    @property
    def active_link(self) -> Union[Link, None]:
        return tool.Blender.get_active_uilist_element(self.links, self.active_link_index)

    @property
    def active_clipping_plane(self) -> ObjProperty | None:
        return tool.Blender.get_active_uilist_element(self.clipping_planes, self.clipping_planes_active_index)

    @property
    def clipping_planes_objs(self) -> list[bpy.types.Object]:
        return list({cp.obj for cp in self.clipping_planes if cp.obj})

    def add_library_project_library(
        self, name: str, asset_count: int, ifc_definition_id: int, has_sublibraries: bool
    ) -> LibraryElement:
        new = self.library_elements.add()
        new["name"] = name
        new.asset_count = asset_count
        new.element_type = "LIBRARY"
        new.ifc_definition_id = ifc_definition_id
        new.has_sublibraries = has_sublibraries
        return new

    def add_library_asset_class(self, name: str, asset_count: int) -> LibraryElement:
        new = self.library_elements.add()
        new["name"] = name
        new.asset_count = asset_count
        new.element_type = "CLASS"
        return new

    def get_library_element_index(self, lib_element: LibraryElement) -> int:
        return next(i for i in range(len(self.library_elements)) if self.library_elements[i] == lib_element)

    def load_header_data(self, header_data: tool.Project.HeaderData) -> None:
        self.mvd = header_data.mvd
        self.author_name = header_data.author_name
        self.author_email = header_data.author_email
        self.organisation_name = header_data.organisation_name
        self.organisation_email = header_data.organisation_email
        self.authorisation = header_data.authorisation

    if TYPE_CHECKING:
        is_editing: bool
        is_loading: bool
        mvd: str
        author_name: str
        author_email: str
        organisation_name: str
        organisation_email: str
        authorisation: str
        library_breadcrumb: bpy.types.bpy_prop_collection_idprop[LibraryBreadcrumb]
        library_elements: bpy.types.bpy_prop_collection_idprop[LibraryElement]
        active_library_element_index: int
        filter_mode: Literal["NONE", "DECOMPOSITION", "IFC_CLASS", "IFC_TYPE", "WHITELIST", "BLACKLIST"]
        total_elements: int
        filter_categories: bpy.types.bpy_prop_collection_idprop[FilterCategory]
        active_filter_category_index: int
        filter_query: str
        should_filter_spatial_elements: bool
        geometry_library: Literal["opencascade", "cgal", "cgal-simple", "hybrid-cgal-simple-opencascade"]
        should_use_cpu_multiprocessing: bool
        should_merge_materials_by_colour: bool
        should_load_geometry: bool
        should_clean_mesh: bool
        deflection_tolerance: float
        angular_tolerance: float
        void_limit: int
        pending_opening_recut: bpy.types.bpy_prop_collection_idprop[PendingOpeningRecut]
        pending_array_repair: bpy.types.bpy_prop_collection_idprop[PendingArrayRepair]
        style_limit: int
        distance_limit: float
        false_origin_mode: Literal["AUTOMATIC", "MANUAL", "DISABLED"]
        false_origin_keep_height: bool
        false_origin: str
        project_north: str
        element_limit_mode: Literal["UNLIMITED", "RANGE"]
        element_offset: int
        element_limit: int
        load_indexed_maps: bool
        links: bpy.types.bpy_prop_collection_idprop[Link]
        active_link_index: int
        export_schema: str
        template_file: str

        library_file: str
        selected_project_library: Union[Literal["-"], str]
        show_library_tree: bool
        is_editing_project_library: bool
        editing_project_library_id: int
        project_library_attributes: bpy.types.bpy_prop_collection_idprop[Attribute]
        parent_library: str

        use_relative_project_path: bool
        should_save_metadata_for_this_file: bool
        queried_obj: Union[bpy.types.Object, None]
        queried_obj_root: Union[bpy.types.Object, None]
        queried_guid: str
        link_visibility_token: str
        work_area_margin: float
        clipping_planes: bpy.types.bpy_prop_collection_idprop[ObjProperty]
        clipping_planes_active_index: int
        clipping_plane_fill: bool
        edited_objs: bpy.types.bpy_prop_collection_idprop[EditedObj]
        laser_widgets: bpy.types.bpy_prop_collection_idprop[MeasureLaserWidget]
        bmeasure_widgets: bpy.types.bpy_prop_collection_idprop[MeasureBMeasureWidget]
        dim_widgets: bpy.types.bpy_prop_collection_idprop[MeasureDimWidget]
        xyz_points: bpy.types.bpy_prop_collection_idprop[MeasureLabeledPoint]
        z_points: bpy.types.bpy_prop_collection_idprop[MeasureLabeledPoint]

    def get_active_library_breadcrumb(self) -> Union[LibraryBreadcrumb, None]:
        if self.library_breadcrumb:
            return self.library_breadcrumb[-1]
        return None

    def get_loaded_links(self) -> Generator[Link]:
        for link in self.links:
            if not link.is_loaded:
                continue
            yield link

    def get_loaded_links_for_drawings(self) -> Generator[Link]:
        props = tool.Drawing.get_document_props()
        if not props.should_draw_linked_projects:
            return
        for link in self.get_loaded_links():
            if not link.include_in_drawings:
                continue
            yield link


class MeasureToolSettings(PropertyGroup):
    measurement_type_items = [
        ("SINGLE", "SINGLE", "Single", "FIXED_SIZE", 1),
        ("POLYLINE", "POLYLINE", "Polyline", "DRIVER_ROTATIONAL_DIFFERENCE", 2),
        ("POLY_AREA", "POLY_AREA", "Poyline Area", "OUTLINER_DATA_LIGHTPROBE", 3),
        ("FACE_AREA", "FACE_AREA", "Face Area", "FACESEL", 4),
    ]

    measurement_type: bpy.props.EnumProperty(items=measurement_type_items, default="POLYLINE")

    # Text colors for the Laser/B Measure/Aligned Dimension/Z measurement
    # labels — adjustable in case a default is hard to read against a
    # particular background. Deliberately only affects text (see each
    # decorator's gather_labels); the drawn lines/points/markers keep their
    # fixed default colors. Defaults match what was previously hardcoded, except red text: warmer
    # (1.0, 0.25, 0.18) since 2026-12-01 because the old (0.9, 0.25, 0.25) read poorly.
    text_color_red: bpy.props.FloatVectorProperty(
        name="Red Text Color", subtype="COLOR", size=3, min=0.0, max=1.0, default=(1.0, 0.25, 0.18)
    )
    text_color_green: bpy.props.FloatVectorProperty(
        name="Green Text Color", subtype="COLOR", size=3, min=0.0, max=1.0, default=(0.25, 0.85, 0.25)
    )
    text_color_blue: bpy.props.FloatVectorProperty(
        name="Blue Text Color", subtype="COLOR", size=3, min=0.0, max=1.0, default=(0.73, 0.88, 1.0)
    )
    text_color_gold: bpy.props.FloatVectorProperty(
        name="Gold Text Color", subtype="COLOR", size=3, min=0.0, max=1.0, default=(1.0, 0.84, 0.0)
    )
    text_color_white: bpy.props.FloatVectorProperty(
        name="White Text Color", subtype="COLOR", size=3, min=0.0, max=1.0, default=(1.0, 1.0, 1.0)
    )

    if TYPE_CHECKING:
        measurement_type: Literal["SINGLE", "POLYLINE", "AREA"]
        text_color_red: tuple[float, float, float]
        text_color_green: tuple[float, float, float]
        text_color_blue: tuple[float, float, float]
        text_color_gold: tuple[float, float, float]
        text_color_white: tuple[float, float, float]
