# This file was generated with the assistance of an AI coding tool.

"""Edit Row: a kitchen or a row of cupboards as a list in one window, from left to right (fork, 2027-01-01).

It opens after a new run is drawn, and on the card of a cabinet. Nothing is written until the window is confirmed, and
then all of it is one step to undo. What is left of the length becomes a filler; what is too long is said at once."""

from __future__ import annotations

import bpy

import bonsai.tool as tool
from bonsai.bim.module.cabinets import builder, logic, preview, row
from bonsai.bim.module.cabinets.logic import Piece

_kinds: dict[tuple, list] = {  # Blender needs the texts of a list to stay in memory
    where: [
        (k, logic.name_of(k), logic.LOOSE[k][2] if k in logic.LOOSE else logic.KINDS[k][2])
        for k in logic.can_stand_in(*where)
    ]
    for where in ((False, False), (True, False), (True, True))  # on the wall, above a fridge
}


class _Now:
    """The row the window is about: one that stands there, or a new one between two points."""

    row: row.Row | None = None
    settings: dict = {}
    wrong = ""  # with the row that was typed as text


def _items(self, context):
    return _kinds[props().on_wall, props().above_fridge]


def _kind_changed(self, context) -> None:
    """A width that the new kind cannot have is not kept: an end panel of 600, an oven of 16."""
    _Now.wrong = ""
    if self.kind.startswith("PANEL"):
        self.width = logic.PANEL_WIDTH
    elif self.kind in logic.KINDS and self.width < 100:
        self.width = logic.MODULES[0]


def _width_changed(self, context) -> None:
    _Now.wrong = ""  # the list is edited by hand instead of the text that could not be read


class CabinetRowPiece(bpy.types.PropertyGroup):
    kind: bpy.props.EnumProperty(name="Piece", items=_items, update=_kind_changed)
    width: bpy.props.FloatProperty(
        name="Width (mm)",
        default=600,
        min=1,
        soft_max=1200,
        max=5000,
        precision=0,
        step=1000,
        update=_width_changed,
    )
    index: bpy.props.IntProperty(default=-1)  # which of the pieces that stand there, -1 for a new one


def _as_text(self) -> str:
    return logic.write_list([(line.kind, line.width) for line in self.pieces])


def _from_text(self, text: str) -> None:
    if _Now.row is None or text == _as_text(self):
        return
    try:
        EditRow._take(logic.read_list(text, logic.can_stand_in(self.on_wall, self.above_fridge)))
        _Now.wrong = ""
    except logic.CabinetError as error:
        _Now.wrong = str(error)


class CabinetRowProps(bpy.types.PropertyGroup):
    text: bpy.props.StringProperty(
        name="As Text",
        description="The row in one line, such as Filler 150, Drawers 800, Oven 600. Type it, or copy it from one kitchen "
        "(Ctrl C) and paste it in the next (Ctrl V). The beginning of a name is enough",
        get=_as_text,
        set=_from_text,
        options={"SKIP_SAVE"},
    )
    pieces: bpy.props.CollectionProperty(type=CabinetRowPiece)
    on_wall: bpy.props.BoolProperty()
    above_fridge: bpy.props.BoolProperty()
    length: bpy.props.FloatProperty(
        name="Length (mm)",
        description="Of the whole run. What the pieces leave of it becomes a filler",
        min=1,
        precision=0,
    )
    rest_to: bpy.props.EnumProperty(
        name="What Is Left",
        items=[
            ("LEFT", "Filler to the Left", "What is left becomes a filler at the left end, or goes to the one there"),
            (
                "RIGHT",
                "Filler to the Right",
                "What is left becomes a filler at the right end, or goes to the one there",
            ),
        ],
        default="RIGHT",
    )
    worktop: bpy.props.BoolProperty(
        name="Worktop", description="Over the low pieces, with holes for the bowls of a sink"
    )


def props() -> CabinetRowProps:
    return bpy.context.window_manager.fork_cabinet_row


