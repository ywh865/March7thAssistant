"""从前台游戏画面读取任务标记，并逐次判断走位是否推进。"""

from dataclasses import dataclass
from functools import lru_cache
from math import hypot
import re
from unicodedata import normalize

import cv2
import numpy as np

from utils.image_utils import ImageUtils


@lru_cache(maxsize=1)
def _treasure_tool_templates():
    # StarRailRes 的物品 408906 透明图标，忽略格子底色和数量。
    art = ImageUtils.read_image("assets/images/screen/bag/balloon_furbo.png", cv2.IMREAD_UNCHANGED)
    if art is None:
        return ()
    templates = []
    for size in (28, 31, 34, 37, 40, 43, 46):
        icon = cv2.resize(art, (size, size), interpolation=cv2.INTER_AREA)
        mask = (icon[:, :, 3] >= 224).astype(np.uint8)
        templates.append((np.ascontiguousarray(icon[:, :, :3]), mask))
    return tuple(templates)


def treasure_tool_box(image):
    """在消耗品网格中找道具图标，详情栏另用文字确认。"""
    width, height = image.size
    reference_width, reference_height = 640, 360
    left, top, right, bottom = 38, 41, 429, 312
    grid = image.crop((round(left * width / reference_width), round(top * height / reference_height),
                       round(right * width / reference_width), round(bottom * height / reference_height)))
    grid = grid.resize((right - left, bottom - top))
    pixels = cv2.cvtColor(np.asarray(grid.convert("RGB")), cv2.COLOR_RGB2BGR)
    best_score, box = .82, None
    for icon, mask in _treasure_tool_templates():
        scores = cv2.matchTemplate(pixels, icon, cv2.TM_CCOEFF_NORMED, mask=mask)
        scores[~np.isfinite(scores)] = -1
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        if score >= best_score:
            best_score = score
            box = ((left + x) / reference_width, (top + y) / reference_height,
                   icon.shape[1] / reference_width, icon.shape[0] / reference_height)
    return box


def _edge_pointer(mask, x, y):
    # 屏幕边缘标记附带一个分离的小三角，和单独的背景亮斑区别开来。
    screen_x = x + 228
    if 248 <= screen_x <= 304:
        offset = -1
    elif 1608 <= screen_x <= 1670:
        offset = 1
    else:
        return False
    tip = round(x + offset * 25)
    center = round(y)
    patch = mask[max(0, center - 10):center + 11, max(0, tip - 8):tip + 9]
    if patch.size == 0:
        return False
    _, _, stats, _ = cv2.connectedComponentsWithStats(patch, 8)
    return any(4 <= w <= 14 and 4 <= h <= 16 and 10 <= count <= 110
               for _, _, w, h, count in stats[1:])


