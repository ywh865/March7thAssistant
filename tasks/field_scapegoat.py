"""黄金替罪羊的已核对路线。每次移动后重新定位持火角色。"""

from dataclasses import dataclass
import time

import cv2
import numpy as np


@dataclass(frozen=True)
class Scapegoat:
    position: tuple[int, int]
    recorded: int
    door_open: bool


# 横向八格、下层右侧祭坛与左侧双层平台，适用于第一块落门盘面。
PLATFORMS = ((263, 224), (335, 224), (390, 224), (548, 224), (619, 224),
             (677, 224), (754, 295), (253, 366), (254, 438))
STEPS = ("d", "d", "d", "d", "d", "d", "d", "a")
POSITIONS = tuple((col, 0) for col in range(7)) + ((7, 1), (6, 1))


def read_scapegoat(image):
    if abs(image.width / image.height - 16 / 9) > .035:
        return None
    rgb = cv2.resize(np.asarray(image.convert("RGB")), (960, 540))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (12, 75, 70), (41, 255, 255))
    if any(cv2.countNonZero(gold[y - 2:y + 3, x - 5:x + 5]) < 24 for x, y in PLATFORMS):
        return None
    if cv2.countNonZero(gold[258:292, 629:685]) < 360:
        return None
    bright_gold = cv2.inRange(hsv, (12, 55, 143), (38, 220, 255))
    cream = cv2.inRange(hsv, (12, 27, 190), (38, 85, 255))
    candidates = []
    for col, row in POSITIONS:
        x = 231 + 71 * col
        y = 179 + 71 * row
        if (cv2.countNonZero(bright_gold[y:y + 35, x - 21:x + 22]) > 185
                and cv2.countNonZero(cream[y:y + 36, x - 21:x + 22]) > 48):
            candidates.append((col, row))
    if len(candidates) != 1:
        return None
    recorded = 0
    for x in (471, 500, 529):
        slot = hsv[74:89, x - 7:x + 7]
        glyph = cv2.countNonZero(cv2.inRange(slot, (12, 36, 133), (43, 255, 255)))
        if glyph >= 24:
            recorded += 1
        elif not 3 <= glyph <= 18:
            return None
    return Scapegoat(candidates[0], recorded, cv2.countNonZero(gold[222:227, 725:735]) < 10)


def run_scapegoat(observe, press, *, check, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + 35

    def wait_for(accepted):
        seen = None
        until = min(deadline, clock() + 4)
        while clock() < until:
            check()
            board = observe()
            if accepted(board):
                if board == seen:
                    return board
                seen = board
            else:
                seen = None
            sleep(.19)
        return None

    board = wait_for(lambda b: isinstance(b, Scapegoat) and b.position == POSITIONS[0]
                     and b.recorded == 0 and not b.door_open)
    if board is None:
        return False
    for index, key in enumerate(STEPS, 1):
        check()
        if clock() >= deadline or not press(board, key):
            return False
        position = POSITIONS[index]
        board = wait_for(lambda b: (index == len(STEPS) and b == "field") or
                         (isinstance(b, Scapegoat) and b.position == position
                          and b.recorded == min(3, index) and (index < 7 or b.door_open)))
        if board is None:
            return False
    return True
