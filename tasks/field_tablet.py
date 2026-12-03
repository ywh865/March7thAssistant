"""预言算碑。把每个半格分成四个三角形，重叠部分按游戏规则抵消。"""

from dataclasses import dataclass
from functools import lru_cache
from itertools import product
from math import cos, pi, prod, sin
import time

import cv2
import numpy as np


SAMPLES = ((.5, .16), (.84, .5), (.5, .84), (.16, .5))
SIDE = 16
LAYOUTS = (
    ((627, 275.5, 27.9), (232.5, 343.5, 20.95), (627, 271, 205)),
    ((640, 301, 30.8), (209, 376, 23.2), (640, 297, 222)),
)


@lru_cache(maxsize=2)
def _points(geometry):
    cx, cy, pitch = geometry
    return np.array([(round(cx + (x + u) * pitch), round(cy + (y + v) * pitch))
                     for y in range(-8, 8) for x in range(-8, 8) for u, v in SAMPLES])


def _bits(labels):
    return int.from_bytes(np.packbits(labels, bitorder="little").tobytes(), "little")


@dataclass(frozen=True)
class Tablet:
    target: int
    current: int
    pieces: tuple[int, ...]
    layout: int = 0


@lru_cache(maxsize=2)
def _ring_samples(ring):
    cx, cy, radius = ring
    return [(round(cx + r * cos(i * pi / 24)), round(cy + r * sin(i * pi / 24)))
            for i in range(48) for r in (radius, radius + 4, radius + 8)]


def read_tablet(image):
    if abs(image.width / image.height - 16/9) > .035:
        return None
    rgb = cv2.resize(np.asarray(image.convert("RGB")), (960, 540))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    mask = cv2.inRange(hsv, (12, 70, 160), (35, 255, 255))
    blue = cv2.inRange(hsv, (90, 35, 100), (113, 255, 255))
    scores = [sum(bool(blue[y, x]) for x, y in _ring_samples(ring)) for _, _, ring in LAYOUTS]
    layout = max(range(len(scores)), key=scores.__getitem__)
    if scores[layout] < 44 or scores[layout] - min(scores) < 12:
        return None
    board, reference, (cx, cy, radius) = LAYOUTS[layout]
    y, x = np.ogrid[:540, :960]
    parts = mask.copy()
    parts[(x - cx)**2 + (y - cy)**2 > radius**2] = 0
    _, ids, stats, _ = cv2.connectedComponentsWithStats(parts)
    px, py = _points(board).T
    labels = ids[py.clip(0, 539), px]
    pieces = tuple(_bits(labels == i) for i, stat in enumerate(stats[1:], 1) if stat[-1] >= 210)
    gx, gy = _points(reference).T
    rx, ry, pitch = reference
    gold = (mask[gy.clip(0, 539), gx] > 0) & ((gx - rx)**2 + (gy - ry)**2 < (4.8 * pitch)**2)
    target = _bits(gold)
    current = _bits(labels != 0)
    if not target or not current:
        return None
    return Tablet(target, current, pieces, layout)


def _cells(mask):
    while mask:
        bit = mask & -mask
        yield bit.bit_length()-1
        mask ^= bit


def _bounds(mask):
    cells = [divmod(i//4, SIDE) for i in _cells(mask)]
    ys, xs = zip(*cells)
    return min(xs), min(ys), max(xs), max(ys)


def _shift(shape, dx, dy):
    amount = (dy*SIDE + dx)*4
    return shape << amount if amount >= 0 else shape >> -amount


def _placements(piece, bounds, margin):
    left, top, right, bottom = _bounds(piece)
    x1, y1, x2, y2 = bounds
    for dx in range(max(0, x1 - margin) - left, min(SIDE - 1, x2 + margin) - right + 1):
        for dy in range(max(0, y1 - margin) - top, min(SIDE - 1, y2 + margin) - bottom + 1):
            yield _shift(piece, dx, dy), (dx, dy)


def _combinations(choices):
    for combination in product(*choices):
        pattern = 0
        offsets = []
        for bits, offset in combination:
            pattern ^= bits
            offsets.append(offset)
        yield pattern, offsets


def tablet_plan(board):
    if board.current == board.target:
        return ()
    if not 2 <= len(board.pieces) <= 6 or any(p.bit_count() < 4 for p in board.pieces):
        return None
    if sum(board.pieces) != board.current:
        return None
    bounds = _bounds(board.target)
    for margin in (0, 1, 2):
        choices = [list(_placements(p, bounds, margin)) for p in board.pieces]
        if not all(choices):
            continue
        middle = len(choices)//2
        if max(prod(map(len, half)) for half in (choices[:middle], choices[middle:])) > 120000:
            break
        left = dict(_combinations(choices[:middle]))
        for pattern, suffix in _combinations(choices[middle:]):
            prefix = left.get(board.target ^ pattern)
            if prefix is not None:
                return tuple(prefix + suffix)
    return None


def tablet_moves(board, offsets):
    pieces = list(board.pieces)
    geometry, _, (cx, cy, radius) = LAYOUTS[board.layout]
    current = board.current
    pending = [i for i, move in enumerate(offsets) if move != (0, 0)]
    moves = []
    while pending:
        for i in pending:
            exposed = pieces[i]
            for j, other in enumerate(pieces):
                if j != i:
                    exposed &= ~other
            if exposed:
                break
        else:
            return None
        dx, dy = offsets[i]
        positions = _points(geometry)[list(_cells(exposed))]
        center = positions.mean(axis=0)
        x, y = min(positions, key=lambda p: np.sum((p-center)**2))
        dest = (x + dx * geometry[2], y + dy * geometry[2])
        if (dest[0] - cx)**2 + (dest[1] - cy)**2 > (radius - 3)**2:
            return None
        after = _shift(pieces[i], dx, dy)
        following = current ^ pieces[i] ^ after
        moves.append(((x/960, y/540), (dest[0]/960, dest[1]/540), current, following))
        current, pieces[i] = following, after
        pending.remove(i)
    return moves if current == board.target else None


def run_tablet(observe, drag, *, check, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + 45

    def settled(accept):
        seen = None
        until = min(clock()+5, deadline)
        while clock() < until:
            check()
            reading = observe()
            if reading is not None and accept(reading):
                if reading == seen:
                    return reading
                seen = reading
            else:
                seen = None
            sleep(.2)
        return None

    board = settled(lambda b: isinstance(b, Tablet))
    if board is None:
        return False
    plan = tablet_plan(board)
    if plan is None:
        return False
    moves = tablet_moves(board, plan) if plan else []
    if moves is None:
        return False
    for start, end, current, following in moves:
        check()
        if clock() >= deadline or not drag(board.layout, board.target, current, start, end):
            return False
        if settled(lambda b: (b == "field" and following == board.target) or
                   (isinstance(b, Tablet) and b.layout == board.layout and
                    b.target == board.target and b.current == following)) is None:
            return False
    return True
