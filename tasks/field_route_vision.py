"""从前台游戏画面读取任务标记，并逐次判断走位是否推进。"""

from dataclasses import dataclass
from math import atan2, degrees, hypot
import re
from unicodedata import normalize

import cv2
import numpy as np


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


def _world_markers(image, *, relaxed=False, primary=False):
    """返回屏幕上的候选标记。宽松匹配必须由下方距离读数确认。"""
    left, top, right, bottom = 228, 72 if primary else 105, 1692, 924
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
        if primary and min(w, h) < 27:
            continue  # 观景车厢的可选交谈是较小的菱形。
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


def interaction_row(key_box, label_box):
    """返回 F 键提示所指的行（0）或选中相邻行所需的滚轮方向。"""
    (key_left, key_top), (key_right, key_bottom) = key_box
    (left, top), (_, bottom) = label_box
    if not key_left < left < key_right + 145:
        return None
    delta = (top + bottom - key_top - key_bottom) / 2
    if abs(delta) <= 18:
        return 0
    if 34 <= abs(delta) <= 84:
        return -1 if delta > 0 else 1
    return None


def jump_gate_prompt_row(key_box, labels, level):
    """从同一行读取关卡标题和难度，兼容 OCR 将它们分开识别。"""
    titles = []
    difficulties = []
    for box, (text, confidence) in labels:
        if confidence < .72:
            continue
        text = re.sub(r"\s+", "", normalize("NFKC", text)).upper()
        if title := re.fullmatch(r"(?:二次元JUMP!?|「二次元JUMP!?」)(?:难度([123]|I{1,3}))?", text):
            if (row := interaction_row(key_box, box)) is not None:
                titles.append((row, box, title[1]))
        elif difficulty := re.fullmatch(r"难度([123]|I{1,3})", text):
            difficulties.append((box, difficulty[1]))

    expected = {str(level), "I" * level}
    candidates = []
    for row, title, value in titles:
        if value is None:
            y = title[0][1] + title[1][1]
            nearby = [reading for box, reading in difficulties
                      if 0 <= box[0][0] - title[1][0] <= 100 and abs(box[0][1] + box[1][1] - y) <= 26]
            value = nearby[0] if len(nearby) == 1 else None
        if value in expected:
            candidates.append(row)
    return candidates[0] if len(candidates) == 1 else None


def fraction_label(text, target):
    text = re.sub(r"\s+", "", normalize("NFKC", text))
    return bool(re.search(rf"(?<![0-9]){re.escape(target)}(?![0-9])", text))


