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
"""What a covering covers, when things are copied.

A floor finish covers its room and a wall finish its wall (IfcRelCoversSpaces, IfcRelCoversBldgElements). A plain copy
keeps the relationships of its original: the floor of the copied room lay in the first room too, and the copied room had
both floors. Here a copy gets what its original has, among the copies.
"""

from __future__ import annotations

from collections.abc import Mapping

import ifcopenshell
import ifcopenshell.api.owner
import ifcopenshell.guid

# In each: attribute 4 is the room or the wall (named differently in IFC2X3), then RelatedCoverings
KINDS = ("IfcRelCoversSpaces", "IfcRelCoversBldgElements")
Element = ifcopenshell.entity_instance


def _rels(element: Element) -> dict[str, list[Element]]:
    """The covering relationships an element is in, by kind."""
    found: dict[str, list[Element]] = {}
    for rel in element.file.get_inverse(element):
        if rel.is_a() in KINDS:
            found.setdefault(rel.is_a(), []).append(rel)
    return found


def _hosts(covering: Element) -> set[tuple[str, Element]]:
    """(kind, what it covers)"""
    return {(kind, rel[4]) for kind, rels in _rels(covering).items() for rel in rels if rel[4] and rel[4] != covering}


def _let_go(covering: Element, kind: str, host: Element) -> None:
    file = covering.file
    for rel in _rels(covering).get(kind, ()):
        if rel[4] != host:
            continue
        if rest := [c for c in rel.RelatedCoverings if c != covering]:
            rel.RelatedCoverings = rest
        else:
            history = rel.OwnerHistory
            file.remove(rel)
            if history is not None and not file.get_total_inverses(history):
                file.remove(history)


def _cover(covering: Element, kind: str, host: Element) -> None:
    file = covering.file
    for rel in _rels(host).get(kind, ()):
        if rel[4] == host:
            rel.RelatedCoverings = [*(rel.RelatedCoverings or ()), covering]
            return
    history = ifcopenshell.api.owner.create_owner_history(file)  # mandatory in IFC2X3, else None
    rel = file.create_entity(kind, GlobalId=ifcopenshell.guid.new(), OwnerHistory=history, RelatedCoverings=[covering])
    rel[4] = host


def follow(source: Mapping[object, Element], target: Mapping[object, Element], alone: bool = True) -> int:
    """source and target: element by a key that is the same for an element and its copy. Each copied covering covers
    the copy of what its original covers. alone: a covering whose room or wall has no copy here covers nothing,
    otherwise it keeps what it had. Returns how many were corrected."""
    key_of = {element: key for key, element in source.items()}
    copies = {target[key] for key in source if key in target and target[key] != source[key]}
    changed = 0
    for key, covering in source.items():
        copy = target.get(key)
        if copy is None or copy == covering:
            continue
        if not covering.is_a("IfcCovering"):
            for rels in _rels(copy).values():  # the original's floor is not in the copied room
                for rel in rels:
                    for other in list(rel.RelatedCoverings or ()) if rel[4] == copy else ():
                        if other in key_of and other not in copies:
                            _let_go(other, rel.is_a(), copy)
                            changed += 1
            continue
        own = {(kind, host) for kind, host in _hosts(covering) if host not in copies}
        wanted = {(kind, target[key_of[host]]) for kind, host in own if key_of.get(host) in target}
        for kind, host in _hosts(copy) - wanted:
            if host in copies or ((kind, host) in own and (alone or key_of.get(host) in target)):
                _let_go(copy, kind, host)
                changed += 1
        for kind, host in wanted - _hosts(copy):
            _cover(copy, kind, host)
            changed += 1
        for kind, host in _hosts(covering) - own:
            _let_go(covering, kind, host)
            changed += 1
    return changed
