# Bonsai - OpenBIM Blender Add-on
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


"""The bar of Links, as in the other modes: linking and reloading on the bar, and on the line above it what can be done
with the links that are chosen in the list (links.py)."""

import bonsai.tool as tool

from . import links, menus
from .menus import Tile

MODE = links.MODE
EYE = [[(2, 12), (7, 7), (12, 5), (17, 7), (22, 12), (17, 17), (12, 19), (7, 17), (2, 12)], [(12, 9), (15, 12), (12, 15), (9, 12), (12, 9)]]  # fmt: skip
ROUND = [
    [(19, 8), (15, 5), (10, 5), (6, 8), (5, 12), (6, 16), (10, 19), (15, 19), (19, 16)],
    [(19, 3), (19, 8), (14, 8)],
]
BAR = (
    ("link", "Link IFC", [[(4, 4), (13, 4), (13, 13), (4, 13), (4, 4)], [(17, 13), (17, 21)], [(13, 17), (21, 17)]]),
    ("latest", "Reload Latest", [*ROUND, [(12, 9), (12, 13), (15, 13)]]),
    ("all", "Reload All", ROUND),
    ("load_all", "Load All", [[(12, 4), (12, 15)], [(7, 10), (12, 15), (17, 10)], [(4, 16), (4, 20), (20, 20), (20, 16)]]),
    ("STOREYS", "Storeys", [[(4, 6), (20, 6)], [(4, 12), (20, 12)], [(4, 18), (20, 18)]]),
    ("LOOK", "How It Shows", EYE),
    ("PANELS", "Panels", [[(3, 5), (21, 5), (21, 19), (3, 19), (3, 5)], [(9, 5), (9, 19)], [(5, 9), (7, 9)], [(5, 12), (7, 12)]]),
)  # fmt: skip


def _do(what: str, *rest):
    return lambda context, operator: links.press(context, what, list(rest), False, operator)


def _chosen() -> list:
    found = links.props().links
    return [found[i] for i in links.chosen()]


def _stale() -> int:
    from bonsai.bim.module.project import operator

    return sum(link.filepath in operator._stale_link_paths for link in links.props().links)


def _handle(chosen: list):
    """The one that is chosen, when it is loaded."""
    return tool.Project.get_link_empty_handle(chosen[0]) if len(chosen) == 1 and chosen[0].is_loaded else None


def tiles(context, key: str) -> list[Tile]:
    from bonsai.bim.module.project import link_storeys

    chosen = _chosen()
    if key == "STOREYS":
        if not (handle := _handle(chosen)):
            return []
        hidden = link_storeys.hidden(handle)
        return [Tile(n, _do("storey", n), "", n not in hidden) for n in links.storeys_of(links.chosen()[0])]
    if key == "LOOK":
        return [
            Tile(name, _do("switch", prop), "", all(getattr(link, prop) for link in chosen))
            for prop, name, _about, _op, _more in links.SWITCHES
        ]
    return []


def about_tile(key: str, index: int) -> str:
    return links.SWITCHES[index][2] if key == "LOOK" else links.ABOUT["storey"] if key == "STOREYS" else ""


def urgent(key: str) -> bool:
    """There is something to do here now."""
    return key == "latest" and _stale() > 0 or key == "link" and not links.props().links


def ready(context, key: str) -> bool:
    found = links.props().links
    if key in ("link", "PANELS"):
        return True
    if key == "latest":
        return _stale() > 0
    if key == "all":
        return bool(found)
    if key == "load_all":
        return any(not link.is_loaded for link in found)
    chosen = _chosen()
    if key == "STOREYS":
        return _handle(chosen) is not None and bool(links.storeys_of(links.chosen()[0]))
    return bool(chosen) and all(link.is_loaded for link in chosen)


def strip(context) -> list[Tile]:
    chosen, about = _chosen(), links.ABOUT
    if not chosen:
        return []
    one, loaded = chosen[0] if len(chosen) == 1 else None, all(link.is_loaded for link in chosen)

    def tile(what: str, name: str, on: bool = False) -> Tile:
        return Tile(name, _do(what), about[what], on)

    if one:
        where = {
            "FULL_COMPATIBLE": "It has the same coordinate system as this project",
            "NOT_COMPATIBLE": "It has another coordinate system than this project",
        }.get(one.georeferenced, "It has no coordinate system")
        moved = ", and has been moved" if one.has_transformation else ""
        name = links.names()[links.chosen()[0]]
        out = [
            Tile(name if len(name) < 34 else f"{name[:32]}...", _do("select") if loaded else _do("load"), where + moved)
        ]
    else:
        out = [Tile(f"{len(chosen)} links", _do("select"), "What you press here is done with all of them")]
    if one and one.is_editing:
        return [*out, tile("keep", "Keep This Place", True), tile("back", "Put It Back")]
    out.append(tile("reload", "Reload"))
    if one:
        out.append(tile("from", "Reload From..."))
    if loaded:
        out += [tile("move", "Move")] if one else []
        out.append(tile("select", "Select"))
        out += [tile("find", "Find Object...")] if one else []
    out.append(tile("unload", "Unload") if loaded else tile("load", "Load", True))
    out.append(tile("remove", "Remove..."))
    return out


def press(context, key: str, operator) -> None:
    if key in ("STOREYS", "LOOK"):
        if ready(context, key):
            menus.show(MODE, key)
        elif key == "STOREYS" and len(_chosen()) == 1 and _handle(_chosen()):
            operator.report({"INFO"}, "This model has no storeys")
        else:
            operator.report({"INFO"}, "Choose a link that is loaded in the list first")
    elif not ready(context, key):
        said = {"latest": "Every link shows its newest file", "load_all": "Every link is loaded"}
        operator.report({"INFO"}, said.get(key, "There are no links yet. Link IFC adds one"))
    else:
        links.press(context, key.lower(), [], False, operator)
