"""PC 本地游戏的主线观影和宝箱路线执行入口。"""

from collections import Counter
from contextlib import contextmanager
from pathlib import Path
import random
import time

import win32gui

from module.automation import auto
from module.automation.automation import screenshot_retry_timeout
from module.automation.screenshot import Screenshot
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
    PLAY_X, SPEED_X, TERRACE_PLAYER_X, TOOLBAR_Y, JumpGateApproach, JumpGateSteering, QuestSteering, chest_reading, dialogue_buttons,
    SideScrollSteering, TerraceBounceTracker, distance_label, downhill_jump_gate, downhill_jump_start,
    fraction_label, interaction_row, jump_gate_prompt_row, jump_ghost_wall,
    jump_landscape, jump_large_ghost, minimap_quest_reading, minimap_search_area, phone_reply_row, quest_reading,
    side_scroll_chest,
    side_scroll_door, story_exit_gate, story_jump_gate, terrace_air_wall, terrace_arc_base, terrace_arc_surface,
    terrace_deck_marker,
    terrace_deck_pickup,
    terrace_exit_wall, terrace_jump_base, terrace_jump_wall, terrace_orb_lift, terrace_orb_platform, terrace_orb_wall,
    terrace_portal, terrace_return_console, terrace_return_exit, terrace_return_takeoff, terrace_return_track,
    terrace_roof_channel, terrace_roof_pipe,
    terrace_spring_course,
    terrace_shaft_bounce_peak, terrace_shaft_crown, terrace_shaft_entry, terrace_shaft_fork, terrace_shaft_ice,
    terrace_shaft_platform, terrace_shaft_portal,
    terrace_spring_wall, terrace_upgrade_gate,
    terrace_upgrade_portal, terrace_window_order, TERRACE_WINDOW_BOTTOM, TERRACE_WINDOW_TOP_LEFT, treasure_tool_box,
    world_jump_gate,
)
from tasks.field_routes import (
    Action, FIELD_REPORT_PHONE_SCENE, Landmark, TERRACE_RETURN_SCENE, load_route, run_route, select_puzzle_route,
)
from utils.autoplot_config import Crop, Img, Threshold
from utils.game_key_templates import key_prompt_path
from utils.paths import data_dir, error_screenshots_dir
from utils.pause import RunStopRequested, pause_ctl


FIELD = Landmark("image", "./assets/images/screen/main.png", (0, 0.025, 0.067, 0.095), threshold=0.83)
TRACKED = Landmark("text", "前往任务目标", (0.036, 0.319, 0.12, 0.084), include=True)
CONTINUE = Landmark("image", Img.CONTINUE, Crop.DIALOG_CONTINUE, threshold=Threshold.CONTINUE_MATCH)
HIDE = Landmark("image", Img.HIDE, (0.929, 0.036, 0.038, 0.039), threshold=Threshold.HIDE_MATCH)
DIALOG_LOG = Landmark("image", Img.START[0], (0.025, 0.026, 0.093, 0.058), threshold=Threshold.START_MATCH)
OPTIONS = tuple(Landmark("image", image, (0.663, 0.405, 0.094, 0.406),
                         threshold=Threshold.DIALOG_OPTION_MATCH) for image in (Img.SELECT, Img.MESSAGE, Img.EXIT))
