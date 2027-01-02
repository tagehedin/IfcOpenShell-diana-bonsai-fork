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
"""Frame a new drawing view on the model (diana-bonsai-fork).

Bonsai makes every new view 50 x 50 m around the 3D cursor, so each one had to be moved and cropped by hand before it
could go on a sheet. A new plan now frames its storey, a section or an elevation the whole building.
"""

import json
import math

import bpy
import ifcopenshell.api.pset
import ifcopenshell.util.element
import ifcopenshell.util.placement
import ifcopenshell.util.unit
import numpy as np
from mathutils import Matrix, Vector

import bonsai.core.drawing
import bonsai.tool as tool
from bonsai.bim.module.drawing import facades

MARGIN = 1.0  # metres around the building: room for grid bubbles and dimensions
PAPER_MARGIN = 0.036  # a plan's margin is at least this on paper: two rows of dimensions, the elevations' marks, and a
# sheet number beside a section line's end
LEVEL_MARGIN = 0.038  # m on paper beside a section or elevation: the level lines stop 15 mm short, their text is 20 mm
renew_marks = False  # True: section lines get their full length again, also those shortened by hand
GROUND_BEYOND = 3.0  # m past the walls and columns: such a slab is a lawn or a street, not a floor or a terrace
BESIDE = 10.0  # m: what a linked file has further out than this from our own building is not the building
OUTSIDE = 1.0  # m in front of the outermost part: there an elevation is seen from
LEVEL_TEXT = 0.016  # m on paper above the highest part: the top level's name and height
LEVEL_LINE = 0.035  # m on paper: a level's line stands beside the building, not across it
STEP = 0.1  # the frame's size is a whole number of these


def level_line() -> float:
    """m on paper: how long a level's line is made. With the standard look the storey's name stands at its end."""
    from bonsai.bim.module.drawing import level_mark

    if not level_mark.is_used():
        return LEVEL_LINE
    names = [s.Name or "" for s in tool.Ifc.get().by_type("IfcBuildingStorey")]
    return max([LEVEL_LINE, *(level_mark.width(n) / 1000 for n in names)])


def _town() -> set[int]:
    """The blocks, buildings and streets around the building: a view is of the building. All of it when there is only
    a town."""
    from bonsai.bim.module.town import builder

    file = tool.Ifc.get()
    if not any(file.by_type(c) for c in ("IfcWall", "IfcColumn", "IfcCurtainWall")):
        return set()
    around = {element.id() for element, _data in builder.blocks()}
    proxies = [e for c in ("IfcCivilElement", "IfcBuildingElementProxy") for e in _by_type(file, c)]
    return around | {e.id() for e in proxies if e.id() not in around and builder.data_of(e)}


def _by_type(file, of_class: str) -> list:
    try:
        return file.by_type(of_class)
    except RuntimeError:  # not in this version of IFC
        return []


def _world(obj: bpy.types.Object):
    """Where the object is. matrix_world says 'at the origin' for an object Blender has not shown since the file was
    opened (in a hidden storey), and a view framed by that reached all the way to the origin."""
    if obj.constraints:
        return obj.matrix_world
    own = obj.matrix_parent_inverse @ obj.matrix_basis if obj.parent else obj.matrix_basis
    return _world(obj.parent) @ own if obj.parent else own


def _corners(storey) -> np.ndarray | None:
    """World corners of the boxes around the storey's elements, or around the building's when storey is None."""
    from bonsai.bim.module.base_point import builder as base_point

    points, slabs, upright = [], [], []
    town = _town()
    for obj in bpy.data.objects:
        if obj.type != "MESH":
            continue
        element = tool.Ifc.get_entity(obj)
        # Not the terrain and trees (they can be far larger than the house), nor holes.
        if (
            element is None
            or not element.is_a("IfcElement")
            or element.is_a("IfcFeatureElement")
            or element.is_a("IfcGeographicElement")
            or element.id() in town
            or (element.is_a("IfcBuildingElementProxy") and base_point.data_of(element))  # at the origin, far away
        ):
            continue
        box = [_world(obj) @ Vector(c) for c in obj.bound_box]
        # The whole building's walls say what is ground: a roof storey may only have a low screen on a large slab.
        if any(element.is_a(c) for c in ("IfcWall", "IfcColumn", "IfcCurtainWall")):
            upright.extend(box)
        if (
            storey is not None
            and ifcopenshell.util.element.get_container(element, ifc_class="IfcBuildingStorey") != storey
        ):
            continue
        if element.is_a("IfcSlab") and element.PredefinedType != "ROOF":
            slabs.append(box)
            continue
        points.extend(box)
    if upright:
        low, high = np.min(upright, axis=0)[:2] - GROUND_BEYOND, np.max(upright, axis=0)[:2] + GROUND_BEYOND
        near = [b for b in slabs if (np.min(b, axis=0)[:2] > low).all() and (np.max(b, axis=0)[:2] < high).all()]
        slabs = near
    points.extend(corner for box in slabs for corner in box)
    return np.array(points) if points else None


