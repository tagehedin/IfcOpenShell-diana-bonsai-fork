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

"""Makes the measured place of a head into a calm movement. Four steps, each against its own kind of unrest:

- the middle one of the last few measurements: a single bad picture does nothing;
- the slower the head moves the more it is evened out (the One Euro filter of Casiez, Roussel and Vogel, 2012), and a
  little slack, so that a head that is still gives a view that is still;
- once the head has been nearly still for a moment nothing moves at all, until it has gone farther than `hold`;
- a damped spring between the pictures of the camera and those of the screen: speed never changes in a jerk."""

import math

MOMENT = 0.6  # seconds of being nearly still before it stops


class Calm:
    def __init__(self, value: float, slack: float, quick: float, still: float = 0.7, many: int = 3):
        """`slack`: movements smaller than this are not followed. `quick`: a speed, per second, that is a real
        movement. `still`: how fast the rest is followed (Hz). `many`: how many measurements the middle one is taken of."""
        self.slack, self.quick, self.still, self.many = slack, quick, still, many
        self.start(value)

    def start(self, value: float) -> None:
        self.last = [value] * self.many
        self.even = self.goal = self.value = value
        self.pace = self.speed = 0.0
        self.when = None
        self.resting, self.about, self.since = False, value, 0.0  # nearly still about this, since then

    def measured(self, value: float, now: float, hold: float = 0.0) -> None:
        self.last = [*self.last[1:], value]
        value = sorted(self.last)[self.many // 2]
        passed = 1 / 30 if self.when is None else max(now - self.when, 1 / 120)
        self.when = now
        pace = (value - self.even) / passed
        self.pace += (pace - self.pace) * _share(1.0, passed)
        self.even += (value - self.even) * _share(self.still + 2.5 * abs(self.pace) / self.quick, passed)
        if self.resting and abs(self.even - self.goal) <= hold:
            return
        if self.resting or abs(self.even - self.about) > hold * 0.4:
            self.resting, self.about, self.since = False, self.even, now
        elif hold and now - self.since > MOMENT:
            self.resting = True
        self.goal = max(self.even - self.slack, min(self.even + self.slack, self.goal))

    def rest(self, value: float) -> None:
        """Nothing is measured: go to this, calmly."""
        self.last = [value] * self.many
        self.even = self.goal = value
        self.pace, self.when, self.resting = 0.0, None, False

    def step(self, passed: float, time: float) -> float:
        """Towards the goal, which is reached in about `time` seconds."""
        pull = 2 / max(time, 0.01)
        fade = math.exp(-pull * passed)
        away = self.value - self.goal
        push = (self.speed + pull * away) * passed
        self.speed = (self.speed - pull * push) * fade
        self.value = self.goal + (away + push) * fade
        return self.value


def _share(turns: float, passed: float) -> float:
    """Of the way to a new value, for a low-pass filter with this cut-off (Hz)."""
    return 1 - math.exp(-2 * math.pi * turns * passed)
