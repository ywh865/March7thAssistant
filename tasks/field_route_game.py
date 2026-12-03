"""PC 本地游戏的主线观影和宝箱路线执行入口。"""

from contextlib import contextmanager
from pathlib import Path
import random
import time

import win32gui

from module.automation import auto
from module.automation.automation import screenshot_retry_timeout
from module.config import cfg
from module.field_route_ai import CONFIG_KEY, ask_vision, endpoint_url, unprotect_key
from module.logger import log
from tasks import game
from tasks.field_chests import (
    BOARD_ENTRANCES, BOARD_NAMES, CHORD_PUZZLE, COMPASS_PUZZLE, JADE_PUZZLE, JIGSAW_PUZZLE, JUMP_PUZZLE, SCAPEGOAT_PUZZLE,
    HEX_PUZZLE, PYXIS_PUZZLE, ROTATE_PUZZLE, TABLET_PUZZLE, TANUKI_PUZZLE, TICKER_PUZZLE,
    ChestCount, ChestFrame, is_tracking_teleport, parse_count, run_hunt,
)
from tasks.field_compass import read_compass, run_compass
from tasks.field_hex import read_hex, run_hex
from tasks.field_jade import read_jade, run_jade
from tasks.field_jigsaw import Jigsaw, SLOTS, TRAY, read_jigsaw, run_jigsaw
from tasks.field_scapegoat import read_scapegoat, run_scapegoat
from tasks.field_tablet import Tablet, read_tablet, run_tablet
from tasks.field_ticker import read_ticker, run_ticker
from tasks.field_route_vision import (
    PLAY_X, SPEED_X, TOOLBAR_Y, JumpGateApproach, JumpGateSteering, QuestSteering, chest_reading, dialogue_buttons,
    SideScrollSteering, distance_label, downhill_jump_gate, downhill_jump_start, fraction_label, jump_ghost_wall,
    jump_landscape, jump_large_ghost, quest_reading, side_scroll_chest, side_scroll_door, treasure_tool_box, world_jump_gate,
)
from tasks.field_routes import Action, Landmark, load_route, run_route, select_puzzle_route
from utils.autoplot_config import Crop, Img, Threshold
from utils.game_key_templates import key_prompt_path
from utils.paths import data_dir
from utils.pause import pause_ctl


FIELD = Landmark("image", "./assets/images/screen/main.png", (0, 0.025, 0.067, 0.095), threshold=0.83)
TRACKED = Landmark("text", "前往任务目标", (0.036, 0.319, 0.12, 0.084), include=True)
CONTINUE = Landmark("image", Img.CONTINUE, Crop.DIALOG_CONTINUE, threshold=Threshold.CONTINUE_MATCH)
HIDE = Landmark("image", Img.HIDE, (0.929, 0.036, 0.038, 0.039), threshold=Threshold.HIDE_MATCH)
DIALOG_LOG = Landmark("image", Img.START[0], (0.025, 0.026, 0.093, 0.058), threshold=Threshold.START_MATCH)
OPTIONS = tuple(Landmark("image", image, (0.663, 0.405, 0.094, 0.406),
                         threshold=Threshold.DIALOG_OPTION_MATCH) for image in (Img.SELECT, Img.EXIT))
MEETING_CHOICE = Landmark("text", ("你说什么", "我可不是领航员"), (0.681, 0.54, 0.255, 0.20), include=True)
MEETING_SUBTITLE = Landmark("text", "维持车上秩序", (0.15, 0.79, 0.70, 0.056), include=True)
AUTO_BATTLE_OFF = Landmark("image", Img.NOT_AUTO, Crop.NOT_AUTO, threshold=Threshold.NOT_AUTO_MATCH)
PHONE_CLOSE = Landmark("image", Img.CLOSE_PHONE, Crop.CLOSE_PHONE, threshold=Threshold.CLOSE_PHONE_MATCH)
PHONE_FINISHED = Landmark("text", "对话结束", (.682, .762, .133, .071))
CHOICE_DELAY = 1.3
PROMPT_CROP = (.57, .49, .26, .25)
INTERACT_KEY = Landmark("prompt", "interact", (.514, .438, .145, .265), threshold=.89)
WORLD_NAME = (.025, .008, .20, .042)
STORY_HUD = Landmark("text", "剧情", (.923, .305, .035, .042))
NAVIGATION = Landmark("text", "导航", (.05, .032, .055, .03))
STAR_MAP = Landmark("text", "星轨航图", (.842, .12, .105, .053))
MAP_AREAS = (.767, .185, .197, .768)
LOOT_COUNT = (.122, .126, .065, .046)
BAG = Landmark("text", "背包", (.046, .031, .066, .033))
CONSUMABLES = Landmark("text", "消耗品", (.05, .058, .10, .052))
TREASURE_TOOL = Landmark("text", "气气狸狸", (.714, .111, .249, .056))
USE_TOOL = Landmark("text", "使用", (.749, .868, .22, .091))
TREASURE_DETAIL = Landmark("text", "战利品", (.766, .134, .14, .056))
TRACK_TREASURE = Landmark("text", "开始追踪", (.787, .867, .152, .066))
STOP_TRACK_TREASURE = Landmark("text", ("停止追踪", "取消追踪"), (.787, .867, .152, .066))
TRACKING_CONFIRM = Landmark("text", "确认", (.586, .601, .065, .045))
TRACKING_BODY = (.388, .462, .225, .057)
TREASURE_PROMPTS = ("普通战利品", "普通的战利品", "丰厚战利品", "丰厚的战利品", "贵重战利品", "贵重的战利品")
JUMP_TREASURE_AREA = "寂灭空飨妖都"
PUZZLE_PROMPTS = tuple(BOARD_NAMES.values())
PUZZLE_HEADER = (.025, .01, .55, .14)
COMPASS_TITLE = Landmark("text", COMPASS_PUZZLE, (.04, .031, .17, .060))
COMPASS_SWITCH = Landmark("text", "切换", (.778, .872, .081, .053))
COMPASS_ROTATE = Landmark("text", "旋转", (.884, .872, .089, .053))
JADE_TITLE = Landmark("text", JADE_PUZZLE, (.015, .005, .22, .09))
JADE_RESET = Landmark("text", "重置", (0, .83, .16, .15))
TABLET_TITLE = Landmark("text", TABLET_PUZZLE, PUZZLE_HEADER)
TABLET_RESET = Landmark("text", "重置", (0, .91, .17, .09))
SCAPEGOAT_TITLE = Landmark("text", SCAPEGOAT_PUZZLE, PUZZLE_HEADER)
SCAPEGOAT_RESET = Landmark("text", "重置", (.87, .83, .13, .11))
JIGSAW_TITLE = Landmark("text", JIGSAW_PUZZLE, PUZZLE_HEADER)
JIGSAW_TRAY = Landmark("text", "拼图碎片", (.80, .107, .17, .063))
TICKER_TITLE = Landmark("text", TICKER_PUZZLE, PUZZLE_HEADER)
TICKER_RESET = Landmark("text", "重置", (0, .83, .16, .16))
CHORD_SCORE = Landmark("text", "全变态生物朋克", (.02, .16, .56, .74))
CHORD_PLAY = "快速演奏"
HEX_TITLE = Landmark("text", HEX_PUZZLE, (.03, .015, .23, .075))
HEX_ROTATION = Landmark("text", "旋转", (.80, .87, .17, .105))
ROTATE_TITLE = Landmark("text", "次元ROTATE", (.02, .014, .34, .09), include=True)
PYXIS_OBJECTIVE = Landmark("text", PYXIS_PUZZLE, (.016, .22, .24, .15))
TANUKI_CHALLENGE = Landmark("text", TANUKI_PUZZLE, (.016, .22, .24, .15), include=True)
JUMP_GATE_PROMPTS = ("二次元JUMP", "二次元 JUMP", "进入二次元")
JUMP_TITLE = Landmark("text", "次元JUMP", (.029, .004, .156, .045), include=True)
JUMP_BUTTON = Landmark("text", "跳跃", (.853, .755, .087, .067))
JUMP_ARROW_BUTTON = Landmark("text", "射箭", (.757, .818, .080, .075))
JUMP_HUD = frozenset((JUMP_TITLE, JUMP_BUTTON, JUMP_ARROW_BUTTON))
JUMP_EXIT_PROMPTS = ("离开二次元", "退出二次元", "返回三次元", "离开", "出去")
JUMP_PHONE_EXIT = Landmark("text", "离开二次元", (.06, .876, .078, .049))
JUMP_PHONE_LEVEL = Landmark("text", "开拓等级", (.665, .207, .107, .066), include=True)
JUMP_PHONE = frozenset((JUMP_PHONE_EXIT, JUMP_PHONE_LEVEL))
CHEST_REWARD_SIDE = (.015, .302, .225, .506)
CHEST_REWARD_POPUP = (.335, .085, .33, .53)


