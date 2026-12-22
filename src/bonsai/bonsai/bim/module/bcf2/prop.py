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

# This file was generated with the assistance of an AI coding tool.
from typing import TYPE_CHECKING, Union

import bpy
from bcf.agnostic.extensions import get_extensions_attributes
from bpy.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import PropertyGroup

import bonsai.tool as tool
from bonsai.bim.prop import StrProperty

from . import bcfstore
from .topic_columns import Bcf2TopicColumns

bcfviewpoints_enum = None


def purge():
    global bcfviewpoints_enum
    bcfviewpoints_enum = None


def _user_edit() -> bool:
    """fork 2026-12-18: True when a field was changed by the user, False while topics are being read into the
    panel. Filling the panel used to run an Edit operator per field (one per topic title, label and link), each
    followed by a full scene evaluation in Blender - ~13 ms each with 3 linked models, so reloading the topic list
    (also done by Add Topic) took seconds on large projects. The values just read from the BCF need no writing back."""
    return bool(bcfstore.Bcf2Store.get_bcfxml()) and not bcfstore.Bcf2Store.loading


def updateBcf2ReferenceLink(self, context):
    if _user_edit():
        bpy.ops.bcf2.edit_bcf_reference_links()


def updateBcf2Label(self, context):
    if _user_edit():
        bpy.ops.bcf2.edit_bcf_labels()


def updateBcfProjectName(self, context):
    if _user_edit():
        bpy.ops.bcf2.edit_bcf_project_name()


def updateBcf2TopicName(self, context):
    if _user_edit():
        bpy.ops.bcf2.edit_bcf_topic_name()


def updateBcf2TopicIsEditable(self, context):
    if _user_edit() and not self.is_editable:
        bpy.ops.bcf2.edit_bcf_topic()


def updateBcf2CommentIsEditable(self, context):
    if _user_edit() and not self.is_editable:
        bpy.ops.bcf2.edit_bcf_comment(comment_guid=self.name)


def refreshBcf2Topic(self, context):
    self.clear_input_fields()
    getBcfViewpoints(None, context, force_update=True)


class Bcf2ReferenceLink(PropertyGroup):
    name: StringProperty(name="Name", update=updateBcf2ReferenceLink)


class Bcf2Label(PropertyGroup):
    name: StringProperty(
        name="Name",
        update=updateBcf2Label,
        search=lambda s, c, t: get_extensions_items(s, c, t, extensions_attr="topic_labels"),
    )


def getBcfViewpoints(self, context, force_update=False):
    global bcfviewpoints_enum
    if bcfviewpoints_enum is None or force_update:  # Retrieving Viewpoints is slow. Make sure we only do when needed
        bcfviewpoints_enum = []
        props = tool.Bcf2.get_bcf_props()
        bcfxml = bcfstore.Bcf2Store.get_bcfxml()
        topic = props.active_topic
        # The topic list lives in the .blend, the topics in the .bcf file - they can disagree
        # (e.g. a topic never saved to the .bcf before Blender closed). Show no viewpoints then.
        # Names come from the topic's markup: selecting a topic must not parse its viewpoint files
        # (multi-MB component lists) - that only happens when one is actually opened.
        if bcfxml and topic and topic.name in bcfxml.topics:
            viewpoints = tool.Bcf2.get_topic_viewpoint_names(bcfxml.topics[topic.name])
        else:
            viewpoints = []
        bcfviewpoints_enum.extend([(v, f"Viewpoint {i + 1}", "") for i, v in enumerate(viewpoints)])
    return bcfviewpoints_enum


class Bcf2BimSnippet(PropertyGroup):
    schema: StringProperty(name="Schema")
    reference: StringProperty(name="Reference")
    type: StringProperty(name="Type")
    is_external: BoolProperty(name="Is External")

    if TYPE_CHECKING:
        schema: str
        reference: str
        type: str
        is_external: bool


class Bcf2DocumentReference(PropertyGroup):
    reference: StringProperty(name="Reference")
    description: StringProperty(name="Description")
    guid: StringProperty(name="GUID")
    is_external: BoolProperty(name="Is External")

    if TYPE_CHECKING:
        reference: str
        description: str
        guid: str
        is_external: bool


class Bcf2Comment(PropertyGroup):
    name: StringProperty(name="GUID")
    date: StringProperty(name="Date")
    author: StringProperty(name="Author")
    comment: StringProperty(name="Comment")
    viewpoint: StringProperty(name="Viewpoint")
    modified_date: StringProperty(name="Modified Date")
    modified_author: StringProperty(name="Modified Author")
    is_editable: BoolProperty(name="Is Editable", default=False, update=updateBcf2CommentIsEditable)

    if TYPE_CHECKING:
        name: str
        date: str
        author: str
        comment: str
        viewpoint: str
        modified_date: str
        modified_author: str
        is_editable: bool