def quest_marker_above_distance(image, text_center):
    """Read the dark outline against a bright background above a distance label."""
    text_x, text_y = map(round, text_center)
    if not (318 <= text_x <= 1600 and 110 <= text_y <= 912):
        return None
    left, top = text_x - 32, text_y - 61
    patch = image.resize((1920, 1080)).crop((left, top, text_x + 33, text_y - 10))
    rgb = np.asarray(patch.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    dark = cv2.inRange(gray, 0, 103)
    gold = cv2.inRange(hsv, (12, 100, 179), (43, 255, 255))
    contours, _ = cv2.findContours(dark, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    matches = []
    for contour in contours:
        x, y, width, height = cv2.boundingRect(contour)
        center_x, center_y = left + x + width / 2, top + y + height / 2
        if not (25 <= min(width, height) <= max(width, height) <= 48
                and .73 <= width / height <= 1.36
                and abs(center_x - text_x) <= 9 and 24 <= text_y - center_y <= 49):
            continue
        mask = np.zeros_like(dark)
        cv2.drawContours(mask, [contour], 0, 255, cv2.FILLED)
        area = cv2.countNonZero(mask)
        if not .30 * width * height <= area <= .76 * width * height:
            continue
        if cv2.countNonZero(cv2.bitwise_and(gold, mask)) < .19 * area:
            continue
        contour_center = (center_x, center_y)
        score = abs(center_x - text_x) + abs(text_y - center_y - 34) / 2
        matches.append((score, contour_center))
    return min(matches)[1] if matches else None


@dataclass(frozen=True)
class GravityRamp:
    near: tuple[float, float]
    ahead: tuple[float, float]
    glowing: bool
    texture: bytes
    guided: bool = False

    def forward_offset(self):
        # 一边出画时仍可沿当前方向走，接近路缘时才修正。
        left = max(self.near[0], self.ahead[0]) + 55
        right = min(self.near[1], self.ahead[1]) - 55
        if left > right:
            return sum(self.ahead) / 2 - 960
        return min(right, max(left, 960)) - 960


def _gravity_ramp_guide(image, near, ahead):
    """在已分割的坡面内读取高处的主线箭头或脚边的金色提示。"""
    width, height = image.size
    for top, bottom, span, upper in ((72, 270, ahead, True), (710, 1000, near, False)):
        left = max(390 if upper else 760, round(span[0]) - 16)
        right = min(1530 if upper else 1160, round(span[1]) + 16)
        if right - left < 25:
            continue
        patch = image.crop((round(left * width / 1920), round(top * height / 1080),
                            round(right * width / 1920), round(bottom * height / 1080)))
        patch = patch.resize((right - left, bottom - top)).convert("RGB")
        hsv = cv2.cvtColor(np.asarray(patch), cv2.COLOR_RGB2HSV)
        gold = cv2.inRange(hsv, (12, 75, 160), (40, 255, 255))
        linked = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((4, 4), dtype=np.uint8))
        _, _, stats, _ = cv2.connectedComponentsWithStats(linked, 8)
        tips = []
        markers = []
        for x, y, w, h, count in stats[1:]:
            if 7 <= w <= 15 and 5 <= h <= 13 and .32 <= count / (w * h) <= .81:
                widths = np.count_nonzero(linked[y:y + h, x:x + w], axis=1)
                shoulders = 2 * max(widths[2:-2])
                narrow_top = shoulders >= sum(widths[:2]) + 5
                narrow_bottom = shoulders >= sum(widths[-2:]) + 5
                if narrow_top or (not upper and narrow_bottom):
                    tips.append((x + w / 2, y + h / 2))
            elif 22 <= w <= 42 and 22 <= h <= 42 and .24 <= count / (w * h) <= .72:
                markers.append((x + w / 2, y + h / 2))
        if upper and any(abs(x - tip_x) <= 12 and 16 <= y - tip_y <= 38
                         for x, y in markers for tip_x, tip_y in tips):
            return True
        if not upper and len(tips) == 1:
            return True
    return False


def gravity_ramp_path(image):
    """从连续的近处和远处路面估计可通行方向。"""
    width, height = image.size
    patch = image.crop((round(.15625 * width), round(.09 * height),
                        round(.84375 * width), round(.91 * height))).resize((264, 176)).convert("RGB")
    rgb = np.asarray(patch, dtype=np.int16)
    red, green, blue = rgb.transpose(2, 0, 1)
    # 暗处的坡面发绿，蓝色玻璃墙发蓝。两侧玻璃不能填进可行走区域。
    teal = (green >= 34) & (green - red >= 14) & (green - blue >= -5)
    light = (green >= 108) & (blue >= 93) & (green - red >= 35) & (blue - red >= 24) & (green * 1.15 >= blue)
    surface = cv2.morphologyEx(teal.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((7, 7), dtype=np.uint8))
    _, components, regions, _ = cv2.connectedComponentsWithStats(surface, 8)

    def span(mask, top, bottom):
        rows = mask[top:bottom]
        rows = rows[rows.sum(axis=1) >= 24]
        if len(rows) < (bottom - top) * .70:
            return None
        left = np.median(rows.argmax(axis=1))
        right = rows.shape[1] - 1 - np.median(rows[:, ::-1].argmax(axis=1))
        return 300 + left * 5, 300 + right * 5

    texture = cv2.resize(np.uint8(green), (22, 14), interpolation=cv2.INTER_AREA)
    detail = texture[2:12, [*range(2, 9), *range(13, 20)]].tobytes()
    paths = []
    for label, (_, _, w, h, area) in enumerate(regions[1:], start=1):
        if w < 42 or h < 115 or area < 4200:
            continue
        region = components == label
        ahead, mid, near = span(region, 24, 64), span(region, 64, 107), span(region, 111, 156)
        if ahead is None or mid is None or near is None:
            continue
        if min(near[1], mid[1]) - max(near[0], mid[0]) < 75 or min(mid[1], ahead[1]) - max(mid[0], ahead[0]) < 75:
            continue
        # 排除只在角色身上出现的局部高亮。
        lights = np.count_nonzero(light & region, axis=0).reshape(12, 22).sum(axis=1)
        glowing = np.count_nonzero(lights >= 18) >= 3
        paths.append(GravityRamp(near, ahead, glowing, detail))
    if len(paths) == 1:
        path = paths[0]
        if not path.glowing and _gravity_ramp_guide(image, path.near, path.ahead):
            return GravityRamp(path.near, path.ahead, path.glowing, path.texture, guided=True)
        return path
    glowing_paths = [path for path in paths if path.glowing]
    return glowing_paths[0] if len(glowing_paths) == 1 else None


class GravityRampSteering:
    MAX_MISSED_FRAMES = 5

    def __init__(self):
        self.previous = None
        self.last_forward = None
        self.active = False
        self.missed = 0
        self.turns = 0
        self.stalls = 0
        self.corrections = 0

    def forget_frame(self):
        self.previous = self.last_forward = None
        # 截图中断后重新确认路面，保留已进入的坡道与纠偏次数。
        self.missed = self.stalls = 0

    def choose(self, path, side):
        """返回是否由坡道接管以及当前可确认的走位。"""
        previous, self.previous = self.previous, path
        if path is None:
            if self.active:
                self.missed += 1
                if self.missed <= self.MAX_MISSED_FRAMES:
                    return True, None
            self.forget_frame()
            self.active = False
            self.turns = self.corrections = 0
            return False, None
        self.missed = 0
        guided = path.glowing or path.guided
        if not (self.active or guided or (previous and (previous.glowing or previous.guided))):
            return False, None
        if previous is None or not self._aligned(previous, path):
            return True, None
        self.active = True
        offset = path.forward_offset()
        if abs(offset) > 26:
            if self.turns >= 8:
                return True, None
            amount = round(min(110, max(28, abs(offset) * .35)))
            return True, ("turn", amount if offset > 0 else -amount)
        if self.stalls >= 1 and self._same_view(path):
            if self.corrections >= 2:
                return True, None
            left, right = path.near
            correction = side
            if abs(left + right - 1920) > 80:
                correction = "a" if 960 - left > right - 960 else "d"
            elif self.corrections:
                correction = "a" if side == "d" else "d"
            return True, (correction, .32)
        return True, ("w", .92)

    @staticmethod
    def _aligned(previous, path):
        # 视角刚随重力翻转时，至少要再次看见同一条近处和远处通行带。
        def overlap(before, after):
            return min(before[1], after[1]) - max(before[0], after[0])

        return (abs(path.forward_offset() - previous.forward_offset()) <= 115
                and overlap(previous.near, path.near) >= 60
                and overlap(previous.ahead, path.ahead) >= 60)

    def _same_view(self, path):
        if self.last_forward is None:
            return False
        drift = sum(abs(a - b) for a, b in zip(self.last_forward, path.texture)) / len(path.texture)
        return drift < 4

    def moved(self, operation, path):
        # 坡道长度不固定。只限制连续原地转向和未能推进的绕行。
        if operation == "w":
            self.turns = 0
            if self._same_view(path):
                self.stalls += 1
            else:
                self.stalls = 0
                if self.last_forward is not None:
                    self.corrections = 0
            self.last_forward = path.texture
        else:
            self.last_forward = None
            self.stalls = 0
            if operation == "turn":
                self.turns += 1
            elif operation in ("a", "d"):
                self.turns = 0
                self.corrections += 1


def _exit_beacon(image):
    """定位与任务距离叠在一起的橙色入口标记。"""
    left, top, right, bottom = 304, 125, 1616, 845
    width, height = image.size
    patch = image.crop((round(left * width / 1920), round(top * height / 1080),
                        round(right * width / 1920), round(bottom * height / 1080)))
    rgb = np.asarray(patch.resize((right - left, bottom - top)).convert("RGB"))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    orange = cv2.inRange(hsv, (4, 145, 186), (31, 255, 255))
    linked = cv2.morphologyEx(orange, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    _, _, shapes, _ = cv2.connectedComponentsWithStats(linked, 8)
    targets = []
    for x, y, w, h, _ in shapes[1:]:
        if not (100 <= w <= 175 and 46 <= h <= 116 and 1.25 <= w / h <= 2.9):
            continue
        peak = y + int(np.argmax(np.count_nonzero(orange[y:y + h, x:x + w], axis=1)))
        center = x + w // 2
        if not (peak >= 69 and peak + 43 < orange.shape[0]):
            continue
        wings = orange[peak - 5:peak + 6, x:x + w]
        side = w // 3
        if min(np.count_nonzero(wings[:, :side]), np.count_nonzero(wings[:, -side:])) < .44 * 11 * side:
            continue
        # 两翼、亮色圆心、尖尾和正上方的小任务图标同时出现才接近。
        core = rgb[peak - 14:peak + 17, center - 22:center + 22]
        pale = np.all(core >= (227, 210, 170), axis=2)
        crest = hsv[peak - 69:peak - 35, center - 21:center + 21]
        gold = cv2.inRange(crest, (10, 45, 181), (43, 255, 255))
        tail = orange[peak + 24:peak + 43, center - 15:center + 15]
        if pale.mean() >= .18 and np.count_nonzero(gold) >= 105 and np.count_nonzero(tail) >= 85:
            targets.append((left + center, top + peak - 45))
    return targets[0] if len(targets) == 1 else None


def quest_reading(image, read_distance, *, nearest=False, primary=False, distance_labels=None, exit_marker=False,
                  ordinary_exit=False, previous_exit=None):
    """结合黄色标记和正下方的米数。只把真正的游戏距离当作移动进度。"""
    strict = _world_markers(image, primary=primary)
    if ordinary_exit and primary and exit_marker:
        edges = [point for _, point, pointer in strict if pointer]
        if len(edges) == 1 and not any(305 <= point[0] <= 1605 for _, point, _ in strict):
            # 边缘箭头只给方向，没有距离。中央也有候选时仍用距离区分两者。
            return edges[0], None
        if (beacon := _exit_beacon(image)) is not None:
            return beacon, read_distance(beacon)
    checked = []
    confirmed = []
    pointers = []
    crowded = False
    for candidates in (strict, None):
        if candidates is None:
            if confirmed:
                break
            candidates = _world_markers(image, relaxed=True, primary=primary)
        if len(candidates) > 7:
            crowded = True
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
    if primary:
        exit_point = None
        if not confirmed and exit_marker and len(strict) == 1:
            _, point, pointer = strict[0]
            if not pointer and 305 <= point[0] <= 1605 and 110 <= point[1] <= 840:
                exit_point = point
        if (ordinary_exit and exit_point is not None and previous_exit is not None
                and not crowded and len(checked) == 1
                and abs(exit_point[0] - 960) <= 145
                and max(abs(exit_point[0] - previous_exit[0]), abs(exit_point[1] - previous_exit[1])) <= 24):
            # 仍然识别本帧的标记和局部米数。入口居中且未变化时，可等下一轮大范围补查。
            return exit_point, None
        if not confirmed and distance_labels is not None:
            outlined = [(point, meters) for center, meters in distance_labels()
                        if (point := quest_marker_above_distance(image, center)) is not None]
            if len(outlined) == 1:
                return outlined[0]
        if not confirmed and len(pointers) == 1:
            return pointers[0], None
        if exit_point is not None:
            return exit_point, None
        if not confirmed and len(strict) == 1 and abs(strict[0][1][0] - 960) > 145:
            return strict[0][1], None  # 没有距离的侧向标记只用于转动视角。
        return None, None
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
_MAP_ANGLES = np.deg2rad(np.arange(0, 360, 5))
_MAP_RADII = np.arange(28, 65, 4)[:, None]
_MINIMAP_BOUNDS = (35, 62, 235, 242)
_MAP_CENTER = (MINIMAP_PLAYER[0] - _MINIMAP_BOUNDS[0], MINIMAP_PLAYER[1] - _MINIMAP_BOUNDS[1])


def _minimap_rgb(image):
    width, height = image.size
    left, top, right, bottom = _MINIMAP_BOUNDS
    patch = image.crop((round(left * width / 1920), round(top * height / 1080),
                        round(right * width / 1920), round(bottom * height / 1080)))
    return np.asarray(patch.resize((right - left, bottom - top)).convert("RGB"))


def _minimap_camera_angle(rgb, search_area=None):
    player_x, player_y = _MAP_CENTER
    cosines, sines = np.cos(_MAP_ANGLES), np.sin(_MAP_ANGLES)
    xs = np.rint(player_x + _MAP_RADII * cosines).astype(int)
    ys = np.rint(player_y + _MAP_RADII * sines).astype(int)
    pixels = rgb[ys, xs].astype(np.int16)
    red, green, blue = pixels.transpose(2, 0, 1)
    tint = np.minimum(green, blue) - red
    if search_area is not None:
        x, y, radius = search_area
        inside = ((xs - x) ** 2 + (ys - y) ** 2 < (radius - 3) ** 2) & (red - blue >= 40)
        # 黄底会压低蓝通道。比较绿红差，仍可读出覆盖搜索区的蓝色视野扇面。
        tint = np.where(inside, green - red + 25, tint)
    tint = np.median(tint, axis=0)
    wedge = tint >= max(7, np.median(tint) + 6)
    if not 8 <= np.count_nonzero(wedge) <= 25:
        return None
    direction_x, direction_y = cosines[wedge].mean(), sines[wedge].mean()
    return atan2(direction_y, direction_x) if hypot(direction_x, direction_y) >= .83 else None


def _relative_bearing(delta_x, delta_y, camera):
    return (degrees(atan2(delta_y, delta_x) - camera) + 180) % 360 - 180


def minimap_quest_reading(image, *, jump_gate=False, exit_marker=False):
    """Return the quest bearing relative to the camera and its map radius."""
    rgb = _minimap_rgb(image)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (14, 138, 175), (40, 255, 255))
    _, _, stats, _ = cv2.connectedComponentsWithStats(gold, 8)
    player_x, player_y = _MAP_CENTER
    goals = []
    for x, y, box_width, box_height, area in stats[1:]:
        dx = x + box_width / 2 - player_x
        dy = y + box_height / 2 - player_y
        radius = hypot(dx, dy)
        if (21 <= min(box_width, box_height) <= max(box_width, box_height) <= 43
                and .66 <= box_width / box_height <= 1.52 and 14 <= radius <= 96
                and .17 <= area / (box_width * box_height) <= .64):
            goals.append((dx, dy, radius))
    if (jump_gate or exit_marker) and not goals:
        # 入口或出口与主线标记重叠时，游戏加上外层的浅金色菱形。
        outline = cv2.inRange(hsv, (12, 25, 148), (43, 255, 255))
        outline = cv2.dilate(outline, np.ones((5, 5), dtype=np.uint8))
        scores = cv2.filter2D(outline.astype(np.float32) / 255, -1, _GATE_DIAMOND,
                              borderType=cv2.BORDER_CONSTANT)
        _, _, regions, _ = cv2.connectedComponentsWithStats((scores >= .72).astype(np.uint8), 8)
        for x, y, box_width, box_height, _ in regions[1:]:
            dx = x + box_width / 2 - player_x
            dy = y + box_height / 2 - player_y
            radius = hypot(dx, dy)
            core = gold[max(0, y - 10):y + 15, max(0, x - 10):x + 15]
            if 9 <= radius <= (96 if exit_marker else 65) and np.count_nonzero(core) >= 36:
                goals.append((dx, dy, radius))
    if len(goals) != 1:
        return None
    if (camera := _minimap_camera_angle(rgb)) is None:
        return None
    dx, dy, radius = goals[0]
    return _relative_bearing(dx, dy, camera), radius


def minimap_search_area(image):
    """读取任务搜索区圆心。用可见圆弧拟合，避免圆被小地图边缘裁掉时偏离。"""
    rgb = _minimap_rgb(image)
    red, green, blue = rgb.astype(np.int16).transpose(2, 0, 1)
    # 视野扇面会增加蓝色和绿色，搜索区的红、绿两通道仍都比蓝通道高。
    yellow = (((red - blue > 32) & (green - blue > 34) & (green >= 75)).astype(np.uint8) * 255)
    rows, columns = np.ogrid[:yellow.shape[0], :yellow.shape[1]]
    player_x, player_y = _MAP_CENTER
    yellow[(columns - player_x) ** 2 + (rows - player_y) ** 2 > 88 ** 2] = 0
    yellow = cv2.morphologyEx(yellow, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    contours, _ = cv2.findContours(yellow, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    areas = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if not 1900 <= area <= 15500:
            continue
        points = contour[:, 0]
        inner = ((np.hypot(points[:, 0] - player_x, points[:, 1] - player_y) < 82)
                 & (points[:, 1] > 2) & (points[:, 1] < yellow.shape[0] - 3))
        arc = contour[inner]
        if len(arc) < 70:
            continue
        (x, y), diameters, _ = cv2.fitEllipse(arc)
        short, long = sorted(diameters)
        if not (67 <= short <= long <= 153 and short >= .72 * long and area >= .37 * short * long):
            continue
        dx, dy = x - player_x, y - player_y
        if hypot(dx, dy) <= 90:
            areas.append((x, y, (short + long) / 4))
    if len(areas) != 1:
        return None
    x, y, _ = areas[0]
    dx, dy = x - player_x, y - player_y
    camera = _minimap_camera_angle(rgb, search_area=areas[0])
    return (_relative_bearing(dx, dy, camera) if camera is not None else None), hypot(dx, dy)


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


def story_jump_gate(image):
    """定位千星城的主线入口：紫色入口面、蓝色外壳、金色开盖。"""
    left, top = 280, 126
    rgb = np.asarray(image.resize((1920, 1080)).crop((left, top, 1640, 840)).convert("RGB"))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    purple = cv2.inRange(hsv, (129, 64, 138), (165, 255, 255))
    blue = cv2.inRange(hsv, (94, 150, 149), (127, 255, 255))
    gold = cv2.inRange(hsv, (9, 83, 158), (38, 255, 255))
    linked = cv2.morphologyEx(purple, cv2.MORPH_CLOSE, np.ones((7, 7), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(linked, 8)
    gates = []
    for x, y, w, h, area in regions[1:]:
        if not (30 <= w <= 360 and 37 <= h <= 410 and .42 <= w / h <= 1.95 and area >= .32 * w * h):
            continue
        side = max(16, w // 2)
        surrounds = np.s_[max(0, y - h // 3):y + h + h // 3, max(0, x - side):x + w + side]
        if np.mean(blue[surrounds] > 0) >= .10 and np.mean(gold[surrounds] > 0) >= .035:
            gates.append((left + x + w / 2, top + y + h / 2))
    return gates[0] if len(gates) == 1 else None


def story_exit_gate(image):
    """从蓝色底座和开盖附近的金色、紫色定位贴近镜头的机关。"""
    left, top, bottom = 272, 240, 1020
    rgb = np.asarray(image.resize((1920, 1080)).crop((left, top, 1920, bottom)).convert("RGB"))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    blue = cv2.inRange(hsv, (97, 154, 92), (129, 255, 255))
    gold = cv2.inRange(hsv, (8, 126, 158), (36, 255, 255))
    glow = cv2.inRange(hsv, (132, 48, 157), (172, 255, 255))
    linked = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((7, 9), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(linked, 8)
    gates = []
    for x, y, width, height, area in regions[1:]:
        if not (width >= 62 and 27 <= height <= 330 and .39 <= width / height <= 5
                and area >= .38 * width * height):
            continue
        cap = np.s_[max(0, y - min(220, height + 12)):y + height // 5,
                    max(0, x - width // 6):x + width + width // 6]
        if np.mean(gold[cap] > 0) < .065 or np.mean(glow[cap] > 0) < .018:
            continue
        center_x = x + width / 2
        if x + width >= blue.shape[1] - 1:
            center_x += width / 4
        gates.append((left + float(center_x), top + int(y)))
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


def terrace_return_track(image):
    """辨认连续的蓝色轨面和青色底板，允许轨道向右下坡。"""
    client_w, client_h = image.size
    patch = image.crop((round(.448 * client_w), round(.57 * client_h),
                        round(.612 * client_w), round(.99 * client_h))).resize((144, 224))
    hsv = cv2.cvtColor(np.asarray(patch.convert("RGB")), cv2.COLOR_RGB2HSV)
    blue = cv2.inRange(hsv, (107, 109, 126), (128, 255, 255))
    cyan = cv2.inRange(hsv, (84, 92, 115), (107, 255, 255))
    heights = np.arange(18, patch.height - 9)
    strip_width = 12
    previous = None
    for x in range(0, patch.width, strip_width):
        strip = slice(x, x + strip_width)
        blue_counts = np.pad(np.count_nonzero(blue[:, strip], axis=1).cumsum(), (1, 0))
        cyan_counts = np.pad(np.count_nonzero(cyan[:, strip], axis=1).cumsum(), (1, 0))
        rows = heights[((blue_counts[heights] - blue_counts[heights - 12]) >= .54 * 12 * strip_width)
                       & ((cyan_counts[heights + 10] - cyan_counts[heights]) >= .38 * 10 * strip_width)]
        if previous is not None:
            shifts = rows[:, None] - previous
            rows = rows[np.any((shifts >= -5) & (shifts <= 16), axis=1)]
        if not rows.size:
            # A connected track can run below the image. Its top must still reach the lower edge.
            return (x >= patch.width // 2 and previous is not None and previous[-1] >= patch.height - 14
                    and np.mean(blue[-6:, strip] > 0) >= .55)
        previous = rows
    return True


def terrace_return_console(image):
    """Locate the yellow four-arrow console, excluding ordinary gold scenery."""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)))[220:350, 245:820]
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (17, 110, 207), (40, 255, 255))
    dark_gold = cv2.inRange(hsv, (15, 118, 75), (34, 255, 196))
    _, _, regions, _ = cv2.connectedComponentsWithStats(gold)
    matches = []
    for x, y, width, height, area in regions[1:]:
        if not (25 <= width <= 43 and 19 <= height <= 34 and 1.16 <= width / height <= 1.65
                and area >= .60 * width * height):
            continue
        cross = dark_gold[y:y + height, x:x + width]
        cx, cy = width // 2, height // 2
        if (np.count_nonzero(np.any(cross[3:-3, cx - 2:cx + 3], axis=1)) >= .65 * height
                and np.count_nonzero(np.any(cross[cy - 2:cy + 3, 5:-5], axis=0)) >= .55 * width):
            matches.append((245 + x + width / 2) / 960)
    return matches[0] if len(matches) == 1 else None


@dataclass(frozen=True)
class TerraceReturnTakeoff:
    edge: tuple[int, int]
    orb: tuple[int, int]
    player_x: int
    scale: float

    @property
    def distance(self):
        return (self.edge[0] - self.player_x) / self.scale

    def matches(self, other):
        if other is None or self.scale != other.scale or abs(self.player_x - other.player_x) > 5:
            return False
        return all(abs(a - b) <= 5 for a, b in zip(self.edge + self.orb, other.edge + other.orb))


def _terrace_return_rails(hsv):
    top = 250
    blue = cv2.inRange(hsv[top:421], (106, 118, 126), (132, 255, 255))
    blue = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((3, 9), dtype=np.uint8))
    blue = cv2.morphologyEx(blue, cv2.MORPH_OPEN, np.ones((3, 39), dtype=np.uint8))
    _, _, rails, _ = cv2.connectedComponentsWithStats(blue)
    return [(int(x), int(x + w - 1), int(y + top)) for x, y, w, h, area in rails[1:]
            if w >= 86 and 4 <= h <= 27 and area >= .30 * w * h]


def _terrace_return_player(hsv, left, right, floor, scale):
    # 贴地的灰白头盔和相邻的绿色气流须同时出现。
    top = floor - round(54 * scale)
    origin = max(0, left - 40)
    patch = hsv[top - 10:floor, origin:min(960, right + 40)]
    head = (cv2.inRange(patch, (0, 0, 151), (179, 87, 251)) > 0).astype(np.float32)
    trail = cv2.inRange(patch, (68, 36, 178), (99, 255, 255))
    trail = cv2.morphologyEx(trail, cv2.MORPH_CLOSE, np.ones((3, 4), dtype=np.uint8))
    _, _, regions, centers = cv2.connectedComponentsWithStats(trail)
    inner = cv2.boxFilter(head, -1, (round(18 * scale), round(17 * scale)))
    outer = cv2.boxFilter(head, -1, (round(40 * scale), round(36 * scale)))
    scores = inner - .45 * outer
    y0, y1 = 10 + round(5 * scale), 10 + round(25 * scale)
    candidates = []
    for (_, _, w, h, area), (cx, cy) in zip(regions[1:], centers[1:]):
        if not (5 * scale <= w <= 46 * scale and 12 * scale <= h <= 46 * scale and area >= 62 * scale**2):
            continue
        if not 9 * scale <= patch.shape[0] - cy <= 43 * scale:
            continue
        for side in (-1, 1):
            start, end = sorted((round(cx + side * 19 * scale), round(cx + side * 48 * scale)))
            start, end = max(start, left - origin), min(end, right - origin)
            if start >= end:
                continue
            band = scores[y0:y1, start:end]
            y, x = np.unravel_index(np.argmax(band), band.shape)
            if band[y, x] >= .27 and inner[y + y0, x + start] >= .48:
                candidates.append((float(band[y, x]), int(origin + start + x)))
    if not candidates:
        return None
    score, player = max(candidates)
    return None if any(abs(player - x) > 11 * scale and score - value < .08 for value, x in candidates) else player


def terrace_return_takeoff(image) -> TerraceReturnTakeoff | None:
    """识别已换窗的左岸。冲刺球后的金币只在解谜后出现。坐标统一为 960×540。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    matches = []
    for left, edge, top in _terrace_return_rails(hsv):
        if not 116 <= edge <= 670:
            continue
        leg = hsv[top + 36:top + 76, edge - 17:edge - 5]
        teal = cv2.inRange(leg, (83, 78, 102), (109, 255, 255))
        if np.mean(teal > 0) < .36:
            continue
        for scale in (1.0, .57):
            orb = _terrace_return_first_orb(hsv, edge, top, scale)
            if orb is None:
                continue
            player = _terrace_return_player(hsv, max(left, edge - round(145 * scale)), edge + 4, top, scale)
            if player is not None and player < edge:
                matches.append(TerraceReturnTakeoff((edge, top), orb, player, scale))
    return matches[0] if len(matches) == 1 else None


def _terrace_return_first_orb(hsv, edge, floor, scale):
    left = edge + round(216 * scale)
    top = floor - round(78 * scale)
    coin_band = hsv[top:floor - round(21 * scale), left:min(960, edge + round(355 * scale))]
    if not coin_band.size:
        return None
    coins = cv2.inRange(coin_band, (11, 103, 188), (39, 255, 255))
    coins = cv2.morphologyEx(coins, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(coins)
    centers = sorted((left + xc + w // 2, top + yc + h // 2) for xc, yc, w, h, pixels in regions[1:]
                     if 13 * scale <= w <= 38 * scale and 14 * scale <= h <= 31 * scale and pixels >= .48 * w * h)
    matches = []
    for (coin_x, coin_y), (next_x, next_y) in zip(centers, centers[1:]):
        if not (231 * scale <= coin_x - edge <= 275 * scale and 48 * scale <= next_x - coin_x <= 75 * scale
                and abs(coin_y - next_y) <= 5):
            continue
        orb_x = coin_x - round(60 * scale)
        ring = hsv[coin_y - round(18 * scale):coin_y + round(19 * scale),
                   orb_x - round(16 * scale):orb_x + round(30 * scale)]
        cyan = cv2.inRange(ring, (83, 102, 177), (112, 255, 255))
        if cv2.countNonZero(cyan) >= 95 * scale**2:
            matches.append((int(orb_x), int(coin_y)))
    return matches[0] if len(matches) == 1 else None


@dataclass(frozen=True)
class TerraceReturnExit:
    pipe: tuple[int, int]
    trail_x: int | None

    @property
    def distance(self):
        return None if self.trail_x is None else self.pipe[0] - self.trail_x

    def matches(self, other):
        return (other is not None and self.distance is not None and other.distance is not None
                and abs(self.distance - other.distance) <= 7
                and all(abs(a - b) <= 8 for a, b in zip(self.pipe, other.pipe)))


def terrace_return_exit(image, *, expected_pipe=None) -> TerraceReturnExit | None:
    """定位右岸宽轨道末端的横向发光管口，使用贴地的角色气流测距。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    candidates = []
    for left, right, floor in _terrace_return_rails(hsv):
        if right - left < 146:
            continue
        x0, y0 = right - 124, floor - 76
        glow = cv2.inRange(hsv[y0:floor + 3, x0:right + 8], (132, 73, 150), (172, 255, 255))
        glow = cv2.morphologyEx(glow, cv2.MORPH_CLOSE, np.ones((3, 4), dtype=np.uint8))
        _, _, openings, centers = cv2.connectedComponentsWithStats(glow)
        for (_, y, width, height, area), (cx, _) in zip(openings[1:], centers[1:]):
            x = x0 + round(cx)
            occluded = expected_pipe is not None and abs(x - expected_pipe[0]) <= 15 and abs(floor - expected_pipe[1]) <= 9
            if not ((8 if occluded else 14) <= width <= 57 and (19 if occluded else 30) <= height <= 72
                    and area >= (120 if occluded else 230) and 14 <= right - x <= 105
                    and -5 <= floor - (y0 + y + height) <= 17):
                continue
            casing = cv2.inRange(hsv[floor - 46:floor - 7, x + 25:x + 54],
                                 (108, 110, 130), (133, 255, 255))
            if casing.size and np.mean(casing > 0) >= .46:
                candidates.append(TerraceReturnExit((int(x), int(floor)),
                                                     _terrace_return_exit_trail(hsv, left, x, floor)))
    return candidates[0] if len(candidates) == 1 else None


def _terrace_return_exit_trail(hsv, left, pipe_x, floor):
    x0 = max(left + 10, pipe_x - 224)
    trail = cv2.inRange(hsv[floor - 59:floor, x0:pipe_x + 10], (68, 36, 178), (99, 255, 255))
    trail = cv2.morphologyEx(trail, cv2.MORPH_CLOSE, np.ones((3, 4), dtype=np.uint8))
    _, _, regions, centers = cv2.connectedComponentsWithStats(trail)
    matches = [x0 + round(x) for (_, _, width, height, area), (x, y) in zip(regions[1:], centers[1:])
               if 8 <= width <= 33 and 19 <= height <= 46 and 95 <= area <= 750 and 15 <= 59 - y <= 35]
    return matches[0] if len(matches) == 1 else None


TERRACE_WINDOW_TOP_LEFT = (445, 128)
TERRACE_WINDOW_TOP_RIGHT = (550, 128)
TERRACE_WINDOW_BOTTOM = (550, 267)


def terrace_window_order(image):
    """Return the vertical orb directions only for the terrace's three-window layout."""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    cyan = cv2.inRange(hsv, (77, 85, 150), (115, 255, 255))
    selected = cv2.inRange(hsv, (0, 0, 223), (179, 39, 255))
    brackets = cyan | selected

    def count(x, y, half_width, half_height, mask=cyan):
        return np.count_nonzero(mask[y - half_height:y + half_height + 1, x - half_width:x + half_width + 1])

    for x, y in (TERRACE_WINDOW_TOP_LEFT, TERRACE_WINDOW_TOP_RIGHT, TERRACE_WINDOW_BOTTOM):
        if any(count(x + dx, y + dy, 6, 6, brackets) < 26 for dx in (-51, 51) for dy in (-51, 51)):
            return None
    x, y = TERRACE_WINDOW_TOP_RIGHT
    if count(x + 23, y, 6, 9) < 36:
        return None

    directions = []
    for x, y in (TERRACE_WINDOW_TOP_LEFT, TERRACE_WINDOW_BOTTOM):
        above = count(x, y - 23, 10, 6)
        below = count(x, y + 23, 10, 6)
        if count(x, y, 13, 13) < 120 or max(above, below) < 30 or abs(above - below) < 27:
            return None
        directions.append("up" if above > below else "down")
    return tuple(directions)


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


def _side_scroll_doors(rgb, *, rows=(100, 364), color_gap=65):
    red, green, blue = np.moveaxis(rgb, 2, 0)
    frame = ((red >= 205) & (red - green >= color_gap) & (blue - green >= color_gap - 7)).astype(np.uint8)
    frame[:rows[0]] = frame[rows[1]:] = 0
    frame = cv2.morphologyEx(frame, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(frame)
    for x, y, w, h, area in regions[1:]:
        if 27 <= w <= 100 and 40 <= h <= 105 and area >= 290:
            core = rgb[y + h // 4:y + h, x + w // 4:x + 3 * w // 4]
            if np.mean((core[:, :, 2] - core[:, :, 0] > 24) & (core[:, :, 2] > 104)) >= .17:
                yield x, y, w, h


def side_scroll_door(image):
    """定位横版关卡中带青色漩涡的粉色门。"""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)), dtype=np.int16)
    door = next(_side_scroll_doors(rgb), None)
    return int(2 * door[0] + door[2]) if door is not None else None


TERRACE_PLAYER_X = 1102


def terrace_portal(image):
    """定位与角色相连的黄绿出口平台上的传送门，坐标按 1080p 返回。"""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)), dtype=np.int16)
    hsv = cv2.cvtColor(rgb.astype(np.uint8), cv2.COLOR_RGB2HSV)
    platforms = cv2.inRange(hsv, (20, 152, 147), (74, 255, 255))
    portals = []
    for x, y, width, height in _side_scroll_doors(rgb):
        center = x + width // 2
        player = TERRACE_PLAYER_X // 2
        if abs(center - player) > 154:
            continue
        bottom = y + height
        left, right = min(center, player) - 7, max(center, player) + 8
        # 门框下半截为浅粉和蓝色，饱和度不足时粉色轮廓会提前结束。
        for shift in range(0, 22, 3):
            patch = platforms[bottom - 7 + shift:bottom + 15 + shift, left:right]
            supported = (patch > 0).sum(axis=0) >= 5
            # 平台之间的空隙不能算作支撑，允许平台格缝占少量像素。
            gap_width = np.diff(np.flatnonzero(np.r_[True, supported, True])).max()
            if supported[:15].mean() >= .75 and supported[-15:].mean() >= .75 and gap_width <= 9:
                portals.append((int(2 * x + width), int(2 * y)))
                break
    return portals[0] if len(portals) == 1 else None


def terrace_shaft_portal(image) -> tuple[int, int] | None:
    """识别蓝色方块上方、贯穿竖井宽度的黄绿色平台与本层传送门。"""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)), dtype=np.int16)
    hsv = cv2.cvtColor(rgb.astype(np.uint8), cv2.COLOR_RGB2HSV)
    green = cv2.inRange(hsv[308:383, 92:868], (20, 145, 148), (77, 255, 255))
    floor_rows = 308 + np.flatnonzero(np.mean(green > 0, axis=1) >= .74)
    if len(floor_rows) < 5 or floor_rows[-1] - floor_rows[0] > 29:
        return None
    portals = []
    for x, y, width, height in _side_scroll_doors(rgb, rows=(203, 370), color_gap=50):
        center = int(2 * x + width)
        if 785 <= center <= 1135 and -6 <= floor_rows[0] - (y + height) <= 39:
            portals.append((center, 2 * int(y)))
    return portals[0] if len(portals) == 1 else None


