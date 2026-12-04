import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import numpy as np
from PIL import Image, ImageDraw

import tasks
from module.field_route_ai import Advice
from tasks.field_chests import COMPASS_PUZZLE, JUMP_PUZZLE, ChestCount, ChestFrame, run_hunt
from tasks.field_route_vision import (
    QuestSteering, SideScrollSteering, TerraceBounce, TerraceBounceTracker, TerraceSpringWall, chest_reading, fraction_label, interaction_row, phone_reply_row, quest_reading,
    jump_gate_prompt_row, minimap_search_area, story_exit_gate, story_jump_gate, terrace_air_wall, terrace_arc_base,
    terrace_arc_surface,
    terrace_exit_wall,
    TerraceOrbLift, TerraceRoofPipe, terrace_jump_base, terrace_jump_wall, terrace_orb_lift, terrace_orb_wall,
    TerraceReturnExit, TerraceReturnTakeoff, terrace_return_console, terrace_return_exit, terrace_return_takeoff,
    terrace_return_track,
    terrace_roof_channel, terrace_roof_pipe,
    TerraceDeckPickup, TerraceShaftCrown, TerraceShaftIce, TerraceShaftPlatform, TerraceUpgradeGate, terrace_deck_pickup, terrace_portal,
    terrace_shaft_bounce_peak, terrace_shaft_crown, terrace_shaft_entry, terrace_shaft_fork, terrace_shaft_ice,
    terrace_shaft_platform, terrace_shaft_portal, terrace_spring_course,
    terrace_spring_wall, terrace_upgrade_gate, terrace_upgrade_portal, terrace_window_order,
    TERRACE_WINDOW_TOP_LEFT, TERRACE_WINDOW_TOP_RIGHT, TERRACE_WINDOW_BOTTOM, treasure_tool_box,
)
from tasks.field_routes import (
    Action, FIELD_REPORT_PHONE_SCENE, Landmark, Result, RouteError, TERRACE_RETURN_SCENE, load_route, run_route,
    select_puzzle_route,
)
from utils.pause import PauseController, RunStopRequested


def load_windows_route_entry(game, directory=None):
    repo = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("field_route_entry_under_test", repo / "tasks/field_route_game.py")
    entry = importlib.util.module_from_spec(spec)
    stubs = {
        "win32gui": SimpleNamespace(GetForegroundWindow=lambda: 0),
        "module.automation": SimpleNamespace(auto=Mock()),
        "module.automation.automation": SimpleNamespace(screenshot_retry_timeout=Mock()),
        "module.automation.screenshot": SimpleNamespace(Screenshot=Mock()),
        "module.config": SimpleNamespace(cfg=Mock()),
        "module.logger": SimpleNamespace(log=Mock()),
        "utils.paths": SimpleNamespace(data_dir=lambda: directory, error_screenshots_dir=Mock()),
    }
    with patch.dict(sys.modules, stubs), patch.object(tasks, "game", game, create=True):
        spec.loader.exec_module(entry)
    entry.terrace_shaft_ice = Mock(return_value=None)
    entry.terrace_shaft_portal = Mock(return_value=None)
    entry.terrace_roof_pipe = Mock(return_value=None)
    entry.terrace_return_exit = Mock(return_value=None)
    return entry


def marker(text):
    return {"text": text, "crop": [0.1, 0.2, 0.3, 0.2]}


def definition(mode="story", action=None):
    return {
        "schema": 1, "mode": mode, "title": "路线", "anchor": "起点",
        "steps": [{"when": [marker("起点")], "action": action or {"kind": "interact"}, "timeout": 8}],
        "verify": [marker("新任务" if mode == "story" else "本箱奖励")],
        "evidence": "确认完成",
    }


class Playback:
    def __init__(self, scenes, *, input_ok=True):
        self.scenes = iter(scenes)
        self.scene = set()
        self.now = 0.0
        self.actions = []
        self.scans = []
        self.story_ticks = 0
        self.input_ok = input_ok

    def observe(self, landmarks):
        self.scans.append({landmark.target for landmark in landmarks})
        self.scene = next(self.scenes, self.scene)
        return {landmark for landmark in landmarks if landmark.target in self.scene}

    def act(self, action):
        self.actions.append(action)
        return self.input_ok

    def play_story(self):
        self.story_ticks += 1

    def sleep(self, seconds):
        self.now += seconds


class ChestPlayback(Playback):
    def observe_chest(self, region):
        self.scene = next(self.scenes, self.scene)
        return self.scene

    def act_chest(self, command):
        self.actions.append(command)
        return True

    def run(self):
        return run_hunt(self, check=lambda: None, report=lambda _: None, clock=lambda: self.now, sleep=self.sleep)