def _linked_corners(near: np.ndarray | None) -> np.ndarray | None:
    """The same of what is shown from linked files. near: the corners of our own building; a street or a landscape
    around it is no part of it."""
    props, points = tool.Project.get_project_props(), []
    for link in props.links:
        handle = tool.Project.get_link_empty_handle(link) if link.is_loaded else None
        if handle is None or handle.instance_collection is None:
            continue
        place = handle.matrix_world
        points += [np.array([place @ obj.matrix_world @ Vector(c) for c in obj.bound_box]) for obj in handle.instance_collection.all_objects if obj.type == "MESH" and len(obj.data.vertices)]  # fmt: skip
    if near is not None:
        low, high = near.min(0)[:2] - BESIDE, near.max(0)[:2] + BESIDE
        points = [p for p in points if (p.min(0)[:2] > low).all() and (p.max(0)[:2] < high).all()]
    return np.vstack(points) if points else None


def _with_links() -> np.ndarray | None:
    own = _corners(None)
    linked = _linked_corners(own)
    return own if linked is None else linked if own is None else np.vstack([own, linked])


def _paper_ratio(camera: bpy.types.Object) -> float:
    scale = tool.Drawing.get_diagram_scale(camera)
    return tool.Drawing.get_scale_ratio(scale["Scale"]) if scale else 0


def frame(camera: bpy.types.Object, target_view: str, location_hint) -> bool:
    """Move and size a new camera; True when its depth was set too. Does nothing for a 3D view, or when the model is empty."""
    if target_view not in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW", "SECTION_VIEW", "ELEVATION_VIEW"):
        return False
    storey = tool.Ifc.get().by_id(location_hint) if isinstance(location_hint, int) and location_hint else None
    points = _corners(storey) if storey is not None else _with_links()
    if points is None and storey is not None:
        points = _with_links()
    if points is None:
        return False
    matrix = camera.matrix_world.copy()
    axes = np.array(matrix.to_3x3()).T  # right, up, and back towards the viewer
    along = points @ axes.T
    low, high = along.min(0), along.max(0)
    middle = (low + high) / 2
    back = float(np.array(matrix.translation) @ axes[2])
    depth = None
    if target_view == "SECTION_VIEW":
        if not low[2] < back < high[2]:
            back = middle[2]  # the cursor is beside the building: cut through its middle instead of missing it
        depth = back - low[2] + 0.5
    elif target_view == "ELEVATION_VIEW":
        back = high[2] + OUTSIDE
        depth = back - low[2] + 0.5
    elif target_view == "PLAN_VIEW" and storey is not None and back > low[2]:
        depth = back - low[2]  # down to the storey's own lowest part: no doors and lamps of the storeys below
    matrix.translation = Vector(middle[0] * axes[0] + middle[1] * axes[1] + back * axes[2])
    camera.matrix_world = matrix
    margin = MARGIN
    if target_view in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW") and (ratio := _paper_ratio(camera)):
        margin = max(margin, PAPER_MARGIN / ratio)
    sides = margin
    if target_view in ("SECTION_VIEW", "ELEVATION_VIEW") and (ratio := _paper_ratio(camera)):
        sides = max(
            margin, max(LEVEL_MARGIN, level_line() + 0.003) / ratio
        )  # the levels are written beside the building, not on it
        margin = max(margin, LEVEL_TEXT / ratio)
    width, height = (math.ceil(round((s + 2 * m) / STEP, 6)) * STEP for s, m in zip((high - low)[:2], (sides, margin)))
    props = tool.Drawing.get_camera_props(camera.data)
    props.width, props.height = width, height
    if depth is not None:
        camera.data.clip_end = float(depth)
    return depth is not None