@dataclass(frozen=True)
class TerraceRoofPipe:
    pipe: tuple[int, int]
    player: tuple[int, int] | None


def _roof_pipe_player(hsv):
    left, top = 321, 119
    trail = cv2.inRange(hsv[top:390, left:637], (68, 31, 174), (99, 255, 255))
    trail = cv2.morphologyEx(trail, cv2.MORPH_CLOSE, np.ones((5, 9), dtype=np.uint8))
    _, _, regions, centers = cv2.connectedComponentsWithStats(trail)
    trails = [(left + round(x), top + round(y)) for (_, _, w, h, area), (x, y) in zip(regions[1:], centers[1:])
              if 12 <= w <= 43 and 14 <= h <= 50 and 112 <= area <= 1025]
    if not trails:
        return None
    gray = (cv2.inRange(hsv, (0, 0, 146), (179, 77, 255)) > 0).astype(np.float32)
    inner = cv2.boxFilter(gray, -1, (22, 21))
    outer = cv2.boxFilter(gray, -1, (44, 37))
    candidates = []
    # 镜头随朝向平移。头盔应在拖尾的一侧，并且靠近当前镜头可见的角色站位。
    camera_centers = (402, 480, 553)
    for trail_x, trail_y in trails:
        for sign in (-1, 1):
            for dx in range(23, 44):
                x = trail_x + sign * dx
                displacement = min(abs(x - center) for center in camera_centers)
                if displacement > 27:
                    continue
                first, last = trail_y - 23, trail_y
                scores = inner[first:last, x] - .45 * outer[first:last, x] - .008 * displacement
                best = int(np.argmax(scores))
                y = first + best
                if inner[y, x] >= .61 and scores[best] >= .27:
                    candidates.append((scores[best], (2 * x, 2 * y)))
    return max(candidates)[1] if candidates else None