class FieldRouteTest(unittest.TestCase):
    def read(self, data):
        with TemporaryDirectory() as directory:
            route_file = Path(directory) / "route.json"
            route_file.write_text(json.dumps(data), encoding="utf-8")
            return load_route(route_file, data["mode"])

    def drive(self, data, scenes, *, input_ok=True, check=lambda: None):
        playback = Playback(scenes, input_ok=input_ok)
        result = run_route(self.read(data), playback, check=check, report=lambda _: None,
                           clock=lambda: playback.now, sleep=playback.sleep)
        return result, playback

    def test_story_waits_for_new_objective_and_does_not_reissue_interact(self):
        result, playback = self.drive(definition(), [{"起点"}] * 4 + [set()] * 4 + [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual(len(playback.actions), 1)
        self.assertEqual(playback.actions[0].kind, "interact")
        self.assertGreater(playback.story_ticks, 0)

    def test_chest_must_show_receipt_instead_of_just_losing_prompt(self):
        result, playback = self.drive(definition("chest"), [{"起点"}] * 4 + [set()])
        self.assertFalse(result.ok)
        self.assertEqual(result.completed, 0)
        self.assertEqual(len(playback.actions), 1)
        self.assertEqual(playback.story_ticks, 0)

    def test_chest_positive_receipt_finishes_the_route(self):
        result, playback = self.drive(definition("chest"), [{"起点"}] * 4 + [{"本箱奖励"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual(result.completed, 1)
        self.assertEqual(len(playback.actions), 1)

    def test_single_frame_receipt_does_not_finish(self):
        result, _ = self.drive(definition("chest"), [{"起点"}] * 4 + [{"本箱奖励"}, set()])
        self.assertFalse(result.ok)

    def test_navigation_retries_after_guard_returns(self):
        data = definition(action={"kind": "navigate", "key": "m"})
        result, playback = self.drive(data, [{"起点"}] * 4 + [set()] * 7 + [{"起点"}] * 2 + [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual(len(playback.actions), 2)

    def test_navigation_does_not_retry_in_unknown_state(self):
        data = definition(action={"kind": "navigate", "key": "m"})
        result, playback = self.drive(data, [{"起点"}] * 4 + [set()])
        self.assertFalse(result.ok)
        self.assertEqual(len(playback.actions), 1)

    def test_story_navigation_walks_from_the_same_objective_when_navigation_has_no_effect(self):
        data = definition(action={"kind": "navigate", "key": "v"})
        data["steps"][0].update(when=[marker("登车"), marker("任务追踪")], unchanged_to=3)
        data["steps"].extend([
            {"when": [marker("任务地图")], "action": {"kind": "watch"}},
            {"when": [marker("登车")], "action": {"kind": "approach", "search": True}, "resume": False},
        ])
        field = {"登车", "任务追踪"}
        result, playback = self.drive(data, [field] * 20 + [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual([action.kind for action in playback.actions[:3]], ["navigate", "navigate", "approach"])

        result, playback = self.drive(data, [field] * 4 + [set()])
        self.assertFalse(result.ok)
        self.assertEqual([action.kind for action in playback.actions], ["navigate"])

    def test_resumes_at_later_check_point_without_replaying_an_input(self):
        data = definition("chest")
        data["steps"].insert(0, {"when": [marker("走廊入口")],
                                  "action": {"kind": "move", "key": "w", "seconds": 0.4}})
        result, playback = self.drive(data, [{"起点"}] * 4 + [{"本箱奖励"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual(result.completed, 2)
        self.assertEqual([action.kind for action in playback.actions], ["interact"])

    def test_unconfirmed_input_does_not_enable_story_controls(self):
        result, playback = self.drive(definition(), [{"起点"}], input_ok=False)
        self.assertFalse(result.ok)
        self.assertEqual(playback.story_ticks, 0)

    def test_story_click_plays_during_a_confirmed_transition(self):
        data = definition(action={"kind": "click", "landmark": 2})
        data["steps"][0]["when"].append(marker("按钮"))
        scenes = ([{"起点", "按钮"}] * 4 + [set()] * 4 + [{"新任务"}] * 2)
        for play_after, input_ok, expected in ((False, True, False), (True, False, False), (True, True, True)):
            with self.subTest(play_after=play_after, input_ok=input_ok):
                data["steps"][0]["play_after"] = play_after
                _, playback = self.drive(data, scenes, input_ok=input_ok)
                self.assertEqual(playback.story_ticks > 0, expected)

    def test_story_reading_page_waits_and_reconfirms_its_title_before_closing(self):
        data = definition(action={"kind": "back"})
        data["steps"][0].update(when=[marker("快捷阅读"), marker("专属标题")], read_for=2, play_after=True)
        playback = Playback([])
        input_times = []

        def observe(landmarks):
            if input_times:
                visible = {"新任务"} if playback.now >= input_times[0] + 1.2 else set()
            else:
                visible = {"快捷阅读"}
                if not 1.4 <= playback.now < 2.4:
                    visible.add("专属标题")
            return {landmark for landmark in landmarks if landmark.target in visible}

        def act(action):
            input_times.append(playback.now)
            return Playback.act(playback, action)

        playback.observe = observe
        playback.act = act
        result = run_route(self.read(data), playback, check=lambda: None, report=lambda _: None,
                           clock=lambda: playback.now, sleep=playback.sleep)
        self.assertTrue(result.ok)
        self.assertEqual([action.key for action in playback.actions], ["esc"])
        self.assertGreaterEqual(input_times[0], 4.8)
        self.assertGreater(playback.story_ticks, 0)

    def test_story_reading_page_requires_time_to_confirm_the_next_checkpoint(self):
        data = definition(action={"kind": "back"})
        data["steps"][0].update(when=[marker("快捷阅读"), marker("专属标题")], read_for=8)
        with self.assertRaisesRegex(RouteError, "timeout"):
            self.read(data)

    def test_ambiguous_start_does_not_issue_input(self):
        result, playback = self.drive(definition(), [{"起点", "新任务"}])
        self.assertFalse(result.ok)
        self.assertFalse(playback.actions)

    def test_grouped_scan_preserves_all_positive_groups_and_guard_evidence(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._capture_route_frame = Mock(return_value=True)
        shared = Landmark("text", "同一区域", (.01, .01, .1, .1))
        absent = Landmark("text", "另一处区域", shared.crop)
        first = Landmark("text", "首个检查点", (.1, .1, .2, .2))
        other = Landmark("text", "其他检查点", first.crop)
        irrelevant = Landmark("text", "无关按钮", (.5, .5, .2, .2))
        guard = Landmark("text", "遮挡", (.4, .4, .2, .2))
        always = Landmark("text", "弹窗", (.6, .6, .2, .2))
        driver._match = Mock(side_effect=lambda mark: mark not in {absent, irrelevant})
        visible = driver.observe_checkpoints(
            (({shared, first}, {guard}), ({shared, other}, set()), ({absent, irrelevant}, set())), {always}
        )
        self.assertEqual(visible, {shared, first, other, guard, always})
        self.assertNotIn(call(irrelevant), driver._match.call_args_list)
        driver._capture_route_frame.assert_called_once()

    def test_grouped_transition_defers_later_checkpoints_until_the_current_pair_is_absent(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._capture_route_frame = Mock(return_value=True)
        current, destination, later, overlay = (Landmark("text", name, (.1, .1, .2, .2))
                                                 for name in ("当前", "下一处", "后续", "遮挡"))
        groups = (({current}, {overlay}), ({destination}, set()))
        lookahead = (({later}, set()),)
        for active, expected, should_scan in (({current, later}, {current}, False),
                                               ({destination, later}, {destination}, False),
                                               ({current, overlay, later}, {current, overlay, later}, True),
                                               ({later}, {later}, True)):
            with self.subTest(active=active):
                driver._match = Mock(side_effect=lambda mark: mark in active)
                visible = driver.observe_checkpoints(groups, {overlay}, lookahead=lookahead)
                self.assertEqual(visible, expected)
                self.assertEqual(call(later) in driver._match.call_args_list, should_scan)

    def test_route_backs_out_of_an_unbound_teleport_prompt_and_reenters_from_map(self):
        data = definition()
        prompt = [marker("是否传送至附近"), marker("确认")]
        data["entry_recovery"] = [prompt]
        data["steps"] = [
            {"when": [marker("任务卡"), marker("前往")], "action": {"kind": "click", "landmark": 2}},
            {"when": prompt, "action": {"kind": "click", "landmark": 2}, "resume": False},
        ]
        result, playback = self.drive(data, [{"是否传送至附近", "确认"}] * 2 + [{"任务卡", "前往"}] * 4
                                      + [{"是否传送至附近", "确认"}] * 4 + [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual([action.kind for action in playback.actions], ["back", "click", "click"])
        self.assertEqual(playback.actions[-1].target.target, "确认")

    def test_generic_prompt_cannot_be_accepted_without_the_transition(self):
        data = definition()
        data["steps"].append({"when": [marker("是否传送至附近"), marker("确认")],
                              "action": {"kind": "click", "landmark": 2}, "resume": False})
        result, playback = self.drive(data, [{"起点"}] * 2 + [{"是否传送至附近", "确认"}] * 3)
        self.assertFalse(result.ok)
        self.assertFalse(playback.actions)

    def test_text_button_requires_exact_text_and_a_separate_guard(self):
        data = definition(action={"kind": "click", "landmark": 2})
        data["steps"][0]["when"].append({**marker("打开"), "include": True})
        with self.assertRaises(RouteError):
            self.read(data)
        data["steps"][0]["when"][1]["include"] = False
        self.assertEqual(self.read(data).steps[0].action.target.target, "打开")

    def test_stop_checkpoint_prevents_an_about_to_be_sent_input(self):
        calls = 0

        class StopRequested(BaseException):
            pass

        def check():
            nonlocal calls
            calls += 1
            if calls == 5:
                raise StopRequested

        with self.assertRaises(StopRequested):
            self.drive(definition(), [{"起点"}], check=check)

    def test_resume_rechecks_frames_before_sending_an_input(self):
        playback = Playback([{"起点"}] * 4 + [set()] * 30)
        calls = 0
        paused = 0.0

        def check():
            nonlocal calls, paused
            calls += 1
            if calls == 5:
                paused = 10.0

        result = run_route(self.read(definition()), playback, check=check, report=lambda _: None,
                           clock=lambda: playback.now, sleep=playback.sleep, pause_time=lambda: paused)
        self.assertFalse(result.ok)
        self.assertEqual(playback.actions, [])

    def test_fraction_accepts_spacing_but_not_other_counters(self):
        self.assertTrue(fraction_label("告别 ０ / ３", "0/3"))
        self.assertFalse(fraction_label("10/30", "0/3"))
        self.assertFalse(fraction_label("0/30", "0/3"))

    def test_hunt_uses_a_marker_with_small_frame_to_frame_jitter(self):
        area = "妖都"
        baseline = ChestFrame("field", area=area)
        before = ChestFrame("map", count=ChestCount(area, 23, 30))
        first = ChestFrame("field", area=area, marker=((976, 416), 11))
        second = ChestFrame("field", area=area, marker=((968, 424), 12))
        prompt = ChestFrame("field", area=area, prompt="普通战利品")
        after = ChestFrame("map", count=ChestCount(area, 24, 30))
        playback = ChestPlayback([baseline] * 2 + [before] * 2 + [first, second]
                                 + [prompt] * 2 + [baseline] * 17 + [after] * 2)
        result = playback.run()
        self.assertTrue(result.ok)
        self.assertEqual(result.after.opened, 24)
        self.assertEqual(playback.actions, ["open-map", "close-map", "move", "open-chest", "open-map"])

    def test_hunt_scrolls_selects_and_uses_only_after_confirming_the_tool(self):
        area = "妖都"
        field = ChestFrame("field", area=area)
        before = ChestFrame("map", count=ChestCount(area, 23, 30))
        bag = ChestFrame("bag")
        no_match = ChestFrame("consumables")
        found = ChestFrame("consumables", tool="available")
        ready = ChestFrame("consumables", tool="ready")
        prompt = ChestFrame("field", area=area, prompt="普通战利品")
        after = ChestFrame("map", count=ChestCount(area, 24, 30))
        playback = ChestPlayback([field] * 2 + [before] * 2 + [field] * 2 + [bag] * 2 + [no_match] * 4
                                 + [found] * 2 + [ready, found, ready, ready] + [prompt] * 2 + [field] * 17 + [after] * 2)

        self.assertTrue(playback.run().ok)
        self.assertEqual(playback.actions, ["open-map", "close-map", "open-bag", "consumables", "reset-tool-list",
                                           "scroll-tool", "select-tool", "use-tool", "open-chest", "open-map"])

    def test_hunt_reports_unconfirmed_tool_after_a_bounded_search(self):
        area = "妖都"
        field = ChestFrame("field", area=area)
        before = ChestFrame("map", count=ChestCount(area, 23, 30))
        for tool in (None, "available", "selected"):
            with self.subTest(tool=tool):
                inventory = ChestFrame("consumables", tool=tool)
                playback = ChestPlayback([field] * 2 + [before] * 2 + [field] * 2 + [inventory] * 2)
                result = playback.run()
                self.assertFalse(result.ok)
                self.assertIn("气气狸狸", result.message)
                self.assertLess(playback.now, 40)
                self.assertNotIn("use-tool", playback.actions)
                self.assertEqual(playback.actions.count("select-tool"), 3 if tool == "available" else 0)

    def test_hunt_retries_selection_until_the_tool_name_and_use_button_are_confirmed(self):
        area = "妖都"
        field = ChestFrame("field", area=area)
        before = ChestFrame("map", count=ChestCount(area, 23, 30))
        found = ChestFrame("consumables", tool="available")
        ready = ChestFrame("consumables", tool="ready")
        prompt = ChestFrame("field", area=area, prompt="普通战利品")
        after = ChestFrame("map", count=ChestCount(area, 24, 30))
        playback = ChestPlayback([field] * 2 + [before] * 2 + [field] * 2 + [found] * 7
                                 + [ready] * 2 + [prompt] * 2 + [field] * 17 + [after] * 2)

        self.assertTrue(playback.run().ok)
        self.assertEqual(playback.actions[3:6], ["select-tool", "select-tool", "use-tool"])

    def test_treasure_tool_icon_is_located_only_inside_the_item_grid(self):
        with Image.open("assets/images/screen/bag/balloon_furbo.png") as art:
            icon = art.convert("RGBA").resize((109, 109))
        screen = Image.new("RGB", (1920, 1080), "#453c33")
        screen.paste(icon, (1490, 250), icon)
        self.assertIsNone(treasure_tool_box(screen))
        screen.paste(icon, (350, 460), icon)
        x, y, width, height = treasure_tool_box(screen)
        self.assertAlmostEqual((x + width / 2) * 1920, 404.5, delta=5)
        self.assertAlmostEqual((y + height / 2) * 1080, 514.5, delta=5)

    def test_windows_bag_selects_the_icon_before_allowing_use(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsChestDriver(Mock())
        driver.observe = Mock()
        driver.frame = (Image.new("RGB", (1920, 1080)), (200, 100, 1920, 1080), 1)
        driver._has_focus = Mock(return_value=True)
        driver._click = Mock(return_value=True)
        use_box = ((1700, 1050), (1830, 1100))
        visible = {entry.BAG: True, entry.CONSUMABLES: True, entry.USE_TOOL: use_box}
        driver._match = Mock(side_effect=visible.get)

        with patch.object(entry, "treasure_tool_box", return_value=None):
            self.assertIsNone(driver.observe_chest(None).tool)
            self.assertTrue(driver.act_chest("reset-tool-list"))
            entry.auto.mouse_scroll.assert_called_once_with(1, direction=32)
            self.assertTrue(driver.act_chest("scroll-tool"))
            entry.auto.mouse_scroll.assert_called_with(1, direction=-3)
            driver._click.assert_not_called()

        with patch.object(entry, "treasure_tool_box", return_value=(.1, .15, .05, .1)):
            self.assertEqual(driver.observe_chest(None).tool, "available")
            self.assertFalse(driver.act_chest("use-tool"))
            self.assertTrue(driver.act_chest("select-tool"))
            driver._click.assert_called_once_with(((392, 262), (488, 370)))

        visible[entry.TREASURE_TOOL] = True
        self.assertEqual(driver.observe_chest(None).tool, "ready")
        self.assertTrue(driver.act_chest("use-tool"))
        driver._click.assert_called_with(use_box)

    def test_jump_does_not_reopen_a_chest_if_its_reward_is_missing(self):
        prompt = ChestFrame("jump", prompt="普通战利品")
        playback = ChestPlayback([prompt] * 2)
        result = playback.run()
        self.assertFalse(result.ok)
        self.assertIsNone(result.receipt)
        self.assertEqual(playback.actions, ["open-jump-chest"])

    def test_jump_requires_a_stable_reward_after_the_interaction(self):
        prompt = ChestFrame("jump", prompt="普通战利品")
        reward = ChestFrame("jump", reward=True)
        playback = ChestPlayback([prompt, prompt, reward, prompt, reward, reward])
        result = playback.run()
        self.assertTrue(result.ok)
        self.assertEqual(result.receipt, "jump_reward")
        self.assertEqual(playback.actions, ["open-jump-chest"])

    def test_jump_map_fallback_checks_the_same_area_and_never_reopens_the_chest(self):
        field = ChestFrame("field", area="寂灭空飨妖都")
        before = ChestFrame("map", count=ChestCount(field.area, 23, 30))
        prompt = ChestFrame("jump", prompt="普通战利品")
        exit_frame = ChestFrame("jump", jump_command="exit-jump")
        for confirmed_count in (ChestCount(field.area, 24, 30), ChestCount("其他区", 24, 30), before.count):
            with self.subTest(count=confirmed_count):
                after = ChestFrame("map", count=confirmed_count)
                playback = ChestPlayback([field] * 2 + [before] * 2 + [prompt] * 2 + [exit_frame] * 18
                                         + [field] * 4 + [after] * 2)
                result = playback.run()
                self.assertEqual(result.ok, confirmed_count.confirms(before.count))
                self.assertEqual(playback.actions, ["open-map", "close-map", "open-jump-chest", "exit-jump", "open-map"])
                if result.ok:
                    self.assertEqual(result.after, after.count)

    def test_windows_jump_can_recognize_the_exit_and_map_after_opening_the_chest(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsChestDriver(Mock())
        driver.jump_claimed = True
        driver.frame = object(), None, 1
        driver.observe = Mock()
        driver._jump_reward = Mock(return_value=False)
        visible = {entry.JUMP_TITLE, entry.JUMP_BUTTON}
        driver._match = Mock(side_effect=visible.__contains__)
        driver._nearby_interaction = Mock(return_value="离开二次元")
        self.assertEqual(driver.observe_chest("妖都").jump_command, "exit-jump")
        driver._nearby_interaction.assert_called_once_with(entry.JUMP_RETURN_PROMPTS, exact=True)

        visible.clear()
        visible.update((entry.NAVIGATION, entry.STAR_MAP))
        driver._map_count = Mock(return_value=ChestCount("妖都", 24, 30))
        self.assertEqual(driver.observe_chest("妖都"), ChestFrame("map", count=ChestCount("妖都", 24, 30)))

    def test_jump_reports_puzzle_and_verifies_before_success(self):
        frames = [ChestFrame("jump", jump_command="advance-jump")] * 2
        frames += [ChestFrame("jump", prompt="普通战利品")] * 2
        frames += [ChestFrame("jump", reward=True)] * 2
        playback = ChestPlayback(frames)
        progress = Mock()
        result = run_hunt(playback, check=lambda: None, report=lambda _: None, clock=lambda: playback.now,
                          sleep=playback.sleep, progress=progress)
        self.assertEqual(result.receipt, "jump_reward")
        self.assertEqual(playback.actions, ["advance-jump", "open-jump-chest"])
        self.assertEqual([call.kwargs["phase"] for call in progress.call_args_list], ["puzzle", "verify"])

    def test_manual_puzzle_stops_after_two_frames_without_input(self):
        frame = ChestFrame("manual-puzzle", puzzle="浮脂溯源")
        playback = ChestPlayback([frame] * 2)
        result = playback.run()
        self.assertFalse(result.ok)
        self.assertEqual(result.manual_puzzle, "浮脂溯源")
        self.assertEqual(playback.actions, [])
        self.assertLess(playback.now, 2)

    def test_compass_leads_to_chest_verification_without_reusing_the_puzzle(self):
        area = "流云渡"
        field = ChestFrame("field", area=area)
        before = ChestFrame("map", count=ChestCount(area, 3, 30))
        entrance = ChestFrame("field", area=area, puzzle=COMPASS_PUZZLE)
        compass = ChestFrame("compass")
        prompt = ChestFrame("field", area=area, prompt="丰厚战利品")
        after = ChestFrame("map", count=ChestCount(area, 4, 30))
        playback = ChestPlayback([field] * 2 + [before] * 2 + [entrance] * 2 + [compass] * 4
                                 + [field] * 2 + [prompt] * 2 + [field] * 17 + [after] * 2)
        playback.solve_board = Mock(return_value=True)
        self.assertTrue(playback.run().ok)
        self.assertEqual(playback.solve_board.call_args.args, ("compass",))
        self.assertEqual(playback.actions, ["open-map", "close-map", "enter-compass", "open-chest", "open-map"])

    def test_world_chest_reward_is_read_before_opening_the_map(self):
        field = ChestFrame("field", area="流云渡")
        before = ChestFrame("map", count=ChestCount(field.area, 3, 30))
        prompt = ChestFrame("field", area=field.area, prompt="丰厚战利品")
        receipt = ChestFrame("chest-reward", reward=True)
        playback = ChestPlayback([field] * 2 + [before] * 2 + [prompt] * 2 + [receipt] * 2)
        result = playback.run()
        self.assertTrue(result.ok)
        self.assertEqual(result.receipt, "chest_reward")
        self.assertIsNone(result.after)
        self.assertEqual(playback.actions, ["open-map", "close-map", "open-chest"])

    def test_tracking_consults_only_once_after_a_stalled_move(self):
        field = ChestFrame("field", area="流云渡")
        before = ChestFrame("map", count=ChestCount(field.area, 3, 30))
        marker = ChestFrame("field", area=field.area, marker=((950, 430), 11))
        playback = ChestPlayback([field] * 2 + [before] * 2 + [marker] * 2)
        playback.act_chest = Mock(side_effect=lambda command: command != "move")
        detour = Mock(return_value=False)
        result = run_hunt(playback, check=lambda: None, report=lambda _: None, clock=lambda: playback.now,
                          sleep=playback.sleep, detour=detour)
        self.assertFalse(result.ok)
        detour.assert_called_once_with(marker)

    def test_bag_ai_sends_only_the_inventory_crop_without_enabling_movement(self):
        entry = load_windows_route_entry(Mock())
        entry.unprotect_key = Mock(return_value="test-key")
        entry.ask_vision = Mock(return_value=("ready", Advice(("查看物品筛选",))))
        image = Image.new("RGB", (1000, 600), "white")
        ImageDraw.Draw(image).rectangle((0, 570, 260, 599), fill="red")
        driver = Mock(frame=(image, None, 1))
        driver.observe_chest.return_value = ChestFrame("consumables", tool="available")
        settings = {"enabled": True, "endpoint": "https://example.com/v1", "model": "vision", "key": "encrypted"}
        progress = Mock()

        advice = entry._ask_chest_ai(driver, settings, {"problem": "道具未选中"}, progress, allow_move=True)

        self.assertEqual(advice.steps, ("查看物品筛选",))
        args, kwargs = entry.ask_vision.call_args
        self.assertEqual(args[3].size, (935, 516))
        self.assertEqual(args[3].getextrema(), ((255, 255),) * 3)
        self.assertEqual(image.getpixel((100, 590)), (255, 0, 0))
        self.assertEqual(args[4]["scene"], "consumables")
        self.assertFalse(kwargs["allow_move"])
        progress.assert_called_with(ai_status="ready", ai_steps=["查看物品筛选"])

    def test_stopping_an_ai_request_records_cancellation_and_propagates_stop(self):
        entry = load_windows_route_entry(Mock())
        entry.unprotect_key = Mock(return_value="test-key")
        entry.ask_vision = Mock(side_effect=RunStopRequested)
        driver = Mock(frame=(Image.new("RGB", (192, 108)), None, 1))
        driver.observe_chest.return_value = ChestFrame("field")
        settings = {"enabled": True, "endpoint": "https://example.com/v1", "model": "vision", "key": "encrypted"}
        progress = Mock()
        with self.assertRaises(RunStopRequested):
            entry._ask_chest_ai(driver, settings, {}, progress)
        self.assertEqual(progress.call_args_list, [call(ai_status="waiting"), call(ai_status="cancelled")])

    def test_jade_board_completion_without_chest_is_reported_as_unverified(self):
        field = ChestFrame("field", area="丹鼎司")
        before = ChestFrame("map", count=ChestCount("丹鼎司", 2, 10))
        playback = ChestPlayback([field]*2 + [before]*2 + [ChestFrame("field", area="丹鼎司", puzzle="兆算玉璃")]*2
                                 + [ChestFrame("jade")]*2 + [field]*2)
        playback.solve_board = Mock(return_value=True)
        result = playback.run()
        self.assertFalse(result.ok)
        self.assertIsNone(result.receipt)
        self.assertIn("跟随机巧鸟", result.message)
        self.assertEqual(playback.actions, ["open-map", "close-map", "enter-jade"])

    def test_ticker_reward_requires_receipt_after_wakeup(self):
        field = ChestFrame("field", area="黄金的时刻")
        awake = ChestFrame("field", area=field.area, reward_prompt=True)
        for receipt in (False, True):
            with self.subTest(receipt=receipt):
                frames = [ChestFrame("ticker")] * 2 + [awake] * 2
                frames += [ChestFrame("ticker-reward", reward=receipt)] * 2
                playback = ChestPlayback(frames)
                playback.solve_board = Mock(return_value=True)
                result = playback.run()
                self.assertEqual(result.ok, receipt)
                self.assertEqual(result.receipt, "ticker_reward" if receipt else None)
                self.assertIsNone(result.after)
                self.assertEqual(playback.actions, ["claim-ticker"])

    def test_puzzle_route_requires_unique_guarded_start(self):
        first = definition("chest", {"kind": "puzzle-key", "key": "space"})
        first.update(puzzle=JUMP_PUZZLE, title="入口甲")
        first["steps"][0]["when"].append(marker("机关甲"))
        first["verify"].append(marker("领取奖励"))
        route = self.read(first)
        first["steps"][0]["when"][1] = marker("机关乙")
        second = self.read(first)
        frame = {"起点", "机关甲"}
        playback = Playback([frame] * 2)
        self.assertIs(select_puzzle_route([route, second], playback, check=lambda: None,
                                          clock=lambda: playback.now, sleep=playback.sleep), route)
        overlap = Playback([frame | {"机关乙"}])
        self.assertIsNone(select_puzzle_route([route, second], overlap, check=lambda: None,
                                             clock=lambda: overlap.now, sleep=overlap.sleep))
        self.assertEqual(overlap.actions, [])
        first["steps"][0]["when"].pop()
        with self.assertRaises(RouteError):
            self.read(first)

    def test_puzzle_drag_requires_two_targets_and_an_independent_guard(self):
        data = definition("chest", {"kind": "drag", "landmark": 1, "destination": 2})
        data.update(puzzle="筑梦拼图")
        data["steps"][0]["when"].extend((marker("目标槽"), marker("筑梦拼图")))
        data["verify"].append(marker("领取奖励"))
        route = self.read(data)
        self.assertEqual(route.steps[0].action.destination.target, "目标槽")
        data["steps"][0]["when"].pop()
        with self.assertRaises(RouteError):
            self.read(data)

    def test_chest_distance_rejects_a_false_120_meter_reading_near_the_target(self):
        point = (1100, 410)
        with patch("tasks.field_route_vision._chest_markers", return_value=[point]):
            self.assertIsNone(chest_reading(None, lambda _: 120, previous_distance=11))
            self.assertEqual(chest_reading(None, lambda _: 12, previous_distance=11), (point, 12))

    def test_jump_knockback_to_a_recent_position_counts_as_stalled(self):
        steering = SideScrollSteering()
        start, shifted = np.zeros((8, 8), dtype=np.int16), np.full((8, 8), 40, dtype=np.int16)
        self.assertEqual(steering.choose(start, large_ghost=True), "shoot")
        self.assertEqual(steering.choose(shifted, large_ghost=True), "shoot")
        for frame in (start, shifted, start):
            self.assertEqual(steering.choose(frame, large_ghost=True), "leap")
        self.assertEqual(steering.choose(shifted, large_ghost=True), "air-shot")

    def test_lost_marker_does_not_reverse_after_leaving_the_edge(self):
        steering = QuestSteering(max_search_turns=6)
        self.assertEqual(steering.choose((1649, 520), None, "a", search=True), ("turn", 185))
        for _ in range(4):
            self.assertEqual(steering.choose(None, None, "a", search=True), ("turn", 135))
        self.assertEqual(steering.choose((1639, 519), None, "a", search=True), ("turn", 185))
        self.assertIsNone(steering.choose((1639, 520), None, "a", search=True))
        self.assertIsNone(steering.choose(None, None, "a", search=True))
        self.assertEqual(steering.choose((990, 420), 12, "a", search=True), ("w", .5))

    def test_nearest_disambiguates_arrows_on_the_same_side(self):
        right = (1650, 416)
        candidates = [(0, right, True), (2, (1644, 514), True)]
        with patch("tasks.field_route_vision._world_markers", return_value=candidates):
            self.assertEqual(quest_reading(None, lambda _: None, nearest=True), (right, None))
        candidates.append((1, (264, 417), True))
        with patch("tasks.field_route_vision._world_markers", return_value=candidates):
            self.assertEqual(quest_reading(None, lambda _: None, nearest=True), (None, None))

    def test_primary_marker_excludes_a_closer_small_diamond(self):
        frame = Image.new("RGB", (1920, 1080))
        draw = ImageDraw.Draw(frame)
        for x, y, radius in ((888, 252, 16), (1260, 372, 11)):
            draw.polygon(((x, y - radius), (x + radius, y), (x, y + radius), (x - radius, y)),
                         fill=(246, 194, 68))

        def read_distance(point):
            return 5 if point[0] > 1100 else 27

        self.assertEqual(quest_reading(frame, read_distance, nearest=True)[1], 5)
        self.assertEqual(quest_reading(frame, read_distance, primary=True)[1], 27)
        self.assertEqual(quest_reading(frame, lambda _: None, primary=True), (None, None))

    def test_only_exit_route_can_follow_an_unambiguous_centered_marker_without_distance(self):
        candidate = (0, (930, 522), False)
        with patch("tasks.field_route_vision._world_markers", return_value=[candidate]):
            self.assertEqual(quest_reading(None, lambda _: None, primary=True), (None, None))
            self.assertEqual(
                quest_reading(None, lambda _: None, primary=True, exit_marker=True), (candidate[1], None)
            )
        with patch("tasks.field_route_vision._world_markers", return_value=[candidate, (1, (1040, 650), False)]):
            self.assertEqual(quest_reading(None, lambda _: None, primary=True, exit_marker=True), (None, None))

    def test_exit_route_reconfirms_no_distance_marker_and_keeps_forward_step_short(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._move_camera_or_character = Mock(return_value=True)
        driver.steering = QuestSteering()
        entry.quest_reading = Mock(side_effect=[((957, 520), None), ((930, 520), None), ((933, 519), None)])
        action = Action("approach", "d", primary=True, exit_marker=True)
        self.assertFalse(driver._approach(action))
        self.assertFalse(driver._approach(action))
        self.assertTrue(driver._approach(action))
        driver._move_camera_or_character.assert_called_once_with("w", .52)

    def test_ordinary_exit_recenters_after_confirmed_reversal_with_a_bounded_search(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._move_camera_or_character = Mock(return_value=True)
        driver.steering = QuestSteering(max_search_turns=4)
        entry.quest_reading = Mock()
        entry.minimap_quest_reading = Mock(return_value=(34, 18))
        action = Action("approach", "d", primary=True, search=True, map_guide=True, exit_marker=True)

        observations = [
            ((1630, 440), None), ((1628, 443), ("turn", 105)),
            (None, ("turn", 90)), (None, ("turn", 90)),
            ((278, 478), None), ((270, 558), None), ((273, 553), ("turn", -105)),
            ((270, 558), None), ((273, 553), None),
            ((660, 550), None), ((658, 551), None),
        ]
        for point, command in observations:
            entry.quest_reading.return_value = point, None
            driver._move_camera_or_character.reset_mock()
            self.assertEqual(driver._approach(action), command is not None, point)
            if command is None:
                driver._move_camera_or_character.assert_not_called()
            else:
                driver._move_camera_or_character.assert_called_once_with(*command)

        self.assertEqual(driver.steering.search_turns, 4)
        entry.quest_reading.side_effect = [((981, 520), None), ((984, 524), None)]
        self.assertFalse(driver._approach(action))
        self.assertTrue(driver._approach(action))
        driver._move_camera_or_character.assert_called_once_with("w", .52)
        self.assertEqual(driver.steering.search_turns, 0)

    def test_ordinary_exit_waits_for_the_next_checkpoint_after_sending_interaction(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._has_focus = Mock(return_value=True)
        driver._match = Mock(return_value=True)
        driver._nearby_interaction = Mock(return_value="倒悬餐厅")
        driver._adjacent_interaction = Mock(return_value=None)
        driver._move_camera_or_character = Mock(return_value=True)
        entry.cfg.get_game_hotkey.return_value = "f"
        entry.quest_reading = Mock(return_value=((980, 520), None))
        action = Action("approach", "d", primary=True, exit_marker=True, interact_with=("倒悬餐厅",))

        self.assertFalse(driver.act(action))
        entry.auto.press_key.assert_not_called()
        self.assertTrue(driver.act(action))
        driver._nearby_interaction.return_value = None
        self.assertFalse(driver.act(action))
        self.assertFalse(driver.act(action))
        entry.auto.press_key.assert_called_once_with("f", .12)
        driver._move_camera_or_character.assert_not_called()
        entry.quest_reading.assert_not_called()

        entry.quest_reading.return_value = (980, 520), 12
        self.assertTrue(driver.act(Action("approach", "d")))
        driver._move_camera_or_character.assert_called_once_with("w", .50)

    def test_ordinary_exit_retries_once_after_two_fresh_confirmations_of_the_same_prompt(self):
        entry = load_windows_route_entry(Mock())
        clock = Mock(return_value=0)
        entry.time = SimpleNamespace(monotonic=clock)
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._has_focus = Mock(return_value=True)
        driver._match = Mock(return_value=True)
        driver._nearby_interaction = Mock(return_value="倒悬餐厅")
        driver._move_camera_or_character = Mock(return_value=True)
        entry.cfg.get_game_hotkey.return_value = "f"
        action = Action("approach", "d", exit_marker=True, interact_with=("倒悬餐厅",))
        self.assertFalse(driver.act(action))
        self.assertTrue(driver.act(action))

        clock.return_value = 5
        self.assertFalse(driver.act(action))
        driver._nearby_interaction.return_value = None
        self.assertFalse(driver.act(action))
        driver._nearby_interaction.return_value = "倒悬餐厅"
        self.assertFalse(driver.act(action))
        self.assertTrue(driver.act(action))
        clock.return_value = 20
        self.assertFalse(driver.act(action))
        self.assertEqual(entry.auto.press_key.call_args_list, [call("f", .12), call("f", .12)])
        driver._move_camera_or_character.assert_not_called()

    def test_stair_approach_moves_to_side_before_following_elevated_marker(self):
        steering = QuestSteering()
        self.assertEqual(steering.choose((888, 172), 12, "a", stairs=True), ("a", 1.15))
        self.assertEqual(steering.choose((1250, 176), 12, "a", stairs=True), ("w", 1.42))
        self.assertEqual(steering.choose((888, 172), 12, "a", stairs=True), ("w", .50))

    def test_long_route_renews_detours_only_after_consistent_distance_progress(self):
        steering = QuestSteering(detours=6, stalled=2)
        for distance in (49, 38, None, 40, 39, 48, 7, 38):
            self.assertFalse(steering.renew_detours_after_progress(distance))
        self.assertEqual(steering.detours, 6)
        self.assertTrue(steering.renew_detours_after_progress(36))
        self.assertEqual((steering.detours, steering.stalled), (0, 0))
        steering.detours = 3
        for distance in (46, 38, 35, 36, 34):
            self.assertFalse(steering.renew_detours_after_progress(distance))
        self.assertEqual(steering.detours, 3)

    def test_interaction_row_only_matches_selected_or_adjacent_options(self):
        key = ((1080, 600), (1114, 634))
        self.assertEqual(interaction_row(key, ((1211, 604), (1330, 628))), 0)
        self.assertEqual(interaction_row(key, ((1211, 662), (1330, 686))), -1)
        self.assertEqual(interaction_row(key, ((1211, 547), (1330, 571))), 1)
        self.assertIsNone(interaction_row(key, ((1211, 705), (1330, 729))))
        self.assertIsNone(interaction_row(key, ((1450, 662), (1570, 686))))

    def test_gate_prompt_requires_the_correct_difficulty_in_the_same_interaction_row(self):
        key = ((1080, 600), (1114, 634))
        title = ((1211, 604), (1351, 628))
        level = ((1360, 604), (1450, 628))
        adjacent = ((1211, 662), (1351, 686))
        complete = (title, ("二次元　ＪＵＭＰ！难度Ⅲ", .92))
        self.assertEqual(jump_gate_prompt_row(key, [complete], 3), 0)
        self.assertIsNone(jump_gate_prompt_row(key, [complete], 2))
        quoted = (complete[0], ("「二次元 JUMP！」难度Ⅲ", .95))
        self.assertEqual(jump_gate_prompt_row(key, [quoted], 3), 0)
        self.assertIsNone(jump_gate_prompt_row(key, [quoted], 2))
        self.assertIsNone(jump_gate_prompt_row(key, [(complete[0], ("查看「二次元 JUMP！」难度Ⅲ", .95))], 3))
        self.assertEqual(jump_gate_prompt_row(key, [(adjacent, ("二次元 JUMP! 难度3", .92))], 3), -1)
        split = [(title, ("二次元 JUMP！", .92)), (level, ("难度Ⅲ", .89))]
        self.assertEqual(jump_gate_prompt_row(key, split, 3), 0)
        self.assertIsNone(jump_gate_prompt_row(key, [split[0], (adjacent, ("难度Ⅲ", .9))], 3))
        self.assertIsNone(jump_gate_prompt_row(key, [split[0], (level, ("难度Ⅲ", .52))], 3))
        self.assertIsNone(jump_gate_prompt_row(key, [complete, (adjacent, ("二次元 JUMP！难度Ⅲ", .9))], 3))

    def test_gate_stops_while_confirming_and_after_sending_the_interaction(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._has_focus = Mock(return_value=True)
        driver._gate_interaction_row = Mock(side_effect=[0, None, -1, -1, -1, 0, 0])
        driver.frame = object(), None, 1
        driver.steering = QuestSteering()
        driver._move_camera_or_character = Mock(return_value=True)
        entry.story_exit_gate = Mock(return_value=None)
        entry.quest_reading = Mock(return_value=(None, None))
        entry.cfg.get_game_hotkey.return_value = "f"
        action = Action("approach", "d", primary=True, exit_marker=True, gate_level=3)

        self.assertFalse(driver._approach(action))  # 闪现一帧后消失，不能按键。
        self.assertFalse(driver._approach(action))
        self.assertFalse(driver._approach(action))  # 正确关卡出现在相邻选项。
        self.assertTrue(driver._approach(action))
        self.assertFalse(driver._approach(action))
        self.assertFalse(driver._approach(action))  # 滚动后再次确认当前选中项。
        self.assertTrue(driver._approach(action))
        self.assertFalse(driver._approach(action))  # 已发出 F，只等待关卡回执。
        entry.auto.mouse_scroll.assert_called_once_with(1, direction=-1)
        entry.auto.press_key.assert_called_once_with("f", .12)
        driver._move_camera_or_character.assert_not_called()

    def test_exit_ignores_flipping_bearings_while_near_the_minimap_pin(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver.steering = QuestSteering()
        driver._gate_interaction_row = Mock(return_value=None)
        driver._move_camera_or_character = Mock(return_value=True)
        entry.story_exit_gate = Mock(return_value=None)
        entry.minimap_quest_reading = Mock(side_effect=[(-160, 16), (160, 16)])
        entry.quest_reading = Mock(return_value=(None, None))
        action = Action("approach", "d", search=True, primary=True, map_guide=True, exit_marker=True, gate_level=3)
        self.assertTrue(driver._approach(action))
        self.assertTrue(driver._approach(action))
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("turn", 135), call("turn", 135)])

    def test_exit_uses_stable_nearby_gate_and_caps_the_walk(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver.steering = QuestSteering()
        driver._gate_interaction_row = Mock(return_value=None)
        driver._move_camera_or_character = Mock(return_value=True)
        entry.story_exit_gate = Mock(side_effect=[(1520, 640), (1550, 639), (980, 655), (985, 652)])
        entry.minimap_quest_reading = Mock()
        action = Action("approach", "d", search=True, primary=True, map_guide=True, exit_marker=True, gate_level=3)

        self.assertFalse(driver._approach(action))
        self.assertTrue(driver._approach(action))
        self.assertFalse(driver._approach(action))  # Camera moved: confirm the new location before walking.
        self.assertTrue(driver._approach(action))
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("turn", 185), call("w", .35)])
        entry.minimap_quest_reading.assert_not_called()
        entry.auto.press_key.assert_not_called()

    def test_exit_gate_rejects_incomplete_or_ambiguous_color_cues(self):
        frame = Image.new("RGB", (1920, 1080), (45, 45, 45))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((1780, 688, 1919, 790), fill=(24, 62, 228))
        draw.rectangle((1784, 628, 1875, 689), fill=(248, 180, 56))
        self.assertIsNone(story_exit_gate(frame))
        draw.rectangle((1879, 644, 1919, 690), fill=(239, 117, 215))
        center_x, top_y = story_exit_gate(frame)
        self.assertGreater(center_x, 1849)
        self.assertAlmostEqual(top_y, 688, delta=2)
        draw.rectangle((900, 688, 1039, 790), fill=(24, 62, 228))
        draw.rectangle((904, 628, 995, 689), fill=(248, 180, 56))
        draw.rectangle((999, 644, 1039, 690), fill=(239, 117, 215))
        self.assertIsNone(story_exit_gate(frame))

    def test_story_jump_gate_is_found_above_the_chest_gate_search_area(self):
        frame = Image.new("RGB", (1920, 1080), (48, 45, 43))
        draw = ImageDraw.Draw(frame)
        draw.ellipse((1335, 215, 1427, 346), fill=(184, 84, 250))
        self.assertIsNone(story_jump_gate(frame))
        draw.polygon([(1424, 199), (1500, 224), (1474, 358), (1414, 369)], fill=(23, 144, 249))
        self.assertIsNone(story_jump_gate(frame))
        draw.polygon([(1333, 196), (1282, 207), (1285, 301), (1333, 304)], fill=(253, 187, 61))
        x, y = story_jump_gate(frame)
        self.assertAlmostEqual(x, 1381, delta=6)
        self.assertAlmostEqual(y, 280, delta=6)

    def test_close_map_walking_requires_the_jump_gate_route(self):
        reading = (4, 19)
        self.assertIsNone(QuestSteering().choose_from_map(reading, "d"))
        self.assertEqual(QuestSteering().choose_from_map(reading, "d", jump_gate=True), ("w", .32))
        self.assertIsNone(QuestSteering().choose_from_map((4, 5), "d", jump_gate=True))

    def test_search_area_reads_clipped_circle_and_camera_tint_over_yellow(self):
        frame = Image.new("RGB", (1920, 1080), (48, 47, 45))
        area = Image.new("L", frame.size)
        ImageDraw.Draw(area).ellipse((118, 55, 238, 175), fill=255)
        wedge = Image.new("L", frame.size)
        ImageDraw.Draw(wedge).pieslice((76, 88, 204, 216), 310, 398, fill=255)
        frame.paste((132, 106, 15), mask=area)
        tint = Image.new("RGB", frame.size, (74, 87, 91))
        tint.paste((132, 147, 92), mask=area)
        frame.paste(tint, mask=wedge)
        for replay in (frame, frame.resize((1280, 720))):
            bearing, radius = minimap_search_area(replay)
            self.assertAlmostEqual(bearing, -38, delta=7)
            self.assertAlmostEqual(radius, 53, delta=6)

    def test_search_area_rejects_non_circular_yellow_object(self):
        frame = Image.new("RGB", (1920, 1080), (45, 45, 45))
        ImageDraw.Draw(frame).rectangle((91, 123, 134, 175), fill=(132, 106, 15))
        self.assertIsNone(minimap_search_area(frame))

    def test_search_area_waits_for_consistent_bearing_and_uses_short_steps(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._move_camera_or_character = Mock(return_value=True)
        self.assertFalse(driver._follow_search_area((45, 25), "d"))
        self.assertFalse(driver._follow_search_area((0, 19), "d"))
        driver._move_camera_or_character.assert_not_called()
        self.assertTrue(driver._follow_search_area((3, 20), "d"))
        self.assertFalse(driver._follow_search_area((5, 16), "d"))
        self.assertTrue(driver._follow_search_area((4, 16), "d"))
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("w", .34), call("w", .34)])

    def test_stationary_search_area_exhausts_detours_and_close_scan(self):
        steering = QuestSteering(max_detours=1, max_search_turns=2)
        expected = [("w", .60), ("w", .60), ("d", 1.12), ("w", .95), ("w", .60), ("w", .60), None]
        self.assertEqual([steering.choose_from_map((0, 27), "d", search_area=True) for _ in expected], expected)
        for _ in range(2):
            self.assertEqual(steering.choose_from_map((5, 8), "d", search_area=True), ("turn", 112))
        self.assertIsNone(steering.choose_from_map((5, 8), "d", search_area=True))

    def test_terrace_return_track_accepts_a_slope_cut_off_by_the_viewport(self):
        frame = Image.new("RGB", (1920, 1080), "gray")
        patch = Image.new("RGB", (144, 160), "gray")
        draw = ImageDraw.Draw(patch)

        def place_track():
            frame.paste(patch.resize((315, 324)), (860, 745))

        for x in range(patch.width):
            edge = 67 + round(.84 * x)
            draw.line((x, edge - 35, x, edge - 1), fill=(39, 66, 231))
            draw.line((x, edge, x, edge + 22), fill=(48, 150, 182))
        place_track()
        self.assertTrue(terrace_return_track(frame))
        self.assertTrue(terrace_return_track(frame.resize((1280, 720))))

        draw.rectangle((47, 0, 72, 159), fill="gray")
        place_track()
        self.assertFalse(terrace_return_track(frame))

    def test_terrace_return_track_accepts_the_higher_flat_section_after_the_turn(self):
        frame = Image.new("RGB", (1920, 1080), "gray")
        draw = ImageDraw.Draw(frame)
        draw.rectangle((810, 674, 1400, 711), fill=(39, 66, 231))
        draw.rectangle((810, 712, 1400, 746), fill=(48, 150, 182))
        self.assertTrue(terrace_return_track(frame))
        self.assertTrue(terrace_return_track(frame.resize((1280, 720))))

        draw.rectangle((1000, 660, 1040, 760), fill="gray")
        self.assertFalse(terrace_return_track(frame))

    def test_terrace_return_console_requires_a_unique_cross_in_the_gold_prompt(self):
        frame = Image.new("RGB", (960, 540), "gray")
        draw = ImageDraw.Draw(frame)
        draw.rounded_rectangle((359, 269, 390, 292), radius=7, fill=(255, 241, 100))
        self.assertIsNone(terrace_return_console(frame))

        def add_cross(x):
            brown = (160, 127, 24)
            draw.line((x + 15, 272, x + 15, 289), fill=brown, width=2)
            draw.line((x + 6, 280, x + 25, 280), fill=brown, width=2)

        add_cross(359)
        self.assertAlmostEqual(terrace_return_console(frame), 375 / 960)
        draw.rounded_rectangle((718, 269, 749, 292), radius=7, fill=(255, 241, 100))
        add_cross(718)
        self.assertIsNone(terrace_return_console(frame))

    def test_terrace_return_console_requires_two_matching_prompt_reads_and_interacts_once(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._match = Mock(return_value=True)
        driver._terrace_return_board = Mock(return_value=False)
        driver._nearby_interaction = Mock(side_effect=["进入视窗操作", None, "进入视窗操作", "进入视窗操作", "进入视窗操作"])
        driver._labels = Mock(return_value=["无关交互"])
        driver._terrace_input_ready = Mock(return_value=True)
        entry.cfg.get_game_hotkey.return_value = "f"

        for _ in range(3):
            self.assertFalse(driver._terrace_leave())
        entry.auto.press_key.assert_not_called()
        self.assertTrue(driver._terrace_leave())
        self.assertFalse(driver._terrace_leave())
        entry.auto.press_key.assert_called_once_with("f", .12)

    def test_terrace_return_resumes_at_treasure_without_repeating_the_interaction(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._match = Mock(return_value=True)
        driver._terrace_return_board = Mock(return_value=False)
        driver._nearby_interaction = Mock(side_effect=["普通战利品", None, "普通战利品", "普通战利品",
                                                      "普通战利品", "普通的战利品", "普通的战利品"])
        driver._labels = Mock(return_value=["不相关交互"])
        driver._terrace_input_ready = Mock(return_value=True)
        entry.cfg.get_game_hotkey.return_value = "f"

        self.assertEqual([driver._terrace_leave() for _ in range(7)],
                         [False, False, False, True, False, False, False])
        entry.auto.press_key.assert_called_once_with("f", .12)
        self.assertEqual(driver.terrace_return_sent, {"treasure"})

    def test_terrace_return_exit_requires_glowing_opening_on_a_supported_track(self):
        frame = Image.new("RGB", (960, 540), (97, 88, 80))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((431, 337, 800, 352), fill=(39, 66, 231))
        draw.rectangle((783, 288, 860, 332), fill=(35, 45, 218))
        draw.ellipse((745, 277, 782, 337), fill=(210, 69, 239))
        draw.ellipse((669, 292, 687, 331), fill=(72, 244, 199))

        for size in ((1920, 1080), (1280, 720)):
            reading = terrace_return_exit(frame.resize(size))
            self.assertIsNotNone(reading)
            self.assertAlmostEqual(reading.distance, 85, delta=5)

        draw.rectangle((669, 292, 687, 331), fill=(97, 88, 80))
        self.assertIsNone(terrace_return_exit(frame).distance)
        draw.rectangle((783, 288, 860, 332), fill=(97, 88, 80))
        self.assertIsNone(terrace_return_exit(frame))

    def test_terrace_return_exit_approach_is_reconfirmed_and_stops_on_no_progress(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (object(), None, 1)
        driver._match = Mock(side_effect=lambda landmark: landmark != entry.INTERACT_KEY)
        driver._terrace_return_board = Mock(return_value=False)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver.terrace_return_window_saved = True
        driver.terrace_return_sent.add("treasure")
        initial = TerraceReturnExit((760, 337), 679)
        advanced = TerraceReturnExit((760, 337), 716)
        readings = [initial, initial, initial, initial, advanced, advanced]

        with patch.object(entry, "terrace_return_takeoff", return_value=None):
            entry.terrace_return_exit.side_effect = readings
            self.assertEqual([driver._terrace_leave() for _ in readings],
                             [False, True, False, False, False, True])
        self.assertEqual(driver._terrace_hold_direction.call_args_list,
                         [call("d", (81 - 5) / 125), call("d", (44 - 5) / 125)])

    def test_terrace_return_does_not_use_the_unsolved_track_after_the_exit_approach(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (object(), None, 1)
        driver._match = Mock(side_effect=lambda landmark: landmark != entry.INTERACT_KEY)
        driver._terrace_return_board = Mock(return_value=False)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver.terrace_return_exit_walks = 1

        with patch.object(entry, "terrace_return_takeoff", return_value=None), \
                patch.object(entry, "terrace_return_track", return_value=True) as track:
            self.assertFalse(driver._terrace_leave())
        track.assert_not_called()
        driver._terrace_hold_direction.assert_not_called()

    def test_terrace_return_recognizes_the_solved_takeoff_in_both_cameras(self):
        def scene(edge, floor, scale, *, coins=True, player=True):
            frame = Image.new("RGB", (960, 540), (90, 86, 80))
            draw = ImageDraw.Draw(frame)

            def rect(x0, y0, x1, y1, color):
                draw.rectangle((edge + round(x0*scale), floor + round(y0*scale),
                                edge + round(x1*scale), floor + round(y1*scale)), fill=color)

            def oval(x, y, rx, ry, color):
                draw.ellipse((edge + round((x-rx)*scale), floor + round((y-ry)*scale),
                              edge + round((x+rx)*scale), floor + round((y+ry)*scale)), fill=color)

            rect(-250, 0, 0, 16, (39, 66, 231))
            rect(-34, 17, 0, 140, (48, 150, 182))
            oval(194, -49, 19, 17, (40, 195, 250))
            oval(194, -49, 12, 11, (91, 59, 171))
            if coins:
                oval(254, -49, 14, 11, (255, 192, 27))
                oval(314, -49, 14, 11, (255, 192, 27))
            if player:
                oval(-61, -41, 11, 10, (213, 217, 222))
                oval(-87, -22, 7, 16, (108, 240, 195))
            return frame

        for edge, floor, scale in ((587, 337, 1.), (197, 296, .57)):
            with self.subTest(scale=scale):
                for size in ((1920, 1080), (1280, 720)):
                    reading = terrace_return_takeoff(scene(edge, floor, scale).resize(size))
                    self.assertIsNotNone(reading)
                    self.assertEqual(reading.scale, scale)
                    self.assertLess(abs(reading.distance - 61), 6)
                self.assertIsNone(terrace_return_takeoff(scene(edge, floor, scale, coins=False)))
                self.assertIsNone(terrace_return_takeoff(scene(edge, floor, scale, player=False)))

    def test_terrace_return_revalidates_walk_and_jumps_from_the_new_camera(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (object(), None, 1)
        driver._match = Mock(return_value=True)
        driver._terrace_return_board = Mock(return_value=False)
        driver._terrace_input_ready = Mock(return_value=True)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._terrace_return_orb_jump = Mock(return_value=[])
        driver._record_terrace_dash = Mock()
        near = TerraceReturnTakeoff((587, 337), (781, 288), 480, 1.)
        overview = TerraceReturnTakeoff((197, 296), (307, 267), 177, .57)
        readings = [near, near, near, near, overview, overview]
        with patch.object(entry, "terrace_return_takeoff", side_effect=readings):
            self.assertEqual([driver._terrace_leave() for _ in readings],
                             [False, True, False, False, False, True])
        driver._terrace_hold_direction.assert_called_once_with("d", min(.34, (near.distance - 24) / 245))
        driver._terrace_return_orb_jump.assert_called_once_with()
        entry.auto.press_key.assert_not_called()

    def test_terrace_window_detector_identifies_both_orders_and_rejects_a_missing_corner(self):
        def scene(first, last, *, selected=False):
            frame = Image.new("RGB", (960, 540), "gray")
            draw = ImageDraw.Draw(frame)
            cyan = (24, 201, 251)
            for (x, y), (dx, dy) in zip(
                    (TERRACE_WINDOW_TOP_LEFT, TERRACE_WINDOW_TOP_RIGHT, TERRACE_WINDOW_BOTTOM),
                    ((0, first), (1, 0), (0, last))):
                for sx in (-1, 1):
                    for sy in (-1, 1):
                        a, b = x + 51 * sx, y + 51 * sy
                        color = "white" if selected and (x, y) == TERRACE_WINDOW_BOTTOM else cyan
                        draw.line((a - 13 * sx, b, a, b, a, b - 13 * sy), fill=color, width=5)
                draw.ellipse((x - 11, y - 11, x + 11, y + 11), fill=cyan)
                draw.line((x + 10*dx, y + 10*dy, x + 28*dx, y + 28*dy), fill=cyan, width=6)
            return frame

        self.assertEqual(terrace_window_order(scene(-1, 1)), ("up", "down"))
        swapped = scene(1, -1, selected=True)
        self.assertEqual(terrace_window_order(swapped), ("down", "up"))
        ImageDraw.Draw(swapped).rectangle((378, 63, 409, 96), fill="gray")
        self.assertIsNone(terrace_window_order(swapped))

    def test_terrace_return_saves_only_after_confirmed_exchange(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (object(), None, 1)
        driver._terrace_input_ready = Mock(return_value=True)
        driver._match = Mock(return_value=((1700, 960), (1799, 1010)))
        driver._click = Mock(return_value=True)

        readings = [("up", "down")] * 3 + [("down", "up"), None] + [("down", "up")] * 3
        with patch.object(entry, "terrace_window_order", side_effect=readings):
            self.assertEqual([driver._terrace_swap_windows() for _ in readings],
                             [False, True, False, False, False, False, True, False])
        entry.auto.drag_mouse.assert_called_once()
        driver._click.assert_called_once_with(((1700, 960), (1799, 1010)))

    def test_terrace_jump_wall_requires_both_blocks_below_the_wall(self):
        frame = Image.new("RGB", (1920, 1080), (71, 68, 62))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((242, 35, 356, 680), fill=(123, 151, 178))
        draw.rectangle((242, 680, 356, 748), fill=(158, 90, 251))
        self.assertIsNone(terrace_jump_wall(frame))
        draw.rectangle((242, 749, 356, 822), fill=(251, 126, 45))
        left, right, bottom = terrace_jump_wall(frame)
        self.assertAlmostEqual(left, 242, delta=3)
        self.assertAlmostEqual(right, 356, delta=3)
        self.assertAlmostEqual(bottom, 680, delta=3)

    def test_terrace_jump_resumes_and_rechecks_before_each_action(self):
        guard = {"二次元JUMP", "前往酒店露台", "冲刺"}
        data = definition(action={"kind": "jump", "key": "terrace"})
        data["steps"][0]["when"] = [marker(name) for name in sorted(guard)]
        result, playback = self.drive(data, [guard, guard, guard, guard, set(), guard, guard, {"新任务"}, {"新任务"}])
        self.assertTrue(result.ok)
        self.assertEqual([action.kind for action in playback.actions], ["jump", "jump"])

    def test_terrace_base_requires_the_hanging_rail_and_a_gap(self):
        frame = Image.new("RGB", (1920, 1080), (103, 96, 84))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((1000, 678, 1074, 754), fill=(151, 87, 224))
        draw.rectangle((1000, 751, 1074, 812), fill=(241, 118, 32))
        self.assertIsNone(terrace_jump_base(frame))
        draw.rectangle((1000, 15, 1074, 349), fill=(67, 135, 175))
        self.assertAlmostEqual(terrace_jump_base(frame), 1037, delta=3)
        draw.rectangle((1000, 350, 1074, 677), fill=(92, 136, 180))
        self.assertIsNone(terrace_jump_base(frame))

    def test_terrace_spring_excludes_green_ground_and_suspended_wall(self):
        frame = Image.new("RGB", (1920, 1080), (90, 86, 71))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((390, 722, 455, 757), fill=(134, 250, 32))
        draw.ellipse((485, 745, 570, 779), fill=(140, 255, 53))
        draw.rectangle((477, 771, 574, 791), fill=(27, 70, 167))
        draw.rectangle((820, 15, 895, 346), fill=(59, 129, 175))
        self.assertEqual(len(terrace_spring_course(frame)), 1)
        (point, gate), = terrace_spring_course(frame)
        self.assertAlmostEqual(point[0], 527, delta=3)
        self.assertIsNone(gate)
        draw.rectangle((820, 539, 895, 813), fill=(59, 129, 175))
        (point, gate), = terrace_spring_course(frame)
        self.assertAlmostEqual(gate[1], 895, delta=3)
        self.assertTrue(gate[2])
        draw.rectangle((820, 346, 895, 539), fill=(112, 145, 182))
        (point, gate), = terrace_spring_course(frame)
        self.assertFalse(gate[2])

    def test_spring_dash_tracks_wall_when_spring_leaves_frame_and_requires_clearance(self):
        frame = Image.new("RGB", (1920, 1080), (91, 86, 73))
        draw = ImageDraw.Draw(frame)
        draw.ellipse((1098, 930, 1173, 964), fill=(145, 250, 41))
        draw.rectangle((1096, 956, 1175, 979), fill=(37, 89, 162))
        draw.rectangle((827, 45, 898, 442), fill=(126, 153, 178))
        self.assertIsNone(terrace_spring_wall(frame))
        draw.rectangle((780, 443, 898, 672), fill=(40, 130, 181))
        stable = terrace_spring_wall(frame)
        self.assertIsNotNone(stable)
        tracker = TerraceBounceTracker(frame, stable)
        self.assertFalse(tracker.read(frame).ready_to_dash)
        moving = Image.new("RGB", frame.size, (91, 86, 73))
        moving.paste(frame, (164, 218))
        self.assertIsNone(terrace_spring_wall(moving))
        read = tracker.read(moving)
        self.assertAlmostEqual(read.wall[2], stable.wall[2] + 164, delta=3)
        self.assertAlmostEqual(read.wall[3], stable.wall[3] + 218, delta=3)
        draw = ImageDraw.Draw(moving)
        draw.rectangle((1142, 624, 1151, 661), fill=(124, 247, 189))
        self.assertFalse(tracker.read(moving).ready_to_dash)
        draw.rectangle((1142, 464, 1151, 502), fill=(124, 247, 189))
        ready = tracker.read(moving.resize((1280, 720)))
        self.assertTrue(ready.ready_to_dash)
        self.assertGreaterEqual(ready.height, 126)
        self.assertIsNone(tracker.read(Image.new("RGB", frame.size, (91, 86, 73))))
        displaced = Image.new("RGB", frame.size, (91, 86, 73))
        displaced.paste(frame, (-400, -140))
        self.assertIsNone(terrace_spring_wall(displaced))
        recovered = terrace_spring_wall(displaced, recovering=True)
        self.assertAlmostEqual(recovered.spring[0], stable.spring[0] - 400, delta=3)
        self.assertAlmostEqual(recovered.wall[2], stable.wall[2] - 400, delta=3)

    def test_terrace_recognizes_wall_below_a_connected_gray_ceiling(self):
        frame = Image.new("RGB", (1920, 1080), (91, 86, 73))
        draw = ImageDraw.Draw(frame)
        draw.ellipse((1268, 1002, 1355, 1041), fill=(145, 250, 41))
        draw.rectangle((1268, 1031, 1355, 1052), fill=(37, 89, 162))
        draw.rectangle((590, 41, 1080, 144), fill=(126, 153, 178))
        draw.rectangle((1006, 100, 1080, 532), fill=(126, 153, 178))
        draw.rectangle((875, 533, 1080, 801), fill=(40, 130, 181))
        draw.rectangle((1006, 533, 1080, 600), fill=(85, 142, 178))

        reading = terrace_spring_wall(frame)
        self.assertIsNotNone(reading)
        for actual, expected in zip(reading.wall, (1006, 41, 1080, 532)):
            self.assertAlmostEqual(actual, expected, delta=4)

    def test_terrace_recovery_uses_jump_only_after_no_wall_and_spring_motion(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._terrace_input_ready = Mock(return_value=True)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._terrace_leap = Mock(return_value=True)
        blocked = TerraceSpringWall((1312, 1025), (1008, 0, 1082, 532))
        moved = TerraceSpringWall((1276, 1025), (972, 0, 1046, 532))
        entry.Screenshot.take_screenshot.return_value = driver.frame
        bounce_read = SimpleNamespace(ready_to_dash=False, height=-140, wall=blocked.wall)
        entry.TerraceBounceTracker = Mock(return_value=SimpleNamespace(read=Mock(return_value=bounce_read)))
        entry.terrace_spring_wall = Mock(side_effect=[blocked, blocked, moved, moved, moved])
        ticks = iter(range(100))
        entry.time = SimpleNamespace(monotonic=lambda: next(ticks) * .25, sleep=Mock())
        keyboard = SimpleNamespace(keyDown=Mock(), keyUp=Mock())

        with patch.dict(sys.modules, {"pyautogui": keyboard}):
            self.assertTrue(driver._terrace_wait_for_bounce(blocked))
            driver._terrace_hold_direction.assert_called_once_with("d", (1312 - 1110) / 426)
            driver._terrace_leap.assert_not_called()
            self.assertTrue(driver._terrace_wait_for_bounce(blocked))
            driver._terrace_leap.assert_called_once_with("d", .12)
            self.assertTrue(driver._terrace_wait_for_bounce(moved))
            self.assertEqual(driver._terrace_hold_direction.call_count, 2)
            self.assertTrue(driver._terrace_wait_for_bounce(moved))
            self.assertFalse(driver._terrace_wait_for_bounce(moved))
        self.assertEqual(driver._terrace_leap.call_count, 2)

    def test_terrace_never_repeats_earlier_obstacle_when_bounce_hides_the_spring(self):
        entry = load_windows_route_entry(Mock())
        entry.terrace_upgrade_portal = entry.terrace_upgrade_gate = Mock(return_value=None)
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._match = Mock(return_value=True)
        driver._terrace_first_spring = Mock(return_value=True)
        driver.terrace_spring_started = True
        entry.terrace_spring_wall = Mock(return_value=None)
        entry.terrace_air_wall = Mock(return_value=None)
        entry.terrace_arc_base = Mock(return_value=None)
        entry.terrace_arc_surface = Mock(return_value=False)
        entry.terrace_exit_wall = Mock(return_value=None)
        entry.terrace_orb_platform = Mock(return_value=None)
        entry.terrace_orb_wall = Mock(return_value=None)
        entry.terrace_orb_lift = Mock(return_value=None)
        entry.terrace_portal = Mock(return_value=None)
        entry.terrace_deck_marker = Mock(return_value=None)
        entry.terrace_deck_pickup = Mock(return_value=None)
        entry.terrace_roof_channel = Mock(return_value=None)
        entry.terrace_shaft_entry = Mock(return_value=None)
        entry.terrace_shaft_platform = Mock(return_value=None)
        entry.terrace_shaft_fork = entry.terrace_shaft_crown = Mock(return_value=None)
        self.assertFalse(driver._terrace_jump())
        entry.terrace_spring_wall.assert_called_once_with(driver.frame[0], recovering=True)
        driver._terrace_first_spring.assert_not_called()

    def test_terrace_recognizes_a_dash_from_the_wall_without_the_spring_in_view(self):
        frame = Image.new("RGB", (1920, 1080), (91, 86, 73))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((590, 246, 1080, 329), fill=(126, 153, 178))
        draw.rectangle((1006, 247, 1080, 735), fill=(126, 153, 178))
        draw.rectangle((590, 737, 1080, 1020), fill=(85, 142, 178))

        self.assertIsNone(terrace_spring_wall(frame))
        self.assertFalse(terrace_air_wall(frame).ready_to_dash)
        draw.rectangle((1134, 583, 1151, 640), fill=(124, 247, 189))
        self.assertTrue(terrace_air_wall(frame).ready_to_dash)
        draw.rectangle((590, 246, 1005, 329), fill=(91, 86, 73))
        self.assertIsNone(terrace_air_wall(frame))

    def test_terrace_resumes_from_a_wall_below_the_dash_height(self):
        entry = load_windows_route_entry(Mock())
        entry.terrace_upgrade_portal = entry.terrace_upgrade_gate = Mock(return_value=None)
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._match = Mock(return_value=True)
        driver._terrace_input_ready = Mock(return_value=True)
        driver._terrace_first_spring = Mock()
        driver._terrace_leap = Mock(return_value=True)
        driver._terrace_dash_from_bounce = Mock(return_value=True)
        entry.terrace_jump_wall = Mock(return_value=None)
        entry.terrace_jump_base = Mock(return_value=None)
        entry.terrace_spring_wall = Mock(return_value=None)
        entry.terrace_arc_base = Mock(return_value=None)
        entry.terrace_arc_surface = Mock(return_value=False)
        entry.terrace_exit_wall = Mock(return_value=None)
        entry.terrace_orb_platform = Mock(return_value=None)
        entry.terrace_orb_wall = Mock(return_value=None)
        entry.terrace_orb_lift = Mock(return_value=None)
        entry.terrace_portal = Mock(return_value=None)
        entry.terrace_deck_marker = Mock(return_value=None)
        entry.terrace_deck_pickup = Mock(return_value=None)
        entry.terrace_roof_channel = Mock(return_value=None)
        entry.terrace_shaft_entry = Mock(return_value=None)
        entry.terrace_shaft_platform = Mock(return_value=None)
        entry.terrace_shaft_fork = entry.terrace_shaft_crown = Mock(return_value=None)
        low = TerraceBounce((1006, 135, 1080, 625), 638)
        high = TerraceBounce((1006, 289, 1080, 779), 638)
        entry.terrace_air_wall = Mock(side_effect=(low, low, high))
        next_frame = (Mock(), None, None)
        entry.Screenshot.take_screenshot.return_value = next_frame
        entry.time = SimpleNamespace(monotonic=lambda: 12, sleep=Mock())

        self.assertTrue(driver._terrace_jump())
        self.assertTrue(driver.terrace_spring_started)
        driver._terrace_first_spring.assert_not_called()
        driver._terrace_leap.assert_called_once_with("a", .02)
        driver._terrace_dash_from_bounce.assert_called_once_with(next_frame, high)

    def test_terrace_roof_requires_an_open_wall_and_the_player_under_the_roof(self):
        frame = Image.new("RGB", (1920, 1080), (91, 86, 73))
        draw = ImageDraw.Draw(frame)
        stone = (126, 153, 178)
        blue = (47, 128, 173)
        draw.rectangle((650, 192, 1045, 926), fill=blue)
        draw.rectangle((1046, 196, 1535, 289), fill=stone)
        for seam in (220, 244, 269):
            draw.rectangle((1046, seam, 1535, seam + 3), fill=(91, 86, 73))
        draw.rectangle((1046, 681, 1535, 926), fill=blue)
        self.assertIsNone(terrace_roof_channel(frame))
        draw.rectangle((1134, 583, 1151, 640), fill=(124, 247, 189))
        reading = terrace_roof_channel(frame.resize((1280, 720)))
        self.assertIsNotNone(reading)
        self.assertAlmostEqual(reading[0], 1046, delta=8)
        draw.rectangle((1464, 290, 1535, 680), fill=stone)
        self.assertIsNone(terrace_roof_channel(frame))

    def test_terrace_arc_base_requires_the_ramp_and_the_player_above_the_deck(self):
        frame = Image.new("RGB", (1920, 1080), (91, 86, 73))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((630, 684, 1045, 1000), fill=(47, 128, 173))
        draw.rectangle((1046, 680, 1455, 711), fill=(210, 237, 17))
        draw.rectangle((1128, 586, 1150, 658), fill=(124, 247, 189))
        self.assertIsNone(terrace_arc_base(frame))
        draw.arc((626, -120, 1406, 675), 148, 235, fill=(243, 79, 156), width=16)
        self.assertAlmostEqual(terrace_arc_base(frame), 1046, delta=7)
        draw.rectangle((1128, 586, 1150, 658), fill=(91, 86, 73))
        self.assertIsNone(terrace_arc_base(frame))

    def test_terrace_arc_surface_requires_the_colored_edge_directly_below_the_player(self):
        frame = Image.new("RGB", (1920, 1080), (91, 86, 73))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((1118, 587, 1140, 644), fill=(124, 247, 189))
        draw.line((681, 147, 698, 480, 926, 668), fill=(247, 80, 198), width=18)
        draw.polygon(((940, 677), (1028, 686), (1142, 688), (1268, 671), (1268, 900), (940, 900)), fill=(47, 128, 173))
        self.assertFalse(terrace_arc_surface(frame))
        draw.line((940, 677, 1028, 686, 1142, 688, 1268, 671), fill=(49, 238, 211), width=10)
        self.assertTrue(terrace_arc_surface(frame.resize((1280, 720))))

    def test_terrace_arc_surface_survives_camera_roll_and_one_sided_support(self):
        for shift in (0, -128):
            with self.subTest(camera_shift=shift):
                frame = Image.new("RGB", (1920, 1080), (91, 86, 73))
                draw = ImageDraw.Draw(frame)
                edge = (780 + shift, 446, 960 + shift, 654, 1080 + shift, 684,
                        1195 + shift, 681, 1265 + shift, 660)
                draw.line(edge, fill=(245, 86, 169), width=12)
                draw.rectangle((1130 + shift, 582, 1144 + shift, 647), fill=(124, 247, 189))
                self.assertFalse(terrace_arc_surface(frame))
                draw.polygon(((1160 + shift, 688), (1195 + shift, 681), (1265 + shift, 660),
                              (1290 + shift, 790), (1160 + shift, 770)), fill=(47, 128, 173))
                draw.line(edge, fill=(245, 86, 169), width=12)
                self.assertTrue(terrace_arc_surface(frame))

    def test_terrace_hold_releases_direction_when_input_is_interrupted(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._terrace_input_ready = Mock(side_effect=(True, False))
        keyboard = SimpleNamespace(keyDown=Mock(), keyUp=Mock())
        with patch.dict(sys.modules, {"pyautogui": keyboard}):
            self.assertFalse(driver._terrace_hold_direction("d", .5))
        keyboard.keyDown.assert_called_once_with("d", _pause=False)
        keyboard.keyUp.assert_called_once_with("d", _pause=False)

    def test_terrace_exit_wall_requires_the_metal_base_and_the_landed_character(self):
        frame = Image.new("RGB", (1920, 1080), (91, 86, 73))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((0, 714, 1919, 1079), fill=(116, 70, 45))
        draw.rectangle((16, 211, 147, 682), fill=(126, 153, 178))
        draw.rectangle((1140, 780, 1150, 850), fill=(124, 247, 189))
        self.assertIsNone(terrace_exit_wall(frame))
        draw.rectangle((16, 682, 147, 890), fill=(40, 93, 130))
        self.assertAlmostEqual(terrace_exit_wall(frame).wall[2], 148, delta=6)
        draw.rectangle((625, 211, 716, 682), fill=(126, 153, 178))
        draw.rectangle((625, 682, 716, 890), fill=(40, 93, 130))
        nearest = terrace_exit_wall(frame)
        self.assertAlmostEqual(nearest.wall[2], 718, delta=6)
        self.assertAlmostEqual(nearest.wall[3], 682, delta=6)
        draw.rectangle((1140, 780, 1150, 850), fill=(116, 70, 45))
        self.assertIsNone(terrace_exit_wall(frame))

    def test_terrace_exit_approach_stops_when_wall_does_not_get_closer(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._record_terrace_dash = Mock()
        self.assertTrue(driver._terrace_approach_exit_wall(330))
        self.assertFalse(driver._terrace_approach_exit_wall(337))
        self.assertTrue(driver._terrace_approach_exit_wall(760))
        self.assertEqual(driver._terrace_hold_direction.call_count, 2)

    def test_terrace_orb_wall_needs_the_trail_and_real_orbs_on_both_sides(self):
        frame = Image.new("RGB", (1920, 1080), (91, 86, 73))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((1005, 336, 1078, 892), fill=(126, 153, 178))
        for y in range(392, 891, 70):
            draw.line((1005, y, 1078, y), width=4, fill=(48, 60, 68))
        draw.rectangle((1135, 585, 1146, 645), fill=(124, 247, 189))
        for x, y in ((838, 526), (1244, 800)):
            draw.ellipse((x - 42, y - 42, x + 42, y + 42), fill=(118, 55, 230),
                         outline=(65, 235, 255), width=6)
            draw.polygon(((x - 92, y - 24), (x - 45, y - 20), (x - 49, y + 19)), fill=(65, 235, 255))
        reading = terrace_orb_wall(frame)
        self.assertIsNotNone(reading)
        self.assertAlmostEqual(reading.wall[2], 1080, delta=6)
        draw.rectangle((1135, 585, 1146, 645), fill=(91, 86, 73))
        self.assertIsNone(terrace_orb_wall(frame))
        draw.rectangle((1135, 585, 1146, 645), fill=(124, 247, 189))
        draw.ellipse((796, 484, 880, 568), fill=(91, 86, 73), outline=(65, 235, 255), width=6)
        self.assertIsNone(terrace_orb_wall(frame))

    def test_terrace_orb_wall_rechecks_before_dashing_and_caps_retries(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._tap_terrace_dash = Mock(return_value=True)
        driver._record_terrace_dash = Mock()
        reading = TerraceBounce((1005, 336, 1080, 892), 601)
        self.assertFalse(driver._terrace_dash_orb_wall(reading))
        driver._tap_terrace_dash.assert_not_called()
        self.assertTrue(driver._terrace_dash_orb_wall(reading))
        self.assertFalse(driver._terrace_dash_orb_wall(reading))
        self.assertTrue(driver._terrace_dash_orb_wall(reading))
        self.assertFalse(driver._terrace_dash_orb_wall(reading))
        self.assertFalse(driver._terrace_dash_orb_wall(reading))
        self.assertEqual(driver._tap_terrace_dash.call_args_list, [call("a"), call("a")])
        next_wall = TerraceBounce((978, 180, 1065, 855), 590)
        self.assertFalse(driver._terrace_dash_orb_wall(next_wall))
        self.assertTrue(driver._terrace_dash_orb_wall(next_wall))

    def test_terrace_lift_matches_a_bank_of_springs_and_a_vertical_orb(self):
        frame = Image.new("RGB", (1920, 1080), (91, 86, 73))
        draw = ImageDraw.Draw(frame)
        for x in (807, 874, 942, 1011, 1080):
            draw.rectangle((x - 28, 927, x + 28, 969), fill=(40, 93, 130))
            draw.rounded_rectangle((x - 28, 928, x + 28, 952), radius=7, fill=(178, 250, 70))
        draw.ellipse((900, 138, 984, 222), fill=(118, 55, 230), outline=(65, 235, 255), width=6)
        self.assertIsNone(terrace_orb_lift(frame))
        draw.polygon(((942, 65), (905, 134), (980, 134)), fill=(65, 235, 255))
        reading = terrace_orb_lift(frame)
        self.assertIsNotNone(reading)
        self.assertAlmostEqual(reading.orb[0], 942, delta=6)
        self.assertAlmostEqual(reading.orb[1], 180, delta=6)
        self.assertIsNone(reading.trail_y)
        draw.rectangle((765, 900, 961, 980), fill=(91, 86, 73))
        self.assertIsNone(terrace_orb_lift(frame))

    def test_terrace_portal_requires_a_supported_path_to_the_door(self):
        frame = Image.new("RGB", (1920, 1080), (52, 57, 71))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((877, 534, 978, 636), fill=(248, 112, 239))
        draw.rectangle((877, 637, 978, 669), fill=(248, 203, 235))
        draw.rectangle((890, 552, 966, 669), fill=(35, 92, 154))
        self.assertIsNone(terrace_portal(frame))
        draw.rectangle((857, 673, 1340, 701), fill=(207, 247, 35))
        x, y = terrace_portal(frame)
        self.assertAlmostEqual(x, 928, delta=3)
        self.assertAlmostEqual(y, 534, delta=3)
        draw.rectangle((1000, 667, 1050, 706), fill=(52, 57, 71))
        self.assertIsNone(terrace_portal(frame))

    def test_terrace_upgrade_gate_requires_matching_orange_landings_and_a_door(self):
        frame = Image.new("RGB", (1920, 1080), (61, 120, 167))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((900, 120, 999, 250), fill=(252, 144, 237))
        draw.rectangle((916, 141, 978, 237), fill=(43, 88, 160))
        draw.rectangle((774, 244, 1125, 320), fill=(254, 196, 147))
        self.assertIsNone(terrace_upgrade_gate(frame))
        draw.rectangle((776, 786, 1124, 874), fill=(255, 177, 68))
        gate = terrace_upgrade_gate(frame)
        self.assertIsNotNone(gate)
        self.assertAlmostEqual(gate.door[0], 950, delta=3)
        self.assertAlmostEqual(gate.floor[2], 786, delta=3)
        draw.rectangle((900, 120, 999, 240), fill=(61, 120, 167))
        self.assertIsNone(terrace_upgrade_gate(frame))

    def test_terrace_upgrade_dash_requires_consistent_frames_and_is_bounded(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), (0, 0, 1920, 1080), 1)
        driver._terrace_input_ready = Mock(return_value=True)
        driver._relative_box = Mock()
        driver._click = Mock(return_value=True)
        driver._hold_terrace_dash_up = Mock(return_value=(None,))
        driver._record_terrace_dash = Mock()
        entry.time = SimpleNamespace(sleep=Mock())
        gate = TerraceUpgradeGate((952, 122), (774, 1126, 788))
        displaced = TerraceUpgradeGate((925, 122), gate.floor)
        self.assertFalse(driver._terrace_cross_upgrade_gate(displaced))
        for _ in range(3):
            self.assertFalse(driver._terrace_cross_upgrade_gate(gate))
            self.assertTrue(driver._terrace_cross_upgrade_gate(gate))
        self.assertFalse(driver._terrace_cross_upgrade_gate(gate))
        self.assertFalse(driver._terrace_cross_upgrade_gate(gate))
        self.assertEqual(driver._click.call_count, 6)
        self.assertEqual(driver._hold_terrace_dash_up.call_count, 3)

    def test_upgrade_portal_matches_door_on_the_same_orange_platform(self):
        frame = Image.new("RGB", (1920, 1080), (61, 120, 167))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((900, 540, 999, 680), fill=(252, 144, 237))
        draw.rectangle((916, 555, 978, 676), fill=(43, 88, 160))
        draw.rectangle((774, 786, 1125, 874), fill=(254, 196, 147))
        self.assertIsNone(terrace_upgrade_portal(frame))
        draw.rectangle((774, 676, 1125, 754), fill=(254, 196, 147))
        x, y = terrace_upgrade_portal(frame)
        self.assertAlmostEqual(x, 950, delta=3)
        self.assertAlmostEqual(y, 540, delta=3)

    def test_terrace_shaft_entry_requires_scaffolding_and_a_unique_orb_above_it(self):
        frame = Image.new("RGB", (1920, 1080), (135, 203, 227))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((462, 817, 1448, 899), fill=(56, 141, 221))
        draw.rectangle((450, 541, 1440, 600), fill=(145, 178, 207))
        draw.ellipse((418, 551, 461, 595), fill=(177, 238, 65))
        draw.ellipse((940, 826, 979, 871), fill=(113, 118, 221))
        self.assertIsNone(terrace_shaft_entry(frame))
        draw.ellipse((940, 330, 979, 375), fill=(113, 118, 221))
        x, y = terrace_shaft_entry(frame)
        self.assertAlmostEqual(x, 960, delta=2)
        self.assertAlmostEqual(y, 352, delta=2)
        draw.ellipse((988, 330, 1025, 375), fill=(113, 118, 221))
        self.assertIsNone(terrace_shaft_entry(frame))
        draw.rectangle((988, 330, 1026, 376), fill=(135, 203, 227))
        draw.rectangle((418, 551, 449, 595), fill=(135, 203, 227))
        draw.rectangle((450, 551, 461, 595), fill=(145, 178, 207))
        self.assertIsNone(terrace_shaft_entry(frame))

    def test_terrace_shaft_uses_short_dash_only_after_two_stable_frame_readings(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.terrace_upgrade_portal_interacted = True
        driver.frame = (Mock(), None, None)
        driver._match = Mock(return_value=True)
        driver._terrace_double_jump = Mock(return_value=True)
        driver._tap_terrace_dash = Mock(return_value=True)
        driver._record_terrace_dash = Mock()
        entry.terrace_shaft_platform = Mock(return_value=None)
        entry.terrace_shaft_fork = entry.terrace_shaft_crown = Mock(return_value=None)
        entry.terrace_shaft_entry = Mock(side_effect=[(960, 340), (960, 362), (961, 363), None])
        self.assertFalse(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertTrue(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        driver._terrace_double_jump.assert_called_once_with(.12)
        driver._tap_terrace_dash.assert_called_once_with("w")
        entry.terrace_shaft_entry = Mock(return_value=(960, 350))
        self.assertFalse(driver._terrace_jump())
        self.assertTrue(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertEqual(driver._tap_terrace_dash.call_count, 2)

    def test_shaft_platform_recognizes_character_separately_from_the_orb_and_reflections(self):
        sky = (94, 170, 219)
        frame = Image.new("RGB", (1920, 1080), sky)
        draw = ImageDraw.Draw(frame)
        draw.rectangle((428, 440, 478, 805), fill=(49, 100, 143))
        draw.rectangle((1430, 440, 1488, 805), fill=(49, 100, 143))
        draw.rectangle((462, 808, 1454, 836), fill=(216, 240, 69))
        draw.ellipse((936, 290, 979, 335), fill=(113, 118, 221))
        draw.ellipse((993, 718, 1026, 755), fill=(193, 197, 211))
        self.assertIsNone(terrace_shaft_platform(frame))
        draw.rectangle((1030, 729, 1041, 774), fill=(78, 229, 208))
        reading = terrace_shaft_platform(frame)
        self.assertIsNotNone(reading)
        self.assertAlmostEqual(reading.orb[0], 958, delta=3)
        self.assertAlmostEqual(reading.player_x, 1009, delta=3)
        self.assertAlmostEqual(reading.floor_y, 808, delta=3)
        draw.rectangle((1430, 440, 1488, 805), fill=sky)
        self.assertIsNone(terrace_shaft_platform(frame))

    def test_shaft_platform_rechecks_after_alignment_and_changes_dash_after_a_confirmed_return(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._terrace_double_jump = Mock(return_value=True)
        driver._tap_terrace_dash = Mock(return_value=True)
        driver._hold_terrace_dash_up = Mock(return_value=(None,))
        driver._record_terrace_dash = Mock()
        offset = TerraceShaftPlatform((960, 314), 1006, 806)
        aligned = TerraceShaftPlatform((960, 314), 962, 807)
        self.assertFalse(driver._terrace_cross_shaft_platform(offset))
        self.assertTrue(driver._terrace_cross_shaft_platform(offset))
        driver._terrace_hold_direction.assert_called_once_with("a", 46 / 475)
        driver._terrace_double_jump.assert_not_called()
        self.assertFalse(driver._terrace_cross_shaft_platform(aligned))
        self.assertTrue(driver._terrace_cross_shaft_platform(aligned))
        driver._tap_terrace_dash.assert_called_once_with("w")
        driver._hold_terrace_dash_up.assert_not_called()
        self.assertFalse(driver._terrace_cross_shaft_platform(aligned))
        self.assertTrue(driver._terrace_cross_shaft_platform(aligned))
        driver._hold_terrace_dash_up.assert_called_once_with()
        self.assertFalse(driver._terrace_cross_shaft_platform(aligned))
        self.assertFalse(driver._terrace_cross_shaft_platform(aligned))
        self.assertEqual(driver._terrace_double_jump.call_count, 2)

    def test_upper_shaft_platform_tracks_the_wings_at_both_ends_of_their_cycle(self):
        sky = (94, 170, 219)
        frame = Image.new("RGB", (1920, 1080), sky)
        draw = ImageDraw.Draw(frame)
        draw.rectangle((428, 435, 478, 805), fill=(49, 100, 143))
        draw.rectangle((1430, 435, 1488, 805), fill=(49, 100, 143))
        draw.rectangle((462, 794, 1454, 824), fill=(216, 240, 69))
        draw.ellipse((1278, 699, 1319, 744), fill=(193, 197, 211))
        draw.rectangle((1320, 710, 1331, 759), fill=(78, 229, 208))
        for x, y in ((617, 554), (1302, 554)):
            draw.rectangle((x - 30, y - 85, x + 30, y + 29), fill=(247, 144, 174))
        self.assertIsNone(terrace_shaft_platform(frame))
        draw.rectangle((1110, 201, 1170, 315), fill=(247, 144, 174))
        self.assertIsNone(terrace_shaft_platform(frame))
        draw.rectangle((1110, 320, 1170, 343), fill=(216, 240, 69))
        reading = terrace_shaft_platform(frame)
        self.assertIsNotNone(reading)
        self.assertTrue(reading.boosted)
        self.assertAlmostEqual(reading.orb[0], 1302, delta=2)
        self.assertAlmostEqual(reading.player_x, 1298, delta=3)
        self.assertAlmostEqual(reading.fixed_orb[0], 1140, delta=3)
        for x in (617, 1302):
            draw.rectangle((x - 33, 468, x + 33, 585), fill=sky)
            draw.rectangle((x - 30, 111, x + 30, 225), fill=(247, 144, 174))
        raised = terrace_shaft_platform(frame)
        self.assertIsNotNone(raised)
        self.assertTrue(raised.boosted)
        self.assertEqual(raised.orb[0], reading.orb[0])
        self.assertLess(raised.orb[1], reading.orb[1])
        for x in (617, 1302):
            draw.rectangle((x - 33, 109, x + 33, 227), fill=sky)
        hidden = terrace_shaft_platform(frame)
        self.assertTrue(hidden.boosted)
        self.assertAlmostEqual(hidden.orb[0], reading.orb[0], delta=6)
        self.assertIsNone(hidden.orb[1])

    def test_upper_shaft_platform_rechecks_player_and_limits_launches(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._terrace_double_jump = Mock(return_value=True)
        driver._hold_terrace_dash_up = Mock(return_value=(None,))
        driver._record_terrace_dash = Mock()
        far = TerraceShaftPlatform((1301, 554), 960, 794, boosted=True)
        far_hidden = TerraceShaftPlatform((1300, None), 960, 794, boosted=True)
        aligned_raised = TerraceShaftPlatform((1302, 202), 1290, 795, boosted=True)
        aligned_hidden = TerraceShaftPlatform((1300, None), 1290, 795, boosted=True)
        aligned = TerraceShaftPlatform((1302, 555), 1290, 795, boosted=True)
        self.assertFalse(driver._terrace_cross_shaft_platform(far))
        self.assertTrue(driver._terrace_cross_shaft_platform(far_hidden))
        driver._terrace_hold_direction.assert_called_once_with("d", .41)
        self.assertFalse(driver._terrace_cross_shaft_platform(aligned_raised))
        self.assertFalse(driver._terrace_cross_shaft_platform(aligned_raised))
        self.assertFalse(driver._terrace_cross_shaft_platform(aligned_hidden))
        driver._hold_terrace_dash_up.assert_not_called()
        self.assertTrue(driver._terrace_cross_shaft_platform(aligned))
        driver._terrace_double_jump.assert_not_called()
        self.assertFalse(driver._terrace_cross_shaft_platform(aligned))
        self.assertTrue(driver._terrace_cross_shaft_platform(aligned))
        driver._terrace_double_jump.assert_called_once_with(.12)
        self.assertFalse(driver._terrace_cross_shaft_platform(aligned))
        self.assertFalse(driver._terrace_cross_shaft_platform(aligned))
        self.assertEqual(driver._hold_terrace_dash_up.call_count, 2)
        self.assertEqual(driver.terrace_shaft_platform_launches, 0)

    def test_upper_shaft_platform_starts_at_fixed_orb_before_trying_the_right_wing(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._terrace_double_jump = Mock(return_value=True)
        driver._hold_terrace_dash_up = Mock(return_value=(None,))
        driver._record_terrace_dash = Mock()
        near = TerraceShaftPlatform((1300, None), 1172, 808, boosted=True, fixed_orb=(1140, 300))
        standing = TerraceShaftPlatform((1300, None), 1151, 808, boosted=True, fixed_orb=(1140, 300))
        self.assertFalse(driver._terrace_cross_shaft_platform(near))
        self.assertTrue(driver._terrace_cross_shaft_platform(near))
        driver._terrace_hold_direction.assert_called_once_with("a", .115)
        self.assertFalse(driver._terrace_cross_shaft_platform(standing))
        self.assertTrue(driver._terrace_cross_shaft_platform(standing))
        self.assertEqual(driver._terrace_hold_direction.call_count, 1)
        driver._terrace_double_jump.assert_called_once_with(.12)
        driver._hold_terrace_dash_up.assert_called_once_with()
        self.assertEqual(driver._record_terrace_dash.call_args.args[1], "shaft-fixed")
        self.assertFalse(driver._terrace_cross_shaft_platform(standing))
        self.assertTrue(driver._terrace_cross_shaft_platform(standing))
        self.assertEqual(driver._terrace_hold_direction.call_args.args[0], "d")

    def test_roof_pipe_requires_a_blue_brick_support(self):
        frame = Image.new("RGB", (1920, 1080), (43, 86, 115))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((1629, 450, 1844, 531), fill=(37, 44, 235))
        self.assertIsNone(terrace_roof_pipe(frame))
        draw.rectangle((1629, 534, 1919, 686), fill=(59, 144, 207))
        reading = terrace_roof_pipe(frame)
        x, y = reading.pipe
        self.assertAlmostEqual(x, 1737, delta=4)
        self.assertAlmostEqual(y, 450, delta=4)
        self.assertIsNone(reading.player)

    def test_roof_pipe_checks_progress_before_getting_closer(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._match = Mock(return_value=True)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._terrace_double_jump = Mock(return_value=True)
        driver._record_terrace_dash = Mock()
        driver.terrace_shaft_portal_interacted = True
        distant = TerraceRoofPipe((1737, 450), (955, 570))
        close = TerraceRoofPipe((580, 530), (800, 580))
        entry.terrace_roof_pipe.side_effect = [distant, distant] + [close] * 6
        for _ in range(3):
            self.assertFalse(driver._terrace_jump())
            self.assertTrue(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertEqual(driver._terrace_hold_direction.call_args_list,
                         [call("d", .68)] + [call("a", 208 / 630)] * 2)
        self.assertEqual(driver._terrace_double_jump.call_args_list, [call(.12)] * 2)

    def test_roof_pipe_centers_from_the_rim_before_pressing_down(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._terrace_input_ready = Mock(return_value=True)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._terrace_double_jump = Mock()
        edge = TerraceRoofPipe((751, 676), (806, 562))
        closer = TerraceRoofPipe((764, 676), (806, 562))
        near_center = TerraceRoofPipe((775, 676), (806, 562))
        center = TerraceRoofPipe((799, 676), (807, 562))
        for landed in (edge, closer, near_center):
            self.assertFalse(driver._terrace_reach_roof_pipe(landed))
            self.assertTrue(driver._terrace_reach_roof_pipe(landed))
        self.assertEqual(driver._terrace_hold_direction.call_args_list,
                         [call("a", min(.18, .11 + (offset - 28) / 430)) for offset in (55, 42, 31)])
        driver._terrace_double_jump.assert_not_called()
        self.assertFalse(driver._terrace_reach_roof_pipe(center))
        entry.auto.press_key.assert_not_called()
        self.assertTrue(driver._terrace_reach_roof_pipe(center))
        entry.auto.press_key.assert_called_once_with("s", .16)

    def test_roof_pipe_retries_the_other_down_key_once_in_the_same_scene(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._terrace_input_ready = Mock(return_value=True)
        driver.frame = (Mock(), None, None)
        driver._match = Mock(return_value=True)
        on_pipe = TerraceRoofPipe((1100, 660), (1111, 555))
        too_high = TerraceRoofPipe((1100, 650), (1111, 521))
        with patch.object(entry.time, "monotonic", return_value=10) as clock:
            self.assertFalse(driver._terrace_reach_roof_pipe(too_high))
            self.assertFalse(driver._terrace_reach_roof_pipe(on_pipe))
            entry.auto.press_key.assert_not_called()
            self.assertTrue(driver._terrace_reach_roof_pipe(on_pipe))
            self.assertFalse(driver._terrace_reach_roof_pipe(on_pipe))
            entry.auto.press_key.assert_called_once_with("s", .16)
            clock.return_value = 13.5
            self.assertFalse(driver._terrace_jump())  # 场景切换或丢帧后不能重用上一次地标。
            entry.auto.press_key.assert_called_once_with("s", .16)
            self.assertFalse(driver._terrace_reach_roof_pipe(on_pipe))
            self.assertTrue(driver._terrace_reach_roof_pipe(on_pipe))
            clock.return_value = 17.0
            self.assertFalse(driver._terrace_reach_roof_pipe(on_pipe))
            self.assertFalse(driver._terrace_reach_roof_pipe(on_pipe))
        self.assertEqual(entry.auto.press_key.call_args_list, [call("s", .16), call("down", .16)])

    def test_shaft_portal_requires_a_wide_floor_under_the_same_portal(self):
        frame = Image.new("RGB", (1920, 1080), (43, 86, 115))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((895, 490, 1025, 650), fill=(252, 144, 237))
        draw.rectangle((916, 516, 1004, 648), fill=(43, 88, 160))
        draw.rectangle((740, 674, 1120, 717), fill=(216, 240, 69))
        self.assertIsNone(terrace_shaft_portal(frame))
        draw.rectangle((116, 674, 1803, 717), fill=(216, 240, 69))
        x, y = terrace_shaft_portal(frame)
        self.assertAlmostEqual(x, 960, delta=4)
        self.assertAlmostEqual(y, 490, delta=4)

    def test_shaft_portal_resumes_after_ice_and_does_not_repeat_interaction(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._match = Mock(return_value=True)
        driver._terrace_input_ready = Mock(return_value=True)
        driver._nearby_interaction = Mock(side_effect=["传送", None, "传送", "传送"])
        driver.terrace_shaft_ice_launches = 1
        driver.terrace_portal_interacted = True
        entry.cfg.get_game_hotkey.return_value = "f"
        entry.terrace_shaft_portal.side_effect = [(959, 490)] * 5 + [None]
        for _ in range(3):
            self.assertFalse(driver._terrace_jump())
            entry.auto.press_key.assert_not_called()
        self.assertTrue(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        entry.auto.press_key.assert_called_once_with("f", .12)

    def test_shaft_ice_requires_the_platform_and_a_standing_player(self):
        sky = (38, 115, 189)
        frame = Image.new("RGB", (1920, 1080), sky)
        draw = ImageDraw.Draw(frame)
        draw.rectangle((428, 440, 478, 805), fill=(49, 100, 143))
        draw.rectangle((1430, 440, 1488, 805), fill=(49, 100, 143))
        draw.rectangle((462, 808, 1454, 836), fill=(216, 240, 69))
        draw.rectangle((1010, 175, 1226, 391), fill=(27, 200, 244))
        draw.rectangle((974, 284, 1013, 306), fill=(27, 200, 244))
        draw.ellipse((1079, 245, 1159, 325), fill=(209, 239, 180))
        draw.ellipse((1134, 718, 1170, 755), fill=(193, 197, 211))
        self.assertIsNone(terrace_shaft_ice(frame))
        draw.rectangle((1181, 729, 1192, 774), fill=(78, 229, 208))
        reading = terrace_shaft_ice(frame)
        self.assertIsNotNone(reading)
        self.assertAlmostEqual(reading.block[0], 1118, delta=4)
        self.assertAlmostEqual(reading.block[1], 392, delta=4)
        self.assertAlmostEqual(reading.player_x, 1152, delta=4)
        draw.rectangle((1430, 440, 1488, 805), fill=sky)
        self.assertIsNone(terrace_shaft_ice(frame))

    def test_shaft_ice_rechecks_alignment_and_caps_launches_after_return(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._match = Mock(return_value=True)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._terrace_double_jump = Mock(return_value=True)
        driver._tap_terrace_dash = Mock(return_value=True)
        driver._hold_terrace_dash_up = Mock(return_value=(None,))
        driver._record_terrace_dash = Mock()
        entry.terrace_shaft_crown = entry.terrace_shaft_fork = Mock(return_value=None)
        entry.terrace_shaft_platform = entry.terrace_shaft_entry = Mock(return_value=None)
        entry.terrace_portal = Mock(return_value=None)
        left = TerraceShaftIce((1118, 392), 1030)
        aligned = TerraceShaftIce((1118, 392), 1123)
        entry.terrace_shaft_ice.side_effect = [left, left, aligned, aligned, aligned, None,
                                               aligned, aligned, aligned, aligned]

        self.assertFalse(driver._terrace_jump())
        self.assertTrue(driver._terrace_jump())
        driver._terrace_hold_direction.assert_called_once_with("d", 88 / 475)
        driver._terrace_double_jump.assert_not_called()
        self.assertFalse(driver._terrace_jump())
        self.assertTrue(driver._terrace_jump())
        driver._tap_terrace_dash.assert_called_once_with("w")
        self.assertFalse(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        driver._hold_terrace_dash_up.assert_not_called()
        self.assertTrue(driver._terrace_jump())
        driver._hold_terrace_dash_up.assert_called_once_with()
        self.assertFalse(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertEqual(driver._terrace_double_jump.call_count, 2)

    def test_shaft_crown_locates_a_player_only_after_confirming_the_roof_and_pads(self):
        frame = Image.new("RGB", (1920, 1080), (94, 170, 219))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((428, 110, 478, 960), fill=(49, 100, 143))
        draw.rectangle((1430, 110, 1488, 960), fill=(49, 100, 143))
        draw.rectangle((479, 80, 1428, 105), fill=(216, 240, 69))
        draw.rectangle((476, 107, 1428, 184), fill=(168, 187, 204))
        draw.rectangle((1110, 235, 1170, 349), fill=(247, 144, 174))
        draw.rectangle((1110, 365, 1170, 390), fill=(216, 240, 69))
        self.assertIsNone(terrace_shaft_crown(frame))
        draw.rectangle((743, 696, 805, 721), fill=(216, 240, 69))
        draw.ellipse((1122, 670, 1162, 716), fill=(193, 197, 211))
        airborne = terrace_shaft_crown(frame)
        self.assertIsNotNone(airborne)
        self.assertIsNone(airborne.player)
        draw.rectangle((1151, 706, 1191, 739), fill=(66, 46, 106))
        airborne = terrace_shaft_crown(frame)
        self.assertAlmostEqual(airborne.orb[0], 1140, delta=3)
        self.assertAlmostEqual(airborne.roof_y, 184, delta=3)
        self.assertAlmostEqual(airborne.player[0], 1142, delta=4)
        self.assertAlmostEqual(airborne.player[1], 693, delta=5)

    def test_shaft_crown_climbs_at_the_bounce_peak_then_dashes_at_the_roof(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._terrace_input_ready = Mock(return_value=True)
        driver._terrace_double_jump = Mock(return_value=True)
        driver._hold_terrace_dash_up = Mock(return_value=(None,))
        driver._record_terrace_dash = Mock()
        peak = TerraceShaftCrown((1140, 338), 177, (1144, 692))
        self.assertFalse(driver._terrace_cross_shaft_crown(peak))
        driver._hold_terrace_dash_up.assert_not_called()
        self.assertTrue(driver._terrace_cross_shaft_crown(peak))
        driver._terrace_double_jump.assert_called_once_with(.12)
        self.assertEqual(driver._record_terrace_dash.call_args.args[1], "shaft-crown-climb")
        near_roof = TerraceShaftCrown((1140, 330), 172, (1140, 257))
        self.assertFalse(driver._terrace_cross_shaft_crown(near_roof))
        self.assertTrue(driver._terrace_cross_shaft_crown(near_roof))
        driver._terrace_double_jump.assert_called_once()
        self.assertEqual(driver._record_terrace_dash.call_args.args[1], "shaft-crown-roof")

    def test_shaft_fork_keeps_the_core_at_the_bottom_edge_and_requires_both_wings(self):
        sky = (94, 170, 219)
        frame = Image.new("RGB", (1920, 1080), sky)
        draw = ImageDraw.Draw(frame)
        wall = (49, 100, 143)
        draw.rectangle((428, 0, 478, 1079), fill=wall)
        draw.rectangle((1430, 0, 1488, 1079), fill=wall)
        core = (113, 118, 221)
        for x, y in ((959, 246), (959, 1064), (677, 572)):
            draw.ellipse((x - 22, y - 22, x + 22, y + 22), fill=core)
        self.assertIsNone(terrace_shaft_fork(frame))
        draw.ellipse((1211, 550, 1255, 594), fill=core)
        x, y = terrace_shaft_fork(frame)
        self.assertAlmostEqual(x, 959, delta=2)
        self.assertAlmostEqual(y, 246, delta=2)
        draw.rectangle((1430, 0, 1488, 1079), fill=sky)
        self.assertIsNone(terrace_shaft_fork(frame))

    def test_shaft_peak_needs_the_player_at_the_right_height(self):
        sky = (94, 170, 219)
        frame = Image.new("RGB", (1920, 1080), sky)
        draw = ImageDraw.Draw(frame)
        upper = (959, 246)
        draw.ellipse((944, 600, 986, 640), fill=(193, 197, 211))
        self.assertFalse(terrace_shaft_bounce_peak(frame, upper))
        draw.rectangle((962, 640, 986, 682), fill=(46, 31, 52))
        self.assertTrue(terrace_shaft_bounce_peak(frame, upper))
        self.assertFalse(terrace_shaft_bounce_peak(frame, (959, 185)))

    def test_shaft_fork_reestablishes_two_frame_confirmation_after_a_missing_frame(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.terrace_shaft_platform_launches = 1
        driver._match = Mock(return_value=True)
        driver.frame = (Mock(), None, None)
        driver._terrace_input_ready = Mock(return_value=True)
        driver._terrace_double_jump = Mock(return_value=True)
        driver._hold_terrace_dash_up = Mock(return_value=(None,))
        driver._record_terrace_dash = Mock()
        upper = (959, 246)
        entry.terrace_shaft_fork = Mock(side_effect=[upper, None, upper, (959, 217), upper, upper])
        entry.terrace_shaft_bounce_peak = Mock(return_value=True)
        entry.terrace_shaft_platform = entry.terrace_shaft_entry = entry.terrace_shaft_crown = Mock(return_value=None)
        self.assertFalse(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertTrue(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        driver._terrace_double_jump.assert_called_once_with(.12)
        driver._hold_terrace_dash_up.assert_called_once_with()

    def test_upgrade_portal_requires_two_matching_prompts_even_after_the_first_portal(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.terrace_portal_interacted = True
        driver._terrace_input_ready = Mock(return_value=True)
        driver._nearby_interaction = Mock(side_effect=["传送", None, "传送", "传送"])
        entry.cfg.get_game_hotkey.return_value = "f"
        for _ in range(3):
            self.assertFalse(driver._terrace_enter_upgrade_portal((950, 542)))
        self.assertTrue(driver._terrace_enter_upgrade_portal((951, 542)))
        self.assertFalse(driver._terrace_enter_upgrade_portal((951, 543)))
        entry.auto.press_key.assert_called_once_with("f", .12)

    def test_terrace_portal_walks_after_two_readings_and_interacts_once(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._read_marker_distance = Mock(return_value=None)
        driver._nearby_interaction = Mock(return_value=None)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._terrace_input_ready = Mock(return_value=True)
        entry.cfg.get_game_hotkey.return_value = "f"
        self.assertFalse(driver._terrace_enter_portal((928, 534)))
        self.assertFalse(driver._terrace_enter_portal((928, 534)))
        driver._terrace_hold_direction.assert_not_called()
        driver._read_marker_distance.return_value = 1
        self.assertFalse(driver._terrace_enter_portal((928, 534)))
        self.assertTrue(driver._terrace_enter_portal((928, 534)))
        driver._terrace_hold_direction.assert_called_once_with("a", .25)
        driver._nearby_interaction.return_value = "传送"
        self.assertFalse(driver._terrace_enter_portal((1095, 534)))
        self.assertTrue(driver._terrace_enter_portal((1097, 534)))
        self.assertFalse(driver._terrace_enter_portal((1097, 534)))
        driver._nearby_interaction.assert_called_with(("传送",), exact=True)
        entry.auto.press_key.assert_called_once_with("f", .12)

    def test_terrace_deck_walks_towards_marker_only_while_advancing(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._terrace_hold_direction = Mock(return_value=True)
        self.assertFalse(driver._terrace_cross_deck(422))
        self.assertFalse(driver._terrace_cross_deck(560))
        self.assertTrue(driver._terrace_cross_deck(564))
        driver._terrace_hold_direction.assert_called_once_with("a", .58)
        self.assertFalse(driver._terrace_cross_deck(565))
        self.assertFalse(driver._terrace_cross_deck(568))
        self.assertFalse(driver._terrace_cross_deck(741))
        self.assertTrue(driver._terrace_cross_deck(743))
        self.assertEqual(driver._terrace_hold_direction.call_count, 2)

    def test_deck_pickup_requires_both_the_framed_upgrade_and_its_platform(self):
        frame = Image.new("RGB", (1920, 1080), (48, 60, 79))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((500, 588, 1400, 737), fill=(57, 183, 231))
        draw.rectangle((545, 933, 1470, 1079), fill=(129, 73, 46))
        draw.rectangle((0, 670, 335, 754), fill=(250, 147, 32))
        self.assertIsNone(terrace_deck_pickup(frame))
        draw.rectangle((100, 457, 181, 518), fill=(255, 237, 167))
        draw.rectangle((106, 463, 175, 512), fill=(250, 194, 151))
        reading = terrace_deck_pickup(frame)
        self.assertIsNotNone(reading)
        self.assertAlmostEqual(reading.platform[1], 335, delta=4)
        self.assertAlmostEqual(reading.pickup[0], 141, delta=4)
        draw.rectangle((545, 933, 1470, 1079), fill=(48, 60, 79))
        self.assertIsNone(terrace_deck_pickup(frame))

    def test_deck_pickup_walks_without_the_quest_marker_then_jumps_when_in_range(self):
        entry = load_windows_route_entry(Mock())
        entry.terrace_upgrade_portal = entry.terrace_upgrade_gate = Mock(return_value=None)
        entry.terrace_shaft_entry = Mock(return_value=None)
        entry.terrace_shaft_platform = Mock(return_value=None)
        entry.terrace_shaft_fork = entry.terrace_shaft_crown = Mock(return_value=None)
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._match = Mock(return_value=True)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._terrace_leap = Mock(return_value=True)
        far = TerraceDeckPickup((0, 334, 670), (141, 487))
        near = TerraceDeckPickup((617, 949, 670), (758, 487))
        entry.terrace_portal = Mock(return_value=None)
        entry.terrace_deck_pickup = Mock(side_effect=[far, far, far, far, near, near])
        entry.terrace_deck_marker = Mock(side_effect=AssertionError("任务图标已被追踪栏遮住"))
        self.assertFalse(driver._terrace_jump())
        self.assertTrue(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertFalse(driver._terrace_jump())
        self.assertTrue(driver._terrace_jump())
        driver._terrace_hold_direction.assert_called_once_with("a", .58)
        self.assertEqual(driver._terrace_leap.call_args.args[0], "a")
        self.assertEqual(driver._terrace_leap.call_args.kwargs, {"count": 2})

    def test_terrace_lift_aligns_then_uses_the_bounce_height_for_the_up_dash(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (Mock(), None, None)
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._hold_terrace_dash_up = Mock(return_value=(None,))
        driver._record_terrace_dash = Mock()
        driver._terrace_input_ready = Mock(return_value=True)
        self.assertTrue(driver._terrace_launch_from_springs(TerraceOrbLift((943, 178), 944, 510)))
        driver._terrace_hold_direction.assert_called_once_with("a", 155 / 426)
        driver._hold_terrace_dash_up.assert_not_called()
        self.assertTrue(driver._terrace_launch_from_springs(TerraceOrbLift((1093, 181), 945, 520)))
        driver._hold_terrace_dash_up.assert_called_once_with()

    def test_terrace_dash_keeps_the_direction_held_through_right_button_release(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._relative_box = Mock(return_value=((1500, 840), (1550, 875)))
        driver._terrace_input_ready = Mock(return_value=True)
        entry.auto.calculate_click_position.return_value = (1524, 857)
        entry.time = SimpleNamespace(sleep=Mock())
        inputs = Mock()

        with patch.dict(sys.modules, {"pyautogui": inputs}):
            self.assertTrue(driver._tap_terrace_dash("a"))
        self.assertEqual(inputs.mock_calls, [
            call.moveTo(1524, 857, duration=.09, _pause=False),
            call.keyDown("a", _pause=False),
            call.mouseDown(button="right", _pause=False),
            call.mouseUp(button="right", _pause=False),
            call.keyUp("a", _pause=False),
        ])

    def test_terrace_dash_releases_direction_if_focus_is_lost_before_click(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._relative_box = Mock(return_value=((1500, 840), (1550, 875)))
        driver._terrace_input_ready = Mock(side_effect=[True, True, False])
        entry.auto.calculate_click_position.return_value = (1524, 857)
        entry.time = SimpleNamespace(sleep=Mock())
        inputs = Mock()

        with patch.dict(sys.modules, {"pyautogui": inputs}):
            self.assertFalse(driver._tap_terrace_dash("a"))
        inputs.mouseDown.assert_not_called()
        inputs.keyUp.assert_called_once_with("a", _pause=False)

    def terrace_tutorial_route(self):
        data = definition(action={"kind": "jump", "key": "terrace"})
        hud = {"二次元JUMP", "前往酒店露台", "冲刺"}
        tutorial = {"宇宙形态", "关闭"}
        data["steps"][0].update(
            when=[marker(name) for name in sorted(hud)],
            tutorial={"title": marker("宇宙形态"),
                      "close": {"text": "关闭", "crop": [0.45, 0.8, 0.1, 0.05]}},
            timeout=30,
        )
        return data, hud, tutorial

    def test_terrace_tutorial_resumes_from_modal_and_requires_two_matching_frames(self):
        data, hud, tutorial = self.terrace_tutorial_route()
        result, playback = self.drive(data, [tutorial, {"宇宙形态"}, tutorial, tutorial, tutorial, set()]
                                      + [hud] * 4 + [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual([action.kind for action in playback.actions], ["click", "jump"])
        self.assertEqual(playback.actions[0].target.target, "关闭")

    def test_terrace_tutorial_interrupts_movement_even_when_hud_is_detected(self):
        data, hud, tutorial = self.terrace_tutorial_route()
        result, playback = self.drive(data, [hud] * 5 + [hud | tutorial, hud | {"宇宙形态"}, hud | tutorial,
                                                       hud | tutorial, tutorial, set()]
                                      + [hud] * 2 + [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual([action.kind for action in playback.actions], ["jump", "click", "jump"])

    def test_tutorial_turns_one_page_then_rechecks_the_close_button(self):
        data, hud, _ = self.terrace_tutorial_route()
        data["steps"][0]["tutorial"]["turn_page"] = True
        tutorial = self.read(data).steps[0].tutorials[0]
        first = {tutorial.title.target, tutorial.next_page.target}
        last = {tutorial.title.target, tutorial.close.target}
        result, playback = self.drive(data, [first] * 4 + [last, first, last, last, set()]
                                      + [hud] * 4 + [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual([action.target for action in playback.actions if action.kind == "click"],
                         [tutorial.next_page, tutorial.close])

    def test_tutorial_stops_if_the_last_page_never_appears(self):
        data, _, _ = self.terrace_tutorial_route()
        data["steps"][0]["tutorial"]["turn_page"] = True
        tutorial = self.read(data).steps[0].tutorials[0]
        first = {tutorial.title.target, tutorial.next_page.target}
        result, playback = self.drive(data, [first] * 40)
        self.assertFalse(result.ok)
        self.assertIn("教学已翻到末页", result.message)
        self.assertEqual([action.target for action in playback.actions], [tutorial.next_page])

    def test_terrace_upgrade_tutorial_can_resume_directly(self):
        data, hud, _ = self.terrace_tutorial_route()
        first = data["steps"][0]["tutorial"]
        data["steps"][0]["tutorial"] = [first, {**first, "title": marker("会员升级")}]
        data["steps"].append({"when": [marker("不相关目标")], "action": {"kind": "watch"}})
        upgrade = {"会员升级", "关闭"}
        result, playback = self.drive(data, [upgrade] * 3 + [set()] + [hud] * 4 + [{"不相关目标"}] * 2
                                      + [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual([action.kind for action in playback.actions], ["click", "jump"])
        self.assertEqual(playback.scans[4:6], [hud | {"宇宙形态", "会员升级", "关闭"}] * 2)

    def test_terrace_resumes_after_two_slow_full_scans_without_a_popup(self):
        data, hud, _ = self.terrace_tutorial_route()
        playback = Playback([hud] * 5 + [{"新任务"}] * 2)

        def slow_scan(marks):
            if {mark.target for mark in marks} >= hud and len(playback.scans) < 3:
                playback.now += 13.0
            return Playback.observe(playback, marks)

        playback.observe = slow_scan
        result = run_route(self.read(data), playback, check=lambda: None, report=lambda _: None,
                           clock=lambda: playback.now, sleep=playback.sleep)
        self.assertTrue(result.ok)
        self.assertEqual([action.kind for action in playback.actions], ["jump"])

    def test_terrace_separate_tutorials_share_close_button_but_not_close_receipts(self):
        data, hud, first_popup = self.terrace_tutorial_route()
        first = data["steps"][0]["tutorial"]
        data["steps"][0]["tutorial"] = [first, {**first, "title": marker("会员升级")}]
        upgrade = {"会员升级", "关闭"}
        result, playback = self.drive(data, [first_popup] * 3 + [set()] + [hud] * 4
                                      + [hud | upgrade] * 3 + [set()] + [hud] * 2 + [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual([action.kind for action in playback.actions], ["click", "jump", "click", "jump"])

    def test_tutorial_rejects_empty_list_and_duplicate_titles(self):
        data, _, _ = self.terrace_tutorial_route()
        first = data["steps"][0]["tutorial"]
        for tutorials in ([], [first, first]):
            with self.subTest(tutorials=tutorials), self.assertRaises(RouteError):
                data["steps"][0]["tutorial"] = tutorials
                self.read(data)

    def test_tutorial_without_confirmed_dismissal_stops_instead_of_clicking_again(self):
        data, hud, tutorial = self.terrace_tutorial_route()
        result, playback = self.drive(data, [hud] * 5 + [hud | tutorial] * 2 + [set(), tutorial])
        self.assertFalse(result.ok)
        self.assertIn("教学已关闭", result.message)
        self.assertEqual([action.kind for action in playback.actions], ["jump", "click"])

    def test_tutorial_rejects_partial_close_and_shared_title_crop(self):
        data, _, _ = self.terrace_tutorial_route()
        tutorial = data["steps"][0]["tutorial"]
        for close in ({"text": "关闭", "crop": [0.45, 0.8, 0.1, 0.05], "include": True}, marker("关闭")):
            tutorial["close"] = close
            with self.subTest(close=close), self.assertRaises(RouteError):
                self.read(data)

    def test_loader_rejects_unsupported_actions_and_unsafe_retries(self):
        for action in ({"kind": "move", "key": "w", "seconds": 25}, {"kind": "navigate", "key": "esc"},
                       {"kind": "click", "landmark": 1}, {"kind": "watch"}):
            with self.subTest(action=action), self.assertRaises(RouteError):
                self.read(definition("chest", action))
        data = definition()
        data["steps"][0]["retries"] = 1
        with self.assertRaises(RouteError):
            self.read(data)

    def test_loader_reads_builtin_story(self):
        repo = Path(__file__).resolve().parents[2]
        route = load_route(repo / "assets" / "field_routes" / "story.json", "story")
        self.assertEqual(route.steps[0].action.kind, "navigate")
        self.assertFalse(route.steps[2].resume)
        self.assertEqual(route.steps[4].action.kind, "interact")
        self.assertTrue(route.steps[8].play_after)
        self.assertFalse(route.steps[8].resume)
        self.assertEqual(route.steps[2].when, route.steps[8].when)
        self.assertEqual(route.steps[9].action.kind, "watch")
        self.assertIn("寻找真珠", {landmark.target for landmark in route.steps[10].when})
        checkpoints = {
            landmark.target: step for step in route.steps for landmark in step.when
        }
        boarding_step = checkpoints["前往派对车厢"]
        civilians_step = checkpoints["尝试安抚民众"]
        choices_step = checkpoints["消除对未来的恐惧"]
        phone_step = checkpoints["星穹列车一家人"]
        host_step = checkpoints["与叽米对话"]
        escort_step = checkpoints["跟随叽米"]
        self.assertTrue(boarding_step.action.primary)
        self.assertTrue(boarding_step.action.stairs)
        self.assertEqual(boarding_step.action.interact_with, ("派对车厢",))
        self.assertTrue(civilians_step.resume)
        self.assertTrue(civilians_step.action.primary)
        self.assertIn("尝试安抚民众", {landmark.target for landmark in civilians_step.when})
        self.assertTrue(choices_step.resume)
        self.assertEqual(choices_step.action.kind, "watch")
        self.assertEqual({landmark.target for landmark in choices_step.when},
                         {"消除对未来的恐惧", "消除对家乡的担忧"})
        self.assertTrue(phone_step.resume)
        self.assertEqual(phone_step.action.kind, "watch")
        self.assertIn("星穹列车一家人", {landmark.target for landmark in phone_step.when})
        self.assertGreaterEqual(phone_step.timeout, 600)
        self.assertEqual(host_step.action.interact_with, ("叽米",))
        self.assertIn("与叽米对话", {landmark.target for landmark in host_step.when})
        self.assertTrue(escort_step.resume)
        self.assertTrue(escort_step.action.map_guide)
        self.assertEqual({landmark.target for landmark in escort_step.when},
                         {"跟随叽米", "前往会见翡翠", "千星城中心城区"})
        terrace_entry, terrace_course = [step for step in route.steps
                                        if any(mark.target == "前往酒店露台" for mark in step.when)]
        self.assertTrue(terrace_entry.action.map_guide)
        self.assertTrue(terrace_entry.action.jump_gate)
        self.assertEqual(terrace_course.action.kind, "jump")
        self.assertTrue(terrace_course.resume)
        self.assertEqual([tutorial.title.target for tutorial in terrace_course.tutorials], ["宇宙形态", "会员升级"])
        self.assertEqual(checkpoints["与翡翠会谈"].action.interact_with, ("翡翠",))
        terrace_exit = next(step for step in route.steps if step.action.exit_marker and step.action.gate_level == 3)
        terrace_return_course = next(step for step in route.steps if step.action.key == "terrace-return")
        self.assertTrue(terrace_exit.action.map_guide)
        self.assertTrue(terrace_exit.action.exit_marker)
        self.assertEqual(terrace_exit.action.gate_level, 3)
        self.assertTrue(terrace_return_course.resume)
        self.assertEqual(terrace_return_course.when, {TERRACE_RETURN_SCENE})
        self.assertEqual(terrace_return_course.tutorials[0].title.target, "美学视窗")
        self.assertEqual(checkpoints["快捷阅读"].action.key, "esc")
        self.assertGreater(checkpoints["快捷阅读"].read_for, 0)
        self.assertTrue(any(step.when == {FIELD_REPORT_PHONE_SCENE} and step.action.kind == "watch"
                            for step in route.steps))
        field_contact = checkpoints["与外勤专员接头"]
        scott = checkpoints["与斯科特交谈"]
        self.assertTrue(field_contact.action.search_area)
        self.assertTrue(scott.resume)
        self.assertTrue(scott.action.map_guide)
        self.assertEqual(scott.action.interact_with, ("斯科特",))
        invitation = checkpoints["用餐邀请函"]
        self.assertEqual({landmark.target for landmark in invitation.when}, {"快捷阅读", "用餐邀请函"})
        self.assertTrue(invitation.resume)
        self.assertTrue(invitation.play_after)
        self.assertGreaterEqual(invitation.read_for, 45)
        self.assertEqual(invitation.action.kind, "back")
        restaurant = checkpoints["倒悬餐厅"].action
        self.assertTrue(restaurant.exit_marker)
        self.assertEqual(restaurant.interact_with, ("倒悬餐厅",))
        self.assertEqual({landmark.target for landmark in route.finish},
                         {"关于他人的痛苦", "看看斯科特去哪了"})

    def test_route_continues_at_a_later_station_after_a_cutscene(self):
        data = definition(action={"kind": "approach", "key": "a"})
        data["steps"].append({"when": [marker("瞬时目标")], "action": {"kind": "interact"}})
        data["steps"].append({"when": [marker("后续站点")], "action": {"kind": "watch"}})
        result, playback = self.drive(data, [{"起点"}] * 4 + [set()] * 7
                                      + [{"后续站点"}] * 6 + [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual([action.kind for action in playback.actions], ["approach", "watch"])

    def test_route_verifies_an_already_completed_segment_without_input(self):
        result, playback = self.drive(definition(), [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual(playback.actions, [])

    def test_speech_bubble_choice_requires_dialogue_controls_and_waits_before_clicking(self):
        entry = load_windows_route_entry(Mock())
        clock = Mock(return_value=10.0)
        entry.time = SimpleNamespace(monotonic=clock)
        entry.dialogue_buttons = Mock(return_value=(False, False))
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (None, None, None)
        driver._has_focus = Mock(return_value=True)
        driver._phone_reply = Mock(return_value=None)
        driver._click = Mock(return_value=True)
        bubble = ((1310, 740), (1345, 772))
        driver._match = Mock(side_effect=lambda marker: visible.get(marker.target))
        visible = {entry.Img.MESSAGE: bubble}

        driver.play_story()
        self.assertIsNone(driver.movie_pending)
        visible[entry.Img.HIDE] = ((1801, 47), (1837, 72))
        driver.play_story()
        clock.return_value += entry.CHOICE_DELAY - .1
        driver.play_story()
        driver._click.assert_not_called()

        clock.return_value += .2
        driver.play_story()
        clock.return_value += 4
        driver.play_story()
        clock.return_value += 4
        driver.play_story()
        driver._click.assert_called_once_with(bubble)

    def test_phone_reply_shape_rejects_empty_and_flat_panels(self):
        entry = load_windows_route_entry(Mock())
        crop = entry.Crop.PHONE_MSG
        image = Image.new("L", (1920, 1080), 205)
        draw = ImageDraw.Draw(image)
        draw.rectangle((1146, 694, 1755, 744), fill=233)
        self.assertFalse(phone_reply_row(image, crop))
        for x in range(1300, 1590, 16):
            draw.rectangle((x, 710, x + 6, 729), fill=35)
        self.assertTrue(phone_reply_row(image, crop))
        self.assertTrue(phone_reply_row(image.resize((1280, 720)), crop))
        draw.rectangle((1146, 680, 1755, 693), fill=233)
        draw.rectangle((1146, 745, 1755, 759), fill=233)
        self.assertFalse(phone_reply_row(image, crop))

    def test_phone_reply_waits_for_a_stable_label_and_does_not_repeat_it(self):
        entry = load_windows_route_entry(Mock())
        clock = Mock(return_value=10.0)
        entry.time = SimpleNamespace(monotonic=clock)
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (None, None, None)
        driver._has_focus = Mock(return_value=True)
        driver._match = Mock(return_value=None)
        driver._click = Mock(return_value=True)
        row = ((1146, 694), (1756, 745))
        driver._phone_reply = Mock(return_value=("第一条回复", row))

        driver.play_story()
        clock.return_value += entry.CHOICE_DELAY - .1
        driver.play_story()
        driver._click.assert_not_called()
        clock.return_value += .2
        driver.play_story()
        clock.return_value += 4
        driver.play_story()
        driver._click.assert_called_once_with(row)

        driver._phone_reply.return_value = "下一条回复", row
        driver.play_story()
        driver._click.assert_called_once()
        clock.return_value += entry.CHOICE_DELAY + .1
        driver.play_story()
        self.assertEqual(driver._click.call_count, 2)

    def test_field_report_scrolls_then_waits_for_the_final_message_before_close(self):
        entry = load_windows_route_entry(Mock())
        clock = Mock(return_value=10.)
        entry.time = SimpleNamespace(monotonic=clock)
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (None, None, None)
        driver._has_focus = Mock(return_value=True)
        driver._click = Mock(return_value=True)
        close = ((1720, 222), (1760, 263))
        link = ((1380, 774), (1536, 805))
        marks = {entry.PHONE_CLOSE: close, entry.FIELD_REPORT_PHONE_SCENE: link, entry.FIELD_REPORT_LINK: link}
        driver._match = Mock(side_effect=marks.get)

        driver.play_story()
        clock.return_value = 11.9
        driver.play_story()
        entry.auto.mouse_scroll.assert_not_called()
        clock.return_value = 12.1
        driver.play_story()
        entry.auto.mouse_move.assert_called_once_with(1458, 789)
        entry.auto.mouse_scroll.assert_called_once_with(2, direction=-1)
        driver._click.assert_not_called()

        del marks[entry.FIELD_REPORT_LINK]
        del marks[entry.FIELD_REPORT_PHONE_SCENE]
        marks[entry.FIELD_REPORT_TAIL] = link
        driver.play_story()
        clock.return_value = 15.0
        driver.play_story()
        driver._click.assert_not_called()
        clock.return_value = 15.2
        driver.play_story()
        driver.play_story()
        driver._click.assert_called_once_with(close)

    def test_story_task_entry_uses_active_time_excluding_pauses(self):
        # 舍弃硬件依赖，保留真实暂停控制器的属性接口及任务入口。
        controller = Mock()
        controller.switch_to_game.return_value = True
        game = SimpleNamespace(ensure_game_ready=lambda: True, get_game_controller=lambda: controller)
        pause = PauseController()
        pause._paused_total = 12.5

        def check_active_clock(route, driver, *, check, report, clock, pause_time, progress):
            self.assertEqual(clock(), 37.5)
            self.assertEqual(pause_time(), 12.5)
            self.assertEqual(check, pause.checkpoint)
            self.assertEqual(route.mode, "story")
            return Result(True, 1, route.evidence)

        with TemporaryDirectory() as directory:
            route_dir = Path(directory) / "field_routes"
            route_dir.mkdir()
            (route_dir / "story.json").write_text(json.dumps(definition()), encoding="utf-8")
            entry = load_windows_route_entry(game, directory)
            entry.pause_ctl = pause
            entry.time = SimpleNamespace(monotonic=lambda: 50.0)
            entry.run_route = check_active_clock
            self.assertTrue(entry.run("story", Mock()))
