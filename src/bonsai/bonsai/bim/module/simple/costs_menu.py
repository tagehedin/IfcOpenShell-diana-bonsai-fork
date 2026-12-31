# Bonsai - OpenBIM Blender Add-on
# Copyright (C) 2026 diana-bonsai-fork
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
"""The bar of Cost Estimation: what the building costs, the price list, and the table in Excel. What it says stands in
the window at the right (answers.py)."""

import bpy

from . import answers, menus, modes
from .analysis_menu import PAGE
from .menus import Tile

MODE = "COSTS"
SUM = [[(18, 6), (18, 4), (6, 4), (13, 12), (6, 20), (18, 20), (18, 18)]]
LIST = [[(4, 4), (20, 4), (20, 20), (4, 20), (4, 4)], [(7, 9), (13, 9)], [(16, 9), (17, 9)], [(7, 13), (13, 13)], [(16, 13), (17, 13)], [(7, 17), (13, 17)], [(16, 17), (17, 17)]]  # fmt: skip
TABLE = [[(3, 4), (21, 4), (21, 20), (3, 20), (3, 4)], [(3, 9), (21, 9)], [(9, 4), (9, 20)], [(15, 4), (15, 20)], [(3, 14.5), (21, 14.5)]]  # fmt: skip
BAR = (
    ("COST", "Work Out", SUM),
    ("PRICES", "Price List", LIST),
    ("EXCEL", "Excel", TABLE),
    ("REPORT", "Report", PAGE),
    ("PANELS", "Panels", [[(3, 5), (21, 5), (21, 19), (3, 19), (3, 5)], [(9, 5), (9, 19)], [(5, 9), (7, 9)], [(5, 12), (7, 12)]]),
)  # fmt: skip
OPERATORS = {"PRICES": "fork_cost_estimate_prices", "EXCEL": "fork_cost_estimate_excel"}


def at_first() -> str:
    answers._shown.setdefault(MODE, "COST")
    return ""


def shows(context, key: str) -> bool:
    return key == "COST" and answers.kind_of(MODE) == key and answers.answer.current(key) is not None


def ready(context, key: str) -> bool:
    if key in ("PANELS", "PRICES"):
        return True
    if key == "COST":
        return answers.is_built(key)
    return answers.answer.current("COST") is not None


def press(context, key: str, operator) -> None:
    if key == "PANELS":
        modes.toggle_panels(context.window, MODE)
    elif key == "COST":
        if answers.is_built(key):
            answers.press_bar(context, MODE, key, operator)
        else:
            menus.not_built(context, operator)
    elif key != "PRICES" and not ready(context, key):
        operator.report({"INFO"}, "Press Work Out first")
    elif key == "REPORT":
        bpy.ops.bim.fork_answer_report("EXEC_DEFAULT", kind="COST")
    else:
        getattr(bpy.ops.bim, OPERATORS[key])("INVOKE_DEFAULT")


def tiles(context, key: str) -> list[Tile]:
    return []


def strip(context) -> list[Tile]:
    return answers.strip(context, MODE)