def terrace_roof_pipe(image) -> TerraceRoofPipe | None:
    """在传送门另一侧，定位蓝色砖阶顶端的蓝紫色发光平台。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    top = 104
    blue = cv2.inRange(hsv[top:397], (113, 162, 151), (131, 255, 255))
    blue = cv2.morphologyEx(blue, cv2.MORPH_OPEN, np.ones((3, 41), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(blue)
    pipes = []
    for x, y, width, height, area in regions[1:]:
        if not (85 <= width <= 132 and 29 <= height <= 55 and area >= .58 * width * height):
            continue
        base = top + y + height
        below = hsv[base + 4:base + 33, x + 5:x + width - 5]
        tiles = cv2.inRange(below, (91, 79, 120), (120, 255, 255))
        if np.mean(tiles > 0) >= .62:
            pipes.append((int(2 * x + width), 2 * int(top + y)))
    return TerraceRoofPipe(pipes[0], _roof_pipe_player(hsv)) if len(pipes) == 1 else None


@dataclass(frozen=True)
class TerraceUpgradeGate:
    door: tuple[int, int]
    floor: tuple[int, int, int]  # 左端、右端和顶面，1080p 坐标。


def _terrace_orange_platforms(hsv, top, bottom, saturation, coverage):
    mask = cv2.inRange(hsv[top:bottom], (4, saturation, 217), (32, 255, 255))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 9), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(mask)
    return [(int(x), int(y + top), int(width), int(height)) for x, y, width, height, area in regions[1:]
            if 138 <= width <= 216 and 24 <= height <= 55 and area >= coverage * width * height]


def terrace_upgrade_gate(image) -> TerraceUpgradeGate | None:
    """识别升级后上下对齐的橙色平台，以及上平台的粉色传送门。"""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)), dtype=np.int16)
    doors = list(_side_scroll_doors(rgb, rows=(35, 257), color_gap=40))
    if not doors:
        return None
    hsv = cv2.cvtColor(rgb.astype(np.uint8), cv2.COLOR_RGB2HSV)

    lower = _terrace_orange_platforms(hsv, 324, 480, 130, .76)
    upper = _terrace_orange_platforms(hsv, 76, 260, 64, .68)
    matches = []
    for x, y, width, height in doors:
        center = x + width // 2
        for upper_x, upper_y, upper_width, _ in upper:
            if abs(center - (upper_x + upper_width / 2)) > 28 or abs(y + height - upper_y) > 16:
                continue
            for low_x, low_y, low_width, _ in lower:
                if (abs((low_x + low_width / 2) - (upper_x + upper_width / 2)) <= 31
                        and 205 <= low_y - upper_y <= 310):
                    matches.append(TerraceUpgradeGate((int(2 * center), int(2 * y)),
                                                       (2 * low_x, 2 * (low_x + low_width), 2 * low_y)))
    return matches[0] if len(matches) == 1 else None


def terrace_upgrade_portal(image) -> tuple[int, int] | None:
    """识别与角色同层、坐落在橙色平台上的传送门。"""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)), dtype=np.int16)
    doors = list(_side_scroll_doors(rgb, rows=(174, 444), color_gap=40))
    if not doors:
        return None
    hsv = cv2.cvtColor(rgb.astype(np.uint8), cv2.COLOR_RGB2HSV)
    platforms = _terrace_orange_platforms(hsv, 240, 458, 64, .68)
    matches = set()
    for x, y, width, height in doors:
        center = int(x + width // 2)
        if abs(center - 480) > 80:
            continue
        for platform_x, platform_y, platform_width, _ in platforms:
            if abs(center - (platform_x + platform_width / 2)) <= 30 and abs(y + height - platform_y) <= 14:
                matches.add((2 * center, int(2 * y)))
    return next(iter(matches)) if len(matches) == 1 else None


def _shaft_orb_cores(hsv, x0, x1, y0, y1):
    core = cv2.inRange(hsv[y0:y1, x0:x1], (108, 95, 165), (146, 255, 255))
    _, _, shapes, centers = cv2.connectedComponentsWithStats(core)
    return [(round(2 * (x0 + x)), round(2 * (y0 + y)))
            for (_, _, w, h, area), (x, y) in zip(shapes[1:], centers[1:])
            if 13 <= w <= 30 and 14 <= h <= 35 and area >= 150]


def terrace_shaft_entry(image) -> tuple[int, int] | None:
    """竖井底板、单向横挡与其上方的冲刺球必须同时出现。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    floor = cv2.inRange(hsv[410:434, 248:710], (94, 112, 120), (132, 255, 255))
    rail = cv2.inRange(hsv[273:298, 239:416], (101, 43, 141), (123, 121, 255))
    if np.mean(floor > 0) < .60 or np.mean(rail > 0) < .66:
        return None

    arrow = cv2.inRange(hsv[266:302, 201:237], (23, 137, 180), (84, 255, 255))
    _, _, marks, _ = cv2.connectedComponentsWithStats(arrow)
    if not any(13 <= w <= 28 and 13 <= h <= 28 and area >= 115 for _, _, w, h, area in marks[1:]):
        return None

    orbs = _shaft_orb_cores(hsv, 447, 513, 133, 205)
    return orbs[0] if len(orbs) == 1 else None


