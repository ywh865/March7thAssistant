"""丹鼎司机巧鸟的三轴兆算玉璃。每次输入都核对棋子和选中轴。"""

from collections import deque
from dataclasses import dataclass, field
import math
import time

import cv2
import numpy as np


# 横向单位为半格高的 √3 倍。六个邻格从正上方顺时针排列。
NEIGHBORS = ((0, -2), (1, -1), (1, 1), (0, 2), (-1, 1), (-1, -1))
AXES = ((0, 0), (0, 2), (1, 1))
GOAL = ((0, 0), (-1, 3), (1, 3))


def _ring(axis):
    return tuple((axis[0] + dx, axis[1] + dy) for dx, dy in NEIGHBORS)


CELLS = sorted(set(AXES).union(*map(_ring, AXES)))


@dataclass(frozen=True)
class JadeBoard:
    pieces: tuple
    selected: tuple
    # 点击用的坐标允许连续截图之间出现少量像素偏差。
    centers: dict = field(compare=False, repr=False)


def rotate(pieces, axis, direction):
    ring = _ring(axis)
    moved = [ring[(ring.index(p) + direction) % 6] if p in ring else p for p in pieces]
    return moved[0], *sorted(moved[1:])


def jade_plan(pieces):
    queue = deque([(pieces, ())])
    visited = {pieces}
    while queue:
        state, actions = queue.popleft()
        if state == GOAL:
            return actions
        for axis in AXES:
            for direction in (-1, 1):
                following = rotate(state, axis, direction)
                if following not in visited:
                    visited.add(following)
                    queue.append((following, (*actions, (axis, direction))))
    return None


def _selection_geometry(hsv):
    gold = cv2.inRange(hsv, (12, 65, 160), (37, 255, 255))
    gold = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(gold, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    cells = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if 60 <= w <= 160 and 0.82 < h / w < .94 and .65 < cv2.contourArea(contour) / (w*h) < .84:
            cells.append((x + w/2, y + h/2, w))
    if not 3 <= len(cells) <= 15:
        return
    best = None
    for x, y, w in cells:
        pitch = w * .956
        dx, dy = pitch * math.sqrt(3) / 2, pitch / 2
        for a, b in NEIGHBORS:
            cx, cy = x - a*dx, y - b*dy
            matched = []
            for u, v in NEIGHBORS:
                hits = [(px-u*dx, py-v*dy) for px, py, width in cells
                        if abs(width-w) < w*.06 and abs(px-cx-u*dx) < 6 and abs(py-cy-v*dy) < 6]
                if len(hits) == 1:
                    matched.append(hits[0])
            if len(matched) >= 3 and (best is None or len(matched) > best[0]):
                center = np.median(matched, axis=0)
                best = len(matched), center, dx, dy
    return best[1:] if best else None


def _read_layout(hsv, center, dx, dy, selected):
    cells = {p: (round(center[0] + (p[0]-selected[0])*dx),
                 round(center[1] + (p[1]-selected[1])*dy)) for p in CELLS}
    symbols = []
    for p, (x, y) in cells.items():
        r = round(dy*.72)
        if x-r < 0 or y-r < 0 or x+r >= hsv.shape[1] or y+r >= hsv.shape[0]:
            return None
        tile = hsv[y-r:y+r+1, x-r:x+r+1]
        green = cv2.inRange(tile, (55, 75, 55), (98, 255, 255))
        if (cv2.countNonZero(green) / green.size > .44) != (p in AXES):
            return None
        inner = round(dy*.29)
        glyph = hsv[y-inner:y+inner+1, x-inner:x+inner+1]
        bright = cv2.countNonZero(cv2.inRange(glyph, (78, 130, 135), (100, 255, 255))) / glyph[:,:,0].size
        base = cv2.countNonZero(cv2.inRange(glyph, (15, 20, 75), (48, 255, 205))) / glyph[:,:,0].size
        if bright < .18:
            if (base > .20) != (p in GOAL):
                return None
            continue
        # 另两枚同样的字符在中央有一条深色竖笔；S 在这里仅有横笔。
        stroke = hsv[y-round(dy*.19):y+round(dy*.19)+1, x-round(dy*.10):x+round(dy*.10)+1, 2]
        strength = np.min(np.mean(stroke, axis=0))
        symbols.append((p, strength))
    if len(symbols) != 3:
        return None
    symbols.sort(key=lambda pair: pair[1])
    if symbols[2][1] - symbols[1][1] < 22:
        return None
    pieces = (symbols[2][0], *sorted(p for p, _ in symbols[:2]))
    positions = {p: (x/hsv.shape[1], y/hsv.shape[0]) for p, (x,y) in cells.items() if p in AXES}
    return JadeBoard(pieces, selected, positions)


def read_jade(image):
    if abs(image.width / image.height - 16/9) > .035:
        return None
    hsv = cv2.cvtColor(cv2.resize(np.asarray(image.convert("RGB")), (1200,675)), cv2.COLOR_RGB2HSV)
    geometry = _selection_geometry(hsv)
    if geometry:
        center, dx, dy = geometry
        boards = [board for axis in AXES if (board := _read_layout(hsv, center, dx, dy, axis))]
        if len(boards) == 1:
            return boards[0]
    return None


def run_jade(observe, select, turn, *, check, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + 60

    def settled(accept):
        last = None
        until = min(deadline, clock() + 5)
        while clock() < until:
            check()
            board = observe()
            if board is not None and accept(board):
                if board == last:
                    return board
                last = board
            else:
                last = None
            sleep(.20)
        return None

    board = settled(lambda b: isinstance(b, JadeBoard))
    if board is None:
        return False
    plan = jade_plan(board.pieces)
    if plan is None:
        return False
    for axis, direction in plan:
        if board.selected != axis:
            check()
            if clock() >= deadline or not select(board, axis):
                return False
            pieces = board.pieces
            board = settled(lambda b: isinstance(b, JadeBoard) and b.pieces == pieces and b.selected == axis)
            if board is None:
                return False
        expected = rotate(board.pieces, axis, direction)
        check()
        if clock() >= deadline or not turn(board, direction):
            return False
        board = settled(lambda b: (b == "field" and expected == GOAL) or
                        (isinstance(b, JadeBoard) and b.pieces == expected and b.selected == axis))
        if board is None:
            return False
        if board == "field":
            return True
    return board.pieces == GOAL