def get_extensions_items(
    self: "BCFProperties2", context: bpy.types.Context, edit_text: str, extensions_attr: str
) -> list[str]:
    bcf_file = bcfstore.Bcf2Store.get_bcfxml()
    assert bcf_file
    values: list[str] = []
    try:  # fork: a BCF 3.0 file without extensions.xml raises KeyError here in the bcf library
        extensions = bcf_file.extensions
        extension_data = getattr(extensions, extensions_attr, None) if extensions is not None else None
        if extension_data is not None:
            attrs = get_extensions_attributes(extensions)
            attribute_data = attrs[extensions_attr]
            values = list(getattr(extension_data, attribute_data.subattr_name) or [])
    except Exception:
        values = []
    # fork 2026-12-18: without a project list, offer the values the file's topics already use - a Dalux export has
    # no extensions list but carries its project's own statuses (every Dalux project has different ones) - and a
    # generic fallback. A project list, when there is one, stays the only choice.
    used_attr, fallback = _USED_AND_FALLBACK.get(extensions_attr, (None, ()))
    if used_attr and not values:
        for handler in bcf_file.topics.values():
            value = getattr(getattr(handler, "topic", None), used_attr, None)
            if value and value not in values:
                values.append(value)
        if not values:
            values = list(fallback)
    return values


# fork: extensions list -> (topic attribute whose used values are offered too, values offered when there are none)
_USED_AND_FALLBACK = {
    "topic_statuses": ("topic_status", ("Open", "Closed")),
    "topic_types": ("topic_type", ("Clash",)),
}


class Bcf2Topic(PropertyGroup):
    name: StringProperty(name="GUID")
    title: StringProperty(default="", name="Title", update=updateBcf2TopicName)
    type: StringProperty(
        default="", name="Type", search=lambda s, c, t: get_extensions_items(s, c, t, extensions_attr="topic_types")
    )
    status: StringProperty(
        default="",
        name="Status",
        search=lambda s, c, t: get_extensions_items(s, c, t, extensions_attr="topic_statuses"),
    )
    priority: StringProperty(
        default="", name="Priority", search=lambda s, c, t: get_extensions_items(s, c, t, extensions_attr="priorities")
    )
    stage: StringProperty(
        default="", name="Stage", search=lambda s, c, t: get_extensions_items(s, c, t, extensions_attr="stages")
    )
    creation_date: StringProperty(default="", name="Date")
    creation_author: StringProperty(default="", name="Author")
    modified_date: StringProperty(default="", name="Modified Date")
    modified_author: StringProperty(default="", name="Modified By")
    assigned_to: StringProperty(
        default="", name="Assigned To", search=lambda s, c, t: get_extensions_items(s, c, t, extensions_attr="users")
    )
    due_date: StringProperty(default="", name="Due Date")
    description: StringProperty(default="", name="Topic Description")
    viewpoints: EnumProperty(items=lambda _, context: getBcfViewpoints(_, context), name="BCF Viewpoints")
    files: CollectionProperty(name="Files", type=StrProperty)
    reference_links: CollectionProperty(name="Reference Links", type=Bcf2ReferenceLink)
    labels: CollectionProperty(name="Labels", type=Bcf2Label)
    bim_snippet: PointerProperty(type=Bcf2BimSnippet)
    document_references: CollectionProperty(name="Document References", type=Bcf2DocumentReference)
    related_topics: CollectionProperty(name="Related Topics", type=StrProperty)
    comments: CollectionProperty(name="Comments", type=Bcf2Comment)
    is_editable: BoolProperty(name="Edit Topic Attributes", default=False, update=updateBcf2TopicIsEditable)
    # Stored when the list loads and kept current by tool.Bcf2.set_topic_viewpoints, so drawing a
    # row never has to read the topic's viewpoint files from the .bcf (up to ~1 s each).
    has_viewpoint: BoolProperty(name="Has Viewpoint", default=False)

    if TYPE_CHECKING:
        name: str
        title: str
        type: str
        status: str
        priority: str
        stage: str
        creation_date: str
        creation_author: str
        modified_date: str
        modified_author: str
        assigned_to: str
        due_date: str
        description: str
        viewpoints: str
        files: bpy.types.bpy_prop_collection_idprop[StrProperty]
        reference_links: bpy.types.bpy_prop_collection_idprop[Bcf2ReferenceLink]
        labels: bpy.types.bpy_prop_collection_idprop[Bcf2Label]
        bim_snippet: Bcf2BimSnippet
        document_references: bpy.types.bpy_prop_collection_idprop[Bcf2DocumentReference]
        related_topics: bpy.types.bpy_prop_collection_idprop[StrProperty]
        comments: bpy.types.bpy_prop_collection_idprop[Bcf2Comment]
        is_editable: bool


def get_related_topics(self: "BCFProperties2", context: bpy.types.Context) -> list[tuple[str, str, str]]:
    global RELATED_TOPICS_ENUM_ITEMS  # ty: ignore[unresolved-global]
    props = self
    active_topic = props.active_topic
    active_related_topics = active_topic.related_topics.keys()
    RELATED_TOPICS_ENUM_ITEMS = []
    for t in props.topics:
        if t.name == active_topic.name:
            continue
        if t.name in active_related_topics:
            continue
        RELATED_TOPICS_ENUM_ITEMS.append((t.name, t.title, t.description))
    return RELATED_TOPICS_ENUM_ITEMS


