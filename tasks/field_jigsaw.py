"""「未完的筑梦诗」拼图。根据画框内容和托盘碎片识别进度。"""

from dataclasses import dataclass
import time

import cv2
import numpy as np


# 960 × 600 画面坐标。主画框以画面中心锚定，托盘以右边缘锚定。
TRAY = ((810, 145), (810, 232), (890, 147))
SLOTS = ((436, 254), (421, 336), (531, 252))
TURNS = (1, 1, 3)
ARTWORK = (
    (480, 88, (63, 81, 76)), (387, 155, (50, 59, 60)),
    (604, 178, (45, 68, 60)), (350, 437, (39, 26, 26)),
    (463, 446, (28, 28, 23)), (565, 373, (50, 53, 30)),
    (645, 495, (52, 19, 25)), (367, 411, (26, 33, 28)),
)


@dataclass(frozen=True)
class Jigsaw:
    tray: tuple[bool, ...]
    holes: tuple[bool, ...]
    artwork: tuple[tuple[int, ...], ...]
    aspect: float

    def point(self, coordinates, *, tray=False):
        x, y = coordinates
        anchor = 1.0 if tray else .5
        return anchor + (x / 960 - anchor) * 1.6 / self.aspect, y / 600


def read_jigsaw(image):
    if not 1.58 <= image.width / image.height <= 1.80:
        return None
    aspect = image.width / image.height
    pixels = cv2.resize(np.asarray(image.convert("RGB")), (960, 600))

    def patch(x, y, radius=4, anchor=480):
        px = round(anchor + (x - anchor) * 1.6 / aspect)
        return pixels[y - radius:y + radius + 1, px - radius:px + radius + 1]

    def median(x, y):
        return np.median(patch(x, y), axis=(0, 1)).astype(int)

    # 只匹配这张画的静态部分，排除其它布局及覆盖画面的提示窗。
    errors = np.array([median(x, y) - color for x, y, color in ARTWORK])
    ambient = np.median(errors, axis=0)
    if max(abs(ambient)) > 68 or np.max(abs(errors - ambient)) > 22:
        return None
    tray = tuple(bool(np.mean(patch(x, y, 15, anchor=960).max(axis=2) >= 87) >= .26) for x, y in TRAY)
    slots = tuple(tuple(int(value) for value in median(x, y) - ambient) for x, y in SLOTS)
    holes = tuple(max(abs(a - b) for a, b in zip(color, (118, 88, 55))) <= 17 for color in slots)
    # 采样碎片内不同位置。点击后若所有采样都没变化，不能继续旋转。
    artwork = tuple(tuple(int(channel) for dx, dy in ((0, 0), (-15, 11), (16, -13), (-13, -15))
                          for channel in median(x + dx, y + dy) - ambient) for x, y in SLOTS)
    return Jigsaw(tray, holes, artwork, aspect)


def _changed(before, after, index):
    return sum(abs(a - b) for a, b in zip(before.artwork[index], after.artwork[index])) >= 104


def run_jigsaw(observe, act, *, check, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + 40

    def stable(accept):
        candidate = None
        until = min(clock() + 4, deadline)
        while clock() < until:
            check()
            frame = observe()
            if accept(frame):
                # 色值有压缩与光效波动，比较状态证据而非 RGB 精确相等。
                signature = (frame.tray, frame.holes) if isinstance(frame, Jigsaw) else frame
                if signature == candidate:
                    return frame
                candidate = signature
            else:
                candidate = None
            sleep(.22)
        return None

    board = stable(lambda b: isinstance(b, Jigsaw) and b.tray == b.holes)
    if board is None or not any(board.tray):
        return False
    for i, turns in enumerate(TURNS):
        if not board.tray[i]:
            continue
        check()
        if not act(board, i, "drag"):
            return False
        expected = tuple(present and slot != i for slot, present in enumerate(board.tray))
        board = stable(lambda b: isinstance(b, Jigsaw) and b.tray == expected and not b.holes[i])
        if board is None:
            return False
        for count in range(turns):
            check()
            if not act(board, i, "rotate"):
                return False
            last_turn = count == turns - 1 and not any(expected)
            prior = board
            board = stable(lambda b: (last_turn and b == "field") or (
                isinstance(b, Jigsaw) and b.tray == expected and not b.holes[i] and _changed(prior, b, i)))
            if board is None:
                return False
            if board == "field":
                return True
    # 图案复核后仍需等待游戏自动退出拼图界面。
    return stable(lambda b: b == "field") == "field"
