# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2021 Dion Moult <dion@thinkmoult.com>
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


import contextlib
from collections.abc import Generator

import bpy
import ifcopenshell.util.element

import bonsai.core.tool
import bonsai.tool as tool


class Collector(bonsai.core.tool.Collector):
    @classmethod
    def assign(cls, obj: bpy.types.Object, should_clean_users_collection=True) -> None:
        """Links an object to an appropriate Blender collection."""
        if should_clean_users_collection:
            for users_collection in cls._collections_of(obj):
                if tool.Blender.get_object_bim_props(obj).collection == users_collection:
                    continue
                # Users are free to use extra collections for their own
                # purposes except for the reserved keyword "Ifc" and
                # "Collection" (which is the default collection that comes with
                # a Blender session), "Unsorted" (our special collection), and
                # the scene's root collection (used by UnlinkObject as a
                # parking spot for objects with no IFC entity).
                if (
                    "Ifc" in users_collection.name
                    or users_collection.name in ("Collection", "Unsorted")
                    or users_collection == bpy.context.scene.collection
                ):
                    cls._unlink(users_collection, obj)

        element = tool.Ifc.get_entity(obj)
        assert element

        # Note that tool.Geometry.is_locked is only checked within the if
        # statements for efficiency as it is a slow check.
        tool.Geometry.lock_scale(obj)
        if element.is_a("IfcSlab"):
            tool.Geometry.lock_rotation(obj, x=True)

        if element.is_a("IfcGridAxis"):
            if tool.Geometry.is_locked(element):
                tool.Geometry.lock_object(obj)
            element = (element.PartOfU or element.PartOfV or element.PartOfW)[0]
            if not tool.Spatial.get_grid_props().is_visible:
                obj.hide_viewport = True
        elif element.is_a("IfcGrid"):
            if tool.Geometry.is_locked(element):
                tool.Geometry.lock_object(obj)
            if not tool.Spatial.get_grid_props().is_visible:
                obj.hide_viewport = True

        if element.is_a("IfcProject"):
            if tool.Geometry.is_locked(element):
                tool.Geometry.lock_object(obj)
            if collection := cls._create_own_collection(obj):
                cls.link_collection_object_safe(collection, obj)
                cls.link_collection_child_safe(bpy.context.scene.collection, collection)
        elif element.is_a("IfcTypeProduct"):
            collection = cls._create_project_child_collection("IfcTypeProduct")
            cls.link_collection_object_safe(collection, obj)
            # New types should be hidden like every other type, even if the
            # "IfcTypeProduct" collection already existed (and so its
            # hide_viewport wasn't (re)applied by _create_project_child_collection).
            # During IFC import the object may not be in the view layer yet,
            # in which case hide_set() isn't applicable (and unnecessary, as
            # the loader applies collection visibility separately).
            if obj.name in bpy.context.view_layer.objects:
                obj.hide_set(True)
        elif element.is_a("IfcSpace"):
            if tool.Geometry.is_locked(element):
                tool.Geometry.lock_object(obj)
            collection = cls._create_project_child_collection("IfcSpace")
            cls.link_collection_object_safe(collection, obj)  # fork: hidden by the collection's eye
        elif element.is_a("IfcStructuralItem"):
            collection = cls._create_project_child_collection("IfcStructuralItem")
            cls.link_collection_object_safe(collection, obj)
        elif element.is_a("IfcRelSpaceBoundary"):
            collection = cls._create_project_child_collection("IfcRelSpaceBoundary")
            cls.link_collection_object_safe(collection, obj)
        elif element.is_a("IfcLinearPositioningElement"):
            if tool.Geometry.is_locked(element):
                tool.Geometry.lock_object(obj)
            collection = cls._create_project_child_collection("IfcLinearPositioningElement")
            cls.link_collection_object_safe(collection, obj)
        elif element.is_a("IfcReferent"):
            if tool.Geometry.is_locked(element):
                tool.Geometry.lock_object(obj)
            collection = cls._create_project_child_collection("IfcReferent")
            cls.link_collection_object_safe(collection, obj)
        elif tool.Ifc.get_schema() == "IFC2X3" and element.is_a("IfcSpatialStructureElement"):
            if tool.Geometry.is_locked(element):
                tool.Geometry.lock_object(obj)
            if collection := cls._create_own_collection(obj):
                cls.link_collection_object_safe(collection, obj)
                project_obj = tool.Ifc.get_object(tool.Ifc.get().by_type("IfcProject")[0])
                cls.link_collection_child_safe(tool.Blender.get_object_bim_props(project_obj).collection, collection)
            if not tool.Spatial.get_spatial_props().is_visible:
                obj.hide_viewport = True
        elif (
            tool.Ifc.get_schema() != "IFC2X3"
            and element.is_a("IfcSpatialElement")
            and not element.is_a("IfcSpatialZone")
        ):
            if tool.Geometry.is_locked(element):
                tool.Geometry.lock_object(obj)
            if collection := cls._create_own_collection(obj):
                cls.link_collection_object_safe(collection, obj)
                project_obj = tool.Ifc.get_object(tool.Ifc.get().by_type("IfcProject")[0])
                cls.link_collection_child_safe(tool.Blender.get_object_bim_props(project_obj).collection, collection)
            if not tool.Spatial.get_spatial_props().is_visible:
                obj.hide_viewport = True
        elif element.is_a("IfcAnnotation") and element.ObjectType == "DRAWING":
            if collection := cls._create_own_collection(obj):
                cls.link_collection_object_safe(collection, obj)
                project_obj = tool.Ifc.get_object(tool.Ifc.get().by_type("IfcProject")[0])
                cls.link_collection_child_safe(tool.Blender.get_object_bim_props(project_obj).collection, collection)
        elif element.is_a("IfcAnnotation") and (drawing_obj := cls.get_annotation_drawing_obj(element)):
            cls.link_collection_object_safe(tool.Blender.get_object_bim_props(drawing_obj).collection, obj)
        elif container := ifcopenshell.util.element.get_container(element):
            while container.is_a("IfcSpace"):
                container = ifcopenshell.util.element.get_aggregate(container)
            container_obj = tool.Ifc.get_object(container)
            if not (collection := tool.Blender.get_object_bim_props(container_obj).collection):
                cls.assign(container_obj)
                collection = tool.Blender.get_object_bim_props(container_obj).collection
            cls.link_collection_object_safe(collection, obj)
        else:
            collection = cls._create_project_child_collection("Unsorted")
            cls.link_collection_object_safe(collection, obj)

        if element.is_a("IfcFeatureElementSubtraction"):
            obj.display_type = "WIRE"
            obj.display.show_shadows = False

    # fork: while many objects are copied or moved, which collections each object is in (see know_places)
    _places: dict[int, list[bpy.types.Collection]] | None = None

    @classmethod
    @contextlib.contextmanager
    def know_places(cls) -> Generator[None]:
        """fork: look up once where all objects are, and keep count. Inside it, link objects with link_collection_object_safe."""
        if cls._places is not None:
            yield
            return
        cls._places = {}
        for collection in (*bpy.data.collections, *(s.collection for s in bpy.data.scenes)):
            for obj in collection.objects:
                cls._places.setdefault(obj.session_uid, []).append(collection)
        try:
            yield
        finally:
            cls._places = None

    @classmethod
    def _unlink(cls, collection: bpy.types.Collection, obj: bpy.types.Object) -> None:
        if cls._places is None:
            collection.objects.unlink(obj)
            return
        places = cls._places.get(obj.session_uid, [])
        if collection in places:
            places.remove(collection)
        try:
            collection.objects.unlink(obj)
        except RuntimeError:
            pass  # something else took it out already

    @classmethod
    def _collections_of(cls, obj: bpy.types.Object) -> list[bpy.types.Collection]:
        """fork: obj.users_collection makes a list of every object of every collection each time it is asked"""
        if cls._places is not None:
            return list(cls._places.get(obj.session_uid, ()))
        found = []
        for collection in (*bpy.data.collections, *(s.collection for s in bpy.data.scenes)):
            one = collection.objects.get(obj.name)
            if one == obj or (one is not None and obj in collection.objects[:]):
                found.append(collection)
        return found

    @classmethod
    def _create_project_child_collection(cls, name: str) -> bpy.types.Collection:
        """get or create new collection inside project"""
        collection = bpy.data.collections.get(name)
        if collection is not None and collection.users:
            return collection
        # fork: "Reload IFC" throws the project's collection away, but this one stays in memory. Nothing shows it then,
        # and every room and type put in it was out of reach: it has to be linked again.
        if collection is None:
            collection = bpy.data.collections.new(name)
        project_obj = tool.Ifc.get_object(tool.Ifc.get().by_type("IfcProject")[0])
        tool.Blender.get_object_bim_props(project_obj).collection.children.link(collection)
        if layer_collection := tool.Blender.get_layer_collection(collection):
            cls.set_layer_collection_visibility(layer_collection)
        return collection

    @classmethod
    def _create_own_collection(cls, obj: bpy.types.Object) -> bpy.types.Collection:
        """get or create own collection for the element"""
        props = tool.Blender.get_object_bim_props(obj)
        if props.collection:
            props.collection.name = obj.name
            return
        collection = bpy.data.collections.new(obj.name)
        props.collection = collection
        collection_props = tool.Blender.get_collection_props(collection)
        collection_props.obj = obj
        return collection

    @classmethod
    def get_annotation_drawing_obj(cls, element: ifcopenshell.entity_instance) -> bpy.types.Object | None:
        for rel in element.HasAssignments or []:
            if rel.is_a("IfcRelAssignsToGroup") and rel.RelatingGroup.ObjectType == "DRAWING":
                for related_object in rel.RelatedObjects:
                    if related_object.is_a("IfcAnnotation") and related_object.ObjectType == "DRAWING":
                        return tool.Ifc.get_object(related_object)

    @classmethod
    def link_collection_object_safe(cls, collection: bpy.types.Collection, obj: bpy.types.Object) -> None:
        # Catching an exception is 10x faster than doing collection.objects.find
        try:
            collection.objects.link(obj)
        except:
            return
        if cls._places is not None:
            cls._places.setdefault(obj.session_uid, []).append(collection)

    @classmethod
    def link_collection_child_safe(cls, collection: bpy.types.Collection, child: bpy.types.Collection) -> None:
        try:
            collection.children.link(child)
        except:
            pass

    @classmethod
    def set_layer_collection_visibility(cls, layer_collection: bpy.types.LayerCollection) -> None:
        name = layer_collection.collection.name
        if name in (
            "IfcTypeProduct",
            "IfcStructuralItem",
            "Unsorted",
        ):
            layer_collection.hide_viewport = True
        elif name.startswith("IfcAnnotation"):
            layer_collection.hide_viewport = True
        elif name == "IfcSpace":  # fork
            layer_collection.hide_viewport = not tool.Spatial.get_spatial_props().is_visible
        else:
            layer_collection.hide_viewport = False

    @classmethod
    def reset_default_visibility(cls) -> None:
        project = tool.Ifc.get_object(tool.Ifc.get().by_type("IfcProject")[0])
        assert project
        project_collection = tool.Blender.get_object_bim_props(project).collection
        for layer_collection in bpy.context.view_layer.layer_collection.children:
            if layer_collection.collection == project_collection:
                for layer_collection2 in layer_collection.children:
                    cls.set_layer_collection_visibility(layer_collection2)
