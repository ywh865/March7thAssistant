"""读取引航罗盘的三环方向，按实测联动关系求解。"""

from collections import deque
from dataclasses import dataclass
from functools import lru_cache
import time

import cv2
import numpy as np


ALIGNED = (3, 3, 3)


@dataclass(frozen=True)
class CompassReading:
    rings: tuple[int, int, int]
    selection: int


@lru_cache(maxsize=1)
def _ring_sectors():
    y, x = np.ogrid[-164:165, -165:166]
    radius = np.hypot(x, y)
    angle = np.degrees(np.arctan2(y, x))
    sectors = tuple(abs((angle - 60 * i + 180) % 360 - 180) < 9 for i in range(6))
    return tuple(tuple((radius >= lo) & (radius <= hi) & sector for sector in sectors)
                 for lo, hi in ((23, 75), (78, 116), (121, 155)))


def read_compass(image):
    """只接受六个刻度单一命中，左侧对齐的天轴应亮起青色。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    hue, saturation, value = np.moveaxis(hsv[70:399, 315:646], 2, 0)
    orange = (hue >= 7) & (hue <= 29) & (saturation >= 155) & (value >= 200)
    cyan = (hue >= 78) & (hue <= 101) & (saturation >= 100) & (value >= 170)
    rings = []
    for ring in _ring_sectors():
        scores = [int(np.count_nonzero(mask & (cyan if i == 3 else orange))) for i, mask in enumerate(ring)]
        strongest, runner_up = sorted(scores, reverse=True)[:2]
        if strongest < 100 or runner_up * 2 >= strongest:
            return None
        rings.append(scores.index(strongest))
    selected = 0
    for i, x in enumerate((455, 480, 505)):
        h, s, v = np.moveaxis(hsv[471:477, x - 3:x + 3], 2, 0)
        lit = (h >= 8) & (h <= 34) & (s >= 42) & (v >= 130)
        if np.count_nonzero(lit) >= 16:
            selected |= 1 << i
    return CompassReading(tuple(rings), selected) if selected else None


def _rotate(rings, delta):
    return tuple((angle + change) % 6 for angle, change in zip(rings, delta))


def compass_plan(rings, rotations):
    """三环共 216 个盘面。按实际观察到的旋转量寻找最少的旋转次数。"""
    queue = deque([(rings, ())])
    visited = {rings}
    while queue:
        current, actions = queue.popleft()
        if current == ALIGNED:
            return actions
        for selection, delta in rotations.items():
            next_angles = _rotate(current, delta)
            if next_angles not in visited:
                visited.add(next_angles)
                queue.append((next_angles, (*actions, selection)))
    return None


def run_compass(observe, press, *, check, clock=time.monotonic, sleep=time.sleep):
    """每次切换和旋转都须观察回执；离开盘面后由寻宝任务单独核对开箱。"""
    deadline = clock() + 45

    def settled(accept):
        seen = None
        until = min(deadline, clock() + 4)
        while clock() < until:
            check()
            reading = observe()
            if reading is not None and accept(reading):
                if reading == seen:
                    return reading
                seen = reading
            else:
                seen = None
            sleep(.25)
        return None

    def change(action, current):
        check()
        if clock() >= deadline or not press(action, current):
            return None
        return settled(lambda reading: reading != current)

    current = settled(lambda _: True)
    rotations = {}
    plan = None
    while isinstance(current, CompassReading) and current.selection not in rotations and len(rotations) < 3:
        if current.rings == ALIGNED:
            return True
        after = change("rotate", current)
        if after == "field":
            return True
        if not isinstance(after, CompassReading) or after.selection != current.selection or after.rings == current.rings:
            return False
        rotations[current.selection] = tuple((b - a) % 6 for a, b in zip(current.rings, after.rings))
        current = after
        plan = compass_plan(current.rings, rotations)
        if plan is not None or len(rotations) == 3:
            break
        following = change("switch", current)
        if not isinstance(following, CompassReading) or following.rings != current.rings:
            return False
        current = following

    if plan is None:
        return current == "field"
    for selection in plan:
        for _ in range(3):
            if current.selection == selection:
                break
            following = change("switch", current)
            if not isinstance(following, CompassReading) or following.rings != current.rings:
                return False
            current = following
        if current.selection != selection:
            return False
        expected = _rotate(current.rings, rotations[selection])
        after = change("rotate", current)
        if after == "field":
            return expected == ALIGNED
        if not isinstance(after, CompassReading) or after.selection != selection or after.rings != expected:
            return False
        current = after
    return current.rings == ALIGNED