def face(drawing, facade) -> None:
    """Turn a new elevation to a facade. It goes along when the facade moves."""
    camera, file = tool.Ifc.get_object(drawing), tool.Ifc.get()
    normal, right = Vector((*facade.normal, 0.0)), Vector((*facade.right, 0.0))
    at = normal * (facade.out + OUTSIDE) + right * (facade.low + facade.high) / 2
    matrix = Matrix((right, Vector((0.0, 0.0, 1.0)), normal)).transposed().to_4x4()
    matrix.translation = (at.x, at.y, camera.matrix_world.translation.z)
    camera.matrix_world = matrix
    pset = ifcopenshell.api.pset.add_pset(file, product=drawing, name=PART)
    ifcopenshell.api.pset.edit_pset(file, pset=pset, properties={"Facade": facade.kind})
    if any(facade.cut):  # no room beside it: the levels would be written on the facade
        pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing")
        ifcopenshell.api.pset.edit_pset(file, pset=file.by_id(pset["id"]), properties={"AutomaticMarks": False})
    fit(drawing)
    tool.Drawing.sync_object_placement(camera)
    bpy.ops.bim.update_representation(obj=camera.name, ifc_representation_class="")


def _frame_facade(camera, facade) -> bool:
    """After frame(): end the view where the facade ends, when a neighbour would be seen aslant there. In a yard it is
    seen from the middle; True when its depth was set."""
    props = tool.Drawing.get_camera_props(camera.data)
    matrix = camera.matrix_world.copy()
    right, back = (np.array(matrix.col[i])[:3] for i in (0, 2))
    middle = float(np.array(matrix.translation) @ right)
    left_end, right_end = middle - props.width / 2, middle + props.width / 2
    if facade.cut[0]:
        left_end = facade.low
    if facade.cut[1]:
        right_end = facade.high
    matrix.translation += Vector(right * ((left_end + right_end) / 2 - middle))
    yard = facade.kind == "COURT"
    if yard:
        stands = float(np.array(matrix.translation) @ back)
        ahead = (facade.out + facade.far) / 2 - stands
        matrix.translation += Vector(back * ahead)
        camera.data.clip_end = max(1.0, camera.data.clip_end + ahead)
    camera.matrix_world = matrix
    props.width = round(right_end - left_end, 4)
    return yard


PART = "AS_View"  # property set of a view of a part, or of a whole site: Frame = [x0, y0, x1, y1, lowest, highest]
# Facade = STREET or COURT: an elevation that goes along with a facade (facades.py)


def small_crosses(camera: bpy.types.Object | None) -> None:
    """A text is an empty whose cross was 2 m wide in every drawing. Now as wide as a letter, so that it can be clicked."""
    if camera is None or (home := tool.Blender.get_object_bim_props(camera).collection) is None:
        return
    size = 0.0025 / (_paper_ratio(camera) or 0.01)
    for obj in home.objects:
        if obj.type == "EMPTY" and obj.empty_display_type == "PLAIN_AXES":
            obj.empty_display_size = size


def remember_part(drawing, part) -> None:
    ifc_file = tool.Ifc.get()
    pset = ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=PART)
    text = json.dumps([round(float(v), 3) for v in part])
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"Frame": text})


def part_of(drawing) -> list | None:
    try:
        part = json.loads(ifcopenshell.util.element.get_pset(drawing, PART, "Frame") or "null")
    except ValueError:
        return None
    return part if isinstance(part, list) and len(part) == 6 else None


def place_of(drawing) -> Matrix:
    """Where a view is in the 3D view, also when it hasn't been opened."""
    if obj := tool.Ifc.get_object(drawing):
        return obj.matrix_world.normalized()
    matrix = Matrix(ifcopenshell.util.placement.get_local_placement(drawing.ObjectPlacement))
    matrix.translation *= ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    return matrix


def remember_empty(drawing) -> None:
    """A view made before there was a building stands where the cursor was: it is framed when there is something."""
    if _corners(None) is None:
        ifc_file = tool.Ifc.get()
        pset = ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=PART)
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"MadeEmpty": True})


def sync_marks(drawing) -> None:
    """After a view got a new frame: its section and level lines start over, also those shortened by hand."""
    global renew_marks
    renew_marks = True
    try:
        bonsai.core.drawing.sync_references(tool.Ifc, tool.Collector, tool.Drawing, drawing=drawing)
    finally:
        renew_marks = False


