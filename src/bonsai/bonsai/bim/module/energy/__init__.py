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
"""Energy: U-values, the mean U-value of the envelope and the energy of a year, from the model (fork, 2026-12-31).

thermal.py: the arithmetic. constructions.py, materials.csv: U-values from layers. envelope.py: what encloses the warm part.
glass.py: what the windows have to be. window_values.py: U, g and LT typed on their types. rules/: what a country asks for. work.py: the answer. read.py: the model and its links. operator.py: the press.
card(element) says what the card of one element shows. An early estimate for the architect, never proof for a permit."""

from bonsai.bim.module.energy import operator, window_values
from bonsai.bim.module.energy.read import card as card

classes = (operator.Energy, window_values.WindowValues)


def register():
    pass


def unregister():
    pass
