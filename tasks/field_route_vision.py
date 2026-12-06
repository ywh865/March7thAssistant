"""从前台游戏画面读取任务标记，并逐次判断走位是否推进。"""

from dataclasses import dataclass
from math import atan2, cos, degrees, hypot, sin
import re
from unicodedata import normalize

import cv2
import numpy as np
from PIL import Image


def inventory_slot_centers(image):
    """读取消耗品页前两行实际有道具的栏位，包含当前不能使用的道具。"""
    width, height = image.size
    scale_x, scale_y = width / 1920, height / 1080
    # 卡片数量条独立于图案、稀有度和禁用遮罩。
    left, top, right, bottom = (round(128 * scale_x), round(239 * scale_y),
                                round(1248 * scale_x), round(411 * scale_y))
    gray = np.asarray(image.crop((left, top, right, bottom)).convert("L"))
    if not gray.size:
        return ()
    slots = []
    for row in range(2):
        y = 197 + 145 * row
        band = gray[round((y + 45) * scale_y) - top:round((y + 63) * scale_y) - top]
        for column in range(9):
            x = 187 + 125 * column
            near_left, text_left, text_right, far_right = (
                round((x + offset) * scale_x) - left for offset in (-48, -16, 16, 48))
            near = band[:, near_left:text_left]
            digits = band[:, text_left:text_right]
            far = band[:, text_right:far_right]
            if (near.size and digits.size and far.size and (near < 83).mean() >= .84
                    and (far < 83).mean() >= .84 and (digits >= 86).mean() >= .045):
                slots.append((x / 1920, y / 1080))
    return tuple(slots)


def inventory_use_enabled(image):
    width, height = image.size
    # 使用按钮亮起时左半边是浅色实底，取样区域避开文字和鼠标。
    sample = image.crop((round(.752 * width), round(.899 * height),
                         round(.797 * width), round(.924 * height))).convert("L")
    return bool(sample.width and sample.height and (np.asarray(sample) >= 173).mean() >= .72)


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


def _passage_arrow(hsv, yellow, center_x, center_y):
    """通行标记的金色上下尖角之间有一支白色横箭头。"""
    x, y = round(center_x), round(center_y)
    if not (21 <= x < hsv.shape[1] - 21 and 18 <= y < hsv.shape[0] - 19):
        return False
    area = hsv[y - 18:y + 19, x - 13:x + 9]
    highlights = (area[:, :, 1] <= 77) & (area[:, :, 2] >= 213)
    if highlights[:11].mean() > .20 or highlights[26:].mean() > .20:
        return False  # 灯具的高亮会延伸到箭头上下，不只出现在中央。
    pale = highlights[12:25]
    if pale.mean() < .055 or pale.mean() > .35 or np.max(pale.sum(axis=1)) < 7:
        return False
    if any(np.count_nonzero(piece) < 3 for piece in np.array_split(pale, 3, axis=1)):
        return False
    # 同一个图标右边有独立竖线。利用它排除吊灯和座椅的短反光。
    edge = hsv[y - 8:y + 9, x + 6:x + 12]
    bright_edge = (edge[:, :, 1] <= 89) & (edge[:, :, 2] >= 197)
    if np.max(bright_edge.sum(axis=0)) < 10:
        return False
    caps = (yellow[y - 15:y - 6, x - 7:x + 7], yellow[y + 5:y + 16, x - 7:x + 7])
    return all(.18 <= np.count_nonzero(cap) / cap.size <= .76 for cap in caps)


def _compact_passage_arrow(pale, yellow, x, y):
    """贴近下层入口时，缩小的白箭头与右侧竖线会在闭运算后相连。"""
    if not (11 <= x < pale.shape[1] - 11 and 13 <= y < pale.shape[0] - 13):
        return False
    shaft = pale[y - 3:y + 4, x - 8:x + 4]
    line = pale[y - 6:y + 7, x + 4:x + 9]
    if np.max(np.count_nonzero(shaft, axis=1)) < 8 or np.max(np.count_nonzero(line, axis=0)) < 10:
        return False
    if np.count_nonzero(pale[y - 5:y + 6, x + 4:x + 5]) > 3:
        return False  # 原始掩码必须保留箭身与竖线之间的间隔。
    caps = (yellow[y - 12:y - 5, x - 7:x + 6], yellow[y + 5:y + 12, x - 7:x + 6])
    return all(.20 <= np.count_nonzero(cap) / cap.size <= .73 for cap in caps)