def outgrown(drawing) -> bool:
    """Only for a view made in an empty model: never framed yet, or the building has grown out of it."""
    if not ifcopenshell.util.element.get_pset(drawing, PART, "MadeEmpty") or crop_of(drawing) or part_of(drawing):
        return False
    camera = tool.Ifc.get_object(drawing)
    points = _corners(None) if camera else None
    if points is None:
        return False
    props = tool.Drawing.get_camera_props(camera.data)
    if (round(props.width, 3), round(props.height, 3)) == (50.0, 50.0):
        return True
    inside = np.c_[points, np.ones(len(points))] @ np.array(camera.matrix_world.inverted()).T
    low, high = inside[:, :3].min(0), inside[:, :3].max(0)
    wide, tall = props.width / 2 + 1e-3, props.height / 2 + 1e-3
    if low[0] < -wide or high[0] > wide or low[1] < -tall or high[1] > tall:
        return True
    return tool.Drawing.get_drawing_target_view(drawing) == "ELEVATION_VIEW" and high[2] > 0


def crop(drawing, left: float, bottom: float, right: float, top: float) -> None:
    """Show only this part of a view, in metres from its middle. It stays so when the scale changes; Fit ends it."""
    camera = tool.Ifc.get_object(drawing) or tool.Drawing.import_drawing(drawing)
    middle = camera.matrix_world @ Vector(((left + right) / 2, (bottom + top) / 2, 0.0))
    box = [round(float(v), 4) for v in (*middle, right - left, top - bottom)]
    ifc_file = tool.Ifc.get()
    pset = ifcopenshell.api.pset.add_pset(ifc_file, product=drawing, name=PART)
    ifcopenshell.api.pset.edit_pset(ifc_file, pset=pset, properties={"Crop": json.dumps(box)})
    fit(drawing)


def crop_of(drawing) -> list | None:
    try:
        box = json.loads(ifcopenshell.util.element.get_pset(drawing, PART, "Crop") or "null")
    except ValueError:
        return None
    return box if isinstance(box, list) and len(box) == 5 else None


def end_crop(drawing) -> None:
    if crop_of(drawing):
        pset = ifcopenshell.util.element.get_pset(drawing, PART)
        ifc_file = tool.Ifc.get()
        ifcopenshell.api.pset.edit_pset(ifc_file, pset=ifc_file.by_id(pset["id"]), properties={"Crop": None})


def _apply_crop(camera, box) -> None:
    matrix = camera.matrix_world.copy()
    aside = matrix.inverted() @ Vector(box[:3])
    matrix.translation = matrix @ Vector((aside.x, aside.y, 0.0))
    camera.matrix_world = matrix
    props = tool.Drawing.get_camera_props(camera.data)
    props.width, props.height = box[3], box[4]


def _frame_part(camera, part) -> None:
    """From above everything down to the lowest, exactly as large as the part."""
    x0, y0, x1, y1, low, high = part
    camera.matrix_world = Matrix.Translation(((x0 + x1) / 2, (y0 + y1) / 2, high))
    props = tool.Drawing.get_camera_props(camera.data)
    props.width, props.height = x1 - x0, y1 - y0
    camera.data.clip_end = high - low


def set_scale(drawing, scale: str) -> None:
    """scale as in Bonsai's own list: "1:50|1/50"."""
    camera = tool.Ifc.get_object(drawing)
    human_scale, ratio = scale.split("|")
    props = tool.Drawing.get_camera_props(camera.data)
    try:
        props.diagram_scale = scale
    except TypeError:  # not in Bonsai's list
        props.diagram_scale = "CUSTOM"
        props.custom_scale_numerator, props.custom_scale_denominator = human_scale.split(":")
    props.update_camera_resolution()
    fit(drawing)  # the margin is measured on paper
    pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing")
    ifcopenshell.api.pset.edit_pset(
        tool.Ifc.get(),
        pset=tool.Ifc.get().by_id(pset["id"]),
        properties={"Scale": ratio, "HumanScale": human_scale},
    )