class WindowsRouteDriver:
    def __init__(self, controller):
        self.controller = controller
        self.frame = None
        self.matches = {}
        self.ocr_by_crop = {}
        self.movie_pending = None
        self.movie_acted = set()
        self.movie_present = None
        self.movie_observation = None
        self.battle_toggled = False
        self.capture_status = "尚未获取画面"
        self.steering = None
        self.steer_action = None
        self.action_status = ""
        self._steer_probe = 0
        self.nearby_prompt = ()
        self.spoken_to = set()
        self.interaction_pending = None

    def _has_focus(self):
        handle = self.controller.get_window_handle()
        return bool(handle and handle == win32gui.GetForegroundWindow())

    @contextmanager
    def _crop(self, crop):
        image, bounds, scale = self.frame
        x, y, w, h = crop
        width, height = image.size
        left, top = int(width * x), int(height * y)
        right, bottom = min(width, int(width * (x + w))), min(height, int(height * (y + h)))
        original = auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor
        auto.screenshot = image.crop((left, top, right, bottom))
        auto.screenshot_pos = (
            bounds[0] + int(left / scale), bounds[1] + int(top / scale), right - left, bottom - top,
        )
        auto.screenshot_scale_factor = scale
        try:
            yield
        finally:
            auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor = original

    def _match(self, landmark):
        if landmark not in self.matches:
            if self.frame is None:
                return None
            width, height = self.frame[0].size
            if landmark.crop[2] * width < 2 or landmark.crop[3] * height < 2:
                return None
            with self._crop(landmark.crop):
                if landmark.kind in ("image", "prompt"):
                    target = landmark.target
                    if landmark.kind == "prompt":
                        key = cfg.get_game_hotkey("hotkey_interact", "f")
                        target = "./assets/images/share/base/F.png" if key == "f" else key_prompt_path(key)
                    match = (auto.find_element(target, "image", landmark.threshold, take_screenshot=False)
                             if target else None)
                else:
                    if landmark.crop not in self.ocr_by_crop:
                        if landmark.kind == "fraction" and auto.screenshot.height < 36:
                            capture = auto.screenshot
                            try:
                                auto.screenshot = capture.resize((capture.width * 3, capture.height * 3))
                                auto.perform_ocr()
                            finally:
                                auto.screenshot = capture
                        else:
                            auto.perform_ocr()
                        self.ocr_by_crop[landmark.crop] = auto.ocr_result
                    auto.ocr_result = self.ocr_by_crop[landmark.crop]
                    if landmark.kind == "fraction":
                        match = next((box for box, (text, score) in auto.ocr_result
                                      if score >= .70 and fraction_label(text, landmark.target)), None)
                    else:
                        match = auto.find_element(landmark.target, "text", include=landmark.include,
                                                  take_screenshot=False, need_ocr=False)
            self.matches[landmark] = match
        return self.matches[landmark]

    def observe(self, landmarks):
        self.frame = None
        self.matches.clear()
        self.ocr_by_crop.clear()
        if not self._has_focus():
            self.capture_status = "游戏窗口不在前台"
            self.movie_pending = None
            return set()
        try:
            with screenshot_retry_timeout(1):
                self.frame = auto.take_screenshot()
        except RuntimeError as error:
            self.capture_status = "暂时无法读取游戏画面"
            log.debug(f"暂时无法读取跑图画面，等待重试：{error}")
            self.movie_pending = None
            return set()
        self.capture_status = f"已获取 {self.frame[0].width}x{self.frame[0].height} 游戏画面"
        return {landmark for landmark in landmarks if self._match(landmark)}

    def diagnostic(self):
        matched = sorted({"/".join(landmark.target) if isinstance(landmark.target, tuple) else landmark.target
                          for landmark, box in self.matches.items()
                          if box and landmark.kind in ("text", "fraction")})
        parts = [self.capture_status, self.action_status]
        if matched:
            parts.append(f"已识别地标：{'、'.join(matched)}")
        return "，".join(filter(None, parts))

    def _click(self, box):
        if not box or not self._has_focus():
            return False
        (left, top), (right, bottom) = box
        # 在识别到的按钮中心附近取点，避免点到边缘或邻近按钮。
        if right <= left or bottom <= top:
            return False
        dx, dy = (right - left) // 6, (bottom - top) // 6
        offset = random.randint(-dx, dx), random.randint(-dy, dy)
        return auto.click_element_with_pos(box, offset=offset, press_duration=random.uniform(0.10, 0.15))

    def act(self, action):
        if not self._has_focus() or self.frame is None:
            return False
        if action.kind in ("watch", "wait"):
            return True
        if action.kind == "click":
            return action.target is not None and self._click(self._match(action.target))
        if action.kind == "drag":
            start, end = self._match(action.target), self._match(action.destination)
            if start and end and self._has_focus():
                start_x, start_y = ((a + b) // 2 for a, b in zip(*start))
                end_x, end_y = ((a + b) // 2 for a, b in zip(*end))
                return auto.mouse_drag(start_x, start_y, end_x, end_y, action.seconds) is not False
            return False
        if action.kind == "puzzle-key":
            key = cfg.get_game_hotkey("hotkey_interact", "f") if action.key == "f" else action.key
            return auto.press_key(key, action.seconds) is not False
        if action.kind == "back":
            return auto.press_key("esc", action.seconds) is not False
        if not (self._match(FIELD) or self._match(TRACKED)) or not self._has_focus():
            self.action_status = "未确认大世界操作界面"
            return False
        if action.kind == "approach":
            if self.steer_action is not action:
                self.steering = QuestSteering()
                self.steer_action = action
                self.spoken_to.clear()
                self.interaction_pending = None
            return self._approach(action)
        self.steering = None
        self.steer_action = None
        self.action_status = ""
        key = action.key
        if action.kind == "interact":
            key = cfg.get_game_hotkey("hotkey_interact", "f")
        elif action.kind == "navigate" and key == "m":
            key = cfg.get_game_hotkey("hotkey_map", "m")
        elif action.kind == "navigate" and key == "p":
            key = cfg.get_game_hotkey("hotkey_message", "p")
        elif action.kind == "navigate" and key == "b":
            key = cfg.get_game_hotkey("hotkey_inventory", "b")
        return auto.press_key(key, action.seconds) is not False

    def _read_marker_distance(self, point):
        x, y = point
        crop = ((x - 33) / 1920, (y + 19) / 1080, 66 / 1920, 38 / 1080)
        previous = auto.ocr_result
        try:
            with self._crop(crop):
                original = auto.screenshot
                auto.screenshot = original.resize((original.width * 2, original.height * 2))
                auto.perform_ocr()
                values = {meters for _, (text, confidence) in auto.ocr_result
                          if confidence >= .68 and (meters := distance_label(text)) is not None}
        finally:
            auto.ocr_result = previous
        return values.pop() if len(values) == 1 else None

    def _nearby_interaction(self, names, *, exact=False):
        if not names or not (key_box := self._match(INTERACT_KEY)):
            return None
        (key_left, key_top), (key_right, key_bottom) = key_box
        key_y = (key_top + key_bottom) / 2
        crop = (.565, .44, .235, .265)
        for name in names:
            label = self._match(Landmark("text", name, crop, include=not exact))
            if label:
                (left, top), (_, bottom) = label
                if key_left < left < key_right + 145 and abs((top + bottom) / 2 - key_y) <= 18:
                    return name
        return None

    def _approach(self, action):
        world, distance = quest_reading(self.frame[0], self._read_marker_distance, nearest=action.nearest)
        contact = self._nearby_interaction(action.interact_with)
        if contact and contact not in self.spoken_to:
            if self.interaction_pending != contact:
                self.interaction_pending = contact
                return False
            if self._has_focus() and auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is not False:
                self.spoken_to.add(contact)
                self.interaction_pending = None
                self.steering = QuestSteering()
                log.info(f"已确认交互键旁的目标「{contact}」，已发送交互")
                return True
            return False
        self.interaction_pending = None
        if distance is not None and distance <= 4:
            previous = auto.ocr_result
            try:
                with self._crop(PROMPT_CROP):
                    auto.perform_ocr()
                    labels = tuple(text for _, (text, confidence) in auto.ocr_result if confidence >= .8)
            finally:
                auto.ocr_result = previous
            if labels and labels != self.nearby_prompt:
                log.info(f"目标附近的界面文字：{' / '.join(labels)}")
            self.nearby_prompt = labels
        command = self.steering.choose(world, distance, action.key, search=action.search)
        if command is None:
            if self.action_status != "任务标记不清楚或绕行未能推进":
                log.info("任务标记不清楚或绕行未能推进，等待下一幅清晰画面")
            self.action_status = "任务标记不清楚或绕行未能推进"
            return False
        operation, amount = command
        self.action_status = f"已定位任务标记，最近动作 {operation} {amount}"
        self._steer_probe += 1
        if self._steer_probe % 5 == 1 or operation in ("a", "d", "s"):
            metric = f"{distance:.0f}" if distance is not None else "未知"
            point = f"{world[0]:.0f}, {world[1]:.0f}" if world else "暂不可见"
            log.info(f"追踪目标（画面 {point}，游戏距离 {metric} 米），{operation} {amount}")
        return self._move_camera_or_character(operation, amount)

    def _move_camera_or_character(self, operation, amount):
        if not self._has_focus():
            return False
        if operation == "turn":
            handler = auto.input_handler
            if handler.is_background:
                return handler.mouse_move_relative(amount, 0) is not False
            from module.automation.windows_input import WindowsInputApi
            WindowsInputApi().mouse_move_relative(amount, 0)
            return True
        return auto.press_key(operation, amount) is not False

    def return_from_jump(self):
        """仅在识别出游戏手机的专用按钮后离开二次元。"""
        def stable(landmarks, visible):
            if not landmarks <= visible:
                return False
            time.sleep(.30)
            pause_ctl.checkpoint()
            return self.observe(landmarks) == landmarks

        visible = self.observe(JUMP_HUD | JUMP_PHONE)
        if stable(JUMP_HUD, visible) and self.act(Action("back", "esc", .14)):
            time.sleep(.70)
            visible = self.observe(JUMP_PHONE)
        if stable(JUMP_PHONE, visible) and self.act(Action("click", target=JUMP_PHONE_EXIT)):
            log.info("已点击游戏手机的「离开二次元」，重新识别主线起点")

    def _toolbar_button(self, center):
        image, bounds, scale = self.frame
        x = bounds[0] + int(center * image.width / (1920 * scale))
        y = bounds[1] + int(TOOLBAR_Y * image.height / (1080 * scale))
        return (x - 10, y - 6), (x + 10, y + 6)

    def play_story(self):
        """让游戏自动播完语音和过场。仅对已识别的控件或对话选项发送输入。"""
        if self.frame is None or not self._has_focus():
            self.movie_pending = None
            return
        now = time.monotonic()
        if (close_phone := self._match(PHONE_CLOSE)) and self._match(PHONE_FINISHED):
            self.movie_present = now
            if self.movie_pending is None or self.movie_pending[0] != "close-phone":
                self.movie_pending = "close-phone", now
            elif (now - self.movie_pending[1] >= CHOICE_DELAY and "close-phone" not in self.movie_acted
                  and self._click(close_phone)):
                self.movie_acted.add("close-phone")
                log.info("短信已显示对话结束，关闭短信并继续播放剧情")
            return
        battle_off = self._match(AUTO_BATTLE_OFF)
        if battle_off:
            self.movie_pending = None
            if not self.battle_toggled and self._has_focus():
                self.battle_toggled = auto.press_key(cfg.get_game_hotkey("hotkey_auto_battle", "v")) is not False
            return
        self.battle_toggled = False

        advance = bool(self._match(CONTINUE))
        option = next((box for marker in OPTIONS if (box := self._match(marker))), None)
        if not self._match(HIDE) and not ((advance or option) and self._match(DIALOG_LOG)):
            self.movie_pending = None
            self.movie_observation = None
            if self.movie_present is not None and now - self.movie_present > 3:
                self.movie_acted.clear()
            return
        self.movie_present = now
        play_off, speed_on = dialogue_buttons(self.frame[0])
        if option is None and self._match(MEETING_SUBTITLE):
            option = self._match(MEETING_CHOICE)
        observation = (play_off, speed_on, advance, bool(option))
        if observation != self.movie_observation:
            log.info(f"剧情控件检查：自动播放关闭={play_off}，倍速开启={speed_on}，继续={advance}，选项={bool(option)}")
            self.movie_observation = observation
        candidate, target, delay = None, None, 0.7
        if speed_on and "speed" not in self.movie_acted:
            candidate, target = "speed", self._toolbar_button(SPEED_X)
        elif play_off and speed_on is False and advance and "play" not in self.movie_acted:
            candidate, target = "play", self._toolbar_button(PLAY_X)
        elif option:
            candidate, target, delay = ("option", option), option, CHOICE_DELAY
        if not candidate:
            self.movie_pending = None
            self.movie_acted = {key for key in self.movie_acted if isinstance(key, str)}
            self.action_status = "对话由游戏自动播放" if "play" in self.movie_acted else "等待可确认的剧情控件"
            return
        if self.movie_pending is None or self.movie_pending[0] != candidate:
            self.movie_pending = candidate, now
            return
        if now - self.movie_pending[1] >= delay and candidate not in self.movie_acted and self._click(target):
            self.movie_acted.add(candidate)
            self.action_status = {"speed": "已请求恢复原速", "play": "已请求启用游戏自动播放"}.get(
                candidate, "已选择画面上的对话选项")
            log.info(self.action_status)
            self.movie_pending = None


class WindowsChestDriver(WindowsRouteDriver):
    def __init__(self, controller):
        super().__init__(controller)
        self.chest_frame = None
        self.treasure_tool_box = None
        self.chest_steering = QuestSteering(max_detours=6)
        self.chest_reading_log = None
        self.chest_distance = None
        self.gate_steering = JumpGateSteering()
        self.gate_approach = JumpGateApproach()
        self.last_gate_point = None
        self.gate_exhausted = False
        self.jump_started = False
        self.jump = SideScrollSteering()
        self.jump_chest_x = None
        self.jump_approaches = 0
        self.jump_claimed = False
        self.jump_stalled = False
        self.ticker_solved = False
        self.ticker_claimed = False
        self.chord_room = False
        self.chest_submitted = False
        self.chest_receipt_clear = False
        self.entered_board = None
        self.finished_world_puzzle = None

    def ai_detour(self, frame, direction, *, check, clock):
        if direction not in ("w", "a", "s", "d") or not frame.marker:
            return False
        point, distance = frame.marker
        # 只允许在追踪点仍在可见路面前方时短走，不依靠 AI 的坐标或按键时长。
        if not (8 <= distance <= 25 and 540 <= point[0] <= 1380 and 235 <= point[1] <= 755):
            return False
        check()
        for _ in range(2):
            fresh = self.observe_chest(frame.area)
            if (fresh.scene != "field" or fresh.area != frame.area or fresh.prompt or fresh.puzzle
                    or fresh.gate_prompt or not fresh.marker or abs(fresh.marker[1] - distance) > 1
                    or any(abs(a - b) > 24 for a, b in zip(fresh.marker[0], point))):
                return False
        if not self._move_camera_or_character(direction, .24):
            return False
        until = clock() + 3
        matched = 0
        while clock() < until:
            check()
            fresh = self.observe_chest(frame.area)
            closer = (fresh.scene == "field" and fresh.area == frame.area
                      and (fresh.prompt or (fresh.marker and fresh.marker[1] < distance)))
            matched = matched + 1 if closer else 0
            if matched == 2:
                self.chest_steering = QuestSteering(max_detours=6)
                return True
            time.sleep(.25)
        return False

    def _labels(self, crop, minimum=.73):
        previous = auto.ocr_result
        try:
            with self._crop(crop):
                auto.perform_ocr()
                return [text.strip() for _, (text, confidence) in auto.ocr_result
                        if confidence >= minimum and text.strip()]
        finally:
            auto.ocr_result = previous

    def _jump_reward(self):
        labels = self._labels(CHEST_REWARD_SIDE, minimum=.69)
        loot = ("乐园纪念币", "信用点", "开拓阅历", "冒险记录", "稀薄以太", "遗失碎金")
        if any("星琼" in label for label in labels) and any(item in label for item in loot for label in labels):
            return True
        return bool(self._match(Landmark("text", "获得物品", CHEST_REWARD_POPUP)) and
                    self._match(Landmark("text", "星琼", CHEST_REWARD_POPUP, include=True)))

    def _ticker_reward(self):
        loot = Landmark("text", "怪梦积木", CHEST_REWARD_SIDE, include=True)
        popup = Landmark("text", "怪梦积木", CHEST_REWARD_POPUP, include=True)
        return bool(self._match(loot) or
                    (self._match(Landmark("text", "获得物品", CHEST_REWARD_POPUP)) and self._match(popup)))

    def _map_count(self, area):
        if not area or not (box := self._match(Landmark("text", area, MAP_AREAS))):
            return None
        image, bounds, scale = self.frame
        # 只读当前深色选中行，避免把列表中的同名地图误当成正在显示的地图。
        y = round(((box[0][1] + box[1][1]) / 2 - bounds[1]) * scale)
        if not 6 <= y < image.height - 6:
            return None
        highlight = image.crop((int(.887 * image.width), y - 6, int(.94 * image.width), y + 6))
        if highlight.convert("L").resize((1, 1)).getpixel((0, 0)) > 78:
            return None
        labels = self._labels(LOOT_COUNT, minimum=.65)
        count = parse_count(" ".join(labels))
        return ChestCount(area, *count) if count else None

    def _field_chest_frame(self):
        if self._match(STORY_HUD):
            return ChestFrame("story")
        areas = self._labels(WORLD_NAME)
        area = areas[0].lstrip("·•◆ ") if len(areas) == 1 else None
        if not area:
            return ChestFrame("field")
        if self.ticker_solved and self._nearby_interaction(("唤醒",), exact=True):
            return ChestFrame("field", area=area, reward_prompt=True)
        prompt = self._nearby_interaction(TREASURE_PROMPTS, exact=True)
        if prompt:
            return ChestFrame("field", area=area, prompt=prompt)
        if supported := self._nearby_interaction(tuple(BOARD_NAMES.values()), exact=True):
            return ChestFrame("field", area=area, puzzle=supported)
        if area == JUMP_TREASURE_AREA:
            image = self.frame[0]
            gate = downhill_jump_gate(image, self.last_gate_point)
            portal = world_jump_gate(image)
            if gate or portal or self.last_gate_point is not None:
                gate_prompt = self._nearby_interaction(JUMP_GATE_PROMPTS)
                if gate or portal or gate_prompt:
                    return ChestFrame("field", area=area, gate=gate, world_gate=portal, gate_prompt=gate_prompt,
                                      gate_exhausted=self.gate_exhausted)
        marker = chest_reading(self.frame[0], self._read_marker_distance, self.chest_distance)
        distance = marker[1] if marker else self.chest_distance
        puzzle = self._nearby_interaction(PUZZLE_PROMPTS, exact=True) if distance is not None and distance <= 6 else None
        if marker:
            (x, y), distance = marker
            marker = (round(x / 8) * 8, round(y / 8) * 8), distance
        return ChestFrame("field", area=area, marker=marker, gate_exhausted=self.gate_exhausted, puzzle=puzzle)

    def observe_chest(self, region):
        self.observe(())
        self.treasure_tool_box = None
        if self.frame is None:
            frame = ChestFrame("unknown")
        elif self.jump_claimed:
            frame = ChestFrame("jump", reward=self._jump_reward())
        elif self.ticker_claimed:
            frame = ChestFrame("ticker-reward", reward=self._ticker_reward())
        elif self.chest_submitted and self.chest_receipt_clear and self._jump_reward():
            frame = ChestFrame("chest-reward", reward=True)
        elif self._is_compass():
            frame = ChestFrame("compass")
        elif self._match(JADE_TITLE) and self._match(JADE_RESET):
            frame = ChestFrame("jade")
        elif self._match(TABLET_TITLE) and self._match(TABLET_RESET):
            frame = ChestFrame("tablet")
        elif self._match(SCAPEGOAT_TITLE) and self._match(SCAPEGOAT_RESET):
            frame = ChestFrame("scapegoat")
        elif self._match(JIGSAW_TITLE) and self._match(JIGSAW_TRAY):
            frame = ChestFrame("jigsaw")
        elif self._match(TICKER_TITLE) and self._match(TICKER_RESET):
            frame = ChestFrame("ticker")
        elif self._match(HEX_TITLE) and self._match(HEX_ROTATION):
            frame = ChestFrame("hex", puzzle=HEX_PUZZLE)
        elif self._match(ROTATE_TITLE) and self._match(JUMP_BUTTON):
            frame = ChestFrame("rotate", puzzle=ROTATE_PUZZLE)
        elif self.finished_world_puzzle != "pyxis" and self._match(PYXIS_OBJECTIVE) and self._match(FIELD):
            frame = ChestFrame("pyxis", puzzle=PYXIS_PUZZLE)
        elif self.entered_board == "tanuki" and (self._match(TANUKI_CHALLENGE) or self._match(AUTO_BATTLE_OFF)):
            frame = ChestFrame("tanuki", puzzle=TANUKI_PUZZLE)
        elif self._chord_button():
            frame = ChestFrame("chord")
        elif self.chord_room and self._match(JUMP_TITLE) and self._match(JUMP_BUTTON):
            self.jump_chest_x = side_scroll_chest(self.frame[0])
            prompt = self._nearby_interaction(TREASURE_PROMPTS, exact=True)
            command = "approach-jump-chest" if not prompt and self.jump_chest_x is not None else None
            frame = ChestFrame("jump", prompt=prompt, jump_command=command, reward=bool(prompt and self._jump_reward()))
        elif self._match(JUMP_TITLE) and self._match(JUMP_BUTTON) and self._match(JUMP_ARROW_BUTTON):
            image = self.frame[0]
            self.jump_started = self.jump_started or downhill_jump_start(image) or (
                (jump_ghost_wall(image) or jump_large_ghost(image)) and side_scroll_door(image) is not None)
            self.jump_chest_x = side_scroll_chest(image)
            prompt = self._nearby_interaction(TREASURE_PROMPTS, exact=True)
            command = None
            if prompt is None:
                if self.jump_chest_x is not None:
                    command = "approach-jump-chest"
                elif self.jump_started:
                    command = "exit-jump" if self._nearby_interaction(JUMP_EXIT_PROMPTS) else "advance-jump"
            unsupported = bool(region and region != JUMP_TREASURE_AREA) or not self.jump_started
            if not prompt and (unsupported or self.jump_stalled):
                frame = ChestFrame("manual-puzzle", puzzle=JUMP_PUZZLE)
            else:
                frame = ChestFrame("jump", prompt=prompt, jump_command=command,
                                   reward=bool(prompt and self._jump_reward()))
        elif self._match(FIELD):
            frame = self._field_chest_frame()
        elif self._match(NAVIGATION):
            if self._match(STAR_MAP):
                frame = ChestFrame("map", count=self._map_count(region))
            elif self._match(TREASURE_DETAIL):
                status = "trackable" if self._match(TRACK_TREASURE) else "tracking" if self._match(STOP_TRACK_TREASURE) else None
                frame = ChestFrame("treasure-map", tool=status)
            else:
                frame = ChestFrame("story")
        elif self._match(BAG):
            if self._match(CONSUMABLES):
                if self._match(TREASURE_TOOL):
                    tool = "ready" if self._match(USE_TOOL) else "selected"
                else:
                    self.treasure_tool_box = treasure_tool_box(self.frame[0])
                    tool = "available" if self.treasure_tool_box else None
                frame = ChestFrame("consumables", tool=tool)
            else:
                frame = ChestFrame("bag")
        elif self._match(TRACKED):
            frame = self._field_chest_frame()
        elif self._match(TRACKING_CONFIRM) and is_tracking_teleport(" ".join(self._labels(TRACKING_BODY))):
            frame = ChestFrame("teleport-confirm")
        else:
            titles = set(self._labels(PUZZLE_HEADER)).intersection(PUZZLE_PROMPTS)
            frame = ChestFrame("manual-puzzle", puzzle=titles.pop()) if len(titles) == 1 else ChestFrame("unknown")
        self.chest_frame = frame
        return frame

    def _is_compass(self):
        return self._match(COMPASS_TITLE) and self._match(COMPASS_SWITCH) and self._match(COMPASS_ROTATE)

    def _observe_compass(self):
        self.observe(())
        if self._is_compass():
            return read_compass(self.frame[0])
        if self._match(FIELD):
            return "field"
        return None

    def _act_compass(self, action, expected):
        if self._observe_compass() != expected:
            return False
        x = .817 if action == "switch" else .922
        return self._click(self._relative_box(x - .009, .817, .018, .027))

    def solve_compass(self, *, check, clock):
        return run_compass(self._observe_compass, self._act_compass, check=check, clock=clock)

    def _observe_jade(self):
        self.observe(())
        if self._match(JADE_TITLE) and self._match(JADE_RESET):
            return read_jade(self.frame[0])
        if self._match(FIELD):
            return "field"
        return None

    def _select_jade(self, expected, axis):
        fresh = self._observe_jade()
        if fresh != expected:
            return False
        x, y = fresh.centers[axis]
        return self._click(self._relative_box(x-.008, y-.012, .016, .024))

    def _turn_jade(self, expected, direction):
        if self._observe_jade() != expected or not self._has_focus():
            return False
        return auto.press_key("d" if direction == 1 else "a", .12) is not False

    def solve_jade(self, *, check, clock):
        return run_jade(self._observe_jade, self._select_jade, self._turn_jade, check=check, clock=clock)

    def _observe_board(self, title, reset, read):
        self.observe(())
        if self._match(title) and self._match(reset):
            return read(self.frame[0])
        if self._match(FIELD):
            return "field"
        return None

    def _observe_tablet(self):
        return self._observe_board(TABLET_TITLE, TABLET_RESET, read_tablet)

    def _drag_tablet(self, layout, target, current, start, end):
        fresh = self._observe_tablet()
        if not isinstance(fresh, Tablet) or (fresh.layout, fresh.target, fresh.current) != (layout, target, current):
            return False
        if not self._has_focus():
            return False
        origin = self._relative_box(*start, 0, 0)[0]
        destination = self._relative_box(*end, 0, 0)[0]
        pause_ctl.check_stop()
        return self._has_focus() and auto.mouse_drag(*origin, *destination, .48) is not False

    def _observe_scapegoat(self):
        return self._observe_board(SCAPEGOAT_TITLE, SCAPEGOAT_RESET, read_scapegoat)

    def _move_scapegoat(self, expected, key):
        if self._observe_scapegoat() != expected or not self._has_focus():
            return False
        return auto.press_key(key, .10) is not False

    def _observe_jigsaw(self):
        return self._observe_board(JIGSAW_TITLE, JIGSAW_TRAY, read_jigsaw)

    def _act_jigsaw(self, expected, index, action):
        fresh = self._observe_jigsaw()
        if not isinstance(fresh, Jigsaw) or (fresh.tray, fresh.holes) != (expected.tray, expected.holes):
            return False
        artwork_change = sum(abs(a - b) for a, b in zip(fresh.artwork[index], expected.artwork[index]))
        if artwork_change > 104 or not self._has_focus():
            return False
        x, y = fresh.point(SLOTS[index])
        if action == "rotate":
            return self._click(self._relative_box(x - .003, y - .004, .006, .008))
        origin = self._relative_box(*fresh.point(TRAY[index], tray=True), 0, 0)[0]
        destination = self._relative_box(x, y, 0, 0)[0]
        pause_ctl.check_stop()
        return self._has_focus() and auto.mouse_drag(*origin, *destination, .48) is not False

    def _observe_ticker(self):
        return self._observe_board(TICKER_TITLE, TICKER_RESET, read_ticker)

    def _observe_hex(self):
        self.observe(())
        if self._match(HEX_TITLE) and self._match(HEX_ROTATION):
            return read_hex(self.frame[0])
        if self._match(FIELD) and self._nearby_interaction(TREASURE_PROMPTS, exact=True):
            return "reward"
        return None

    def _turn_hex(self, expected):
        if self._observe_hex() != expected or not self._has_focus():
            return False
        return self.act(Action("puzzle-key", "d", .12))

    def _observe_world_puzzle(self, board):
        self.observe(())
        if board == "rotate" and self._match(ROTATE_TITLE) and self._match(JUMP_BUTTON):
            if self._nearby_interaction(("回收颜料", "回收染料"), exact=True):
                return "pigment"
        if board == "pyxis" and self._match(PYXIS_OBJECTIVE) and self._match(FIELD):
            if self._nearby_interaction(("启动激发器", "启动击发器", "发射"), exact=True):
                return "fire"
        if board == "tanuki":
            if self._match(AUTO_BATTLE_OFF):
                return "battle"
            if self._match(TANUKI_CHALLENGE) and self._nearby_interaction(("捕捉狸猫", "挑战狸猫"), exact=True):
                return "tanuki"
        if self._match(FIELD) and self._nearby_interaction(TREASURE_PROMPTS, exact=True):
            return "chest"
        return None

    def _solve_world_puzzle(self, board, *, check, clock):
        deadline = clock() + 8
        submitted = set()
        previous = None
        while clock() < deadline:
            check()
            reading = self._observe_world_puzzle(board)
            if reading and reading == previous and reading not in submitted:
                if reading == "chest" and submitted:
                    self.finished_world_puzzle = board
                    self.entered_board = None
                    return True
                if reading != "chest" and self._observe_world_puzzle(board) == reading and self._has_focus():
                    key = cfg.get_game_hotkey("hotkey_auto_battle", "v") if reading == "battle" else "f"
                    if self.act(Action("puzzle-key", key, .12)):
                        submitted.add(reading)
                        deadline = clock() + (110 if reading == "battle" else 15)
                        previous = None
                        time.sleep(.4)
                        continue
            previous = reading
            time.sleep(.25)
        return False

    def _drag_ticker(self, expected, start, end):
        if self._observe_ticker() != expected or not self._has_focus():
            return False
        origin = self._relative_box(start[0] / 850, start[1] / 478, 0, 0)[0]
        destination = self._relative_box(end[0] / 850, end[1] / 478, 0, 0)[0]
        pause_ctl.check_stop()
        return self._has_focus() and auto.mouse_drag(*origin, *destination, .52) is not False

    def _chord_button(self):
        label = self._match(CHORD_SCORE)
        if not label:
            return None
        image, bounds, scale = self.frame
        center = ((label[0][1] + label[1][1]) / 2 - bounds[1]) * scale / image.height
        # 已收录的乐谱每行都有自己的按钮。只读该乐谱所在的行。
        top, bottom = max(0, center - .025), min(1, center + .075)
        return self._match(Landmark("text", CHORD_PLAY, (.52, top, .47, bottom - top)))

    def _solve_chord(self, *, check, clock):
        check()
        self.observe(())
        if not self._click(self._chord_button()):
            return False
        until = clock() + 10
        count = 0
        while clock() < until:
            check()
            self.observe(())
            if self._match(JUMP_TITLE) and self._match(JUMP_BUTTON) and (
                    self._nearby_interaction(TREASURE_PROMPTS, exact=True) or side_scroll_chest(self.frame[0]) is not None):
                count += 1
                if count == 2:
                    self.chord_room = True
                    return True
            else:
                count = 0
            time.sleep(.25)
        return False

    def solve_board(self, board, *, check, clock):
        if board == "compass":
            return self.solve_compass(check=check, clock=clock)
        if board == "jade":
            return self.solve_jade(check=check, clock=clock)
        if board == "tablet":
            return run_tablet(self._observe_tablet, self._drag_tablet, check=check, clock=clock)
        if board == "scapegoat":
            return run_scapegoat(self._observe_scapegoat, self._move_scapegoat, check=check, clock=clock)
        if board == "jigsaw":
            return run_jigsaw(self._observe_jigsaw, self._act_jigsaw, check=check, clock=clock)
        if board == "ticker":
            self.ticker_solved = run_ticker(self._observe_ticker, self._drag_ticker, check=check, clock=clock)
            return self.ticker_solved
        if board == "chord":
            return self._solve_chord(check=check, clock=clock)
        if board == "hex":
            return run_hex(self._observe_hex, self._turn_hex, check=check, clock=clock)
        if board in ("rotate", "tanuki", "pyxis"):
            return self._solve_world_puzzle(board, check=check, clock=clock)
        return False

    def _relative_box(self, x, y, width, height):
        image, bounds, scale = self.frame
        def point(px, py):
            return bounds[0] + round(px * image.width / scale), bounds[1] + round(py * image.height / scale)
        return point(x, y), point(x + width, y + height)

    def act_chest(self, command):
        if not self._has_focus() or self.frame is None:
            return False
        scene = self.chest_frame.scene
        if command in ("close-map", "close-marker-map") and scene in ("map", "treasure-map"):
            return auto.press_key("esc", .14) is not False
        if command == "close-bag" and scene in ("bag", "consumables"):
            return auto.press_key("esc", .14) is not False
        if command == "open-map" and scene == "field":
            return self.act(Action("navigate", "m"))
        if command == "open-bag" and scene == "field":
            return self.act(Action("navigate", "b"))
        if command == "consumables" and scene == "bag":
            return self._click(self._relative_box(.497, .045, .018, .031))
        if command == "select-tool" and scene == "consumables" and self.treasure_tool_box:
            return self._click(self._relative_box(*self.treasure_tool_box))
        if command in ("reset-tool-list", "scroll-tool") and scene == "consumables":
            if not auto.move_mouse((.36, .48)) or not self._has_focus():
                return False
            direction = 32 if command == "reset-tool-list" else -3
            return auto.mouse_scroll(1, direction=direction) is not False
        if command == "use-tool" and scene == "consumables" and self.chest_frame.tool == "ready":
            return self._click(self._match(USE_TOOL))
        if command == "track" and scene == "treasure-map":
            return self._click(self._match(TRACK_TREASURE))
        if command == "teleport" and scene == "teleport-confirm":
            self.chest_distance = None
            self.gate_steering = JumpGateSteering()
            self.gate_approach = JumpGateApproach()
            self.last_gate_point = None
            self.gate_exhausted = False
            return self._click(self._match(TRACKING_CONFIRM))
        if command == "open-chest" and scene == "field" and self.chest_frame.prompt:
            self.chest_receipt_clear = not self._jump_reward()
            self.chest_submitted = self.act(Action("interact"))
            return self.chest_submitted
        if command == "claim-ticker" and scene == "field" and self.chest_frame.reward_prompt and not self._ticker_reward():
            self.ticker_claimed = self.act(Action("interact"))
            return self.ticker_claimed
        if command in BOARD_ENTRANCES and scene == "field" and self.chest_frame.puzzle == BOARD_ENTRANCES[command]:
            sent = self.act(Action("interact"))
            if sent:
                self.entered_board = command.removeprefix("enter-")
            return sent
        if command == "enter-jump" and scene == "field" and self.chest_frame.gate_prompt:
            self.chest_distance = None
            return self.act(Action("interact"))
        if command == "exit-jump" and scene == "jump" and self.chest_frame.jump_command == command:
            self.chest_distance = None
            return auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .13) is not False
        if command == "open-jump-chest" and scene == "jump" and self.chest_frame.prompt and not self.chest_frame.reward:
            key = cfg.get_game_hotkey("hotkey_interact", "f")
            self.jump_claimed = auto.press_key(key, .13) is not False
            return self.jump_claimed
        if command == "approach-jump-chest" and scene == "jump" and self.chest_frame.jump_command == command:
            if self.jump_chest_x is None or self.jump_approaches >= 8:
                self.jump_stalled = self.jump_approaches >= 8
                return False
            offset = self.jump_chest_x - .428
            self.jump_approaches += 1
            return self._move_camera_or_character("a" if offset < 0 else "d", min(.58, max(.18, 3.2 * abs(offset))))
        if command == "advance-jump" and scene == "jump" and self.chest_frame.jump_command == command:
            image = self.frame[0]
            move = self.jump.choose(jump_landscape(image), wall=jump_ghost_wall(image),
                                    large_ghost=jump_large_ghost(image))
            if move is None:
                self.jump_stalled = True
                return False
            log.info(f"二次元 JUMP 走位 {self.jump.steps}：{move}，连续未移动 {self.jump.stalled} 次")
            if move == "walk":
                return self._move_camera_or_character("d", .95)
            jump_box = self._relative_box(.878, .701, .032, .034)
            if move in ("shoot", "air-shot"):
                # 横版关卡的右键是射箭，左键是跳跃。仅在已识别的射箭控件内取点。
                from pyautogui import click

                if move == "air-shot" and not self._click(jump_box):
                    return False
                if not self._has_focus():
                    return False
                pause_ctl.check_stop()
                box = self._relative_box(.791, .777, .022, .040)
                x, y = auto.calculate_click_position(box, (random.randint(-4, 4), random.randint(-3, 3)))
                click(x, y, button="right")
                return True
            if not self._click(jump_box) or not self._has_focus() or auto.press_key_down("d") is False:
                return False
            try:
                for _ in range(2 if move == "leap" else 0):
                    time.sleep(.15)
                    if not self._click(jump_box):
                        return False
                time.sleep(.50 if move == "leap" else .36)
                return True
            finally:
                auto.press_key_up("d")
        if command == "approach-jump" and scene == "field":
            gate, portal = self.chest_frame.gate, self.chest_frame.world_gate
            if gate:
                self.last_gate_point = gate[0]
            if self.gate_approach.moves >= 18:
                self.gate_exhausted = True
                return False
            if step := self.gate_approach.choose(portal, gate):
                self.gate_steering = JumpGateSteering()
                log.info(f"入口机关位置 {portal or gate[0]}，动作 {step[0]} {step[1]}")
                return self._move_camera_or_character(*step)
            if not gate:
                return False
            point, heading = gate
            step = self.gate_steering.choose(point, heading)
            if step is None:
                self.gate_exhausted = True
                return False
            log.info(f"走向二次元入口，小地图位置 {point}，动作 {step[0]} {step[1]}")
            return self._move_camera_or_character(*step)
        if command == "move" and scene == "field" and self.chest_frame.marker:
            point, distance = self.chest_frame.marker
            self.chest_distance = distance
            step = self.chest_steering.choose(point, distance, "d")
            if step is None:
                return False
            reading = (point, distance, step[0])
            if reading != self.chest_reading_log:
                log.info(f"寻宝标记距角色 {distance} 米，位置 {point}，动作 {step[0]} {step[1]}")
                self.chest_reading_log = reading
            return self._move_camera_or_character(*step)
        return False


def _puzzle_routes(directory, puzzle, area):
    for path in sorted(directory.glob("*.json")):
        try:
            route = load_route(path, "chest")
        except (OSError, ValueError) as error:
            log.warning(f"已跳过无效的机关路线 {path.name}：{error}")
            continue
        if route.puzzle == puzzle and (not route.area or route.area == area):
            yield route


def _ask_chest_ai(driver, settings, fallback, progress, *, expected=None, allow_move=False):
    if not isinstance(settings, dict) or settings.get("enabled") is not True:
        return None
    try:
        endpoint = endpoint_url(settings.get("endpoint"))
        model = settings.get("model", "").strip()
        key = unprotect_key(settings.get("key"), endpoint)
        if not model or not key:
            raise ValueError("empty vision configuration")
    except (ValueError, OSError, TypeError, AttributeError, RuntimeError):
        progress(ai_status="configuration")
        return None
    pause_ctl.checkpoint()
    frame = driver.observe_chest(expected.area if expected else fallback.get("area"))
    if driver.frame is None or frame.scene not in (*BOARD_NAMES, "field", "jump", "map", "treasure-map", "manual-puzzle"):
        progress(ai_status="no_frame")
        return None
    if expected and (frame.scene != "field" or frame.area != expected.area or not frame.marker):
        progress(ai_status="no_frame")
        return None
    progress(ai_status="waiting")
    status, advice = ask_vision(endpoint, key, model, driver.frame[0], fallback,
                                allow_move=allow_move, check=pause_ctl.checkpoint)
    progress(ai_status=status, ai_steps=list(advice.steps) if advice else [])
    return advice


def run(mode, run_session):
    route_dir = Path(data_dir()) / "field_routes"
    path = route_dir / f"{mode}.json"
    if mode == "story" and not path.exists():
        path = Path("assets/field_routes/story.json")
    try:
        route = None if mode == "chest" and not path.exists() else load_route(path, mode)
    except (OSError, ValueError) as error:
        message = f"无法读取跑图路线 {path}：{error}"
        log.warning(message)
        run_session.note(reason="field_route_invalid", error=message)
        return False

    if not game.ensure_game_ready():
        run_session.note(reason="field_route_game_not_ready", error="请打开游戏并保留前台游戏窗口")
        return False
    controller = game.get_game_controller()
    if not controller.switch_to_game(force=True):
        run_session.note(reason="field_route_game_not_ready", error="无法切换到前台游戏窗口")
        return False
    active_clock = lambda: time.monotonic() - pause_ctl.paused_seconds
    pause_time = lambda: pause_ctl.paused_seconds
    field_route = {}
    settings = cfg.get_value(CONFIG_KEY) if mode == "chest" else None
    consulted = False

    def progress(**fields):
        if any(field_route.get(key) != value for key, value in fields.items()):
            field_route.update(fields)
            run_session.update_record(field_route=field_route.copy())

    if route is None:
        progress(kind="hunt", route="跑图寻宝", phase="locate")
        driver = WindowsChestDriver(controller)
        def consult(frame):
            nonlocal consulted
            if consulted or not isinstance(settings, dict) or settings.get("enabled") is not True:
                return False
            consulted = True
            can_move = settings.get("allow_move") is True
            advice = _ask_chest_ai(driver, settings,
                                   {"area": frame.area, "problem": "寻宝标记走位停滞", "distance": frame.marker[1]},
                                   progress, expected=frame, allow_move=can_move)
            if advice and advice.move:
                progress(ai_status="checking_move")
                moved = driver.ai_detour(frame, advice.move, check=pause_ctl.checkpoint, clock=active_clock)
                progress(ai_status="resumed" if moved else "move_unverified")
                return moved
            return False

        hunt = run_hunt(driver, check=pause_ctl.checkpoint, report=log.info, clock=active_clock,
                        pause_time=pause_time, progress=progress, detour=consult)
        if hunt.manual_puzzle:
            progress(phase="puzzle", puzzle=hunt.manual_puzzle)
            area = hunt.before.area if hunt.before else None
            route = select_puzzle_route(_puzzle_routes(route_dir / "puzzles", hunt.manual_puzzle, area), driver,
                                        check=pause_ctl.checkpoint, clock=active_clock, pause_time=pause_time)
        if route is None:
            if not hunt.ok and not consulted:
                _ask_chest_ai(driver, settings,
                              {"area": hunt.before.area if hunt.before else field_route.get("area"),
                               "puzzle": hunt.manual_puzzle or field_route.get("puzzle"), "problem": hunt.message},
                              progress)
            if hunt.ok:
                log.info(hunt.message)
            else:
                log.warning(hunt.message)
                run_session.note(reason="field_chest_manual_puzzle" if hunt.manual_puzzle else "field_chest_unverified",
                                 error=hunt.message)
            progress(confirmed=int(bool(hunt.receipt in ("jump_reward", "chest_reward") or (
                         hunt.after and hunt.before and hunt.after.confirms(hunt.before)))),
                     after=hunt.after.opened if hunt.after else None, receipt=hunt.receipt, message=hunt.message,
                     manual_puzzle=hunt.manual_puzzle)
            return hunt.ok
    field_route.clear()
    progress(kind="route", route=route.title, anchor=route.anchor, puzzle=route.puzzle, confirmed=0, total=len(route.steps))
    driver = WindowsRouteDriver(controller)
    if mode == "story":
        driver.return_from_jump()
    result = run_route(
        route, driver, check=pause_ctl.checkpoint, report=log.info,
        clock=active_clock, pause_time=pause_time,
        progress=lambda completed, action: progress(confirmed=completed, action=action),
    )
    if result.ok:
        log.info(result.message)
    else:
        log.warning(f"{result.message} {driver.diagnostic()}")
        run_session.note(reason="field_route_checkpoint_unverified", error=result.message)
    progress(confirmed=result.completed, message=result.message)
    if mode == "chest" and not result.ok and not consulted:
        _ask_chest_ai(WindowsChestDriver(controller), settings,
                      {"area": route.area, "puzzle": route.puzzle, "problem": result.message}, progress)
    return result.ok
