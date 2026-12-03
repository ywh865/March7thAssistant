"""梦境迷钟「忧郁」盘面。用齿轮位置区分两段路线。"""

from dataclasses import dataclass
import time

import cv2
import numpy as np


@dataclass(frozen=True)
class Ticker:
    gear: str
    block: str


def read_ticker(image):
    if abs(image.width / image.height - 16 / 9) > .035:
        return None
    rgb = cv2.resize(np.asarray(image.convert("RGB")), (850, 478))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)

    def strength(mask, x, y, radius):
        box = mask[y - radius:y + radius + 1, x - radius:x + radius + 1]
        return cv2.countNonZero(box) / box.size

    blue = cv2.inRange(hsv, (103, 90, 131), (123, 232, 255))
    anchors = ((194, 380), (329, 348), (638, 193), (702, 240), (384, 323))
    if any(strength(blue, x, y, 4) < .55 for x, y in anchors):
        return None
    gold = cv2.inRange(hsv, (12, 70, 178), (34, 255, 255))
    silver = cv2.inRange(hsv, (0, 0, 165), (179, 53, 255))
    if strength(gold, 619, 160, 10) > .37:
        gear = "gold"
    elif strength(silver, 354, 312, 9) > .33:
        gear = "silver"
    else:
        return None
    near = strength(gold, 265, 320, 6) >= .48
    far = strength(gold, 361, 277, 6) >= .58
    if gear == "silver" and far:
        return Ticker(gear, "far")
    if near == far:
        return None
    return Ticker(gear, "near" if near else "far")


def run_ticker(observe, drag, *, check, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + 28

    def wait_for(accept):
        previous = None
        until = min(deadline, clock() + 6)
        while clock() < until:
            check()
            frame = observe()
            if accept(frame):
                if frame == previous:
                    return frame
                previous = frame
            else:
                previous = None
            sleep(.24)
        return None

    board = wait_for(lambda frame: isinstance(frame, Ticker))
    if board is None:
        return False
    if board.gear == "silver":
        if board.block == "far" and not drag(board, (309, 291), (260, 322)):
            return False
        board = wait_for(lambda frame: frame == Ticker("gold", "near"))
        if board is None:
            return False
    if board.block == "near":
        check()
        if not drag(board, (260, 322), (310, 291)):
            return False
        board = wait_for(lambda frame: frame == Ticker("gold", "far"))
        if board is None:
            return False
    check()
    if not drag(board, (339, 42), (388, 71)):
        return False
    return wait_for(lambda frame: frame == "field") == "field"