def _world_markers(image, *, relaxed=False):
    """返回屏幕上的候选标记。宽松匹配必须由下方距离读数确认。"""
    left, top, right, bottom = 228, 105, 1692, 924
    width, height = image.size
    patch = image.crop((round(left * width / 1920), round(top * height / 1080),
                        round(right * width / 1920), round(bottom * height / 1080)))
    patch = patch.resize((right - left, bottom - top)).convert("RGB")
    hsv = cv2.cvtColor(np.asarray(patch), cv2.COLOR_RGB2HSV)
    lower = (10, 74, 150) if relaxed else (13, 107, 189)
    yellow = cv2.inRange(hsv, lower, (43, 255, 255))
    # 目标在视野外时会留在左右两侧。屏蔽左上 HUD，保留界面边缘的指向标记。
    yellow[:410 - top, :300 - left] = 0
    linked = cv2.morphologyEx(yellow, cv2.MORPH_CLOSE, np.ones((6, 6), dtype=np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(linked, 8)
    candidates = []
    for x, y, w, h, count in stats[1:]:
        if not 13 <= w <= 57 or not 13 <= h <= 51 or not .51 <= w / h <= 2.1:
            continue
        if not .22 <= count / (w * h) <= .91:
            continue
        glyph = linked[y:y + h, x:x + w]
        vertical = glyph[:, w // 3:2 * w // 3]
        cap = max(2, h // 7)
        corner_h, corner_w = h // 5, w // 5
        corners = (glyph[:corner_h, :corner_w], glyph[:corner_h, -corner_w:],
                   glyph[-corner_h:, :corner_w], glyph[-corner_h:, -corner_w:])
        filled = sum(np.count_nonzero(corner) > corner.size * .48 for corner in corners)
        if filled > (2 if relaxed else 0):
            continue
        if not relaxed and (not np.any(vertical[:cap]) or not np.any(vertical[-cap:]) or not .55 <= w / h <= 1.72):
            continue
        score = abs(w - 28) + abs(h - 28)
        center_x, center_y = x + w / 2, y + h / 2
        candidates.append((score, (left + center_x, top + center_y), _edge_pointer(yellow, center_x, center_y)))
    return sorted(candidates)


def distance_label(text):
    match = re.fullmatch(r"([0-9]{1,4})\s*[米m]", normalize("NFKC", text).strip(), re.IGNORECASE)
    return int(match[1]) if match else None


def fraction_label(text, target):
    text = re.sub(r"\s+", "", normalize("NFKC", text))
    return bool(re.search(rf"(?<![0-9]){re.escape(target)}(?![0-9])", text))


def quest_reading(image, read_distance, *, nearest=False):
    """结合黄色标记和正下方的米数。只把真正的游戏距离当作移动进度。"""
    strict = _world_markers(image)
    checked = []
    confirmed = []
    pointers = []
    for candidates in (strict, None):
        if candidates is None:
            if confirmed:
                break
            candidates = _world_markers(image, relaxed=True)
        if len(candidates) > 7:
            continue
        for _, point, pointer in candidates:
            if pointer and not any(hypot(point[0] - x, point[1] - y) < 10 for x, y in pointers):
                pointers.append(point)
            if any(hypot(point[0] - x, point[1] - y) < 10 for x, y in checked):
                continue
            checked.append(point)
            meters = read_distance(point)
            if meters is not None:
                confirmed.append((point, meters))
    if len(confirmed) == 1:
        return confirmed[0]
    if nearest and confirmed:
        return min(confirmed, key=lambda item: (item[1], abs(item[0][0] - 960)))
    if nearest:
        # 同侧的边缘箭头只用于转向。无米数时只向画面内的唯一标记前进。
        inside = [point for _, point, pointer in strict
                  if not pointer and 320 <= point[0] <= 1560 and 110 <= point[1] <= 840]
        if len(inside) == 1:
            return inside[0], None
        if pointers and all((point[0] < 960) == (pointers[0][0] < 960) for point in pointers):
            return pointers[0], None
        if len(inside) > 1 or pointers:
            return None, None
    if not confirmed and len(pointers) == 1:
        return pointers[0], None
    if not confirmed and strict and (len(strict) == 1 or strict[1][0] - strict[0][0] >= 7):
        return strict[0][1], None
    return None, None


def _chest_markers(image, *, minimap=False):
    """寻找浅金宝箱矩形，并单独处理世界与小地图各自的取景区域。"""
    left, top, right, bottom = (66, 83, 210, 236) if minimap else (228, 31, 1692, 900)
    width, height = image.size
    patch = image.crop((round(left * width / 1920), round(top * height / 1080),
                        round(right * width / 1920), round(bottom * height / 1080)))
    if patch.size != (right - left, bottom - top):
        patch = patch.resize((right - left, bottom - top))
    hsv = cv2.cvtColor(np.asarray(patch.convert("RGB")), cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (9, 32, 165), (38, 155, 255))
    if not minimap:
        gold[:425 - top, :310 - left] = 0
        gold[:120 - top, 1220 - left:] = 0
    linked = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((3, 5), dtype=np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(linked, 8)
    candidates = []
    for x, y, w, h, _ in stats[1:]:
        if not (17 <= w <= 31 and 11 <= h <= 22 and 1.16 <= w / h <= 2.12):
            continue
        light = gold[y:y + h, x:x + w]
        if not .35 <= np.count_nonzero(light) / light.size <= .95:
            continue
        # 箱体内有黑色盖沿和锁扣，排除道路或背景中的实心亮块。
        value = hsv[y:y + h, x:x + w, 2]
        core = value[h // 4:3 * h // 4, w // 4:3 * w // 4]
        if np.count_nonzero(core < 99) < .12 * core.size:
            continue
        score = abs(w - 25) + abs(h - 17)
        candidates.append((score, (left + x + w / 2, top + y + h / 2)))
    return [point for _, point in sorted(candidates)[:10]]


def nearby_map_chest(image):
    return any(hypot(x - 140, y - 151) <= 62 for x, y in _chest_markers(image, minimap=True))


def chest_reading(image, read_distance, previous_distance=None):
    """同屏只接受一个宝箱图标及其下方的游戏距离。"""
    confirmed = []
    for point in _chest_markers(image):
        distance = read_distance(point)
        if distance is not None and (previous_distance is None or abs(distance - previous_distance) <= 13):
            confirmed.append((point, distance))
    return confirmed[0] if len(confirmed) == 1 else None


MINIMAP_PLAYER = (140, 152)
_GATE_DIAMOND = np.zeros((55, 55), dtype=np.float32)
cv2.polylines(_GATE_DIAMOND, [np.array([(27, 1), (53, 27), (27, 53), (1, 27)])], True, 1, 1)
_GATE_DIAMOND /= _GATE_DIAMOND.sum()


def downhill_jump_gate(image, previous=None):
    """识别妖都下坡前的小地图入口。首次定位须看见东南方成对的出口。"""
    width, height = image.size
    left, top, right, bottom = 46, 60, 235, 242
    patch = image.crop((round(left * width / 1920), round(top * height / 1080),
                        round(right * width / 1920), round(bottom * height / 1080)))
    hsv = cv2.cvtColor(np.asarray(patch.resize((right - left, bottom - top)).convert("RGB")), cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (15, 28, 132), (41, 144, 255))
    gold = cv2.dilate(gold, np.ones((3, 3), dtype=np.uint8))
    scores = cv2.filter2D(gold.astype(np.float32) / 255, -1, _GATE_DIAMOND,
                          borderType=cv2.BORDER_CONSTANT)
    gates = []
    for _ in range(8):
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        if score < .65:
            break
        scores[max(0, y - 13):y + 14, max(0, x - 13):x + 14] = 0
        core = hsv[y - 8:y + 9, x - 12:x + 13]
        if core.shape[:2] != (17, 25):
            continue
        near_player = hypot(x + left - MINIMAP_PLAYER[0], y + top - MINIMAP_PLAYER[1]) <= 18
        if (np.mean(core[:, :, 2] < 109) >= (.15 if near_player else .25)
                and np.mean(gold[y - 8:y + 9, x - 12:x + 13] > 0) >= (.12 if near_player else .20)):
            gates.append((x + left, y + top))

    if previous is not None:
        candidates = [point for point in gates if hypot(point[0] - previous[0], point[1] - previous[1]) < 32]
    else:
        candidates = [(x, y) for x, y in gates if hypot(x - MINIMAP_PLAYER[0], y - MINIMAP_PLAYER[1]) < 58
                      and any(40 <= end_x - x <= 72 and 22 <= end_y - y <= 48 for end_x, end_y in gates)]
    if len(candidates) != 1:
        return None

    x, y = MINIMAP_PLAYER[0] - left, MINIMAP_PLAYER[1] - top
    player = cv2.inRange(hsv[y - 16:y + 17, x - 16:x + 17], (86, 130, 145), (107, 255, 255))
    contours, _ = cv2.findContours(player, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    arrows = [contour for contour in contours if 85 <= cv2.contourArea(contour) <= 300]
    if len(arrows) != 1:
        return None
    arrow = cv2.approxPolyDP(arrows[0], 2.1, True)
    hull = cv2.convexHull(arrow, returnPoints=False).ravel()
    middle = set(range(len(arrow))) - set(hull)
    if len(arrow) != 4 or len(middle) != 1:
        return None
    vectors = arrow[hull, 0] - arrow[middle.pop(), 0]
    dx, dy = max(vectors, key=lambda point: hypot(*point))
    length = hypot(dx, dy)
    if length < 6:
        return None
    return candidates[0], (dx / length, dy / length)


def world_jump_gate(image):
    """从紫色入口面、下方的蓝色外壳和上方的金色支架定位机关。"""
    width, height = image.size
    top, bottom, left = 280, 960, 275
    patch = image.crop((round(left * width / 1920), round(top * height / 1080), width,
                        round(bottom * height / 1080)))
    hsv = cv2.cvtColor(np.asarray(patch.resize((1920 - left, bottom - top)).convert("RGB")), cv2.COLOR_RGB2HSV)
    purple = cv2.inRange(hsv, (129, 78, 178), (155, 255, 255))
    blue = cv2.inRange(hsv, (106, 146, 130), (125, 255, 255))
    gold = cv2.inRange(hsv, (9, 103, 174), (34, 255, 255))
    linked = cv2.morphologyEx(purple, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    _, _, shapes, _ = cv2.connectedComponentsWithStats(linked)
    gates = []
    for x, y, w, h, area in shapes[1:]:
        if not (45 <= y and 20 <= w <= 450 and 18 <= h <= 300 and area >= 360 and area >= .24 * w * h):
            continue
        margin = max(18, w // 2)
        low, high = max(0, x - margin), x + w + margin
        base = blue[y + (2 * h) // 3:y + h + max(14, h // 2), low:high]
        frame = gold[max(0, y - max(16, h)):y + h // 3, low:high]
        if (base.size and frame.size and np.mean(base > 0) >= .125
                and np.mean(frame > 0) >= .065):
            gates.append((x + left + w / 2, y + top + h / 2))
    return gates[0] if len(gates) == 1 else None


@dataclass
class JumpGateApproach:
    """妖都下坡入口前有护栏，沿台阶右侧绕过去，再重新对准入口。"""

    moves: int = 0
    bypass_step: int = 0
    previous: tuple[float, float] | None = None
    advanced: bool = False

    def choose(self, portal, gate):
        if self.moves >= 18 or (portal is None and gate is None):
            return None
        near = gate is not None and hypot(gate[0][0] - MINIMAP_PLAYER[0], gate[0][1] - MINIMAP_PLAYER[1]) <= 20
        if self.bypass_step in (1, 2):
            # 保持相机方向走上台阶。每段仍需重新观察入口或小地图。
            self.bypass_step += 1
            step = ('w', .74) if self.bypass_step == 2 else ('a', .38)
        elif portal is not None:
            offset = portal[0] - 960
            stalled = self.advanced and self.previous is not None and hypot(
                portal[0] - self.previous[0], portal[1] - self.previous[1]) < 30
            if abs(offset) > 100:
                step = 'turn', round(max(-420, min(420, offset * .66)))
            elif near and stalled and not self.bypass_step:
                self.bypass_step = 1
                step = 'd', .78
            else:
                step = 'w', .46
            self.advanced = step[0] == 'w'
            self.previous = portal
        else:
            return None
        self.moves += 1
        return step


@dataclass
class JumpGateSteering:
    """固定镜头下用小地图位移校准走位，遇到护栏时尝试有限的侧向动作。"""

    previous: tuple[int, int] | None = None
    last_key: str | None = None
    forward: tuple[float, float] | None = None
    stalled: int = 0
    steps: int = 0

    def choose(self, point, heading):
        if self.steps >= 15:
            return None
        if self.forward is None:
            self.forward = heading
        if self.previous is not None:
            mx, my = self.previous[0] - point[0], self.previous[1] - point[1]
            moved = hypot(mx, my)
            if moved >= 3:
                mx, my = mx / moved, my / moved
                self.forward = {'w': (mx, my), 'a': (-my, mx), 's': (-mx, -my), 'd': (my, -mx)}[self.last_key]
                self.stalled = 0
            else:
                self.stalled += 1
        x, y = self.forward
        dx, dy = point[0] - MINIMAP_PLAYER[0], point[1] - MINIMAP_PLAYER[1]
        forward, right = dx * x + dy * y, dx * -y + dy * x
        scores = {'w': forward, 's': -forward, 'a': -right, 'd': right}
        if self.stalled >= len(scores):
            return None
        key = sorted(scores, key=scores.get, reverse=True)[self.stalled]
        self.previous, self.last_key = point, key
        self.steps += 1
        return key, .28 if hypot(dx, dy) <= 18 else .52


def jump_landscape(image):
    """小图保留横版场景的固定结构，避开角色、HUD 和入口粒子。"""
    width, height = image.size
    crop = (round(.55 * width), round(.255 * height), round(.84 * width), round(.61 * height))
    return np.asarray(image.crop(crop).convert("L").resize((48, 30)), dtype=np.int16)


def downhill_jump_start(image):
    """辨认妖都下坡关卡的入口构图，供从入口处接续。"""
    width, height = image.size
    patch = image.crop((0, round(.44 * height), round(.44 * width), round(.68 * height)))
    hsv = cv2.cvtColor(np.asarray(patch.convert("RGB")), cv2.COLOR_RGB2HSV)
    blue = cv2.inRange(hsv, (100, 135, 125), (130, 255, 255))
    gold = cv2.inRange(hsv, (10, 106, 185), (35, 255, 255))
    midpoint = patch.width // 2
    return all(np.mean(mask[:, part] > 0) >= threshold for mask, threshold in ((blue, .045), (gold, .017))
               for part in (slice(0, midpoint), slice(midpoint, patch.width)))


def jump_ghost_wall(image):
    """检测临近角色右侧、竖直排列的高亮白紫色方块。"""
    width, height = image.size
    crop = (round(.515 * width), round(.16 * height), round(.635 * width), round(.64 * height))
    pixels = np.asarray(image.crop(crop).convert("RGB")).astype(np.int16)
    red, green, blue = np.moveaxis(pixels, 2, 0)
    bright = (red >= 210) & (green >= 184) & (blue >= 237) & (blue >= green)
    return np.mean(bright, axis=0).max() >= .49 and np.mean(bright) >= .22


def jump_large_ghost(image):
    """辨认白紫色大幽灵，排除狭窄的方块墙和雷电。"""
    rgb = np.asarray(image.convert("RGB").resize((480, 270)), dtype=np.int16)
    red, green, blue = np.moveaxis(rgb[34:159, 210:464], 2, 0)
    light = ((red >= 217) & (green >= 194) & (blue >= 239) & (blue >= green)).astype(np.uint8)
    _, _, regions, _ = cv2.connectedComponentsWithStats(light)
    return any(69 <= width <= 130 and 46 <= height <= 98 and area >= .61 * width * height
               for _, _, width, height, area in regions[1:])


def side_scroll_chest(image):
    """在关卡地面定位带金色竖条与青灰色金属边框的战利品箱。"""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)), dtype=np.int16)[260:357]
    hsv = cv2.cvtColor(rgb.astype(np.uint8), cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (10, 108, 170), (36, 255, 255))
    linked = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((5, 11), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(linked)
    matches = []
    for x, y, width, height, _ in regions[1:]:
        if not (25 <= width <= 86 and 13 <= height <= 42 and 1.05 <= width / height <= 3.8):
            continue
        border = rgb[max(0, y - 9):y + height + 6, max(0, x - 7):x + width + 7]
        red, green, blue = np.moveaxis(border, 2, 0)
        metal = (green >= 112) & (blue >= 99) & (green - red >= -6) & (blue - red >= -22)
        if np.mean(metal) >= .11:
            matches.append((x + width / 2) / 960)
    return matches[0] if len(matches) == 1 else None


def side_scroll_door(image):
    """定位横版关卡中带青色漩涡的粉色门。"""
    width, height = image.size
    rgb = np.asarray(image.convert("RGB").resize((960, 540)))
    red, green, blue = np.moveaxis(rgb.astype(np.int16), 2, 0)
    frame = ((red >= 205) & (red - green >= 65) & (blue - green >= 58)).astype(np.uint8)
    frame[:100] = frame[364:] = 0
    frame = cv2.morphologyEx(frame, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(frame)
    for x, y, w, h, area in regions[1:]:
        if 27 <= w <= 100 and 40 <= h <= 105 and area >= 290:
            core = rgb[y + h // 4:y + h, x + w // 4:x + 3 * w // 4].astype(np.int16)
            if np.mean((core[:, :, 2] - core[:, :, 0] > 24) & (core[:, :, 2] > 104)) >= .17:
                return int(2 * x + w)
    return None


@dataclass
class SideScrollSteering:
    previous: np.ndarray | None = None
    steps: int = 0
    stalled: int = 0
    ghost_shots: int = 0
    recent: tuple[np.ndarray, ...] = ()

    def choose(self, scene, *, wall=False, large_ghost=False):
        if self.steps >= 34:
            return None

        def similar(other):
            return np.mean(np.abs(scene - other) >= 12) < .10

        same_place = self.previous is not None and similar(self.previous)
        returned = not same_place and any(similar(other) for other in self.recent)
        self.stalled = self.stalled + 1 if same_place or returned else 0
        if self.stalled >= 8:
            return None
        if self.previous is not None and not same_place:
            self.recent = (*self.recent[-5:], self.previous)
        self.previous = scene
        self.steps += 1
        if not large_ghost and not same_place:
            self.ghost_shots = 0
        if large_ghost and self.ghost_shots < 2:
            self.ghost_shots += 1
            return "shoot"
        if large_ghost and self.ghost_shots < 4 and self.stalled >= 4:
            self.ghost_shots += 1
            return "air-shot"
        if wall and 1 <= self.stalled <= 2:
            return "shoot"
        if self.stalled >= 3 or large_ghost:
            return "leap"
        return "jump" if self.stalled else "walk"


# 1080p 对话工具栏的控件中心。两个图标只在这个已识别的工具栏中使用。
PLAY_X, SPEED_X, TOOLBAR_Y = 1699, 1579, 59


def dialogue_buttons(image):
    """读取两个控件的笔画。背景、淡出动画或未识别的外观返回未知。"""
    width, height = image.size

    def patch(center):
        bounds = (round((center - 24) * width / 1920), round((TOOLBAR_Y - 15) * height / 1080),
                  round((center + 24) * width / 1920), round((TOOLBAR_Y + 15) * height / 1080))
        return np.asarray(image.crop(bounds).resize((48, 30)).convert("RGB"))

    def highlighted(center):
        # 启用时，金色图案外还有稳定的亮矩形边线。仅用色相会把橙色背景误认成倍速。
        bounds = (round((center - 34) * width / 1920), round((TOOLBAR_Y - 23) * height / 1080),
                  round((center + 34) * width / 1920), round((TOOLBAR_Y + 24) * height / 1080))
        gray = np.asarray(image.crop(bounds).resize((68, 47)).convert("L"), dtype=np.int16)

        def edge(start, stop):
            for y in range(start, stop):
                background = np.maximum(gray[y - 4:y - 2].max(axis=0), gray[y + 3:y + 5].max(axis=0))
                if np.mean((gray[y] - background >= 23) & (gray[y] >= 112)) >= .70:
                    return True
            return False

        return edge(5, 11) and edge(36, 43)

    def glyph(center, traces, *, required):
        pixels = patch(center)
        gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
        best = None
        background = float(np.median(gray))
        for offset in (-2, -1, 0, 1, 2):
            samples = []
            for x, y in traces:
                region = gray[y - 1:y + 2, x + offset - 1:x + offset + 2]
                peak_y, peak_x = np.unravel_index(region.argmax(), region.shape)
                peak_y, peak_x = y + peak_y - 1, x + offset + peak_x - 1
                intensity = int(gray[peak_y, peak_x])
                if intensity >= max(96, background + 14):
                    samples.append((intensity, pixels[peak_y, peak_x]))
            if len(samples) < required:
                continue
            brightness = float(np.median([value for value, _ in samples]))
            contrast = brightness - background
            if contrast < 18:
                continue
            tint = float(np.median([int(color[0]) - int(color[2]) for _, color in samples]))
            quality = (len(samples), contrast)
            if best is None or quality > best[0]:
                best = quality, tint
        return best

    # 沙漏是自动播放；倍速是双箭头。左侧单箭头属于跳过，不参与识别或点击。
    play = glyph(PLAY_X, ((8, 9), (8, 20), (16, 11), (16, 19), (24, 15), (32, 11),
                          (32, 19), (40, 9), (40, 20)), required=7)
    speed = glyph(SPEED_X, ((9, 7), (9, 22), (15, 11), (20, 16), (24, 7), (24, 22),
                            (31, 11), (37, 15)), required=7)

    def enabled(center, match):
        if match is None:
            return None
        if not highlighted(center):
            return False if match[1] < 18 else None
        return True if match[1] >= 27 else None

    playing, fast = enabled(PLAY_X, play), enabled(SPEED_X, speed)
    return (not playing if playing is not None else None), fast


@dataclass
class QuestSteering:
    last_distance: float | None = None
    last_move: str | None = None
    last_point: tuple[float, float] | None = None
    stalled: int = 0
    detours: int = 0
    max_detours: int = 8
    detour_path: tuple[tuple[str, float], ...] = ()
    edge_turns: int = 0
    search_direction: int = 0
    search_turns: int = 0
    max_search_turns: int = 22

    def _scan(self, side, amount):
        if self.search_turns >= self.max_search_turns:
            return None
        if not self.search_direction:
            self.search_direction = -1 if side == "a" else 1
        self.search_turns += 1
        return "turn", self.search_direction * amount

    def choose(self, world, distance, side, *, search=False):
        if world is None:
            self.detour_path = ()
            if self.edge_turns:
                self.edge_turns -= 1
                return self._scan(side, 135)
            if search:
                return self._scan(side, 135)
            return None
        if self.detour_path:
            command, *remaining = self.detour_path
            self.detour_path = tuple(remaining)
            self.last_move = None
            self.last_distance = distance
            self.last_point = world
            return command
        offset = world[0] - 960
        if self.last_move == "w":
            if (self.last_distance is not None and distance is not None
                    and abs(distance - self.last_distance) < 1.2):
                self.stalled += 1
            elif (self.last_point is not None and (distance is None or self.last_distance is None)
                  and hypot(world[0] - self.last_point[0], world[1] - self.last_point[1]) < 9):
                self.stalled += 1
            else:
                self.stalled = 0
        self.last_move = None
        self.last_distance = distance
        self.last_point = world
        near = distance is not None and distance <= 5
        if self.stalled >= 2:
            if self.detours >= self.max_detours:
                return None
            self.detours += 1
            self.stalled = 0
            opposite = "a" if side == "d" else "d"
            direction = opposite if self.detours in (3, 4, 7, 8) else side
            if near:
                self.detour_path = ((direction, .35),)
                return "s", .22
            if self.detours == 1:
                self.detour_path = (("w", .95),)
                return direction, 1.12
            self.detour_path = ((direction, 1.46), ("w", 1.16))
            return "s", .55
        turn_threshold = 64 if near else 90 if distance is not None and distance < 32 else 145
        if abs(offset) > turn_threshold:
            if distance is None and abs(offset) >= 620:
                if not self.search_turns:
                    self.search_direction = 1 if offset > 0 else -1
                self.edge_turns = 3
                return self._scan(side, 185)
            self.edge_turns = 0
            self.search_direction = 1 if offset > 0 else -1
            return ("turn", round(max(-185, min(185, offset * .42))))
        self.edge_turns = 0
        self.search_turns = 0
        self.last_move = "w"
        if near:
            return "w", .21 if distance <= 2 else .34
        return "w", .50 if distance is not None and distance < 22 else .85