def fit(drawing) -> None:
    """Frame an existing view again, after the building has grown or the scale has changed."""
    camera = tool.Ifc.get_object(drawing) or tool.Drawing.import_drawing(drawing)
    target_view = tool.Drawing.get_drawing_target_view(drawing)
    storey = None
    if target_view in ("PLAN_VIEW", "REFLECTED_PLAN_VIEW"):
        # The storey it cuts through: the highest one that starts below the cut.
        cut = camera.matrix_world.translation.z
        storeys = [(o.matrix_world.translation.z, e.id()) for e in tool.Ifc.get().by_type("IfcBuildingStorey") if (o := tool.Ifc.get_object(e))]  # fmt: skip
        up = target_view == "REFLECTED_PLAN_VIEW"
        below = [s for s in storeys if s[0] <= cut + (0 if up else 1e-4)]
        storey = max(below)[1] if below else None
    if part := part_of(drawing):
        _frame_part(camera, part)
        deep = True
    else:
        deep = frame(camera, target_view, storey)
        if (facade := facades.of(drawing)) is not None:
            deep = _frame_facade(camera, facade) or deep
    if box := crop_of(drawing):
        _apply_crop(camera, box)
    # The view's own property set wins when the camera is read again, and only the active camera writes to it by itself
    props = tool.Drawing.get_camera_props(camera.data)
    size = {"Width": props.width, "Height": props.height, **({"Depth": camera.data.clip_end} if deep else {})}
    pset = ifcopenshell.util.element.get_pset(drawing, "EPset_Drawing")
    if pset:
        ifcopenshell.api.pset.edit_pset(tool.Ifc.get(), pset=tool.Ifc.get().by_id(pset["id"]), properties=size)