MEETING_CHOICE = Landmark("text", ("你说什么", "我可不是领航员"), (0.681, 0.54, 0.255, 0.20), include=True)
MEETING_SUBTITLE = Landmark("text", "维持车上秩序", (0.15, 0.79, 0.70, 0.056), include=True)
AUTO_BATTLE_OFF = Landmark("image", Img.NOT_AUTO, Crop.NOT_AUTO, threshold=Threshold.NOT_AUTO_MATCH)
PHONE_CLOSE = Landmark("image", Img.CLOSE_PHONE, Crop.CLOSE_PHONE, threshold=Threshold.CLOSE_PHONE_MATCH)
PHONE_FINISHED = Landmark("text", "对话结束", (.682, .762, .133, .071))
PHONE_THREAD = Landmark("text", "星穹列车一家人", (.588, .197, .194, .056))
FIELD_REPORT_LINK = Landmark("text", "倒悬餐厅的位置", (.665, .52, .245, .31), include=True)
FIELD_REPORT_TAIL = Landmark("text", "赶来和我会面", (.662, .55, .24, .282), include=True)
CHOICE_DELAY = 1.3
PROMPT_CROP = (.57, .49, .26, .25)
GATE_PROMPT_CROP = (.565, .438, .30, .31)
DISTANCE_LABEL_CROP = (.151, .10, .698, .765)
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
TERRACE_DASH_BUTTON = Landmark("text", "冲刺", (.759, .821, .086, .065))
JUMP_HUD = frozenset((JUMP_TITLE, JUMP_BUTTON, JUMP_ARROW_BUTTON))
JUMP_RETURN_PROMPTS = ("离开二次元", "退出二次元", "返回三次元")
JUMP_EXIT_PROMPTS = JUMP_RETURN_PROMPTS + ("离开", "出去")
TERRACE_PORTAL_PROMPTS = ("传送",)
TERRACE_RETURN_CONSOLE_PROMPT = ("进入视窗操作",)
TERRACE_RETURN_TREASURE_PROMPT = ("普通战利品", "普通的战利品")
TERRACE_RETURN_EXIT_PROMPT = JUMP_EXIT_PROMPTS + TERRACE_PORTAL_PROMPTS
TERRACE_RETURN_OBJECTIVE = Landmark("text", "离开酒店露台", (.028, .132, .15, .044), include=True)
TERRACE_WINDOW_INSTRUCTION = Landmark("text", "拖拽窗体以交换视窗", (.34, .86, .33, .061), include=True)
TERRACE_WINDOW_BACK = Landmark("text", "返回", (.879, .887, .084, .045))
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
        self.field_report_scrolls = 0
        self.field_report_active = False
        self.battle_toggled = False
        self.capture_status = "尚未获取画面"
        self.steering = None
        self.steer_action = None
        self.action_status = ""
        self._steer_probe = 0
        self.nearby_prompt = ()
        self.exit_marker_pending = None
        self.exit_gate_pending = None
        self.search_area_steering = None
        self.search_area_pending = None
        self.terrace_return_steps = 0
        self.terrace_return_prompt = ()
        self.terrace_return_pending_prompt = None
        self.terrace_return_sent = set()
        self.terrace_return_window_pending = None
        self.terrace_return_window_dragged = False
        self.terrace_return_window_saved = False
        self.terrace_return_takeoff_pending = None
        self.terrace_return_distance_before_walk = None
        self.terrace_return_aligns = 0
        self.terrace_return_launches = 0
        self.terrace_return_exit_pending = None
        self.terrace_return_exit_pipe = None
        self.terrace_return_exit_last_distance = None
        self.terrace_return_exit_walks = 0
        self.spoken_to = set()
        self.scrolled_to = set()
        self.interaction_pending = None
        self.entrance_attempts = 0
        self.entrance_retry_at = 0.0
        self.terrace_walks = 0
        self.terrace_dashes = 0
        self.terrace_dash_wall = None
        self.terrace_base = None
        self.terrace_leaps = 0
        self.terrace_spring_actions = 0
        self.terrace_spring_attempt = None
        self.terrace_spring_started = False
        self.terrace_spring_dashes = 0
        self.terrace_wall_jumps = 0
        self.terrace_roof_dashes = 0
        self.terrace_arc_attempts = 0
        self.terrace_arc_steps = 0
        self.terrace_exit_approaches = 0
        self.terrace_exit_edge = None
        self.terrace_exit_jumps = 0
        self.terrace_orb_moves = 0
        self.terrace_orb_last = None
        self.terrace_orb_wall_pending = None
        self.terrace_orb_wall_attempt = None
        self.terrace_orb_wall_dashes = 0
        self.terrace_lift_walks = 0
        self.terrace_lift_launches = 0
        self.terrace_portal_pending = None
        self.terrace_portal_stalls = None
        self.terrace_portal_walks = 0
        self.terrace_portal_interacted = False
        self.terrace_deck_pending = None
        self.terrace_deck_last = None
        self.terrace_deck_moves = 0
        self.terrace_pickup_pending = None
        self.terrace_pickup_last = None
        self.terrace_pickup_walks = 0
        self.terrace_pickup_jumps = 0
        self.terrace_upgrade_pending = None
        self.terrace_upgrade_aligns = 0
        self.terrace_upgrade_dashes = 0
        self.terrace_upgrade_portal_pending = None
        self.terrace_upgrade_portal_interacted = False
        self.terrace_shaft_pending = None
        self.terrace_shaft_aligns = 0
        self.terrace_shaft_launches = 0
        self.terrace_shaft_platform_pending = None
        self.terrace_shaft_platform_aligns = 0
        self.terrace_shaft_platform_launches = 0
        self.terrace_shaft_boost_aligns = 0
        self.terrace_shaft_boost_launches = 0
        self.terrace_shaft_fork_pending = None
        self.terrace_shaft_fork_launches = 0
        self.terrace_shaft_crown_pending = None
        self.terrace_shaft_crown_launches = set()
        self.terrace_shaft_ice_pending = None
        self.terrace_shaft_ice_aligns = 0
        self.terrace_shaft_ice_launches = 0
        self.terrace_shaft_portal_pending = None
        self.terrace_shaft_portal_interacted = False
        self.terrace_roof_pipe_pending = None
        self.terrace_roof_pipe_attempt = None
        self.terrace_roof_pipe_moves = 0
        self.terrace_roof_exit_attempts = 0
        self.terrace_roof_exit_retry_at = 0.0
        self.terrace_bounce_approaches = 0
        self.terrace_spring_returns = 0
        self.terrace_return_probe = None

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

    def _labels(self, crop, minimum=.73):
        previous = auto.ocr_result
        try:
            with self._crop(crop):
                auto.perform_ocr()
                return [text.strip() for _, (text, confidence) in auto.ocr_result
                        if confidence >= minimum and text.strip()]
        finally:
            auto.ocr_result = previous

    def _match(self, landmark):
        if landmark not in self.matches:
            if self.frame is None:
                return None
            if landmark == TERRACE_RETURN_SCENE:
                in_course = all(self._match(mark) for mark in (JUMP_TITLE, TERRACE_RETURN_OBJECTIVE, JUMP_BUTTON))
                self.matches[landmark] = (self._relative_box(0, 0, 1, 1)
                                          if in_course or self._terrace_return_board() else None)
                return self.matches[landmark]
            if landmark == FIELD_REPORT_PHONE_SCENE:
                message = self._match(FIELD_REPORT_LINK) or self._match(FIELD_REPORT_TAIL)
                self.matches[landmark] = message if message and self._match(PHONE_CLOSE) else None
                return self.matches[landmark]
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

    def _capture_route_frame(self):
        self.frame = None
        self.matches.clear()
        self.ocr_by_crop.clear()
        if not self._has_focus():
            self.capture_status = "游戏窗口不在前台"
            self.movie_pending = None
            self.interaction_pending = self.exit_marker_pending = self.exit_gate_pending = None
            return False
        try:
            with screenshot_retry_timeout(1):
                self.frame = auto.take_screenshot()
        except RuntimeError as error:
            self.capture_status = "暂时无法读取游戏画面"
            log.debug(f"暂时无法读取跑图画面，等待重试：{error}")
            self.movie_pending = None
            self.interaction_pending = self.exit_marker_pending = self.exit_gate_pending = None
            return False
        self.capture_status = f"已获取 {self.frame[0].width}x{self.frame[0].height} 游戏画面"
        return True

    def observe(self, landmarks):
        if not self._capture_route_frame():
            return set()
        return {landmark for landmark in landmarks if self._match(landmark)}

    def observe_checkpoints(self, groups, always, *, lookahead=()):
        """在同一帧核对当前检查点。只有未命中时才查后续检查点。"""
        if not self._capture_route_frame():
            return set()

        def area(landmark):
            return landmark.kind, landmark.crop

        counts = Counter(region for when, _ in (*groups, *lookahead) for region in {area(mark) for mark in when})

        def priority(landmark):
            x, y, width, height = landmark.crop
            return (-counts[area(landmark)], width * height, y, x, repr(landmark.target))

        visible = {mark for mark in always if self._match(mark)}
        for batch in (groups, lookahead):
            for when, unless in batch:
                if all(self._match(mark) for mark in sorted(when, key=priority)):
                    visible.update(when)
                    visible.update(mark for mark in unless if self._match(mark))
            if any(when <= visible and not unless.intersection(visible) for when, unless in batch):
                break
        return visible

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
        if action.kind == "jump":
            return self._terrace_leave() if action.key == "terrace-return" else self._terrace_jump()
        if not (self._match(FIELD) or self._match(TRACKED)) or not self._has_focus():
            self.action_status = "未确认大世界操作界面"
            return False
        if action.kind == "approach":
            if self.steer_action is not action:
                self.steering = QuestSteering()
                self.steer_action = action
                self.spoken_to.clear()
                self.scrolled_to.clear()
                self.interaction_pending = None
                self.entrance_attempts = 0
                self.entrance_retry_at = 0.0
                self.exit_marker_pending = None
                self.exit_gate_pending = None
                self.search_area_steering = None
                self.search_area_pending = None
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

    def _distance_labels(self):
        previous = auto.ocr_result
        try:
            with self._crop(DISTANCE_LABEL_CROP):
                auto.perform_ocr()
                labels = auto.ocr_result
        finally:
            auto.ocr_result = previous
        width, height = self.frame[0].size
        left = int(width * DISTANCE_LABEL_CROP[0])
        top = int(height * DISTANCE_LABEL_CROP[1])
        for box, (text, confidence) in labels:
            if confidence >= .72 and (meters := distance_label(text)) is not None:
                x = (box[0][0] + box[2][0]) / 2
                y = (box[0][1] + box[2][1]) / 2
                yield ((left + x) * 1920 / width, (top + y) * 1080 / height), meters

    def _nearby_interaction(self, names, *, exact=False):
        if not names or not (key_box := self._match(INTERACT_KEY)):
            return None
        crop = (.565, .44, .235, .265)
        for name in names:
            label = self._match(Landmark("text", name, crop, include=not exact))
            if label and interaction_row(key_box, label) == 0:
                return name
        return None

    def _adjacent_interaction(self, names):
        if not names or not (key_box := self._match(INTERACT_KEY)):
            return None
        for name in names:
            label = self._match(Landmark("text", name, PROMPT_CROP))
            if label and (direction := interaction_row(key_box, label)) in (-1, 1):
                return name, direction
        return None

    def _gate_interaction_row(self, level):
        key_box = self._match(INTERACT_KEY)
        if key_box is None:
            return None
        previous = auto.ocr_result
        try:
            with self._crop(GATE_PROMPT_CROP):
                auto.perform_ocr()
                labels = [(auto.calculate_text_position(box, False), reading)
                          for box, reading in auto.ocr_result]
                return jump_gate_prompt_row(key_box, labels, level)
        finally:
            auto.ocr_result = previous

    def _approach(self, action):
        ordinary_exit = action.exit_marker and action.gate_level is None
        entrance = ordinary_exit or action.gate_level is not None
        if entrance and self.entrance_attempts and (
                self.entrance_attempts >= 2 or time.monotonic() < self.entrance_retry_at):
            self.action_status = "已发送入口交互，等待确认进入后的画面"
            return False
        if action.gate_level is None:
            contact = self._nearby_interaction(action.interact_with)
            adjacent = None
        else:
            row = self._gate_interaction_row(action.gate_level)
            name = f"二次元 JUMP！难度{action.gate_level}"
            contact = name if row == 0 else None
            adjacent = (name, row) if row in (-1, 1) else None
            if row is not None:
                self.exit_gate_pending = None
        if entrance and self.spoken_to and contact not in self.spoken_to:
            self.interaction_pending = None
            self.action_status = "已发送入口交互，等待确认进入后的画面"
            return False
        if contact and (entrance or contact not in self.spoken_to):
            self.exit_marker_pending = None
            if self.interaction_pending != contact:
                self.interaction_pending = contact
                self.action_status = f"已停步，等待再次确认「{contact}」的交互键提示"
                return False
            if not self._has_focus():
                return False
            self.interaction_pending = None
            if entrance:
                self.entrance_attempts += 1
                self.entrance_retry_at = time.monotonic() + 4.0
            if auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is not False:
                self.spoken_to.add(contact)
                self.steering = QuestSteering()
                log.info(f"已确认交互键旁的目标「{contact}」，已发送交互")
                return True
            return False
        if action.gate_level is None:
            adjacent = self._adjacent_interaction(action.interact_with)
        elif adjacent in self.scrolled_to:
            self.action_status = f"已停步，等待交互键切换到「{adjacent[0]}」"
            return False
        if adjacent and adjacent not in self.scrolled_to and adjacent[0] not in self.spoken_to:
            self.exit_marker_pending = None
            if self.interaction_pending != adjacent:
                self.interaction_pending = adjacent
                return False
            if self._has_focus() and auto.mouse_scroll(1, direction=adjacent[1]) is not False:
                self.scrolled_to.add(adjacent)
                self.interaction_pending = None
                log.info(f"已切换交互选项，等待确认「{adjacent[0]}」的按键提示")
                return True
            return False
        self.interaction_pending = None
        image = self.frame[0]
        if action.exit_marker and action.gate_level is not None:
            gate = story_exit_gate(image)
            previous, self.exit_gate_pending = self.exit_gate_pending, gate
            if gate is not None:
                self.exit_marker_pending = None
                if previous is None or max(abs(gate[0] - previous[0]), abs(gate[1] - previous[1])) > 32:
                    return False
                command = self.steering.choose(gate, None, action.key)
                if command is None:
                    self.action_status = "已定位露台机关，等待可确认的交互提示"
                    return False
                operation, amount = command
                if operation != "turn":
                    amount = min(amount, .35)
                self.action_status = f"露台机关在画面 {gate[0]:.0f}, {gate[1]:.0f}，近距离走位 {operation} {amount}"
                log.info(self.action_status)
                return self._move_camera_or_character(operation, amount)
        map_reading = (minimap_quest_reading(image, jump_gate=action.jump_gate, exit_marker=action.exit_marker)
                       if action.map_guide else None)
        if action.search_area:
            search_area = minimap_search_area(image)
            if search_area is not None:
                return self._follow_search_area(search_area, action.key)
        self.search_area_pending = None
        world, distance = None, None
        if action.jump_gate and (portal := story_jump_gate(image)) is not None:
            # 距离数字可能消失。此路段再用机关定位，并以 F 提示确认到达。
            step = self.steering.choose(portal, None, action.key)
            if step is not None:
                operation, amount = step
                self.action_status = f"已定位二次元机关，最近动作 {operation} {amount}"
                log.info(self.action_status)
                return self._move_camera_or_character(operation, min(amount, .44) if operation == "w" else amount)
            return False
        if action.exit_marker or map_reading is None or abs(map_reading[0]) <= 46:
            world, distance = quest_reading(
                image, self._read_marker_distance, nearest=action.nearest, primary=action.primary,
                distance_labels=self._distance_labels if action.map_guide else None,
                exit_marker=action.exit_marker,
            )
        if action.exit_marker and world is not None and distance is None:
            previous, self.exit_marker_pending = self.exit_marker_pending, world
            if (previous is None or abs(previous[0] - world[0]) > 24 or abs(previous[1] - world[1]) > 24):
                return False
            self.exit_marker_pending = None
        else:
            self.exit_marker_pending = None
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
        if action.map_guide and self.steering.renew_detours_after_progress(distance):
            log.info(f"已确认接近至 {distance:.0f} 米，为下一处障碍恢复绕行次数")
        if self.search_area_steering is not None and distance is None and map_reading is None:
            self.action_status = "等待重新看清任务搜索区"
            return False
        # 箭头与近处的任务标记重叠时，小地图方位可能在左右两侧跳变。
        use_exit_view = action.exit_marker and (world is not None or (map_reading is not None and map_reading[1] < 25))
        previous_direction = self.steering.search_direction
        if map_reading is not None and distance is None and not use_exit_view:
            command = self.steering.choose_from_map(map_reading, action.key, jump_gate=action.jump_gate)
        else:
            self.steering.map_turns = 0
            command = self.steering.choose(world, distance, action.key, search=action.search, stairs=action.stairs,
                                           ordinary_exit=ordinary_exit)
        if command is None:
            waiting = "任务标记不清楚或绕行未能推进"
            if ordinary_exit and distance is None and self.steering.search_turns >= self.steering.max_search_turns:
                waiting = "已达到入口转向次数上限"
            if self.action_status != waiting:
                log.info(f"{waiting}，等待下一幅清晰画面")
            self.action_status = waiting
            return False
        operation, amount = command
        if action.exit_marker and distance is None and operation == "w" and not self.steering.detours:
            amount = min(amount, .52)
        self.action_status = f"已定位任务标记，最近动作 {operation} {amount}"
        self._steer_probe += 1
        reversed_at_exit = ordinary_exit and operation == "turn" and world is not None and distance is None and (
            previous_direction == -self.steering.search_direction and previous_direction != 0
        )
        if self._steer_probe % 5 == 1 or operation in ("a", "d", "s") or reversed_at_exit:
            metric = f"{distance:.0f}" if distance is not None else "未知"
            point = f"{world[0]:.0f}, {world[1]:.0f}" if world else "暂不可见"
            if map_reading is not None:
                point += f"，小地图方位 {map_reading[0]:.0f}°"
            log.info(f"追踪目标（画面 {point}，游戏距离 {metric} 米），{operation} {amount}")
        return self._move_camera_or_character(operation, amount)

    def _follow_search_area(self, reading, side):
        bearing, radius = reading
        previous, self.search_area_pending = self.search_area_pending, reading
        if previous is None or abs(previous[1] - radius) > 7:
            return False
        if (bearing is None) != (previous[0] is None):
            return False
        if bearing is not None and abs((bearing - previous[0] + 180) % 360 - 180) > 12:
            return False
        if self.search_area_steering is None:
            self.search_area_steering = QuestSteering(max_detours=4, max_search_turns=10)
        steering = self.search_area_steering
        steering.renew_detours_after_progress(radius)
        command = steering.choose_from_map(reading, side, search_area=True)
        if command is None:
            self.action_status = "任务搜索区暂未找到可确认的目标，等待画面变化"
            return False
        self.search_area_pending = None
        operation, amount = command
        direction = "未知" if bearing is None else f"{bearing:.0f}°"
        self.action_status = f"任务搜索区（方位 {direction}，小地图距离 {radius:.0f}），{operation} {amount}"
        log.info(self.action_status)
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

    def _terrace_return_board(self):
        return bool(self._match(TERRACE_WINDOW_INSTRUCTION) and self._match(TERRACE_WINDOW_BACK))

    def _terrace_swap_windows(self):
        order = terrace_window_order(self.frame[0])
        previous, self.terrace_return_window_pending = self.terrace_return_window_pending, order
        if order is None or order != previous or not self._terrace_input_ready():
            return False
        if order == ("up", "down") and not self.terrace_return_window_dragged:
            # Sample well inside the two confirmed windows.
            def point(center):
                return ((center[0] + random.randint(-4, 4)) / 960, (center[1] + random.randint(-4, 4)) / 540)

            self.terrace_return_window_dragged = True
            if auto.drag_mouse(point(TERRACE_WINDOW_TOP_LEFT), point(TERRACE_WINDOW_BOTTOM),
                               duration=.66, end_pause=.18, take_screenshot=False):
                self.action_status = "已拖动左上视窗到下方，等待冲刺球位置确认"
                log.info(self.action_status)
                return True
        if order == ("down", "up") and not self.terrace_return_window_saved:
            self.terrace_return_window_saved = True
            if self._click(self._match(TERRACE_WINDOW_BACK)):
                self.action_status = "已确认下方视窗是向上冲刺球，点击返回保存"
                log.info(self.action_status)
                return True
        return False

    def _terrace_leave(self):
        if self._terrace_return_board():
            self.terrace_return_pending_prompt = None
            self.terrace_return_exit_pending = None
            return self._terrace_swap_windows()
        self.terrace_return_window_pending = None
        if not all(self._match(landmark) for landmark in (JUMP_TITLE, JUMP_BUTTON, TERRACE_DASH_BUTTON)):
            self.terrace_return_pending_prompt = None
            self.terrace_return_takeoff_pending = None
            self.terrace_return_exit_pending = None
            return False
        image = self.frame[0] if self.frame else None
        takeoff = terrace_return_takeoff(image) if image is not None else None
        if takeoff is not None:
            self.terrace_return_pending_prompt = None
            self.terrace_return_exit_pending = None
            return self._terrace_return_cross_gap(takeoff)
        self.terrace_return_takeoff_pending = None
        exit_reading = terrace_return_exit(image, expected_pipe=self.terrace_return_exit_pipe) if image is not None else None
        if has_prompt := self._match(INTERACT_KEY):
            targets = TERRACE_RETURN_CONSOLE_PROMPT + TERRACE_RETURN_TREASURE_PROMPT
            if exit_reading is not None:
                targets += TERRACE_RETURN_EXIT_PROMPT
            target = self._nearby_interaction(targets, exact=True)
            if target is not None:
                self.terrace_return_exit_pending = None
                return self._terrace_return_interact(target)
        self.terrace_return_pending_prompt = None
        if exit_reading is not None and not has_prompt:
            return self._terrace_return_follow_exit(exit_reading)
        self.terrace_return_exit_pending = None
        if has_prompt:
            prompt = tuple(self._labels(GATE_PROMPT_CROP))
            if prompt and prompt != self.terrace_return_prompt:
                log.info(f"露台返回关交互：{' / '.join(prompt)}")
            self.terrace_return_prompt = prompt
            return False
        if (self.terrace_return_sent or self.terrace_return_window_saved
                or self.terrace_return_launches or self.terrace_return_exit_walks):
            self.action_status = "等待确认换窗、起跳或右岸出口的结果"
            return False
        if self.terrace_return_steps >= 14:
            self.action_status = "已达到露台轨道走位次数上限"
            return False
        image = self.frame[0]
        console = terrace_return_console(image)
        if console is not None and -.09 <= (offset := console - .4375) <= .09:
            if abs(offset) <= .018:
                self.action_status = "已到达换窗控制台，等待交互提示"
                return False
            direction = "d" if offset > 0 else "a"
            duration = min(.27, max(.10, abs(offset) * 4.6))
        elif terrace_return_track(image):
            direction, duration = "d", .34 if console is not None else .55
        else:
            self.action_status = "等待确认控制台前方的轨道"
            return False
        if not self._terrace_hold_direction(direction, duration):
            return False
        self.terrace_return_steps += 1
        self.action_status = f"露台轨道走位 {direction} {duration:.2f}s（第 {self.terrace_return_steps} 次）"
        log.info(self.action_status)
        return True

    def _terrace_return_interact(self, target):
        for names, kind, waiting_for in (
            (TERRACE_RETURN_CONSOLE_PROMPT, "console", "视窗机关界面"),
            (TERRACE_RETURN_TREASURE_PROMPT, "treasure", "战利品回执"),
            (TERRACE_RETURN_EXIT_PROMPT, "exit", "主线目标更新"),
        ):
            if target in names:
                break
        else:
            return False
        previous, self.terrace_return_pending_prompt = self.terrace_return_pending_prompt, target
        if previous != target or kind in self.terrace_return_sent or not self._terrace_input_ready():
            return False
        if auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is False:
            return False
        self.terrace_return_sent.add(kind)
        self.terrace_return_pending_prompt = None
        self.action_status = f"已交互「{target}」，等待{waiting_for}"
        log.info(self.action_status)
        return True

    def _terrace_return_follow_exit(self, reading):
        previous, self.terrace_return_exit_pending = self.terrace_return_exit_pending, reading
        distance = reading.distance
        if not reading.matches(previous):
            self.action_status = "正在确认右岸管口和轨道上的角色位置"
            return False
        if "exit" in self.terrace_return_sent or self.terrace_return_exit_walks >= 4 or distance < -4:
            return False
        last = self.terrace_return_exit_last_distance
        if last is not None and last - distance < 5:
            self.action_status = "等待画面确认角色向右岸出口前进"
            return False
        duration = min(.65, max(.16, (distance - 5) / 125))
        if not self._terrace_hold_direction("d", duration):
            return False
        self.terrace_return_exit_pending = None
        self.terrace_return_exit_pipe = reading.pipe
        self.terrace_return_exit_last_distance = distance
        self.terrace_return_exit_walks += 1
        self.action_status = f"沿右岸轨道接近发光管口（走位 {duration:.2f}s）"
        log.info(self.action_status)
        return True

    def _terrace_return_cross_gap(self, takeoff):
        previous = self.terrace_return_takeoff_pending
        self.terrace_return_takeoff_pending = takeoff
        if not takeoff.matches(previous):
            self.action_status = "正在确认左侧平台边缘和冲刺球后的金币引导"
            return False
        offset = takeoff.distance
        if self.terrace_return_distance_before_walk is not None:
            progress = self.terrace_return_distance_before_walk - offset
            if progress < 5:
                self.action_status = "等待画面确认角色靠近起跳边缘"
                return False
            self.terrace_return_distance_before_walk = None
        if offset > 39:
            if self.terrace_return_aligns >= 4:
                self.action_status = "露台起跳台对准次数已用完"
                return False
            seconds = min(.34, max(.12, (offset - 24) / 245))
            if not self._terrace_hold_direction("d", seconds):
                return False
            self.terrace_return_aligns += 1
            self.terrace_return_takeoff_pending = None
            self.terrace_return_distance_before_walk = offset
            self.action_status = f"向右靠近起跳点（距平台边缘 {offset:.0f}，走位 {seconds:.2f}s）"
            log.info(self.action_status)
            return True
        if offset < 7 or self.terrace_return_launches >= 2 or not self._terrace_input_ready():
            return False
        before = self.frame[0]
        trace = self._terrace_return_orb_jump()
        if trace is None:
            return False
        self.terrace_return_launches += 1
        self.terrace_return_takeoff_pending = None
        self.action_status = f"已向右二段跳接近首颗冲刺球，等待落点（第 {self.terrace_return_launches} 次）"
        log.info(self.action_status)
        self._record_terrace_dash(before, "return-orb", self.terrace_return_launches,
                                  left=.002, right=.999, flight=trace, landing=True)
        return True

    def _terrace_return_orb_jump(self):
        from pyautogui import keyDown, keyUp

        def wait_until(deadline):
            while self._terrace_input_ready():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return True
                time.sleep(min(.019, remaining))
            return False

        if not self._terrace_input_ready():
            return None
        jump_box = self._relative_box(.878, .701, .032, .034)
        start = time.monotonic()
        reserve_jump = .44 + .09 * self.terrace_return_launches
        trace = []
        keyDown("d", _pause=False)
        try:
            if not self._click(jump_box):
                return None
            for phase, delay in (("rise", .22), ("reserve", reserve_jump), ("crossing", .88), ("orb-level", 1.09)):
                if not wait_until(start + delay):
                    return None
                frame = Screenshot.take_screenshot(auto.window_title)
                if frame:
                    trace.append((phase, frame[0]))
                if phase == "reserve" and (not self._terrace_input_ready() or not self._click(jump_box)):
                    return None
            return trace
        finally:
            keyUp("d", _pause=False)

    def _terrace_jump(self):
        if not all(self._match(landmark) for landmark in (JUMP_TITLE, JUMP_BUTTON, TERRACE_DASH_BUTTON)):
            self.terrace_portal_pending = None
            self.terrace_deck_pending = self.terrace_pickup_pending = None
            self.terrace_upgrade_pending = self.terrace_upgrade_portal_pending = None
            self.terrace_shaft_pending = self.terrace_shaft_platform_pending = None
            self.terrace_shaft_fork_pending = None
            self.terrace_shaft_crown_pending = None
            self.terrace_shaft_ice_pending = None
            self.terrace_shaft_portal_pending = None
            self.terrace_roof_pipe_pending = None
            return False
        roof_pipe = terrace_roof_pipe(self.frame[0])
        if roof_pipe is not None:
            return self._terrace_reach_roof_pipe(roof_pipe)
        self.terrace_roof_pipe_pending = None
        if self.terrace_roof_pipe_moves or self.terrace_roof_exit_attempts:
            self.action_status = "等待露台蓝色阶梯的落点或新的任务目标"
            return False
        shaft_portal = terrace_shaft_portal(self.frame[0])
        if shaft_portal is None and self.terrace_shaft_ice_launches and not self.terrace_shaft_portal_interacted:
            shaft_portal = terrace_portal(self.frame[0])
        if shaft_portal is not None:
            self.terrace_shaft_ice_pending = None
            return self._terrace_enter_shaft_portal(shaft_portal)
        self.terrace_shaft_portal_pending = None
        if self.terrace_shaft_portal_interacted:
            self.action_status = "正在确认竖井传送门的落点"
            return False
        ice = terrace_shaft_ice(self.frame[0])
        if ice is not None:
            self.terrace_shaft_crown_pending = self.terrace_shaft_platform_pending = None
            return self._terrace_cross_shaft_ice(ice)
        self.terrace_shaft_ice_pending = None
        crown = terrace_shaft_crown(self.frame[0])
        if crown is not None:
            self.terrace_shaft_platform_pending = self.terrace_shaft_fork_pending = None
            return self._terrace_cross_shaft_crown(crown)
        self.terrace_shaft_crown_pending = None
        shaft_fork = terrace_shaft_fork(self.frame[0])
        if shaft_fork is not None:
            self.terrace_shaft_pending = self.terrace_shaft_platform_pending = None
            return self._terrace_cross_shaft_fork(shaft_fork)
        self.terrace_shaft_fork_pending = None
        shaft_platform = terrace_shaft_platform(self.frame[0])
        if shaft_platform is not None:
            self.terrace_shaft_pending = None
            return self._terrace_cross_shaft_platform(shaft_platform)
        self.terrace_shaft_platform_pending = None
        shaft = terrace_shaft_entry(self.frame[0])
        if shaft is not None:
            return self._terrace_launch_shaft(shaft)
        self.terrace_shaft_pending = None
        if (self.terrace_shaft_launches or self.terrace_shaft_aligns
                or self.terrace_shaft_platform_launches or self.terrace_shaft_platform_aligns
                or self.terrace_shaft_boost_launches or self.terrace_shaft_boost_aligns
                or self.terrace_shaft_fork_launches or self.terrace_shaft_crown_launches
                or self.terrace_shaft_ice_aligns or self.terrace_shaft_ice_launches):
            self.action_status = "正在确认露台竖井短冲刺后的落点"
            return False
        upgraded_portal = terrace_upgrade_portal(self.frame[0])
        if upgraded_portal is not None:
            return self._terrace_enter_upgrade_portal(upgraded_portal)
        self.terrace_upgrade_portal_pending = None
        upgraded_gate = terrace_upgrade_gate(self.frame[0])
        if upgraded_gate is not None:
            return self._terrace_cross_upgrade_gate(upgraded_gate)
        self.terrace_upgrade_pending = None
        if self.terrace_upgrade_dashes and not self.terrace_upgrade_portal_interacted:
            self.action_status = "正在确认橙色平台上冲后的落点"
            return False
        portal = terrace_portal(self.frame[0])
        if portal is not None:
            return self._terrace_enter_portal(portal)
        self.terrace_portal_pending = None
        pickup = terrace_deck_pickup(self.frame[0])
        if pickup is not None:
            self.terrace_deck_pending = None
            return self._terrace_reach_deck_pickup(pickup)
        self.terrace_pickup_pending = None
        if self.terrace_pickup_walks or self.terrace_pickup_jumps:
            self.action_status = "等待确认升级道具和橙色平台的位置"
            return False
        deck = terrace_deck_marker(self.frame[0])
        if deck is not None:
            return self._terrace_cross_deck(deck)
        self.terrace_deck_pending = None
        if self.terrace_deck_moves:
            self.action_status = "等待识别露台第二段的下一个机关"
            return False
        if self.terrace_portal_walks or self.terrace_portal_interacted:
            self.action_status = "等待确认露台出口传送"
            return False
        lift = terrace_orb_lift(self.frame[0])
        if lift is not None:
            return self._terrace_launch_from_springs(lift)
        orb_wall = terrace_orb_wall(self.frame[0])
        if orb_wall is not None:
            return self._terrace_dash_orb_wall(orb_wall)
        self.terrace_orb_wall_pending = None
        launch = terrace_orb_platform(self.frame[0])
        if launch is not None:
            return self._terrace_reach_orb(launch)
        if self.terrace_orb_moves or self.terrace_orb_wall_dashes:
            self.action_status = "正在确认冲刺球弹射后的落点"
            return False
        exit_wall = terrace_exit_wall(self.frame[0])
        if exit_wall is not None:
            if exit_wall.wall[2] < 972:
                return self._terrace_approach_exit_wall(exit_wall.wall[2])
            return self._terrace_jump_exit_wall(exit_wall)
        if self.terrace_exit_approaches or self.terrace_exit_jumps:
            self.action_status = "等待重新定位木地板上的蓝灰墙"
            return False
        if terrace_arc_surface(self.frame[0]):
            self.terrace_spring_started = True
            return self._terrace_follow_arc()
        arc_base = terrace_arc_base(self.frame[0])
        if arc_base is not None:
            self.terrace_spring_started = True
            return self._terrace_enter_arc(arc_base)
        if terrace_roof_channel(self.frame[0]) is not None:
            self.terrace_spring_started = True
            return self._terrace_clear_roof()
        if not self.terrace_spring_started:
            wall = terrace_jump_wall(self.frame[0])
            if wall is not None:
                return self._terrace_pass_tutorial_wall(wall)
            base = terrace_jump_base(self.frame[0])
            if base is not None and base <= 1200:
                return self._terrace_pass_base(base)
        spring_wall = terrace_spring_wall(self.frame[0], recovering=self.terrace_spring_started)
        if spring_wall is not None:
            self.terrace_spring_started = True
            return self._terrace_wait_for_bounce(spring_wall)
        air_wall = terrace_air_wall(self.frame[0])
        if air_wall is not None:
            self.terrace_spring_started = True
            if air_wall.ready_to_dash:
                return self._terrace_dash_from_bounce(self.frame, air_wall)
            if air_wall.height is not None and -75 <= air_wall.height < 126:
                return self._terrace_jump_from_wall()
        if self.terrace_spring_started:
            self.action_status = "等待重新识别弹板或灰墙上的冲刺位置"
            return False
        return self._terrace_first_spring()

    def _terrace_enter_upgrade_portal(self, portal):
        if self.terrace_upgrade_portal_interacted:
            return False
        contact = self._nearby_interaction(TERRACE_PORTAL_PROMPTS, exact=True)
        previous = self.terrace_upgrade_portal_pending
        self.terrace_upgrade_portal_pending = portal if contact else None
        if not contact or previous is None or any(abs(a - b) > 12 for a, b in zip(previous, portal)):
            self.action_status = "正在确认橙色平台上的传送键提示"
            return False
        if not self._terrace_input_ready():
            return False
        self.terrace_upgrade_portal_interacted = auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is not False
        if self.terrace_upgrade_portal_interacted:
            log.info("已与橙色平台上的传送门交互，等待下一段落点")
        return self.terrace_upgrade_portal_interacted

    def _terrace_cross_upgrade_gate(self, reading):
        previous = self.terrace_upgrade_pending
        self.terrace_upgrade_pending = reading
        if (previous is None or abs(previous.door[0] - reading.door[0]) > 12
                or abs(previous.floor[2] - reading.floor[2]) > 12):
            self.action_status = "正在确认升级后的橙色平台和传送门"
            return False
        center = 960  # 此处在平台上静止时，镜头会把角色置于画面中间。
        left, right, _ = reading.floor
        if not left + 28 <= center <= right - 28:
            return False
        offset = reading.door[0] - center
        if abs(offset) > 42:
            if self.terrace_upgrade_aligns >= 5:
                return False
            if not self._terrace_hold_direction("a" if offset < 0 else "d", min(.31, abs(offset) / 475)):
                return False
            self.terrace_upgrade_pending = None
            self.terrace_upgrade_aligns += 1
            return True
        if self.terrace_upgrade_dashes >= 3:
            self.action_status = "上冲后仍在橙色平台下方，已达到尝试上限"
            return False
        before = self.frame[0]
        if not self._terrace_double_jump(.12 + .08 * self.terrace_upgrade_dashes):
            return False
        time.sleep(.16)
        aimed = self._hold_terrace_dash_up()
        self.terrace_upgrade_pending = None
        if aimed is None:
            return False
        self.terrace_upgrade_dashes += 1
        log.info(f"已在橙色起跳平台下方二段跳并向上冲刺（传送门横坐标 {reading.door[0]}）")
        self._record_terrace_dash(before, "upgrade-gate", self.terrace_upgrade_dashes, left=.18, aimed=aimed[0])
        return True

    def _terrace_double_jump(self, interval):
        jump_box = self._relative_box(.878, .701, .032, .034)
        if not self._terrace_input_ready() or not self._click(jump_box):
            return False
        time.sleep(interval)
        return self._terrace_input_ready() and self._click(jump_box)

    def _terrace_launch_shaft(self, orb):
        previous = self.terrace_shaft_pending
        self.terrace_shaft_pending = orb
        self.action_status = "正在确认露台竖井的第一颗冲刺球"
        if previous is None or any(abs(a - b) > 14 for a, b in zip(previous, orb)):
            return False
        offset = orb[0] - 960  # 竖井入口空地上，镜头把角色放在屏幕中间。
        if abs(offset) > 30:
            if self.terrace_shaft_aligns >= 3:
                self.action_status = "已达到竖井入口对准冲刺球的尝试上限"
                return False
            if not self._terrace_hold_direction("a" if offset < 0 else "d", min(.22, abs(offset) / 475)):
                return False
            self.terrace_shaft_aligns += 1
            self.terrace_shaft_pending = None
            return True
        if self.terrace_shaft_launches >= 2:
            self.action_status = "竖井上冲后仍在底板，已达到尝试上限"
            return False
        before = self.frame[0]
        if not self._terrace_double_jump(.12) or not self._tap_terrace_dash("w"):
            return False
        self.terrace_shaft_launches += 1
        self.terrace_shaft_pending = None
        log.info(f"已在露台竖井二段跳并向上短冲刺（冲刺球 {orb}）")
        self._record_terrace_dash(before, "shaft-entry", self.terrace_shaft_launches, left=.16)
        return True

    def _terrace_cross_shaft_platform(self, reading):
        previous = self.terrace_shaft_platform_pending
        self.terrace_shaft_platform_pending = reading
        self.action_status = "正在确认露台竖井绿平台上的站位"
        if (previous is None or previous.boosted != reading.boosted or abs(previous.player_x - reading.player_x) > 16
                or abs(previous.floor_y - reading.floor_y) > 10 or abs(previous.orb[0] - reading.orb[0]) > 16):
            return False
        if reading.boosted:
            return self._terrace_launch_boosted_shaft(reading)
        if reading.orb[1] is None or previous.orb[1] is None or abs(previous.orb[1] - reading.orb[1]) > 16:
            return False
        offset = reading.orb[0] - reading.player_x
        if abs(offset) > 26:
            if self.terrace_shaft_platform_aligns >= 4:
                self.action_status = "绿平台上对准冲刺球的移动已达到上限"
                return False
            if not self._terrace_hold_direction("a" if offset < 0 else "d", min(.24, max(.07, abs(offset) / 475))):
                return False
            self.terrace_shaft_platform_aligns += 1
            self.terrace_shaft_platform_pending = None
            return True
        if self.terrace_shaft_platform_launches >= 2:
            self.action_status = "未离开竖井绿平台，已达到两次上冲尝试上限"
            return False
        before = self.frame[0]
        if not self._terrace_double_jump(.12):
            return False
        if self.terrace_shaft_platform_launches == 0:
            if not self._tap_terrace_dash("w"):
                return False
            aimed = None
        else:
            held = self._hold_terrace_dash_up()
            if held is None:
                return False
            aimed = held[0]
        self.terrace_shaft_platform_launches += 1
        self.terrace_shaft_platform_pending = None
        log.info(f"已从露台竖井绿平台二段跳并上冲（冲刺球 {reading.orb}，站位 {reading.player_x}）")
        self._record_terrace_dash(before, "shaft-platform", self.terrace_shaft_platform_launches,
                                  left=.16, aimed=aimed, landing=True)
        return True

    def _terrace_launch_boosted_shaft(self, reading):
        if self.terrace_shaft_boost_launches >= 2:
            self.action_status = "橙红冲刺球上冲未确认，已达到尝试上限"
            return False
        fixed = reading.fixed_orb if not self.terrace_shaft_boost_launches else None
        target_x, target_y = fixed or reading.orb
        target_name = "平台上方的固定冲刺球" if fixed else "右侧移动冲刺球"
        offset = target_x - reading.player_x
        if abs(offset) > 24:
            self.action_status = f"上层绿平台正在对准{target_name}（横向差 {offset}）"
            if self.terrace_shaft_boost_aligns >= 5:
                return False
            # 实机约 0.07 秒的输入无法推动角色，留出起步时间后再复核偏差。
            if not self._terrace_hold_direction("a" if offset < 0 else "d", min(.41, max(.115, abs(offset) / 475))):
                return False
            self.terrace_shaft_boost_aligns += 1
            self.terrace_shaft_platform_pending = None
            log.info(self.action_status)
            return True
        if not fixed and (target_y is None or reading.floor_y - target_y > 300):
            self.action_status = "已对准右侧橙红冲刺球，等待它下降到可触及的高度"
            return False
        before = self.frame[0]
        if (fixed or self.terrace_shaft_boost_launches) and not self._terrace_double_jump(.12):
            return False
        aimed = self._hold_terrace_dash_up()
        if aimed is None:
            return False
        self.terrace_shaft_boost_launches += 1
        self.terrace_shaft_boost_aligns = 0
        self.terrace_shaft_platform_pending = None
        log.info(f"已向{target_name}蓄力冲刺（目标 ({target_x}, {target_y})，站位 {reading.player_x}）")
        self._record_terrace_dash(before, "shaft-fixed" if fixed else "shaft-boost", self.terrace_shaft_boost_launches,
                                  left=.16, aimed=aimed[0], landing=True)
        return True

    @staticmethod
    def _same_shaft_crown(first, second):
        return (first is not None and second is not None and abs(first.orb[0] - second.orb[0]) <= 12
                and abs((first.orb[1] - first.roof_y) - (second.orb[1] - second.roof_y)) <= 21)

    def _terrace_reach_roof_pipe(self, reading):
        previous, self.terrace_roof_pipe_pending = self.terrace_roof_pipe_pending, reading
        pipe, player = reading.pipe, reading.player
        self.action_status = "正在确认露台蓝色阶梯和发光平台"
        exit_keys = ("s", "down")
        if (self.terrace_roof_exit_attempts >= len(exit_keys)
                or time.monotonic() < self.terrace_roof_exit_retry_at):
            self.action_status = "已按下离开键，等待回到酒店露台"
            return False
        if previous is None or any(abs(a - b) > 15 for a, b in zip(previous.pipe, pipe)):
            return False
        if player is None or previous.player is None or any(abs(a - b) > 30 for a, b in zip(previous.player, player)):
            self.action_status = "等待确认发光平台附近的角色位置"
            return False
        offset = pipe[0] - player[0]
        elevation = pipe[1] - player[1]
        on_rim = abs(offset) <= 74 and 63 <= elevation <= 135
        if on_rim and abs(offset) <= 28:
            key = exit_keys[self.terrace_roof_exit_attempts]
            if not self._terrace_input_ready() or auto.press_key(key, .16) is False:
                return False
            self.terrace_roof_exit_attempts += 1
            self.terrace_roof_exit_retry_at = time.monotonic() + 3.0
            self.terrace_roof_pipe_pending = None
            log.info(f"角色已对准发光平台，按 {key} 离开二次元（横向差 {offset}，高度差 {elevation}）")
            return True
        relative = (offset, elevation)
        last, stalls = self.terrace_roof_pipe_attempt or (relative, 0)
        if on_rim:
            progressed = abs(last[0]) - abs(offset) >= 8
        else:
            progressed = any(abs(a - b) >= 24 for a, b in zip(last, relative))
        if progressed:
            stalls = 0
        if self.terrace_roof_pipe_moves >= 10 or stalls >= 2:
            self.action_status = "未能确认接近蓝色发光平台"
            return False
        walking = abs(offset) > 470
        direction = "d" if offset > 0 else "a"
        before = self.frame[0]
        if on_rim:
            # 实机上起步加速会吃掉短按的前一段；到管口边缘后使用小幅点按。
            seconds = min(.18, .11 + (abs(offset) - 28) / 430)
            sent = self._terrace_hold_direction(direction, seconds)
        elif walking:
            sent = self._terrace_hold_direction(direction, min(.68, (abs(offset) - 275) / 635))
        else:
            sent = self._terrace_double_jump(.12)
            if sent and abs(offset) > 56:
                sent = self._terrace_hold_direction(direction, min(.55, (abs(offset) - 12) / 630))
        if not sent:
            return False
        self.terrace_roof_pipe_moves += 1
        self.terrace_roof_pipe_pending = None
        self.terrace_roof_pipe_attempt = relative, stalls + 1
        motion = "管口对中" if on_rim else "步行" if walking else "二段跳"
        log.info(f"正在前往蓝色发光平台（目标 {pipe}，角色 {player}，{motion}）")
        if not (walking or on_rim):
            self._record_terrace_dash(before, "roof-pipe", self.terrace_roof_pipe_moves, left=.06, landing=True)
        return True

    def _terrace_enter_shaft_portal(self, portal):
        if self.terrace_shaft_portal_interacted:
            self.action_status = "正在确认竖井传送门的落点"
            return False
        contact = self._nearby_interaction(TERRACE_PORTAL_PROMPTS, exact=True)
        previous = self.terrace_shaft_portal_pending
        self.terrace_shaft_portal_pending = portal if contact else None
        self.action_status = "正在确认竖井蓝色方块上方的传送提示"
        if previous is None or not contact or any(abs(a - b) > 12 for a, b in zip(previous, portal)):
            return False
        if not self._terrace_input_ready():
            return False
        self.terrace_shaft_portal_interacted = auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is not False
        if self.terrace_shaft_portal_interacted:
            log.info("已进入蓝色方块上方的传送门，等待下一段落点")
        return self.terrace_shaft_portal_interacted

    def _terrace_cross_shaft_ice(self, reading):
        previous, self.terrace_shaft_ice_pending = self.terrace_shaft_ice_pending, reading
        self.action_status = "正在确认灰石横梁上方蓝色方块和站位"
        if (previous is None or abs(previous.player_x - reading.player_x) > 16
                or any(abs(a - b) > 14 for a, b in zip(previous.block, reading.block))):
            return False
        if self.terrace_shaft_ice_launches >= 2:
            self.action_status = "蓝色方块上冲后的推进未确认，已达到尝试上限"
            return False
        dx = reading.block[0] - reading.player_x
        if abs(dx) > 26:
            if self.terrace_shaft_ice_aligns >= 5 or not self._terrace_hold_direction(
                    "a" if dx < 0 else "d", min(.36, max(.115, abs(dx) / 475))):
                return False
            self.terrace_shaft_ice_aligns += 1
            self.terrace_shaft_ice_pending = None
            log.info(f"正在对准蓝色方块（横向差 {dx}）")
            return True
        before = self.frame[0]
        if not self._terrace_double_jump(.12):
            return False
        if not self.terrace_shaft_ice_launches:
            if not self._tap_terrace_dash("w"):
                return False
            aimed = None
        else:
            hold = self._hold_terrace_dash_up()
            if hold is None:
                return False
            aimed = hold[0]
        self.terrace_shaft_ice_launches += 1
        self.terrace_shaft_ice_pending = None
        log.info(f"已从灰石横梁上方对准蓝色方块并上冲（目标 {reading.block}，站位 {reading.player_x}）")
        self._record_terrace_dash(before, "shaft-ice", self.terrace_shaft_ice_launches,
                                  left=.16, aimed=aimed, landing=True)
        return True

    def _terrace_cross_shaft_crown(self, reading):
        previous, self.terrace_shaft_crown_pending = self.terrace_shaft_crown_pending, reading
        self.action_status = "已看到竖井顶部横梁，正在确认弹跳高点"
        if not self._same_shaft_crown(previous, reading):
            return False
        deadline = time.monotonic() + 2.3
        frame, sample = self.frame, reading
        while time.monotonic() < deadline and self._terrace_input_ready():
            if self._same_shaft_crown(reading, sample) and sample.player is not None:
                gap = sample.player[1] - sample.orb[1]
                section = None
                if 253 <= gap <= 409:
                    section = "shaft-crown-climb"
                elif -112 <= gap <= 100 and sample.player[1] >= sample.roof_y + 12:
                    section = "shaft-crown-roof"
                if section is not None and section not in self.terrace_shaft_crown_launches:
                    self.frame = frame
                    if section == "shaft-crown-climb" and not self._terrace_double_jump(.12):
                        return False
                    aimed = self._hold_terrace_dash_up()
                    if aimed is None:
                        return False
                    self.terrace_shaft_crown_launches.add(section)
                    self.terrace_shaft_crown_pending = None
                    log.info(f"已从竖井上段的弹跳高点向上冲刺（距顶球 {gap}，角色 {sample.player}）")
                    self._record_terrace_dash(frame[0], section, 1, left=.16, aimed=aimed[0], landing=True)
                    return True
            time.sleep(.04)
            frame = Screenshot.take_screenshot(auto.window_title)
            sample = terrace_shaft_crown(frame[0]) if frame else None
        return False

    def _terrace_cross_shaft_fork(self, upper):
        previous = self.terrace_shaft_fork_pending
        self.terrace_shaft_fork_pending = upper
        self.action_status = "正在确认竖井的上方冲刺球和两侧冲刺球"
        # 镜头会跟着反复弹起的角色上下摆动。用球的横坐标确认仍在同一段。
        if previous is None or abs(previous[0] - upper[0]) > 12:
            return False
        if self.terrace_shaft_fork_launches >= 1:
            self.action_status = "已发出竖井中轴补跳和上冲，等待确认落点"
            return False
        self.action_status = "正在等待竖井下球把角色弹到高点"
        deadline = time.monotonic() + 2.4
        frame, target = self.frame, upper
        while time.monotonic() < deadline and self._terrace_input_ready():
            if target is not None and abs(target[0] - upper[0]) <= 12:
                if terrace_shaft_bounce_peak(frame[0], target):
                    self.frame = frame
                    if not self._terrace_double_jump(.12):
                        return False
                    aimed = self._hold_terrace_dash_up()
                    if aimed is None:
                        return False
                    self.terrace_shaft_fork_launches += 1
                    self.terrace_shaft_fork_pending = None
                    log.info(f"已在竖井弹跳高点补跳并蓄力上冲（目标 {target}）")
                    self._record_terrace_dash(frame[0], "shaft-fork", self.terrace_shaft_fork_launches,
                                              left=.16, aimed=aimed[0], landing=True)
                    return True
            time.sleep(.024)
            frame = Screenshot.take_screenshot(auto.window_title)
            target = terrace_shaft_fork(frame[0]) if frame else None
        return False

    def _terrace_cross_deck(self, x):
        previous, self.terrace_deck_pending = self.terrace_deck_pending, x
        offset = x - TERRACE_PLAYER_X
        if previous is None or abs(previous - x) > 16 or abs(offset) < 145:
            self.action_status = "正在确认传送后的木地板与任务方向"
            return False
        if self.terrace_deck_moves >= 8 or (self.terrace_deck_last is not None and abs(x - self.terrace_deck_last) < 12):
            self.action_status = "木地板走位未见推进，等待可确认的地标"
            return False
        seconds = min(.58, max(.20, (abs(offset) - 90) / 510))
        if not self._terrace_hold_direction("a" if offset < 0 else "d", seconds):
            return False
        self.terrace_deck_last = x
        self.terrace_deck_pending = None
        self.terrace_deck_moves += 1
        log.info(f"从露台传送落点沿木地板靠近任务标记（横向差 {offset}）")
        return True

    def _terrace_reach_deck_pickup(self, reading):
        previous, self.terrace_pickup_pending = self.terrace_pickup_pending, reading
        left, right, top = reading.platform
        x, y = reading.pickup
        self.action_status = f"橙色平台右端 {right}，升级道具 ({x}, {y})"
        if previous is None or max(abs(a - b) for a, b in zip(
                (*previous.platform, *previous.pickup), (*reading.platform, *reading.pickup))) > 16:
            return False
        if right < TERRACE_PLAYER_X - 185:
            if self.terrace_pickup_walks >= 8 or (self.terrace_pickup_last is not None
                                                 and right - self.terrace_pickup_last < 14):
                self.action_status = f"木地板靠近平台未见推进（右端 {right}）"
                return False
            seconds = min(.58, max(.12, (TERRACE_PLAYER_X - right - 153) / 426))
            sent = self._terrace_hold_direction("a", seconds)
            if sent:
                self.terrace_pickup_last = right
                self.terrace_pickup_walks += 1
                log.info(f"沿木地板靠近橙色平台（右端 {right}，道具 ({x}, {y})）")
        else:
            if self.terrace_pickup_jumps >= 2:
                self.action_status = f"跳上橙色平台未确认（顶面 {top}，道具 ({x}, {y})）"
                return False
            target = max(left + 38, min(right - 40, x + 32))
            delta = target - TERRACE_PLAYER_X
            direction = "a" if delta < 0 else "d"
            seconds = min(.69, max(.08, abs(delta) / 426 - .22))
            sent = self._terrace_leap(direction, seconds, count=2)
            if sent:
                self.terrace_pickup_jumps += 1
                log.info(f"已朝橙色平台二段跳（右端 {right}，目标横坐标 {target}），等待画面验收")
        if sent:
            self.terrace_pickup_pending = None
        return sent

    def _terrace_enter_portal(self, portal):
        x, top = portal
        meters = self._read_marker_distance((x, top - 68))
        contact = self._nearby_interaction(TERRACE_PORTAL_PROMPTS, exact=True)
        previous = self.terrace_portal_pending
        self.terrace_portal_pending = (x, top, contact) if contact or meters in (0, 1, 2, 3) else None
        if (self.terrace_portal_pending is None or previous is None or abs(x - previous[0]) > 12
                or abs(top - previous[1]) > 12 or contact != previous[2]):
            self.action_status = "正在确认露台传送门与任务标记"
            return False
        if self.terrace_portal_interacted:
            return False
        if contact:
            if not self._terrace_input_ready():
                return False
            self.terrace_portal_interacted = auto.press_key(cfg.get_game_hotkey("hotkey_interact", "f"), .12) is not False
            if self.terrace_portal_interacted:
                log.info(f"已与露台传送门交互（{contact}），等待新的任务目标")
            return self.terrace_portal_interacted
        offset = x - TERRACE_PLAYER_X
        last_x, attempts = self.terrace_portal_stalls or (x, 0)
        if abs(x - last_x) > 9:
            attempts = 0
        if self.terrace_portal_walks >= 8 or attempts >= 2 or abs(offset) <= 12:
            self.action_status = "已到露台出口附近，等待传送或交互提示"
            return False
        seconds = min(.25, max(.08, (abs(offset) - 12) / 470))
        direction = "a" if offset < 0 else "d"
        if not self._terrace_hold_direction(direction, seconds):
            return False
        self.terrace_portal_pending = None
        self.terrace_portal_stalls = (x, attempts + 1)
        self.terrace_portal_walks += 1
        log.info(f"正在靠近露台传送门（{meters} 米，横向差 {offset}）")
        return True

    def _terrace_pass_tutorial_wall(self, wall):
        _, edge, _ = wall
        if edge < 960 and self.terrace_walks < 10:
            seconds = max(.16, min(.65, (960 - edge) / 450))
            if self._move_camera_or_character("a", seconds):
                self.terrace_walks += 1
                log.info(f"正在靠近冲刺教学墙，边缘 {edge}，第 {self.terrace_walks} 次走位")
                return True
            return False
        if self.terrace_dashes >= 3:
            self.action_status = f"冲刺响应未确认，教学墙仍在 {edge}"
            return False
        if self.terrace_dash_wall is not None and abs(edge - self.terrace_dash_wall) > 75:
            return False
        if self._tap_terrace_dash("a"):
            self.terrace_dash_wall = edge
            self.terrace_dashes += 1
            log.info(f"已发送向左短按冲刺输入（墙边缘 {edge}），等待画面验收，第 {self.terrace_dashes} 次")
            return True
        return False

    def _terrace_pass_base(self, base):
        if self.terrace_base is None:
            log.info(f"已验收教学墙灰石破碎，定位剩余底座 {base}")
        self.terrace_base = base
        if not 780 <= base <= 1150 or self.terrace_leaps >= 2:
            self.action_status = f"首墙底座越过未确认，底座位置 {base}"
            return False
        if not self._terrace_leap("a", .72):
            return False
        self.terrace_leaps += 1
        log.info(f"已发送跳过底座的输入（底座位置 {base}），等待画面验收")
        return True

    def _terrace_first_spring(self):
        springs = terrace_spring_course(self.frame[0])
        candidates = [(point, gate) for point, gate in springs if 707 <= point[1] <= 819]
        if len(candidates) != 1 or self.terrace_spring_actions >= 9:
            self.action_status = f"等待弹板检查点，已识别弹板 {candidates}"
            return False
        (spring_x, _), gate = candidates[0]
        self.action_status = f"弹板位置 {spring_x}，通行墙 {gate}"
        if gate and gate[0] < 1100:
            _, edge, open_gap = gate
            if edge < 949:
                operation = "靠近通行墙"
                action = lambda: self._move_camera_or_character("a", max(.17, min(.64, (966 - edge) / 430)))
            elif open_gap:
                operation = "二段跳穿过墙的缺口"
                action = lambda: self._terrace_leap("a", .41, count=2)
            else:
                operation = "向左冲开通行墙"
                action = lambda: self._tap_terrace_dash("a")
        elif 380 <= spring_x <= 1125:
            if gate is None and spring_x < 880:
                return False
            operation = "踏上弹板"
            action = lambda: self._move_camera_or_character("a", min(.95, max(.15, (1109 - spring_x) / 426)))
        else:
            return False
        if self.terrace_spring_attempt is not None:
            previous, previous_x, attempts = self.terrace_spring_attempt
            if previous == operation and abs(previous_x - spring_x) < 15:
                if attempts >= 2:
                    self.action_status = f"{operation}未确认，{self.action_status}"
                    return False
            else:
                attempts = 0
        else:
            attempts = 0
        sent = action()
        if sent:
            self.terrace_spring_actions += 1
            self.terrace_spring_attempt = (operation, spring_x, attempts + 1)
            log.info(f"已发送{operation}的输入（{self.action_status}），等待画面验收")
        return sent

    def _terrace_leap(self, direction, seconds, *, count=1):
        pause_ctl.check_stop()
        if not self._has_focus() or auto.press_key_down(direction) is False:
            return False
        try:
            for index in range(count):
                if index:
                    time.sleep(.09)
                pause_ctl.check_stop()
                if not self._click(self._relative_box(.878, .701, .032, .034)):
                    return False
            time.sleep(seconds)
            pause_ctl.check_stop()
            return self._has_focus()
        finally:
            auto.press_key_up(direction)

    def _terrace_wait_for_bounce(self, initial):
        stalled = False
        if self.terrace_return_probe is not None:
            spring_x, wall_edge, direction = self.terrace_return_probe
            sign = 1 if direction == "d" else -1
            spring_shift = sign * (spring_x - initial.spring[0])
            wall_shift = sign * (wall_edge - initial.wall[2])
            stalled = min(spring_shift, wall_shift) < 16
            self.terrace_return_probe = None
            if not stalled:
                log.info(f"已确认离开原位（{direction}），弹板位移 {spring_shift} 像素，灰墙位移 {wall_shift} 像素")
        if self.terrace_spring_dashes >= 3:
            self.action_status = "弹板冲刺后仍看到灰墙，已达到重试上限"
            return False
        from pyautogui import keyDown, keyUp

        recovery_direction = self._terrace_recovery_direction(initial)
        tracker = TerraceBounceTracker(self.frame[0], initial)
        deadline = time.monotonic() + (.65 if recovery_direction else 2.7)
        approach_started = None
        moving_left = False
        boosted = False
        previous_height = best_height = None
        nearest_edge = initial.wall[2]
        target = None
        latest = None
        try:
            while time.monotonic() < deadline and self._terrace_input_ready():
                # 取帧期间不进入阻塞的暂停卡点，退出时统一释放方向键。
                frame = Screenshot.take_screenshot(auto.window_title)
                if not frame or not self._terrace_input_ready():
                    break
                reading = tracker.read(frame[0])
                if reading is None:
                    break
                latest = frame
                now = time.monotonic()
                edge = reading.wall[2]
                height = reading.height
                nearest_edge = max(nearest_edge, edge)
                if height is not None:
                    best_height = height if best_height is None else max(best_height, height)
                    if reading.ready_to_dash:
                        target = (frame, reading)
                        break
                    rising = height > previous_height + 6 if previous_height is not None else height >= -50
                    if (recovery_direction is None and approach_started is None and edge < 1014
                            and height >= -185 and rising
                            and self.terrace_bounce_approaches < 3 and self._terrace_input_ready()):
                        keyDown("a", _pause=False)
                        moving_left = True
                        approach_started = now
                        self.terrace_bounce_approaches += 1
                        log.info(f"识别到弹板上升（高度差 {height}、灰墙右缘 {edge}），开始向左贴近")
                    if approach_started is not None and not boosted and edge >= 975 and -158 <= height < 126:
                        if moving_left:
                            keyUp("a", _pause=False)
                            moving_left = False
                        self.frame = frame
                        boosted = True
                        if self._terrace_input_ready() and self._click(self._relative_box(.878, .701, .032, .034)):
                            log.info(f"向左贴近后已发送空中补跳（高度差 {height}、灰墙右缘 {edge}）")
                        if edge < 1040 and self._terrace_input_ready():
                            keyDown("a", _pause=False)
                            moving_left = True
                if moving_left and (edge >= 1040 or now - approach_started >= .70):
                    keyUp("a", _pause=False)
                    moving_left = False
                if approach_started is not None and now - approach_started >= 1.31:
                    break
                previous_height = height
                time.sleep(.021)
        finally:
            if moving_left:
                keyUp("a", _pause=False)
        if target is not None:
            return self._terrace_dash_from_bounce(*target)
        if recovery_direction and latest is not None and self._terrace_input_ready():
            current = terrace_spring_wall(latest[0], recovering=True)
            if current is not None and self._terrace_recovery_direction(current) == recovery_direction:
                self.frame = latest
                return self._terrace_return_to_spring(current, recovery_direction, stalled=stalled)
        self.action_status = f"弹板 {initial.spring}，实测最高高度差 {best_height}，最靠近时灰墙右缘 {nearest_edge}"
        if approach_started is not None:
            log.info(f"贴墙后仍未达到冲刺条件。{self.action_status}")
        return approach_started is not None

    def _terrace_jump_from_wall(self):
        if self.terrace_wall_jumps >= 2 or self.terrace_spring_dashes >= 3:
            self.action_status = "墙沿起跳后仍未确认可冲刺高度"
            return False
        if not self._terrace_input_ready() or not self._terrace_leap("a", .02):
            return False
        self.terrace_wall_jumps += 1
        deadline = time.monotonic() + 1.05
        highest = None
        while time.monotonic() < deadline and self._terrace_input_ready():
            frame = Screenshot.take_screenshot(auto.window_title)
            reading = terrace_air_wall(frame[0]) if frame else None
            if reading is not None and reading.height is not None:
                highest = reading.height if highest is None else max(highest, reading.height)
                if reading.ready_to_dash:
                    log.info(f"墙沿接续起跳后已确认冲刺高度（{reading.height}）")
                    return self._terrace_dash_from_bounce(frame, reading)
            time.sleep(.026)
        log.info(f"墙沿接续起跳未到冲刺位置，实测最高高度差 {highest}")
        return True

    def _terrace_dash_from_bounce(self, frame, reading):
        if self.terrace_spring_dashes >= 3:
            self.action_status = "弹板冲刺后仍看到灰墙，已达到重试上限"
            return False
        if not reading.ready_to_dash or not self._terrace_input_ready():
            return False
        self.frame = frame
        if not self._tap_terrace_dash("a"):
            return False
        self.terrace_spring_dashes += 1
        log.info(f"在平台上方 {reading.height}、墙边 {reading.wall[2]} 向左短按冲刺，等待验收")
        self._record_terrace_dash(frame[0], "wall", self.terrace_spring_dashes)
        return True

    def _terrace_clear_roof(self):
        if self.terrace_roof_dashes >= 2 or not self._terrace_input_ready():
            self.action_status = "灰石横梁仍在，等待确认新位置"
            return False
        if self.terrace_roof_dashes == 0:
            log.info("已验收穿过露台灰墙，角色在灰石横梁下方的蓝色平台")
        else:
            if not self._click(self._relative_box(.878, .701, .032, .034)):
                return False
            time.sleep(.12)
            if not self._terrace_input_ready():
                return False
            frame = Screenshot.take_screenshot(auto.window_title)
            if not frame or terrace_roof_channel(frame[0]) is None:
                return False
            self.frame = frame
        if not self._tap_terrace_dash("w"):
            return False
        self.terrace_roof_dashes += 1
        log.info(f"已向上短按冲刺，等待验收灰石横梁，第 {self.terrace_roof_dashes} 次")
        self._record_terrace_dash(self.frame[0], "roof", self.terrace_roof_dashes)
        return True

    def _terrace_enter_arc(self, base):
        if self.terrace_arc_attempts >= 2 or not self._terrace_input_ready():
            self.action_status = "等待确认彩虹弧面后的落点"
            return False
        if self.terrace_arc_attempts == 0:
            log.info("已确认越过灰石横梁，角色在彩虹弧面下端的黄色平台")
            sent = self._terrace_hold_direction("a", min(.76, max(.36, (1240 - base) / 426)))
        else:
            sent = self._tap_terrace_dash("a")
        if not sent:
            return False
        self.terrace_arc_attempts += 1
        log.info(f"正在向左接入彩虹弧面（平台左缘 {base}），等待新的落点")
        self._record_terrace_dash(self.frame[0], "arc", self.terrace_arc_attempts)
        return True

    def _terrace_follow_arc(self):
        if self.terrace_arc_steps >= 5 or not self._terrace_hold_direction("a", .90):
            self.action_status = "已到彩虹弧面，等待确认上端落点"
            return False
        self.terrace_arc_steps += 1
        log.info(f"已确认角色站在彩虹弧面，向左沿弧面行走，第 {self.terrace_arc_steps} 段")
        self._record_terrace_dash(self.frame[0], "ramp", self.terrace_arc_steps)
        return True

    def _terrace_approach_exit_wall(self, edge):
        if self.terrace_exit_approaches >= 12 or (self.terrace_exit_edge is not None and
                                                edge <= self.terrace_exit_edge + 12):
            self.action_status = "蓝灰墙距离未缩短，暂停走位"
            return False
        seconds = min(.74, max(.12, (988 - edge) / 426))
        if not self._terrace_hold_direction("a", seconds):
            return False
        self.terrace_exit_edge = edge
        self.terrace_exit_approaches += 1
        log.info(f"已在木地板确认蓝灰墙，向左靠近（墙边缘 {edge}）")
        self._record_terrace_dash(self.frame[0], "exit-wall", self.terrace_exit_approaches, left=.004)
        return True

    def _terrace_jump_exit_wall(self, wall):
        if self.terrace_exit_jumps >= 4:
            self.action_status = "木地板蓝灰墙的跳跃尝试已用完"
            return False
        tracker = TerraceBounceTracker(self.frame[0], wall)
        if not self._terrace_input_ready() or not self._terrace_leap("a", .02, count=2):
            return False
        self.terrace_exit_jumps += 1
        deadline = time.monotonic() + 1.15
        highest = None
        while time.monotonic() < deadline and self._terrace_input_ready():
            frame = Screenshot.take_screenshot(auto.window_title)
            reading = tracker.read(frame[0]) if frame else None
            if reading is not None and reading.height is not None:
                height = reading.height
                highest = height if highest is None else max(highest, height)
                if 982 <= reading.wall[2] <= 1100 and height >= 52:
                    self.frame = frame
                    if self._tap_terrace_dash("a"):
                        self.terrace_exit_edge = None
                        log.info(f"二段跳到灰石高度（与底座相差 {height}），向左短按冲刺")
                        self._record_terrace_dash(frame[0], "exit-dash", self.terrace_exit_jumps, left=.004)
                        return True
                    break
            time.sleep(.026)
        log.info(f"蓝灰墙前二段跳后未确认可冲刺站位，已读到的最大高度差 {highest}")
        return True

    def _terrace_reach_orb(self, reading):
        left, top, right, _ = reading.platform
        height = top - reading.trail_y
        if right < 1008 and -220 <= height <= -44:
            phase = "approach"
            operation = "向左靠近橙色起跳平台"
            sent = lambda: self._terrace_hold_direction("a", min(.75, max(.12, (1025 - right) / 426)))
        elif 1008 <= right <= 1310 and -220 <= height <= -44:
            phase = "platform"
            operation = "向左跳上橙色起跳平台"
            sent = lambda: self._terrace_leap("a", .38)
        elif left <= 1120 <= right and 34 <= height <= 123:
            phase = "orb"
            operation = "从橙色平台跳向首个冲刺球"
            seconds = min(1.10, max(.20, (1100 - reading.orb[0]) / 426 - .20))
            sent = lambda: self._terrace_leap("a", seconds, count=2)
        else:
            self.action_status = f"等待橙色平台或冲刺球前的稳定落点（高度差 {height}）"
            return False
        if self.terrace_orb_moves >= 8 or (self.terrace_orb_last is not None and phase == self.terrace_orb_last[0]
                                          and abs(right - self.terrace_orb_last[1]) < 11):
            self.action_status = f"{operation}后位置未更新，等待重新确认"
            return False
        if not self._terrace_input_ready() or not sent():
            return False
        self.terrace_orb_moves += 1
        self.terrace_orb_last = (phase, right)
        log.info(f"{operation}（平台右缘 {right}，高度差 {height}，冲刺球 {reading.orb}）")
        self._record_terrace_dash(self.frame[0], phase, self.terrace_orb_moves, left=.004)
        return True

    def _terrace_dash_orb_wall(self, reading):
        wall = reading.wall
        previous = self.terrace_orb_wall_pending
        self.terrace_orb_wall_pending = wall
        if previous is None or max(abs(a - b) for a, b in zip(wall, previous)) > 18:
            self.action_status = "正在确认冲刺球之间的灰墙"
            return False

        attempts = 0
        if self.terrace_orb_wall_attempt is not None:
            last_wall, last_attempts = self.terrace_orb_wall_attempt
            if max(abs(a - b) for a, b in zip(wall, last_wall)) <= 24:
                attempts = last_attempts
        if attempts >= 2 or self.terrace_orb_wall_dashes >= 9:
            self.action_status = "冲刺球之间的灰墙仍在，等待新的站位"
            return False
        if not self._tap_terrace_dash("a"):
            return False
        self.terrace_orb_wall_pending = None
        self.terrace_orb_wall_attempt = (wall, attempts + 1)
        self.terrace_orb_wall_dashes += 1
        log.info(f"已确认角色悬在冲刺球之间（灰墙右缘 {wall[2]}），向左短按冲刺")
        self._record_terrace_dash(self.frame[0], "orb-wall", self.terrace_orb_wall_dashes, left=.004)
        return True

    def _terrace_launch_from_springs(self, reading):
        dx = reading.orb[0] - 1098
        if abs(dx) > 28:
            self.action_status = f"正在对准弹板上方的冲刺球（横向差 {dx}）"
            if self.terrace_lift_walks >= 7 or not self._terrace_hold_direction(
                    "a" if dx < 0 else "d", min(.47, max(.09, abs(dx) / 426))):
                return False
            self.terrace_lift_walks += 1
            log.info(self.action_status)
            self._record_terrace_dash(self.frame[0], "lift-align", self.terrace_lift_walks, left=.004)
            return True
        if self.terrace_lift_launches >= 3:
            self.action_status = "弹板上冲后仍在同一区域，已达到尝试上限"
            return False
        deadline = time.monotonic() + 2.0
        frame = self.frame
        while time.monotonic() < deadline and self._terrace_input_ready():
            if reading is not None and abs(reading.orb[0] - 1098) <= 36 and reading.trail_y is not None:
                if reading.spring_y - reading.trail_y >= 350:
                    self.frame = frame
                    aimed = self._hold_terrace_dash_up()
                    if aimed is None:
                        return False
                    self.terrace_lift_launches += 1
                    log.info(f"从弹板高点向上蓄力冲刺（球 {reading.orb}，高度 {reading.trail_y}）")
                    self._record_terrace_dash(frame[0], "lift-dash", self.terrace_lift_launches, left=.004, aimed=aimed[0])
                    return True
            time.sleep(.028)
            frame = Screenshot.take_screenshot(auto.window_title)
            reading = terrace_orb_lift(frame[0]) if frame else None
        self.action_status = "等待弹板将角色弹到可上冲的高度"
        return False

    def _hold_terrace_dash_up(self):
        from pyautogui import keyDown, keyUp, mouseDown, mouseUp, moveTo

        if not self._terrace_input_ready():
            return None
        box = self._relative_box(.791, .779, .025, .033)
        x, y = auto.calculate_click_position(box, (random.randint(-3, 3), random.randint(-3, 3)))
        moveTo(x, y, duration=.09, _pause=False)
        if not self._terrace_input_ready():
            return None
        keyDown("w", _pause=False)
        try:
            mouseDown(button="right", _pause=False)
            try:
                start = time.monotonic()
                aimed = None
                while self._terrace_input_ready():
                    elapsed = time.monotonic() - start
                    if elapsed >= .62:
                        return (aimed,)
                    if aimed is None and elapsed >= .40:
                        shot = Screenshot.take_screenshot(auto.window_title)
                        aimed = shot[0] if shot else None
                    time.sleep(.024)
                return None
            finally:
                mouseUp(button="right", _pause=False)
        finally:
            keyUp("w", _pause=False)

    @staticmethod
    def _terrace_recovery_direction(reading):
        if reading.spring[0] > 1215 and reading.wall[2] >= 1014:
            return "d"
        if reading.spring[0] < 1015:
            return "a"
        return None

    def _terrace_return_to_spring(self, reading, direction, *, stalled):
        spring_x = int(reading.spring[0])
        if self.terrace_spring_returns >= 4:
            self.action_status = f"回弹板未确认，已用完走位和脱困尝试（弹板 {spring_x}）"
            return False
        if not self._terrace_input_ready():
            return False
        seconds = min(.54, abs(spring_x - 1110) / 426)
        if stalled and direction == "d":
            sent = self._terrace_leap(direction, min(.12, seconds))
            action = "向右跳离墙沿"
        else:
            sent = self._terrace_hold_direction(direction, seconds)
            action = "向右回到弹板" if direction == "d" else "向左回到弹板"
        if not sent:
            return False
        self.terrace_spring_returns += 1
        self.terrace_return_probe = (spring_x, reading.wall[2], direction)
        self.action_status = f"已发送{action}，等待弹板及灰墙位移（弹板 {spring_x}）"
        log.info(self.action_status)
        return True

    def _terrace_hold_direction(self, direction, seconds):
        from pyautogui import keyDown, keyUp

        if not self._terrace_input_ready():
            return False
        deadline = time.monotonic() + seconds
        keyDown(direction, _pause=False)
        try:
            while self._terrace_input_ready():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return True
                time.sleep(min(.025, remaining))
            return False
        finally:
            keyUp(direction, _pause=False)

    def _terrace_input_ready(self):
        pause_ctl.check_stop()
        return not pause_ctl.is_paused() and self._has_focus()

    def _tap_terrace_dash(self, direction):
        from pyautogui import keyDown, keyUp, mouseDown, mouseUp, moveTo

        box = self._relative_box(.791, .779, .025, .033)
        x, y = auto.calculate_click_position(box, (random.randint(-3, 3), random.randint(-3, 3)))
        if not self._terrace_input_ready():
            return False
        moveTo(x, y, duration=.09, _pause=False)
        if not self._terrace_input_ready():
            return False
        # PC 版短按冲刺根据方向键确定方向。
        keyDown(direction, _pause=False)
        try:
            time.sleep(.10)
            if not self._terrace_input_ready():
                return False
            mouseDown(button="right", _pause=False)
            try:
                time.sleep(.07)
            finally:
                mouseUp(button="right", _pause=False)
            return self._terrace_input_ready()
        finally:
            keyUp(direction, _pause=False)

    def _relative_box(self, x, y, width, height):
        image, bounds, scale = self.frame

        def point(px, py):
            return bounds[0] + round(px * image.width / scale), bounds[1] + round(py * image.height / scale)

        return point(x, y), point(x + width, y + height)

    def _record_terrace_dash(self, before, section, attempt, *, left=.18, right=.81, aimed=None, flight=(), landing=False):
        trace = [("before", before)]
        if aimed is not None:
            trace.append(("aimed", aimed))
        trace.extend(flight)
        stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{section}-{attempt}"
        timings = [("released", .11), ("settled", .36)]
        if landing:
            timings.append(("landing", 1.10))
        for phase, delay in timings:
            time.sleep(delay)
            if not self._terrace_input_ready():
                break
            shot = Screenshot.take_screenshot(auto.window_title)
            if shot:
                trace.append((phase, shot[0]))
        trace_dir = Path(error_screenshots_dir())
        try:
            trace_dir.mkdir(parents=True, exist_ok=True)
            for phase, image in trace:
                width, height = image.size
                image.crop((round(left * width), round(.09 * height), round(right * width),
                            round(.86 * height))).save(trace_dir / f"terrace-{stamp}-{phase}.png")
        except OSError as error:
            log.warning(f"露台冲刺诊断图保存失败：{error}")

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

    def _phone_reply(self):
        if not phone_reply_row(self.frame[0], Crop.PHONE_MSG) or not self._match(PHONE_THREAD):
            return None
        previous = auto.ocr_result
        try:
            with self._crop(Crop.PHONE_MSG):
                auto.perform_ocr()
                label = "".join(text.strip() for _, (text, confidence) in auto.ocr_result if confidence >= .75)
                if not label:
                    return None
                x, y, _, _ = auto.screenshot_pos
                scale = auto.screenshot_scale_factor
                target = (x, y), (x + round(auto.screenshot.width / scale), y + round(auto.screenshot.height / scale))
                return label, target
        finally:
            auto.ocr_result = previous

    def _watch_field_report(self, close_phone, now):
        self.movie_present = now
        complete = bool(self._match(FIELD_REPORT_TAIL))
        candidate = "close-field-report" if complete else "scroll-field-report"
        if self.movie_pending is None or self.movie_pending[0] != candidate:
            self.movie_pending = candidate, now
            return
        if now - self.movie_pending[1] < (3.0 if complete else 2.0):
            return
        if complete:
            if candidate not in self.movie_acted and self._click(close_phone):
                self.movie_acted.add(candidate)
                self.action_status = "已读完外勤专员短信，继续播放剧情"
                log.info(self.action_status)
            return
        if self.field_report_scrolls >= 2:
            self.action_status = "等待识别外勤专员短信的末条消息"
            return
        pane = self._match(FIELD_REPORT_LINK) or self._relative_box(*FIELD_REPORT_LINK.crop)
        (left, top), (right, bottom) = pane
        if auto.mouse_move((left + right) // 2, (top + bottom) // 2) is False or not self._has_focus():
            return
        if auto.mouse_scroll(2, direction=-1) is not False:
            self.field_report_scrolls += 1
            self.movie_pending = None
            self.action_status = "已翻阅外勤专员短信，等待末条消息"
            log.info(self.action_status)

    def play_story(self):
        """让游戏自动播完语音和过场。仅对已识别的控件或对话选项发送输入。"""
        if self.frame is None or not self._has_focus():
            self.movie_pending = None
            return
        now = time.monotonic()
        close_phone = self._match(PHONE_CLOSE)
        if not close_phone:
            self.field_report_active = False
            self.field_report_scrolls = 0
        elif self.field_report_active or self._match(FIELD_REPORT_PHONE_SCENE):
            self.field_report_active = True
            self._watch_field_report(close_phone, now)
            return
        if close_phone and self._match(PHONE_FINISHED):
            self.movie_present = now
            if self.movie_pending is None or self.movie_pending[0] != "close-phone":
                self.movie_pending = "close-phone", now
            elif (now - self.movie_pending[1] >= CHOICE_DELAY and "close-phone" not in self.movie_acted
                  and self._click(close_phone)):
                self.movie_acted.add("close-phone")
                log.info("短信已显示对话结束，关闭短信并继续播放剧情")
            return
        if reply := self._phone_reply():
            label, target = reply
            candidate = "phone-reply", label
            self.movie_present = now
            if self.movie_pending is None or self.movie_pending[0] != candidate:
                self.movie_pending = candidate, now
            elif (now - self.movie_pending[1] >= CHOICE_DELAY and candidate not in self.movie_acted
                  and self._click(target)):
                self.movie_acted.add(candidate)
                self.action_status = "已选择剧情短信回复"
                log.info(self.action_status)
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
        jump_reward = self.frame is not None and self.jump_claimed and self._jump_reward()
        if self.frame is None:
            frame = ChestFrame("unknown")
        elif jump_reward:
            frame = ChestFrame("jump", reward=True)
        elif self.jump_claimed and self._match(JUMP_TITLE) and self._match(JUMP_BUTTON):
            exit_prompt = self._nearby_interaction(JUMP_RETURN_PROMPTS, exact=True)
            frame = ChestFrame("jump", jump_command="exit-jump" if exit_prompt else None)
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
    if driver.frame is None or frame.scene not in (
            *BOARD_NAMES, "field", "jump", "map", "treasure-map", "manual-puzzle", "bag", "consumables"):
        progress(ai_status="no_frame")
        return None
    if expected and (frame.scene != "field" or frame.area != expected.area or not frame.marker):
        progress(ai_status="no_frame")
        return None
    image = driver.frame[0]
    if frame.scene in ("bag", "consumables"):
        # 保留物品网格和详情，裁掉顶部与底部的账号信息区域。
        width, height = image.size
        image = image.crop((round(width * .05), round(height * .09), round(width * .985), int(height * .95)))
        fallback = dict(fallback, scene=frame.scene)
        allow_move = False
    progress(ai_status="waiting")
    try:
        status, advice = ask_vision(endpoint, key, model, image, fallback,
                                    allow_move=allow_move, check=pause_ctl.checkpoint)
    except RunStopRequested:
        progress(ai_status="cancelled")
        raise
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
                try:
                    moved = driver.ai_detour(frame, advice.move, check=pause_ctl.checkpoint, clock=active_clock)
                except RunStopRequested:
                    progress(ai_status="cancelled")
                    raise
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