def start(found: row.Row, pieces: list[Piece], settings: dict, worktop: bool, high: bool = False) -> None:
    """Fill the window with a row. high: it hangs where cabinets over a fridge do."""
    _Now.row, _Now.settings, _Now.wrong = found, settings, ""
    p = props()
    p.on_wall, p.worktop = found.on_wall, worktop
    p.above_fridge = found.on_wall and (high or any(piece.kind == "ABOVE_FRIDGE" for piece in pieces))
    p.pieces.clear()
    for i, piece in enumerate(pieces):
        line = p.pieces.add()
        line.kind, line.width = piece.kind, piece.width
        line.index = i if piece.element is not None else -1
    p.length = round(sum(piece.width for piece in pieces), 1)
    first = bool(pieces) and pieces[0].kind.startswith("FILLER") and not pieces[-1].kind.startswith("FILLER")
    p.rest_to = "LEFT" if first else "RIGHT"


def listed() -> list[Piece]:
    """The pieces as the window says, each with the element it was read from."""
    out = []
    for line in props().pieces:
        piece = Piece(line.kind, round(line.width, 1))
        if 0 <= line.index < len(_Now.row.pieces):
            row.take_over(_Now.row.pieces[line.index], piece, _Now.row.on_wall)
        out.append(piece)
    return out


def total() -> float:
    return sum(line.width for line in props().pieces)


def problem() -> str:
    """What has to be corrected first, empty when it can be built."""
    p = props()
    try:
        pieces = logic.fill(listed(), p.length, p.rest_to == "LEFT")
        row.sizes(pieces, _Now.settings, p.on_wall)
        row.check(pieces)
    except logic.CabinetError as error:
        return str(error)
    return ""


class EditPieces(bpy.types.Operator):
    bl_idname = "bim.fork_cabinets_row_piece"
    bl_label = "Edit the List"
    bl_options = {"INTERNAL"}

    what: bpy.props.EnumProperty(items=[(k, k, "") for k in ("ADD", "DUPLICATE", "REMOVE", "UP", "DOWN", "FIT")])
    index: bpy.props.IntProperty()

    @classmethod
    def description(cls, context, properties):
        return {
            "ADD": "Add a piece to the right of this one",
            "DUPLICATE": "Duplicate the piece: one more like it, to the right of it",
            "REMOVE": "Remove the piece",
            "UP": "Move the piece one place to the left",
            "DOWN": "Move the piece one place to the right",
            "FIT": "Make the run as long as its pieces",
        }[properties.what]

    def execute(self, context):
        _Now.wrong = ""
        p = props()
        pieces = p.pieces
        if self.what == "FIT":
            p.length = total()
        elif self.what == "ADD":
            line = pieces.add()
            line.kind = "WALL" if p.on_wall else "DRAWERS"
            left = p.length - total() + line.width  # the widest usual one that there is room for
            line.width = next((w for w in (600, 400, 300, 200) if w <= left + 0.5), 600)
            pieces.move(len(pieces) - 1, min(self.index + 1, len(pieces) - 1))
        elif 0 <= self.index < len(pieces):
            if self.what == "DUPLICATE":
                line = pieces.add()
                line.kind, width = pieces[self.index].kind, pieces[self.index].width
                line.width = width  # after the kind, which can change it
                pieces.move(len(pieces) - 1, self.index + 1)
            elif self.what == "REMOVE":
                pieces.remove(self.index)
            else:
                to = self.index + (1 if self.what == "DOWN" else -1)
                if 0 <= to < len(pieces):
                    pieces.move(self.index, to)
        return {"FINISHED"}


class PieceWidth(bpy.types.Operator):
    bl_idname = "bim.fork_cabinets_row_width"
    bl_label = "Width"
    bl_description = "The widths cabinets are bought in. Any other can be typed"
    bl_options = {"INTERNAL"}

    width: bpy.props.EnumProperty(items=[(str(w), f"{w} mm", "") for w in logic.WIDTHS])
    index: bpy.props.IntProperty()

    def execute(self, context):
        if 0 <= self.index < len(props().pieces):
            props().pieces[self.index].width = float(self.width)
        return {"FINISHED"}


def _asked(context):
    """The element the window is opened on: the active one, or the first of the selected."""
    for obj in (context.active_object if context.selected_objects else None, *context.selected_objects):
        element = tool.Ifc.get_entity(obj) if obj is not None else None
        if row.is_in_a_row(element):
            return element
    return None


