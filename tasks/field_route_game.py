"""PC 本地游戏的主线观影和宝箱路线执行入口。"""

from contextlib import contextmanager
from pathlib import Path
import random
import time

import win32gui

from module.automation import auto
from module.automation.automation import screenshot_retry_timeout
from module.config import cfg
from module.logger import log
from tasks import game
from tasks.field_chests import ChestCount, ChestFrame, is_tracking_teleport, parse_count, run_hunt
from tasks.field_route_vision import (
    PLAY_X, SPEED_X, TOOLBAR_Y, JumpGateApproach, JumpGateSteering, QuestSteering, chest_reading, dialogue_buttons,
    SideScrollSteering, distance_label, downhill_jump_gate, downhill_jump_start, fraction_label, jump_ghost_wall,
    jump_landscape, jump_large_ghost, quest_reading, side_scroll_chest, side_scroll_door, world_jump_gate,
)
from tasks.field_routes import Action, Landmark, load_route, run_route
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
        if action.kind == "watch":
            return True
        if action.kind == "click":
            return action.target is not None and self._click(self._match(action.target))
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
        prompt = self._nearby_interaction(TREASURE_PROMPTS, exact=True)
        if prompt:
            return ChestFrame("field", area=area, prompt=prompt)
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
        if marker:
            (x, y), distance = marker
            marker = (round(x / 8) * 8, round(y / 8) * 8), distance
        return ChestFrame("field", area=area, marker=marker, gate_exhausted=self.gate_exhausted)

    def observe_chest(self, region):
        self.observe(())
        if self.frame is None:
            frame = ChestFrame("unknown")
        elif self.jump_claimed:
            frame = ChestFrame("jump", reward=self._jump_reward())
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
                tool = "ready" if self._match(TREASURE_TOOL) and self._match(USE_TOOL) else None
                frame = ChestFrame("consumables", tool=tool)
            else:
                frame = ChestFrame("bag")
        elif self._match(TRACKED):
            frame = self._field_chest_frame()
        elif self._match(TRACKING_CONFIRM) and is_tracking_teleport(" ".join(self._labels(TRACKING_BODY))):
            frame = ChestFrame("teleport-confirm")
        else:
            frame = ChestFrame("unknown")
        self.chest_frame = frame
        return frame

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
            return self.act(Action("interact"))
        if command == "enter-jump" and scene == "field" and self.chest_frame.gate_prompt:
            self.chest_distance = None
            entered = self.act(Action("interact"))
            self.jump_started = entered or self.jump_started
            return entered
        if command == "exit-jump" and scene == "jump" and self.chest_frame.jump_command == command:
            self.chest_distance = None
            return auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .13) is not False
        if command == "open-jump-chest" and scene == "jump" and self.chest_frame.prompt and not self.chest_frame.reward:
            key = cfg.get_game_hotkey("hotkey_interact", "f")
            self.jump_claimed = auto.press_key(key, .13) is not False
            return self.jump_claimed
        if command == "approach-jump-chest" and scene == "jump" and self.chest_frame.jump_command == command:
            if self.jump_chest_x is None or self.jump_approaches >= 8:
                return False
            offset = self.jump_chest_x - .428
            self.jump_approaches += 1
            return self._move_camera_or_character("a" if offset < 0 else "d", min(.58, max(.18, 3.2 * abs(offset))))
        if command == "advance-jump" and scene == "jump" and self.chest_frame.jump_command == command:
            image = self.frame[0]
            move = self.jump.choose(jump_landscape(image), wall=jump_ghost_wall(image),
                                    large_ghost=jump_large_ghost(image))
            if move is None:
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


def run(mode, run_session):
    path = Path(data_dir()) / "field_routes" / f"{mode}.json"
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
    if route is None:
        driver = WindowsChestDriver(controller)
        hunt = run_hunt(driver, check=pause_ctl.checkpoint, report=log.info, clock=active_clock, pause_time=pause_time)
        if hunt.ok:
            log.info(hunt.message)
        else:
            log.warning(hunt.message)
            run_session.note(reason="field_chest_unverified", error=hunt.message)
        run_session.update_record(field_route={
            "route": "跑图寻宝",
            "confirmed": int(bool(hunt.receipt or (hunt.after and hunt.before and hunt.after.confirms(hunt.before)))),
            "area": hunt.before.area if hunt.before else None,
            "before": hunt.before.opened if hunt.before else None,
            "after": hunt.after.opened if hunt.after else None,
            "total": hunt.before.total if hunt.before else None,
            "receipt": hunt.receipt,
        })
        return hunt.ok
    driver = WindowsRouteDriver(controller)
    if mode == "story":
        driver.return_from_jump()
    result = run_route(
        route, driver, check=pause_ctl.checkpoint, report=log.info,
        clock=active_clock, pause_time=pause_time,
    )
    if result.ok:
        log.info(result.message)
    else:
        log.warning(f"{result.message} {driver.diagnostic()}")
        run_session.note(reason="field_route_checkpoint_unverified", error=result.message)
    run_session.update_record(field_route={"route": route.title, "confirmed": result.completed, "total": len(route.steps)})
    return result.ok