class FitDrawingToModel(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_fit_drawing"
    bl_label = "Fit View to Model"
    bl_description = (
        "Frame the view on its storey (plans) or the whole building (sections and elevations) again, with room for "
        "section marks. Section lines get their full length again. Create the drawing again afterwards.\n\nSHIFT+CLICK for all checked drawings"
    )
    bl_options = {"REGISTER", "UNDO"}

    all_checked: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE", "HIDDEN"})

    @classmethod
    def poll(cls, context):
        if not tool.Drawing.get_active_drawing_item():
            cls.poll_message_set("No drawing selected.")
            return False
        return True

    def invoke(self, context, event):
        self.all_checked = event.type == "LEFTMOUSE" and event.shift
        return self.execute(context)

    def _execute(self, context):
        props = tool.Drawing.get_document_props()
        if self.all_checked:
            ids = [d.ifc_definition_id for d in props.drawings if d.is_drawing and d.is_selected]
        else:
            ids = [tool.Drawing.get_active_drawing_item().ifc_definition_id]
        done = 0
        for drawing in map(tool.Ifc.get().by_id, ids):
            if tool.Drawing.get_drawing_target_view(drawing) == "MODEL_VIEW":
                continue
            end_crop(drawing)
            fit(drawing)
            camera = tool.Ifc.get_object(drawing)
            tool.Drawing.sync_object_placement(camera)
            bpy.ops.bim.update_representation(obj=camera.name, ifc_representation_class="")
            sync_marks(drawing)
            done += 1
        self.report({"INFO"}, f"{done} view{'' if done == 1 else 's'} fitted. Create the drawings again")


BUBBLE = 0.0125  # m on paper: a grid bubble and a little (axis_grid/bubbles.py)
MARK = 0.010  # m on paper from an elevation mark's middle to the end of its text


def room_for_bubbles(camera: bpy.types.Object) -> tuple[float, ...]:
    """The view's bounds for the grid lines: their bubbles stand outside the ends and were cut in half by the view's border."""
    from bonsai.bim.module.drawing import helper

    x0, x1, y0, y1, *rest = helper.ortho_view_frame(camera.data)
    ratio = _paper_ratio(camera)
    room = BUBBLE / ratio if ratio else 0
    if 4 * room > min(x1 - x0, y1 - y0):
        room = 0
    return x0 + room, x1 - room, y0 + room, y1 - room, *rest


def clear_spot(camera: bpy.types.Object, mark: Matrix) -> Matrix:
    """An elevation mark's place in a plan: all of it inside the view, and beside the grid lines instead of on them."""
    from bonsai.bim.module.drawing import helper

    ratio = _paper_ratio(camera)
    if not ratio:
        return mark
    room = MARK / ratio
    x0, x1, y0, y1 = helper.ortho_view_frame(camera.data)[:4]
    if 4 * room > min(x1 - x0, y1 - y0):
        return mark
    at = camera.matrix_world.inverted() @ mark.translation
    before = at.copy()
    at.x, at.y = min(max(at.x, x0 + room), x1 - room), min(max(at.y, y0 + room), y1 - room)
    to_side = min(at.x - x0, x1 - at.x) < min(at.y - y0, y1 - at.y)  # by the left or right border: move up or down
    axis, low, high = (1, y0, y1) if to_side else (0, x0, x1)
    lines = _grid_lines(camera, axis) + _section_ends(camera, axis, room)
    for step in (0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5):
        value = at[axis] + step * room
        if low + room <= value <= high - room and all(abs(value - line) > 0.95 * room for line in lines):
            at[axis] = value
            break
    if (at - before).length > 1e-6:
        mark = mark.copy()
        mark.translation = camera.matrix_world @ at
    return mark


def _grid_lines(camera: bpy.types.Object, axis: int) -> list[float]:
    """Where the grid lines that run square to a paper direction (0 across, 1 up) cross it."""
    out, inverse = [], camera.matrix_world.inverted()
    unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    for line in tool.Ifc.get().by_type("IfcGridAxis"):
        grid = next((g[0] for g in (line.PartOfU, line.PartOfV, line.PartOfW) if g), None)
        if grid is None or not line.AxisCurve.is_a("IfcPolyline"):
            continue
        obj = tool.Ifc.get_object(line)
        if obj is not None and obj.type == "MESH" and len(obj.data.vertices) == 2:  # right with a false origin too
            ends = [inverse @ obj.matrix_world @ v.co for v in obj.data.vertices]
            if abs(ends[0][axis] - ends[1][axis]) < 1e-3:
                out.append(ends[0][axis])
            continue
        place = ifcopenshell.util.placement.get_local_placement(grid.ObjectPlacement)
        ends = []
        for point in (line.AxisCurve.Points[0], line.AxisCurve.Points[-1]):
            co = (*point.Coordinates, 0.0, 0.0)[:3]
            ends.append(inverse @ Vector((place @ np.array((*co, 1.0)))[:3] * unit))
        if abs(ends[0][axis] - ends[1][axis]) < 1e-3:
            out.append(ends[0][axis])
    return out


def _section_ends(camera: bpy.types.Object, axis: int, room: float) -> list[float]:
    """The same for section lines: the line, its text on the side one looks towards, and its arrow on the other."""
    out, inverse = [], camera.matrix_world.inverted()
    unit = ifcopenshell.util.unit.calculate_unit_scale(tool.Ifc.get())
    for section in tool.Ifc.get().by_type("IfcAnnotation"):
        if section.ObjectType != "DRAWING":
            continue
        pset = ifcopenshell.util.element.get_pset(section, "EPset_Drawing") or {}
        if pset.get("TargetView") != "SECTION_VIEW" or not pset.get("GlobalReferencing"):
            continue
        place = ifcopenshell.util.placement.get_local_placement(section.ObjectPlacement)
        obj = tool.Ifc.get_object(section)
        here = np.array(obj.matrix_world) if obj is not None else None  # right with a false origin too
        look = inverse.to_3x3() @ Vector(-(place if here is None else here)[:3, 2])
        if abs(look[axis]) < 0.99:
            continue
        at = (inverse @ Vector(place[:3, 3] * unit if here is None else here[:3, 3]))[axis]
        out += [at + math.copysign(room, look[axis]) * i for i in (-1, 0, 1, 2)]
    return out


def inside_border(camera: bpy.types.Object, points: list[Vector]) -> list[Vector]:
    """A section line in a view ends on the view's border, where its arrow and text would be cut away. Such an end moves
    in along the line. An end inside the view stays."""
    a, b = points[0].copy(), points[-1].copy()
    props = tool.Drawing.get_camera_props(camera.data)
    length = (b - a).length
    # Up the paper the text stands a little above the line's end; across, it lies beside the line.
    paper = 0.008 if abs((b - a).y) > abs((b - a).x) else 0.002
    ratio = _paper_ratio(camera)
    room = paper / ratio if ratio else 0
    if not room or length < 3 * room:
        return points
    along = (b - a) / length
    upwards = abs(along.y) > abs(along.x)
    # A grid line close beside it has its bubble where the text would be: the text goes inside the row of bubbles.
    axis, reach = (0, 0.026) if upwards else (1, 0.013)
    beside = any(abs(line - a[axis]) < reach / ratio for line in _grid_lines(camera, axis))

    def at_border(p):
        return abs(p.x) > props.width / 2 - room or abs(p.y) > props.height / 2 - room

    def step(p, inward):
        if not at_border(p):
            return p
        if not beside:
            return p + inward * room
        deep = 2 * BUBBLE + ((0.008 if inward.y < 0 else 0.002) if upwards else 0.002)  # the text stands above the end
        return p + inward * (deep / ratio if length > 4 * deep / ratio else room)

    return [step(a, along), step(b, -along)]