class BCFProperties2(PropertyGroup):
    bcf_file: StringProperty(name="BCF File")
    # Undo/redo bridge - see bim/module/bcf2/undo.py. Deliberately a plain
    # StringProperty with no special options (SKIP_SAVE would exclude it
    # from undo tracking, defeating the whole point) - mirrors
    # bim/prop.py's BIMProperties.last_transaction exactly, which is what
    # IfcStore's own real undo bridge relies on.
    last_transaction: StringProperty(name="Last BCF2 Transaction")
    # The BCF someone else sent (the file last loaded that isn't one of our own copies) - never
    # overwritten: Save Current Project redirects to Save As until an own copy exists.
    bcf_source_file: StringProperty(name="Received BCF File")
    # Files written by Save Project As from this .blend - ours to overwrite.
    own_bcf_files: CollectionProperty(type=StrProperty)
    bcf_version: EnumProperty(
        name="BCF Version",
        description="Currently loaded BCF project version / BCF version to use for created projects",
        items=[("2", "v2.1", ""), ("3", "v3.0", "")],
        default="3",
    )
    comment_text_width: IntProperty(name="Comment Text Width", default=40)
    # fork 2026-12-22: Dalux writes an empty, dated comment for every event (2, then 3 per topic after a round trip);
    # they are kept in the file but hidden in the list unless asked for
    show_empty_comments: BoolProperty(
        name="Show Empty Comments",
        description="Show comments without text or viewpoint (Dalux adds one per event); they are kept in the file",
        default=False,
    )
    name: StringProperty(default="", name="Project Name", update=updateBcfProjectName)
    author: StringProperty(
        default="john@doe.com",
        name="Author Email",
        description="Author name that will be used for added comments, topics",
    )
    topics: CollectionProperty(name="BCF Topics", type=Bcf2Topic)
    topic_columns: PointerProperty(type=Bcf2TopicColumns)
    add_viewpoint_with_topic: BoolProperty(
        name="Add Viewpoint to New Topics",
        description="New topics get a viewpoint of the current 3D view (camera, snapshot, clipping, visibility)",
        default=True,
    )
    active_topic_index: IntProperty(name="Active BCF Topic Index", update=refreshBcf2Topic)
    file_reference: StringProperty(default="", name="Reference")
    file_ifc_project: StringProperty(default="", name="IFC Project")
    file_ifc_spatial_structure_element: StringProperty(default="", name="IFC Spatial Structure Element")
    reference_link: StringProperty(default="", name="Reference Link")
    label: StringProperty(
        default="", name="Label", search=lambda s, c, t: get_extensions_items(s, c, t, extensions_attr="topic_labels")
    )
    bim_snippet_reference: StringProperty(default="", name="Reference", description="URI or filepath to BimSnippet")
    bim_snippet_type: StringProperty(
        default="", name="Type", search=lambda s, c, t: get_extensions_items(s, c, t, extensions_attr="snippet_types")
    )
    bim_snippet_schema: StringProperty(default="", name="Schema")
    document_reference: StringProperty(default="", name="Referenced Document")
    document_reference_description: StringProperty(default="", name="Description")
    document_description: StringProperty(default="", name="Document Description")
    related_topic: EnumProperty(name="Related Topic", items=get_related_topics)
    comment: StringProperty(default="", name="Comment")
    has_related_viewpoint: BoolProperty(name="Has Related Viewpoint", default=False)

    if TYPE_CHECKING:
        bcf_file: str
        last_transaction: str
        bcf_source_file: str
        add_viewpoint_with_topic: bool
        own_bcf_files: bpy.types.bpy_prop_collection_idprop[StrProperty]
        bcf_version: str
        comment_text_width: int
        show_empty_comments: bool
        name: str
        author: str
        topics: bpy.types.bpy_prop_collection_idprop[Bcf2Topic]
        topic_columns: Bcf2TopicColumns
        active_topic_index: int
        file_reference: str
        file_ifc_project: str
        file_ifc_spatial_structure_element: str
        reference_link: str
        label: str
        bim_snippet_reference: str
        bim_snippet_type: str
        bim_snippet_schema: str
        document_reference: str
        document_reference_description: str
        document_description: str
        related_topic: str
        comment: str
        has_related_viewpoint: bool

    def clear_input_fields(self) -> None:
        self.file_reference = ""
        self.file_ifc_project = ""
        self.file_ifc_spatial_structure_element = ""
        self.reference_link = ""
        self.label = ""
        self.bim_snippet_reference = ""
        self.bim_snippet_type = ""
        self.bim_snippet_schema = ""
        self.document_reference = ""
        self.document_reference_description = ""
        self.comment = ""
        self.has_related_viewpoint = False

    @property
    def active_topic(self) -> Union[Bcf2Topic, None]:
        if len(self.topics) == 0:
            return None
        if self.active_topic_index < 0:
            self.active_topic_index = 0
        if self.active_topic_index >= len(self.topics):
            self.active_topic_index = len(self.topics) - 1
        return self.topics[self.active_topic_index]

    def refresh_topic(self, context: bpy.types.Context) -> None:
        refreshBcf2Topic(self, context)