class EditRow(bpy.types.Operator, tool.Ifc.Operator):
    bl_idname = "bim.fork_cabinets_row"
    bl_label = "Edit Row"
    bl_description = (
        "The row this cabinet stands in as a list, from left to right: change kinds and widths, add, remove and move "
        "pieces. What is not changed stays the same"
    )
    bl_options = {"UNDO"}  # no panel to adjust it afterwards: the window is opened again instead

    pieces: bpy.props.StringProperty(
        name="Pieces",
        description="The list as text, such as FILLER 150, DRAWERS 800, SINK_BOWLS 800: then no window opens",
        options={"HIDDEN", "SKIP_SAVE"},
    )
    length: bpy.props.FloatProperty(name="Length (mm)", options={"HIDDEN", "SKIP_SAVE"})  # 0: as it is
    new: bpy.props.BoolProperty(options={"HIDDEN", "SKIP_SAVE"})  # the run that was drawn just now

    @classmethod
    def poll(cls, context):
        return tool.Ifc.get() is not None and context.mode == "OBJECT"

    def _read(self, context) -> bool:
        element = _asked(context)
        found = row.read(element) if element is not None else None
        if found is None:
            self.report({"ERROR"}, "Select a cabinet, a filler or a worktop of the row first")
            return False
        from bonsai.bim.module.block import guard

        if guard.is_protected(tool.Ifc.get_object(element)):  # the other copies would not follow
            self.report({"ERROR"}, "The row is part of a copy of a block. Open the block first (Tab)")
            return False
        settings = context.window_manager.fork_cabinets.to_settings()
        start(found, found.pieces, settings, bool(found.tops))
        return True

    def invoke(self, context, event):
        if not self.new and not self._read(context):
            return {"CANCELLED"}
        _Now.wrong = ""
        title = "New Row of Cabinets" if self.new else "Edit Row"
        return context.window_manager.invoke_props_dialog(self, width=520, title=title, confirm_text="Build the Row")

    def check(self, context):
        show_preview()
        return True

    def cancel(self, context):
        preview.hide()

    def draw(self, context):
        p, layout = props(), self.layout
        head = layout.row()
        head.prop(p, "length")
        if not p.on_wall:
            head.prop(p, "worktop")
        box = layout.box().column()
        box.label(text="From left to right, as you see them from the room")
        for i, line in enumerate(p.pieces):
            cells = box.row(align=True)
            cells.prop(line, "kind", text="")
            cell = cells.row(align=True)
            cell.ui_units_x = 5
            cell.prop(line, "width", text="")
            cells.operator_menu_enum(PieceWidth.bl_idname, "width", text="", icon="DOWNARROW_HLT").index = i
            for what, icon, on in (
                ("UP", "TRIA_UP", i > 0),
                ("DOWN", "TRIA_DOWN", i < len(p.pieces) - 1),
                ("ADD", "ADD", True),
                ("DUPLICATE", "DUPLICATE", True),
                ("REMOVE", "X", len(p.pieces) > 1),
            ):
                cell = cells.row(align=True)
                cell.enabled = on
                op = cell.operator(EditPieces.bl_idname, text="", icon=icon)
                op.what, op.index = what, i
        layout.prop(p, "text")
        if _Now.wrong:
            layout.label(text=_Now.wrong, icon="ERROR")
        left = p.length - total()
        foot = box.row()
        foot.label(text=f"{total():.0f} of {p.length:.0f} mm")
        if left >= logic.SMALLEST_FILLER:
            foot.label(text=f"{left:.0f} mm left")
            foot.prop(p, "rest_to", text="")
            foot.operator(EditPieces.bl_idname, text="End It Here").what = "FIT"
        elif left < -0.5:
            foot.operator(EditPieces.bl_idname, text=f"Make the Run {-left:.0f} mm Longer").what = "FIT"
        if text := problem():
            layout.label(text=text, icon="ERROR")

    def _execute(self, context):
        preview.hide()
        if self.pieces:
            if not self.new and not self._read(context):
                return {"CANCELLED"}
            try:
                self._take(logic.read_list(self.pieces))
            except logic.CabinetError as error:
                self.report({"ERROR"}, str(error))
                return {"CANCELLED"}
        elif _Now.row is None or not len(props().pieces):
            self.report({"ERROR"}, "Select a cabinet of the row first")
            return {"CANCELLED"}
        elif _Now.wrong:  # Enter right after a text that could not be read: not the row that was there before
            self.report({"ERROR"}, f"{_Now.wrong} Nothing was built")
            if self.new:
                open_soon()
            return {"CANCELLED"}
        p = props()
        if self.length:
            p.length = self.length
        try:
            pieces = logic.fill(listed(), p.length, p.rest_to == "LEFT")
            elements = row.write(_Now.row, pieces, _Now.settings, p.worktop)
        except logic.CabinetError as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        finally:
            _Now.row = None  # its elements can be gone after an undo
        select(context, elements if self.new else elements[:1])
        self.report({"INFO"}, f"{len(pieces)} pieces, {p.length:.0f} mm")
        return {"FINISHED"}

    @staticmethod
    def _take(wanted: list[tuple[str, float]]) -> None:
        """Put a list that was given as text in the window."""
        p, found = props(), _Now.row
        for kind, _ in wanted:
            if kind not in logic.can_stand_in(p.on_wall, p.above_fridge):
                raise logic.CabinetError(f"{logic.name_of(kind)} does not belong in this row.")
        numbers = {id(piece.element): i for i, piece in enumerate(found.pieces)}
        pieces = row.matched(found, wanted)
        p.pieces.clear()
        for piece in pieces:
            line = p.pieces.add()
            line.kind, line.width = piece.kind, piece.width
            line.index = numbers[id(piece.element)] if piece.element is not None else -1