@dataclass(frozen=True)
class TerraceShaftPlatform:
    orb: tuple[int, int | None]
    player_x: int
    floor_y: int
    boosted: bool = False
    fixed_orb: tuple[int, int] | None = None


def _shaft_standing_player(hsv, floor_y, left=405, right=564):
    top = floor_y - 60
    patch = hsv[top:floor_y - 20, left:right]
    head = cv2.inRange(patch, (0, 0, 165), (179, 90, 233))
    _, _, shapes, centers = cv2.connectedComponentsWithStats(head)
    trail = cv2.inRange(hsv[top:floor_y - 4], (76, 62, 208), (99, 255, 255))
    trail = cv2.morphologyEx(trail, cv2.MORPH_OPEN, np.ones((5, 1), dtype=np.uint8))
    candidates = []
    for (_, _, w, h, area), (cx, cy) in zip(shapes[1:], centers[1:]):
        if not (15 <= w <= 27 and 15 <= h <= 29 and 117 <= area <= 420):
            continue
        x, y = left + round(cx), round(cy)
        beside = trail[y - 2:y + 24]
        if max(np.count_nonzero(beside[:, x - 38:x - 10]), np.count_nonzero(beside[:, x + 10:x + 38])) >= 55:
            candidates.append(2 * x)
    return candidates[0] if len(candidates) == 1 else None


