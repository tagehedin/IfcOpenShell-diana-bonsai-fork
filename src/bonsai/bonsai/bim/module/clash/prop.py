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

from typing import TYPE_CHECKING, Literal, Union

import bpy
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
from ifcopenshell.geom.main import CLASH_TYPE_ITEMS, ClashType
from mathutils import Vector

import bonsai.tool as tool
from bonsai.bim.prop import BIMFilterGroup, StrProperty

GROUP_NAMES = ("a", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k", "l")
_GROUP_DEFAULT_COLORS: dict[str, tuple] = {
    "a": (0.2, 0.9, 0.2),
    "b": (0.0, 0.4, 1.0),
    "c": (1.0, 0.85, 0.0),
    "d": (1.0, 0.5, 0.0),
    "e": (0.0, 0.8, 0.8),
    "f": (0.8, 0.0, 0.8),
    "g": (0.6, 1.0, 0.4),
    "h": (1.0, 0.4, 0.6),
    "i": (0.55, 0.35, 1.0),
    "j": (1.0, 0.25, 0.25),
    "k": (0.35, 0.65, 0.35),
    "l": (0.7, 0.55, 0.3),
}


def group_color_update(self: "BIMGroupColor", context: bpy.types.Context) -> None:
    from bonsai.bim.module.clash.decorator import ClashDecorator

    ClashDecorator.group_colors[self.name] = tuple(self.color)
    tool.Blender.update_all_viewports(context)


def group_show_update(self: "BIMGroupColor", context: bpy.types.Context) -> None:
    from bonsai.bim.module.clash.decorator import ClashDecorator

    ClashDecorator.show_groups[self.name] = self.show_highlight
    tool.Blender.update_all_viewports(context)


def group_show_own_objects_update(self: "BIMGroupColor", context: bpy.types.Context) -> None:
    from bonsai.bim.module.clash.decorator import ClashDecorator

    ClashDecorator.show_own_objects[self.name] = self.show_own_objects
    tool.Blender.update_all_viewports(context)


def volume_visibility_update(self: "BIMClashProperties", context: bpy.types.Context) -> None:
    from bonsai.bim.module.clash.decorator import ClashDecorator

    ClashDecorator.show_volume = self.show_volume_highlight
    tool.Blender.update_all_viewports(context)


def show_all_intersections_update(self: "BIMClashProperties", context: bpy.types.Context) -> None:
    from bonsai.bim.module.clash.decorator import ClashDecorator

    ClashDecorator.show_all_intersections = self.show_all_intersections
    tool.Blender.update_all_viewports(context)


def soft_volume_visibility_update(self: "BIMClashProperties", context: bpy.types.Context) -> None:
    from bonsai.bim.module.clash.decorator import ClashDecorator

    ClashDecorator.show_soft_volume = self.show_soft_volume_highlight
    tool.Blender.update_all_viewports(context)


def show_all_soft_intersections_update(self: "BIMClashProperties", context: bpy.types.Context) -> None:
    from bonsai.bim.module.clash.decorator import ClashDecorator

    ClashDecorator.show_all_soft_intersections = self.show_all_soft_intersections
    tool.Blender.update_all_viewports(context)


def ensure_group_colors(props: "BIMClashProperties") -> None:
    existing = {item.name for item in props.group_highlight_colors}
    for name in GROUP_NAMES:
        if name not in existing:
            item = props.group_highlight_colors.add()
            item.name = name
            item.color = _GROUP_DEFAULT_COLORS[name]


class BIMSavedViewPlane(PropertyGroup):
    matrix: FloatVectorProperty(name="Matrix", size=16)

    if TYPE_CHECKING:
        matrix: tuple[float, ...]


class BIMSavedView(PropertyGroup):
    name: StringProperty(name="Name", default="View")
    description: StringProperty(name="Description")
    status: EnumProperty(
        name="Status",
        items=[
            ("new", "New", ""),
            ("in_progress", "In Progress", ""),
            ("resolved", "Resolved", ""),
            ("approved", "Approved", ""),
            ("wont_fix", "Won't Fix", ""),
        ],
    )
    image_path: StringProperty(name="Image", subtype="FILE_PATH")
    view_location: FloatVectorProperty(name="Location", size=3)
    view_rotation: FloatVectorProperty(name="Rotation", size=4)
    view_distance: FloatProperty(name="Distance")
    view_perspective: StringProperty(name="Perspective")
    planes: CollectionProperty(name="Clip Planes", type=BIMSavedViewPlane)
    clipping_plane_fill: BoolProperty(name="Clipping Plane Fill", default=False)

    if TYPE_CHECKING:
        name: str
        description: str
        status: str
        image_path: str
        view_location: tuple[float, float, float]
        view_rotation: tuple[float, float, float, float]
        view_distance: float
        view_perspective: str
        planes: bpy.types.bpy_prop_collection_idprop[BIMSavedViewPlane]
        clipping_plane_fill: bool


class BIMGroupColor(PropertyGroup):
    color: FloatVectorProperty(
        name="Color",
        subtype="COLOR",
        size=3,
        min=0.0,
        max=1.0,
        default=(1.0, 1.0, 1.0),
        update=group_color_update,
    )
    show_highlight: BoolProperty(
        name="Show",
        description="Show this group's clash pairs. Turning this off hides both sides of every "
        "pair this group is part of, and (unless Show All Hard/Soft Clashes is on) their clash volumes",
        default=True,
        update=group_show_update,
    )
    show_own_objects: BoolProperty(
        name="Show Own Objects",
        description="Show this group's own highlighted objects, independently of the pair's "
        "overall visibility. Turning this off hides only this group's side of each clash pair "
        "it's part of - the other group's objects and any intersection volume stay visible",
        default=True,
        update=group_show_own_objects_update,
    )

    if TYPE_CHECKING:
        color: tuple[float, float, float]
        show_highlight: bool
        show_own_objects: bool


class ClashSource(PropertyGroup):
    name: StringProperty(
        name="File",
        description="Absolute filepath to existing .ifc file to use as a clash source.",
    )
    filter_groups: CollectionProperty(type=BIMFilterGroup, name="Filter Groups")
    mode: EnumProperty(
        items=[
            ("a", "All Elements", "All elements will be used for clashing"),
            ("i", "Include", "Only the selected elements are included for clashing"),
            ("e", "Exclude", "All elements except the selected elements are included for clashing"),
        ],
        name="Mode",
    )

    if TYPE_CHECKING:
        name: str
        filter_groups: bpy.types.bpy_prop_collection_idprop[BIMFilterGroup]
        mode: Literal["a", "i", "e"]


class ClashGroupRule(PropertyGroup):
    """What a clash group contributes beyond its files: a filter (IFC classes and/or a query on
    properties) and its own clearance - e.g. "only IfcCovering, 50 mm clearance" checked against every
    other group."""

    # fork: the filter matches elements of the listed classes (any class if none) that also match
    # the query (any element if it is empty); "Only" keeps those, "All Except" leaves them out.
    filter_mode: EnumProperty(
        name="Filter",
        items=[
            ("ALL", "All Elements", "Every element of the group's files takes part"),
            ("INCLUDE", "Only", "Only elements of the listed IFC classes that also match the Where query take part"),
            (
                "EXCLUDE",
                "All Except",
                "Every element takes part except those of the listed IFC classes that also match the Where query",
            ),
        ],
        default="ALL",
    )
    classes: CollectionProperty(name="IFC Classes", type=StrProperty)
    query: StringProperty(
        name="Where",
        description="Which elements, by property or name, written like the Search panel's queries, e.g. "
        "Pset_WallCommon.LoadBearing=TRUE or BIP.SystemName=/LB.*/ (comma = and, + = or). "
        "Use the button beside it to pick a property and value found in the group's files",
    )
    use_clearance: BoolProperty(
        name="Clearance",
        description="Also report elements of this group closer than the clearance distance to another group's "
        "elements (touching or overlapping ones are always reported). The larger clearance wins in a pair",
        default=False,
    )
    clearance: FloatProperty(name="Clearance", default=0.05, min=0.0, soft_max=1.0, subtype="DISTANCE")

    if TYPE_CHECKING:
        filter_mode: Literal["ALL", "INCLUDE", "EXCLUDE"]
        classes: bpy.types.bpy_prop_collection_idprop[StrProperty]
        query: str
        use_clearance: bool
        clearance: float

    def has_filter(self) -> bool:
        return self.filter_mode != "ALL" and (len(self.classes) > 0 or bool(self.query.strip()))

    def is_active(self) -> bool:
        return self.has_filter() or self.use_clearance

    def summary(self) -> str:
        parts = []
        if self.has_filter():
            names = ", ".join(c.name for c in self.classes)
            if self.query.strip():
                names += (" where " if names else "") + self.query.strip()
            parts.append(("only " if self.filter_mode == "INCLUDE" else "except ") + names)
        if self.use_clearance:
            parts.append(f"clearance {self.clearance * 1000:g} mm")
        return " · ".join(parts)


class ClashIntersectionVert(PropertyGroup):
    co: FloatVectorProperty(size=3, subtype="XYZ")

    if TYPE_CHECKING:
        co: tuple[float, float, float]


class ClashIntersectionTri(PropertyGroup):
    v0: IntProperty()
    v1: IntProperty()
    v2: IntProperty()

    if TYPE_CHECKING:
        v0: int
        v1: int
        v2: int


class Clash(PropertyGroup):
    a_global_id: StringProperty(name="A")
    b_global_id: StringProperty(name="B")
    a_name: StringProperty(name="A Name")
    b_name: StringProperty(name="B Name")
    clash_type: EnumProperty(
        name="Clash Type",
        # fork: + "duplicate" (the same element modelled twice, see rules.py)
        items=tuple((i, i, "") for i in CLASH_TYPE_ITEMS) + (("duplicate", "duplicate", ""),),
    )
    clash_pair: StringProperty(name="Pair", default="ab")
    status: BoolProperty(
        name="Status",
        description="Clash status, not stored anywhere - currently just displayed in UI for convenience.",
        default=False,
    )
    selected: BoolProperty(
        name="Selected",
        description="Include this clash when visualizing multiple selected clashes at once.",
        default=False,
    )
    # The 3D clash contact point, its counterpart, and their distance - copied from
    # the executed-clash JSON at import time (see tool.Clash.import_active_clashes)
    # so SelectClash can visualize a clash from purely .blend-persisted data, with
    # no dependency on ClashStore (an in-memory-only cache that's empty until
    # "Execute Blender Clash" or "Load Executed Clash" runs) or the JSON file on disk.
    p1: FloatVectorProperty(size=3, subtype="XYZ")
    p2: FloatVectorProperty(size=3, subtype="XYZ")
    distance: FloatProperty()
    # Clearance clashes: the clearance the run used and whether A's zone (else B's) was checked -
    # for the blue soft clash volume. 0 for hard clashes and results saved before this was stored.
    clearance: FloatProperty()
    clearance_grow_a: BoolProperty()
    # Cache for SelectClash.compute_intersection_geometry()'s result - that boolean
    # solve (bmesh cleanup, hole-filling, EXACT solver) is the expensive part of
    # "Activate Clash", not geometry resolution. Persisting it here means it
    # survives a Blender restart AND is skipped on repeat activations within the
    # same session. Goes stale if the source geometry is edited without rerunning
    # clash detection - same staleness contract the clash list itself already has,
    # not a new risk. Only cleared by rebuilding this collection (fresh detection
    # or Load Executed Clash), never proactively invalidated.
    has_cached_intersection: BoolProperty(default=False)
    # Packed volume: zlib(uint32 vertex/triangle counts + float32 positions + int32 triangles), see
    # tool.Clash.write_cached_intersection. One value per clash: the per-vertex/per-triangle
    # collections below made files huge (~5 KB a clash) and Blender's data-path search walks
    # every item - with tens of thousands of clashes a click on a list stored after them hung
    # Blender for minutes. The collections are only read for files saved before this.
    cached_intersection: StringProperty(subtype="BYTE_STRING")
    cached_intersection_verts: CollectionProperty(type=ClashIntersectionVert)
    cached_intersection_tris: CollectionProperty(type=ClashIntersectionTri)

    if TYPE_CHECKING:
        a_global_id: str
        b_global_id: str
        a_name: str
        b_name: str
        clash_type: ClashType
        clash_pair: str  # two-letter pair e.g. "ab", "ac", "dh"
        status: bool
        selected: bool
        p1: tuple[float, float, float]
        p2: tuple[float, float, float]
        distance: float
        clearance: float
        clearance_grow_a: bool
        has_cached_intersection: bool
        cached_intersection: bytes
        cached_intersection_verts: bpy.types.bpy_prop_collection_idprop[ClashIntersectionVert]
        cached_intersection_tris: bpy.types.bpy_prop_collection_idprop[ClashIntersectionTri]


def clashes_loaded_update(self: "ClashSet", context: bpy.types.Context) -> None:
    if self.clashes_loaded:
        return
    tool.Clash.clear_active_clash_set_results()


_DEFAULT_LINK_COLORS = [
    (0.9, 0.35, 0.35, 1.0),
    (0.35, 0.75, 0.35, 1.0),
    (0.35, 0.55, 1.0, 1.0),
    (1.0, 0.75, 0.15, 1.0),
    (0.15, 0.8, 0.8, 1.0),
    (0.8, 0.35, 0.8, 1.0),
    (1.0, 0.5, 0.1, 1.0),
    (0.55, 0.15, 0.85, 1.0),
]


def _apply_link_colors(context: bpy.types.Context, props: "BIMClashProperties") -> None:
    proj_props = tool.Project.get_project_props()
    # Iterate every screen (workspace), not just context.screen - shading mode is a
    # per-viewport-area setting, and the "current" screen at the moment this update
    # callback fires doesn't necessarily match whichever workspace/viewport the user
    # is actually looking at, so only touching context.screen silently misses every
    # other open workspace's 3D viewport.
    if props.use_link_color_override:
        color_map = {o.name: o for o in props.link_color_overrides}
        for link in proj_props.links:
            item = color_map.get(link.name)
            handle = tool.Project.get_link_empty_handle(link)
            if not handle:
                continue
            if item and item.enabled:
                c = item.color
                handle.color = (c[0], c[1], c[2], 1.0)
            else:
                handle.color = (1.0, 1.0, 1.0, 1.0)
        for screen in bpy.data.screens:
            for area in screen.areas:
                if area.type == "VIEW_3D":
                    for space in area.spaces:
                        if space.type == "VIEW_3D":
                            # Only write shading.type if it's actually changing - a
                            # redundant write still fires Bonsai's own
                            # viewport_shading_changed_callback (bim/handler.py,
                            # subscribed via msgbus on any write, not just real
                            # changes), which unconditionally forces color_type
                            # back to MATERIAL on SOLID shading, undoing the next
                            # line below on the following redraw.
                            if space.shading.type != "SOLID":
                                space.shading.type = "SOLID"
                            space.shading.color_type = "OBJECT"
    else:
        for link in proj_props.links:
            handle = tool.Project.get_link_empty_handle(link)
            if handle:
                handle.color = (1.0, 1.0, 1.0, 1.0)
        for screen in bpy.data.screens:
            for area in screen.areas:
                if area.type == "VIEW_3D":
                    for space in area.spaces:
                        if space.type == "VIEW_3D":
                            space.shading.color_type = "MATERIAL"
    tool.Blender.update_all_viewports(context)


def _sync_link_color_overrides(props: "BIMClashProperties") -> None:
    proj_props = tool.Project.get_project_props()
    existing = {o.name for o in props.link_color_overrides}
    current = {link.name for link in proj_props.links}
    to_remove = [i for i, o in enumerate(props.link_color_overrides) if o.name not in current]
    for i in reversed(to_remove):
        props.link_color_overrides.remove(i)
    for link in proj_props.links:
        if link.name not in existing:
            item = props.link_color_overrides.add()
            item.name = link.name
            idx = len(props.link_color_overrides) - 1
            item.color = _DEFAULT_LINK_COLORS[idx % len(_DEFAULT_LINK_COLORS)]


def link_color_override_update(self: "BIMClashProperties", context: bpy.types.Context) -> None:
    _sync_link_color_overrides(self)
    _apply_link_colors(context, self)


def link_color_item_update(self: "BIMLinkColorOverride", context: bpy.types.Context) -> None:
    props = tool.Clash.get_clash_props()
    if not props.use_link_color_override:
        return
    proj_props = tool.Project.get_project_props()
    for link in proj_props.links:
        if link.name == self.name:
            handle = tool.Project.get_link_empty_handle(link)
            if handle:
                if self.enabled:
                    handle.color = (self.color[0], self.color[1], self.color[2], 1.0)
                else:
                    handle.color = (1.0, 1.0, 1.0, 1.0)
                tool.Blender.update_all_viewports(context)
            break


class BIMLinkColorOverride(PropertyGroup):
    enabled: BoolProperty(name="Override", default=True, update=link_color_item_update)
    color: FloatVectorProperty(
        name="Color",
        subtype="COLOR",
        size=4,
        min=0.0,
        max=1.0,
        default=(1.0, 1.0, 1.0, 1.0),
        update=link_color_item_update,
    )

    if TYPE_CHECKING:
        enabled: bool
        color: tuple[float, float, float, float]


class SmartClashGroup(PropertyGroup):
    number: StringProperty(name="Number")
    global_ids: CollectionProperty(name="GlobalIDs", type=StrProperty)

    if TYPE_CHECKING:
        number: str
        global_ids: bpy.types.bpy_prop_collection_idprop[StrProperty]


PAIR_MODE_ITEMS = [
    ("DEFAULT", "Default", "The clash set mode and the groups' clearances decide"),
    ("HARD", "Hard Only", "Only overlapping elements - no clearance check for this pair"),
    ("CLEARANCE", "Clearance", "Also report elements closer than this pair's own clearance"),
]


class ClashPairRule(PropertyGroup):
    """How one pair of groups is checked (``name`` is the pair, e.g. "ad") - overrides the clash set
    mode and the groups' clearances for that pair only."""

    mode: EnumProperty(name="Check", items=PAIR_MODE_ITEMS, default="DEFAULT")
    clearance: FloatProperty(name="Clearance", default=0.05, min=0.0, soft_max=1.0, subtype="DISTANCE")

    if TYPE_CHECKING:
        mode: Literal["DEFAULT", "HARD", "CLEARANCE"]
        clearance: float


class ClashIgnoreRule(PropertyGroup):
    """fork: clashes between an element matching side 1 and one matching side 2 (either way round)
    are not reported - counted per rule in the run. ``name`` says why, e.g. "Small pipes through walls"."""

    enabled: BoolProperty(name="Use", description="Use this ignore rule in the next run", default=True)
    query_a: StringProperty(
        name="Side 1",
        description="Elements on one side, written like the Search panel's queries, e.g. IfcCovering, "
        "PredefinedType=INSULATION. Empty: any element",
    )
    query_b: StringProperty(
        name="Side 2",
        description="Elements on the other side, e.g. IfcWall. Empty: any element",
    )

    if TYPE_CHECKING:
        enabled: bool
        query_a: str
        query_b: str


class ClashSet(PropertyGroup):
    mode: EnumProperty(
        items=[
            # fork: descriptions say what Blender Clash does in each mode.
            (
                "intersection",
                "Intersection",
                "Elements that reach into or through another deeper than the tolerance. "
                "Each clash shows how deep (protrusion: partly inside, pierce: passes through)",
                "PIVOT_MEDIAN",
                1,
            ),
            (
                "collision",
                "Collision",
                "Elements that overlap at all. Elements that only touch count too with Allow Touching",
                "PIVOT_INDIVIDUAL",
                2,
            ),
            (
                "clearance",
                "Clearance",
                "Elements closer to each other than the clearance distance, and elements that overlap",
                "PIVOT_ACTIVE",
                3,
            ),
        ],
        name="Mode",
    )
    tolerance: FloatProperty(
        name="Tolerance",
        description="Overlaps no deeper than this are not clashes, e.g. a pipe resting 1 mm into a slab",
        default=0.002,
        min=0.0,
        subtype="DISTANCE",
    )
    clearance: FloatProperty(name="Clearance", default=0.01, subtype="DISTANCE")
    allow_touching: BoolProperty(
        name="Allow Touching",
        description="Also report elements that only touch (face against face) without overlapping",
        default=False,
    )
    check_all: BoolProperty(
        name="Check All",
        description="Measure how deep each clash really is (a little slower). Off: a clash's depth is the first "
        "overlap found past the tolerance, so it can be less than the deepest",
        default=False,
    )
    a: CollectionProperty(name="Group A", type=ClashSource)
    b: CollectionProperty(name="Group B", type=ClashSource)
    c: CollectionProperty(name="Group C", type=ClashSource)
    d: CollectionProperty(name="Group D", type=ClashSource)
    e: CollectionProperty(name="Group E", type=ClashSource)
    f: CollectionProperty(name="Group F", type=ClashSource)
    g: CollectionProperty(name="Group G", type=ClashSource)
    h: CollectionProperty(name="Group H", type=ClashSource)
    i: CollectionProperty(name="Group I", type=ClashSource)
    j: CollectionProperty(name="Group J", type=ClashSource)
    k: CollectionProperty(name="Group K", type=ClashSource)
    l: CollectionProperty(name="Group L", type=ClashSource)
    rule_a: PointerProperty(type=ClashGroupRule)
    rule_b: PointerProperty(type=ClashGroupRule)
    rule_c: PointerProperty(type=ClashGroupRule)
    rule_d: PointerProperty(type=ClashGroupRule)
    rule_e: PointerProperty(type=ClashGroupRule)
    rule_f: PointerProperty(type=ClashGroupRule)
    rule_g: PointerProperty(type=ClashGroupRule)
    rule_h: PointerProperty(type=ClashGroupRule)
    rule_i: PointerProperty(type=ClashGroupRule)
    rule_j: PointerProperty(type=ClashGroupRule)
    rule_k: PointerProperty(type=ClashGroupRule)
    rule_l: PointerProperty(type=ClashGroupRule)
    # fork: clash rules (rules.py)
    ignore_rules: CollectionProperty(name="Ignore Rules", type=ClashIgnoreRule)
    find_duplicates: BoolProperty(
        name="Find Duplicates",
        description="Report elements that are the same thing modelled twice (e.g. a slab in both the architect's "
        "and the structural model) as duplicates, listed apart from the other clashes",
        default=True,
    )
    duplicate_overlap: FloatProperty(
        name="Overlap",
        description="How much two elements of the same kind must overlap to be the same element modelled twice "
        "(shared volume of their combined volume)",
        default=90.0,
        min=50.0,
        max=100.0,
        subtype="PERCENTAGE",
    )
    clashes: CollectionProperty(name="Clashes", type=Clash)
    clashes_loaded: BoolProperty(
        name="Clash Results Are Loaded",
        description="Click to unload clash results for the clash set.",
        update=clashes_loaded_update,
    )
    # The loaded results include the links' placement (BlenderClash since 2026-12): see
    # tool.Clash.import_active_clashes. False for older results and for files saved before.
    results_link_placement: BoolProperty(default=False)

    if TYPE_CHECKING:
        mode: Literal["intersection", "collision", "clearance"]
        tolerance: float
        clearance: float
        allow_touching: bool
        check_all: bool
        a: bpy.types.bpy_prop_collection_idprop[ClashSource]
        b: bpy.types.bpy_prop_collection_idprop[ClashSource]
        c: bpy.types.bpy_prop_collection_idprop[ClashSource]
        d: bpy.types.bpy_prop_collection_idprop[ClashSource]
        e: bpy.types.bpy_prop_collection_idprop[ClashSource]
        f: bpy.types.bpy_prop_collection_idprop[ClashSource]
        g: bpy.types.bpy_prop_collection_idprop[ClashSource]
        h: bpy.types.bpy_prop_collection_idprop[ClashSource]
        i: bpy.types.bpy_prop_collection_idprop[ClashSource]
        j: bpy.types.bpy_prop_collection_idprop[ClashSource]
        k: bpy.types.bpy_prop_collection_idprop[ClashSource]
        l: bpy.types.bpy_prop_collection_idprop[ClashSource]
        clashes: bpy.types.bpy_prop_collection_idprop[Clash]
        clashes_loaded: bool
        results_link_placement: bool
        smart_clash_groups: bpy.types.bpy_prop_collection_idprop[SmartClashGroup]
        active_smart_group_index: int
        skipped_pairs: str
        pair_rules: bpy.types.bpy_prop_collection_idprop[ClashPairRule]
        ignore_rules: bpy.types.bpy_prop_collection_idprop[ClashIgnoreRule]
        find_duplicates: bool
        duplicate_overlap: float

    smart_clash_groups: CollectionProperty(name="Smart Clash Groups", type=SmartClashGroup)
    active_smart_group_index: IntProperty(name="Active Smart Group Index")
    # Group pairs the user unticked above "Execute Blender Clash", e.g. "ab,cd" - stored as the
    # skipped ones so every pair (also one appearing when a group gets files) is checked by default.
    skipped_pairs: StringProperty(name="Skipped Group Pairs", default="")
    pair_rules: CollectionProperty(name="Group Pair Rules", type=ClashPairRule)

    @property
    def active_smart_group(self) -> Union["SmartClashGroup", None]:
        return tool.Blender.get_active_uilist_element(self.smart_clash_groups, self.active_smart_group_index)

    def get_clash_sources_group(
        self, group: tool.Clash.ClashSourceGroup
    ) -> "bpy.types.bpy_prop_collection_idprop[ClashSource]":
        return getattr(self, group)

    def get_clash_sources(
        self,
    ) -> "dict[tool.Clash.ClashSourceGroup, bpy.types.bpy_prop_collection_idprop[ClashSource]]":
        return {g: self.get_clash_sources_group(g) for g in tool.Clash.CLASH_SOURCE_GROUP_LITERALS}

    def get_group_rule(self, group: tool.Clash.ClashSourceGroup) -> ClashGroupRule:
        return getattr(self, f"rule_{group}")

    def get_group_pairs(self) -> list[str]:
        """Every pair of groups that have files, e.g. ["ab", "ac", "bc"] - what the clash run checks."""
        groups = [g for g, sources in self.get_clash_sources().items() if len(sources)]
        return [g1 + g2 for i, g1 in enumerate(groups) for g2 in groups[i + 1 :]]

    def get_skipped_pairs(self) -> set[str]:
        return {p for p in self.skipped_pairs.split(",") if p}

    def get_pair_rule(self, pair: str) -> Union[ClashPairRule, None]:
        return self.pair_rules.get(pair)

    def get_default_pair_clearance(self, pair: str) -> float:
        """The clearance a pair gets without its own rule: the larger of its groups' and the set's."""
        clearances = [rule.clearance for g in pair if (rule := self.get_group_rule(g)).use_clearance]
        if self.mode == "clearance":
            clearances.append(self.clearance)
        return max(clearances, default=0.0)


class BIMClashProperties(PropertyGroup):
    # Stored-layout version of the clash data holder - see clash/storage.py (LAYOUT).
    storage_version: IntProperty(default=0)
    blender_clash_set_a: CollectionProperty(name="Blender Clash Set A", type=StrProperty)
    blender_clash_set_b: CollectionProperty(name="Blender Clash Set B", type=StrProperty)
    clash_sets: CollectionProperty(name="Clash Sets", type=ClashSet)
    should_create_clash_snapshots: BoolProperty(
        name="Create Snapshots", description="Create bcf snapshots", default=False
    )
    clash_results_path: StringProperty(name="Clash Results Path")
    smart_grouped_clashes_path: StringProperty(name="Smart Grouped Clashes Path")
    active_clash_set_index: IntProperty(name="Active Clash Set Index")
    active_clash_index: IntProperty(name="Active Clash Index")
    smart_clash_grouping_max_distance: FloatProperty(
        name="Smart Clash Grouping Max Distance",
        description="Clashes whose contact points are within this distance of each other "
        "(directly or transitively) are grouped together.",
        default=3.0,
        soft_min=0.1,
        soft_max=10.0,
        subtype="DISTANCE",
    )
    p1: FloatVectorProperty(name="P1", default=(0.0, 0.0, 0.0), subtype="XYZ")
    p2: FloatVectorProperty(name="P2", default=(0.0, 0.0, 0.0), subtype="XYZ")
    active_clash_text: StringProperty(name="Active Clash Text")
    last_selected_clash_index: IntProperty(name="Last Selected Clash Index", default=-1)
    group_highlight_colors: CollectionProperty(name="Group Colors", type=BIMGroupColor)
    show_volume_highlight: BoolProperty(
        name="Hard Clashes",
        description="Show the red volumes where clashing elements overlap",
        default=True,
        update=volume_visibility_update,
    )
    show_all_intersections: BoolProperty(
        name="Show All Hard Clashes",
        description="Show every hard clash volume regardless of clash group visibility",
        default=False,
        update=show_all_intersections_update,
    )
    show_soft_volume_highlight: BoolProperty(
        name="Soft Clashes",
        description="Show the blue volumes of clearance clashes: the part of an element inside "
        "another element's clearance zone",
        default=True,
        update=soft_volume_visibility_update,
    )
    show_all_soft_intersections: BoolProperty(
        name="Show All Soft Clashes",
        description="Show every soft clash volume regardless of clash group visibility",
        default=False,
        update=show_all_soft_intersections_update,
    )
    build_clash_volumes: BoolProperty(
        name="Build Clash Volumes",
        description="When activating several clashes or a smart group, also compute each clash's intersection "
        "volume (a boolean per clash, ~0.3-0.6 s each - hours for tens of thousands). A single clash always "
        "gets its volume, and volumes already built are reused either way",
        default=False,
    )
    use_link_color_override: BoolProperty(
        name="Override Link Colors",
        description="Switch viewport to per-link solid colors to distinguish models during clash review",
        default=False,
        update=link_color_override_update,
    )
    link_color_overrides: CollectionProperty(name="Link Color Overrides", type=BIMLinkColorOverride)
    saved_views: CollectionProperty(name="Saved Views", type=BIMSavedView)
    export_path: StringProperty(
        name="Export Path",
        description=".bcf or .json file to export the clash results to",
        subtype="FILE_PATH",
    )

    if TYPE_CHECKING:
        blender_clash_set_a: bpy.types.bpy_prop_collection_idprop[StrProperty]
        blender_clash_set_b: bpy.types.bpy_prop_collection_idprop[StrProperty]
        clash_sets: bpy.types.bpy_prop_collection_idprop[ClashSet]
        should_create_clash_snapshots: bool
        clash_results_path: str
        smart_grouped_clashes_path: str
        active_clash_set_index: int
        active_clash_index: int
        smart_clash_grouping_max_distance: float
        build_clash_volumes: bool
        p1: Vector
        p2: Vector
        active_clash_text: str
        show_a_highlight: bool
        show_b_highlight: bool
        show_c_element_highlight: bool
        show_c_highlight: bool
        use_link_color_override: bool
        link_color_overrides: bpy.types.bpy_prop_collection_idprop[BIMLinkColorOverride]
        saved_views: bpy.types.bpy_prop_collection_idprop[BIMSavedView]
        group_highlight_colors: bpy.types.bpy_prop_collection_idprop[BIMGroupColor]
        show_volume_highlight: bool
        show_all_intersections: bool
        show_soft_volume_highlight: bool
        show_all_soft_intersections: bool
        export_path: str

    @property
    def active_clash_set(self) -> Union[ClashSet, None]:
        return tool.Blender.get_active_uilist_element(self.clash_sets, self.active_clash_set_index)

    @property
    def active_smart_group(self) -> Union[SmartClashGroup, None]:
        clash_set = self.active_clash_set
        if not clash_set:
            return None
        return clash_set.active_smart_group

    @property
    def active_clash(self) -> Union[Clash, None]:
        if not (clash_set := self.active_clash_set):
            return None
        return tool.Blender.get_active_uilist_element(clash_set.clashes, self.active_clash_index)