def _lit_exit_arrow(image):
    """Find a centered passage arrow even when the door glow joins the gold outline."""
    left, top, right, bottom = 795, 179, 1128, 701
    width, height = image.size
    tile = image.crop((round(left * width / 1920), round(top * height / 1080),
                       round(right * width / 1920), round(bottom * height / 1080)))
    rgb = np.asarray(tile.resize((right - left, bottom - top)).convert("RGB"))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    pale = cv2.inRange(hsv, (0, 0, 213), (179, 77, 255))
    gold = cv2.inRange(hsv, (10, 74, 150), (43, 255, 255))
    _, _, shapes, _ = cv2.connectedComponentsWithStats(pale, 8)
    targets = []
    for x, y, w, h, count in shapes[1:]:
        if not (11 <= w <= 17 and 7 <= h <= 13 and 32 <= count <= 105):
            continue
        cx, cy = x + w // 2 + 1, y + h // 2
        if not (20 <= cx < pale.shape[1] - 20 and 20 <= cy < pale.shape[0] - 20):
            continue
        arrow = pale[y:y + h, x:x + w]
        if (np.count_nonzero(arrow[:, :3]) < 5 or np.count_nonzero(arrow[:2, w // 2:]) < 3
                or np.count_nonzero(arrow[-2:, w // 2:]) < 2):
            continue
        bar = pale[cy - 8:cy + 9, x + w + 2:x + w + 7]
        if np.max(np.count_nonzero(bar, axis=0)) < 12:
            continue
        caps = (gold[cy - 15:cy - 6, cx - 7:cx + 7], gold[cy + 5:cy + 16, cx - 7:cx + 7])
        if all(.20 <= np.count_nonzero(cap) / cap.size <= .76 for cap in caps):
            targets.append((float(left + cx), float(top + cy)))
    return targets[0] if len(targets) == 1 else None


def _world_hsv(image, primary, *, bottom=924):
    left, top, right = 228, 72 if primary else 105, 1692
    width, height = image.size
    patch = image.crop((round(left * width / 1920), round(top * height / 1080),
                        round(right * width / 1920), round(bottom * height / 1080)))
    patch = patch.resize((right - left, bottom - top)).convert("RGB")
    return cv2.cvtColor(np.asarray(patch), cv2.COLOR_RGB2HSV), left, top


def _passage_points(image, *, recover_caps=False):
    # 金色坐席或灯条可与外圈连成一片。从白色箭身找中心，再核对上下金色尖角。
    hsv, left, top = _world_hsv(image, True, bottom=1000)
    yellow = cv2.inRange(hsv, (10, 74, 150), (43, 255, 255))
    pale = cv2.inRange(hsv, (0, 0, 213), (179, 77, 255))
    pale[:410 - top, :300 - left] = 0
    joined = cv2.morphologyEx(pale, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(joined, 8)
    points = []

    def add_point(center_x, center_y):
        point = float(center_x + left), float(center_y + top)
        if not any(hypot(point[0] - x, point[1] - y) <= 8 for x, y in points):
            points.append(point)

    for x, y, width, height, count in stats[1:]:
        if not (9 <= width <= 23 and 5 <= height <= 15 and 25 <= count <= 130):
            continue
        center_x, center_y = x + width / 2 + 2, y + height / 2
        if not _passage_arrow(hsv, yellow, center_x, center_y):
            center_x = x + width / 2
            if not (12 <= width <= 17 and 11 <= height <= 15
                    and _compact_passage_arrow(pale, yellow, round(center_x), round(center_y))):
                continue
        add_point(center_x, center_y)
    # 在亮窗和植物边缘，闭运算可能把箭头与旁边白斑连成一片。复核原始的独立箭身。
    _, _, raw_stats, _ = cv2.connectedComponentsWithStats(pale, 8)
    for x, y, width, height, count in raw_stats[1:]:
        if not (9 <= width <= 14 and 8 <= height <= 13 and 31 <= count <= 96):
            continue
        center_x, center_y = x + width / 2, y + height / 2
        if _compact_passage_arrow(pale, yellow, round(center_x), round(center_y)):
            add_point(center_x, center_y)
    if recover_caps and not points:
        # 肩膀或白墙可能把箭身与背景连成一块。先找完整的金色外形，再核对白箭和竖线。
        for _, (screen_x, screen_y), edge in _world_markers(image, relaxed=True, primary=True):
            if edge or not 240 <= screen_y <= 710:
                continue
            x, y = round(screen_x - left), round(screen_y - top)
            for dx, dy in ((0, 0), (-1, -1), (0, -2), (-2, 0), (1, -1)):
                if _compact_passage_arrow(pale, yellow, x + dx, y + dy):
                    add_point(x + dx, y + dy)
                    break
    return points


def _world_markers(image, *, relaxed=False, primary=False, bottom=924):
    """返回屏幕上的候选标记。宽松匹配必须由下方距离读数确认。"""
    hsv, left, top = _world_hsv(image, primary, bottom=bottom)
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


def quest_vertical_pointer(image):
    """Read the detached upper or lower triangle on an off-screen main quest diamond."""
    candidates = _world_markers(image, primary=True, bottom=1000)
    hsv, left, top = _world_hsv(image, True, bottom=1000)
    pale = cv2.inRange(hsv, (10, 45, 211), (44, 255, 255))
    pointers = []
    for score, (x, y), _ in candidates:
        if score > 13 or not 339 <= x <= 1581:
            continue
        if y <= 295:
            direction = -1
        elif y >= 793:
            direction = 1
        else:
            continue
        cx, cy = round(x - left), round(y - top)
        y0 = cy + 14 if direction > 0 else cy - 37
        _, _, shapes, centers = cv2.connectedComponentsWithStats(pale[y0:y0 + 24, cx - 28:cx + 29], 8)
        for (px, py, width, height, count), (tx, ty) in zip(shapes[1:], centers[1:]):
            if not (0 < px < 57 - width and 0 < py < 24 - height
                    and 5 <= width <= 14 and 5 <= height <= 14 and 14 <= count <= 105
                    and .35 <= count / (width * height) <= .85):
                continue
            if abs(y0 + ty - cy) >= .75 * abs(tx - 28):
                pointers.append((x, y, direction))
                break
    return pointers[0] if len(pointers) == 1 else None


def distance_label(text):
    match = re.fullmatch(r"([0-9]{1,4})\s*[米m]", normalize("NFKC", text).strip(), re.IGNORECASE)
    return int(match[1]) if match else None


def _primary_diamonds(image, *, allow_edge=False):
    """Read the main quest diamond even when its gold edge blends with the wall."""
    hsv, left, top = _world_hsv(image, True, bottom=1000 if allow_edge else 924)
    x_min, x_max = (left + 16, left + hsv.shape[1] - 17) if allow_edge else (305, 1605)
    y_max = 968 if allow_edge else 875
    centers = cv2.inRange(hsv, (13, 53, 245), (42, 145, 255))
    gold = cv2.inRange(hsv, (13, 102, 205), (43, 255, 255))
    dark = hsv[:, :, 2] <= 105
    _, _, boxes, _ = cv2.connectedComponentsWithStats(centers, 8)
    points = []
    for x, y, width, height, area in boxes[1:]:
        if not (3 <= width <= 9 and 3 <= height <= 9 and 7 <= area <= 43):
            continue
        cx, cy = round(x + (width - 1) / 2), round(y + (height - 1) / 2)
        if not (x_min <= cx + left <= x_max and 105 <= cy + top <= y_max):
            continue
        tips = (
            gold[cy - 15:cy - 9, cx - 3:cx + 4], gold[cy + 10:cy + 16, cx - 3:cx + 4],
            gold[cy - 3:cy + 4, cx - 15:cx - 9], gold[cy - 3:cy + 4, cx + 10:cx + 16],
        )
        if any(np.count_nonzero(tip) < 8 for tip in tips):
            continue
        rim = dark[cy - 8:cy + 9, cx - 8:cx + 9].copy()
        rim[5:12, 5:12] = False
        quadrants = (rim[:8, :8], rim[:8, 9:], rim[9:, :8], rim[9:, 9:])
        if all(np.count_nonzero(part) >= 8 for part in quadrants):
            points.append((cx + left, cy + top))
    return points


def quest_passage_reading(image, read_distance, *, downstairs=False, max_distance=50, recover_caps=False):
    """按已确认的楼层选取有白箭头的通行路标。"""
    points = _passage_points(image, recover_caps=recover_caps)
    if len(points) > 4:
        return None, None
    if downstairs:
        low = [point for point in points if point[1] >= 675]
        if len(low) != 1:
            return None, None
        point = low[0]
        meters = read_distance(point) if point[1] < 920 else None
        return point, meters if meters is not None and meters <= 8 else None
    # 站在上层也能隔墙看到楼下的箭头，屏幕下沿的提示不用于决定走向。
    points = [point for point in points if point[1] < 780]
    readings = [(point, read_distance(point)) for point in points]
    confirmed = [(point, meters) for point, meters in readings if meters is not None and 0 <= meters <= max_distance]
    if len(confirmed) == 1:
        return confirmed[0]
    if len(confirmed) == 2:
        near, ahead = sorted(confirmed, key=lambda reading: reading[1])
        # 路口会短暂重叠显示两枚路标；脚边的一枚已经走到，接着走向前方一枚。
        separation = near[0][1] - ahead[0][1]
        if ahead[1] >= 5:
            if near[1] <= 2 and separation >= 110:
                return ahead
            if near[1] <= 4 and separation >= 65 and near[0][1] < 600:
                return near  # 近处的门框路标仍在前方，另一枚在餐厅更远处。
    if len(readings) == 1 and readings[0][1] is None:
        return readings[0]
    return None, None


def restaurant_planter(image, *, allow_clipped=False):
    """下行入口的背光凹窗藏在深色木墙中，下沿有绿植。"""
    hsv = cv2.cvtColor(np.asarray(image.resize((480, 270)).convert("RGB")), cv2.COLOR_RGB2HSV)
    orange = cv2.inRange(hsv, (5, 100, 175), (34, 255, 255))
    top_edge = orange[:28].copy() if allow_clipped else None
    orange[:28] = orange[166:] = 0
    orange[:, :51] = orange[:, 427:] = 0
    panel = cv2.morphologyEx(orange, cv2.MORPH_CLOSE, np.ones((13, 13), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(panel, 8)
    leaves = cv2.inRange(hsv, (25, 80, 38), (87, 255, 211))
    planters = []
    for left, top, width, height, area in regions[1:]:
        if not (38 <= width <= 330 and 27 <= height <= 137 and .97 <= width / height <= 4.6
                and area >= .46 * width * height):
            continue
        # 吧台也有橙色背光和绿植。检查灯板正上方的深木墙，排除窗边吧台。
        wall = hsv[max(0, top - 22):top - 4, left + width // 7:left + width - width // 7]
        hue, saturation, value = wall.transpose(2, 0, 1)
        walnut = (hue <= 31) & (saturation >= 43) & (value < 126)
        daylight = (72 <= hue) & (hue <= 116) & (value >= 110)
        clipped = (top_edge is not None and top == 28
                   and np.count_nonzero(top_edge[:, left:left + width]) >= .30 * 28 * width)
        if (not clipped and walnut.mean() < .48) or daylight.mean() > .20:
            continue
        inner = slice(left + width // 8, left + width - width // 8)
        bottom = top + height
        orange_rows = (orange[top:bottom, inner] > 0).mean(axis=1)
        dark_rows = (hsv[top:bottom, inner, 2] < 110).mean(axis=1)
        shelves = any(dark_rows[row] >= .57 and max(orange_rows[:row - 1]) >= .44
                      and max(orange_rows[row + 2:]) >= .44 for row in range(4, height - 4))
        if shelves:
            continue
        # 凹窗的枝叶遮住中下部背光。吧台下方或旁边的盆栽不能确认通道。
        plants = leaves[top + height // 3:bottom, left:left + width]
        if np.count_nonzero(plants) >= .058 * plants.size:
            planters.append((4 * (int(left) + int(width) / 2), 4 * int(width)))
    return planters[0] if len(planters) == 1 else None


def restaurant_bar_exit(image):
    """酒架与外窗分居弧墙两侧时，选择外窗侧的通道绕过吧台。"""
    hsv = cv2.cvtColor(np.asarray(image.resize((480, 270)).convert("RGB")), cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv.transpose(2, 0, 1)
    tiles = ((hue <= 14) | (hue >= 173)) & (saturation >= 70) & (value < 158)
    if tiles[45:102, 170:280].mean() < .62:
        return None
    window = (hue >= 72) & (hue <= 112) & (saturation >= 34) & (value >= 135)
    shelves = (hue >= 5) & (hue <= 33) & (saturation >= 100) & (value >= 164)
    left, right = slice(63, 147), slice(332, 416)
    for direction, open_side, bar_side in (("a", left, right), ("d", right, left)):
        if (window[45:102, open_side].mean() >= .46 and window[45:102, bar_side].mean() <= .12
                and shelves[65:128, bar_side].mean() >= .20):
            return direction
    return None


def restaurant_doorway(image, waypoint=None, *, around=None, nearby_arch=False):
    """用门柱和外窗定位开口。已确认过的门可在米数暂时消失时重新识别。"""
    hsv = cv2.cvtColor(np.asarray(image.resize((480, 270)).convert("RGB")), cv2.COLOR_RGB2HSV)
    hue, saturation, value = hsv[55:108].transpose(2, 0, 1)
    daylight = ((hue >= 72) & (hue <= 112) & (saturation >= 34) & (value >= 135)).mean(axis=0)
    trim = ((saturation < 76) & (value >= 64) & (value <= 150)).mean(axis=0)
    wood = ((hue <= 31) & (saturation >= 75) & (value < 130)).mean(axis=0)
    if nearby_arch and (waypoint is not None or around is not None):
        # 走近后路标在门洞内，而外窗侧的门柱移至路标外。分别找两根连续的门柱。
        edges = np.flatnonzero(np.diff(np.r_[False, trim >= .53, False]))
        jambs = [(lo, hi) for lo, hi in zip(edges[::2], edges[1::2]) if 3 <= hi - lo <= 35]
        openings = []
        for index, (left, inside_left) in enumerate(jambs):
            for inside_right, right in jambs[index + 1:]:
                width = inside_right - inside_left
                if not 35 <= width <= 143 or inside_left < 45 or inside_right > 435:
                    continue
                center = (inside_left + inside_right) / 2
                if waypoint is not None and not inside_left + 7 <= waypoint[0] / 4 <= inside_right - 7:
                    continue
                if around is not None and abs(center * 4 - around) > 145:
                    continue
                if wood[inside_left + 3:inside_right - 3].mean() < .78:
                    continue
                left_daylight = daylight[max(0, left - 40):left].mean()
                right_daylight = daylight[right:min(480, right + 40)].mean()
                if max(left_daylight, right_daylight) >= .36 and min(left_daylight, right_daylight) <= .12:
                    openings.append(center * 4)
        if openings and max(openings) - min(openings) <= 72:
            return float(np.median(openings))
    if waypoint is not None:
        posts = [round(waypoint[0] / 4)]
    elif around is not None:
        # 向连续外窗的边缘找门柱。范围足以容纳一次转镜头，且不接受远处另一扇门。
        posts = sorted(range(max(98, round(around / 4) - 70), min(382, round(around / 4) + 71)),
                       key=lambda column: abs(column * 4 - around))
    else:
        return None
    for post in posts:
        if not 98 <= post < 382 or wood[post - 3:post + 4].mean() < .60:
            continue
        for side in (1, -1):
            exterior = post + side * np.arange(31, 76)
            if daylight[exterior].mean() < .45:
                continue
            for jamb in post - side * np.arange(20, 70):
                if trim[jamb - 1:jamb + 2].min() < .52:
                    continue
                opening = np.arange(min(jamb, post) + 5, max(jamb, post) - 5)
                if wood[opening].mean() >= .62 and daylight[opening].mean() <= .10:
                    return 4 * (jamb + (post - jamb) * .54)
    return None


def restaurant_stair_beacon(image):
    """识别脚边带向下尖角的主线指示，供凹窗旁的楼梯走位使用。"""
    left, top, right, bottom = 350, 760, 1595, 1010
    width, height = image.size
    patch = image.crop((round(left * width / 1920), round(top * height / 1080),
                        round(right * width / 1920), round(bottom * height / 1080)))
    hsv = cv2.cvtColor(np.asarray(patch.resize((right - left, bottom - top)).convert("RGB")), cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (12, 83, 158), (40, 255, 255))
    linked = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((4, 4), dtype=np.uint8))
    _, _, components, _ = cv2.connectedComponentsWithStats(linked, 8)
    beacons = []
    for x, y, w, h, area in components[1:]:
        if not (27 <= w <= 34 and 27 <= h <= 34 and .42 <= area / (w * h) <= .66):
            continue
        center = x + w // 2
        tip = linked[y + h + 3:y + h + 16, max(0, center - 17):center + 18]
        if tip.size == 0:
            continue
        _, _, tips, _ = cv2.connectedComponentsWithStats(tip, 8)
        if any(6 <= tw <= 14 and 5 <= th <= 12 and ta >= 27 for _, _, tw, th, ta in tips[1:]):
            beacons.append((int(left + center), int(top + y + h // 2)))
    return beacons[0] if len(beacons) == 1 else None


def restaurant_upstairs_exit(image):
    """找到向上排列的台阶和顶端窄窗，确认当前镜头朝着楼梯上端。"""
    rgb = np.asarray(image.resize((480, 270)).convert("RGB"))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    blue = cv2.inRange(hsv, (73, 45, 127), (111, 255, 255))
    blue[:6] = blue[87:] = 0
    blue[:, :64] = blue[:, 416:] = 0
    windows = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    _, _, components, _ = cv2.connectedComponentsWithStats(windows, 8)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    exits = []
    for x, y, width, height, area in components[1:]:
        if not (24 <= width <= 80 and 11 <= height <= 55 and area >= .52 * width * height):
            continue
        center = x + width // 2
        sill = y + height
        steps = gray[sill + 3:sill + 67, center - 28:center + 29]
        if (steps < 47).mean() <= .84:
            continue
        edges = cv2.Canny(steps, 8, 22)
        rows = np.flatnonzero(np.count_nonzero(edges, axis=1) >= 15)
        treads = 1 + np.count_nonzero(np.diff(rows) >= 4) if len(rows) else 0
        if treads >= 4:
            exits.append((int(center * 4), int(sill * 4)))
    return exits[0] if len(exits) == 1 else None


def restaurant_stair_side(image):
    """Read the low, sloped boundary of the treads against the striped stairwell wall."""
    rgb = np.asarray(image.resize((480, 270)).convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32)
    smooth = cv2.blur(gray, (5, 3))
    above = np.roll(cv2.blur(smooth, (1, 7)), 5, axis=0)
    below = np.roll(cv2.blur(smooth, (1, 9)), -6, axis=0)
    drop = above - below
    peaks = drop == cv2.dilate(drop, np.ones((5, 1), np.uint8))
    edge = ((above >= 29) & (below <= 51) & (drop >= 7) & peaks).astype(np.uint8)
    # Isolate the floor line from the HUD, companions and avatar.
    edge[:141] = edge[255:] = 0
    edge[:, :20] = edge[:, 222:258] = edge[:, 409:] = 0
    lines = cv2.HoughLinesP(edge, 1, np.pi / 180, 16, minLineLength=50, maxLineGap=27)
    if lines is None:
        return None
    horizontal = np.abs(np.diff(gray, axis=1))
    vertical = np.abs(np.diff(gray, axis=0))
    red, green, blue = rgb.astype(np.int16).transpose(2, 0, 1)
    wall = (red > green + 3) & (green > blue + 3) & (red < 115)
    directions = set()
    for x1, y1, x2, y2 in lines[:, 0]:
        if x2 - x1 < 47 or (x1 < 222) != (x2 < 222):
            continue
        if x2 < 177 or x1 > 303:
            continue
        slope = (y2 - y1) / (x2 - x1)
        if not .15 <= abs(slope) <= .72:
            continue
        columns = np.arange(x1, x2 + 1)
        rows = np.rint(y1 + slope * (columns - x1)).astype(int) - np.arange(9, 43)[:, None]
        # The striped wall changes much more across the stripes than along them.
        if wall[rows, columns].mean() < .80:
            continue
        if horizontal[rows, columns].mean() < max(2.4, 2.0 * vertical[rows, columns].mean()):
            continue
        directions.add("d" if slope > 0 else "a")
    if len(directions) == 1:
        side = directions.pop()
        return side, side
    return None


def restaurant_motion_frame(image):
    """Sample scenery above both shoulders, outside the avatar and the HUD."""
    gray = np.asarray(image.convert("L").resize((240, 135)), dtype=np.int16)
    return np.concatenate((gray[9:57, 39:94], gray[9:57, 148:200]), axis=1)


def restaurant_motion_clear(before, after):
    return np.count_nonzero(np.abs(before - after) > 6) >= .07 * before.size


def restaurant_window_ahead(image):
    """朝向明亮的餐厅外窗时，没有面向木墙内的下楼通道。"""
    width, height = image.size
    view = image.crop((width * .34, height * .10, width * .66, height * .39)).resize((160, 80))
    hue, saturation, value = cv2.cvtColor(np.asarray(view.convert("RGB")), cv2.COLOR_RGB2HSV).transpose(2, 0, 1)
    return ((hue >= 72) & (hue <= 112) & (saturation >= 34) & (value >= 135)).mean() >= .31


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


def anonymous_dialogue_prompt(image, key_center):
    """Read a selected speech-bubble row when OCR misses the three question marks."""
    width, height = image.size
    x, y = key_center
    patch = image.crop((round(x + 60 * width / 1920), round(y - 15 * height / 1080),
                        round(x + 191 * width / 1920), round(y + 15 * height / 1080))).resize((131, 30))
    rgb = np.asarray(patch.convert("RGB"))
    white = (rgb.min(axis=2) >= 182) & (np.ptp(rgb, axis=2) <= 37)
    # The speech bubble sits left of the label. Each hook has a detached dot underneath.
    if np.count_nonzero(white[:, :39]) < 180:
        return False
    _, _, stats, _ = cv2.connectedComponentsWithStats(white[:, 48:].astype(np.uint8), 8)
    hooks = sorted((left + w / 2, top + h) for left, top, w, h, count in stats[1:]
                   if 7 <= w <= 16 and 10 <= h <= 19 and 28 <= count <= 132)
    dots = [(left + w / 2, top) for left, top, w, h, count in stats[1:]
            if 2 <= w <= 6 and 2 <= h <= 6 and 4 <= count <= 25]
    if len(hooks) != 3 or not all(19 <= b[0] - a[0] <= 30 for a, b in zip(hooks, hooks[1:])):
        return False
    return all(any(abs(hook_x - dot_x) <= 4 and 0 <= dot_y - bottom <= 6 for dot_x, dot_y in dots)
               for hook_x, bottom in hooks)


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


def jump_hud_difficulty(labels):
    """Read a unique difficulty from the cropped stage heading."""
    levels = set()
    for _, (text, confidence) in labels:
        if confidence < .70:
            continue
        text = re.sub(r"\s+", "", normalize("NFKC", text)).upper()
        if match := re.fullmatch(r"(?:.*次元JUMP[!」:\-]*)?难度([1-3]|I{1,3})", text):
            token = match[1]
            levels.add(int(token) if token.isdecimal() else len(token))
    return levels.pop() if len(levels) == 1 else None


def fraction_label(text, target):
    text = re.sub(r"\s+", "", normalize("NFKC", text))
    return bool(re.search(rf"(?<![0-9]){re.escape(target)}(?![0-9])", text))


def map_quest_pin(image):
    """Find a single yellow quest pin inside a navigation-map crop."""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (14, 105, 170), (40, 255, 255))
    joined = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(joined, 8)
    pins = []
    for x, y, width, height, area in stats[1:]:
        if (20 <= min(width, height) <= max(width, height) <= 46 and .70 <= width / height <= 1.43
                and .19 <= area / (width * height) <= .79 and x > 1 and y > 1
                and x + width < image.width - 1 and y + height < image.height - 1):
            pins.append((x + width / 2, y + height / 2))
    return pins[0] if len(pins) == 1 else None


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


def gravity_waypoint_reading(image):
    """Locate the intermediate pin with a rounded top, taper and hollow gold center."""
    hsv, left, top = _world_hsv(image, primary=True, bottom=836)
    gold = cv2.inRange(hsv, (9, 28, 158), (43, 255, 255))
    gold[:410 - top, :312 - left] = 0
    _, _, stats, _ = cv2.connectedComponentsWithStats(gold, 8)
    pins = []
    for x, y, w, h, count in stats[1:]:
        if not (13 <= w <= 23 and 17 <= h <= 28 and h >= w and .22 <= count / (w * h) <= .46):
            continue
        glyph = gold[y:y + h, x:x + w]
        if (np.count_nonzero(glyph[h // 3:h // 2, :3]) < 4
                or np.count_nonzero(glyph[h // 3:h // 2, -3:]) < 4
                or np.count_nonzero(glyph[-3:, :w // 4]) + np.count_nonzero(glyph[-3:, -w // 4:]) > 2
                or np.count_nonzero(glyph[-3:, w // 3:2 * w // 3]) < 3):
            continue
        inner = glyph[3:h - 5, 4:w - 4]
        if inner.size == 0 or not .08 <= np.count_nonzero(inner) / inner.size <= .50:
            continue
        if np.count_nonzero(glyph[h // 3:h // 2 + 1, w // 2 - 1:w // 2 + 2]) > 3:
            continue
        px, py = x + w / 2, y + h / 2
        pins.append((float(left + px), float(top + py), _edge_pointer(gold, px, py)))
    return pins[0] if len(pins) == 1 else None


def studio_floor_quest_marker(image):
    """Recognize the main objective after the gravity change, without the elevation chevron."""
    diamonds = _primary_diamonds(image)
    if not diamonds:
        # The same icon gains an arrow through its center when the next room
        # is near the edge of the viewport. Reuse the passage glyph geometry.
        diamonds = _passage_points(image, recover_caps=True)
    if len(diamonds) != 1:
        return None
    x, y = diamonds[0]
    if not (280 <= x <= 1640 and 120 <= y <= 778):
        return None
    sx, sy = image.width / 1920, image.height / 1080
    patch = image.crop((round((x - 33) * sx), round((y - 46) * sy),
                        round((x + 34) * sx), round((y - 15) * sy)))
    hsv = cv2.cvtColor(np.asarray(patch.resize((67, 31)).convert("RGB")), cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (12, 54, 153), (43, 255, 255))
    _, _, regions, _ = cv2.connectedComponentsWithStats(gold, 8)
    elevated = any(6 <= w <= 15 and 5 <= h <= 14 and 18 <= count <= 105
                   for _, _, w, h, count in regions[1:])
    return (x, y) if not elevated else None


@dataclass(frozen=True)
class GravityRampEntrance:
    x: int
    y: int
    uphill_x: int

    def agrees_with(self, other):
        return (max(abs(self.x - other.x), abs(self.y - other.y)) <= 44
                and abs(self.uphill_x - other.uphill_x) <= 60)


def gravity_ramp_entrance(image):
    """Locate the walkable foot of the studio ramp before it fills the foreground."""
    rgb = np.asarray(image.resize((480, 270)).convert("RGB"), dtype=np.int16)
    red, green, blue = rgb.transpose(2, 0, 1)
    surface = ((green >= 37) & (green - red >= 23) & (green - blue >= 7)).astype(np.uint8)
    # Skip the ceiling, but keep the sides. Turning around a ramp can put its
    # raised end against the edge of the view while the foot is still visible.
    surface[:26, :] = 0
    surface = cv2.morphologyEx(surface, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    _, components, regions, _ = cv2.connectedComponentsWithStats(surface, 8)

    def span(region, top, bottom, minimum=11):
        rows = region[top:bottom]
        rows = rows[rows.sum(axis=1) >= minimum]
        if len(rows) < (bottom - top) * .65:
            return None
        return float(np.median(rows.argmax(axis=1))), float(np.median(479 - rows[:, ::-1].argmax(axis=1)))

    entries = []
    for label, (_, top, width, height, area) in enumerate(regions[1:], 1):
        foot = top + height
        if not (top <= 66 and 49 <= width <= 264 and height >= 83
                and 120 <= foot <= 250 and area >= 1650):
            continue
        region = components == label
        upper_top = max(26, top + 3)
        upper = span(region, upper_top, upper_top + 17, minimum=7)
        bend = span(region, foot - 30, foot - 16)
        base = span(region, foot - 12, foot - 4)
        if upper is None or bend is None or base is None:
            continue
        # Flat mats lack an elevated panel. Tall shelves do not curve out onto the floor.
        overhang = max(upper[0] - bend[0], bend[1] - upper[1])
        upper_width = upper[1] - upper[0]
        oblique = top < 40 and upper_width >= 8 and overhang >= 55
        if base[1] - base[0] < 17 or overhang < 13 or (upper_width < 34 and not oblique):
            continue
        # The bottommost pixels may be a single corner at an oblique angle. The
        # wider band above that corner gives a steadier entry point beside the player.
        uphill = sum(upper) / 2
        centerline = sum(bend) / 2
        if uphill - centerline > 50:
            aim = round((2 * base[0] + base[1]) / 3)
        elif centerline - uphill > 50:
            aim = round((base[0] + 2 * base[1]) / 3)
        else:
            aim = round(centerline)
        # At a shallow angle or behind the avatar, only one side of the lip may
        # expose the flat floor. Keep the sample alongside the same component.
        offsets = (0, -25, 25) if oblique else (0,)
        for offset in offsets:
            center = aim + offset
            if not 18 <= center <= 461:
                continue
            floor = rgb[foot + 4:foot + 14, center - 18:center + 19]
            adjacent_floor = (floor[:, :, 1] >= 67) & (np.ptp(floor, axis=2) <= 33)
            if adjacent_floor.mean() >= .46:
                entries.append(GravityRampEntrance(4 * aim, 4 * int(foot), round(4 * uphill)))
                break
    return entries[0] if len(entries) == 1 else None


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
    MAX_TURNS = 16
    MAX_UNPRODUCTIVE_TURNS = 3

    def __init__(self):
        self.previous = None
        self.last_forward = None
        self.active = False
        self.missed = 0
        self._reset_turns()
        self.stalls = 0
        self.corrections = 0

    def _reset_turns(self):
        self.turns = self.turn_stalls = 0
        self.best_turn_offset = None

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
            self._reset_turns()
            self.corrections = 0
            return False, None
        self.missed = 0
        guided = path.glowing or path.guided
        if not (self.active or guided or (previous and (previous.glowing or previous.guided))):
            return False, None
        if previous is None or not self._aligned(previous, path):
            return True, None
        self.active = True
        offset = path.forward_offset()
        error = abs(offset)
        if error > 26:
            if self.best_turn_offset is None or self.best_turn_offset - error >= 8:
                self.best_turn_offset = error
                self.turn_stalls = 0
            if self.turns >= self.MAX_TURNS or self.turn_stalls >= self.MAX_UNPRODUCTIVE_TURNS:
                return True, None
            amount = round(min(145, max(28, error * .55)))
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
            self._reset_turns()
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
                self.turn_stalls += 1
            elif operation in ("a", "d"):
                self._reset_turns()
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


@dataclass(frozen=True)
class SummitPlatformReading:
    x: int
    bottom: int
    width: int
    inside: int = 0  # Direction toward the deck from a visible near rim.
    beacon: bool = False


def _summit_platform_beacon(image):
    # The crossing control has a tall uninterrupted light column ending in a round floor socket.
    left, top, right, bottom = 335, 390, 1900, 1040
    width, height = image.size
    patch = image.crop((round(left * width / 1920), round(top * height / 1080),
                        round(right * width / 1920), round(bottom * height / 1080)))
    hsv = cv2.cvtColor(np.asarray(patch.resize((right - left, bottom - top)).convert("RGB")), cv2.COLOR_RGB2HSV)
    gold = (cv2.inRange(hsv, (21, 56, 225), (38, 255, 255)) != 0).astype(np.uint8)
    window = cv2.boxFilter(gold, cv2.CV_16U, (49, 1), normalize=False)
    support = np.count_nonzero(window[65:470] >= 7, axis=0)
    candidates = np.flatnonzero(support >= 215)
    sockets = []
    for peak in np.split(candidates, np.flatnonzero(np.diff(candidates) > 1) + 1):
        if not peak.size:
            continue
        x = int(peak[np.argmax(support[peak])])
        x1, x2 = max(0, x - 57), min(gold.shape[1], x + 58)
        floor = gold[:, x1:x2]
        row_width = floor.sum(axis=1)
        rows = np.flatnonzero(window[255:, x] >= 8) + 255
        for run in np.split(rows, np.flatnonzero(np.diff(rows) > 7) + 1):
            if run.size < 125:
                continue
            y = int(run[-1])
            if not 765 <= y + top <= 1006:
                continue
            column_width = np.median(row_width[y - 110:y - 48])
            socket_width = np.percentile(row_width[y - 36:y - 5], 70)
            if socket_width < max(39, column_width * 1.25) or np.median(row_width[y + 5:y + 24]) > 18:
                continue
            _, socket_columns = np.nonzero(floor[y - 32:y - 5])
            center = int(np.median(socket_columns)) + x1 + left
            sockets.append(SummitPlatformReading(center, y + top, int(socket_width), beacon=True))
    return sockets[0] if len(sockets) == 1 else None


def summit_platform_reading(image):
    """Read the platform rim at foot level before considering distant contours."""
    if (beacon := _summit_platform_beacon(image)) is not None:
        return beacon
    width, height = image.size
    left, top, right, bottom = 350, 580, 1670, 1040
    bounds = (round(left * width / 1920), round(top * height / 1080),
              round(right * width / 1920), round(bottom * height / 1080))
    patch = image.crop(bounds).resize((right - left, bottom - top)).convert("RGB")
    hsv = cv2.cvtColor(np.asarray(patch), cv2.COLOR_RGB2HSV)
    gold = cv2.inRange(hsv, (20, 65, 196), (39, 255, 255))
    linked = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((5, 17), np.uint8))
    _, labels, boxes, _ = cv2.connectedComponentsWithStats(linked, 8)
    edges = []
    rims = []
    for label, (x, y, w, h, count) in enumerate(boxes[1:], start=1):
        if not (w >= 215 and h >= 42 and .026 <= count / (w * h) <= .46):
            continue
        component = (labels[y:y + h, x:x + w] == label) & (gold[y:y + h, x:x + w] != 0)
        rim_bottom = top + y + h
        if rim_bottom >= 930 and h >= 100:
            # The rim is narrow at foot level. Above it, the gold stripe extends into the deck.
            # A clipped box has no usable center.
            foot = component[-min(90, h // 3):]
            columns = np.flatnonzero(foot.any(axis=0))
            if foot.any(axis=1).mean() >= .68 and len(columns) >= 8 and columns[-1] - columns[0] <= 115:
                edge = int(np.median(np.nonzero(foot)[1]))
                left_span, right_span = edge, w - 1 - edge
                if max(left_span, right_span) >= 225 and min(left_span, right_span) <= 115:
                    direction = 1 if right_span > left_span else -1
                    edges.append(SummitPlatformReading(int(left + x + edge), int(rim_bottom), int(w), direction))
            continue
        if (rim_bottom < 930 and h <= 350 and x > 2 and x + w < right - left - 2
                and component.any(axis=0).mean() >= .68 and component[2 * h // 3:].any(axis=0).mean() >= .18):
            rims.append(SummitPlatformReading(left + x + w // 2, rim_bottom, int(w)))
    if edges:
        return edges[0] if len(edges) == 1 else None
    return rims[0] if len(rims) == 1 else None


@dataclass
class SummitPlatformSteering:
    sample: SummitPlatformReading | None = None
    last_move: SummitPlatformReading | None = None
    near: bool = False
    moves: int = 0
    stalls: int = 0

    def forget_frame(self):
        self.sample = self.last_move = None

    def choose(self, reading):
        previous, self.sample = self.sample, reading
        if reading is None or (self.near and not (reading.inside or reading.beacon)):
            self.sample = None
            return self.near or previous is not None or self.last_move is not None, None
        if (previous is None or reading.inside != previous.inside or reading.beacon != previous.beacon
                or abs(reading.x - previous.x) > 190):
            return True, None
        if reading.inside or reading.beacon:
            self.near = True
        if self.last_move is not None:
            moved = (abs(reading.x - self.last_move.x) >= 10 or abs(reading.bottom - self.last_move.bottom) >= 9
                     or abs(reading.width - self.last_move.width) >= 16)
            self.stalls = 0 if moved else self.stalls + 1
            self.last_move = None
        if self.moves >= 14 or self.stalls >= 2:
            return True, None
        if reading.beacon:
            offset = reading.x - 960
            if abs(offset) > 115:
                seconds = .56 if abs(offset) > 380 else .32
                return True, ("d" if offset > 0 else "a", seconds)
            if reading.bottom < 870:
                return True, ("w", .32)
            if reading.bottom > 980:
                return True, ("s", .26)
            return True, None  # At the socket. Wait for its prompt or the current objective to change.
        if reading.inside:
            if reading.inside * (960 - reading.x) >= 145:
                return True, None  # Give the platform transition or prompt time to appear.
            return True, ("d" if reading.inside > 0 else "a", .40)
        offset = reading.x - 960
        if abs(offset) > 145:
            return True, ("turn", round(max(-280, min(280, offset * .46))))
        return True, ("w", .46)

    def sent(self, reading):
        self.last_move = reading
        self.moves += 1


def office_exit_orb(image):
    """识别办公室出口的青粉球体和它正上方的金色提示。"""
    left, top, right, bottom = 280, 150, 1640, 806
    width, height = image.size
    crop = image.crop((round(left * width / 1920), round(top * height / 1080),
                       round(right * width / 1920), round(bottom * height / 1080)))
    hsv = cv2.cvtColor(np.asarray(crop.resize((680, 328)).convert("RGB")), cv2.COLOR_RGB2HSV)
    purple = cv2.inRange(hsv, (137, 41, 218), (174, 255, 255))
    cyan = cv2.inRange(hsv, (82, 42, 223), (115, 255, 255))
    glow = cv2.morphologyEx(purple | cyan, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    _, _, components, _ = cv2.connectedComponentsWithStats(glow, 8)
    targets = []
    for x, y, w, h, area in components[1:]:
        if not (22 <= w <= 245 and .70 <= w / h <= 1.34 and .37 <= area / (w * h) <= .87):
            continue
        cx = x + w // 2
        if y < round(h * .55) or not (x > 1 and y + h < 327 and x + w < 679):
            continue
        # 球体上半带青光，下半为粉紫。单色的走廊反光不应触发走位。
        core = slice(x + w // 5, x + w - w // 5)
        if ((cyan[y:y + h // 2, core] != 0).mean() < .26
                or (purple[y + h // 2:y + h, core] != 0).mean() < .19):
            continue
        marker = hsv[y - round(.47 * h):y - round(.08 * h), cx - w // 6:cx + w // 6]
        gold = cv2.inRange(marker, (10, 63, 153), (43, 255, 255))
        if cv2.countNonZero(gold) < max(10, gold.size * .035):
            continue
        targets.append((int(left + 2 * cx), int(top + 2 * y + h), int(2 * w)))
    return targets[0] if len(targets) == 1 else None


def close_exit_beacon(image):
    """识别贴近门口时被角色挡住中间和下缘的通行标记。"""
    left, top, right, bottom = 360, 160, 1580, 800
    width, height = image.size
    patch = image.crop((round(left * width / 1920), round(top * height / 1080),
                        round(right * width / 1920), round(bottom * height / 1080)))
    rgb = np.asarray(patch.resize((right - left, bottom - top)).convert("RGB"))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    orange = cv2.inRange(hsv, (4, 145, 186), (31, 255, 255))
    # 只横向连接两翼。保留原始像素用来验证外侧和中央上方的标记。
    linked = cv2.morphologyEx(orange, cv2.MORPH_CLOSE, np.ones((1, 131), dtype=np.uint8))
    _, _, shapes, _ = cv2.connectedComponentsWithStats(linked, 8)
    targets = []
    for x, y, w, h, _ in shapes[1:]:
        if not (176 <= w <= 320 and 35 <= h <= 135 and 1.6 <= w / h <= 5.0):
            continue
        peak = y + int(np.argmax(np.count_nonzero(orange[y:y + h, x:x + w], axis=1)))
        center = x + w // 2
        if not (83 <= peak < orange.shape[0] - 5 and 28 <= center < orange.shape[1] - 28):
            continue
        wings = orange[peak - 5:peak + 6, x:x + w]
        side = w // 3
        if min(np.count_nonzero(wings[:, :side]), np.count_nonzero(wings[:, -side:])) < .55 * 11 * side:
            continue
        crest = hsv[peak - 83:peak - 28, center - 28:center + 28]
        gold = cv2.inRange(crest, (10, 45, 181), (43, 255, 255))
        core = rgb[peak - 28:peak + 1, center - 20:center + 20]
        pale = np.all(core >= (227, 210, 170), axis=2)
        if np.count_nonzero(gold) >= 165 and pale.mean() >= .12:
            targets.append((left + center, top + peak - 45))
    return targets[0] if len(targets) == 1 else None


def open_exit_threshold(image):
    """确认绿色通道两侧都露出了门后的红地毯。"""
    width, height = image.size
    patch = image.crop((round(570 * width / 1920), round(630 * height / 1080),
                        round(1390 * width / 1920), round(960 * height / 1080)))
    hsv = cv2.cvtColor(np.asarray(patch.resize((164, 66)).convert("RGB")), cv2.COLOR_RGB2HSV)
    for strip in (hsv[:, :51], hsv[:, 105:]):
        carpet = cv2.inRange(strip[:32], (4, 110, 70), (26, 255, 255))
        floor = cv2.inRange(strip[49:], (73, 50, 35), (102, 255, 255))
        if np.count_nonzero(carpet) < .30 * carpet.size or np.count_nonzero(floor) < .55 * floor.size:
            return False
    return True


def academy_open_threshold(image):
    """Confirm the carpet, paving and outdoor opening of the production-area door."""
    rgb = np.asarray(image.resize((320, 180)).convert("RGB"))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    carpet = cv2.inRange(hsv[130:170, 48:272], (0, 110, 42), (13, 255, 205))
    if np.count_nonzero(carpet) < .12 * carpet.size:
        return False
    outside = cv2.inRange(hsv[20:69, 76:244], (84, 76, 142), (110, 255, 255))
    hedge = cv2.inRange(hsv[66:102, 76:244], (35, 70, 26), (87, 255, 178))
    if np.count_nonzero(outside) < .12 * outside.size or np.count_nonzero(hedge) < .20 * hedge.size:
        return False
    # The avatar can hide the center. Look for paving on either side of it.
    for columns in (slice(86, 122), slice(176, 198)):
        pavement = cv2.inRange(hsv[101:126, columns], (75, 16, 54), (124, 123, 173))
        if np.count_nonzero(pavement) < .54 * pavement.size:
            return False
    return True


@dataclass(frozen=True)
class AcademyProductionDoor:
    x: int
    y: int
    lamp_width: int


def academy_production_door_reading(image):
    """Pair the door's orange indicator with its nearby overhead lamp."""
    rgb = np.asarray(image.resize((960, 540)).convert("RGB"))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    left, top = 105, 114
    orange = cv2.inRange(hsv[top:409, left:855], (4, 150, 188), (32, 255, 255))
    linked = cv2.morphologyEx(orange, cv2.MORPH_CLOSE, np.ones((4, 5), np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(linked, 8)
    doors = []
    for x, y, width, height, _ in regions[1:]:
        if not (42 <= width <= 188 and 8 <= height <= 113 and 1.3 <= width / height <= 5.4):
            continue
        peak = y + int(np.argmax(np.count_nonzero(orange[y:y + height, x:x + width], axis=1)))
        wings = orange[peak - 3:peak + 4, x:x + width] != 0
        flank = width // 4
        if wings.size == 0 or min(wings[:, :flank].mean(), wings[:, -flank:].mean()) < .44:
            continue
        cx, cy = int(left + x + width // 2), int(top + peak)
        core = rgb[cy - 18:cy + 4, cx - 12:cx + 12]
        if np.all(core >= (231, 212, 164), axis=2).mean() < .05:
            continue
        lamp_top = max(19, cy - 208)
        lamps = cv2.inRange(hsv[lamp_top:cy - 44, cx - 92:cx + 93], (10, 32, 163), (43, 235, 255))
        _, _, lights, _ = cv2.connectedComponentsWithStats(lamps, 8)
        for lx, ly, lw, lh, area in lights[1:]:
            if (21 <= lw <= 160 and 5 <= lh <= 42 and 2.5 <= lw / lh <= 8
                    and 70 <= cy - lamp_top - ly <= 208 and abs(lx + lw / 2 - 92) <= 46
                    and area >= .57 * lw * lh):
                doors.append(AcademyProductionDoor(2 * cx, 2 * cy, 2 * int(lw)))
    return doors[0] if len(doors) == 1 else None


def academy_production_sill(image):
    """Read the quest arrow through a striped airlock threshold with a clear path."""
    rgb = np.asarray(image.resize((320, 180)).convert("RGB"))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    orange = cv2.inRange(hsv, (5, 116, 108), (24, 255, 255)) != 0

    def striped(y, columns, *, strength, min_width, max_width, count):
        occupied = orange[y:y + 4, columns].sum(axis=0) >= strength
        changes = np.flatnonzero(np.diff(occupied)) + 1
        return sum(min_width <= band.size <= max_width for band in np.split(occupied, changes) if band[0]) >= count

    near_sill = (slice(54, 139), slice(181, 259))
    if any(all(striped(y, flank, strength=2, min_width=4, max_width=14, count=3) for flank in near_sill)
           for y in range(128, 151, 2)):
        arrow_tolerance, stride = 270, .55
    else:
        # The inner door can open several metres ahead. Its narrow orange bands
        # must span both sides of an exposed grey floor, even with the avatar in front.
        inner_sill = (slice(95, 145), slice(176, 215))
        floor_flanks = (slice(112, 142), slice(178, 203))
        paving = cv2.inRange(hsv, (0, 0, 58), (179, 72, 185)) != 0
        if not any(
            all(striped(y, flank, strength=1, min_width=3, max_width=8, count=4) for flank in inner_sill)
            and all(paving[y - 10:y - 3, flank].mean() >= .72 for flank in floor_flanks)
            for y in range(98, 128)
        ):
            return None
        arrow_tolerance, stride = 176, .78
    nearby = [point for point in _passage_points(image, recover_caps=True)
              if abs(point[0] - 960) <= arrow_tolerance and 235 <= point[1] <= 560]
    return (nearby[0], stride) if len(nearby) == 1 else None


def production_distance_text(image):
    """Read white distance glyphs without the moving gold production backdrop."""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2HSV)
    glyphs = cv2.inRange(hsv, (0, 0, 202), (179, 45, 255))
    return Image.fromarray(255 - glyphs).convert("RGB")


def academy_production_beam(image, read_distance, *, tracked_point=None):
    """Read the production waypoint, including a trail partly hidden by the avatar."""
    if image is None:
        return None, None
    width, height = image.size
    candidates = []
    for point in _primary_diamonds(image):
        x, y = point
        if abs(x - 960) > 200 or not 220 <= y <= 515:
            continue
        crop = image.crop((round((x - 9) * width / 1920), round((y + 49) * height / 1080),
                           round((x + 10) * width / 1920), round((y + 329) * height / 1080)))
        hsv = cv2.cvtColor(np.asarray(crop.resize((19, 280)).convert("RGB")), cv2.COLOR_RGB2HSV)
        gold = cv2.inRange(hsv, (9, 32, 199), (43, 255, 255)) != 0
        rows = np.any(gold[:, 5:14], axis=1)
        if rows[:35].sum() < 19:
            continue
        # Small breaks come from the animation. Longer breaks are only valid in the avatar's silhouette.
        connected = cv2.morphologyEx(rows.astype(np.uint8).reshape(-1, 1), cv2.MORPH_CLOSE,
                                     np.ones((13, 1), dtype=np.uint8)).ravel()
        boundaries = np.flatnonzero(np.diff(np.r_[False, connected != 0, False]))
        head = max((stop - start for start, stop in zip(boundaries[::2], boundaries[1::2]) if start <= 14),
                   default=0)
        occluded = abs(x - 960) <= 110
        tail = occluded and any(start >= 125 and stop - start >= 31
                                for start, stop in zip(boundaries[::2], boundaries[1::2]))
        tracking = (occluded and tracked_point is not None and head >= 53
                    and max(abs(a - b) for a, b in zip(point, tracked_point)) <= 42)
        if head < 93 and not tail and not tracking:
            continue
        candidates.append(point)
    if len(candidates) != 1:
        return None, None
    point = candidates[0]
    distance = read_distance(point)
    return (point, distance) if distance is not None and 0 <= distance <= 18 else (None, None)


def tower_lobby_threshold(image):
    """Recognize walkable green lobby tiles beyond the warm-colored sill."""
    width, height = image.size
    tile = image.crop((round(550 * width / 1920), round(485 * height / 1080),
                       round(1260 * width / 1920), round(980 * height / 1080)))
    hsv = cv2.cvtColor(np.asarray(tile.resize((142, 99)).convert("RGB")), cv2.COLOR_RGB2HSV)
    green = cv2.inRange(hsv, (42, 29, 34), (104, 255, 255))
    warm = cv2.inRange(hsv, (5, 33, 25), (34, 255, 255))
    # The character can hide the center. Both sides must open up beyond the sill.
    for columns in (slice(18, 59), slice(93, 132)):
        ahead, approach = green[22:55, columns], warm[85:97, columns]
        if np.count_nonzero(ahead) < .36 * ahead.size or np.count_nonzero(approach) < .60 * approach.size:
            return False
    return True


def studio_threshold(image):
    """Confirm the open recording-room doorway from the outside."""
    rgb = np.asarray(image.resize((320, 180)).convert("RGB"))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    walls = cv2.inRange(hsv, (9, 68, 95), (37, 255, 255)) != 0
    inside = cv2.inRange(hsv, (88, 18, 32), (169, 255, 205)) != 0
    floor = cv2.inRange(hsv, (44, 32, 27), (104, 255, 200)) != 0
    return (walls[20:60, 47:70].mean() >= .55 and walls[20:60, 247:278].mean() >= .42
            and inside[23:61, 89:137].mean() >= .48 and inside[23:61, 181:220].mean() >= .22
            and floor[150:171, 174:215].mean() >= .43)


def studio_console_marker(image, read_distance):
    """Pair the recording device's gold ring and broad center with its nearby quest diamond."""
    markers = _primary_diamonds(image)
    if not markers:
        markers = [point for _, point, edge in _world_markers(image, primary=True) if not edge]
    if not 0 < len(markers) <= 5:
        return None
    rgb = np.asarray(image.resize((960, 540)).convert("RGB"))
    targets = []
    for point in markers:
        x, y = (round(value / 2) for value in point)
        left, right = max(4, x - 220), min(956, x + 180)
        top, bottom = max(75, y - 37), min(506, y + 155)
        if bottom - top < 40 or right - left < 55:
            continue
        hsv = cv2.cvtColor(rgb[top:bottom, left:right], cv2.COLOR_RGB2HSV)
        gold = cv2.inRange(hsv, (10, 78, 228), (40, 255, 255))
        # At the edge of the screen the device can overlap the HUD and distance text.
        # Its white pointing-hand icon sits over the wide, luminous face of the device.
        pale = cv2.inRange(hsv, (0, 0, 214), (179, 52, 255))
        _, _, hands, _ = cv2.connectedComponentsWithStats(pale, 8)
        hand_on_console = False
        for hx, hy, width, height, area in hands[1:]:
            if not (12 <= width <= 27 and 8 <= height <= 21 and .37 <= area / (width * height) <= .76
                    and abs(hx + width / 2 + left - x) <= 95 and 8 <= hy + top - y <= 85):
                continue
            face = gold[hy + height:min(gold.shape[0], hy + 70), max(0, hx - 90):hx + 90] != 0
            if face.size and np.count_nonzero(face) >= 520 and np.max(face.sum(axis=1)) >= 39:
                hand_on_console = True
                break
        # Rotation can separate the ring and fins vertically, even at the same distance.
        joined = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((13, 5), np.uint8))
        _, _, stats, _ = cv2.connectedComponentsWithStats(joined, 8)
        ring = False
        for bx, by, width, height, area in stats[1:]:
            if not (44 <= width <= 185 and 29 <= height <= 131 and .63 <= width / height <= 2.75
                    and .14 <= area / (width * height) <= .73
                    and bx - 20 <= x - left <= bx + width + 20 and y - 35 <= top + by <= y + 75):
                continue
            shape = gold[by:by + height, bx:bx + width] != 0
            arc = shape[:height // 4]
            center = shape[height // 4:3 * height // 4]
            if .035 <= arc.mean() <= .45 and np.max(center.mean(axis=1)) >= .36:
                ring = True
                break
        if ring or hand_on_console:
            meters = read_distance(point)
            if (meters is not None and 0 <= meters <= 5) or (meters is None and hand_on_console):
                targets.append((point, meters))
    return targets[0] if len(targets) == 1 else None


def tower_hall_threshold(image):
    """Read the open hall entrance on both sides of the character."""
    rgb = np.asarray(image.resize((480, 270)).convert("RGB"))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    edges = []
    for left, right in ((140, 205), (275, 338)):
        strip = hsv[:, left:right]
        carpet = (cv2.inRange(strip, (78, 43, 42), (108, 255, 200)) != 0).mean(axis=1)
        sill = (cv2.inRange(strip, (3, 105, 75), (23, 255, 225)) != 0).mean(axis=1)
        floor = (cv2.inRange(strip, (6, 22, 25), (38, 220, 175)) != 0).mean(axis=1)
        for y in range(145, 203):
            if (carpet[y - 24:y - 6].mean() >= .68 and carpet[y + 4:y + 16].mean() < .18
                    and sill[y + 2:y + 14].mean() >= .60 and floor[y + 20:y + 38].mean() >= .62):
                edges.append(y)
                break
    if len(edges) == 2 and abs(edges[0] - edges[1]) <= 24:
        return tuple(edges)
    return None


def tower_office_opening(image):
    """Read the elevator's floor span above the warm lobby floor, in 1920-wide coordinates."""
    rgb = np.asarray(image.resize((480, 270)).convert("RGB"))
    hsv = cv2.cvtColor(rgb[117:227, 70:410], cv2.COLOR_RGB2HSV)
    floor = cv2.inRange(hsv, (93, 22, 16), (124, 175, 106))
    floor = cv2.morphologyEx(floor, cv2.MORPH_CLOSE, np.ones((3, 5), np.uint8))
    _, _, components, _ = cv2.connectedComponentsWithStats(floor, 8)
    warm = cv2.inRange(hsv, (9, 25, 66), (35, 255, 255))
    spans = []
    for left, top, width, height, area in components[1:]:
        bottom = top + height
        if not (60 <= width <= 205 and 16 <= height <= 75 and 40 <= bottom <= 91
                and area >= width * height * .35 and 0 < left < left + width < hsv.shape[1]):
            continue
        band = warm[bottom + 14:bottom + 39, left:left + width]
        # An exposed carpet inside the car alone isn't an entrance.
        if band.shape[0] < 12 or min((part != 0).mean() for part in np.array_split(band, 3, axis=1)[::2]) < .48:
            continue
        spans.append((4 * (left + 70), 4 * (left + width + 70), 4 * (bottom + 117)))
    return spans[0] if len(spans) == 1 else None


def tower_office_cabin(image):
    """The dark blue cabin floor must extend beneath both sides of the character."""
    width, height = image.size
    box = (round(.28 * width), round(.76 * height), round(.72 * width), round(.95 * height))
    floor = image.crop(box).resize((176, 76)).convert("RGB")
    hsv = cv2.cvtColor(np.asarray(floor), cv2.COLOR_RGB2HSV)
    blue = cv2.inRange(hsv, (93, 22, 16), (124, 175, 106))
    return all((side != 0).mean() >= .60 for side in (blue[:, :57], blue[:, -57:]))


def tower_office_cabin_panel(image):
    """Facing the central floor display means the exit is directly behind the player."""
    width, height = image.size
    panel = image.crop((round(.25 * width), round(.092 * height),
                        round(.69 * width), round(.215 * height))).resize((110, 33)).convert("RGB")
    hsv = cv2.cvtColor(np.asarray(panel), cv2.COLOR_RGB2HSV)
    dark = cv2.inRange(hsv[:, 28:79], (0, 0, 0), (179, 120, 70))
    if (dark != 0).mean() < .79:
        return False
    jambs = (hsv[:, :17], hsv[:, 96:])
    return all((cv2.inRange(side, (2, 105, 40), (28, 255, 220)) != 0).mean() >= .73 for side in jambs)


def tower_office_clear_side(image):
    """Find the continuous green walkway on one side of the office-door obstruction."""
    width, height = image.size
    floor = image.crop((round(.25 * width), round(.68 * height),
                        round(.75 * width), round(.88 * height)))
    hsv = cv2.cvtColor(np.asarray(floor.resize((120, 40)).convert("RGB")), cv2.COLOR_RGB2HSV)
    green = cv2.inRange(hsv, (43, 47, 40), (104, 255, 255)) != 0
    left, right = (min(band[:, columns].mean() for band in (green[:20], green[20:]))
                   for columns in (slice(0, 40), slice(80, 120)))
    if max(left, right) >= .60 and abs(left - right) >= .42:
        return "a" if left > right else "d"
    return None


def ferry_hall_floor(image):
    """Confirm that the character is on the hall carpet, past the green threshold."""
    width, height = image.size
    patch = image.crop((round(.30 * width), round(.78 * height),
                        round(.70 * width), round(.89 * height)))
    hsv = cv2.cvtColor(np.asarray(patch.resize((160, 38)).convert("RGB")), cv2.COLOR_RGB2HSV)
    for strip in (hsv[:, :54], hsv[:, -54:]):
        carpet = cv2.inRange(strip, (4, 110, 64), (27, 255, 255))
        if np.count_nonzero(carpet) < .64 * carpet.size:
            return False
    return True


def ferry_corridor_floor(image):
    """Recognize the green walking surface under the character near the ferry door."""
    width, height = image.size
    patch = image.crop((round(.33 * width), round(.84 * height),
                        round(.67 * width), round(.95 * height)))
    hsv = cv2.cvtColor(np.asarray(patch.resize((136, 40)).convert("RGB")), cv2.COLOR_RGB2HSV)
    for strip in (hsv[:, :48], hsv[:, -48:]):
        floor = cv2.inRange(strip, (72, 37, 33), (104, 255, 255))
        if np.count_nonzero(floor) < .60 * floor.size:
            return False
    return True


def ferry_ticket_marker(image, read_distance):
    """Find a single close main objective at counter height."""
    points = [point for _, point, edge in _world_markers(image, relaxed=True, primary=True)
              if not edge and 550 <= point[0] <= 1370 and 130 <= point[1] <= 440]
    if len(points) != 1:
        return None
    point = points[0]
    distance = read_distance(point)
    return point if distance is not None and 1 <= distance <= 5 else None


def ferry_station_stair_reading(image, read_distance):
    """Find a nearby route arrow over a climbable run of stair treads."""
    markers = [(x, y) for x, y in _passage_points(image) if 810 <= x <= 1120 and 235 <= y <= 650]
    if len(markers) != 1:
        return None
    marker = markers[0]
    x, y = (round(coordinate / 2) for coordinate in marker)
    gray = np.asarray(image.convert("L").resize((960, 540)))
    top, bottom = max(90, y - 35), min(380, y + 76)
    gradient = cv2.Sobel(gray[top:bottom, x - 100:x + 100], cv2.CV_16S, 0, 1, ksize=3)
    # Both sides must have the same edge polarity. Ignore the arrow near the middle.
    left, right = gradient[:, :85], gradient[:, -85:]
    strength = np.maximum(np.minimum((left > 13).mean(1), (right > 13).mean(1)),
                          np.minimum((left < -13).mean(1), (right < -13).mean(1)))
    treads = []
    for row in np.argsort(strength)[::-1]:
        if strength[row] < .48:
            break
        if all(abs(row - previous) > 3 for previous in treads):
            treads.append(row)
    treads.sort()
    if not any(23 <= last - first <= 62 and max(np.diff(treads[index:index + 6])) <= 15
               for index, (first, last) in enumerate(zip(treads, treads[5:]))):
        return None
    meters = read_distance(marker)
    return (marker, meters) if meters is not None and 0 <= meters <= 12 else None


def _guided_primary_reading(image, read_compact, distance_labels, minimum_meters):
    """Read local distances first. A lone side marker can also give a heading."""
    if image is None:
        return None, None

    def usable(meters):
        return meters is not None and meters >= minimum_meters

    passages = [point for point in _passage_points(image, recover_caps=True) if 175 <= point[1] <= 760]
    if len(passages) == 1:
        point = passages[0]
        offset = abs(point[0] - 960)
        if offset >= 620:
            return point, None
        meters = read_compact(point)
        if usable(meters) or offset > 145:
            return point, meters if usable(meters) else None

    diamonds = _primary_diamonds(image, allow_edge=True)
    points = [point for point in diamonds if abs(point[0] - 960) < 620]
    headings = [point for point in diamonds if abs(point[0] - 960) > 145]
    for _, point, pointer in _world_markers(image, primary=True):
        candidates = headings if pointer else points
        if (pointer or abs(point[0] - 960) < 620) and not any(
                hypot(point[0] - x, point[1] - y) < 12 for x, y in candidates):
            candidates.append(point)

    if len(points) <= 4:
        confirmed = [(point, meters) for point in points
                     if not any(hypot(point[0] - x, point[1] - y) < 12 for x, y in passages)
                     and usable(meters := read_compact(point))]
        if confirmed:
            return confirmed[0] if len(confirmed) == 1 else (None, None)
    if len(headings) == 1 and all(hypot(headings[0][0] - x, headings[0][1] - y) < 12 for x, y in points):
        return headings[0], None
    if distance_labels is not None:
        confirmed = [(point, meters) for center, meters in distance_labels()
                     if usable(meters) and (point := quest_marker_above_distance(image, center)) is not None]
        if len(confirmed) == 1:
            return confirmed[0]
    return None, None


def quest_reading(image, read_distance, *, nearest=False, primary=False, distance_labels=None, exit_marker=False,
                  ordinary_exit=False, previous_exit=None, read_compact_distance=None, minimum_meters=0,
                  strict_primary=False, guided_primary=False):
    """结合黄色标记和正下方的米数。只把真正的游戏距离当作移动进度。"""
    def usable(meters):
        return meters is not None and meters >= minimum_meters

    def read_passage(point):
        local = read_compact_distance(point) if read_compact_distance is not None else None
        return local if usable(local) else read_distance(point)

    if guided_primary:
        return _guided_primary_reading(image, read_compact_distance or read_distance, distance_labels, minimum_meters)

    if strict_primary:
        points = _primary_diamonds(image, allow_edge=True) if image is not None else ()
        if len(points) != 1:
            return None, None
        point = points[0]
        # 边缘星标只提供方位，避免把旁边可选目标的米数配给它。
        meters = read_passage(point) if abs(point[0] - 960) <= 520 and point[1] <= 875 else None
        return point, meters if usable(meters) else None

    if ordinary_exit and primary and exit_marker and image is not None:
        if (beacon := _exit_beacon(image)) is not None:
            return beacon, read_passage(beacon)
        if (arrow := _lit_exit_arrow(image)) is not None:
            return arrow, read_passage(arrow)
    checked = []
    if primary and image is not None:
        diamonds = _primary_diamonds(image)
        if 0 < len(diamonds) <= 4:
            read_compact = read_compact_distance or read_distance
            paired = [(point, meters) for point in diamonds if usable(meters := read_compact(point))]
            if len(paired) == 1:
                return paired[0]
            if paired:
                return None, None
            if read_compact_distance is None:
                checked = diamonds
    strict = _world_markers(image, primary=primary)
    if ordinary_exit and primary and exit_marker:
        edges = [point for _, point, pointer in strict if pointer]
        if len(edges) == 1 and not any(305 <= point[0] <= 1605 for _, point, _ in strict):
            # 边缘箭头只给方向，没有距离。中央也有候选时仍用距离区分两者。
            return edges[0], None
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
            if usable(meters):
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
        if not confirmed and ordinary_exit and image is not None:
            # 入口下方的橙色光效会盖住米数。白箭和两端的金色尖角仍能确认通行目标。
            arrows = _passage_points(image, recover_caps=True)
            if len(arrows) == 1:
                point = arrows[0]
                if abs(point[0] - 960) <= 530 and 200 <= point[1] <= 680:
                    meters = read_passage(point)
                    if meters is not None or abs(point[0] - 960) <= 145:
                        return point, meters
        if not confirmed and distance_labels is not None:
            outlined = [(point, meters) for center, meters in distance_labels()
                        if usable(meters) and (point := quest_marker_above_distance(image, center)) is not None]
            if len(outlined) == 1:
                return outlined[0]
        if not confirmed and len(pointers) == 1:
            return pointers[0], None
        if exit_point is not None:
            return exit_point, None
        if not confirmed and not minimum_meters and len(strict) == 1 and abs(strict[0][1][0] - 960) > 145:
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
_MAP_VIEW_RADII = np.arange(18, 53, 4)[:, None]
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


def _minimap_fading_camera_angle(rgb):
    # 镜头扇面由近到远逐渐变淡，底图上的青色则可能在远处同样明亮。
    player_x, player_y = _MAP_CENTER
    cosines, sines = np.cos(_MAP_ANGLES), np.sin(_MAP_ANGLES)
    xs = np.rint(player_x + _MAP_VIEW_RADII * cosines).astype(int)
    ys = np.rint(player_y + _MAP_VIEW_RADII * sines).astype(int)
    red, green, blue = rgb[ys, xs].astype(np.int16).transpose(2, 0, 1)
    tint = (np.minimum(green, blue) - red).reshape(3, 3, -1)
    near, middle, far = np.median(tint, axis=1)
    wedge = (near >= 16) & (near - middle >= 4) & (middle - far >= 4)
    if not 9 <= np.count_nonzero(wedge) <= 23:
        return None
    direction_x, direction_y = cosines[wedge].mean(), sines[wedge].mean()
    return atan2(direction_y, direction_x) if hypot(direction_x, direction_y) >= .89 else None


@dataclass(frozen=True)
class StreetBridgeReading:
    # 角色相对桥中央隔挡的位置。小地图向右、向下为正。
    x: int
    y: int
    camera: float | None
    western_corridor: bool = False
    ferry_north: bool = False

    @property
    def at_west_exit(self):
        return (self.x <= -60 and -20 <= self.y <= 10) or (self.x <= -54 and self.y <= -22)


def _outline_kernel(points, *, half_width=26, half_height=57):
    kernel = np.zeros((2 * half_height + 1, 2 * half_width + 1), dtype=np.float32)
    for x, y in points:
        kernel[y + half_height, x + half_width] = 1
    return kernel


_BRIDGE_RAILS = tuple(_outline_kernel(
    [(x, y) for x in (-20, -13, -6, 3, 10, 17, 23)]
    + [(x, y + direction * offset) for x in (-25, 25) for offset in (8, 15, 22)]
) for y, direction in ((-55, 1), (54, -1)))
_BRIDGE_DIVIDER = _outline_kernel(
    [(x, y) for x in (-7, 7) for y in (-15, -10, -4, 3, 9, 15)]
    + [(0, y) for y in (-34, -30, -25, 24, 28, 33)]
)

# 相对西侧交叉口中心的小地图轮廓。西梯有上下两条横边，北侧有两条弯曲的墙线。
_FERRY_WEST_JUNCTION = tuple(_outline_kernel(points, half_width=82, half_height=81) for points in (
    [(x, -23) for x in (-77, -67, -56, -45, -34, -23)] + [(-12, -20)],
    [(x, 22) for x in (-72, -62, -52, -42, -32, -22)] + [(-12, 18)],
    [(-20, -80), (-18, -70), (-16, -60), (-14, -50), (-12, -40), (-11, -30)],
    [(10, -80), (11, -70), (13, -60), (14, -50), (16, -40), (17, -30)],
))
_FERRY_NORTH_BEND = tuple(_outline_kernel(points, half_width=72, half_height=65) for points in (
    [(-16, -20), (-13, -13), (-10, -5), (-8, 1), (-5, 9), (-3, 16), (-1, 23),
     (1, 32), (3, 40), (5, 48), (7, 56)],
    [(27, 5), (29, 12), (30, 19), (31, 26), (33, 35), (34, 43), (36, 53)],
    [(32, -10), (39, -15), (46, -20), (52, -24), (57, -28), (52, -38), (47, -48), (42, -58)],
))
# 长椅落点仍能看见内侧弧线和外侧折角，但西梯的南侧轮廓已离开小地图。
_FERRY_NORTH_LANDING = tuple(_outline_kernel(points, half_width=80, half_height=76) for points in (
    [(-44, -56), (-38, -48), (-32, -40), (-26, -32), (-20, -23), (-14, -13),
     (-7, 0), (1, 16), (7, 32), (11, 40), (15, 56), (19, 64)],
    [(10, -56), (16, -48), (22, -38), (28, -34), (36, -34), (45, -36), (51, -40)],
    [(54, -36), (59, -24), (63, -16), (67, -8), (71, 0), (74, 8), (78, 16)],
))
# 北端楼梯和两侧曲线。在落地画面中，原有的外墙折角会被任务标记挡住。
_FERRY_NORTH_STAIRS = tuple(_outline_kernel(points, half_width=79, half_height=80) for points in (
    [(-65, -47), (-55, -38), (-45, -29), (-35, -19), (-25, -9), (-16, 2),
     (-8, 12), (0, 23), (6, 33), (13, 45), (19, 56), (24, 66)],
    [(-25, -71), (-16, -62), (-7, -54), (2, -44), (11, -34), (19, -24),
     (27, -14), (34, -4), (41, 6), (48, 16)],
    [(-45, 67), (-38, 67), (-32, 66), (-28, 72), (56, 22), (64, 22), (72, 19)],
))


# 一楼地图上的稀疏墙边地标。相邻观察区重叠，楼梯离开小地图时仍可接续定位。
_FERRY_MAP_ORIGIN = (915, 780)
_FERRY_MAP_LANDMARKS = (
    ((746, 516), (720, 795, 484, 563), (
        ((665, 515), (674, 512), (684, 513), (695, 517), (705, 523), (716, 531),
         (727, 542), (737, 551), (747, 561), (757, 570), (766, 583)),
        ((713, 441), (712, 451), (718, 464), (725, 474), (734, 485), (746, 498),
         (758, 511), (770, 524), (781, 538), (793, 552), (803, 565), (814, 581)),
    )),
    ((704, 455), (668, 748, 435, 507), (
        ((665, 349), (661, 360), (656, 372), (650, 386), (644, 398), (638, 410),
         (630, 424), (620, 434), (607, 440), (598, 451)),
        ((757, 357), (751, 369), (745, 382), (738, 397), (732, 410), (725, 423),
         (719, 435), (713, 444), (713, 454), (718, 464), (725, 476), (735, 487)),
        ((653, 549), (658, 539), (664, 527), (674, 516), (685, 514), (697, 517),
         (707, 521), (719, 528), (732, 539)),
    )),
    ((720, 392), (645, 782, 336, 442), (
        ((675, 311), (675, 322), (671, 333), (666, 343), (661, 353), (656, 365),
         (651, 376), (646, 387), (640, 399), (633, 412), (624, 422), (613, 432)),
        ((776, 313), (775, 325), (774, 337), (773, 350), (768, 355), (758, 360),
         (751, 370), (745, 382), (739, 395), (733, 408), (727, 421), (721, 433),
         (715, 445), (713, 454), (721, 471)),
    )),
    ((735, 293), (685, 810, 255, 361), (
        ((710, 241), (712, 252), (708, 264), (701, 279), (691, 288), (680, 296),
         (673, 307), (677, 320), (673, 332), (667, 347), (661, 361)),
        ((834, 252), (827, 262), (815, 268), (802, 276), (790, 286), (781, 300),
         (777, 313), (775, 328), (774, 342), (773, 353), (759, 358), (751, 370)),
    )),
    ((784, 220), (711, 836, 161, 277), (
        ((747, 155), (752, 169), (759, 181), (765, 189), (754, 193), (742, 189),
         (729, 183), (717, 187), (710, 198), (709, 212), (713, 228), (714, 241),
         (712, 254), (706, 267), (698, 280), (688, 288), (678, 297)),
        ((881, 155), (867, 175), (855, 184), (843, 192), (830, 199), (818, 204),
         (819, 228), (833, 241), (835, 250), (829, 261), (817, 267), (805, 273),
         (792, 283), (784, 295), (778, 307)),
    )),
    ((796, 178), (754, 884, 132, 210), (
        ((745, 114), (747, 122), (747, 132), (747, 143), (748, 154), (751, 163),
         (755, 172), (761, 180), (765, 187), (757, 191), (746, 186), (735, 183)),
        ((818, 108), (831, 112), (840, 120), (844, 128), (852, 134), (863, 141),
         (876, 149), (885, 159), (884, 169), (873, 176), (865, 184), (854, 192),
         (844, 198), (834, 201), (824, 204), (813, 205)),
    )),
    ((907, 175), (824, 957, 137, 214), (
        ((845, 132), (858, 139), (873, 146), (879, 154), (892, 161), (907, 168),
         (922, 176), (936, 183), (941, 171), (947, 158), (953, 146), (959, 133)),
        ((834, 196), (847, 191), (859, 182), (869, 176), (881, 182), (896, 189),
         (911, 197), (926, 205), (944, 213), (951, 200), (957, 186), (964, 171)),
    )),
    ((963, 158), (917, 1030, 101, 199), (
        ((909, 169), (923, 177), (936, 183), (941, 171), (948, 157), (954, 143),
         (961, 129), (967, 117)),
        ((906, 195), (919, 201), (932, 208), (944, 213), (951, 201), (957, 187),
         (963, 173), (970, 159), (977, 145), (984, 131)),
        ((984, 132), (998, 140), (1014, 150), (1029, 160), (1042, 170), (1055, 181),
         (1067, 192), (1078, 204)),
    )),
    ((1069, 182), (986, 1130, 103, 261), (
        ((983, 132), (999, 141), (1014, 150), (1029, 160), (1042, 170), (1054, 180),
         (1065, 191), (1075, 200), (1084, 210), (1094, 220), (1102, 230), (1110, 240), (1118, 250)),
        ((1071, 119), (1085, 131), (1097, 142), (1107, 152), (1117, 162), (1125, 172),
         (1134, 182), (1142, 192), (1150, 204), (1158, 215), (1166, 225), (1173, 236)),
    )),
    ((1164, 274), (1080, 1231, 214, 346), (
        ((1094, 221), (1104, 232), (1113, 244), (1121, 255), (1128, 266), (1136, 277),
         (1143, 289), (1150, 301), (1157, 314), (1164, 326), (1170, 339), (1176, 353)),
        ((1165, 224), (1173, 237), (1181, 250), (1188, 262), (1195, 274), (1202, 287),
         (1209, 300), (1215, 313), (1220, 325), (1226, 340), (1231, 354), (1236, 368)),
    )),
    ((1211, 383), (1148, 1251, 326, 424), (
        ((1164, 324), (1170, 338), (1177, 352), (1183, 368), (1189, 383), (1193, 398),
         (1198, 413), (1201, 427), (1213, 423), (1226, 419), (1240, 415), (1251, 411)),
        ((1221, 323), (1227, 339), (1232, 354), (1237, 370), (1242, 385), (1247, 401), (1252, 410)),
    )),
)


def _ferry_map_sections():
    sections = []
    for origin, bounds, outlines in _FERRY_MAP_LANDMARKS:
        for scale in (1.0, 1.2):
            groups = [tuple((round((x - origin[0]) / scale), round((y - origin[1]) / scale))
                            for x, y in outline) for outline in outlines]
            half_width = max(abs(x) for group in groups for x, _ in group)
            half_height = max(abs(y) for group in groups for _, y in group)
            kernels = tuple(_outline_kernel(group, half_width=half_width, half_height=half_height)
                            for group in groups)
            sections.append((origin, bounds, scale, kernels))
    return tuple(sections)


_FERRY_MAP_SECTIONS = _ferry_map_sections()


def _ferry_outline_pose(edges, visible, xy, kernels, origin, allowed_y, *, allowed_x=None,
                        scale=1, minimum=.87, minimum_hits=18, return_score=False,
                        allow_clipped=False, peak_radius=7):
    xs, ys = xy
    hits = np.zeros_like(visible)
    total = np.zeros_like(visible)
    visible_sides = np.zeros_like(visible)
    relative_y = (_MAP_CENTER[1] - ys) * scale + origin[1]
    valid = (relative_y >= allowed_y[0]) & (relative_y <= allowed_y[1]) & np.ones_like(visible, dtype=bool)
    if allowed_x is not None:
        relative_x = (_MAP_CENTER[0] - xs) * scale + origin[0]
        valid &= (relative_x >= allowed_x[0]) & (relative_x <= allowed_x[1])
    for kernel in kernels:
        have = np.rint(cv2.filter2D(edges, -1, kernel, borderType=cv2.BORDER_CONSTANT))
        count = np.rint(cv2.filter2D(visible, -1, kernel, borderType=cv2.BORDER_CONSTANT))
        if allow_clipped:
            in_view = count >= 4
            visible_sides += in_view
            valid &= ~in_view | ((have >= 3) & (have >= .65 * count))
        else:
            valid &= (have >= 3) & (have >= .72 * count)
        hits += have
        total += count
    if allow_clipped:
        valid &= visible_sides >= 2
    score = np.where(valid & (hits >= minimum_hits), hits / np.maximum(1, total), -1)
    y, x = np.unravel_index(score.argmax(), score.shape)
    separated = (abs(xs - x) > peak_radius) | (abs(ys - y) > peak_radius)
    if score[y, x] < minimum or np.any((score >= score[y, x] - .05) & separated):
        return None
    peak_y, peak_x = np.where(score >= score[y, x] - .02)
    position = (round((_MAP_CENTER[0] - float(peak_x.mean())) * scale + origin[0]),
                round((_MAP_CENTER[1] - float(peak_y.mean())) * scale + origin[1]))
    return (*position, float(score[y, x])) if return_score else position


def _ferry_north_camera(rgb):
    # 室外蓝色背景会干扰全圆统计，保留唯一连续且从近到远变淡的扇面。
    xs = np.rint(_MAP_CENTER[0] + _MAP_VIEW_RADII * np.cos(_MAP_ANGLES)).astype(int)
    ys = np.rint(_MAP_CENTER[1] + _MAP_VIEW_RADII * np.sin(_MAP_ANGLES)).astype(int)
    red, green, blue = rgb[ys, xs].astype(np.int16).transpose(2, 0, 1)
    near, middle, far = np.median((np.minimum(green, blue) - red).reshape(3, 3, -1), axis=1)
    wedge = (near >= 17) & (near - middle >= 4) & (middle - far >= 4)
    arcs = []
    for start in np.flatnonzero(wedge & ~np.roll(wedge, 1)):
        size = int(np.argmin(np.roll(wedge, -start)))
        if 9 <= size <= 21:
            arcs.append((start + (size - 1) / 2) * 5)
    return float((arcs[0] + 180) % 360 - 180) if len(arcs) == 1 else None


def _ferry_north_reading(rgb, edges, visible, xy, prior):
    found = []
    for origin, (left, right, top, bottom), scale, kernels in _FERRY_MAP_SECTIONS:
        if prior is not None:
            x, y = prior.x + _FERRY_MAP_ORIGIN[0], prior.y + _FERRY_MAP_ORIGIN[1]
            left, right = max(left, x - 46), min(right, x + 46)
            top, bottom = max(top, y - 46), min(bottom, y + 46)
            if left > right or top > bottom:
                continue
        pose = _ferry_outline_pose(edges, visible, xy, kernels, origin, (top, bottom),
                                  allowed_x=(left, right), scale=scale, minimum=.80, minimum_hits=13,
                                  return_score=True, allow_clipped=True, peak_radius=11)
        if pose is not None:
            found.append(pose)
    if not found:
        return None
    x, y, score = max(found, key=lambda pose: pose[2])
    if any(other_score >= score - .05 and hypot(other_x - x, other_y - y) > 16
           for other_x, other_y, other_score in found):
        return None
    return StreetBridgeReading(x - _FERRY_MAP_ORIGIN[0], y - _FERRY_MAP_ORIGIN[1],
                               _ferry_north_camera(rgb), western_corridor=True, ferry_north=True)


def _ferry_west_junction_reading(rgb, hsv, prior=None):
    ys, xs = np.ogrid[:rgb.shape[0], :rgb.shape[1]]
    radius = (xs - _MAP_CENTER[0]) ** 2 + (ys - _MAP_CENTER[1]) ** 2
    visible = ((radius >= 12**2) & (radius <= 83**2)).astype(np.float32)
    edges = cv2.inRange(hsv, (0, 0, 150), (179, 63, 255))
    edges = (cv2.dilate(edges, np.ones((5, 5), dtype=np.uint8)) != 0) * visible
    if prior is None or prior.ferry_north or prior.y <= -184:
        north = _ferry_north_reading(rgb, edges, visible, (xs, ys), prior)
        if north is not None or (prior is not None and prior.ferry_north):
            return north
    sections = (
        (_FERRY_WEST_JUNCTION, (-66, 0), (-69, 26), (-100, -44)),
        (_FERRY_NORTH_BEND, (-89, -110), (-160, -52), (-143, -56)),
        (_FERRY_NORTH_LANDING, (-110, -153), (-215, -136), (-164, -84)),
        (_FERRY_NORTH_STAIRS, (-131, -206), (-263, -186), (-186, -105)),
    )
    for kernels, origin, (top, bottom), (left, right) in sections:
        if prior is not None:
            # 一步能走约 20 像素。保留少量余量，排除相似的远处墙线。
            top, bottom = max(top, prior.y - 34), min(bottom, prior.y + 34)
            left, right = max(left, prior.x - 34), min(right, prior.x + 34)
        if top > bottom or left > right:
            continue
        pose = _ferry_outline_pose(edges, visible, (xs, ys), kernels, origin, (top, bottom),
                                  allowed_x=(left, right))
        if pose is not None:
            camera = _minimap_camera_angle(rgb)
            if camera is None:
                camera = _minimap_fading_camera_angle(rgb)
            return StreetBridgeReading(*pose, degrees(camera) if camera is not None else None,
                                       western_corridor=True)
    return None


def street_bridge_reading(image) -> StreetBridgeReading | None:
    return _street_bridge_reading(_minimap_rgb(image))


def _street_bridge_reading(rgb) -> StreetBridgeReading | None:
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    outline = cv2.inRange(hsv, (0, 0, 150), (179, 63, 255))
    ys, xs = np.ogrid[:rgb.shape[0], :rgb.shape[1]]
    radius_squared = (xs - _MAP_CENTER[0]) ** 2 + (ys - _MAP_CENTER[1]) ** 2
    # 外圈会被裁掉，角色箭头和视野扇面中心会挡住轮廓。只匹配可读的部分。
    visible = ((12**2 <= radius_squared) & (radius_squared < 84**2)).astype(np.float32)
    outline = (cv2.dilate(outline, np.ones((5, 5), dtype=np.uint8)) != 0) * visible

    def matches(patch, kernel):
        return np.rint(cv2.filter2D(patch, -1, kernel, borderType=cv2.BORDER_CONSTANT))

    north, south, divider = (matches(outline, kernel) for kernel in (*_BRIDGE_RAILS, _BRIDGE_DIVIDER))
    north_total, south_total, divider_total = (matches(visible, kernel)
                                              for kernel in (*_BRIDGE_RAILS, _BRIDGE_DIVIDER))
    rails, rails_total = north + south, north_total + south_total
    recognizable = ((np.maximum(north, south) >= 8) & (divider >= 10)
                    & (rails >= .76 * rails_total) & (divider >= .72 * divider_total))
    score = np.where(recognizable, (rails + divider) / np.maximum(1, rails_total + divider_total), -1)
    y, x = np.unravel_index(score.argmax(), score.shape)
    peak = score[y, x]
    if peak < .80:
        return None
    near_peak = (abs(xs - x) <= 7) & (abs(ys - y) <= 7)
    if np.any((score >= peak - .06) & ~near_peak):
        return None
    peak_y, peak_x = np.where(score >= peak - .01)
    camera = _minimap_camera_angle(rgb)
    if camera is None:
        camera = _minimap_fading_camera_angle(rgb)
    return StreetBridgeReading(_MAP_CENTER[0] - round(float(peak_x.mean())),
                               _MAP_CENTER[1] - round(float(peak_y.mean())),
                               degrees(camera) if camera is not None else None)


def ferry_hall_reading(image, *, past_door, prior=None):
    """用固定锚点和楼梯中央分隔墙定位大厅的西侧通道。"""
    rgb = _minimap_rgb(image)
    bridge = _street_bridge_reading(rgb)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    if prior is not None or bridge is None or bridge.x <= -48:
        west = _ferry_west_junction_reading(rgb, hsv, prior)
        if west is not None:
            return west
        if prior is not None:
            return None
    blue = cv2.inRange(hsv, (88, 105, 175), (117, 255, 255))
    expanded = cv2.dilate(blue, np.ones((3, 3), dtype=np.uint8))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(expanded, 8)
    anchors = []
    for index, (_, _, width, height, _) in enumerate(stats[1:], 1):
        if not (29 <= width <= 39 and 30 <= height <= 41):
            continue
        ys, xs = np.nonzero((labels == index) & (blue != 0))
        if len(xs) < 220:
            continue
        dx = round(float(np.median(xs))) - _MAP_CENTER[0]
        dy = round(float(np.median(ys))) - _MAP_CENTER[1]
        if 16 <= dy <= 62:
            # 锚点在分隔墙东侧 46、南侧 23 小地图像素。
            anchors.append((46 - dx, 23 - dy))
    if len(anchors) == 1 and bridge is not None:
        x, y = anchors[0]
        return bridge if hypot(x - bridge.x, y - bridge.y) <= 9 else None
    if len(anchors) > 1:
        return None
    if bridge is not None:
        # 走过分隔墙后，锚点会出画，此时接着跟踪分隔墙。
        return bridge if not anchors and (bridge.at_west_exit or past_door and bridge.x <= 30) else None
    if not past_door or not anchors:
        return None
    x, y = anchors[0]
    if not (18 <= x <= 94 and -34 <= y <= 14):
        return None
    camera = _minimap_camera_angle(rgb)
    if camera is None:
        camera = _minimap_fading_camera_angle(rgb)
    return StreetBridgeReading(x, y, degrees(camera) if camera is not None else None)


def _street_bridge_vector(x, y):
    """Follow the north opening, then leave the bridge through the west junction."""
    if x <= -10:
        if y <= -35 and x > -15:
            return -17 - x, 0
        if not -15 <= y <= 10:
            return 0, -8 - y
        return -64 - x, 0
    if y <= -37 and x <= 24:
        return -17 - x, 0
    if x >= 23:
        if y < -23 or -16 <= y <= 10:
            return 18 - x, 0
        return 0, -8 - y
    if x >= 11:
        return 0, -43 - y
    return None  # 此位置在隔挡内，轮廓有可能读错。


def _ferry_bridge_vector(x, y):
    if -12 <= x <= -6 and -34 <= y <= -16:
        # 先离开分隔墙西北角，再转入西侧通道。
        return -17 - x, 0
    if x <= 30:
        return _street_bridge_vector(x, y)
    if -13 <= y <= 13:
        return 24 - x, -2 - y
    if -34 <= y < -13 and x <= 76:
        # 北侧弯道先绕开环形商区内圈，再对准西梯。
        if x > 64 and y < -22:
            return 61 - x, 0
        return 0, -8 - y
    return None


_FERRY_NORTH_CENTERLINE = ((-252, -163), (-212, -136), (-173, -117), (-153, -107), (-118, -86),
                          (-88, -78), (-55, -72), (-24, -68), (16, -67))
_FERRY_NORTH_END = _FERRY_NORTH_CENTERLINE[0][0]


# 各点经过斜梯、庭院拐弯、北梯，再到广场。转弯处缩短前视距离以留出墙边余量。
_FERRY_STAIR_EXIT = (980, 109)
_FERRY_NORTH_WAYPOINTS = ((783, 563), (760, 538), (730, 500), (702, 471), (689, 449),
                         (700, 416), (709, 385), (726, 351), (738, 300), (750, 275),
                         (763, 237), (777, 207), (793, 181), (822, 172), (862, 164),
                         (892, 175), (938, 194), (956, 158), (970, 130), _FERRY_STAIR_EXIT,
                         (1013, 123), (1057, 151), (1095, 179), (1134, 221),
                         (1171, 274), (1195, 323), (1213, 372), (1225, 411))


def _ferry_north_vector(x, y):
    candidates = []
    for index, ((ax, ay), (bx, by)) in enumerate(zip(_FERRY_NORTH_WAYPOINTS, _FERRY_NORTH_WAYPOINTS[1:])):
        dx, dy = bx - ax, by - ay
        length = hypot(dx, dy)
        fraction = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / length**2))
        candidates.append((hypot(ax + dx * fraction - x, ay + dy * fraction - y), -index, fraction))
    offset, reverse_index, fraction = min(candidates)
    index = -reverse_index
    if offset > 45:
        return None
    ax, ay = _FERRY_NORTH_WAYPOINTS[index]
    bx, by = _FERRY_NORTH_WAYPOINTS[index + 1]
    length = hypot(bx - ax, by - ay)
    if (1 - fraction) * length <= 8 and offset <= 10 and index + 2 < len(_FERRY_NORTH_WAYPOINTS):
        ax, ay = bx, by
        bx, by = _FERRY_NORTH_WAYPOINTS[index + 2]
        length, fraction = hypot(bx - ax, by - ay), 0.0
    # Keep the right-angle stair corners inside the route instead of cutting across the rail.
    lookahead = 19 if 870 <= x <= 985 or 414 <= y <= 488 and x < 800 else 29
    target = min(1.0, fraction + lookahead / length)
    return ax + (bx - ax) * target - x, ay + (by - ay) * target - y


def _at_ferry_outer_exit(reading):
    return reading.ferry_north and 1207 <= reading.x + _FERRY_MAP_ORIGIN[0] <= 1247 and (
        402 <= reading.y + _FERRY_MAP_ORIGIN[1] <= 424
    )


def on_ferry_promenade(reading):
    return reading is not None and reading.ferry_north and reading.x >= 84 and -675 <= reading.y <= -350


@dataclass(frozen=True)
class FerryPromenadeReading:
    bearing: float
    meters: int | None
    map_bearing: float
    paired_edges: bool = True


def _promenade_minimap_passage(hsv):
    gold = cv2.inRange(hsv, (10, 74, 150), (43, 255, 255))
    pale = cv2.inRange(hsv, (0, 0, 213), (179, 84, 255))
    _, _, stats, _ = cv2.connectedComponentsWithStats(pale, 8)
    points = []
    for left, top, width, height, area in stats[1:]:
        if not (1 <= width <= 5 and 12 <= height <= 23 and area >= 21):
            continue
        x, y = int(left + width // 2 - 8), int(top + height // 2)
        dx, dy = x - _MAP_CENTER[0], y - _MAP_CENTER[1]
        if not 17 <= hypot(dx, dy) <= 94:
            continue
        if any(_compact_passage_arrow(pale, gold, x + ox, y + oy)
               for ox in (-1, 0, 1) for oy in (-2, 0, 2)):
            points.append(degrees(atan2(dy, dx)))
    return points[0] if len(points) == 1 else None


_PROMENADE_Y = np.arange(_MINIMAP_BOUNDS[3] - _MINIMAP_BOUNDS[1])[:, None] - _MAP_CENTER[1]
_PROMENADE_X = np.arange(_MINIMAP_BOUNDS[2] - _MINIMAP_BOUNDS[0])[None, :] - _MAP_CENTER[0]
_PROMENADE_DISK = _PROMENADE_X ** 2 + _PROMENADE_Y ** 2 <= 81 ** 2
_PROMENADE_WIDTH = 60


def _promenade_lane(hsv, angle):
    """Fit the curbs in coordinates aligned with the quest's passage arrow."""
    radians = np.deg2rad(angle)
    cosine, sine = np.cos(radians), np.sin(radians)
    depth = _PROMENADE_X * cosine + _PROMENADE_Y * sine
    lateral = -_PROMENADE_X * sine + _PROMENADE_Y * cosine
    outline = cv2.inRange(hsv, (0, 0, 160), (179, 110, 255))
    outline[~(_PROMENADE_DISK & (depth >= -23) & (depth <= 67))] = 0
    segments = cv2.HoughLinesP(outline, 1, np.pi / 180, 15, minLineLength=23, maxLineGap=11)
    if segments is None:
        return None

    edges = []
    for x1, y1, x2, y2 in segments[:, 0]:
        start, end = depth[y1, x1], depth[y2, x2]
        span = abs(end - start)
        if span < 42 or min(start, end) > 15 or max(start, end) < 34:
            continue
        slope = (lateral[y2, x2] - lateral[y1, x1]) / (end - start)
        offset = lateral[y1, x1] + (18 - start) * slope
        if abs(slope) <= .62 and abs(offset) <= 65:
            edges.append((float(offset), float(slope), float(span)))

    pairs = []
    for left, left_slope, left_span in edges:
        for right, right_slope, right_span in edges:
            width = right - left
            if left > 4 or right < -4 or not 46 <= width <= 76 or abs(left_slope - right_slope) > .23:
                continue
            confidence = min(left_span, right_span) - abs(width - _PROMENADE_WIDTH) - 42 * abs(left_slope - right_slope)
            pairs.append((confidence, (left + right) / 2, (left_slope + right_slope) / 2))
    if pairs:
        _, center, slope = max(pairs)
        return degrees(atan2(center + 28 * slope, 46)), True

    # 只见一侧时用已校准的路宽短步回中，拒绝互相冲突的边线。
    single = [(span, offset, slope) for offset, slope, span in edges if span >= 58 and 22 <= abs(offset) <= 61]
    if not single or (min(edge[1] for edge in single) < 0 < max(edge[1] for edge in single)):
        return None
    _, offset, slope = max(single)
    center = offset - np.copysign(_PROMENADE_WIDTH / 2, offset)
    return degrees(atan2(center + 28 * slope, 46)), False


def ferry_promenade_reading(image, read_distance, *, active=False):
    """Follow a marked passage only when the minimap shows room to walk toward it."""
    if not active:
        scene = np.asarray(image.resize((480, 270)).convert("RGB"))[16:104, 97:408]
        hsv = cv2.cvtColor(scene, cv2.COLOR_RGB2HSV)
        sky = cv2.inRange(hsv, (83, 48, 179), (109, 188, 255))
        if cv2.countNonZero(sky) < .065 * sky.size:
            return None  # 独立恢复必须先看到外廊上方的开阔天空。
    rgb = _minimap_rgb(image)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    target = _promenade_minimap_passage(hsv)
    camera = _ferry_north_camera(rgb)
    if camera is None and active:
        alternate = _minimap_fading_camera_angle(rgb)
        if alternate is not None:
            camera = degrees(alternate)
    if camera is None:
        return None
    point, meters = quest_passage_reading(image, read_distance, max_distance=115, recover_caps=True)
    if target is None and (point is None or meters is None):
        return None
    if not active and target is None and (abs(point[0] - 960) > 535 or point[1] > 570 or meters < 15):
        return None
    if target is None:
        target = camera + degrees(atan2(point[0] - 960, 1020))
    goal = (target - camera + 180) % 360 - 180
    if point is not None and abs((goal - degrees(atan2(point[0] - 960, 1020)) + 180) % 360 - 180) > 27:
        meters = None  # 屏幕上的另一枚箭头不能充当小地图目标的距离。
    lane = _promenade_lane(hsv, target)
    if lane is None:
        if active and meters is not None and meters <= 13:
            return FerryPromenadeReading(goal, meters, target, paired_edges=False)
        return None
    bias, paired = lane
    if not active and not paired and meters is None:
        return None
    return FerryPromenadeReading((goal + bias + 180) % 360 - 180, meters, target, paired)


@dataclass
class FerryPromenadeSteering:
    previous: FerryPromenadeReading | None = None
    last_walk: int | None = None
    active: bool = False
    complete: bool = False
    moves: int = 0
    stalls: int = 0
    turns: int = 0
    verified_walk: bool = False
    blind_walks: int = 0

    def forget_frame(self):
        self.previous = None

    def choose(self, reading):
        previous, self.previous = self.previous, reading
        if reading is None or previous is None:
            return None
        if abs((previous.map_bearing - reading.map_bearing + 180) % 360 - 180) > 22:
            return None
        if previous.meters is not None and reading.meters is not None and abs(previous.meters - reading.meters) > 9:
            return None
        if reading.meters is not None and reading.meters <= 13:
            self.complete = previous.meters is not None and previous.meters <= 13
            return None
        heading_change = (reading.bearing - previous.bearing + 180) % 360 - 180
        if abs(heading_change) > 12:
            return None
        if self.last_walk is not None and reading.meters is not None:
            self.verified_walk = reading.meters < self.last_walk
            self.stalls = 0 if self.verified_walk else self.stalls + 1
            self.blind_walks = 0
            self.last_walk = None
        self.active = True
        if self.stalls >= 3 or self.moves >= 32 or self.turns >= 4:
            return None
        bearing = (reading.bearing - heading_change / 2 + 180) % 360 - 180
        if abs(bearing) > 12:
            return "turn", round(14 * max(-30, min(30, bearing)))
        if reading.meters is None:
            return None if self.blind_walks >= 6 else ("w", .82 if reading.paired_edges else .55)
        if not reading.paired_edges:
            return "w", .55
        return "w", (1.32 if reading.meters > 24 else .76) if self.verified_walk else .66

    def sent(self, operation, reading):
        self.moves += 1
        if operation == "turn":
            self.turns += 1
            self.previous = None
        else:
            self.turns = 0
            if reading.meters is None:
                self.blind_walks += 1
            else:
                self.last_walk = reading.meters


def at_ferry_station_stairs(reading):
    return reading is not None and reading.ferry_north and (
        825 <= reading.x + _FERRY_MAP_ORIGIN[0] <= 932 and 132 <= reading.y + _FERRY_MAP_ORIGIN[1] <= 206
    )


def _ferry_west_vector(x, y):
    # 出厅后沿北侧通道走。大厅正东的远处任务标记会隔着楼层把人带回室内。
    if y <= _FERRY_NORTH_END:
        return None
    target_y = max(_FERRY_NORTH_END, y - 27)
    for (start_y, start_x), (end_y, end_x) in zip(_FERRY_NORTH_CENTERLINE, _FERRY_NORTH_CENTERLINE[1:]):
        if start_y <= target_y <= end_y:
            fraction = (target_y - start_y) / (end_y - start_y)
            return start_x + fraction * (end_x - start_x) - x, target_y - y
    return None


@dataclass
class StreetBridgeSteering:
    previous: StreetBridgeReading | None = None
    last_move: tuple[StreetBridgeReading, str] | None = None
    heading: float | None = None
    strokes: int = 0
    stalls: int = 0
    crossing: bool = False
    complete: bool = False
    probing: bool = False
    west_entered: bool = False
    north_entered: bool = False
    north_pose: StreetBridgeReading | None = None

    def forget_frame(self):
        self.previous = self.last_move = self.heading = None
        self.north_pose = None

    def choose(self, reading, *, ferry_hall=False):
        """Return (owns movement, command); wait rather than moving on an ambiguous frame."""
        if self.complete:
            return False, None
        previous, self.previous = self.previous, reading
        if ferry_hall and self.west_entered and reading is not None and not reading.western_corridor:
            reading = None
        if reading is None:
            self.previous = None
            if ferry_hall:
                if self.west_entered and self.last_move is not None:
                    # 只保留一次有效位移的复核。漏掉第二帧就重新确认站位。
                    if previous is None:
                        self.last_move = self.heading = None
                else:
                    self.forget_frame()
            return self.crossing, None
        west = ferry_hall and reading.western_corridor
        north = west and reading.ferry_north
        if self.north_entered and not north:
            return self.crossing, None
        if west and not north:
            if not (-186 <= reading.x <= -44 and _FERRY_NORTH_END - 12 <= reading.y <= 26):
                return self.crossing, None
        elif not west and not (-75 <= reading.x <= (94 if ferry_hall else 70) and -58 <= reading.y <= 36):
            return self.crossing, None
        last, self.last_move = self.last_move, None
        if north and (previous is None or not previous.ferry_north):
            return True, None
        if west and not self.west_entered:
            last = None
            if previous is None or not previous.western_corridor:
                return True, None
        if last is not None:
            before, key = last
            dx, dy = reading.x - before.x, reading.y - before.y
            if hypot(dx, dy) < 3.5:
                self.stalls += 1
            elif self.heading is None or hypot(dx, dy) >= 10:
                self.stalls = 0
                angle = degrees(atan2(dy, dx)) - {"w": 0, "d": 90, "s": 180, "a": -90}[key]
                expected = self.heading if self.heading is not None else before.camera
                if expected is None or abs((angle - expected + 180) % 360 - 180) <= 18:
                    self.heading = angle
            else:
                self.stalls = 0
        elif previous is None or hypot(reading.x - previous.x, reading.y - previous.y) > 5:
            return True, None
        elif (west and previous.camera is not None and reading.camera is not None
              and abs((reading.camera - previous.camera + 180) % 360 - 180) > 12):
            return True, None
        self.crossing = True
        if west:
            self.west_entered = True
        if north:
            self.north_entered = True
            self.north_pose = reading
            if _at_ferry_outer_exit(reading):
                if previous is not None and _at_ferry_outer_exit(previous) and hypot(
                        previous.x - reading.x, previous.y - reading.y) <= 7:
                    self.complete = True
                    return False, None
                return True, None
        if reading.at_west_exit and not ferry_hall:
            self.complete = True
            return False, None
        if reading.at_west_exit and not west:
            return True, None
        if self.stalls >= 3 or self.strokes >= (56 if north else 36 if west else 22):
            return True, None
        stair_threshold = False
        if north:
            x = reading.x + _FERRY_MAP_ORIGIN[0]
            y = reading.y + _FERRY_MAP_ORIGIN[1]
            stair_threshold = 960 <= x <= 1004 and 115 < y <= 145
            if stair_threshold:
                # 先穿过折返梯的门洞。越过门框前，外廊更近的线段实际在墙后。
                vector = _FERRY_STAIR_EXIT[0] - x, _FERRY_STAIR_EXIT[1] - y
            else:
                vector = _ferry_north_vector(x, y)
        else:
            vector_for = _ferry_west_vector if west else _ferry_bridge_vector if ferry_hall else _street_bridge_vector
            vector = vector_for(reading.x, reading.y)
        if vector is None:
            return True, None
        camera = self.heading
        if camera is None or ferry_hall and reading.camera is not None:
            camera = reading.camera
        if north and camera is not None:
            self.heading = camera
        if camera is None:
            # 只在传送落点的开阔地上校准一次，通过前后两帧的位移得出镜头朝向。
            if not ferry_hall and not self.probing and reading.x >= 32 and -16 <= reading.y <= 10:
                return True, ("s", .48)
            return True, None
        bearing = (degrees(atan2(vector[1], vector[0])) - camera + 180) % 360 - 180
        face_path = west or ferry_hall and reading.x > 30
        axis = 0 if face_path else round(bearing / 90)
        if stair_threshold and abs(bearing + 90) <= 18:
            # 镜头已朝向右门框时，向左移出墙角，然后重新确认落点。
            axis = -1
        remainder = bearing - axis * 90
        if abs(remainder) > (18 if west else 13 if face_path else 20):
            if west:
                # 使用实机的转向比例，每次最多转约 55°，下一帧复核镜头方向。
                return True, ("turn", round(15 * max(-55, min(55, remainder))))
            if face_path:
                remainder = max(-75, min(75, remainder))
            return True, ("turn", round(remainder * 6))
        key = ("w", "d", "s", "a")[axis % 4]
        if stair_threshold:
            maximum_hold = .65
        else:
            maximum_hold = 1.65 if north and abs(remainder) <= 12 else 1.25 if ferry_hall else 1.7
        duration = min(maximum_hold, max(.32, hypot(*vector) / 18 if north else hypot(*vector) / 16))
        return True, (key, round(duration, 2))

    def moved(self, reading, operation):
        self.strokes += 1
        if operation == "turn":
            self.previous = self.last_move = self.heading = None
            return
        if self.heading is None and reading.camera is None:
            self.probing = True
        self.last_move = reading, operation


def _minimap_quest_target(hsv, *, jump_gate=False, exit_marker=False):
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
    if not goals:
        # 小地图边缘的任务标记可以分成上下两个金色尖角。用浅金色外框
        # 确认两者属于同一个标记，也保留入口和出口的近距离识别。
        outline = cv2.inRange(hsv, (12, 25, 148), (43, 255, 255))
        outline = cv2.dilate(outline, np.ones((5, 5), dtype=np.uint8))
        scores = cv2.filter2D(outline.astype(np.float32) / 255, -1, _GATE_DIAMOND,
                              borderType=cv2.BORDER_CONSTANT)
        if jump_gate or exit_marker:
            _, _, regions, _ = cv2.connectedComponentsWithStats((scores >= .72).astype(np.uint8), 8)
            for x, y, box_width, box_height, _ in regions[1:]:
                dx = x + box_width / 2 - player_x
                dy = y + box_height / 2 - player_y
                radius = hypot(dx, dy)
                core = gold[max(0, y - 10):y + 15, max(0, x - 10):x + 15]
                if 9 <= radius <= (96 if exit_marker else 65) and np.count_nonzero(core) >= 36:
                    goals.append((dx, dy, radius))
        else:
            tips = [(x + w / 2, y + h / 2) for x, y, w, h, area in stats[1:]
                    if 10 <= w <= 21 and 8 <= h <= 17 and .25 <= area / (w * h) <= .69]
            for i, (left_x, upper_y) in enumerate(tips):
                for right_x, lower_y in tips[i + 1:]:
                    if abs(left_x - right_x) > 5 or not 12 <= abs(upper_y - lower_y) <= 27:
                        continue
                    x, y = round((left_x + right_x) / 2), round((upper_y + lower_y) / 2)
                    dx, dy = x - player_x, y - player_y
                    radius = hypot(dx, dy)
                    if (58 <= radius <= 96
                            and scores[max(0, y - 10):y + 11, max(0, x - 8):x + 9].max() >= .65):
                        goals.append((dx, dy, radius))
    return goals[0] if len(goals) == 1 else None


def minimap_quest_reading(image, *, jump_gate=False, exit_marker=False):
    """Return the quest bearing relative to the camera and its map radius."""
    rgb = _minimap_rgb(image)
    goal = _minimap_quest_target(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV),
                                jump_gate=jump_gate, exit_marker=exit_marker)
    if goal is None:
        return None
    camera = None if jump_gate or exit_marker else _minimap_fading_camera_angle(rgb)
    if camera is None:
        camera = _minimap_camera_angle(rgb)
    if camera is None:
        return None
    dx, dy, radius = goal
    return _relative_bearing(dx, dy, camera), radius


def _tower_landing_outline(half_width, depth):
    outline = np.zeros((2 * depth + 1, 2 * (half_width + 20) + 1), dtype=np.float32)
    center = half_width + 20
    for start, stop in ((0, 18), (2 * center - 17, 2 * center + 1)):
        outline[depth, start:stop] = .125 / (stop - start)
    for side in (center - half_width, center + half_width):
        outline[depth + 3:2 * depth - 2, side] = .25 / (depth - 5)
    outline[-1, center - half_width + 1:center + half_width] = .25 / (2 * half_width - 1)
    return outline


_TOWER_LANDING_OUTLINES = tuple(_tower_landing_outline(width, depth) for width, depth in ((7, 17), (8, 21)))


def tower_office_landing(image, world, distance):
    """Locate the white elevator alcove outline and the camera on the office landing."""
    rgb = _minimap_rgb(image)
    low, high = rgb.min(axis=2), rgb.max(axis=2)
    white = (low >= 145) & (high <= 239) & (high - low <= 25)
    floor = (low >= 31) & (high <= 116) & (high - low <= 11)
    white = cv2.dilate(white.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(np.float32)
    candidates = []
    for outline in _TOWER_LANDING_OUTLINES:
        depth = outline.shape[0] // 2
        score = cv2.filter2D(white, -1, outline, borderType=cv2.BORDER_CONSTANT)
        ys, xs = np.nonzero((score >= .86) & _PROMENADE_DISK)
        for y, x in zip(ys, xs):
            if not (22 <= x < 178 and 39 <= y <= 149):
                continue
            inside = floor[y + 5:y + depth - 3, x - 4:x + 5]
            approach = floor[y - 8:y - 2, x - 12:x + 13]
            if inside.mean() >= .60 and approach.mean() >= .65:
                candidates.append((float(score[y, x]), int(x), int(y)))
    if not candidates:
        return None
    best, x, y = max(candidates)
    if any(score >= best - .07 and max(abs(x - other_x), abs(y - other_y)) > 7
           for score, other_x, other_y in candidates):
        return None

    camera = _minimap_fading_camera_angle(rgb)
    if camera is None:
        camera = _minimap_camera_angle(rgb)
    if camera is None and world is not None and distance is not None and abs(world[0] - 960) <= 480:
        goal = _minimap_quest_target(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV), exit_marker=True)
        if goal is not None and goal[2] >= 20:
            # The landing wall can hide the camera tint. Pair the same quest's two pins.
            camera = atan2(goal[1], goal[0]) - atan2(world[0] - 960, 1020)
    return (x - _MAP_CENTER[0], y - _MAP_CENTER[1]), None if camera is None else degrees(camera)


def _tower_hall_stair_outline(radius):
    angles = np.deg2rad(np.arange(0, 61, 5))
    rails = [(round(radius - rail * np.cos(angle)), round(rail * np.sin(angle)))
             for rail in (radius, radius - 17) for angle in angles]
    shoulders = [(x, 0) for x in (-30, -24, -18, -12, -6, 22, 27, 32, 37, 42)]
    outline = _outline_kernel(rails + shoulders, half_width=51, half_height=61)
    return outline / outline.sum()


_TOWER_HALL_STAIRS = tuple(_tower_hall_stair_outline(radius) for radius in (62, 68))


def _tower_hall_upper_outline():
    # 上层入口两侧的扶栏不对称：内侧长直边，外侧短边和向下的折角。
    groups = (
        [(x, 0) for x in range(3, 37, 4)],
        [(x, 0) for x in range(-27, -14, 2)],
        [(0, y) for y in range(3, 11, 2)],
        [(-28, 4), (-28, 7), (-26, 10), (-22, 13), (-17, 16)],
        [(-15, 4), (-15, 8), (-14, 12), (-13, 16)],
    )
    outline = np.zeros((37, 75), dtype=np.float32)
    for points in groups:
        for x, y in points:
            outline[y + 18, x + 37] = 1 / (len(groups) * len(points))
    return outline


_TOWER_HALL_UPPER = _tower_hall_upper_outline()


def _tower_hall_upper_stair(white, sides):
    player_x, player_y = _MAP_CENTER
    edges = cv2.dilate(white, np.ones((3, 3), dtype=np.uint8)).astype(np.float32)
    candidates = []
    for side in sides:
        outline = _TOWER_HALL_UPPER if side == 1 else np.fliplr(_TOWER_HALL_UPPER)
        scores = cv2.filter2D(edges, -1, outline, borderType=cv2.BORDER_CONSTANT)
        ys, xs = np.nonzero(scores[player_y - 32:player_y + 23] >= .90)
        for y, x in zip(ys + player_y - 32, xs):
            if not -24 <= side * (player_x - x) <= 10:
                continue
            gap = x + side * np.arange(-12, -3)
            if np.count_nonzero(white[y - 2:y + 3, gap]) > 5:
                continue  # 连起来的横边是墙，不能作为楼梯开口。
            candidates.append((float(scores[y, x]), side, int(x), int(y)))
    if not candidates:
        return None
    score = max(candidate[0] for candidate in candidates)
    peaks = [(side, x, y) for value, side, x, y in candidates if value >= score - .04]
    peak_sides, xs, ys = zip(*peaks)
    if len(set(peak_sides)) > 1 or max(xs) - min(xs) > 6 or max(ys) - min(ys) > 6:
        return None
    side = peak_sides[0]
    x, y = round(float(np.mean(xs))), round(float(np.mean(ys)))
    return side, side * (player_x - x), player_y - y


@dataclass(frozen=True)
class TowerHallStairReading:
    # 左右梯镜像，x 向楼梯内侧为正，y 向楼梯脚为正。换层时参考点随轮廓改变。
    side: int
    x: int
    y: int
    camera: float | None
    upper: bool = False


def tower_hall_stair_reading(image, preferred_side=None, previous=None):
    rgb = _minimap_rgb(image)
    low, high = rgb.min(axis=2), rgb.max(axis=2)
    white = ((low >= 140) & (high - low <= 48)).astype(np.uint8)
    sides = (1, -1) if preferred_side is None else (preferred_side,)
    player_x, player_y = _MAP_CENTER
    stairs = []
    upper = None
    if previous is None or previous.upper or (0 <= previous.x <= 35 and previous.y <= 36):
        upper = _tower_hall_upper_stair(white, sides)
    if upper is None and (previous is None or not previous.upper):
        edges = cv2.dilate(white, np.ones((5, 5), dtype=np.uint8)).astype(np.float32)
        for side in sides:
            scores = np.maximum.reduce([
                cv2.filter2D(edges, -1, outline if side == 1 else np.fliplr(outline),
                             borderType=cv2.BORDER_CONSTANT)
                for outline in _TOWER_HALL_STAIRS
            ])
            # Discard matches which could not put the character on this stair's approach or landing.
            offsets = side * (player_x - np.arange(scores.shape[1]))
            scores[:, (offsets < -75) | (offsets > 86)] = 0
            scores[:player_y - 81] = scores[player_y + 19:] = 0
            if previous is not None and side == previous.side:
                scores[:, abs(offsets - previous.x) > 30] = 0
                scores[abs(player_y - np.arange(scores.shape[0]) - previous.y) > 30] = 0
            _, score, _, (x, y) = cv2.minMaxLoc(scores)
            if score < .76:
                continue
            scores[max(0, y - 6):y + 7, max(0, x - 8):x + 9] = 0
            if scores.max() >= score - .025:
                continue
            local_x, local_y = side * (player_x - x), player_y - y
            stairs.append((hypot(local_x - 38, local_y - 59), side, local_x, local_y))
    if upper is not None:
        side, x, y = upper
    elif stairs:
        _, side, x, y = min(stairs)
    else:
        return None
    camera = _minimap_fading_camera_angle(rgb)
    if camera is None:
        camera = _minimap_camera_angle(rgb)
    if camera is None:
        target = _minimap_quest_target(cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV), exit_marker=True)
        if target is not None and target[2] >= 30:
            point, _ = quest_reading(image, lambda _: None, primary=True, exit_marker=True, ordinary_exit=True)
            if point is not None and abs(point[0] - 960) <= 575:
                camera = atan2(target[1], target[0]) - atan2(point[0] - 960, 1020)
    return TowerHallStairReading(side, x, y, None if camera is None else degrees(camera), upper is not None)


@dataclass
class TowerHallStairSteering:
    previous: TowerHallStairReading | None = None
    last_pose: TowerHallStairReading | None = None
    walked_from: TowerHallStairReading | None = None
    side: int | None = None
    stalls: int = 0
    inputs: int = 0
    complete: bool = False
    landing_hits: int = 0
    last_turn: int = 0
    camera_searches: int = 0

    def forget_frame(self):
        self.previous = self.last_pose = self.walked_from = None
        self.landing_hits = 0
        self.last_turn = self.camera_searches = 0

    def choose(self, reading):
        if self.complete:
            return False, None
        previous, self.previous = self.previous, reading
        if reading is None:
            return self.side is not None, None
        x, y = reading.x, reading.y
        if previous is None or previous.side != reading.side or previous.upper != reading.upper:
            self.landing_hits = 0
            return True, None
        displacement = max(abs(x - previous.x), abs(y - previous.y))
        changing_floor = self.last_pose is not None and self.last_pose.upper != reading.upper
        if ((self.side is None or changing_floor) and displacement > 5) or displacement > 30:
            return True, None
        if self.side is None:
            self.side = reading.side
        if changing_floor:
            self.walked_from = None
            self.stalls = self.last_turn = self.camera_searches = 0
        self.last_pose = reading
        if self.walked_from is not None:
            displacement = hypot(x - self.walked_from.x, y - self.walked_from.y)
            self.stalls = self.stalls + 1 if displacement < 3 else 0
            self.walked_from = None
        on_landing = -20 <= x <= 3 if reading.upper else 0 <= x <= 22
        if y <= -7 and on_landing:
            self.landing_hits += 1
            self.complete = self.landing_hits >= 2
            return not self.complete, None
        self.landing_hits = 0
        if self.stalls >= 3 or self.inputs >= 60:
            return True, None
        if reading.camera is None:
            if self.last_turn and self.camera_searches < 4:
                return True, ("turn", self.last_turn)
            return True, None

        stair_center = 65 - max(0, 56**2 - max(0, y)**2) ** .5
        if reading.upper:
            target = -7, -13
        elif 34 <= y < 64 and x < 13:
            # The curved rail and the chairs pinch off the inside of this approach.
            # Use the open outer aisle and pass the chairs before heading across.
            target = (-18, y) if x > -12 else (-17, 69)
        elif y >= 61 and x < 31:
            target = 39, max(66, y)
        elif y < 46 and abs(x - stair_center) > 13:
            target = x, 43
        elif y >= 49 and abs(x - 38) > 8:
            target = 38, 55
        elif y > 43:
            target = 20, 37
        elif y > 28:
            target = 12, 23
        elif y > 13:
            target = 9, 8
        else:
            target = 9, -14
        dx, dy = (target[0] - x) * reading.side, target[1] - y
        bearing = (degrees(atan2(dy, dx)) - reading.camera + 180) % 360 - 180
        if abs(bearing) > 14:
            return True, ("turn", round(max(-430, min(430, bearing * 11))))
        max_walk = .80 if reading.upper else 1.08
        seconds = round(max(.32, min(max_walk, hypot(dx, dy) / 18)), 2)
        return True, ("w", seconds)

    def sent(self, command, reading):
        self.inputs += 1
        self.camera_searches = self.camera_searches + 1 if reading.camera is None else 0
        if command[0] == "w":
            self.walked_from = reading
            self.last_turn = 0
        else:
            self.last_turn = command[1]


@dataclass(frozen=True)
class StreetLaneReading:
    bearing: float
    offset: float
    goal: tuple[float, float]


def _street_edge_target(hsv):
    # 花坛弯道处小地图上的任务标记有一部分会被裁掉。
    gold = cv2.inRange(hsv, (14, 138, 175), (40, 255, 255))
    connected = cv2.dilate(gold, np.ones((7, 7), dtype=np.uint8))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(connected, 8)
    player_x, player_y = _MAP_CENTER
    candidates = []
    for index, (_, _, width, height, _) in enumerate(stats[1:], 1):
        if not (22 <= width <= 48 and 20 <= height <= 49):
            continue
        ys, xs = np.nonzero((labels == index) & (gold != 0))
        if len(xs) < 105:
            continue
        dx, dy = float(np.median(xs)) - player_x, float(np.median(ys)) - player_y
        radius = hypot(dx, dy)
        if dy < -42 and 69 <= radius <= 100:
            candidates.append((dx, dy, radius))
    return candidates[0] if len(candidates) == 1 else None


def street_lane_reading(image) -> StreetLaneReading | None:
    """Read the northbound lane around the planter after the west bridge exit."""
    rgb = _minimap_rgb(image)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    goal = _minimap_quest_target(hsv) or _street_edge_target(hsv)
    if goal is None or goal[1] >= -24:
        return None
    outline = cv2.inRange(hsv, (0, 0, 145), (179, 94, 255))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(outline, 8)
    # 忽略图标和短边。只接受能在多个前视距离见到的成对护栏。
    tall = (stats[:, cv2.CC_STAT_HEIGHT] >= 35) & (stats[:, cv2.CC_STAT_AREA] >= 50)
    tall[0] = False
    player_x, player_y = _MAP_CENTER
    gaps = []
    for depth in (17, 24, 31, 38):
        edges = np.flatnonzero(tall[labels[player_y - depth]]) - player_x
        options = [(int(left), int(right)) for left, right in zip(edges, edges[1:])
                   if 25 <= right - left <= 100 and left <= 5 and right >= -5
                   and max(abs(left), abs(right)) <= 75]
        if not options:
            continue
        left, right = min(options, key=lambda pair: max(0, pair[0], -pair[1]))
        if gaps and max(abs(left - gaps[-1][1]), abs(right - gaps[-1][2])) > 14:
            break
        gaps.append((depth, left, right))
    if len(gaps) < 3 or gaps[0][0] > 24:
        return None
    dx, dy, radius = goal
    if radius <= 71 and all(left + 7 <= -depth * dx / dy <= right - 7
                            for depth, left, right in gaps if depth < -dy):
        return None  # 金标与当前车道之间已有通路，交回常规接近逻辑。
    offsets = [max(left + 13, min(0, right - 13)) for _, left, right in gaps]
    offset = float(np.median(offsets))
    camera = _minimap_fading_camera_angle(rgb)
    if camera is None:
        camera = _minimap_camera_angle(rgb)
    if camera is None:
        return None
    return StreetLaneReading(_relative_bearing(offset, -27, camera), offset, (dx, dy))


@dataclass
class StreetLaneSteering:
    previous: StreetLaneReading | None = None
    engaged: bool = False
    misses: int = 0
    turns: int = 0

    def forget_frame(self):
        self.previous = None
        self.misses = 0

    def choose(self, reading):
        previous, self.previous = self.previous, reading
        if reading is None:
            self.misses += 1
            if self.misses >= 3:
                self.engaged = False
                self.turns = 0
            return self.engaged, None
        self.misses = 0
        if not self.engaged:
            if previous is None or hypot(*(a - b for a, b in zip(reading.goal, previous.goal))) > 9:
                return True, None
            self.engaged = True
        if abs(reading.bearing) <= 13:
            return True, ("w", 1.05)
        if self.turns >= 8:
            return True, None
        if (previous is not None and reading.bearing * previous.bearing < 0
                and abs(previous.bearing) > 13):
            return True, None  # 转向反号时先复核，避免边界附近两帧来回甩镜头。
        amount = max(55, min(480, round(abs(reading.bearing) * 7)))
        return True, ("turn", amount if reading.bearing > 0 else -amount)

    def moved(self, operation):
        self.turns = self.turns + 1 if operation == "turn" else 0


def street_stair_reading(image):
    """Recognize the near, elevated objective and the lit path up to it."""
    rgb = _minimap_rgb(image)
    minimap = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    px, py = _MAP_CENTER
    center = minimap[py - 19:py + 20, px - 19:px + 20]
    if np.count_nonzero(cv2.inRange(center, (14, 105, 169), (40, 255, 255))) < 34:
        return None

    hsv, left, top = _world_hsv(image, True, bottom=847)
    upper = cv2.inRange(hsv[:215 - top], (10, 57, 184), (42, 246, 255))
    _, _, shapes, _ = cv2.connectedComponentsWithStats(upper, 8)
    beacons = []
    for x, y, width, height, area in shapes[1:]:
        center_x = x + width // 2
        if not (590 <= center_x + left <= 1330 and 9 <= width <= 14 and 6 <= height <= 12
                and 34 <= area <= 74 and .33 <= area / (width * height) <= .67):
            continue
        tip = upper[y:y + height, x:x + width]
        if np.count_nonzero(tip[:height // 2]) >= np.count_nonzero(tip[height // 2:]):
            continue
        body = upper[y + height + 4:y + height + 34, center_x - 14:center_x + 15]
        if body.shape[0] >= 23 and 84 <= np.count_nonzero(body) <= 340:
            beacons.append((center_x + left, y + top))
    if len(beacons) != 1:
        return None

    tread_top = 378 - top
    lights = cv2.inRange(hsv[tread_top:], (10, 37, 157), (39, 226, 255))
    _, _, shapes, _ = cv2.connectedComponentsWithStats(lights, 8)
    banks = [[], []]
    for x, y, width, height, area in shapes[1:]:
        screen_x = x + left
        if not (width >= 60 and 4 <= height <= .25 * width and area >= .18 * width * height):
            continue
        if screen_x + width <= 980:
            banks[0].append(y)
        elif screen_x >= 1080:
            banks[1].append(y)
    # 两侧都应看到从平台到脚下连续向下排列的踏步灯，排除招牌和水平墙饰。
    if any(len(bank) < 3 or max(bank) - min(bank) < 70 for bank in banks):
        return None
    if abs(min(banks[0]) - min(banks[1])) > 54:
        return None
    return tuple(map(int, beacons[0]))


def street_detour_side(image):
    """Prefer the side with room when the camera-facing route is obstructed."""
    rgb = _minimap_rgb(image)
    camera = _minimap_fading_camera_angle(rgb)
    if camera is None:
        camera = _minimap_camera_angle(rgb)
    if camera is None:
        return None
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    outline = cv2.inRange(hsv, (0, 0, 145), (179, 94, 255))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(outline, 8)
    walls = (stats[:, 2:4].max(axis=1) >= 32) & (stats[:, cv2.CC_STAT_AREA] >= 54)
    walls[0] = False
    mask = cv2.dilate(walls[labels].astype(np.uint8), np.ones((3, 3), dtype=np.uint8))
    px, py = _MAP_CENTER
    radii = np.arange(7, 37)[:, None]
    forward_offsets = np.array([-3, 0, 3])[None, :]

    def clearance(direction):
        lateral = camera + direction * np.pi / 2
        xs = np.rint(px + radii * np.cos(lateral) + forward_offsets * np.cos(camera)).astype(int)
        ys = np.rint(py + radii * np.sin(lateral) + forward_offsets * np.sin(camera)).astype(int)
        blocked = np.flatnonzero(mask[ys, xs].sum(axis=1) >= 2)
        return int(radii[blocked[0], 0]) if blocked.size else int(radii[-1, 0])

    left, right = clearance(-1), clearance(1)
    if min(left, right) <= 17 and abs(left - right) >= 13:
        return "a" if left > right else "d"
    return None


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


@dataclass(frozen=True)
class StudioJumpFloor:
    player: int
    left: int
    right: int
    height: int

    def agrees_with(self, other):
        return all(abs(a - b) <= 10 for a, b in zip(
            (self.player, self.left, self.right, self.height), (other.player, other.left, other.right, other.height)))


def _studio_jump_player(hsv, left, right, floor, *, x_range=(266, 716), max_torso_coverage=1.0):
    # In the brightly lit studio the cape's glow blends into the set. Read the
    # helmet, dark torso and boots together, close to the platform surface.
    _, saturation, value = np.moveaxis(hsv, 2, 0)
    neutral = (saturation <= 75) & (value >= 123) & (value <= 239)

    def coverage(mask, top, bottom, width):
        columns = np.mean(mask[floor - top:floor - bottom], axis=0)
        return np.convolve(columns, np.full(width, 1 / width), mode="same")

    head = coverage(neutral, 55, 31, 27)
    torso = coverage(value < 140, 27, 12, 23)
    boots = coverage(value < 143, 10, 1, 17)
    scores = .8 * head + .3 * torso + boots
    scores[(head < .27) | (torso < .16) | (torso > max_torso_coverage) | (boots < .20)] = 0
    scores[:max(left, x_range[0])] = 0
    scores[min(right, x_range[1]) + 1:] = 0
    player = int(np.argmax(scores))
    if scores[player] < .54:
        return None
    best = scores[player]
    scores[max(0, player - 21):player + 22] = 0
    return player if best - scores.max() >= .11 else None


def studio_jump_floor(image):
    """Find a grounded helmet on a horizontal blue tile platform (960 by 540)."""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    top = 155
    blue = cv2.inRange(hsv[top:497], (109, 142, 155), (134, 255, 255))
    blue = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((3, 10), dtype=np.uint8))
    rail = cv2.morphologyEx(blue, cv2.MORPH_OPEN, np.ones((2, 37), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(rail)
    grounded = []
    for x, y, width, height, area in regions[1:]:
        if width < 70 or not 3 <= height <= 40 or area < width * 2:
            continue
        left, right, floor = int(x), int(x + width - 1), int(y + top)
        player = _studio_jump_player(hsv, left, right, floor)
        if player is not None:
            grounded.append(StudioJumpFloor(player, left, right, floor))
    if len(grounded) == 1:
        return grounded[0]
    return None


@dataclass(frozen=True)
class StudioWindowLanding:
    floor: StudioJumpFloor
    console: int
    aligned: bool = False

    @property
    def offset(self):
        return self.console - self.floor.player

    def agrees_with(self, other):
        return (self.floor.agrees_with(other.floor) and abs(self.console - other.console) <= 10
                and self.aligned == other.aligned)


STUDIO_WINDOW_CENTER = (475, 245)
STUDIO_WINDOW_LEFT = (195, 419)
STUDIO_WINDOW_BOTTOM = (481, 463)


def studio_window_layout(image):
    """Confirm the studio's three windows and read the two wheels to be exchanged."""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    brackets = cv2.inRange(hsv, (77, 85, 160), (114, 255, 255)) | cv2.inRange(hsv, (0, 0, 222), (179, 42, 255))
    rim = cv2.inRange(hsv, (105, 90, 55), (132, 255, 178))
    layout = []
    for x, y in (STUDIO_WINDOW_CENTER, STUDIO_WINDOW_LEFT, STUDIO_WINDOW_BOTTOM):
        for dx, dy in ((-48, -48), (48, -48), (-48, 48), (48, 48)):
            if np.count_nonzero(brackets[y + dy - 7:y + dy + 8, x + dx - 6:x + dx + 7]) < 25:
                return None
        if (x, y) == STUDIO_WINDOW_LEFT:
            continue
        sides = [np.mean(rim[y - 15:y + 16, x + dx - 6:x + dx + 7] > 0) for dx in (-43, 43)]
        if any(.23 < fill < .51 for fill in sides):
            return None
        side = {(True, True): "full", (True, False): "left", (False, True): "right"}.get(
            tuple(fill >= .51 for fill in sides))
        if side is None:
            return None
        layout.append(side)
    return tuple(layout)


_STUDIO_WINDOW_ARC_ANGLES = np.deg2rad(np.arange(158, 241, 5))
_STUDIO_WINDOW_ARC_RADII = np.arange(216, 242)[:, None]
_STUDIO_WINDOW_ARC_X = np.rint(330 + _STUDIO_WINDOW_ARC_RADII * np.cos(_STUDIO_WINDOW_ARC_ANGLES)).astype(int)
_STUDIO_WINDOW_ARC_Y = np.rint(-31 + _STUDIO_WINDOW_ARC_RADII * np.sin(_STUDIO_WINDOW_ARC_ANGLES)).astype(int)


def _studio_window_bubble(hsv, right, floor):
    # Allow small gaps along the animated rim and reject uniformly bright windows.
    x, y = right + _STUDIO_WINDOW_ARC_X, floor + _STUDIO_WINDOW_ARC_Y
    if np.min(x) < 0 or np.max(x) >= 960 or np.min(y) < 0 or np.max(y) >= 540:
        return False
    pixels = hsv[y, x]
    glow = (pixels[:, :, 1] >= 42) & (pixels[:, :, 2] >= 203)
    supported_radii = np.count_nonzero(glow, axis=1) >= 14
    return 2 <= np.count_nonzero(supported_radii) <= 12


def studio_window_landing(image):
    """Locate the grounded player and the four-arrow device on the same blue platform."""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    # Isolate the bright arrow panel from the orange casing and the player's trail.
    gold = cv2.inRange(hsv[162:416], (22, 90, 223), (44, 255, 255))
    gold = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((5, 6), dtype=np.uint8))
    _, _, panels, _ = cv2.connectedComponentsWithStats(gold)
    consoles = []
    for x, y, width, height, area in panels[1:]:
        center, row = int(x + width // 2), int(y + 162 + height // 2)
        if not (26 <= width <= 43 and 24 <= height <= 37 and 35 <= center <= 914
                and area >= .65 * width * height):
            continue
        casing = hsv[row - 30:row + 13, center + 8:center + 37]
        if np.count_nonzero(cv2.inRange(casing, (4, 150, 190), (21, 255, 255))) >= 280:
            consoles.append((center, row))
    if len(consoles) != 1:
        return None
    console, row = consoles[0]

    top = row + 40
    blue = cv2.inRange(hsv[top:row + 83], (109, 142, 155), (134, 255, 255))
    blue = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((3, 10), dtype=np.uint8))
    rail = cv2.morphologyEx(blue, cv2.MORPH_OPEN, np.ones((2, 37), dtype=np.uint8))
    _, _, platforms, _ = cv2.connectedComponentsWithStats(rail)
    for x, y, width, height, _ in platforms[1:]:
        left, right, floor = int(x), int(x + width - 1), int(y + top)
        if width < 220 or not 7 <= height <= 26 or not left + 35 <= console <= right - 25:
            continue
        plumes = cv2.inRange(hsv[floor - 63:floor - 5], (64, 45, 160), (94, 255, 255))
        plumes = cv2.morphologyEx(plumes, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
        _, _, trails, _ = cv2.connectedComponentsWithStats(plumes)
        players = []
        for trail_x, trail_y, w, h, area in trails[1:]:
            if not (12 <= w <= 40 and 21 <= h <= 53 and .14 <= area / (w * h) <= .74
                    and 36 <= 63 - trail_y <= 59):
                continue
            for player in (int(trail_x + w + 18), int(trail_x - 18)):
                if not max(20, left + 8) <= player <= min(939, right - 8):
                    continue
                helmet = hsv[floor - 55:floor - 34, player - 11:player + 11]
                boots = hsv[floor - 10:floor - 1, player - 8:player + 9, 2]
                if (np.mean((helmet[:, :, 1] <= 78) & (helmet[:, :, 2] >= 107)) >= .40
                        and np.mean(boots < 156) >= .28):
                    players.append(player)
        aligned = _studio_window_bubble(hsv, right, floor)
        if not players and aligned:
            # At the takeoff edge the device can hide the trail. Check the helmet and suit instead.
            start = max(right - 76, console + 16)
            end = right - 8
            if end - start >= 24:
                helmets = cv2.inRange(hsv[floor - 58:floor - 34, start:end], (0, 0, 111), (179, 83, 255))
                helmets = cv2.morphologyEx(helmets, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
                _, _, head_regions, centers = cv2.connectedComponentsWithStats(helmets)
                for (_, y, head_width, head_height, area), (cx, _) in zip(head_regions[1:], centers[1:]):
                    if not (19 <= head_width <= 43 and 17 <= head_height <= 24 and y <= 4 and area >= 325):
                        continue
                    player = start + round(cx)
                    suit = hsv[floor - 23:floor - 8, player - 8:player + 9]
                    boots = hsv[floor - 9:floor - 1, player - 7:player + 8, 2]
                    if (cv2.countNonZero(cv2.inRange(suit, (3, 130, 115), (27, 255, 255))) >= 12
                            and np.mean(boots < 156) >= .42):
                        players.append(player)
        if players and max(players) - min(players) <= 14:
            return StudioWindowLanding(StudioJumpFloor(round(float(np.mean(players))), left, right, floor),
                                       console, bool(aligned))
        break
    return None


@dataclass(frozen=True)
class StudioScreenJump:
    floor: StudioJumpFloor
    coins: tuple[int, ...]
    portal: int | None = None
    blue: bool = False
    portal_obscured: bool = False

    def agrees_with(self, other):
        if self.blue != other.blue or (self.portal is None) != (other.portal is None):
            return False
        target = self.portal if self.portal is not None else self.coins[0]
        other_target = other.portal if other.portal is not None else other.coins[0]
        return (abs(self.floor.player - other.floor.player) <= 9 and abs(self.floor.height - other.floor.height) <= 6
                and abs(target - other_target) <= 8)


@dataclass(frozen=True)
class StudioExitCorridor:
    floor: StudioJumpFloor
    chest: int | None


def _studio_corridor_chest(rgb, hsv, floor):
    top = floor.height - 36
    gold = cv2.inRange(hsv[top:floor.height + 14], (10, 120, 163), (40, 255, 255))
    gold = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((5, 9), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(gold)
    candidates = []
    for x, y, width, height, area in regions[1:]:
        center = int(x + width // 2)
        if not (35 <= width <= 66 and 17 <= height <= 47 and area >= 245
                and floor.left + 14 <= center <= floor.right - 14 and floor.height - 32 <= top + y <= floor.height - 12
                and top + y + height >= floor.height + 2):
            continue
        patch = rgb[top + y:floor.height + 6, max(0, x - 11):x + width + 4].astype(np.int16)
        red, green, blue = np.moveaxis(patch, 2, 0)
        metal = (green >= 112) & (blue >= 99) & (green - red >= -6) & (blue - red >= -22)
        if np.mean(metal) >= .14:
            candidates.append(center)
    return candidates[0] if len(candidates) == 1 else None


def studio_exit_corridor(image):
    """Read the long, low blue walkway behind the marked TV-wall portal."""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    top = 417
    blue = cv2.inRange(hsv[top:511], (109, 142, 155), (134, 255, 255))
    blue = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((3, 10), dtype=np.uint8))
    rail = cv2.morphologyEx(blue, cv2.MORPH_OPEN, np.ones((2, 37), dtype=np.uint8))
    _, _, platforms, _ = cv2.connectedComponentsWithStats(rail)
    matches = []
    for x, y, width, height, area in platforms[1:]:
        left, right, row = int(x), int(x + width - 1), int(y + top)
        if not (width >= 390 and 14 <= height <= 48 and 439 <= row <= 479 and area >= .55 * width * height):
            continue
        green = cv2.inRange(hsv[row - 62:row - 7], (64, 45, 172), (96, 255, 255))
        green = cv2.morphologyEx(green, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
        _, _, trails, _ = cv2.connectedComponentsWithStats(green)
        players = set()
        for trail, trail_y, w, h, pixels in trails[1:]:
            if not (12 <= w <= 40 and 19 <= h <= 47 and 6 <= trail_y <= 26 and .16 <= pixels / (w * h) <= .74):
                continue
            for center in (int(trail + w + 15), int(trail - 15)):
                if not left + 12 <= center <= right - 12:
                    continue
                if (player := _studio_jump_player(hsv, max(left, center - 9), min(right, center + 9), row,
                                                  x_range=(22, 937))) is not None:
                    players.add(player)
        if players and max(players) - min(players) <= 12:
            floor = StudioJumpFloor(round(float(np.mean(list(players)))), left, right, row)
            matches.append(StudioExitCorridor(floor, _studio_corridor_chest(rgb, hsv, floor)))
    return matches[0] if len(matches) == 1 else None


@dataclass(frozen=True)
class StudioInvertedPipe:
    player: int
    marker: tuple[int, int]
    feet: int
    on_elbow: bool
    mouth: int | None = None
    chest: bool = False
    raised_landing: bool = False

    @property
    def offset(self):
        return self.marker[0] - self.player

    def agrees_with(self, other):
        if self.mouth is None or other.mouth is None:
            same_mouth = self.mouth == other.mouth
        else:
            same_mouth = abs(self.mouth - other.mouth) <= 7
        return (same_mouth and self.on_elbow == other.on_elbow and self.chest == other.chest
                and self.raised_landing == other.raised_landing
                and abs(self.player - other.player) <= 7 and abs(self.feet - other.feet) <= 5
                and all(abs(a - b) <= 7 for a, b in zip(self.marker, other.marker)))


def _studio_pipe_mouth(hsv, rotated, left, top):
    # The closed chest extends the rim's gold silhouette, even when the cape occludes it.
    gold = cv2.inRange(hsv[top - 6:top + 76, left:left + 67], (7, 103, 178), (36, 255, 255))
    gold = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    _, _, shapes, _ = cv2.connectedComponentsWithStats(gold)
    rims = [(int(x + left), int(width)) for x, y, width, height, area in shapes[1:]
            if x <= 6 and y <= 15 and 21 <= width <= 64 and 49 <= height <= 74
            and area >= .38 * width * height]
    if len(rims) != 1:
        return None
    x, width = rims[0]
    # The short rightward step clears the lower lip. In inverted gravity the
    # boots then land higher on the screen, beside the chest and the opening.
    for height, min_gap, raised in ((7, 32, True), (42, 5, False)):
        feet = top + height
        player = _studio_jump_player(rotated, 959 - (x + 100), 959 - (x + min_gap),
                                     539 - feet, x_range=(20, 940), max_torso_coverage=.87)
        if player is not None:
            return 959 - player, feet, x + 12, width >= 35, raised
    return None


def studio_inverted_pipe(image):
    """Read the end of the inverted blue pipe and the boots beneath it."""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    left, top = 280, 45
    region = hsv[top:267, left:856]
    caps = cv2.inRange(region, (105, 189, 190), (127, 255, 255))
    caps = cv2.morphologyEx(caps, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    _, _, shapes, _ = cv2.connectedComponentsWithStats(caps)
    matches = []
    for x, y, width, height, area in shapes[1:]:
        x, y, width, height = int(x + left), int(y + top), int(width), int(height)
        if not (33 <= width <= 70 and 66 <= height <= 104 and area >= .55 * width * height
                and left + 90 <= x and top + 30 <= y and x + width + 67 <= 856):
            continue
        elbow = hsv[y + 37:y + 63, x - 42:x - 5]
        stem = hsv[y - 36:y + 8, x - 85:x - 40]
        connector = hsv[y + 3:y + 51, x + width:x + width + 46]
        body_range = (110, 145, 120), (138, 255, 255)
        if (np.mean(cv2.inRange(elbow, *body_range) > 0) < .58
                or np.mean(cv2.inRange(stem, *body_range) > 0) < .51
                or np.mean(cv2.inRange(connector, (8, 75, 176), (29, 255, 255)) > 0) < .19):
            continue
        end = y + height
        # The quest diamond belongs to the lower half of the cap, not the orange fixture.
        gold = cv2.inRange(hsv[end - 34:end - 6, x:x + width], (14, 94, 174), (43, 255, 255))
        gold = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
        _, _, marks, _ = cv2.connectedComponentsWithStats(gold)
        points = [(int(x + mx + w // 2), int(end - 34 + my + h // 2)) for mx, my, w, h, pixels in marks[1:]
                  if 11 <= w <= 21 and 11 <= h <= 21 and .32 <= pixels / (w * h) <= .76
                  and 0 < mx < width - w and 0 < my < gold.shape[0] - h
                  and np.any(gold[my, mx + w // 2 - 2:mx + w // 2 + 3])
                  and np.any(gold[my + h - 1, mx + w // 2 - 2:mx + w // 2 + 3])
                  and np.any(gold[my + h // 2 - 2:my + h // 2 + 3, mx])
                  and np.any(gold[my + h // 2 - 2:my + h // 2 + 3, mx + w - 1])]
        if len(points) != 1:
            continue
        rotated = hsv[::-1, ::-1]
        at_mouth = _studio_pipe_mouth(hsv, rotated, x + width, y)
        if at_mouth is not None:
            player, feet, mouth, chest, raised = at_mouth
            matches.append(StudioInvertedPipe(player, points[0], feet, False, mouth, chest, raised))
            continue
        for floor_left, floor_right, feet, on_elbow in (
                (x - 76, x - 12, end - 22, True), (x - 10, x + width - 6, end - 2, False)):
            player = _studio_jump_player(rotated, 959 - floor_right, 959 - floor_left,
                                         539 - feet, x_range=(20, 940), max_torso_coverage=.87)
            if player is not None:
                matches.append(StudioInvertedPipe(959 - player, points[0], feet, on_elbow))
                # At the bend, the same helmet can also overlap the raised lip's search area.
                break
    return matches[0] if len(matches) == 1 else None


@dataclass(frozen=True)
class StudioDeskLane:
    floor: StudioJumpFloor
    next_left: int | None
    texture: bytes
    dash_wall: int | None = None
    ascent_x: int | None = None
    spirit_x: int | None = None
    inverted: bool = False

    def stayed_at(self, other):
        if (self.inverted != other.inverted or abs(self.floor.player - other.floor.player) > 10
                or abs(self.floor.height - other.floor.height) > 5):
            return False
        if self.dash_wall is not None and other.dash_wall is not None:
            return abs(self.dash_wall - other.dash_wall) <= 9
        return sum(abs(a - b) for a, b in zip(self.texture, other.texture)) < 4 * len(self.texture)


def _studio_desk_dash_wall(hsv, floor_y):
    arrow_top = 170
    arrow = cv2.inRange(hsv[arrow_top:373], (30, 158, 211), (47, 255, 255))
    _, _, shapes, _ = cv2.connectedComponentsWithStats(arrow)
    walls = []
    for x, y, width, height, area in shapes[1:]:
        if not (21 <= width <= 34 and 19 <= height <= 33 and .39 <= area / (width * height) <= .70):
            continue
        center, arrow_y = int(x + width // 2), int(y + arrow_top)
        left, right = max(0, center - 77), min(hsv.shape[1], center + 39)
        blue = cv2.inRange(hsv[arrow_y + height + 7:floor_y - 14, left:right], (92, 54, 52), (115, 255, 250))
        if blue.shape[0] < 64:
            continue
        columns = (np.mean(blue > 0, axis=0) >= .75).astype(np.uint8)
        columns = cv2.morphologyEx(columns[None, :], cv2.MORPH_CLOSE, np.ones((1, 5), dtype=np.uint8)).ravel()
        edges = np.flatnonzero(np.diff(np.r_[0, columns, 0]))
        walls.extend(int(start + left) for start, end in zip(edges[::2], edges[1::2])
                     if 38 <= end - start <= 76 and start + left + 10 <= center <= end + left - 3)
    return walls[0] if len(walls) == 1 else None


def _studio_desk_ascent(hsv, floor, wall):
    top = 62
    gold = cv2.inRange(hsv[top:floor.height - 76, :wall], (15, 137, 206), (39, 255, 255))
    gold = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(gold)
    coins = sorted((int(y + height // 2), int(x + width // 2)) for x, y, width, height, area in regions[1:]
                   if 4 <= width <= 43 and 18 <= height <= 37 and area >= .52 * width * height)
    paths = set()
    for y, x in coins:
        next_coins = [(row, column) for row, column in coins if 67 <= row - y <= 86 and abs(column - x) <= 7]
        if not any(67 <= row - middle_y <= 86 and abs(column - x) <= 7
                   for middle_y, _ in next_coins for row, column in coins):
            continue
        if floor.left + 20 <= x <= floor.right - 20 and 155 <= wall - x <= 330:
            paths.add(x)
    if paths and max(paths) - min(paths) <= 10:
        return round(float(np.median(tuple(paths))))
    return None


def _studio_desk_spirit(hsv, floor, wall):
    # The blue Floating Spirit sits above the desk between the coin trail
    # and the wall. The coins disappear after collecting them; the spirit
    # is the actionable landmark for the next upward dash.
    top, bottom = floor.height - 176, floor.height - 126
    left, right = max(floor.left, wall - 225), wall - 69
    if right - left < 34:
        return None
    cyan = cv2.inRange(hsv[top:bottom, left:right], (81, 70, 210), (112, 255, 255))
    cyan = cv2.morphologyEx(cyan, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(cyan)
    candidates = [int(left + x + width // 2) for x, y, width, height, area in regions[1:]
                  if 24 <= width <= 46 and 22 <= height <= 35 and .70 * width * height <= area
                  and 1 <= y and y + height < bottom - top and 0 < x and x + width < right - left]
    return candidates[0] if len(candidates) == 1 else None


def studio_desk_lane(image):
    """Read the walkable desk at foot height, independently of the curved front edge."""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    # The return path is upside down and goes left. Rotate it so the same
    # geometry describes the grounded player and the next span to travel to.
    return (_studio_desk_lane(hsv, inverted=False)
            or _studio_desk_lane(cv2.rotate(hsv, cv2.ROTATE_180), inverted=True))


def _studio_desk_lane(hsv, *, inverted):
    hue, saturation, value = np.moveaxis(hsv, 2, 0)
    desk = (hue >= 16) & (hue <= 48) & (saturation <= 111) & (value >= 115) & (value <= 227)
    dark = value <= 108
    lip_rows = range(390, 421) if inverted else range(441, 472)
    lip_count, lip = max((np.count_nonzero((desk[y - 7:y - 1].sum(axis=0) >= 5)
                                          & (dark[y + 1:y + 8].sum(axis=0) >= 5)), y)
                         for y in lip_rows)
    if lip_count < (335 if inverted else 220):
        return None
    floor_y = lip - (21 if inverted else 31)

    trail_top = floor_y - 77
    green = cv2.inRange(hsv[trail_top:floor_y + 3], (66, 45, 173), (96, 255, 255))
    green = cv2.morphologyEx(green, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    _, _, trails, _ = cv2.connectedComponentsWithStats(green)
    surface = desk[floor_y + 6:floor_y + 19].sum(axis=0) >= 7
    pad_y = floor_y + 4
    pad = cv2.inRange(hsv[pad_y:pad_y + 17], (47, 55, 165), (93, 255, 255))
    _, pad_labels, pads, _ = cv2.connectedComponentsWithStats(pad)
    for label, (_, top, width, height, area) in enumerate(pads[1:], start=1):
        if top <= 4 and width >= 80 and height >= 9 and area >= .57 * width * height:
            surface |= np.count_nonzero(pad_labels == label, axis=0) >= 7
    # A rounded lip can hide a joined seam. Only close small gaps at the
    # walking depth, where there is surface on both sides of the seam.
    continuous = cv2.morphologyEx(surface.astype(np.uint8)[None, :], cv2.MORPH_CLOSE,
                                  np.ones((1, 13), dtype=np.uint8)).ravel()
    edges = np.flatnonzero(np.diff(np.r_[0, continuous, 0]))
    spans = [(int(left), int(end - 1)) for left, end in zip(edges[::2], edges[1::2]) if end - left >= 44]
    wall = None if inverted else _studio_desk_dash_wall(hsv, floor_y)
    # On the inverted set, dark furniture beside the trail can mimic the
    # helmet and boots. The player's light clothing breaks up the torso band.
    max_torso_coverage = .82 if inverted else 1.0
    readings = []
    for x, top, width, height, area in trails[1:]:
        # The tail sometimes breaks into a lower arc as its glow animates.
        # Accept that arc only in the wall scene and still require boots on the desk.
        min_height, max_top = (15, 67) if wall is not None else (19, 65)
        if not (12 <= width <= 44 and min_height <= height <= 60 and 9 <= top <= max_top
                and 125 <= area <= .82 * width * height):
            continue
        min_separation = 6 if wall is not None and height < 19 else 10
        for trail_edge, direction in ((int(x + width - 1), 1), (int(x), -1)):
            center = trail_edge + direction * 16
            for index, (left, right) in enumerate(spans):
                if not left <= center <= right:
                    continue
                player = _studio_jump_player(hsv, max(left, center - 11), min(right, center + 11),
                                             floor_y, x_range=(20, 940), max_torso_coverage=max_torso_coverage)
                if (player is not None and min_separation <= direction * (player - trail_edge) <= 31
                        and np.count_nonzero(surface[player - 15:player + 16]) >= 18):
                    readings.append((player, index))
    if not readings or len({index for _, index in readings}) > 1:
        return None
    players = [player for player, _ in readings]
    if max(players) - min(players) > 12:
        return None
    _, index = readings[0]
    left, right = spans[index]
    next_left = next((a for a, b in spans[index + 1:] if b - a >= 90), None)
    # Track scroll with the underside of the desk. The monitors above it
    # animate even when the camera and player are completely stationary.
    texture = cv2.resize(value[lip + 16:lip + 52, 60:720], (24, 4), interpolation=cv2.INTER_AREA).tobytes()
    player = round(float(np.median(players)))
    floor = StudioJumpFloor(player, left, right, floor_y)
    ascent = _studio_desk_ascent(hsv, floor, wall) if wall is not None else None
    spirit = _studio_desk_spirit(hsv, floor, wall) if wall is not None else None
    return StudioDeskLane(floor, next_left, texture, wall, ascent, spirit, inverted)


def _studio_screen_coin_rows(hsv):
    gold = cv2.inRange(hsv[120:420], (15, 152, 215), (39, 255, 255))
    gold = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(gold)
    coins = sorted((int(x + width // 2), int(y + 120 + height // 2))
                   for x, y, width, height, area in regions[1:]
                   if 4 <= width <= 42 and 17 <= height <= 34 and area >= .55 * width * height)
    for x, y in coins:
        if any(58 <= x - previous_x <= 76 and abs(previous_y - y) <= 4 for previous_x, previous_y in coins):
            continue
        row = [x]
        for next_x, next_y in coins:
            if 58 <= next_x - row[-1] <= 76 and abs(next_y - y) <= 4:
                row.append(next_x)
        if len(row) >= 3:
            yield y, tuple(row)


def _studio_blue_portals(hsv, portals, *, obscured=False):
    for center, bottom in portals:
        # Restrict the rail search to the base of this door.
        top = bottom - 4
        blue = cv2.inRange(hsv[top:bottom + 31], (109, 142, 155), (134, 255, 255))
        blue = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((3, 10), dtype=np.uint8))
        rail = cv2.morphologyEx(blue, cv2.MORPH_OPEN, np.ones((2, 37), dtype=np.uint8))
        _, _, platforms, _ = cv2.connectedComponentsWithStats(rail)
        for x, y, width, height, area in platforms[1:]:
            left, right, floor = int(x), int(x + width - 1), int(y + top)
            if (width < 90 or not 4 <= height <= 26 or area < 2 * width
                    or not (8 <= floor - bottom <= 25 and left + 12 <= center <= right - 12)):
                continue
            limit = 38 if obscured else 260
            player = _studio_jump_player(hsv, max(left, center - limit), min(right, center + limit), floor)
            if player is not None:
                yield StudioScreenJump(StudioJumpFloor(player, left, right, floor), (), center,
                                       blue=True, portal_obscured=obscured)


def _studio_obscured_portals(rgb, hsv):
    # The interaction bar hides the top and one side of the door. Its round
    # sign and the surviving lower vertical trim still align with the rail.
    rim = cv2.inRange(hsv[156:310], (25, 176, 202), (44, 255, 255))
    rim = cv2.morphologyEx(rim, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    _, _, signs, _ = cv2.connectedComponentsWithStats(rim)
    for x, y, width, height, area in signs[1:]:
        center, sign_top = int(x + width // 2), int(y + 156)
        if not (43 <= width <= 61 and 20 <= height <= 58 and 170 <= area <= 750
                and 37 <= center <= 923):
            continue
        green = cv2.inRange(hsv[sign_top:sign_top + 48, center - 22:center + 23], (35, 100, 90), (86, 255, 255))
        if np.mean(green > 0) < .30:
            continue
        trim = rgb[sign_top + 80:sign_top + 108, center - 29:center + 30]
        red, green, blue = np.moveaxis(trim, 2, 0)
        pink = (red >= 205) & (red - green >= 65) & (blue - green >= 58)
        if max(np.count_nonzero(pink[:, :12], axis=0).max(), np.count_nonzero(pink[:, -12:], axis=0).max()) >= 18:
            yield center, sign_top + 108


def studio_screen_jump(image):
    """Find the grounded character and the TV-wall route's coins or marked portal."""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    rows = tuple(_studio_screen_coin_rows(hsv))
    portals = []
    for x, y, width, height in _side_scroll_doors(rgb.astype(np.int16), rows=(165, 385)):
        center = int(x + width // 2)
        if not 32 <= center <= 928:
            continue
        sign = hsv[y - 59:y - 7, center - 27:center + 28]
        bright_rim = cv2.inRange(sign, (25, 176, 202), (44, 255, 255))
        green_core = cv2.inRange(sign, (35, 100, 90), (86, 255, 255))
        if np.mean(bright_rim > 0) >= .045 and np.mean(green_core > 0) >= .23:
            portals.append((center, int(y + height)))
    blue_landings = list(_studio_blue_portals(hsv, portals))
    if not blue_landings:
        blue_landings = list(_studio_blue_portals(hsv, _studio_obscured_portals(rgb.astype(np.int16), hsv), obscured=True))
    if blue_landings:
        return blue_landings[0] if len(blue_landings) == 1 else None
    if not rows and not portals:
        return None

    orange = cv2.inRange(hsv[160:484], (5, 104, 185), (15, 255, 255))
    orange = cv2.morphologyEx(orange, cv2.MORPH_CLOSE, np.ones((3, 20), dtype=np.uint8))
    rails = cv2.morphologyEx(orange, cv2.MORPH_OPEN, np.ones((2, 54), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(rails)

    green = cv2.inRange(hsv[115:462, 40:807], (63, 30, 185), (95, 255, 255))
    green = cv2.morphologyEx(green, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    _, _, plumes, _ = cv2.connectedComponentsWithStats(green)
    players = [(int(x + 40 + width + 14), int(y + 115))
               for x, y, width, height, area in plumes[1:]
               if 13 <= width <= 39 and 22 <= height <= 55 and .17 <= area / (width * height) <= .70]
    matches = []
    for x, y, width, height, _ in regions[1:]:
        top, edge = int(y + 160), int(x + width - 1)
        if width < 90 or not 3 <= height <= 26:
            continue
        for player, trail in players:
            if not (x + 8 <= player <= edge + 8 and 39 <= top - trail <= 59 and 60 <= player <= 800):
                continue
            helmet = hsv[top - 55:top - 34, player - 11:player + 10]
            boots = hsv[top - 8:top + 2, player - 7:player + 8, 2]
            if np.mean((helmet[:, :, 1] <= 75) & (helmet[:, :, 2] >= 108)) < .36 or np.mean(boots < 158) < .31:
                continue
            floor = StudioJumpFloor(player, int(x), edge, top)
            nearby = [center for center, bottom in portals if -35 <= center - player <= 240 and -14 <= top - bottom <= 28]
            if nearby:
                matches.extend(StudioScreenJump(floor, (), center) for center in nearby)
                continue
            for coin_y, row in rows:
                ahead = tuple(coin for coin in row if coin >= player + 18)
                if len(ahead) >= 3 and 30 <= top - coin_y <= 108 and ahead[0] - player <= 265:
                    matches.append(StudioScreenJump(floor, ahead))
    return matches[0] if len(matches) == 1 else None


@dataclass(frozen=True)
class StudioGravityRing:
    x: int
    y: int
    radius: int


def studio_gravity_rings(image):
    """Find the blue discs, each with a golden centre and a coral rim."""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    return _studio_ring_centers(hsv)


def _studio_ring_centers(hsv):
    bgr = cv2.inRange(hsv, (89, 129, 170), (111, 255, 255))
    disk = cv2.morphologyEx(bgr, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    disk = cv2.morphologyEx(disk, cv2.MORPH_OPEN, np.ones((5, 5), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(disk)
    rings = []
    for x, y, width, height, area in regions[1:]:
        if not (86 <= width <= 159 and 46 <= height <= 154 and area >= width * height * .28):
            continue
        radius = round(width / 2)
        center_x = int(x + radius)
        center_y = int(y + height - radius if y <= 1 else y + height / 2)
        core = hsv[max(0, center_y - 25):center_y + 25, center_x - 23:center_x + 23]
        rim = hsv[max(0, y - 8):y + height + 9, max(0, x - 10):x + width + 9]
        if (core.size and np.mean(cv2.inRange(core, (13, 132, 182), (36, 255, 255)) > 0) >= .32
                and np.mean(cv2.inRange(rim, (0, 85, 164), (12, 255, 255)) > 0) >= .023):
            rings.append(StudioGravityRing(center_x, center_y, radius))
    return tuple(rings)


@dataclass(frozen=True)
class StudioTreasureOrbit:
    ring: StudioGravityRing
    trail: tuple[int, int]
    chest: tuple[int, int] | None
    downstream: tuple[int, int] | None = None
    window_wheel: bool = False

    @property
    def angle(self):
        return degrees(atan2(self.trail[1] - self.ring.y, self.trail[0] - self.ring.x))

    def agrees_with(self, other):
        return (self.window_wheel == other.window_wheel
                and abs(self.ring.x - other.ring.x) <= 12 and abs(self.ring.y - other.ring.y) <= 12
                and abs((self.angle - other.angle + 180) % 360 - 180) <= 12
                and (self.chest is None) == (other.chest is None)
                and (self.downstream is None) == (other.downstream is None))


def _studio_ring_trail(hsv, ring):
    left, top = max(0, ring.x - 155), max(92, ring.y - 155)
    right, bottom = min(960, ring.x + 156), min(411, ring.y + 156)
    if right - left < 50 or bottom - top < 50:
        return None
    green = cv2.inRange(hsv[top:bottom, left:right], (64, 44, 172), (100, 255, 255))
    green = cv2.morphologyEx(green, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    _, _, regions, centers = cv2.connectedComponentsWithStats(green)
    matches = []
    for (_, _, width, height, area), (cx, cy) in zip(regions[1:], centers[1:]):
        x, y = left + round(cx), top + round(cy)
        dx, dy = x - ring.x, y - ring.y
        distance = hypot(dx, dy)
        if not (13 <= width <= 49 and 11 <= height <= 49 and area >= 98 and 360 <= x <= 610
                and 152 <= y <= 385 and ring.radius + 23 <= distance <= ring.radius + 74):
            continue
        # A character trail is tangent to the wheel. A neutral helmet must sit alongside it.
        for side in (-1, 1):
            head_x = x + round((9 * dx - side * 29 * dy) / distance)
            head_y = y + round((9 * dy + side * 29 * dx) / distance)
            helmet = hsv[head_y - 10:head_y + 11, head_x - 10:head_x + 11]
            if np.mean((helmet[:, :, 1] <= 84) & (helmet[:, :, 2] >= 109)) >= .40:
                matches.append((x, y))
                break
    return matches[0] if len(matches) == 1 else None


def _studio_ring_chest(rgb, hsv, ring):
    left, top = ring.x - 46, ring.y - ring.radius - 51
    right, bottom = ring.x + 47, ring.y - ring.radius - 5
    gold = cv2.inRange(hsv[top:bottom, left:right], (13, 118, 182), (36, 255, 255))
    gold = cv2.morphologyEx(gold, cv2.MORPH_CLOSE, np.ones((5, 9), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(gold)
    candidates = []
    for x, y, width, height, area in regions[1:]:
        center_x = left + x + width // 2
        if not (33 <= width <= 59 and 16 <= height <= 33 and area >= 300 and abs(center_x - ring.x) <= 24):
            continue
        surround = rgb[top + y - 3:top + y + height + 4, left + x - 3:left + x + width + 4].astype(np.int16)
        r, g, b = np.moveaxis(surround, 2, 0)
        metal = (g >= 112) & (b >= 99) & (g - r >= -6) & (b - r >= -22)
        if metal.size and np.mean(metal) >= .12:
            candidates.append((int(center_x), int(top + y + height // 2)))
    return candidates


_STUDIO_NEXT_RING_ANGLES = np.deg2rad(np.arange(-147, -81, 5))
_STUDIO_NEXT_RING_RADII = np.arange(194, 219)[:, None]
_STUDIO_NEXT_RING_X = np.rint(_STUDIO_NEXT_RING_RADII * np.cos(_STUDIO_NEXT_RING_ANGLES)).astype(int)
_STUDIO_NEXT_RING_Y = np.rint(_STUDIO_NEXT_RING_RADII * np.sin(_STUDIO_NEXT_RING_ANGLES)).astype(int)


def _studio_downstream_arc(hsv, ring):
    """Recognize a visible piece of the second gravity field on the dark TV wall."""
    center = ring.x + 450, ring.y + 411
    x = center[0] + _STUDIO_NEXT_RING_X
    y = center[1] + _STUDIO_NEXT_RING_Y
    visible = (x >= 650) & (x < 895) & (y >= 240) & (y < 540)
    pixels = hsv[np.clip(y, 0, 539), np.clip(x, 0, 959)]
    bright = visible & (pixels[:, :, 1] >= 52) & (pixels[:, :, 2] >= 216)
    # Several rays must cross the same narrow annulus even while the hue animates.
    votes = (bright.sum(axis=0) >= 4).sum()
    # The jump and dash buttons can hide several rays at the takeoff position.
    return center if votes >= 4 and np.max(bright.sum(axis=1)) >= 3 else None


def _studio_window_wheel(hsv):
    """Read the large cyan brackets and left-side spikes on the swapped wheel."""
    cyan = cv2.inRange(hsv, (86, 100, 233), (97, 255, 255))
    closed = cv2.morphologyEx(cyan, cv2.MORPH_CLOSE, np.ones((3, 3), dtype=np.uint8))
    _, _, parts, _ = cv2.connectedComponentsWithStats(closed)
    candidates = []
    for left, top, width, height, area in parts[1:]:
        if not (104 <= width <= 122 and 100 <= height <= 122 and 340 <= area <= 2350):
            continue
        x, y = int(left + width // 2), int(top + height // 2)
        if not (130 <= x <= 829 and 118 <= y <= 491):
            continue
        corners = 0
        for dy in (-105, 105):
            for dx in (-105, 105):
                row, column = y + dy, x + dx
                if 10 <= row < 530 and 10 <= column < 950:
                    corners += np.count_nonzero(cyan[row - 10:row + 11, column - 10:column + 11]) >= 65
        if corners < 3:
            continue
        spikes = cv2.inRange(hsv[y - 17:y + 18, x - 99:x - 77], (100, 60, 40), (133, 255, 174))
        clear_side = cv2.inRange(hsv[y - 17:y + 18, x + 77:x + 99], (100, 60, 40), (133, 255, 174))
        if np.mean(spikes > 0) < .73 or np.mean(clear_side > 0) > .48:
            continue
        ring = StudioGravityRing(x, y, 65)
        trail = _studio_ring_trail(hsv, ring) or _studio_trail_at_window_corner(hsv, ring)
        if trail:
            candidates.append(StudioTreasureOrbit(ring, trail, None, window_wheel=True))
    return candidates[0] if len(candidates) == 1 else None


def _studio_trail_at_window_corner(hsv, ring):
    # At touchdown the bracket overlaps the trailing glow. Confirm the helmet beside it.
    light_trail = cv2.inRange(hsv, (68, 34, 140), (89, 255, 255))
    matches = []
    angles = (*range(-144, -109, 3), *range(-76, 78, 3))
    for angle in np.deg2rad(angles):
        dx, dy = cos(angle), sin(angle)
        x, y = ring.x + round(112 * dx), ring.y + round(112 * dy)
        if not (360 <= x <= 610 and 152 <= y <= 385):
            continue
        cape = np.count_nonzero(light_trail[y - 10:y + 11, x - 10:x + 11])
        if cape < 19:
            continue
        for side in (-1, 1):
            for outward in (0, 7):
                hx = x + round(outward * dx - side * 28 * dy)
                hy = y + round(outward * dy + side * 28 * dx)
                helmet = hsv[hy - 10:hy + 11, hx - 10:hx + 11]
                neutral = np.mean((helmet[:, :, 1] <= 85) & (helmet[:, :, 2] >= 112))
                if neutral >= .31:
                    matches.append((cape * neutral, (x, y)))
    return max(matches)[1] if matches else None


def studio_treasure_orbit(image):
    """Find the avatar's wheel even after the treasure disappears."""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)))
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    matches = []
    for ring in _studio_ring_centers(hsv):
        if not (275 <= ring.x <= 665 and 130 <= ring.y <= 405 and 53 <= ring.radius <= 74):
            continue
        chests = _studio_ring_chest(rgb, hsv, ring)
        if len(chests) > 1 or not (trail := _studio_ring_trail(hsv, ring)):
            continue
        downstream = _studio_downstream_arc(hsv, ring)
        if chests or downstream is not None:
            matches.append(StudioTreasureOrbit(ring, trail, chests[0] if chests else None, downstream))
    if matches:
        return matches[0] if len(matches) == 1 else None
    orbit = _studio_window_wheel(hsv)
    if orbit is None or not 20 <= orbit.angle <= 100:
        return orbit
    pointers = _passage_points(image, recover_caps=True)
    if len(pointers) == 1:
        x, y = (round(value / 2) for value in pointers[0])
        if 145 <= x - orbit.trail[0] <= 370 and 105 <= y - orbit.trail[1] <= 270:
            return StudioTreasureOrbit(orbit.ring, orbit.trail, None, (x, y), window_wheel=True)
    return orbit


STUDIO_MELODY_KEYS = ((410, 209, 150), (480, 201, 170), (549, 205, 13),
                     (400, 278, 124), (558, 279, 23), (411, 350, 102),
                     (481, 360, 85), (552, 350, 38))


def _hue_distance(first, second):
    difference = np.abs(first.astype(np.float32) - second)
    return np.minimum(difference, 180 - difference)


def _studio_melody_sequence(strip):
    mask = cv2.inRange(strip, (0, 98, 108), (179, 255, 255))
    _, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    notes = []
    for label, (x, y, width, height, area) in enumerate(stats[1:], 1):
        if not (6 <= width <= 11 and 6 <= height <= 12 and 25 <= area <= 76 and 1 <= y <= 7):
            continue
        hue = np.median(strip[labels == label, 0])
        distances = _hue_distance(np.array([key[2] for key in STUDIO_MELODY_KEYS]), hue)
        index = int(np.argmin(distances))
        if distances[index] <= 7 and np.count_nonzero(distances <= distances[index] + 2) == 1:
            notes.append((x + width / 2, index))
    notes.sort()
    if len(notes) == 8 and all(10 <= right[0] - left[0] <= 16 for left, right in zip(notes, notes[1:])):
        return tuple(index for _, index in notes)
    return ()


def studio_melody_reading(image):
    """Return eight note indices, an empty tuple for the board alone, or None."""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    hits = 0
    for x, y, expected in STUDIO_MELODY_KEYS:
        patch = hsv[y - 5:y + 6, x - 5:x + 6]
        hue, saturation, value = np.moveaxis(patch, 2, 0)
        hits += np.mean((_hue_distance(hue, expected) <= 10) & (saturation >= 69) & (value >= 58)) >= .60
    red = hsv[156:165, 635:644]
    if hits < 7 or np.mean((_hue_distance(red[:, :, 0], 178) <= 14) & (red[:, :, 1] >= 90)) < .56:
        return None
    sequences = {_studio_melody_sequence(hsv[51:67, left:right]) for left, right in ((397, 503), (510, 615))}
    sequences.discard(())
    return sequences.pop() if len(sequences) == 1 else ()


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


def side_scroll_chest(image, *, rows=(260, 357), columns=(0, 960)):
    """在关卡地面定位带金色竖条与青灰色金属边框的战利品箱。"""
    rgb = np.asarray(image.convert("RGB").resize((960, 540)), dtype=np.int16)[rows[0]:rows[1], columns[0]:columns[1]]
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
            matches.append((columns[0] + x + width / 2) / 960)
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


@dataclass(frozen=True)
class AcademySpringBank:
    left: int
    right: int
    top: int

    @property
    def center(self):
        return (self.left + self.right) // 2


def _academy_spring_banks(hsv):
    left, top = 156, 50
    patch = hsv[top:505, left:790]
    green = cv2.inRange(patch, (32, 120, 177), (74, 255, 255))
    blue = cv2.inRange(patch, (90, 85, 66), (132, 255, 255))
    coils = cv2.inRange(patch, (18, 117, 160), (40, 255, 255))
    _, _, regions, _ = cv2.connectedComponentsWithStats(green)
    springs = []
    for x, y, width, height, count in regions[1:]:
        if not (19 <= width <= 116 and 4 <= height <= 24 and width >= 1.45 * height
                and count >= .58 * width * height and y + height + 15 <= patch.shape[0]):
            continue
        rim = blue[y + height:y + height + 5, x:x + width]
        coil = coils[y + height + 4:y + height + 15, x + width // 5:x + 4 * width // 5]
        if np.count_nonzero(rim) >= .24 * rim.size and np.count_nonzero(coil) >= .26 * coil.size:
            # The green caps can touch in a rendered frame. Count the fused span as part of the same bank.
            springs.append((int(x + left), int(x + width + left), int(y + top), max(1, (width + 4) // 33)))

    rows = []
    for x0, x1, y, count in sorted(springs, key=lambda spring: spring[0]):
        for row in rows:
            if abs(y - row[0][2]) <= 4 and 0 <= x0 - row[-1][1] <= 13:
                row.append((x0, x1, y, count))
                break
        else:
            rows.append([(x0, x1, y, count)])
    return tuple(sorted((AcademySpringBank(row[0][0], row[-1][1], row[0][2])
                         for row in rows if sum(spring[3] for spring in row) >= 2), key=lambda row: row.top))


def _academy_player(hsv):
    hue, saturation, value = np.moveaxis(hsv, 2, 0)

    def density(mask, size):
        return cv2.boxFilter(mask.astype(np.float32), -1, size)

    # 头盔、亮边、深色衣服和身旁的气流一起确认角色。
    helmet = density(((hue >= 143) | (hue <= 7)) & (saturation >= 8) & (saturation <= 130)
                     & (value >= 58) & (value <= 174), (17, 11))[70:452, 176:733]
    rim = density((saturation <= 78) & (value >= 144) & (value <= 235), (19, 20))[75:457, 176:733]
    torso = density(value <= 111, (19, 16))[93:475, 176:733]
    trail = density((hue >= 60) & (hue <= 108) & (saturation >= 20) & (value >= 215), (32, 42))
    rings = np.maximum(trail[79:461, 148:705], trail[79:461, 204:761])
    scores = helmet + .35 * rim + .18 * torso + 1.85 * np.minimum(.105, rings)
    scores[(helmet < .30) | (rim < .11) | (torso < .15) | (rings < .020)] = 0
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score < .57:
        return None
    scores[max(0, y - 25):y + 26, max(0, x - 25):x + 26] = 0
    if score - float(scores.max()) < .10:
        return None
    return x + 176, y + 70


@dataclass(frozen=True)
class AcademySpringFrame:
    player: tuple[int, int] | None
    banks: tuple[AcademySpringBank, ...]
    bridge: AcademySpringBank | None = None
    deck: StudioJumpFloor | None = None

    def supported_pair(self):
        """Find the player's bank and the next bank across the shaft."""
        if self.player is None:
            return None
        x, head = self.player
        if self.bridge is not None:
            for bank in self.banks:
                lift = bank.top - head - 43
                if (118 <= bank.top - self.bridge.top <= 165 and abs(bank.left - self.bridge.left) <= 28
                        and bank.left - 15 <= x <= bank.right + 15 and -22 <= lift <= 198):
                    return bank, self.bridge, lift
        for index, bank in enumerate(self.banks[1:], 1):
            lift = bank.top - head - 43
            if not (bank.left - 15 <= x <= bank.right + 15 and -22 <= lift <= 228):
                continue
            for target in reversed(self.banks[:index]):
                if 140 <= bank.top - target.top <= 198 and 125 <= abs(target.center - bank.center) <= 212:
                    return bank, target, lift
        # A spring cap briefly disappears when extended. The two intact rows
        # above it still provide the vertical spacing and both ends of the shaft.
        for upper, target in zip(self.banks, self.banks[1:]):
            spacing = target.top - upper.top
            if not (150 <= spacing <= 188 and 147 <= abs(target.center - upper.center) <= 195
                    and upper.left - 13 <= x <= upper.right + 13):
                continue
            base_y = target.top + spacing
            lift = base_y - head - 43
            if -25 <= lift <= 214:
                return AcademySpringBank(upper.left, upper.right, base_y), target, lift
        return None

    def at_entrance(self):
        if self.player is None or len(self.banks) < 2:
            return False
        upper, lower = self.banks[-2:]
        x, head = self.player
        return (lower.left - 68 <= x <= lower.left - 19 and 102 <= head - lower.top <= 155
                and 137 <= lower.center - upper.center <= 199 and 150 <= lower.top - upper.top <= 195)


def _academy_bridge(hsv):
    top = 35
    stripe = cv2.inRange(hsv[top:507], (20, 148, 187), (66, 255, 255))
    rail = cv2.morphologyEx(stripe, cv2.MORPH_CLOSE, np.ones((3, 11), dtype=np.uint8))
    rail = cv2.morphologyEx(rail, cv2.MORPH_OPEN, np.ones((3, 143), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(rail)
    matches = []
    for x, y, width, height, area in regions[1:]:
        y += top
        if not (180 <= width <= 340 and 5 <= height <= 23 and area >= 5 * width):
            continue
        underside = hsv[y + height:y + height + 22, x:x + width]
        shade = cv2.inRange(underside, (15, 133, 43), (44, 255, 181))
        if np.count_nonzero(shade) >= .30 * shade.size:
            matches.append(AcademySpringBank(int(x), int(x + width), int(y)))
    return matches[0] if len(matches) == 1 else None


def _academy_deck(hsv, bridge):
    if bridge is None or not 225 <= bridge.top <= 435:
        return None
    # The pale tiles to the right of the bridge are at the same height.
    floor_y = bridge.top - 4
    tiles = cv2.inRange(hsv[bridge.top + 7:bridge.top + 29, bridge.right:], (35, 0, 173), (111, 94, 255))
    columns = np.mean(tiles > 0, axis=0) >= .54 if tiles.size else ()
    gaps = np.flatnonzero(np.convolve(~np.asarray(columns, dtype=bool), np.ones(10), "valid") >= 8) if len(columns) >= 10 else ()
    right = bridge.right + (int(gaps[0]) if len(gaps) else len(columns))
    player = _studio_jump_player(hsv, bridge.left + 11, right - 8, floor_y, x_range=(180, 790), max_torso_coverage=.91)
    return StudioJumpFloor(player, bridge.left, right, floor_y) if player is not None else None


def academy_spring_frame(image):
    """Read springs and the player's helmet in one 960×540 conversion."""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    bridge = _academy_bridge(hsv)
    deck = _academy_deck(hsv, bridge)
    return AcademySpringFrame(None if deck else _academy_player(hsv), _academy_spring_banks(hsv), bridge, deck)


@dataclass(frozen=True)
class AcademyBalanceBoard:
    left: int
    right: int
    height: int
    slope: float

    def surface(self, x):
        return self.height + round((x - self.right) * self.slope)


@dataclass(frozen=True)
class AcademyBalanceFrame:
    weight: tuple[int, int, int, int]
    ground: StudioJumpFloor | None
    board: AcademyBalanceBoard
    rider: StudioJumpFloor | None = None
    on_weight: bool = False
    right_lane: bool = False


def _academy_balance_board(hsv, weight_right):
    """Read the long bottom edge of the steel board beside the purple weight."""
    left, top = max(0, weight_right - 2), 230
    right = min(817, weight_right + 375)
    blue = cv2.inRange(hsv[top:516, left:right], (91, 58, 69), (113, 188, 240))
    blue = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((3, 5), dtype=np.uint8))
    blue = cv2.morphologyEx(blue, cv2.MORPH_OPEN, np.ones((8, 1), dtype=np.uint8))
    edge = np.zeros_like(blue)
    edge[:-1] = blue[:-1] & ~blue[1:]
    found = cv2.HoughLinesP(edge, 1, np.pi / 180, 30, minLineLength=83, maxLineGap=29)
    if found is None:
        return None
    columns = np.arange(blue.shape[1])
    best = None
    for x1, y1, x2, y2 in found[:, 0]:
        span = int(x2 - x1)
        if span < 83 or abs(y2 - y1) > .51 * span:
            continue
        slope = float((y2 - y1) / span)
        rows = np.rint(y1 + (columns - x1) * slope).astype(int)
        valid = (rows >= 22) & (rows < blue.shape[0] - 2)
        inside = np.clip(rows - 10, 0, blue.shape[0] - 1)
        supported = columns[valid & (blue[inside, columns] != 0)]
        supported = supported[(supported >= x1 - 145) & (supported <= x2 + 20)]
        if len(supported) < 103 or supported[-1] - supported[0] < 150:
            continue
        # The rim may be interrupted by tile seams or foreground props.
        end = int(supported[-1])
        score = len(supported) + span / 2
        if best is None or score > best[0]:
            best = score, AcademyBalanceBoard(int(supported[0]) + left, end + left,
                                              int(rows[end]) + top - 29, slope)
    return best[1] if best is not None else None


def _academy_balance_rider(hsv, weight, purple, board):
    """Pair the character's mint trail and helmet with their supporting surface."""
    left, top, right, bottom = weight
    trail = cv2.inRange(hsv[245:511, :821], (60, 18, 188), (103, 195, 255))
    # The mint trail separates into thin strokes when facing right.
    trail = cv2.morphologyEx(trail, cv2.MORPH_CLOSE, np.ones((2, 5), dtype=np.uint8))
    _, _, regions, centers = cv2.connectedComponentsWithStats(trail, 8)
    riders = []
    for (_, _, width, height, area), (cx, cy) in zip(regions[1:], centers[1:]):
        if not (11 <= width <= 38 and 15 <= height <= 44 and area >= 52):
            continue
        y = round(cy) + 245
        for x in (round(cx) + 19, round(cx) - 19):
            floors = []
            if left + 9 <= x <= right - 12:
                rows = np.flatnonzero(np.count_nonzero(purple[top - 240:bottom - 240, x - 4:x + 5], axis=1) >= 5)
                if len(rows):
                    floors.append((top + int(rows[0]) + 2, left, right, True))
            if board.left - 11 <= x <= board.right + 5:
                floors.append((board.surface(x), board.left, board.right, False))
            for floor, edge_left, edge_right, on_weight in floors:
                if not 12 <= floor - y <= 32:
                    continue
                helmet = hsv[floor - 45:floor - 24, x - 7:x + 8]
                torso = hsv[floor - 23:floor - 5, x - 7:x + 8, 2]
                shine = np.mean((helmet[..., 1] <= 85) & (helmet[..., 2] >= 120))
                shadow = np.mean(torso < 140)
                if shine >= .22 and shadow >= .35:
                    riders.append((shadow + .4 * shine, StudioJumpFloor(x, edge_left, edge_right, floor), on_weight))
    if not riders:
        return None, False
    riders.sort(key=lambda item: item[0], reverse=True)
    if len(riders) > 1 and riders[0][0] - riders[1][0] < .12:
        return None, False
    return riders[0][1:]


def _academy_balance_right_lane(hsv, board):
    left, right = max(0, board.right - 65), min(820, board.right + 32)
    top, bottom = board.height + 23, min(501, board.height + 87)
    if bottom - top < 30:
        return False
    sign = cv2.inRange(hsv[top:bottom, left:right], (25, 139, 130), (88, 255, 255))
    _, _, regions, _ = cv2.connectedComponentsWithStats(sign, 8)
    return any(31 <= w <= 49 and 31 <= h <= 49 and area >= .40 * w * h
               for _, _, w, h, area in regions[1:])


def academy_balance_frame(image):
    """Read the counterweight, steel board and the player's current support."""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    purple = cv2.inRange(hsv[240:512, :819], (123, 53, 140), (157, 230, 255))
    purple = cv2.morphologyEx(purple, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(purple, 8)
    weights = [(int(x), int(y) + 240, int(x + w), int(y + h) + 240)
               for x, y, w, h, area in regions[1:]
               if 70 <= w <= 145 and 75 <= h <= 147 and area >= .50 * w * h]
    if len(weights) != 1:
        return None
    weight = weights[0]
    board = _academy_balance_board(hsv, weight[2])
    if board is None:
        return None
    rider, on_weight = _academy_balance_rider(hsv, weight, purple, board)
    ground = None
    tiles = cv2.inRange(hsv[510:525, 190:816], (37, 0, 182), (109, 90, 255))
    right_lane = _academy_balance_right_lane(hsv, board)
    if rider is None and np.count_nonzero(tiles) >= .52 * tiles.size:
        x = _studio_jump_player(hsv, 44, weight[0] - 9, 507, x_range=(44, 809), max_torso_coverage=.88)
        if x is not None:
            ground = StudioJumpFloor(x, 0, 833, 507)
        elif right_lane and board.right + 6 < 788:
            x = _studio_jump_player(hsv, board.right + 6, 797, 507,
                                    x_range=(44, 809), max_torso_coverage=.91)
            if x is not None:
                ground = StudioJumpFloor(x, board.right, 833, 507)
    return AcademyBalanceFrame(weight, ground, board, rider, on_weight, right_lane)


@dataclass(frozen=True)
class AcademyShaftFrame:
    pipe: tuple[int, int] | None
    roof: tuple[int, int, int]
    launcher: tuple[int, int] | None
    orbit_angle: int | None
    landing: StudioJumpFloor | None = None
    entry: tuple[int, int] | None = None
    ground: StudioJumpFloor | None = None
    roof_lip: tuple[int, int] | None = None
    roof_switch: tuple[int, int] | None = None
    roof_exit: tuple[int, int] | None = None
    roof_switch_locked: bool = False

    def follows_lift(self, previous):
        if (self.launcher is None or self.orbit_angle is None or self.ground is not None
                or previous is None or previous.launcher is None or previous.orbit_angle is None
                or previous.ground is not None):
            return False
        travel = self.launcher[1] - previous.launcher[1]
        angle_change = (self.orbit_angle - previous.orbit_angle + 180) % 360 - 180
        return (abs(self.pipe[0] - previous.pipe[0]) <= 5 and abs(self.roof[2] - previous.roof[2]) <= 5
                and 3 <= abs(travel) <= 24 and abs(angle_change) <= 21)


_ACADEMY_ORBIT_ANGLES = np.deg2rad(np.arange(-180, 180, 3))
_ACADEMY_ORBIT_RADII = np.arange(39, 83)[:, None]
_ACADEMY_ORBIT_X = np.rint(_ACADEMY_ORBIT_RADII * np.cos(_ACADEMY_ORBIT_ANGLES)).astype(int)
_ACADEMY_ORBIT_Y = np.rint(_ACADEMY_ORBIT_RADII * np.sin(_ACADEMY_ORBIT_ANGLES)).astype(int)


def _academy_shaft_angle(hsv, launcher, pipe_left, roof_y):
    """Locate the rider's dark suit beside the mint trails that follow the rim."""
    cx, cy = launcher
    x, y = cx + _ACADEMY_ORBIT_X, cy + _ACADEMY_ORBIT_Y
    hue, saturation, value = np.moveaxis(hsv[np.clip(y, 0, 539), np.clip(x, 0, 959)], 2, 0)
    trail = (64 <= hue) & (hue <= 100) & (23 <= saturation) & (saturation <= 165) & (187 <= value)
    suit = (saturation <= 120) & (29 <= value) & (value <= 150)
    boots = (saturation <= 125) & (26 <= value) & (value <= 103)

    def spread(mask, start, end, half_width):
        coverage = mask[start:end].mean(axis=0)
        return sum(np.roll(coverage, shift) for shift in range(-half_width, half_width + 1)) / (2 * half_width + 1)

    glow = spread(trail, 7, 33, 2)
    body = spread(suit, 14, 34, 3)
    feet = spread(boots, 5, 16, 2)
    tangent = np.maximum(np.roll(glow, -5), np.roll(glow, 5))
    score = (.5 * glow + 1.5 * tangent) * body * (.65 + .35 * feet)
    # The pipe hides the east side. The slanted entrance can resemble a rider farther west.
    visible_x, visible_y = x[25], y[25]
    blocked = ((visible_x >= pipe_left - 4) | (visible_x < pipe_left - 122)
               | ((visible_y >= roof_y + 171) & (visible_x < pipe_left - 104)))
    score[blocked] = 0
    best = int(np.argmax(score))
    quality = score[best]
    score[(best + np.arange(-6, 7)) % score.size] = 0
    return 3 * best - 180 if quality >= .047 and quality - score.max() >= .024 else None


def _academy_shaft_player(hsv, left, right, top=64, bottom=501):
    """Read the helmet next to the mint trails without assuming a floor height."""
    if right - left < 18 or bottom - top < 20:
        return None
    trails = cv2.inRange(hsv[top:bottom, left:right], (60, 26, 188), (103, 210, 255))
    trails = cv2.morphologyEx(trails, cv2.MORPH_CLOSE, np.ones((3, 5), dtype=np.uint8))
    _, _, regions, centers = cv2.connectedComponentsWithStats(trails, 8)
    choices = []
    for (_, _, width, height, area), (cx, cy) in zip(regions[1:], centers[1:]):
        if not (8 <= width <= 37 and 14 <= height <= 42 and 58 <= area <= 450):
            continue
        y = top + round(cy)
        for x in (left + round(cx) + 18, left + round(cx) - 18):
            if not left + 8 <= x < right - 8:
                continue
            helmet = hsv[y - 25:y - 7, x - 8:x + 9]
            torso = hsv[y - 6:y + 13, x - 7:x + 8, 2]
            shine = np.mean((helmet[..., 1] <= 87) & (helmet[..., 2] >= 123) & (helmet[..., 2] <= 239))
            shadow = np.mean(torso < 145)
            if shine >= .20 and .31 <= shadow <= .92:
                choices.append((shine + .60 * shadow, int(x), int(y + 18)))
    choices.sort(reverse=True)
    if choices and (len(choices) == 1 or choices[0][0] - choices[1][0] >= .10):
        return choices[0][1:]
    return None


def _academy_shaft_roof(hsv, pipe):
    left, right = pipe
    rail = cv2.inRange(hsv[35:267, max(0, left - 228):min(960, right + 211)], (24, 144, 156), (67, 255, 255))
    rail = cv2.morphologyEx(rail, cv2.MORPH_OPEN, np.ones((2, 55), dtype=np.uint8))
    _, _, bars, _ = cv2.connectedComponentsWithStats(rail, 8)
    x0 = max(0, left - 228)
    rails = [(int(x0 + x), int(x0 + x + w), int(35 + y)) for x, y, w, h, area in bars[1:]
             if w >= 55 and 4 <= h <= 23 and area >= 3.8 * w]
    pairs = [(west, east) for east in rails for west in rails
             if east[1] - east[0] >= 87 and right - 2 <= east[0] <= right + 32 and west[1] <= left + 5
             and left - 146 <= west[1] and abs(east[2] - west[2]) <= 5]
    return pairs[0] if len(pairs) == 1 else None


def _academy_lift(hsv, left_pipe, roof_y):
    left, top = max(0, left_pipe - 146), roof_y + 76
    bottom = min(482, roof_y + 369)
    blue = cv2.inRange(hsv[top:bottom, left:left_pipe], (96, 96, 179), (113, 255, 255))
    blue = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((5, 5), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(blue, 8)
    candidates = []
    for x, y, width, height, pixels in regions[1:]:
        if not (26 <= width <= 86 and 33 <= height <= 93 and pixels >= max(740, .40 * width * height)):
            continue
        # The blue face has a pink border. Balloons and coins may cover it at the top of its arc.
        cx, cy = int(left + x + 37), int(top + y + height - 37)
        rim = hsv[max(top, cy - 23):cy + 25, max(left, cx - 48):cx - 29]
        if not rim.size:
            continue
        red = cv2.inRange(rim, (0, 72, 183), (8, 255, 255))
        pink = cv2.inRange(rim, (156, 72, 183), (179, 255, 255))
        if np.count_nonzero(red | pink) >= 30:
            candidates.append((cx, cy))
    return candidates[0] if len(candidates) == 1 else None


def _academy_roof_lip(hsv, level):
    orange = cv2.inRange(hsv[level - 27:level + 8], (5, 135, 159), (18, 255, 255))
    base = (np.mean(orange[24:] > 0, axis=0) >= .70).astype(np.uint8)[None, :]
    base = cv2.morphologyEx(base, cv2.MORPH_CLOSE, np.ones((1, 7), dtype=np.uint8))
    _, _, columns, _ = cv2.connectedComponentsWithStats(base, 8)
    lips = [(int(x), int(x + width)) for x, _, width, _, _ in columns[1:]
            if 50 <= width <= 135 and .34 <= np.mean(orange[:16, x + width // 3:x + 2 * width // 3] > 0) <= .83]
    return lips[0] if len(lips) == 1 else None


def _academy_roof_switch(hsv, level):
    top = level - 258
    cap = cv2.inRange(hsv[top:level - 138], (162, 185, 140), (179, 255, 255))
    cap = cv2.morphologyEx(cap, cv2.MORPH_CLOSE, np.ones((3, 6), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(cap, 8)
    switches = []
    for x, y, width, height, area in regions[1:]:
        if not (28 <= width <= 57 and 8 <= height <= 23 and area >= .58 * width * height):
            continue
        y += top
        socket = cv2.inRange(hsv[y - 50:y - 14, x:x + width], (106, 116, 76), (141, 255, 227))
        if np.mean(socket > 0) >= .32:
            switches.append((int(x + width // 2), int(y + height // 2)))
    return switches[0] if len(switches) == 1 else None


def _academy_roof_exit(hsv, level, switch):
    """Find the blue outlet left of the switch, with a lit underside."""
    left = max(0, switch[0] - 310)
    right = switch[0] - 157
    if right - left < 28:
        return None
    top, bottom = level - 260, level - 174
    blue = cv2.inRange(hsv[top:bottom, left:right], (105, 110, 75), (137, 255, 255))
    blue = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((3, 5), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(blue, 8)
    exits = []
    for x, y, width, height, area in regions[1:]:
        if not (28 <= width <= 113 and 23 <= height <= 65 and area >= .38 * width * height):
            continue
        center, rim = int(left + x + width // 2), int(top + y + height)
        if not 179 <= level - rim <= 222 or not 166 <= switch[0] - center <= 290:
            continue
        glow = hsv[rim - 12:rim + 10, center - 12:center + 12]
        hue, _, value = np.moveaxis(glow, 2, 0)
        bright = (value >= 235) & ((hue <= 35) | (hue >= 148))
        if np.mean(bright) >= .29:
            exits.append((center, rim))
    return exits[0] if len(exits) == 1 else None


def _academy_roof_rider(hsv, floor, left, right):
    """Use the mint cape to separate the rider from similarly shaped rail fixtures."""
    left, right = max(left, 325), min(right, 670)
    if right - left < 54:
        return None
    top = floor - 61
    trail = cv2.inRange(hsv[top:floor + 3, left:right], (60, 26, 188), (103, 210, 255))
    trail = cv2.morphologyEx(trail, cv2.MORPH_CLOSE, np.ones((3, 5), dtype=np.uint8))
    _, _, regions, centers = cv2.connectedComponentsWithStats(trail, 8)
    riders = []
    for (_, _, width, height, area), (cx, cy) in zip(regions[1:], centers[1:]):
        y = top + round(cy)
        if not (11 <= width <= 36 and 13 <= height <= 48 and 80 <= area <= 650 and floor - 48 <= y <= floor - 18):
            continue
        for direction in (-1, 1):
            candidates = []
            for offset in (18, 24):
                x = left + round(cx) + direction * offset
                if not left + 8 <= x < right - 8:
                    continue
                helmet = hsv[y - 25:y - 7, x - 8:x + 9]
                torso = hsv[y - 6:y + 13, x - 7:x + 8, 2]
                shine = np.mean((helmet[..., 1] <= 87) & (helmet[..., 2] >= 123) & (helmet[..., 2] <= 239))
                shadow = np.mean(torso < 145)
                if .20 <= shine <= .97 and .35 <= shadow <= .91:
                    candidates.append((shine + .60 * shadow, x))
            if candidates:
                riders.append(max(candidates))
    riders.sort(reverse=True)
    if riders and (len(riders) == 1 or riders[0][0] - riders[1][0] >= .10):
        return riders[0][1]
    return None


def _academy_shaft_upper_deck(hsv):
    """Recognize the closer view after landing, when the orange pipe is below the player."""
    rail = cv2.inRange(hsv[280:410], (24, 144, 156), (67, 255, 255))
    rail = cv2.morphologyEx(rail, cv2.MORPH_OPEN, np.ones((2, 46), dtype=np.uint8))
    _, _, regions, _ = cv2.connectedComponentsWithStats(rail, 8)
    rails = [(int(x), int(x + w), int(280 + y)) for x, y, w, h, area in regions[1:]
             if w >= 46 and 4 <= h <= 18 and area >= 3.6 * w]
    for _, _, y in rails:
        aligned = [(a, b) for a, b, level in rails if abs(level - y) <= 4]
        deck_left = min(a for a, _ in aligned)
        deck_right = max(b for _, b in aligned)
        # The near camera follows the rider. The deck has dark obstacle tiles above
        # it and a broad orange wall between the tiles and the lime-colored floor.
        if sum(b - a for a, b in aligned) < 160 or deck_right < 417 or deck_left > 543:
            continue
        tile_mask = cv2.inRange(hsv[y - 260:y - 157], (108, 112, 65), (139, 255, 191))
        wall_mask = cv2.inRange(hsv[y - 196:y - 79], (5, 127, 127), (30, 255, 255))
        floor = y - 4
        switch = _academy_roof_switch(hsv, floor)
        tiles_block_exit = np.mean(tile_mask > 0) >= .087
        # Pulling the ceiling switch removes the dark tiles. The switch remains visible.
        if np.mean(wall_mask > 0) < .23 or (switch is None and not tiles_block_exit):
            continue
        exit_portal = _academy_roof_exit(hsv, floor, switch) if switch and not tiles_block_exit else None
        player = _academy_roof_rider(hsv, floor, deck_left, deck_right)
        if player is None:
            # With the camera at either edge, the normal centered lane can contain
            # static fixtures. Require the cape before using an edge-camera landing.
            if exit_portal is not None and not 130 <= exit_portal[0] <= 490:
                continue
            player = _studio_jump_player(hsv, deck_left + 9, deck_right - 9, floor,
                                         x_range=(417, 543), max_torso_coverage=.94)
            if player is None or not any(a <= player <= b for a, b in aligned):
                continue
        landing = StudioJumpFloor(player, deck_left, deck_right, floor)
        return AcademyShaftFrame(None, (deck_left, deck_right, floor), None, None, landing=landing,
                                 roof_lip=_academy_roof_lip(hsv, floor), roof_switch=switch, roof_exit=exit_portal,
                                 roof_switch_locked=bool(switch and tiles_block_exit))
    return None


def academy_shaft_frame(image):
    """Recognize the shaft from fixed scenery even when the lift goes behind the pipe."""
    hsv = cv2.cvtColor(np.asarray(image.convert("RGB").resize((960, 540))), cv2.COLOR_RGB2HSV)
    orange = cv2.inRange(hsv[142:451, 205:753], (5, 127, 127), (30, 255, 255))
    columns = (np.mean(orange > 0, axis=0) >= .74).astype(np.uint8)[None, :]
    _, _, regions, _ = cv2.connectedComponentsWithStats(columns, 8)
    for x, _, width, _, _ in regions[1:]:
        if not 62 <= width <= 129:
            continue
        pipe = int(x + 205), int(x + width + 205)
        if (rails := _academy_shaft_roof(hsv, pipe)) is None:
            continue
        west, roof = rails
        floor = roof[2]
        launcher = _academy_lift(hsv, pipe[0], floor)
        angle = _academy_shaft_angle(hsv, launcher, pipe[0], floor) if launcher else None
        entry = landing = ground = None
        for left, right, height in (roof, west):
            if height < 57:
                continue
            # The fixed dark window frame above the first tiles of the west deck resembles a suit.
            min_player = left + (18 if right <= pipe[0] else 7)
            player = _studio_jump_player(hsv, min_player, right - 10, height,
                                         x_range=(min_player, right - 10), max_torso_coverage=.91)
            if player is not None:
                landing = StudioJumpFloor(player, left, right, height)
                break
        if angle is None and floor < 180:
            entry = _academy_shaft_player(hsv, max(0, pipe[0] - 230), pipe[0] - 102, floor + 219, floor + 274)
        # A missed leap can land on the brown deck at the bottom of the shaft.
        base = floor + 425
        if 456 <= base <= 515:
            left, right = pipe[0] - 173, pipe[0] - 11
            hue, saturation, value = np.moveaxis(hsv[base:base + 8, left:right], 2, 0)
            brown = (6 <= hue) & (hue <= 42) & (saturation >= 48) & (value <= 175)
            if np.mean(brown) >= .56:
                player = _studio_jump_player(hsv, left, right, base, x_range=(left + 16, right - 7))
                if player is not None:
                    ground = StudioJumpFloor(player, left, right, base)
        return AcademyShaftFrame(pipe, roof, launcher, angle, landing, entry, ground)
    return _academy_shaft_upper_deck(hsv)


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
    edge_flip_pending: int = 0
    search_direction: int = 0
    search_turns: int = 0
    max_search_turns: int = 22
    map_turns: int = 0
    progress_distance: float | None = None
    progress_candidate: float | None = None
    walk_best: float | None = None
    strafe_at: float | None = None
    passage_strafe_offset: float | None = None
    guided_turn_pending: tuple[str, int] | None = None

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

    def choose_from_map(self, reading, side, *, jump_gate=False, search_area=False, open_world=False):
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
            elif open_world:
                self.search_direction = 1 if bearing > 0 else -1
                self.edge_flip_pending = 0
                amount = round(min(540, max(45, abs(bearing) * 8)))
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

    def choose_guided(self, world, distance, reading, side, *, search=False):
        if distance is not None:
            self.guided_turn_pending = None
            self.map_turns = 0
            return self.choose(world, distance, side, search=search, smooth=True)
        if world is not None and abs(offset := world[0] - 960) > 145:
            # 画面里的通行标记可以指向绕墙的入口，小地图则可能指向墙后的最终目标。
            direction = 1 if offset > 0 else -1
            previous, self.guided_turn_pending = self.guided_turn_pending, ("world", direction)
            if previous != self.guided_turn_pending:
                return None
            self.search_direction = direction
            self.last_move = None
            return self._scan(side, round(min(170, abs(offset) * .34)))
        if reading is not None and abs(bearing := reading[0]) > 12 and bearing * self.search_direction < 0:
            previous, self.guided_turn_pending = self.guided_turn_pending, ("map", 1 if bearing > 0 else -1)
            if previous != self.guided_turn_pending:
                return None
        else:
            self.guided_turn_pending = None
        if reading is not None:
            return self.choose_from_map(reading, side, open_world=True)
        return self.choose(None, None, side, search=search, smooth=True)

    def choose(self, world, distance, side, *, search=False, stairs=False, ordinary_exit=False, smooth=False,
               passage=False, clear_side=None):
        previous_best, self.walk_best = self.walk_best, None
        if world is None:
            self.detour_path = ()
            self.edge_flip_pending = 0
            if smooth and self.last_move == "w" and self.last_distance is not None:
                self.last_move = None
                return None  # 行进中丢一帧时，先重新找标记再转视角。
            if self.edge_turns or search:
                self.edge_turns = max(0, self.edge_turns - 1)
                return self._scan(side, 90 if ordinary_exit else 135)
            return None
        offset = world[0] - 960
        if self.detour_path:
            command, *remaining = self.detour_path
            self.detour_path = tuple(remaining)
            self.last_move = None
            self.last_distance = distance
            self.last_point = world
            return command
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
        if passage and not near:
            self.passage_strafe_offset = None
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
            if near and clear_side is not None:
                # The walkway is visible. Clear the obstacle before re-reading the doorway.
                return clear_side, .68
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
        if passage:
            # 窄通道内，方向偏差会比直线距离更早导致碰撞。先对准入口，再延续走位。
            turn_threshold = min(turn_threshold, 72)
        if abs(offset) > turn_threshold:
            if passage and near and distance <= 3 and world[1] >= 600:
                # 贴近路标时，镜头绕角色旋转可能把门口继续推向边缘。先短横移，
                # 只有入口明显靠近画面中心，才沿同一方向继续横移。
                last_offset = self.passage_strafe_offset
                improved = (last_offset is not None and offset * last_offset > 0
                            and abs(offset) <= abs(last_offset) - 40)
                if last_offset is None or improved:
                    self.passage_strafe_offset = offset
                    return ("d" if offset > 0 else "a"), (.38 if abs(offset) > 320 else .24)
            if (smooth and not passage and distance is not None and 3 <= distance <= 14 and 240 <= world[1] <= 730
                    and abs(offset) <= 230 and (self.strafe_at is None or distance <= self.strafe_at - 2)):
                # 近处的小偏移先短横移一次。确认继续接近后，才允许下一次横移。
                self.strafe_at = distance
                return "a" if offset < 0 else "d", .23
            direction = 1 if offset > 0 else -1
            if distance is None and ordinary_exit:
                # 调用方已连续确认入口标记。以实际所在地修正方向，沿用本轮搜索次数。
                self.search_direction = direction
                self.edge_turns = 3 if abs(offset) >= 620 else 0
                # 屏幕边缘箭头会一直贴边，较小的步长可能在目标入画前耗尽次数。
                amount = 240 if self.edge_turns else round(min(175, abs(offset) * .42))
                return self._scan(side, amount)
            if distance is None and abs(offset) >= 620:
                if not self.search_turns:
                    self.search_direction = direction
                elif smooth and direction != self.search_direction:
                    previous, self.edge_flip_pending = self.edge_flip_pending, direction
                    if previous != direction:
                        return None
                    self.search_direction = direction
                    self.edge_flip_pending = 0
                else:
                    self.edge_flip_pending = 0
                self.edge_turns = 3
                return self._scan(side, 185)
            self.edge_turns = 0
            self.edge_flip_pending = 0
            self.search_direction = direction
            return ("turn", round(max(-185, min(185, offset * .42))))
        self.edge_turns = 0
        self.edge_flip_pending = 0
        self.search_turns = 0
        self.last_move = "w"
        if smooth and distance is not None:
            self.walk_best = distance if previous_best is None else min(distance, previous_best)
            if forward_progress and abs(offset) <= 90 and distance >= 9:
                return "w", .68 if distance < 22 else .98
        if near:
            return "w", .21 if distance <= 2 else .34
        return "w", .50 if distance is not None and distance < 22 else .85