def _shaft_boost_orbs(hsv, left, right, top, bottom):
    patch = hsv[top:bottom, left:right]
    glow = cv2.inRange(patch, (0, 60, 192), (27, 255, 255))
    glow |= cv2.inRange(patch, (157, 60, 192), (179, 255, 255))
    glow = cv2.morphologyEx(glow, cv2.MORPH_CLOSE, np.ones((5, 3), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(glow)
    return [(int(left + x + w // 2), int(top + y + h - 15))
            for x, y, w, h, area in regions[1:]
            if 23 <= w <= 53 and 44 <= h <= 80 and area >= 650]


def _shaft_green_pad(patch):
    green = cv2.inRange(patch, (21, 118, 140), (78, 255, 255))
    return np.count_nonzero(np.mean(green > 0, axis=1) >= .40) >= 4


def _shaft_supported_orb(hsv, x, y):
    return y + 9 < hsv.shape[0] and _shaft_green_pad(hsv[y + 9:y + 43, x - 20:x + 21])


def _shaft_boosted_platform_orb(hsv, floor_y):
    # 两翼的冲刺球随蓝色载具上下移动，中间偏右的球相对地板固定。
    balls = _shaft_boost_orbs(hsv, 262, 710, max(0, floor_y - 370), floor_y - 54)
    fixed = [(x, y) for x, y in balls if 548 <= x <= 590 and 220 <= floor_y - y <= 285
             and _shaft_supported_orb(hsv, x, y)]
    if len(fixed) != 1:
        return None
    fixed_x, fixed_y = fixed[0]
    anchor = (2 * fixed_x, 2 * fixed_y)
    wings = [(x, y) for x, y in balls if 90 <= floor_y - y <= 340]
    left_wing = [(x, y) for x, y in wings if 279 <= x <= 345]
    right_wing = [(x, y) for x, y in wings if 630 <= x <= 690]
    if len(right_wing) == 1 and (not left_wing or any(abs(y - right_wing[0][1]) <= 16 for _, y in left_wing)):
        x, y = right_wing[0]
        return (2 * x, 2 * y), anchor
    # 载具升出画面时只允许按固定球估计走位，纵坐标为空会禁止冲刺。
    return (anchor[0] + 158, None), anchor


def _shaft_green_floor(hsv):
    floor = cv2.inRange(hsv[386:442, 248:711], (21, 118, 140), (78, 255, 255))
    rows = np.flatnonzero(np.mean(floor > 0, axis=1) >= .72)
    if len(rows) < 5 or rows[-1] - rows[0] > 24:
        return None
    floor_y = int(rows[0]) + 386
    walls = cv2.inRange(hsv[floor_y - 95:floor_y - 28], (96, 66, 47), (112, 230, 186))
    if min(np.mean(walls[:, 219:236] > 0), np.mean(walls[:, 721:740] > 0)) < .65:
        return None
    return floor_y


def terrace_shaft_platform(image) -> TerraceShaftPlatform | None:
    """确认竖井的绿平台、站立角色和上方的普通或增幅冲刺球。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    floor_y = _shaft_green_floor(hsv)
    if floor_y is None:
        return None
    boost = _shaft_boosted_platform_orb(hsv, floor_y)
    if boost is not None:
        player_x = _shaft_standing_player(hsv, floor_y, 240, 719)
        wing, fixed = boost
        return (TerraceShaftPlatform(wing, player_x, 2 * floor_y, boosted=True, fixed_orb=fixed)
                if player_x is not None else None)
    orbs = _shaft_orb_cores(hsv, 415, 546, floor_y - 290, floor_y - 125)
    player_x = _shaft_standing_player(hsv, floor_y)
    return TerraceShaftPlatform(orbs[0], player_x, 2 * floor_y) if len(orbs) == 1 and player_x is not None else None


@dataclass(frozen=True)
class TerraceShaftIce:
    block: tuple[int, int]
    player_x: int


def terrace_shaft_ice(image) -> TerraceShaftIce | None:
    """识别冲破灰石后，顶部绿平台上方的蓝色方块和地面站位。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    floor = _shaft_green_floor(hsv)
    if floor is None:
        return None
    left, top = 479, floor - 348
    blue = cv2.inRange(hsv[top:floor - 138, left:649], (84, 90, 165), (101, 255, 255))
    blue = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((7, 7), dtype=np.uint8))
    _, labels, regions, _ = cv2.connectedComponentsWithStats(blue)
    blocks = []
    for label, (x, y, width, height, area) in enumerate(regions[1:], 1):
        if not (85 <= width <= 140 and 81 <= height <= 125 and area / (width * height) >= .53):
            continue
        filled = labels[y:y + height, x:x + width] == label
        # 方块旁边的光效可能粘在同一轮廓上，按主体的高覆盖列取横向中心。
        columns = np.flatnonzero(np.mean(filled, axis=0) >= .55)
        if len(columns) < 70 or abs(int(columns[-1] - columns[0] + 1) - height) > 19:
            continue
        blocks.append((2 * (left + int(x)) + int(columns[0] + columns[-1] + 1),
                       2 * (top + int(y + height))))
    if len(blocks) != 1:
        return None
    player = _shaft_standing_player(hsv, floor, 278, 718)
    return TerraceShaftIce(blocks[0], player) if player is not None else None


@dataclass(frozen=True)
class TerraceShaftCrown:
    orb: tuple[int, int]
    roof_y: int
    player: tuple[int, int] | None


def _shaft_crown_player(hsv, orb_x, orb_y, roof_y):
    left, top = orb_x - 34, roof_y + 5
    patch = hsv[top:min(orb_y + 235, 513), left:orb_x + 35]
    head = cv2.inRange(patch, (0, 0, 135), (179, 108, 240))
    cape = cv2.inRange(patch, (0, 30, 26), (179, 255, 145))
    _, _, regions, centers = cv2.connectedComponentsWithStats(head)
    players = []
    for (sx, sy, width, height, area), (x, y) in zip(regions[1:], centers[1:]):
        if not (14 <= width <= 34 and 15 <= height <= 33 and 128 <= area <= 465):
            continue
        if abs(left + x - orb_x) > 19:
            continue
        below_and_beside = cape[sy + 5:sy + height + 26, max(0, sx - 20):sx + width + 20]
        if cv2.countNonZero(below_and_beside) >= 135:
            players.append((round(2 * (left + x)), round(2 * (top + y))))
    return players[0] if len(players) == 1 else None


def terrace_shaft_crown(image) -> TerraceShaftCrown | None:
    """用顶部灰石横梁与两个固定底座确认竖井上段，再找角色落点。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    wall = cv2.inRange(hsv[166:280], (96, 66, 47), (112, 230, 186))
    if min(np.mean(wall[:, 221:235] > 0), np.mean(wall[:, 722:737] > 0)) < .62:
        return None
    stone = cv2.inRange(hsv[8:191, 275:614], (0, 0, 119), (179, 105, 245))
    stone_rows = np.flatnonzero(np.mean(stone > 0, axis=1) >= .76) + 8
    bands = np.split(stone_rows, np.flatnonzero(np.diff(stone_rows) > 1) + 1)
    roofs = [int(band[-1]) + 1 for band in bands if 19 <= len(band) <= 49
             and _shaft_green_pad(hsv[max(0, band[0] - 21):band[0], 277:609])]
    if len(roofs) != 1:
        return None
    roof = roofs[0]
    upper = [(x, y) for x, y in _shaft_boost_orbs(hsv, 530, 610, roof + 20, roof + 147)
             if 548 <= x <= 590 and 58 <= y - roof <= 117 and _shaft_supported_orb(hsv, x, y)
             and _shaft_green_pad(hsv[y + 181:y + 222, 369:405])]
    if len(upper) != 1:
        return None
    x, y = upper[0]
    return TerraceShaftCrown((2 * x, 2 * y), 2 * roof, _shaft_crown_player(hsv, x, y, roof))


def terrace_shaft_fork(image) -> tuple[int, int] | None:
    """识别下球反复向上弹射时，竖井中轴与两翼的四颗冲刺球。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    walls = cv2.inRange(hsv[260:350], (96, 66, 47), (112, 230, 186))
    if min(np.mean(walls[:, 219:236] > 0), np.mean(walls[:, 721:740] > 0)) < .65:
        return None
    # At the top of the bounce the lower core is flush with the viewport edge.
    center = _shaft_orb_cores(hsv, 451, 510, 14, hsv.shape[0])
    if len(center) != 2:
        return None
    upper, lower = sorted(center, key=lambda point: point[1])
    if abs(upper[0] - lower[0]) > 18 or not 765 <= lower[1] - upper[1] <= 851:
        return None
    x, y = upper[0] // 2, upper[1] // 2 + 163
    for side_x in (x - 141, x + 137):
        wing = hsv[y - 24:y + 24, side_x - 18:side_x + 18]
        purple = cv2.inRange(wing, (106, 65, 150), (153, 255, 255))
        if cv2.countNonZero(purple) < 185:
            return None
    return upper


def terrace_shaft_bounce_peak(image, upper) -> bool:
    """上球下方可见角色头部和披风时，确认下球弹射已接近最高点。"""
    x, y = upper[0] // 2, upper[1] // 2
    left, top = x - 44, y + 144
    rgb = np.asarray(image.convert("RGB").resize((960, 540)))
    patch = cv2.cvtColor(rgb[top:min(y + 249, 540), left:x + 44], cv2.COLOR_RGB2HSV)
    head = cv2.inRange(patch, (0, 0, 135), (179, 103, 237))
    cape = cv2.inRange(patch, (0, 40, 28), (179, 255, 139))
    _, _, regions, centers = cv2.connectedComponentsWithStats(head)
    candidates = 0
    for (sx, sy, width, height, area), (cx, cy) in zip(regions[1:], centers[1:]):
        if not (14 <= width <= 33 and 15 <= height <= 32 and 130 <= area <= 420):
            continue
        if abs(left + cx - x) > 24 or not 340 <= 2 * (top + cy - y) <= 405:
            continue
        below = cape[sy + height - 5:sy + height + 31, max(0, sx - 14):sx + width + 14]
        if cv2.countNonZero(below) >= 140:
            candidates += 1
    return candidates == 1


def _terrace_landing_deck(hsv):
    sky = cv2.inRange(hsv[291:365, 305:655], (88, 70, 145), (117, 255, 255))
    if np.mean(sky > 0) < .32:
        return False
    wood = cv2.inRange(hsv[466:529, 308:652], (3, 85, 48), (23, 232, 194))
    return np.mean(wood > 0) >= .64


def terrace_deck_marker(image):
    """识别第一扇传送门后的木地板，确认任务标记方向有可步行的地面。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    if not _terrace_landing_deck(hsv):
        return None
    markers = [point for _, point, _ in _world_markers(image) if 200 <= point[1] <= 440]
    if len(markers) != 1:
        return None
    x, _ = markers[0]
    return round(float(x))


@dataclass(frozen=True)
class TerraceDeckPickup:
    platform: tuple[int, int, int]  # 左端、右端和顶面，1080p 坐标。
    pickup: tuple[int, int]


def _deck_upgrade_center(hsv, left, right, top, bottom):
    """在搜索区内配对道具边框的两条横边和两条竖边。"""
    if right - left <= 50 or bottom - top <= 44:
        return None
    patch = hsv[top:bottom, left:right]
    rim = cv2.inRange(patch, (0, 0, 225), (180, 112, 255)).astype(np.float32) / 255
    warm = cv2.inRange(patch, (7, 78, 189), (44, 255, 255)).astype(np.float32) / 255
    horizontal = cv2.dilate(cv2.blur(rim, (26, 1)), np.ones((11, 1), dtype=np.uint8))
    vertical = cv2.dilate(cv2.blur(rim, (1, 20)), np.ones((1, 15), dtype=np.uint8))
    center = cv2.blur(warm, (25, 19))[22:-22, 25:-25]
    # 白框发光会随动画变化，允许其中一边短暂变暗。
    sides = np.stack((horizontal[6:-38, 25:-25], horizontal[38:-6, 25:-25],
                      vertical[22:-22, 7:-43], vertical[22:-22, 43:-7]))
    valid = ((sides >= .42).sum(axis=0) >= 3) & (sides.min(axis=0) >= .22) & (center >= .36)
    if not valid.any():
        return None
    score = np.where(valid, sides.mean(axis=0) + .4 * center, 0)
    y, x = np.unravel_index(score.argmax(), score.shape)
    _, regions = cv2.connectedComponents((score >= .95 * score[y, x]).astype(np.uint8), connectivity=8)
    rows, columns = np.nonzero(regions == regions[y, x])
    return round(2 * (columns.mean() + left + 25)), round(2 * (rows.mean() + top + 22))


def terrace_deck_pickup(image):
    """从传送后的木地板定位橙色平台和正上方带四边白框的升级道具。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    if not _terrace_landing_deck(hsv):
        return None
    orange = cv2.inRange(hsv, (5, 137, 184), (33, 255, 255))
    platform_top = 285
    platforms = cv2.morphologyEx(orange[platform_top:429, :721], cv2.MORPH_CLOSE,
                                  np.ones((3, 7), dtype=np.uint8))
    _, _, platform_regions, _ = cv2.connectedComponentsWithStats(platforms, 8)
    matches = []
    for x, y, width, height, area in platform_regions[1:]:
        if not (44 <= width <= 280 and 20 <= height <= 67 and area >= .57 * width * height):
            continue
        x, y, width = int(x), int(y) + platform_top, int(width)
        pickup = _deck_upgrade_center(hsv, max(0, x - 12), min(728, x + width + 12),
                                      max(125, y - 160), y - 58)
        if pickup is not None:
            matches.append(TerraceDeckPickup((2 * x, 2 * (x + width), 2 * y), pickup))
    return matches[0] if len(matches) == 1 else None


def terrace_jump_wall(image):
    """读取首个冲刺教学墙：石块列以紫色、橙色方块收底。"""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    stone = cv2.inRange(hsv, (86, 23, 83), (120, 155, 232))
    stone[:, :50] = stone[:, 612:] = stone[370:] = 0
    columns = cv2.morphologyEx(stone, cv2.MORPH_OPEN, np.ones((25, 5), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(columns, 8)
    purple = cv2.inRange(hsv, (121, 83, 130), (169, 255, 255))
    orange = cv2.inRange(hsv, (6, 117, 168), (29, 255, 255))
    walls = []
    for x, y, w, h, area in regions[1:]:
        end = y + h
        if not (24 <= w <= 108 and h >= 74 and 215 <= end <= 370 and area >= .40 * w * h):
            continue
        violet_base = purple[end:end + 34, x:x + w]
        orange_base = orange[end + 23:end + 75, x:x + w]
        if np.mean(violet_base > 0) >= .23 and np.mean(orange_base > 0) >= .19:
            walls.append((2 * x, 2 * (x + w), 2 * end))
    return walls[0] if len(walls) == 1 else None


def terrace_jump_base(image):
    """首墙石块破碎后，定位下方紫橙底座和上方悬空的蓝色栏杆。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    orange = cv2.inRange(hsv, (6, 117, 168), (29, 255, 255))
    orange[:343] = orange[414:] = 0
    purple = cv2.inRange(hsv, (121, 75, 130), (169, 255, 255))
    rail = cv2.inRange(hsv, (86, 66, 69), (115, 240, 255))
    _, _, regions, _ = cv2.connectedComponentsWithStats(orange)
    bases = []
    for x, y, w, h, area in regions[1:]:
        if not (22 <= w <= 60 and 18 <= h <= 46 and area >= .48 * w * h):
            continue
        inner = slice(x + w // 5, x + 4 * w // 5)
        if np.mean(purple[y - 34:y - 7, inner] > 0) < .27:
            continue
        if np.mean(rail[85:156, inner] > 0) < .35 or np.mean(rail[202:284, inner] > 0) > .26:
            continue
        bases.append(2 * x + w)
    return bases[0] if len(bases) == 1 else None


def _terrace_springs(hsv, *, end=447):
    green = cv2.inRange(hsv, (34, 134, 182), (71, 255, 255))
    green[:205] = green[end:] = 0
    blue = cv2.inRange(hsv, (88, 69, 63), (125, 255, 255))
    _, _, regions, _ = cv2.connectedComponentsWithStats(green)
    springs = []
    for x, y, w, h, area in regions[1:]:
        if not (25 <= w <= 76 and 7 <= h <= 25 and w >= 1.8 * h and area >= .49 * w * h):
            continue
        if np.mean(blue[y + h:y + h + 6, x:x + w] > 0) >= .23:
            springs.append(((2 * x + w, 2 * y + h), x + w // 2, y))
    return springs, blue


def terrace_spring_course(image):
    """读取带蓝边的绿色弹板，以及弹板右边落地的蓝色通行墙。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    springs, blue = _terrace_springs(hsv)
    if not springs:
        return ()
    stone = cv2.inRange(hsv, (86, 23, 83), (120, 155, 232))
    landmarks = []
    for spring, center, level in springs:
        gate = None
        if 300 <= level <= 416:
            left, right = center + 73, min(925, center + 273)
            if left < right:
                down = blue[level - 96:level + 22, left:right]
                strong = (np.mean(down > 0, axis=0) >= .59).astype(np.uint8)[None, :]
                strong = cv2.morphologyEx(strong, cv2.MORPH_CLOSE, np.ones((1, 8), dtype=np.uint8))
                _, _, columns, _ = cv2.connectedComponentsWithStats(strong)
                edges = [(int(left + x), int(left + x + w)) for x, _, w, _, _ in columns[1:]
                         if 26 <= w <= 75]
                if len(edges) == 1:
                    x0, x1 = edges[0]
                    opening = stone[level - 174:level - 110, x0 + 4:x1 - 4]
                    upper_rail = blue[max(0, level - 334):level - 267, x0:x1]
                    clear = bool(np.mean(upper_rail > 0) >= .29 and np.mean(opening > 0) <= .15)
                    gate = (2 * x0, 2 * x1, clear)
        landmarks.append((spring, gate))
    return tuple(landmarks)


@dataclass(frozen=True)
class TerraceSpringWall:
    spring: tuple[int, int]
    wall: tuple[int, int, int, int]


def terrace_spring_wall(image, *, recovering=False):
    """只有在绿色弹板、灰墙和相接的蓝色地板同时可见时开始跟踪。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    springs, blue = _terrace_springs(hsv, end=521)
    min_x, min_y = (590, 660) if recovering else (1000, 835)
    springs = [(point, center) for point, center, _ in springs if min_x <= point[0] <= 1410 and point[1] >= min_y]
    if len(springs) != 1:
        return None
    spring, center = springs[0]
    left, right = center - 187, center - 78
    max_bottom = 324 if recovering else 298
    # 弹板到地板的相对高度固定。在地板附近量墙宽，避免墙顶连着的横梁干扰。
    scan_top = max(0, (int(spring[1]) - 500) // 2 - 114)
    stone = cv2.inRange(hsv[:max_bottom + 14, left:right], (86, 18, 100), (116, 100, 241))
    columns = cv2.morphologyEx(stone, cv2.MORPH_OPEN, np.ones((23, 5), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(columns[scan_top:])
    min_bottom = 75 if recovering else 140
    walls = []
    for x, y, w, h, area in regions[1:]:
        y += scan_top
        bottom = y + h
        if not (24 <= w <= 68 and h >= 72 and min_bottom <= bottom <= max_bottom and area >= .54 * w * h):
            continue
        if not 450 <= spring[1] - 2 * bottom <= 555:
            continue
        if y == scan_top and y > 0:
            core = columns[:y, x + w // 4:x + 3 * w // 4]
            occupied = np.mean(core > 0, axis=1) >= .55
            gaps = np.flatnonzero(~occupied)
            y = int(gaps[-1] + 1) if len(gaps) else 0
        x += left
        if np.mean(blue[bottom + 4:bottom + 31, x + 4:x + w - 4] > 0) >= .48:
            walls.append(tuple(map(int, (x, y, x + w, bottom))))
    if len(walls) != 1:
        return None
    return TerraceSpringWall(spring, tuple(2 * coordinate for coordinate in walls[0]))


@dataclass(frozen=True)
class TerraceBounce:
    wall: tuple[int, int, int, int]
    trail_y: int | None

    @property
    def height(self):
        return None if self.trail_y is None else self.wall[3] - self.trail_y

    @property
    def ready_to_dash(self) -> bool:
        _, top, edge, floor = self.wall
        return (self.trail_y is not None and 1014 <= edge <= 1140
                and top + 91 <= self.trail_y <= floor - 126)


def terrace_air_wall(image) -> TerraceBounce | None:
    """识别补跳后弹板不在画面时，灰墙、横梁和下方平台围成的缺口。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    gray = cv2.inRange(hsv, (86, 18, 100), (116, 100, 241))
    blue = cv2.inRange(hsv, (88, 69, 63), (125, 255, 255))
    x0, y0 = 380, 54
    vertical = cv2.morphologyEx(gray[y0:483, x0:584], cv2.MORPH_OPEN, np.ones((77, 5), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(vertical)
    walls = []
    for x, y, w, h, area in regions[1:]:
        x, y = int(x + x0), int(y + y0)
        edge, bottom = int(x + w), int(y + h)
        if not (24 <= w <= 54 and h >= 116 and 495 <= edge <= 570 and 280 <= bottom <= 455):
            continue
        if area < .64 * w * h:
            continue
        roof = gray[y - 5:y + 38, x - 119:x - 10]
        support = blue[bottom + 4:bottom + 25, x + 3:edge - 3]
        if np.mean(roof > 0) < .62 or np.mean(support > 0) < .65:
            continue
        wall = (2 * x, 2 * y, 2 * edge, 2 * bottom)
        walls.append(TerraceBounce(wall, _terrace_trail_height(hsv[0:, 524:601], wall)))
    return walls[0] if len(walls) == 1 else None


def terrace_roof_channel(image) -> tuple[int, int, int, int] | None:
    """识别右侧灰墙已破、角色位于灰石横梁下方的通道。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    gray = cv2.inRange(hsv, (86, 18, 100), (116, 100, 241))
    blue = cv2.inRange(hsv, (88, 69, 63), (125, 255, 255))
    x0, y0 = 396, 52
    slab = cv2.morphologyEx(gray[y0:254, x0:873], cv2.MORPH_OPEN, np.ones((3, 63), dtype=np.uint8))
    # 灰石的横缝会把同一排横梁切成数条，接合后再验证整排几何关系。
    slab = cv2.morphologyEx(slab, cv2.MORPH_CLOSE, np.ones((5, 1), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(slab)
    channels = []
    for x, y, w, h, area in regions[1:]:
        x, y = int(x + x0), int(y + y0)
        right, bottom = int(x + w), int(y + h)
        if not (170 <= w <= 269 and 28 <= h <= 61 and x + 14 <= 550 <= right - 27):
            continue
        if x == x0 or right == 873 or area < .66 * w * h:
            continue
        wall = blue[bottom + 10:bottom + 126, x - 24:x - 4]
        gap = gray[bottom + 12:bottom + 125, right - 31:right - 7]
        floor_y = bottom + 205
        floor = blue[floor_y - 7:floor_y + 22, 534:584]
        if np.mean(wall > 0) < .68 or np.mean(gap > 0) > .23 or np.mean(floor > 0) < .57:
            continue
        roof = (2 * x, 2 * y, 2 * right, 2 * bottom)
        trail_y = _terrace_trail_height(hsv[:, 524:601], (roof[0], roof[3], roof[2], 2 * floor_y))
        if trail_y is not None and roof[3] + 35 <= trail_y <= 2 * floor_y + 4:
            channels.append(roof)
    return channels[0] if len(channels) == 1 else None


def terrace_arc_base(image) -> int | None:
    """彩虹弧面下端接着黄色平台，左侧同时有蓝砖和高处的彩色弧线。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    blue = cv2.inRange(hsv, (88, 69, 63), (125, 255, 255))
    pink = cv2.inRange(hsv, (143, 67, 174), (179, 255, 255))
    x0, y0 = 437, 260
    yellow = cv2.inRange(hsv[y0:400, x0:866], (20, 146, 159), (60, 255, 255))
    deck = cv2.morphologyEx(yellow, cv2.MORPH_CLOSE, np.ones((4, 9), dtype=np.uint8))
    deck = cv2.morphologyEx(deck, cv2.MORPH_OPEN, np.ones((3, 37), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(deck)
    starts = []
    for x, y, w, h, area in regions[1:]:
        x, y = int(x + x0), int(y + y0)
        if not (121 <= w <= 242 and 5 <= h <= 28 and 462 <= x <= 601):
            continue
        if not 490 <= y * 2 <= 755 or area < .61 * w * h:
            continue
        if np.mean(blue[y + 6:y + 70, x - 24:x - 7] > 0) < .68:
            continue
        if np.count_nonzero(pink[y - 244:y - 91, x - 232:x - 120]) < 170:
            continue
        trail = _terrace_trail_height(hsv[:, 524:601], (0, 2 * (y - 105), 0, 2 * y))
        if trail is not None and 22 <= 2 * y - trail <= 140:
            starts.append(2 * x)
    return starts[0] if len(starts) == 1 else None


def terrace_arc_surface(image) -> bool:
    """沿弧面行走时画面会旋转，用角色脚下的彩色边缘和蓝砖确认站位。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    pink = cv2.inRange(hsv[:386, 178:825], (138, 67, 181), (179, 255, 255))
    if cv2.countNonZero(pink) < 190:
        return False
    blue = cv2.inRange(hsv, (88, 69, 63), (125, 255, 255)) > 0
    band = cv2.inRange(hsv, (27, 76, 218), (95, 255, 255)) | cv2.inRange(hsv, (135, 76, 218), (179, 255, 255))
    # 横滚时角色会暂时向左偏移，弧面中央也会投影成很薄的边线。
    for left, right, center in ((524, 601, 552), (478, 524, 488)):
        trail = _terrace_trail_height(hsv[:, left:right], (0, 480, 0, 700))
        if trail is None or not 528 <= trail <= 661:
            continue
        for y in range((trail + 39) // 2, min(386, (trail + 125) // 2)):
            edge = np.any(band[y - 6:y + 7] > 0, axis=0)
            if np.count_nonzero(edge[center - 30:center + 30]) < 39:
                continue
            for start, end in ((center - 75, center - 23), (center - 26, center + 26),
                               (center + 23, center + 75)):
                # 要求蓝砖和同一条彩边相接，允许弧面仅一侧保留足够厚度。
                supported = (np.mean(blue[y + 4:y + 20, start:end], axis=0) >= .55) & edge[start:end]
                if np.count_nonzero(supported) >= 23:
                    return True
    return False


def terrace_exit_wall(image) -> TerraceBounce | None:
    """定位弧面后木地板上方的灰石墙，底部为深蓝金属座。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    trail = _terrace_trail_height(hsv[:, 519:613], (0, 594, 0, 842))
    if trail is None or not 741 <= trail <= 856:
        return None
    wood = cv2.inRange(hsv[455:491, 285:671], (4, 48, 29), (26, 255, 180))
    if np.count_nonzero(wood) < .57 * wood.size:
        return None
    gray = cv2.inRange(hsv[145:328, :549], (86, 24, 81), (124, 156, 232))
    columns = (np.mean(gray > 0, axis=0) >= .67).astype(np.uint8)[np.newaxis, :]
    columns = cv2.morphologyEx(columns, cv2.MORPH_CLOSE, np.ones((1, 7), dtype=np.uint8))
    steel = cv2.inRange(hsv, (86, 48, 43), (127, 255, 237)) > 0
    stone = cv2.inRange(hsv, (86, 24, 115), (124, 110, 232)) > 0
    _, _, regions, _ = cv2.connectedComponentsWithStats(columns)
    walls = []
    for x, _, width, _, _ in regions[1:]:
        if not 26 <= width <= 100:
            continue
        edge = x + width
        inner = slice(x + width // 5, edge - width // 5)
        if np.mean(steel[371:434, inner]) < .45 or np.mean(steel[454:472, inner]) > .16:
            continue
        light_rows = np.mean(stone[:, inner], axis=1)
        contrasts = [(np.mean(light_rows[y - 16:y]) - np.mean(light_rows[y:y + 16]), y)
                     for y in range(282, 370)]
        contrast, seam = max(contrasts)
        if contrast >= .29:
            walls.append(TerraceBounce((int(2 * x), 260, int(2 * edge), 2 * seam), trail))
    return max(walls, key=lambda wall: wall.wall[2], default=None)


@dataclass(frozen=True)
class TerraceOrbPlatform:
    platform: tuple[int, int, int, int]
    orb: tuple[int, int]
    trail_y: int


def _terrace_blue_orbs(hsv, *, top=55):
    field = hsv[top:484]
    cyan = cv2.inRange(field, (83, 120, 191), (106, 255, 255))
    purple = cv2.inRange(field, (108, 103, 169), (143, 255, 255)) > 0
    # 圆环会被粒子和同色箭头切断。先认弧线，再用紫色球芯排除箭头和背景亮圈。
    circles = cv2.HoughCircles(cv2.GaussianBlur(cyan, (5, 5), 1.1), cv2.HOUGH_GRADIENT, 1.2, 33,
                              param1=90, param2=16, minRadius=13, maxRadius=28)
    if circles is None:
        return []
    orbs = []
    for cx, cy, radius in circles[0]:
        x, y, core = round(float(cx)), round(float(cy)), round(float(radius) * .48)
        if not (core <= x < field.shape[1] - core and core <= y < field.shape[0] - core):
            continue
        if np.mean(purple[y - core:y + core + 1, x - core:x + core + 1]) >= .60:
            orbs.append((2 * x, 2 * (y + top)))
    return orbs


@dataclass(frozen=True)
class TerraceOrbLift:
    orb: tuple[int, int]
    spring_y: int
    trail_y: int | None


def terrace_orb_lift(image) -> TerraceOrbLift | None:
    """定位一排连续弹板，以及指向正上方的冲刺球。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    springs, _ = _terrace_springs(hsv, end=519)
    candidates = sorted(point for point, _, _ in springs if 620 <= point[0] <= 1460 and 818 <= point[1] <= 1025)
    banks = []
    for spring in candidates:
        if banks and 44 <= spring[0] - banks[-1][-1][0] <= 92 and abs(spring[1] - banks[-1][-1][1]) <= 18:
            banks[-1].append(spring)
        else:
            banks.append([spring])
    banks = [bank for bank in banks if len(bank) >= 4]
    if len(banks) != 1:
        return None
    bank = banks[0]
    spring_y = bank[len(bank) // 2][1]
    targets = []
    for orb in _terrace_blue_orbs(hsv, top=17):
        x, y = orb
        if not (bank[0][0] - 65 <= x <= bank[-1][0] + 65 and 91 <= y <= 370 and spring_y - y >= 535):
            continue
        arrow = hsv[max(0, y // 2 - 55):y // 2 - 25, x // 2 - 20:x // 2 + 21]
        if cv2.countNonZero(cv2.inRange(arrow, (83, 109, 182), (106, 255, 255))) >= 65:
            targets.append(orb)
    if len(targets) != 1:
        return None
    trail = _terrace_trail_height(hsv[:, 516:611], (0, 320, 0, 900), hue_max=82)
    return TerraceOrbLift(targets[0], spring_y, trail)


def terrace_orb_wall(image) -> TerraceBounce | None:
    """识别角色悬在冲刺球之间、贴着下一堵灰石墙的站位。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    trail = _terrace_trail_height(hsv[:, 526:608], (0, 345, 0, 788), hue_max=82)
    if trail is None or not 448 <= trail <= 804:
        return None
    top = 91
    stone = cv2.inRange(hsv[top:453, 427:555], (86, 20, 106), (124, 123, 239))
    stone = cv2.morphologyEx(stone, cv2.MORPH_CLOSE, np.ones((7, 3), dtype=np.uint8))
    stone = cv2.morphologyEx(stone, cv2.MORPH_OPEN, np.ones((73, 5), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(stone)
    for x, y, width, height, area in regions[1:]:
        left, right = int(2 * (427 + x)), int(2 * (427 + x + width))
        ceiling, floor = int(2 * (top + y)), int(2 * (top + y + height))
        if not (26 <= width <= 70 and height >= 132 and area >= .61 * width * height):
            continue
        if not (974 <= right <= 1106 and ceiling + 42 <= trail <= floor - 52):
            continue
        orbs = _terrace_blue_orbs(hsv)
        ahead = any(105 <= left - ox <= 490 and abs(oy - trail) <= 280 for ox, oy in orbs)
        behind = any(68 <= ox - right <= 325 and abs(oy - trail) <= 320 for ox, oy in orbs)
        if ahead and behind:
            return TerraceBounce((left, ceiling, right, floor), trail)
    return None


def terrace_orb_platform(image) -> TerraceOrbPlatform | None:
    """识别蓝灰墙之后，冲刺球下方的一排橙色起跳方块。"""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    trail = _terrace_trail_height(hsv[:, 521:616], (0, 175, 0, 835))
    if trail is None:
        return None
    orange = cv2.inRange(hsv, (5, 140, 180), (31, 255, 255))
    orange[:245] = orange[471:] = 0
    columns = cv2.morphologyEx(orange, cv2.MORPH_CLOSE, np.ones((3, 7), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(columns)
    boxes = []
    for x, y, w, h, area in regions[1:]:
        if not (85 <= w <= 177 and 25 <= h <= 57 and area >= .66 * w * h):
            continue
        if x + w < 80 or x + w > 790:
            continue
        boxes.append(tuple(int(2 * point) for point in (x, y, x + w, y + h)))
    if not boxes:
        return None
    orbs = _terrace_blue_orbs(hsv)
    platforms = []
    for box in boxes:
        left, top, _, _ = box
        candidates = [orb for orb in orbs if 105 <= top - orb[1] <= 395 and 70 <= left - orb[0] <= 485]
        if candidates:
            platforms.append(TerraceOrbPlatform(box, max(candidates, key=lambda point: point[0]), trail))
    return platforms[0] if len(platforms) == 1 else None


def _terrace_trail_height(hsv_column, wall, *, hue_max=96):
    start, end = max(0, wall[1] // 2 + 24), min(451, wall[3] // 2 + 118)
    if end <= start:
        return None
    trail = cv2.inRange(hsv_column[start:end], (66, 52, 188), (hue_max, 255, 255))
    trail = cv2.morphologyEx(trail, cv2.MORPH_OPEN, np.ones((7, 1), dtype=np.uint8))
    _, _, lights, _ = cv2.connectedComponentsWithStats(trail)
    heights = [round(2 * (start + ly + lh * .4)) for _, ly, lw, lh, area in lights[1:]
               if 1 <= lw <= 23 and 8 <= lh <= 73 and lh >= 1.3 * lw and area >= 13]
    return min(heights, default=None)


class TerraceBounceTracker:
    """跟踪灰墙与蓝色平台的交角，弹板离开画面后仍可读到相对位置。"""

    def __init__(self, image, initial: TerraceSpringWall | TerraceBounce):
        self.wall = initial.wall
        _, _, edge, floor = initial.wall
        self.x, self.y = edge // 2 - 29, floor // 2 - 34
        frame = np.asarray(image.convert("L").resize((960, 540)))
        self.corner = frame[self.y:self.y + 49, self.x:self.x + 38].copy()

    def read(self, image) -> TerraceBounce | None:
        rgb = np.asarray(image.convert("RGB").resize((960, 540)))
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        x, y = self.x, self.y
        x0, y0 = max(0, x - 45), max(0, y - 94)
        search = gray[y0:y + 344, x0:x + 177]
        _, score, _, (sx, sy) = cv2.minMaxLoc(cv2.matchTemplate(search, self.corner, cv2.TM_CCOEFF_NORMED))
        if score < .77:
            return None
        dx, dy = 2 * (x0 + sx - x), 2 * (y0 + sy - y)
        left, top, edge, floor = self.wall
        wall = left + dx, top + dy, edge + dx, floor + dy
        hsv_column = cv2.cvtColor(rgb[:, 524:601], cv2.COLOR_RGB2HSV)
        return TerraceBounce(wall, _terrace_trail_height(hsv_column, wall))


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


def phone_reply_row(image, crop):
    """检测短信面板里带深色文字的浅色长按钮。"""
    left, top, width, height = crop
    x0, x1 = round(left * image.width), round((left + width) * image.width)
    y0, y1 = round(top * image.height), round((top + height) * image.height)
    margin = max(2, round(7 * image.height / 1080))
    if x1 - x0 < 8 or y1 - y0 < 8 or y0 < margin or y1 + margin > image.height:
        return False
    pixels = np.asarray(image.crop((x0, y0 - margin, x1, y1 + margin)).convert("L"))
    button = pixels[margin:-margin]
    bright_fraction = np.mean(button >= 220)
    center = button[:, button.shape[1] // 4:button.shape[1] * 3 // 4]
    outside = min(np.median(pixels[:margin]), np.median(pixels[-margin:]))
    return bool(bright_fraction >= .72 and np.mean(center < 115) >= .012
                and np.median(button) - outside >= 7)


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
    map_turns: int = 0
    progress_distance: float | None = None
    progress_candidate: float | None = None
    walk_best: float | None = None
    strafe_at: float | None = None

    def renew_detours_after_progress(self, distance):
        """长路线每走过一段可确认的距离，就为下一个障碍恢复绕行次数。"""
        if distance is None:
            self.progress_candidate = None
            return False
        if self.progress_distance is None:
            self.progress_distance = distance
        if self.progress_distance - distance < 10 or self.detour_path:
            self.progress_candidate = None
            return False
        previous, self.progress_candidate = self.progress_candidate, distance
        if previous is None or abs(previous - distance) > 8:
            return False
        self.progress_distance = max(previous, distance)
        self.progress_candidate = None
        renewed = self.detours > 0
        self.detours = self.stalled = 0
        return renewed

    def choose_from_map(self, reading, side, *, jump_gate=False, search_area=False):
        bearing, radius = reading
        if bearing is None or (search_area and radius < 10):
            return self._scan(side, 112) if search_area else None
        if self.detour_path:
            return self.choose((960, 360 + 2 * radius), None, side)
        if abs(bearing) > 12:
            if self.map_turns >= self.max_search_turns:
                return None
            self.map_turns += 1
            self.last_move = None
            if search_area:
                amount = round(min(520, max(55, abs(bearing) * 9)))
            else:
                amount = round(min(185, max(32, abs(bearing) * 1.9)))
            return "turn", amount if bearing > 0 else -amount
        self.map_turns = 0
        if jump_gate and 9 <= radius < 25:
            command = self.choose((960 + bearing, 360 + 2 * radius), None, side)
            return ("w", .32) if command and command[0] == "w" else command
        if radius < 25 and not search_area:
            return None  # 在目标已贴近小地图中心时等待世界里的距离或交互提示。
        offset = max(-8, min(8, bearing))
        command = self.choose((960 + offset, 360 + 2 * radius), None, side)
        if search_area and command and command[0] == "w":
            return "w", .34 if radius < 22 else .60
        return command

    def _scan(self, side, amount):
        if self.search_turns >= self.max_search_turns:
            return None
        if not self.search_direction:
            self.search_direction = -1 if side == "a" else 1
        self.search_turns += 1
        return "turn", self.search_direction * amount

    def turn_toward_exit(self, bearing, side):
        """对已确认的大转角按小地图方位转向，共用入口的搜寻次数。"""
        self.last_move = None
        self.search_direction = 1 if bearing > 0 else -1
        return self._scan(side, round(min(235, abs(bearing) * 2.15)))

    def choose(self, world, distance, side, *, search=False, stairs=False, ordinary_exit=False, smooth=False):
        previous_best, self.walk_best = self.walk_best, None
        if world is None:
            self.detour_path = ()
            if smooth and self.last_move == "w" and self.last_distance is not None:
                self.last_move = None
                return None  # 行进中丢一帧时，先重新找标记再转视角。
            if self.edge_turns or search:
                self.edge_turns = max(0, self.edge_turns - 1)
                return self._scan(side, 90 if ordinary_exit else 135)
            return None
        if self.detour_path:
            command, *remaining = self.detour_path
            self.detour_path = tuple(remaining)
            self.last_move = None
            self.last_distance = distance
            self.last_point = world
            return command
        offset = world[0] - 960
        previous_point = self.last_point
        same_target = (previous_point is not None and abs(world[0] - previous_point[0]) <= 72
                       and abs(world[1] - previous_point[1]) <= 100)
        forward_progress = False
        if self.last_move == "w":
            if smooth and self.last_distance is not None and distance is not None:
                if same_target:
                    best = self.last_distance if previous_best is None else previous_best
                    forward_progress = distance < best
                    self.stalled = 0 if forward_progress else self.stalled + 1
                else:
                    previous_best = None
                    self.stalled = 0
            elif (self.last_distance is not None and distance is not None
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
        if (stairs and not self.detours and distance is not None and 7 <= distance <= 15
                and world[1] < 200 and abs(offset) <= 110):
            # 观景车厢的目标在隔墙上方。先走到侧梯，再前进通过隔墙。
            self.detours = 1
            self.stalled = 0
            self.detour_path = (("w", 1.42),)
            return side, 1.15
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
        if forward_progress and not near:
            turn_threshold = max(turn_threshold, 124)
        if abs(offset) > turn_threshold:
            if (smooth and distance is not None and 3 <= distance <= 14 and 240 <= world[1] <= 730
                    and abs(offset) <= 230 and (self.strafe_at is None or distance <= self.strafe_at - 2)):
                # 近处的小偏移先短横移一次。确认继续接近后，才允许下一次横移。
                self.strafe_at = distance
                return "a" if offset < 0 else "d", .23
            direction = 1 if offset > 0 else -1
            if distance is None and ordinary_exit:
                # 调用方已连续确认入口标记。以实际所在地修正方向，沿用本轮搜索次数。
                self.search_direction = direction
                self.edge_turns = 3 if abs(offset) >= 620 else 0
                return self._scan(side, round(min(105, abs(offset) * .42)))
            if distance is None and abs(offset) >= 620:
                if not self.search_turns:
                    self.search_direction = direction
                self.edge_turns = 3
                return self._scan(side, 185)
            self.edge_turns = 0
            self.search_direction = direction
            return ("turn", round(max(-185, min(185, offset * .42))))
        self.edge_turns = 0
        self.search_turns = 0
        self.last_move = "w"
        if smooth and distance is not None:
            self.walk_best = distance if previous_best is None else min(distance, previous_best)
            if forward_progress and abs(offset) <= 90 and distance >= 9:
                return "w", .68 if distance < 22 else .98
        if near:
            return "w", .21 if distance <= 2 else .34
        return "w", .50 if distance is not None and distance < 22 else .85
