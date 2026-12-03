"""识别枘凿六合的单实心方块、上层两次旋转盘面。"""

import time

import numpy as np


def read_hex(image):
    if abs(image.width / image.height - 16 / 9) > .025:
        return None
    hsv = np.asarray(image.resize((1064, 598)).convert("HSV"))
    hue, saturation, value = np.moveaxis(hsv, 2, 0)
    blue = (hue >= 115) & (hue <= 162) & (saturation >= 70) & (value >= 85)
    gold = (hue >= 9) & (hue <= 47) & (saturation >= 53) & (value >= 185)

    def coverage(mask, x, y):
        return mask[y - 6:y + 7, x - 8:x + 9].mean()

    # 只读两张薄板朝里且在上排的布局。金色完成动画会改变薄板颜色，
    # 完成后由调用方检查战利品的交互提示。
    inner = ((360, 174), (703, 175))
    other = ((297, 192), (302, 264), (360, 245), (765, 192), (698, 244), (763, 264))
    if any(coverage(blue, *point) < .58 for point in inner):
        return None
    if any(coverage(blue, *point) > .26 for point in other):
        return None
    if any(coverage(blue, *point) > .28 for point in ((459, 333), (602, 332), (531, 366))):
        return None
    cells = {"back": (533, 206), "left": (458, 238), "right": (605, 237), "front": (533, 249)}
    solid = [name for name, point in cells.items() if coverage(blue, *point) >= .68]
    if len(solid) != 1 or any(coverage(gold, *point) < .62 for name, point in cells.items() if name != solid[0]):
        return None
    # 另外核对面选择。上层箭头亮白，未选中的下层箭头为灰。
    bright = (value > 223) & (saturation < 58)
    if coverage(bright, 388, 250) < .18 or coverage(bright, 388, 331) > .13:
        return None
    return solid[0]


def run_hex(observe, turn, *, check, clock=time.monotonic, sleep=time.sleep):
    def stable(expected, seconds):
        until = clock() + seconds
        previous = None
        while clock() < until:
            check()
            current = observe()
            if current in expected and current == previous:
                return current
            previous = current
            sleep(.23)
        return None

    current = stable(("front",), 3)
    if current is None or not turn(current):
        return False
    current = stable(("left", "right", "reward"), 4)
    if current == "reward":
        return True
    if current is None or not turn(current):
        return False
    return stable(("reward",), 7) == "reward"