def select(context, elements: list) -> None:
    for obj in context.selected_objects:
        obj.select_set(False)
    for element in elements:
        obj = tool.Ifc.get_object(element)
        if obj is not None and context.view_layer.objects.get(obj.name):
            obj.select_set(True)
            context.view_layer.objects.active = obj


# --- a run that is being drawn ---


def begin(run: str, start_point, finish, room_on_right: bool, settings: dict) -> None:
    """The run between two points, not built yet: the list begins as the run would be filled by itself."""
    kind = settings.get("kind") or logic.RUNS[run][4]
    underside = settings.get("underside", logic.RUNS[run][1])
    matrix, length = builder.matrix_of(start_point, finish, room_on_right)
    widths, filler = logic.split(length, settings.get("module", logic.MODULES[0]))
    logic.boxes(kind, min(widths), settings["depth"], settings["height"], settings.get("plinth", logic.PLINTH))
    pieces = [
        Piece(kind, w, settings["depth"], settings["height"], settings.get("plinth", logic.PLINTH)) for w in widths
    ]
    to_the_left = settings["filler_at_start"] == room_on_right
    if filler:
        name = "FILLER_TALL" if run in ("TALL", "WARDROBE") else "FILLER"
        new = Piece(name, filler, settings["depth"], settings["height"])
        pieces = [new, *pieces] if to_the_left else [*pieces, new]
    matrix.translation.z += underside / 1000
    found = row.Row(matrix, run == "WALL", [], container=tool.Root.get_default_container())
    high = underside >= logic.USUAL["ABOVE_FRIDGE"][0] - 100
    start(found, pieces, {**settings, "run": run}, run == "BASE" and settings["worktop"], high)
    props().length = round(length, 1)
    props().rest_to = "LEFT" if to_the_left else "RIGHT"


def show_preview() -> None:
    """Where the pieces of a new row will stand, while the window is open."""
    found = _Now.row
    if found is None or found.pieces:
        return
    settings, x, joints = _Now.settings, 0.0, []
    for line in props().pieces:
        x += line.width / 1000
        joints.append(x)
    a = found.matrix.translation.copy()
    along = found.matrix.to_3x3().col[0].normalized()
    b = a + along * (props().length / 1000)
    room = -found.matrix.to_3x3().col[1].normalized()
    inside = [j for j in joints if j < props().length / 1000 - 0.001]
    preview.show(a, b, room, settings["depth"] / 1000, 0.0, settings["height"] / 1000, inside)


def open_soon() -> None:
    """The window for the run that was begun, when the tool that drew it is out of the way."""
    window = bpy.context.window
    area = bpy.context.area
    region = next((r for r in area.regions if r.type == "WINDOW"), None) if area else None

    def run():
        if _Now.row is None or region is None:
            return None
        try:
            with bpy.context.temp_override(window=window, area=area, region=region):
                show_preview()
                bpy.ops.bim.fork_cabinets_row("INVOKE_DEFAULT", new=True)
        except Exception:  # the window or the 3D view was closed meanwhile
            preview.hide()
            raise
        return None

    bpy.app.timers.register(run, first_interval=0.01)
