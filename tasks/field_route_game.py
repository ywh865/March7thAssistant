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
from tasks.field_routes import Landmark, load_route, run_route
from utils.autoplot_config import Crop, Img, Threshold
from utils.paths import data_dir
from utils.pause import pause_ctl


FIELD = Landmark("image", "./assets/images/screen/main.png", (0, 0, 1, 1), threshold=0.90)
CONTINUE = Landmark("image", Img.CONTINUE, Crop.DIALOG_CONTINUE, threshold=Threshold.CONTINUE_MATCH)
HIDE = Landmark("image", Img.HIDE, Crop.DIALOG_HIDE, threshold=Threshold.HIDE_MATCH)
OPTION = Landmark("image", Img.SELECT, Crop.DIALOG_OPTIONS, threshold=Threshold.SELECT_MATCH)
AUTO_BATTLE_OFF = Landmark("image", Img.NOT_AUTO, Crop.NOT_AUTO, threshold=Threshold.NOT_AUTO_MATCH)
PLAY_DELAY = 4.0


class WindowsRouteDriver:
    def __init__(self, controller):
        self.controller = controller
        self.frame = None
        self.matches = {}
        self.ocr_by_crop = {}
        self.ready_since = None
        self.ready_kind = None
        self.battle_toggled = False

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
                if landmark.kind == "image":
                    match = auto.find_element(landmark.target, "image", landmark.threshold, take_screenshot=False)
                else:
                    if landmark.crop not in self.ocr_by_crop:
                        auto.perform_ocr()
                        self.ocr_by_crop[landmark.crop] = auto.ocr_result
                    auto.ocr_result = self.ocr_by_crop[landmark.crop]
                    match = auto.find_element(landmark.target, "text", include=landmark.include,
                                              take_screenshot=False, need_ocr=False)
            self.matches[landmark] = match
        return self.matches[landmark]

    def observe(self, landmarks):
        self.frame = None
        self.matches.clear()
        self.ocr_by_crop.clear()
        if not self._has_focus():
            self.ready_since = None
            return set()
        try:
            with screenshot_retry_timeout(1):
                self.frame = auto.take_screenshot()
        except RuntimeError as error:
            log.debug(f"暂时无法读取跑图画面，等待重试：{error}")
            self.ready_since = None
            return set()
        return {landmark for landmark in landmarks if self._match(landmark)}

    def _click(self, box):
        if not box or not self._has_focus():
            return False
        (left, top), (right, bottom) = box
        # 在识别到的按钮中心附近取点，避免点到边缘或邻近按钮。
        dx, dy = max(0, right - left) // 6, max(0, bottom - top) // 6
        offset = random.randint(-dx, dx), random.randint(-dy, dy)
        return auto.click_element_with_pos(box, offset=offset, press_duration=0.12)

    def act(self, action):
        if not self._has_focus() or self.frame is None:
            return False
        if action.kind == "watch":
            return True
        if action.kind == "click":
            return self._click(self._match(action.target))
        if not self._match(FIELD) or not self._has_focus():
            return False
        key = action.key
        if action.kind == "interact":
            key = cfg.get_game_hotkey("hotkey_interact", "f")
        elif action.kind == "navigate" and key == "m":
            key = cfg.get_game_hotkey("hotkey_map", "m")
        return auto.press_key(key, action.seconds) is not False

    def play_story(self):
        """只推进已显示的对话和默认选项，切片、加载及未知画面留给游戏。"""
        if self.frame is None or not self._has_focus():
            self.ready_since = None
            return
        battle_off = self._match(AUTO_BATTLE_OFF)
        if battle_off:
            self.ready_since = None
            if not self.battle_toggled and self._has_focus():
                self.battle_toggled = auto.press_key(cfg.get_game_hotkey("hotkey_auto_battle", "v")) is not False
            return
        self.battle_toggled = False

        # 有选项时只选普通对话选项，不点通用确认、跳过或退出按钮。
        kind = OPTION
        target = self._match(kind) if self._match(HIDE) else None
        if not target:
            kind = CONTINUE
            target = self._match(kind)
        now = time.monotonic()
        if not target:
            self.ready_since = None
        elif self.ready_since is None or self.ready_kind != kind:
            self.ready_since = now
            self.ready_kind = kind
        elif now - self.ready_since >= PLAY_DELAY:
            self._click(target)
            self.ready_since = None


def run(mode, run_session):
    path = Path(data_dir()) / "field_routes" / f"{mode}.json"
    if mode == "story" and not path.exists():
        path = Path("assets/field_routes/story.json")
    try:
        route = load_route(path, mode)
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
    result = run_route(
        route, WindowsRouteDriver(controller), check=pause_ctl.checkpoint, report=log.info,
        clock=lambda: time.monotonic() - pause_ctl.paused_seconds,
    )
    if result.ok:
        log.info(result.message)
    else:
        log.warning(result.message)
        run_session.note(reason="field_route_checkpoint_unverified", error=result.message)
    return result.ok
