from dataclasses import replace
from contextlib import nullcontext
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

import cv2
import numpy as np
from PIL import Image, ImageDraw

import tasks
from tasks.field_chests import ChestCount, ChestFrame, run_hunt
from tasks.field_route_vision import (
    AcademyShaftFrame, academy_production_beam, academy_production_sill, academy_shaft_frame,
    FerryPromenadeReading, FerryPromenadeSteering, ferry_promenade_reading, _promenade_lane,
    GravityRamp, GravityRampSteering, ferry_hall_reading, gravity_ramp_path,
    inventory_slot_centers, inventory_use_enabled,
    StreetBridgeReading, StreetBridgeSteering, StreetLaneReading, StreetLaneSteering, street_detour_side,
    street_lane_reading, street_stair_reading,
    QuestSteering, SideScrollSteering, TerraceBounce, TerraceBounceTracker, TerraceSpringWall, chest_reading, fraction_label, interaction_row, phone_reply_row, quest_passage_reading, quest_reading, quest_vertical_pointer, restaurant_bar_exit, restaurant_doorway,
    anonymous_dialogue_prompt, close_exit_beacon, jump_gate_prompt_row, minimap_quest_reading, minimap_search_area, office_exit_orb, story_exit_gate, story_jump_gate, terrace_air_wall, terrace_arc_base,
    _lit_exit_arrow, studio_console_marker, tower_lobby_threshold, tower_office_clear_side, tower_office_landing, tower_office_opening,
    StudioDeskLane, StudioExitCorridor, StudioInvertedPipe, StudioJumpFloor, StudioScreenJump,
    studio_desk_lane, studio_inverted_pipe, studio_screen_jump,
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
    TERRACE_WINDOW_TOP_LEFT, TERRACE_WINDOW_TOP_RIGHT, TERRACE_WINDOW_BOTTOM,
)
from tasks.field_routes import (
    Action, COURTYARD_PHONE_SCENE, FIELD_REPORT_PHONE_SCENE, JADE_PEARL_PHONE_SCENE, Landmark, MARCH_PHONE_SCENE,
    Result, RouteError, SILVER_WOLF_PHONE_SCENE,
    STUDIO_CONTROL_SCENE, STUDIO_HOST_SCENE, STUDIO_JUMP_GATE_SCENE, STUDIO_JUMP_SCENE,
    STUDIO_PHONE_SCENE, TERRACE_RETURN_SCENE, TOWER_KENNETH_SCENE, TRAIN_RETURN_PHONE_SCENE,
    load_route, run_route,
)
from utils.pause import PauseController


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
    entry.restaurant_stair_beacon = Mock(return_value=None)
    entry.restaurant_upstairs_exit = Mock(return_value=None)
    entry.restaurant_stair_side = Mock(return_value=None)
    entry.restaurant_motion_frame = Mock(return_value=None)
    entry.open_exit_threshold = Mock(return_value=False)
    entry.close_exit_beacon = Mock(return_value=None)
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

    def test_confirmed_original_speed_playback_can_outlast_the_movement_budget(self):
        frames = [{"起点"}] * 4 + [set()] * 27 + [{"新任务"}] * 2
        for advances in (True, False):
            with self.subTest(advances=advances):
                playback = Playback(frames)
                playback.play_story = Mock(return_value=advances)
                result = run_route(self.read(definition()), playback, check=lambda: None, report=lambda _: None,
                                   clock=lambda: playback.now, sleep=playback.sleep)
                self.assertEqual(result.ok, advances)
                self.assertEqual([action.kind for action in playback.actions], ["interact"])

    def test_story_playback_extension_has_a_hard_limit(self):
        playback = Playback([{"起点"}] * 4 + [set()])
        playback.play_story = Mock(return_value=True)
        with patch("tasks.field_routes.STORY_MAX_EXTENSION", 12):
            result = run_route(self.read(definition()), playback, check=lambda: None, report=lambda _: None,
                               clock=lambda: playback.now, sleep=playback.sleep)
        self.assertFalse(result.ok)
        self.assertGreater(playback.now, 20)
        self.assertLess(playback.now, 21)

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
                                 + [prompt] * 2 + [baseline] * 2 + [after] * 2)
        result = playback.run()
        self.assertTrue(result.ok)
        self.assertEqual(result.after.opened, 24)
        self.assertEqual(playback.actions, ["open-map", "close-map", "move", "open-chest", "open-map"])

    def test_inventory_detects_ninth_slot_and_ignores_a_blank_row(self):
        image = Image.new("RGB", (1920, 1080), "#675c52")
        drawn = ImageDraw.Draw(image)
        # Different brightness for the quantity glyphs of normal and disabled cards.
        for x, strength in ((187, 207), (312, 174), (1187, 112)):
            drawn.rectangle((x - 56, 238, x + 56, 263), fill="#171d22")
            drawn.ellipse((x - 8, 246, x + 8, 259), outline=(strength,) * 3, width=3)
        expected = tuple((x / 1920, 197 / 1080) for x in (187, 312, 1187))
        self.assertEqual(inventory_slot_centers(image), expected)
        self.assertEqual(inventory_slot_centers(image.resize((1280, 720))), expected)

    def test_inventory_requires_the_full_local_tool_name_and_a_lit_button(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsChestDriver(Mock())
        image = Image.new("RGB", (1920, 1080), "#515151")
        driver.frame = (image, (0, 0, 1920, 1080), 1)
        driver._labels = Mock(return_value=["感应力学探测棒"])
        driver._match = Mock(return_value=((1595, 971), (1651, 996)))
        self.assertFalse(inventory_use_enabled(image))
        self.assertEqual(driver._inventory_tool("生研院"), "blocked")
        ImageDraw.Draw(image).rectangle((1438, 948, 1820, 1007), fill="#e5e5e5")
        self.assertTrue(inventory_use_enabled(image))
        self.assertEqual(driver._inventory_tool("生研院"), "ready")
        driver._labels.return_value = ["感应力学探测", "气气狸狸"]
        self.assertEqual(driver._inventory_tool("生研院"), "filter")

    def test_blocked_treasure_tool_falls_back_to_the_visible_chest(self):
        area = "生研院"
        field = ChestFrame("field", area=area)
        before = ChestFrame("map", count=ChestCount(area, 1, 22))
        after = ChestFrame("map", count=ChestCount(area, 2, 22))
        ready = ChestFrame("consumables", tool="ready")
        blocked = ChestFrame("consumables", tool="blocked")
        chest = ChestFrame("field", area=area, prompt="普通战利品")
        playback = ChestPlayback([field] * 2 + [before] * 2 + [field] * 2 + [ready, blocked, blocked]
                                 + [chest] * 2 + [field] * 2 + [after] * 2)
        self.assertTrue(playback.run().ok)
        self.assertEqual(playback.actions, ["open-map", "close-map", "open-bag", "close-bag", "open-chest", "open-map"])

    def test_research_academy_map_reads_full_title_and_selected_loot_count(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsChestDriver(Mock())
        image = Image.new("RGB", (1920, 1080), "white")
        ImageDraw.Draw(image).rectangle((1423, 591, 1884, 687), fill="#242424")
        driver.frame = (image, (0, 0, 1920, 1080), 1)
        driver.observe = Mock()
        entry.auto.screenshot = image
        entry.auto.screenshot_pos = (0, 0, 1920, 1080)
        labels = {
            "导航": ((106, 43), (145, 63)),
            "星轨航图": ((1595, 147), (1696, 173)),
            "生研院": ((1487, 627), (1572, 652)),
        }
        count_box = ((241, 146), (315, 171))

        def recognize_crop(*, recognition_only=False):
            x, y, width, height = entry.auto.screenshot_pos
            entry.auto.ocr_result = [
                (box, (label, .99)) for label, box in labels.items()
                if x <= box[0][0] and y <= box[0][1] and box[1][0] <= x + width and box[1][1] <= y + height
            ]
            if x <= count_box[0][0] and y <= count_box[0][1] and count_box[1][0] <= x + width and count_box[1][1] <= y + height:
                count_labels = single_line if recognition_only else detected_lines
                entry.auto.ocr_result.extend((count_box, (label, .92)) for label in count_labels)

        def find_label(target, kind, *args, **kwargs):
            if kind == "text":
                return next((box for box, (label, _) in entry.auto.ocr_result if label == target), None)
            return None

        entry.auto.perform_ocr.side_effect = recognize_crop
        entry.auto.find_element.side_effect = find_label

        for single_line, detected_lines, expected in (
            (("1 / 22",), ("1/2", "22"), ChestCount("生研院", 1, 22)),
            ((), ("0 / 22",), ChestCount("生研院", 0, 22)),
            (("1 /",), ("1/2", "22"), None),
        ):
            with self.subTest(single_line=single_line, detected_lines=detected_lines):
                self.assertEqual(driver.observe_chest("生研院"), ChestFrame("map", count=expected))

        ImageDraw.Draw(image).rectangle((1423, 591, 1884, 687), fill="white")
        single_line = ("1 / 22",)
        self.assertEqual(driver.observe_chest("生研院"), ChestFrame("map"))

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

    def test_academy_roof_reads_switch_and_exit_around_a_balloon(self):
        hsv = np.full((540, 960, 3), (0, 0, 45), dtype=np.uint8)
        hsv[342:351, 275:884] = (44, 220, 218)  # Near-camera platform rail.
        hsv[146:263, :] = (16, 200, 225)
        hsv[111:148, 777:818] = (122, 215, 159)  # Switch socket.
        hsv[152:172, 777:818] = (172, 222, 215)
        hsv[107:141, 532:584] = (117, 223, 213)
        hsv[134:152, 546:570] = (163, 142, 252)  # Glowing underside of the outlet.
        hsv[195:237, 616:649] = (95, 180, 242)  # Floating balloon.
        hsv[291:316, 528:544] = (82, 94, 224)  # Rider's mint cape.
        hsv[280:292, 546:563] = (0, 30, 175)
        hsv[297:310, 547:562] = (0, 0, 105)
        hsv[310:318, 547:562] = (0, 0, 178)
        hsv[280:292, 468:485] = (0, 30, 175)  # Rail fixture without a cape.
        hsv[296:315, 468:485] = (0, 0, 99)

        def read():
            return academy_shaft_frame(Image.fromarray(cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)))

        unlocked = read()
        self.assertIsNotNone(unlocked)
        self.assertIsNone(unlocked.pipe)
        self.assertAlmostEqual(unlocked.landing.player, 554, delta=5)
        self.assertFalse(unlocked.roof_switch_locked)
        self.assertAlmostEqual(unlocked.roof_exit[0], 558, delta=5)

        hsv[86:146, 200:380] = (124, 185, 151)  # Dark obstacle tiles while the switch is untouched.
        locked = read()
        self.assertIsNotNone(locked)
        self.assertTrue(locked.roof_switch_locked)
        self.assertIsNone(locked.roof_exit)

        hsv[86:146, 200:380] = (0, 0, 45)
        hsv[275:325, 525:570] = (0, 0, 45)  # Only the rail fixture remains at the camera edge.
        self.assertIsNone(read())

    def test_academy_roof_checkpoint_tolerates_a_missing_difficulty_only_with_scene_evidence(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        marks = {entry.JUMP_TITLE, entry.ACADEMY_JUMP_OBJECTIVE}
        driver._match = Mock(side_effect=lambda mark: mark in marks)
        landing = StudioJumpFloor(556, 421, 777, 338)
        roof = AcademyShaftFrame(None, (421, 777, 338), None, None, landing=landing, roof_switch=(797, 141))
        driver._read_academy_shaft = Mock(return_value=roof)
        self.assertEqual(driver._academy_scene(), entry.ACADEMY_SHAFT_SCENE)
        driver._read_academy_shaft.return_value = replace(roof, roof_switch=None)
        self.assertIsNone(driver._academy_scene())
        marks.remove(entry.ACADEMY_JUMP_OBJECTIVE)
        driver._read_academy_shaft.return_value = roof
        self.assertIsNone(driver._academy_scene())

    def test_story_resume_keeps_the_academy_assembly_course_open(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.observe = Mock(return_value=set(entry.JUMP_HUD))
        driver._match = Mock(side_effect=lambda mark: mark in {
            entry.ACADEMY_ASSEMBLY_TITLE, entry.ACADEMY_ASSEMBLY_OBJECTIVE,
        })
        driver.act = Mock()
        driver.return_from_jump()
        driver.act.assert_not_called()
        driver.observe.assert_called_once_with(entry.JUMP_HUD | entry.JUMP_PHONE)

    def test_academy_roof_requires_a_fresh_landing_before_moving(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (object(), (0, 0, 1920, 1080), 1)
        driver._terrace_input_ready = Mock(return_value=True)
        driver._terrace_hold_direction = Mock(return_value=True)
        landing = StudioJumpFloor(475, 320, 855, 338)
        roof = AcademyShaftFrame(None, (320, 855, 338), None, None, landing=landing,
                                 roof_switch=(703, 162), roof_switch_locked=True)
        entry.Screenshot.take_screenshot.return_value = (object(), *driver.frame[1:])
        with patch.object(entry.time, "sleep"), patch.object(entry, "academy_shaft_frame") as read:
            read.return_value = replace(roof, landing=replace(landing, player=504))
            self.assertFalse(driver._academy_walk_shaft_roof(roof, hunt=False))
            driver._terrace_hold_direction.assert_not_called()
            driver.academy_shaft_sample = None
            read.return_value = roof
            self.assertTrue(driver._academy_walk_shaft_roof(roof, hunt=False))
        driver._terrace_hold_direction.assert_called_once_with("d", .80)

    def test_academy_roof_crosses_the_same_pipe_in_both_directions(self):
        entry = load_windows_route_entry(Mock())
        for player, locked, direction in ((405, True, "d"), (523, False, "a")):
            with self.subTest(direction=direction):
                driver = entry.WindowsRouteDriver(Mock())
                driver._studio_leap = Mock(return_value=True)
                driver._terrace_hold_direction = Mock(return_value=True)
                driver._nearby_interaction = Mock(return_value=None)
                floor = StudioJumpFloor(player, 100, 825, 338)
                roof = AcademyShaftFrame(None, (100, 825, 338), None, None, landing=floor, roof_lip=(435, 510),
                                         roof_switch=(642, 153), roof_exit=None if locked else (320, 143),
                                         roof_switch_locked=locked)
                driver.academy_shaft_sample = roof
                self.assertTrue(driver._academy_walk_shaft_roof(roof, hunt=False))
                driver._studio_leap.assert_called_once()
                self.assertEqual(driver._studio_leap.call_args.args[0], direction)
                driver._terrace_hold_direction.assert_not_called()
                self.assertEqual(driver.academy_shaft_roof_hops, 1)

    def test_academy_roof_waits_for_unlock_then_triple_jumps_under_the_exit(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._studio_action_input = Mock(return_value=True)
        driver._nearby_interaction = Mock(return_value=None)
        landing = StudioJumpFloor(556, 421, 777, 338)
        roof = AcademyShaftFrame(None, (421, 777, 338), None, None, landing=landing,
                                 roof_switch=(797, 141), roof_exit=(560, 142))
        driver.academy_shaft_sample = replace(roof, roof_switch_locked=True, roof_exit=None)
        self.assertFalse(driver._academy_walk_shaft_roof(roof, hunt=False))
        driver._studio_action_input.assert_not_called()
        self.assertTrue(driver._academy_walk_shaft_roof(roof, hunt=False))
        driver._studio_action_input.assert_called_once_with((), .77, count=3, jump_interval=.31)
        self.assertEqual(driver.academy_shaft_exit_jumps, 1)
        self.assertEqual(driver.academy_shaft_switch_jumps, 0)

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

    def test_open_world_turn_preserves_map_direction_and_rechecks_before_reversing(self):
        steering = QuestSteering(max_search_turns=3)
        self.assertEqual(steering.choose_from_map((-157, 84), "d", open_world=True), ("turn", -540))
        self.assertEqual(steering.choose(None, None, "d", search=True, smooth=True), ("turn", -135))
        right = (1648, 580)
        self.assertIsNone(steering.choose(right, None, "d", search=True, smooth=True))
        self.assertEqual(steering.choose(right, None, "d", search=True, smooth=True), ("turn", 185))
        self.assertEqual(steering.choose(None, None, "d", search=True, smooth=True), ("turn", 135))
        self.assertIsNone(steering.choose(None, None, "d", search=True, smooth=True))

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

    def test_primary_marker_reads_the_local_distance_when_its_tips_blend_into_the_wall(self):
        frame = Image.new("RGB", (1920, 1080), (218, 163, 58))
        draw = ImageDraw.Draw(frame)
        x, y = 984, 275
        for radius, color in ((16, (237, 181, 40)), (8, (31, 26, 16)), (3, (255, 231, 150))):
            draw.polygon(((x, y - radius), (x + radius, y), (x, y + radius), (x - radius, y)), fill=color)
        draw.ellipse((1316, 280, 1322, 286), fill=(255, 231, 150))
        read_wide = Mock(return_value=[])
        read_local = Mock(return_value=9)
        read_normal = Mock(return_value=None)
        result = quest_reading(frame, read_normal, primary=True, distance_labels=read_wide,
                               read_compact_distance=read_local)
        self.assertEqual(result, ((x, y), 9))
        read_local.assert_called_once_with((x, y))
        read_normal.assert_not_called()
        read_wide.assert_not_called()

        read_local.return_value = None
        self.assertEqual(quest_reading(frame, read_normal, primary=True, read_compact_distance=read_local),
                         (None, None))

    def test_guided_primary_uses_local_distance_and_a_confirmed_side_marker_without_wide_ocr(self):
        point, edge = (984, 275), (1623, 390)
        local, normal, wide = Mock(return_value=27), Mock(), Mock()
        with patch("tasks.field_route_vision._passage_points", return_value=[]), \
             patch("tasks.field_route_vision._primary_diamonds", return_value=[point]), \
             patch("tasks.field_route_vision._world_markers", return_value=[(4, point, False)]):
            self.assertEqual(quest_reading(object(), normal, guided_primary=True, read_compact_distance=local,
                                           distance_labels=wide), (point, 27))
            local.assert_called_once_with(point)
        local.reset_mock()
        with patch("tasks.field_route_vision._passage_points", return_value=[]), \
             patch("tasks.field_route_vision._primary_diamonds", return_value=[]), \
             patch("tasks.field_route_vision._world_markers", return_value=[(4, edge, True)]):
            self.assertEqual(quest_reading(object(), normal, guided_primary=True, read_compact_distance=local,
                                           distance_labels=wide), (edge, None))
        local.assert_not_called()
        normal.assert_not_called()
        wide.assert_not_called()

    def test_guided_primary_reads_academy_passage_when_backgrounds_look_like_gold_markers(self):
        point = (270.5, 571.5)
        local, wide = Mock(), Mock()
        with patch("tasks.field_route_vision._passage_points", return_value=[point]), \
             patch("tasks.field_route_vision._world_markers") as generic:
            self.assertEqual(quest_reading(object(), Mock(), guided_primary=True, read_compact_distance=local,
                                           distance_labels=wide), (point, None))
        generic.assert_not_called()
        local.assert_not_called()
        wide.assert_not_called()

    def test_academy_production_inner_sill_needs_bilateral_stripes_floor_and_centered_arrow(self):
        frame = Image.new("RGB", (320, 180), (110, 115, 119))
        draw = ImageDraw.Draw(frame)
        for start in (113, 179):
            for x in range(start, start + 24, 6):
                draw.rectangle((x, 105, x + 3, 107), fill=(206, 109, 44))
        arrow = (915, 330)
        with patch("tasks.field_route_vision._passage_points", return_value=[arrow]) as find_arrow:
            self.assertEqual(academy_production_sill(frame), (arrow, .78))
            blocked = frame.copy()
            ImageDraw.Draw(blocked).rectangle((110, 94, 205, 103), fill=(42, 96, 104))
            self.assertIsNone(academy_production_sill(blocked))
            one_sided = frame.copy()
            ImageDraw.Draw(one_sided).rectangle((176, 104, 215, 108), fill=(110, 115, 119))
            self.assertIsNone(academy_production_sill(one_sided))
            find_arrow.return_value = []
            self.assertIsNone(academy_production_sill(frame))
            find_arrow.return_value = [(712, 331)]
            self.assertIsNone(academy_production_sill(frame))

    def test_academy_production_beam_needs_a_continuous_trail_and_unique_distance(self):
        frame = Image.new("RGB", (960, 540), (75, 80, 85))
        first, second = (1048, 320), (1120, 320)
        read_distance = Mock(return_value=9)
        with patch("tasks.field_route_vision._primary_diamonds", return_value=[first, second]):
            self.assertEqual(academy_production_beam(frame, read_distance), (None, None))
            draw = ImageDraw.Draw(frame)
            for top, bottom in ((185, 203), (206, 221), (225, 240), (244, 260)):
                draw.line((524, top, 524, bottom), fill=(255, 210, 125), width=2)
            self.assertEqual(academy_production_beam(frame, read_distance), (first, 9))
            read_distance.return_value = None
            self.assertEqual(academy_production_beam(frame, read_distance), (None, None))
            read_distance.return_value = 19
            self.assertEqual(academy_production_beam(frame, read_distance), (None, None))
            read_distance.return_value = 9
            draw.line((560, 188, 560, 260), fill=(255, 210, 125), width=2)
            self.assertEqual(academy_production_beam(frame, read_distance), (None, None))
            frame_without_trail = Image.new("RGB", (960, 540), (75, 80, 85))
            draw = ImageDraw.Draw(frame_without_trail)
            for top in (188, 206, 224, 242):
                draw.line((524, top, 524, top + 8), fill=(255, 210, 125), width=2)
            self.assertEqual(academy_production_beam(frame_without_trail, read_distance), (None, None))
            occluded = Image.new("RGB", (960, 540), (75, 80, 85))
            draw = ImageDraw.Draw(occluded)
            draw.line((524, 186, 524, 201), fill=(255, 210, 125), width=2)
            draw.line((524, 275, 524, 312), fill=(255, 210, 125), width=2)
            self.assertEqual(academy_production_beam(occluded, read_distance), (first, 9))
            draw.rectangle((522, 275, 527, 312), fill=(75, 80, 85))
            draw.line((524, 201, 524, 217), fill=(255, 210, 125), width=2)
            self.assertEqual(academy_production_beam(occluded, read_distance), (None, None))
            self.assertEqual(academy_production_beam(occluded, read_distance, tracked_point=second), (None, None))
            self.assertEqual(academy_production_beam(occluded, read_distance, tracked_point=first), (first, 9))

    def test_academy_production_door_waits_for_two_fresh_sill_frames(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._move_camera_or_character = Mock(return_value=True)
        frame = object()
        outer = ((804, 332), .55)
        inner = ((914, 330), .78)
        with (patch.object(entry, "academy_production_sill", side_effect=[outer, inner, None, inner, inner]),
              patch.object(entry, "academy_production_door_reading", return_value=None),
              patch.object(entry, "academy_production_beam", return_value=(None, None)),
              patch.object(entry, "quest_passage_reading", return_value=(None, None))):
            for _ in range(4):
                self.assertFalse(driver._approach_academy_production_door(frame, 0))
            driver._move_camera_or_character.assert_not_called()
            self.assertTrue(driver._approach_academy_production_door(frame, 0))
        driver._move_camera_or_character.assert_called_once_with("w", .78)

    def test_academy_production_lane_extends_stride_only_while_making_progress(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._move_camera_or_character = Mock(return_value=True)
        point = (975, 335)
        readings = [(point, d) for d in (40, 40, 36, 36, 36)]
        with patch.object(entry, "quest_passage_reading", side_effect=readings):
            self.assertFalse(driver._follow_academy_production_lane(None, 0))
            for _ in range(3):
                self.assertTrue(driver._follow_academy_production_lane(None, 0))
            self.assertIsNone(driver._follow_academy_production_lane(None, 0))
        self.assertEqual(driver._move_camera_or_character.call_args_list,
                         [call("w", .88), call("w", 1.32), call("w", .88)])

    def test_academy_production_beam_reconfirms_after_arrow_or_missing_frame_and_stops_on_stall(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._move_camera_or_character = Mock(return_value=True)
        point = (1045, 320)
        driver.production_lane_sample = "通行箭头", point, 9
        driver.production_lane_last_walk = "通行箭头", 9
        readings = [(point, 9), (None, None), (point, 9), (point, 9), (point, 5), (point, 5), (point, 5)]
        with (patch.object(entry, "quest_passage_reading", return_value=(None, None)),
              patch.object(entry, "academy_production_beam", side_effect=readings)):
            result = [driver._follow_academy_production_lane(None, 0) for _ in readings]
        self.assertEqual(result, [False, None, False, True, False, True, True])
        with (patch.object(entry, "quest_passage_reading", return_value=(None, None)),
              patch.object(entry, "academy_production_beam", return_value=(point, 5))):
            self.assertFalse(driver._follow_academy_production_lane(None, 0))
        self.assertEqual(driver._move_camera_or_character.call_args_list,
                         [call("w", .62), call("w", .48), call("w", .48)])

    def test_guided_approach_checks_side_twice_instead_of_walking_into_the_wall(self):
        steering = QuestSteering()
        side_marker, map_reading = (1603, 389), (6, 86)
        self.assertIsNone(steering.choose_guided(side_marker, None, map_reading, "a"))
        self.assertEqual(steering.choose_guided(side_marker, None, map_reading, "a"), ("turn", 170))
        self.assertIsNone(steering.choose_guided(None, None, (-30, 85), "a"))
        self.assertEqual(steering.choose_guided((1011, 354), 24, (7, 81), "a"), ("w", .85))

    def test_distant_ferry_target_rejects_nearby_optional_distance_on_all_reading_paths(self):
        side, front = (817, 251), (1455, 418)
        read_normal = Mock(side_effect=lambda point: 2 if point == side else None)
        read_compact = Mock(return_value=2)
        read_wide = Mock(return_value=[((817, 285), 2), ((1455, 453), 57)])
        with (patch("tasks.field_route_vision._primary_diamonds", return_value=[side]),
              patch("tasks.field_route_vision._world_markers", return_value=[(0, side, False)]),
              patch("tasks.field_route_vision.quest_marker_above_distance",
                    side_effect=lambda _, text: (text[0], text[1] - 35))):
            reading = quest_reading(object(), read_normal, primary=True, minimum_meters=6,
                                    read_compact_distance=read_compact, distance_labels=read_wide)
            self.assertEqual(reading, (front, 57))
            self.assertEqual(quest_reading(object(), read_normal, primary=True, minimum_meters=6,
                                           read_compact_distance=read_compact), (None, None))
            self.assertEqual(quest_reading(object(), read_normal, primary=True,
                                           read_compact_distance=read_compact), (side, 2))

    def test_lit_tower_arrow_requires_its_separate_bar(self):
        frame = Image.new("RGB", (1920, 1080), (145, 94, 37))
        draw = ImageDraw.Draw(frame)
        gold, white = (244, 182, 42), (245, 241, 232)
        draw.polygon(((960, 355), (967, 364), (953, 364)), fill=gold)
        draw.polygon(((953, 376), (967, 376), (960, 385)), fill=gold)
        draw.polygon(((951, 368), (957, 368), (957, 365), (964, 370), (957, 375),
                      (957, 372), (951, 372)), fill=white)
        draw.rectangle((957, 365, 959, 375), fill=white)
        self.assertIsNone(_lit_exit_arrow(frame))
        draw.line((969, 363, 969, 377), fill=white, width=2)
        arrow = _lit_exit_arrow(frame)
        self.assertIsNotNone(arrow)
        self.assertLessEqual(abs(arrow[0] - 960), 3)

    def test_studio_console_uses_device_geometry_when_the_interact_prompt_is_absent(self):
        frame = Image.new("RGB", (1920, 1080), (24, 34, 48))
        draw = ImageDraw.Draw(frame)
        x, y = 550, 246
        for radius, color in ((16, (237, 181, 40)), (8, (31, 26, 16)), (3, (255, 231, 150))):
            draw.polygon(((x, y - radius), (x + radius, y), (x, y + radius), (x - radius, y)), fill=color)
        read_distance = Mock(return_value=2)
        self.assertIsNone(studio_console_marker(frame, read_distance))
        read_distance.assert_not_called()

        # The narrow glow of a lift below the quest marker is not the broad studio device.
        draw.rectangle((537, 320, 563, 520), fill=(255, 176, 45))
        self.assertIsNone(studio_console_marker(frame, read_distance))
        read_distance.assert_not_called()
        draw.rectangle((537, 320, 563, 520), fill=(24, 34, 48))
        draw.arc((432, 304, 668, 476), 180, 357, fill=(255, 205, 72), width=12)
        draw.polygon(((396, 409), (550, 358), (700, 409), (550, 454)), fill=(250, 160, 30))
        self.assertEqual(studio_console_marker(frame, read_distance), ((x, y), 2))
        with patch("tasks.field_route_vision._primary_diamonds", return_value=[]), \
                patch("tasks.field_route_vision._world_markers", return_value=[]):
            self.assertIsNone(studio_console_marker(frame, read_distance))
        read_distance.return_value = 8
        self.assertIsNone(studio_console_marker(frame, read_distance))

        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (frame, (0, 0, 1920, 1080), 1)
        driver.matches[entry.FIELD] = ((0, 30), (100, 95))
        driver._read_marker_distance = Mock(return_value=2)
        driver._nearby_interaction = Mock(return_value=None)
        self.assertEqual(driver._match(STUDIO_CONTROL_SCENE), driver.matches[entry.FIELD])
        driver._nearby_interaction.assert_not_called()

    def test_studio_aim_rechecks_after_turning_and_backs_off_at_the_pedestal(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._move_camera_or_character = Mock(return_value=True)
        self.assertFalse(driver._approach_studio_console((380, 314), None))
        self.assertTrue(driver._approach_studio_console((384, 314), None))
        driver._move_camera_or_character.assert_called_once_with("turn", -375)
        self.assertFalse(driver._approach_studio_console((966, 260), None))
        self.assertFalse(driver._approach_studio_console((967, 260), None))
        self.assertTrue(driver._approach_studio_console((966, 260), 2))
        self.assertFalse(driver._approach_studio_console((801, 250), 1))
        self.assertTrue(driver._approach_studio_console((800, 250), 1))
        self.assertEqual(driver._move_camera_or_character.call_args_list,
                         [call("turn", -375), call("w", .38), call("s", .42)])
        self.assertFalse(driver._approach_studio_console((801, 250), 1))
        self.assertTrue(driver._approach_studio_console((800, 250), 1))
        self.assertEqual(driver._move_camera_or_character.call_args.args[0], "a")
        self.assertFalse(driver._approach_studio_console((802, 250), 1))
        self.assertFalse(driver._approach_studio_console((801, 250), 1))
        self.assertFalse(driver._approach_studio_console((1099, 250), 1))
        self.assertTrue(driver._approach_studio_console((1100, 250), 1))
        self.assertEqual(driver._move_camera_or_character.call_args.args[0], "d")
        self.assertFalse(driver._approach_studio_console((953, 255), 1))
        self.assertTrue(driver._approach_studio_console((954, 254), 1))
        self.assertEqual(driver._move_camera_or_character.call_args, call("w", .24))

    def test_studio_menu_rechecks_selected_row_and_sends_interact_once(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._has_focus = Mock(return_value=True)
        driver.frame = (Image.new("RGB", (1920, 1080)), (0, 0, 1920, 1080), 1)
        driver.matches[entry.STUDIO_KEY] = ((1080, 352), (1114, 386))
        label = Landmark("text", entry.STUDIO_CONTROLS[0], entry.STUDIO_PROMPT_CROP)
        driver.matches[label] = ((1213, 438), (1524, 463))
        entry.cfg.get_game_hotkey.return_value = "f"
        action = Action("approach", "d", stop_after_interact=True, interact_with=entry.STUDIO_CONTROLS)

        self.assertFalse(driver._approach(action))
        self.assertTrue(driver._approach(action))
        self.assertFalse(driver._approach(action))
        entry.auto.mouse_scroll.assert_called_once_with(1, direction=-1)
        entry.auto.press_key.assert_not_called()

        driver.matches[label] = ((1213, 357), (1524, 381))
        self.assertFalse(driver._approach(action))
        entry.auto.press_key.assert_not_called()
        self.assertTrue(driver._approach(action))
        self.assertFalse(driver._approach(action))
        entry.auto.press_key.assert_called_once_with("f", .12)

    def test_studio_switch_receipt_requires_all_three_other_options_and_no_target_option(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        box = ((1080, 352), (1114, 386))
        driver.matches[entry.STUDIO_KEY] = box
        marks = [Landmark("text", name, entry.STUDIO_PROMPT_CROP, include=True)
                 for name in entry.OTHER_STUDIOS + ("走近星穹",)]
        driver.matches.update(dict.fromkeys(marks, box))
        self.assertFalse(driver._studio_ready_at_console())
        driver.matches[marks[-1]] = None
        self.assertTrue(driver._studio_ready_at_console())
        driver.matches[marks[0]] = None
        self.assertFalse(driver._studio_ready_at_console())

    def test_studio_blue_portal_requires_supported_player_and_survives_prompt_occlusion(self):
        for covered, gap, floating in ((False, False, False), (True, False, False),
                                        (False, True, False), (False, False, True)):
            with self.subTest(covered=covered, gap=gap, floating=floating):
                background = (91, 133, 160)
                frame = Image.new("RGB", (960, 540), background)
                draw = ImageDraw.Draw(frame)
                draw.rectangle((452, 336, 907, 351), fill=(62, 71, 250))
                draw.rectangle((643, 270, 692, 320), fill=(250, 75, 240))
                draw.rectangle((650, 278, 686, 324), fill=(23, 122, 194))
                draw.ellipse((641, 211, 693, 263), fill=(20, 136, 74), outline=(187, 249, 23), width=3)
                x = 649 if covered else 477
                y = -15 if floating else 0
                draw.rectangle((x - 11, 282 + y, x + 11, 304 + y), fill=(181, 181, 181))
                draw.rectangle((x - 8, 310 + y, x + 8, 335 + y), fill=(66, 68, 70))
                if covered:
                    draw.rectangle((560, 262, 823, 292), fill=(60, 78, 88))
                if gap:
                    draw.rectangle((548, 335, 579, 352), fill=background)
                result = studio_screen_jump(frame)
                if gap or floating:
                    self.assertIsNone(result)
                else:
                    self.assertTrue(result.blue)
                    self.assertEqual(result.portal_obscured, covered)
                    self.assertEqual(result.floor.player, x)

    def test_studio_blue_portal_accepts_a_mid_route_restart_and_excludes_the_old_door(self):
        entry = load_windows_route_entry(Mock())
        entry.cfg.get_game_hotkey.return_value = "f"
        blue = StudioScreenJump(StudioJumpFloor(650, 452, 906, 337), (), 667, blue=True, portal_obscured=True)
        orange = StudioScreenJump(blue.floor, (), 667)
        for already_running in (False, True):
            with self.subTest(already_running=already_running):
                driver = entry.WindowsRouteDriver(Mock())
                driver._terrace_hold_direction = Mock(return_value=True)
                driver._terrace_input_ready = Mock(return_value=True)
                driver._nearby_interaction = Mock(side_effect=[None, "传送", "传送"])
                driver.studio_screen_portal_sent = driver.studio_music_entered = already_running
                driver.studio_screen_sample = orange if already_running else None
                for _ in range(3):
                    self.assertFalse(driver._studio_cross_screen(blue))
                driver._terrace_hold_direction.assert_not_called()
                self.assertFalse(driver.studio_music_entered)
                self.assertTrue(driver._studio_cross_screen(blue))
                for screen in (orange, orange, blue, blue):
                    self.assertFalse(driver._studio_cross_screen(screen))
                driver._terrace_hold_direction.assert_called_once_with("f", .12)

    def test_studio_blue_corridor_walks_away_from_the_return_portal_and_opens_chest_once(self):
        entry = load_windows_route_entry(Mock())
        entry.cfg.get_game_hotkey.return_value = "f"
        driver = entry.WindowsRouteDriver(Mock())
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._nearby_interaction = Mock(return_value="普通战利品")
        driver._labels = Mock(return_value=[])
        entry_floor = StudioJumpFloor(116, 70, 959, 467)
        entry_frame = StudioExitCorridor(entry_floor, 750)
        self.assertFalse(driver._studio_cross_exit_corridor(entry_frame))
        self.assertTrue(driver._studio_cross_exit_corridor(entry_frame))
        driver._nearby_interaction.assert_not_called()
        chest_floor = StudioJumpFloor(460, 0, 940, 467)
        chest_frame = StudioExitCorridor(chest_floor, 493)
        self.assertFalse(driver._studio_cross_exit_corridor(chest_frame))
        self.assertFalse(driver._studio_cross_exit_corridor(chest_frame))
        self.assertTrue(driver._studio_cross_exit_corridor(chest_frame))
        self.assertFalse(driver._studio_cross_exit_corridor(chest_frame))
        self.assertEqual(driver._terrace_hold_direction.call_args_list, [call("d", .86), call("f", .12)])
        driver._labels.return_value = ["获取奖励", "乐园纪念币 x 15"]
        self.assertTrue(driver._studio_cross_exit_corridor(chest_frame))
        self.assertTrue(driver.studio_corridor_chest_open)
        self.assertEqual(driver._terrace_hold_direction.call_args_list.count(call("f", .12)), 1)

    def test_studio_desk_tracks_off_center_player_on_a_seam_and_ignores_monitor_animation(self):
        def desk_scene(gap, *, airborne=0, pad=False):
            frame = Image.new("RGB", (960, 540), (42, 60, 63))
            draw = ImageDraw.Draw(frame)
            surface = (175, 165, 136)
            draw.polygon([(20, 418), (445, 418), (445, 429), (426, 452), (20, 452)], fill=surface)
            draw.polygon([(445 + gap, 418), (948, 418), (948, 452), (465 + gap, 452), (445 + gap, 429)],
                         fill=surface)
            if pad:
                draw.rectangle((455, 424, 914, 441), fill=(149, 245, 155))
            draw.ellipse((355, 365 - airborne, 384, 413 - airborne), outline=(61, 248, 163), width=3)
            draw.rectangle((390, 354 - airborne, 414, 377 - airborne), fill=(185, 185, 185))
            draw.rectangle((394, 392 - airborne, 410, 419 - airborne), fill=(67, 68, 70))
            return frame

        scene = desk_scene(8)
        joined = studio_desk_lane(scene)
        self.assertIsNotNone(joined)
        self.assertAlmostEqual(joined.floor.player, 402, delta=5)
        self.assertGreater(joined.floor.right, 900)
        ImageDraw.Draw(scene).rectangle((535, 244, 760, 338), fill=(250, 200, 80))
        self.assertTrue(joined.stayed_at(studio_desk_lane(scene)))
        ImageDraw.Draw(scene).rectangle((255, 466, 598, 505), fill=(200, 140, 100))
        self.assertFalse(joined.stayed_at(studio_desk_lane(scene)))
        gap = studio_desk_lane(desk_scene(68))
        self.assertLess(gap.floor.right, 455)
        self.assertGreater(gap.next_left, 485)
        self.assertGreater(studio_desk_lane(desk_scene(8, pad=True)).floor.right, 900)
        self.assertIsNone(studio_desk_lane(desk_scene(8, airborne=25)))

    def test_studio_inverted_desk_recovers_grounded_player_next_to_dark_furniture(self):
        frame = Image.new("RGB", (960, 540), (96, 155, 202))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((0, 403, 959, 539), fill=(42, 60, 63))
        draw.rectangle((20, 378, 513, 402), fill=(175, 165, 136))
        draw.rectangle((539, 378, 940, 402), fill=(175, 165, 136))
        # Paint in normalized coordinates, then rotate to an upside-down capture.
        draw.ellipse((352, 335, 371, 369), outline=(61, 248, 163), width=3)
        draw.rectangle((381, 327, 408, 350), fill=(185, 185, 185))
        draw.rectangle((388, 356, 402, 364), fill=(75, 74, 73))
        draw.rectangle((388, 371, 401, 379), fill=(67, 68, 70))
        draw.rectangle((326, 327, 349, 350), fill=(185, 185, 185))
        draw.rectangle((315, 354, 355, 379), fill=(59, 58, 58))
        desk = studio_desk_lane(frame.transpose(Image.Transpose.ROTATE_180))
        self.assertIsNotNone(desk)
        self.assertTrue(desk.inverted)
        self.assertAlmostEqual(desk.floor.player, 395, delta=9)
        self.assertEqual(desk.next_left, 539)
        self.assertFalse(desk.stayed_at(replace(desk, inverted=False)))

    def test_studio_pipe_distinguishes_the_lower_lip_from_the_chest_landing(self):
        def pipe_scene(*, raised, chest, helmet=True):
            frame = Image.new("RGB", (960, 540), (74, 130, 168))
            draw = ImageDraw.Draw(frame)
            draw.rectangle((375, 72, 418, 167), fill=(41, 35, 166))
            draw.rectangle((410, 161, 459, 202), fill=(41, 35, 166))
            draw.rectangle((460, 130, 497, 212), fill=(37, 47, 222))
            draw.polygon([(480, 182), (488, 190), (480, 198), (472, 190)], fill=(248, 198, 60))
            draw.rectangle((498, 132, 525, 193), fill=(249, 169, 22))
            if chest:
                draw.rectangle((523, 134, 546, 165), fill=(249, 169, 22))
            if helmet:
                feet = 137 if raised else 172
                draw.rectangle((542, feet + 32, 568, feet + 54), fill=(185, 185, 185))
                draw.rectangle((548, feet + 12, 562, feet + 26), fill=(65, 65, 65))
                draw.rectangle((548, feet + 1, 562, feet + 9), fill=(62, 62, 62))
            return frame

        for raised, chest in ((False, True), (True, True), (True, False)):
            with self.subTest(raised=raised, chest=chest):
                reading = studio_inverted_pipe(pipe_scene(raised=raised, chest=chest))
                self.assertIsNotNone(reading)
                self.assertEqual(reading.raised_landing, raised)
                self.assertEqual(reading.chest, chest)
                self.assertAlmostEqual(reading.player, 555, delta=5)
        self.assertIsNone(studio_inverted_pipe(pipe_scene(raised=True, chest=True, helmet=False)))

    def test_studio_pipe_waits_for_chest_and_uses_relative_landing_progress(self):
        entry = load_windows_route_entry(Mock())
        entry.cfg.get_game_hotkey.return_value = "f"
        driver = entry.WindowsRouteDriver(Mock())
        driver._terrace_hold_direction = Mock(return_value=True)
        driver._nearby_interaction = Mock(return_value=None)

        def settle(pipe):
            driver.studio_pipe_settle_until = 0
            self.assertFalse(driver._studio_cross_inverted_pipe(pipe))
            return driver._studio_cross_inverted_pipe(pipe)

        lower = StudioInvertedPipe(554, (485, 184), 159, False, 519, True)
        self.assertTrue(settle(lower))
        camera_only = replace(lower, player=544, mouth=509, marker=(475, 184))
        self.assertFalse(settle(camera_only))
        closer_to_edge = replace(lower, player=554, mouth=510, marker=(476, 184))
        self.assertTrue(settle(closer_to_edge))
        driver._nearby_interaction.assert_not_called()

        raised = StudioInvertedPipe(555, (468, 216), 158, False, 500, True, True)
        self.assertFalse(settle(raised))
        driver._nearby_interaction.return_value = "普通战利品"
        self.assertFalse(driver._studio_cross_inverted_pipe(raised))
        self.assertTrue(driver._studio_cross_inverted_pipe(raised))
        self.assertFalse(settle(raised))

        clear = replace(raised, chest=False)
        self.assertTrue(settle(clear))
        shifted_clear = replace(clear, player=549, mouth=494, marker=(462, 216))
        self.assertFalse(settle(shifted_clear))
        self.assertEqual(driver._terrace_hold_direction.call_args_list,
                         [call("d", .13), call("d", .09), call("f", .12), call("a", .52)])

    def test_studio_wall_launches_twice_at_most_and_recovers_inverted_direction(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._studio_action_input = Mock(side_effect=(False, True))
        driver._terrace_hold_direction = Mock(return_value=True)
        upright = StudioDeskLane(StudioJumpFloor(476, 10, 700, 421), None, b"floor", 689, spirit_x=480)
        inverted = StudioDeskLane(StudioJumpFloor(400, 10, 680, 381), None, b"other", inverted=True)
        self.assertFalse(driver._studio_cross_desk(upright))
        driver._studio_action_input.assert_not_called()
        self.assertFalse(driver._studio_cross_desk(upright))
        self.assertFalse(driver._studio_cross_desk(upright))
        driver.studio_desk_settle_until = 0
        self.assertTrue(driver._studio_cross_desk(upright))
        driver.studio_desk_settle_until = 0
        self.assertFalse(driver._studio_cross_desk(upright))
        self.assertFalse(driver._studio_cross_desk(upright))
        launch = call((), 1.48, count=2, dash_after=.38, dash_aim=(0, -640), dash_hold=.56)
        self.assertEqual(driver._studio_action_input.call_args_list, [launch, launch])
        driver.studio_desk_walks = 22
        self.assertFalse(driver._studio_cross_desk(inverted))
        self.assertTrue(driver._studio_cross_desk(inverted))
        driver._terrace_hold_direction.assert_called_once_with("a", .83)
        self.assertEqual(driver.studio_desk_walks, 1)

    def test_tower_threshold_requires_walkable_tiles_on_both_sides(self):
        frame = Image.new("RGB", (1920, 1080), (140, 77, 43))
        draw = ImageDraw.Draw(frame)
        green = (61, 123, 97)
        draw.rectangle((635, 594, 850, 759), fill=green)
        self.assertFalse(tower_lobby_threshold(frame))
        draw.rectangle((1010, 594, 1215, 759), fill=green)
        self.assertTrue(tower_lobby_threshold(frame))
        draw.rectangle((550, 904, 1260, 979), fill=green)
        self.assertFalse(tower_lobby_threshold(frame))

    def test_tower_office_bypasses_a_stall_on_the_continuous_walkway(self):
        frame = Image.new("RGB", (1920, 1080), (140, 77, 43))
        draw = ImageDraw.Draw(frame)
        green = (61, 123, 97)
        draw.rectangle((1120, 735, 1440, 810), fill=green)
        self.assertIsNone(tower_office_clear_side(frame))
        draw.rectangle((1120, 795, 1440, 950), fill=green)
        side = tower_office_clear_side(frame)
        self.assertEqual(side, "d")
        steering = QuestSteering()
        point = (910, 302)
        for _ in range(2):
            self.assertEqual(steering.choose(point, 4, "a", clear_side=side), ("w", .34))
        self.assertEqual(steering.choose(point, 4, "a", clear_side=side), ("d", .68))
        self.assertFalse(steering.detour_path)
        self.assertEqual(steering.choose((780, 302), 4, "a"), ("turn", -76))

    def test_tower_office_reads_an_open_floor_span_and_requires_the_lobby_side_of_the_sill(self):
        frame = Image.new("RGB", (1920, 1080), (140, 77, 43))
        draw = ImageDraw.Draw(frame)
        self.assertIsNone(tower_office_opening(frame))
        draw.polygon([(520, 551), (1100, 553), (1170, 724), (521, 773)], fill=(27, 35, 48))
        draw.rectangle((845, 630, 1035, 835), fill=(164, 164, 173))
        opening = tower_office_opening(frame)
        self.assertIsNotNone(opening)
        self.assertLess(opening[0], 600)
        self.assertGreater(opening[1], 1100)
        draw.rectangle((510, 774, 1180, 950), fill=(27, 35, 48))
        self.assertIsNone(tower_office_opening(frame))

    def test_tower_office_crosses_the_confirmed_opening_even_with_an_offset_marker(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (object(), None, 1)
        driver.steering = QuestSteering()
        driver._nearby_interaction = Mock(return_value=None)
        driver._adjacent_interaction = Mock(return_value=None)
        driver._move_camera_or_character = Mock(return_value=True)
        entry.tower_office_cabin = Mock(return_value=False)
        entry.tower_office_landing = Mock(return_value=None)
        entry.tower_office_opening = Mock(side_effect=[(520, 1180, 738), (522, 1178, 740), None])
        entry.quest_reading = Mock(return_value=((615, 290), 2))
        action = Action("approach", "a", primary=True, exit_marker=True, interact_with=("B7-03办公室",))
        self.assertFalse(driver._approach(action))
        driver._move_camera_or_character.assert_not_called()
        self.assertTrue(driver._approach(action))
        self.assertFalse(driver._approach(action))
        driver._move_camera_or_character.assert_called_once_with("w", .96)

    def test_tower_elevator_confirms_the_prompt_and_leaves_the_upper_floor_without_pressing_down(self):
        entry = load_windows_route_entry(Mock())
        clock = Mock(return_value=100.0)
        entry.time = SimpleNamespace(monotonic=clock)
        entry.tower_office_cabin = Mock(side_effect=[True] * 8 + [False, False])
        entry.tower_office_cabin_panel = Mock(return_value=True)
        entry.cfg.get_game_hotkey.return_value = "f"
        driver = entry.WindowsRouteDriver(Mock())
        driver._has_focus = Mock(return_value=True)
        driver._nearby_interaction = Mock(side_effect=["上升", None, "上升", "上升", "上升", None,
                                                      "下降", "下降", None, None])
        driver._move_camera_or_character = Mock(return_value=True)
        for started, expected in ((100, False), (101, False), (102, False), (103, True), (104, False),
                                  (105, False), (106, False), (107, True), (109, False), (110, None)):
            clock.return_value = started
            self.assertIs(driver._wait_for_tower_office_elevator(object(), started), expected)
        self.assertTrue(driver.tower_office.exited)
        entry.auto.press_key.assert_called_once_with("f", .12)
        driver._move_camera_or_character.assert_called_once_with("s", 1.20)

    def test_tower_landing_recognizes_the_alcove_without_the_camera_cone(self):
        frame = Image.new("RGB", (1920, 1080), (146, 82, 63))
        draw = ImageDraw.Draw(frame)
        for x, y in ((154, 192), (183, 184)):
            draw.rectangle((72, 152, 216, y), fill=(57, 57, 57))
            draw.rectangle((x - 7, y, x + 7, y + 17), fill=(57, 57, 57))
            self.assertIsNone(tower_office_landing(frame, (865, 360), 56))
            draw.line([(72, y), (x - 7, y), (x - 7, y + 17), (x + 7, y + 17), (x + 7, y), (216, y)],
                      fill=(210, 210, 210), width=2)
            with patch("tasks.field_route_vision._minimap_camera_angle", return_value=None), \
                 patch("tasks.field_route_vision._minimap_fading_camera_angle", return_value=None), \
                 patch("tasks.field_route_vision._minimap_quest_target", return_value=(-16, -79, 81)):
                anchor, camera = tower_office_landing(frame, (865, 360), 56)
            self.assertLessEqual(abs(anchor[0] - (x - 140)), 2)
            self.assertLessEqual(abs(anchor[1] - (y - 152)), 2)
            self.assertTrue(-105 <= camera <= -90)
            draw.rectangle((70, 150, 220, 218), fill=(146, 82, 63))

    def test_tower_landing_moves_sideways_before_chasing_the_quest_pin(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._move_camera_or_character = Mock(return_value=True)
        entry.tower_office_landing = Mock(side_effect=[((16, 44), -94)] * 2 + [((15, 35), -94)] * 2)
        for expected in (False, True, False, True):
            self.assertIs(driver._follow_tower_office_landing(object(), (865, 360), 56), expected)
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("s", .55), call("d", 1.06)])
        self.assertTrue(driver.tower_office.exited)
        self.assertEqual(driver.tower_office.landing_stalls, 0)

    def test_open_tower_threshold_rechecks_a_centered_marker_before_crossing(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (object(), None, 1)
        driver.steering = QuestSteering()
        driver._nearby_interaction = Mock(return_value=None)
        driver._adjacent_interaction = Mock(return_value=None)
        driver._move_camera_or_character = Mock(return_value=True)
        entry.tower_lobby_threshold = Mock(return_value=True)
        entry.quest_reading = Mock(side_effect=[((1011, 422), 1), ((1018, 428), 0)])
        action = Action("approach", "d", primary=True, exit_marker=True, interact_with=("前台",))
        self.assertFalse(driver._approach(action))
        driver._move_camera_or_character.assert_not_called()
        self.assertTrue(driver._approach(action))
        driver._move_camera_or_character.assert_called_once_with("w", .66)

    def test_only_exit_route_can_follow_an_unambiguous_centered_marker_without_distance(self):
        candidate = (0, (930, 522), False)
        with patch("tasks.field_route_vision._world_markers", return_value=[candidate]):
            self.assertEqual(quest_reading(None, lambda _: None, primary=True), (None, None))
            self.assertEqual(
                quest_reading(None, lambda _: None, primary=True, exit_marker=True), (candidate[1], None)
            )
        with patch("tasks.field_route_vision._world_markers", return_value=[candidate, (1, (1040, 650), False)]):
            self.assertEqual(quest_reading(None, lambda _: None, primary=True, exit_marker=True), (None, None))

    def test_passage_arrow_with_a_gold_background_join_is_not_confused_with_diamond_or_lamp(self):
        frame = Image.new("RGB", (1920, 1080), (61, 57, 46))
        draw = ImageDraw.Draw(frame)
        gold, white = (243, 181, 64), (245, 241, 232)
        for x, y in ((1126, 397), (840, 509), (1551, 426)):
            draw.line(((x, y - 16), (x + 16, y), (x, y + 16), (x - 16, y), (x, y - 16)), fill=gold, width=4)
        draw.rectangle((1130, 402, 1220, 410), fill=gold)
        draw.polygon(((1117, 396), (1124, 396), (1124, 393), (1130, 397), (1124, 401),
                      (1124, 399), (1117, 399)), fill=white)
        draw.line((1135, 389, 1135, 405), fill=white, width=2)
        draw.ellipse((1542, 408, 1560, 445), fill=white)
        point, meters = quest_passage_reading(frame, Mock(return_value=11))
        self.assertIsNotNone(point)
        self.assertLessEqual(abs(point[0] - 1126), 3)
        self.assertLessEqual(abs(point[1] - 397), 3)
        self.assertEqual(meters, 11)

    def test_passage_reads_compact_arrow_when_white_line_combines_with_the_shaft(self):
        frame = Image.new("RGB", (1920, 1080), (61, 57, 46))
        draw = ImageDraw.Draw(frame)
        gold, white = (243, 181, 64), (245, 241, 232)
        draw.polygon(((1067, 791), (1071, 797), (1061, 797)), fill=gold)
        draw.polygon(((1061, 807), (1071, 807), (1067, 813)), fill=gold)
        draw.polygon(((1060, 800), (1063, 800), (1063, 797), (1070, 802), (1063, 807),
                      (1063, 804), (1060, 804)), fill=white)
        draw.line((1072, 796, 1072, 808), fill=white, width=2)
        draw.polygon(((890, 990), (900, 980), (910, 990), (900, 1000)), outline=gold)

        point, meters = quest_passage_reading(frame, Mock(return_value=2), downstairs=True)
        self.assertIsNotNone(point)
        self.assertLessEqual(abs(point[0] - 1067), 2)
        self.assertLessEqual(abs(point[1] - 802), 2)
        self.assertEqual(meters, 2)
        # 转镜头后小图标升到画面中部，仍然是同一个路标。
        shifted = Image.new("RGB", frame.size, (61, 57, 46))
        shifted.paste(frame.crop((1048, 783, 1086, 820)), (1348, 618))
        changed, meters = quest_passage_reading(shifted, Mock(return_value=2))
        self.assertAlmostEqual(changed[1], point[1] - 165)
        self.assertEqual(meters, 2)
        draw.line((1071, 796, 1071, 808), fill=white, width=2)
        self.assertEqual(quest_passage_reading(frame, Mock(return_value=2)), (None, None))

    def test_passage_ignores_an_optional_diamond_even_with_an_outward_triangle(self):
        for x, y, tip in ((293, 647, (-24, 9)), (960, 950, (0, 23))):
            with self.subTest(x=x, y=y):
                frame = Image.new("RGB", (1920, 1080), (61, 57, 46))
                draw = ImageDraw.Draw(frame)
                gold, pale = (243, 181, 64), (243, 218, 154)
                outline = ((x - 11, y), (x, y - 11), (x + 11, y), (x, y + 11), (x - 11, y))
                draw.line(outline, fill=gold, width=4)
                reader = Mock(return_value=None)
                self.assertEqual(quest_passage_reading(frame, reader), (None, None))
                dx, dy = tip
                px, py = x + dx, y + dy
                draw.polygon(((px, py - 5), (px - 5, py + 5), (px + 5, py + 5)), fill=pale)
                self.assertEqual(quest_passage_reading(frame, reader), (None, None))
                reader.assert_not_called()

    def test_passage_only_uses_a_unique_bounded_distance_when_multiple_shapes_are_visible(self):
        near, other = (1048, 419), (1510, 460)
        with patch("tasks.field_route_vision._passage_points", return_value=[near, other]):
            for distances, expected in (((6, None), (near, 6)), ((6, 122), (near, 6)),
                                        ((None, None), (None, None)), ((6, 17), (None, None))):
                self.assertEqual(quest_passage_reading(None, Mock(side_effect=distances)), expected)

    def test_passage_hands_off_from_foot_level_waypoint_to_ahead(self):
        near, ahead = (708, 698), (780, 419)
        with patch("tasks.field_route_vision._passage_points", return_value=[near, ahead]):
            self.assertEqual(quest_passage_reading(None, Mock(side_effect=[1, 10])), (ahead, 10))
            self.assertEqual(quest_passage_reading(None, Mock(side_effect=[4, 10])), (None, None))
        with patch("tasks.field_route_vision._passage_points", return_value=[(708, 469), ahead]):
            self.assertEqual(quest_passage_reading(None, Mock(side_effect=[1, 10])), (None, None))

    def test_passage_ignores_the_lower_arrow_until_the_floor_changes(self):
        upstairs, landing = (882, 422), (952, 951)
        distance = Mock(return_value=9)
        with patch("tasks.field_route_vision._passage_points", return_value=[upstairs, landing]):
            self.assertEqual(quest_passage_reading(None, distance), (upstairs, 9))
            distance.assert_called_once_with(upstairs)
            self.assertEqual(quest_passage_reading(None, distance, downstairs=True), (landing, None))
        with patch("tasks.field_route_vision._passage_points", return_value=[upstairs]):
            self.assertEqual(quest_passage_reading(None, distance, downstairs=True), (None, None))
        with patch("tasks.field_route_vision._passage_points", return_value=[landing]):
            self.assertEqual(quest_passage_reading(None, distance), (None, None))

    def test_passage_prefers_the_reachable_door_frame_over_the_distant_arrow(self):
        door, far = (750, 506), (1020, 398)
        with patch("tasks.field_route_vision._passage_points", return_value=[far, door]):
            self.assertEqual(quest_passage_reading(None, Mock(side_effect=[12, 3])), (door, 3))
        frame = Image.new("RGB", (480, 270), (78, 52, 41))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((127, 48, 134, 110), fill=(104, 91, 83))
        draw.rectangle((204, 48, 379, 110), fill=(101, 201, 204))
        self.assertAlmostEqual(restaurant_doorway(frame, door), 650, delta=20)
        draw.rectangle((127, 48, 134, 110), fill=(78, 52, 41))
        self.assertIsNone(restaurant_doorway(frame, door))

    def test_passage_keeps_the_door_center_when_the_waypoint_moves_between_the_jambs(self):
        frame = Image.new("RGB", (480, 270), (71, 47, 32))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((153, 48, 166, 110), fill=(104, 91, 83))
        draw.rectangle((293, 48, 307, 110), fill=(104, 91, 83))
        draw.rectangle((309, 48, 410, 110), fill=(101, 201, 204))
        self.assertAlmostEqual(restaurant_doorway(frame, (1020, 572), nearby_arch=True), 920, delta=12)
        self.assertAlmostEqual(restaurant_doorway(frame, around=920, nearby_arch=True), 920, delta=12)
        draw.rectangle((293, 48, 307, 110), fill=(71, 47, 32))
        self.assertIsNone(restaurant_doorway(frame, (1020, 572), nearby_arch=True))

    def test_restaurant_low_beacon_turns_only_after_two_frames_and_clears_on_loss(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver.steering = QuestSteering()
        driver._move_camera_or_character = Mock(return_value=True)
        entry.restaurant_planter = Mock(return_value=None)
        entry.restaurant_window_ahead = Mock(return_value=False)
        entry.restaurant_stair_beacon = Mock(side_effect=[(1380, 866), None, (1380, 866), (1360, 880)])
        entry.quest_passage_reading = Mock(return_value=(None, None))
        entry.quest_reading = Mock(return_value=(None, None))
        action = Action("approach", "d", primary=True, passage=True, waypoint_arrows=True)
        for _ in range(3):
            self.assertFalse(driver._approach(action))
        self.assertTrue(driver._approach(action))
        driver._move_camera_or_character.assert_called_once_with("turn", 235)
        self.assertEqual(driver.passage_downstairs_until, 0)

    def test_waypoint_edge_reversal_requires_two_frames_and_only_turns(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver.steering = QuestSteering()
        driver._move_camera_or_character = Mock(return_value=True)
        entry.quest_passage_reading = Mock(side_effect=[((1642, 560), None), ((1647, 560), None),
                                                       ((280, 560), None), ((275, 560), None)])
        action = Action("approach", "d", primary=True, waypoint_arrows=True)
        for _ in range(2):
            self.assertFalse(driver._approach(action))
            self.assertTrue(driver._approach(action))
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("turn", 235), call("turn", -235)])

    def test_passage_enters_the_lower_floor_after_two_stable_views_of_the_planter(self):
        entry = load_windows_route_entry(Mock())
        entry.restaurant_planter = Mock(side_effect=[None, (500, 700), (500, 700), None])
        entry.restaurant_window_ahead = Mock(return_value=False)
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._move_camera_or_character = Mock(return_value=True)
        driver.steering = QuestSteering()
        entry.quest_passage_reading = Mock(side_effect=[((950, 422), 9), ((954, 951), None), ((972, 899), None)])
        action = Action("approach", "d", primary=True, passage=True)
        self.assertTrue(driver._approach(action))
        self.assertFalse(entry.quest_passage_reading.call_args.kwargs["downstairs"])
        self.assertFalse(driver._approach(action))
        self.assertEqual(driver.passage_downstairs_until, 0)
        self.assertTrue(driver._approach(action))
        self.assertTrue(driver._approach(action))
        self.assertTrue(entry.quest_passage_reading.call_args.kwargs["downstairs"])
        self.assertEqual(driver._move_camera_or_character.call_args_list[1:], [call("w", .58), call("w", .46)])

    def test_passage_clears_lower_floor_tracking_after_a_bounded_scan(self):
        entry = load_windows_route_entry(Mock())
        entry.restaurant_planter = Mock(return_value=None)
        entry.restaurant_bar_exit = Mock(return_value=None)
        entry.restaurant_window_ahead = Mock(return_value=True)
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._move_camera_or_character = Mock(return_value=True)
        driver.steering = QuestSteering()
        driver.passage_downstairs_until = float("inf")
        driver.passage_downstairs_direction = 1
        entry.quest_passage_reading = Mock(return_value=(None, None))
        action = Action("approach", "d", primary=True, passage=True)
        for _ in range(6):
            self.assertTrue(driver._approach(action))
        self.assertFalse(driver._approach(action))
        self.assertEqual(driver.passage_downstairs_until, 0)
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("turn", 210)] * 6)

    def test_restaurant_bar_chooses_the_walkway_only_when_a_wall_blocks_the_middle(self):
        frame = Image.new("RGB", (480, 270), (52, 41, 33))
        draw = ImageDraw.Draw(frame)
        draw.rectangle((63, 45, 147, 102), fill=(72, 181, 185))
        draw.rectangle((170, 45, 280, 102), fill=(91, 43, 35))
        self.assertIsNone(restaurant_bar_exit(frame))
        draw.rectangle((332, 65, 416, 127), fill=(207, 131, 52))
        self.assertEqual(restaurant_bar_exit(frame), "a")
        draw.rectangle((170, 45, 280, 102), fill=(61, 60, 59))
        self.assertIsNone(restaurant_bar_exit(frame))

    def test_passage_rechecks_an_unreadable_arrow_before_moving_and_aligns_to_the_turn(self):
        entry = load_windows_route_entry(Mock())
        entry.restaurant_planter = Mock(return_value=None)
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._move_camera_or_character = Mock(return_value=True)
        driver.steering = QuestSteering()
        entry.quest_passage_reading = Mock(side_effect=[((962, 410), None), (None, None),
                                                       ((965, 410), None), ((972, 417), None),
                                                       ((1130, 420), 6)])
        action = Action("approach", "a", primary=True, passage=True)
        for _ in range(3):
            self.assertFalse(driver._approach(action))
        self.assertTrue(driver._approach(action))
        self.assertTrue(driver._approach(action))
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("w", .55), call("turn", 71)])

    def test_stable_centered_exit_skips_wide_ocr_until_the_current_view_is_ambiguous(self):
        candidate = (0, (930, 522), False)
        alternate = (1, (1040, 650), False)
        read_local = Mock(return_value=None)
        read_wide = Mock(return_value=[((1040, 685), 12)])

        def read(previous):
            return quest_reading(None, read_local, primary=True, exit_marker=True, ordinary_exit=True,
                                 distance_labels=read_wide, previous_exit=previous)

        with (patch("tasks.field_route_vision._exit_beacon", return_value=None),
              patch("tasks.field_route_vision.quest_marker_above_distance", return_value=alternate[1]),
              patch("tasks.field_route_vision._world_markers", return_value=[candidate]) as markers):
            self.assertEqual(read((935, 524)), (candidate[1], None))
            read_local.assert_called_once_with(candidate[1])
            read_wide.assert_not_called()

            self.assertEqual(read(None), (alternate[1], 12))
            read_wide.assert_called_once()
            read_wide.reset_mock()

            markers.side_effect = [[candidate], [candidate, alternate]]
            self.assertEqual(read((935, 524)), (alternate[1], 12))
            read_wide.assert_called_once()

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

    def test_gravity_ramp_recognizes_a_dim_continuous_floor_with_a_nearby_guide(self):
        frame = Image.new("RGB", (1920, 1080), (35, 55, 93))
        draw = ImageDraw.Draw(frame)
        draw.polygon([(1040, 100), (1300, 100), (1500, 1000), (720, 1000)], fill=(30, 65, 51))
        draw.polygon([(963, 810), (958, 819), (968, 819)], fill=(246, 194, 68))

        ramp = gravity_ramp_path(frame)
        self.assertIsNotNone(ramp)
        self.assertFalse(ramp.glowing)
        self.assertTrue(ramp.guided)
        steering = GravityRampSteering()
        self.assertEqual(steering.choose(ramp, "d"), (True, None))
        tracking, command = steering.choose(ramp, "d")
        self.assertTrue(tracking)
        self.assertEqual(command[0], "turn")
        self.assertGreater(command[1], 0)

        draw.rectangle((0, 445, 1919, 580), fill=(35, 55, 93))
        self.assertIsNone(gravity_ramp_path(frame))

    def test_office_exit_orb_requires_both_colors_and_a_gold_marker(self):
        frame = Image.new("RGB", (1920, 1080), (33, 60, 64))
        draw = ImageDraw.Draw(frame)
        box = (731, 379, 901, 545)
        draw.pieslice(box, 180, 360, fill=(168, 247, 255))
        draw.pieslice(box, 0, 180, fill=(254, 181, 255))
        self.assertIsNone(office_exit_orb(frame))
        draw.ellipse((800, 326, 829, 354), fill=(238, 203, 128))
        x, y, diameter = office_exit_orb(frame.resize((1280, 720)))
        self.assertLess(abs(x - 816), 5)
        self.assertLess(abs(y - 462), 5)
        self.assertGreater(diameter, 160)
        draw.pieslice(box, 180, 360, fill=(254, 181, 255))
        self.assertIsNone(office_exit_orb(frame))

    def test_office_escape_hands_off_from_orb_to_nearby_passage(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._move_camera_or_character = Mock(return_value=True)
        entry.office_exit_orb = Mock(side_effect=[(815, 464, 182)] * 2 + [None] * 6)
        entry.quest_passage_reading = Mock(side_effect=[(None, None)] + [((881, 339), 6)] * 2
                                          + [(None, None)] * 3)
        for expected in (False, True, False, False, True, False, False, None):
            self.assertIs(driver._follow_office_exit(driver.frame[0]), expected)
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("w", .72), call("w", .88)])

    def test_office_exit_continues_only_after_an_uninterrupted_forward_step(self):
        for interruption in (None, "lost-frame", "lost-focus"):
            with self.subTest(interruption=interruption):
                entry = load_windows_route_entry(Mock())
                driver = entry.WindowsRouteDriver(Mock())
                driver._move_camera_or_character = Mock(return_value=True)
                readings = [(948, 420, 88), (949, 420, 89)]
                if interruption == "lost-frame":
                    readings.append(None)
                readings.extend([(951, 426, 113), (952, 427, 113)])
                entry.office_exit_orb = Mock(side_effect=readings)
                entry.quest_passage_reading = Mock(return_value=(None, None))
                self.assertFalse(driver._follow_office_exit(object()))
                self.assertTrue(driver._follow_office_exit(object()))
                if interruption == "lost-frame":
                    self.assertFalse(driver._follow_office_exit(object()))
                elif interruption == "lost-focus":
                    driver._forget_approach_frame()
                self.assertEqual(driver._follow_office_exit(object()), interruption is None)
                if interruption:
                    self.assertTrue(driver._follow_office_exit(object()))
                self.assertEqual(driver._move_camera_or_character.call_args_list,
                                 [call("w", .72), call("w", .72 if interruption else 1.10)])

    def test_return_to_panorama_stops_waiting_after_the_reverse_prompt_is_confirmed(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        action = Action("approach", "d", primary=True, map_guide=True, exit_marker=True, summit_platform=True,
                        interact_with=("前往全景大厅",), transfer_prompt="前往环形办公室")
        driver.spoken_to.add("前往全景大厅")
        driver._nearby_interaction = Mock(side_effect=[None, "前往环形办公室", "前往环形办公室"])
        driver._match = Mock(return_value=None)
        self.assertIs(driver._transfer_approach(action), action)
        self.assertEqual(driver.spoken_to, {"前往全景大厅"})
        self.assertIsNone(driver._transfer_approach(action))
        walk = driver._transfer_approach(action)
        self.assertTrue(walk.map_guide)
        self.assertFalse(walk.summit_platform)
        self.assertFalse(walk.interact_with)
        self.assertFalse(driver.spoken_to)
        self.assertEqual(driver.transfer_stage, "landed")

    def test_close_exit_requires_two_wings_and_the_lit_crest(self):
        frame = Image.new("RGB", (1920, 1080), (44, 65, 54))
        draw = ImageDraw.Draw(frame)
        orange = (247, 151, 24)
        draw.polygon([(858, 410), (939, 384), (939, 440)], fill=orange)
        draw.polygon([(1053, 410), (977, 385), (977, 439)], fill=orange)
        self.assertIsNone(close_exit_beacon(frame))
        draw.polygon([(960, 346), (943, 379), (960, 404), (974, 381)], fill=(255, 227, 109))
        draw.rectangle((949, 381, 970, 400), fill=(255, 232, 190))
        x, y = close_exit_beacon(frame)
        self.assertLess(abs(x - 956), 5)
        self.assertLess(abs(y - 365), 10)

    def test_close_exit_overrides_ramp_and_does_not_turn_on_first_lost_frame(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver.steering = QuestSteering()
        driver.gravity_steering.active = True
        driver._nearby_interaction = Mock(return_value=None)
        driver._adjacent_interaction = Mock(return_value=None)
        driver._read_marker_distance = Mock(side_effect=[6, 5, 4])
        driver._move_camera_or_character = Mock(return_value=True)
        entry.close_exit_beacon = Mock(side_effect=[(945, 366), (945, 367), (941, 374), None])
        entry.quest_reading = Mock(return_value=(None, None))
        entry.minimap_quest_reading = Mock(return_value=None)
        entry.gravity_ramp_path = Mock()
        action = Action("approach", "d", primary=True, search=True, map_guide=True, exit_marker=True,
                        gravity_ramp=True)

        self.assertFalse(driver._approach(action))
        self.assertTrue(driver._approach(action))
        self.assertTrue(driver._approach(action))
        self.assertFalse(driver._approach(action))
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("w", .34)] * 2)
        self.assertFalse(driver.gravity_steering.active)
        entry.gravity_ramp_path.assert_not_called()

    def test_ordinary_exit_rechecks_close_beacon_and_ignores_the_minimap_reversal(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver.steering = QuestSteering()
        driver._labels = Mock(return_value=["6米", "16米"])
        driver._move_camera_or_character = Mock(return_value=True)
        entry.close_exit_beacon.side_effect = [(985, 345), (986, 345), None, (985, 345), (986, 345)]
        entry.quest_reading = Mock(return_value=(None, None))
        entry.minimap_quest_reading = Mock(side_effect=[(-64, 16), (52, 15), None, None, (-62, 15)])
        action = Action("approach", "d", primary=True, search=True, map_guide=True, exit_marker=True)

        self.assertFalse(driver._approach(action))
        self.assertTrue(driver._approach(action))
        self.assertFalse(driver._approach(action))
        self.assertFalse(driver._approach(action))
        self.assertTrue(driver._approach(action))
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("w", .50)] * 2)
        driver._labels.assert_called_with((966 / 1920, 355 / 1080, 41 / 1920, 22 / 1080),
                                          minimum=.83, recognition_only=True)

    def test_ramp_takes_precedence_over_quest_marker_and_survives_a_lost_frame(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._has_focus = Mock(return_value=True)
        driver._match = Mock(side_effect=lambda landmark: landmark == entry.TRACKED)
        driver._move_camera_or_character = Mock(return_value=True)
        entry.quest_reading = Mock(return_value=((1660, 450), None))
        entry.minimap_quest_reading = Mock(return_value=(80, 30))
        entry.close_exit_beacon = Mock(return_value=None)
        guided = GravityRamp((650, 1270), (720, 1200), False, bytes([65] * 140), guided=True)
        faded = replace(guided, guided=False, texture=bytes([58] * 140))
        entry.gravity_ramp_path = Mock(side_effect=[guided, faded, None, faded, faded, faded, faded])
        action = Action("approach", "d", primary=True, map_guide=True, exit_marker=True, gravity_ramp=True)

        self.assertFalse(driver.act(action))
        self.assertTrue(driver.act(action))
        self.assertFalse(driver.act(action))
        self.assertFalse(driver.act(action))
        self.assertTrue(driver.act(action))
        driver.gravity_steering.forget_frame()
        self.assertFalse(driver.act(action))
        self.assertTrue(driver.act(action))
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("w", .92)] * 3)
        entry.quest_reading.assert_not_called()
        entry.minimap_quest_reading.assert_not_called()

    def test_ramp_continues_as_long_as_texture_changes_and_limits_wall_recovery(self):
        ramp = GravityRamp((650, 1270), (720, 1200), False, bytes([65] * 140), guided=True)
        steering = GravityRampSteering()
        self.assertEqual(steering.choose(ramp, "d"), (True, None))
        for index in range(20):
            ramp = replace(ramp, guided=False, texture=bytes([55 + 10 * (index % 2)] * 140))
            self.assertEqual(steering.choose(ramp, "d"), (True, ("w", .92)))
            steering.moved("w", ramp)

        for operation in ("w", "d", "w", "w", "a", "w", "w"):
            self.assertEqual(steering.choose(ramp, "d"), (True, (operation, .92 if operation == "w" else .32)))
            steering.moved(operation, ramp)
        self.assertEqual(steering.choose(ramp, "d"), (True, None))
        for _ in range(steering.MAX_MISSED_FRAMES):
            self.assertEqual(steering.choose(None, "d"), (True, None))
        self.assertEqual(steering.choose(None, "d"), (False, None))

    def test_ramp_turns_continue_with_measured_progress_but_stop_without_it(self):
        ramp = GravityRamp((525, 1615), (1350, 1615), True, bytes([65] * 140))
        steering = GravityRampSteering()
        self.assertEqual(steering.choose(ramp, "d"), (True, None))
        for left in (1350, 1260, 1175, 1100, 1055, 1015, 990, 970, 950, 935):
            ramp = replace(ramp, ahead=(left, 1615))
            tracking, command = steering.choose(ramp, "d")
            self.assertTrue(tracking)
            self.assertEqual(command[0], "turn")
            steering.moved("turn", ramp)
        self.assertEqual(steering.choose(replace(ramp, ahead=(920, 1615)), "d"), (True, ("w", .92)))

        steering = GravityRampSteering()
        self.assertEqual(steering.choose(ramp, "d"), (True, None))
        for _ in range(steering.MAX_UNPRODUCTIVE_TURNS):
            self.assertEqual(steering.choose(ramp, "d")[1][0], "turn")
            steering.moved("turn", ramp)
        self.assertEqual(steering.choose(ramp, "d"), (True, None))

    def test_ferry_resumes_dim_ramp_only_with_an_on_ramp_nearby_marker(self):
        entry = load_windows_route_entry(Mock())
        ramp = GravityRamp((525, 1615), (950, 1615), False, bytes([65] * 140))
        action = Action("approach", "d", primary=True, exit_marker=True, gravity_ramp=True, ferry_hall=True)
        for marker, meters, expected in (((1285, 412), 4, True), ((905, 412), 4, False),
                                          ((1285, 412), 19, False), ((1285, 412), None, False)):
            with self.subTest(marker=marker, meters=meters):
                driver = entry.WindowsRouteDriver(Mock())
                driver.frame = (Image.new("RGB", (1920, 1080)), (0, 0, 1920, 1080), 1)
                entry.gravity_ramp_path = Mock(return_value=ramp)
                entry.quest_reading = Mock(return_value=(marker, meters))
                driver.gravity_steering.choose = Mock(return_value=(True, None))
                driver._approach(action)
                self.assertEqual(driver.gravity_steering.choose.call_args.args[0].guided, expected)

    def test_ferry_closed_door_allows_one_bounded_probe_after_losing_an_aligned_marker(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._move_camera_or_character = Mock(return_value=True)
        entry.ferry_corridor_floor = Mock(return_value=True)
        image = object()

        self.assertIsNone(driver._probe_ferry_door(image, (970, 646), 3))
        self.assertTrue(driver._probe_ferry_door(image, None, None))
        self.assertFalse(driver._probe_ferry_door(image, None, None))
        driver._move_camera_or_character.assert_called_once_with("w", .60)

    def test_ferry_door_requires_consecutive_open_and_hall_frames(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._move_camera_or_character = Mock(return_value=True)
        entry.ferry_hall_floor = Mock(return_value=False)
        image = object()

        self.assertFalse(driver._cross_ferry_threshold(image, True))
        self.assertIsNone(driver._cross_ferry_threshold(image, False))
        self.assertFalse(driver._cross_ferry_threshold(image, True))
        driver._move_camera_or_character.assert_not_called()
        self.assertTrue(driver._cross_ferry_threshold(image, True))
        driver._move_camera_or_character.assert_called_once_with("w", .75)
        entry.ferry_hall_floor.return_value = True
        self.assertFalse(driver._cross_ferry_threshold(image, False))
        self.assertFalse(driver.ferry_door.passed)
        entry.ferry_hall_floor.return_value = False
        self.assertIsNone(driver._cross_ferry_threshold(image, False))
        entry.ferry_hall_floor.return_value = True
        self.assertFalse(driver._cross_ferry_threshold(image, False))
        self.assertFalse(driver.ferry_door.passed)
        self.assertFalse(driver._cross_ferry_threshold(image, False))
        self.assertTrue(driver.ferry_door.passed)

    def test_ferry_hall_anchor_requires_a_door_or_the_matching_stair_divider(self):
        image = Image.new("RGB", (1920, 1080))
        draw = ImageDraw.Draw(image)
        draw.ellipse((146, 159, 178, 193), fill=(25, 159, 248))
        matching = StreetBridgeReading(24, -1, 175)
        unrelated = replace(matching, x=48)
        with (patch("tasks.field_route_vision._street_bridge_reading", return_value=None) as bridge,
              patch("tasks.field_route_vision._minimap_camera_angle", return_value=np.pi)):
            self.assertIsNone(ferry_hall_reading(image, past_door=False))
            self.assertEqual(ferry_hall_reading(image, past_door=True), StreetBridgeReading(24, -1, 180))
            bridge.return_value = unrelated
            self.assertIsNone(ferry_hall_reading(image, past_door=False))
            self.assertIsNone(ferry_hall_reading(image, past_door=True))
            bridge.return_value = matching
            self.assertEqual(ferry_hall_reading(image, past_door=False), matching)
            draw.ellipse((79, 159, 112, 192), fill=(25, 159, 248))
            self.assertIsNone(ferry_hall_reading(image, past_door=True))

    def test_ferry_hall_walks_west_after_the_door_then_reconfirms_after_occlusion(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver.ferry_door.passed = True
        driver._move_camera_or_character = Mock(return_value=True)
        entry.quest_reading = Mock(return_value=((1620, 320), 58))
        first = StreetBridgeReading(88, 2, 178)
        second = StreetBridgeReading(68, 1, 179)
        entry.ferry_hall_reading = Mock(side_effect=(first, first, second, None, second, second))
        entry.ferry_promenade_reading = Mock(return_value=None)
        action = Action("approach", "d", map_guide=True, exit_marker=True, gravity_ramp=True, ferry_hall=True)

        actual = [driver._approach(action) for _ in range(6)]

        self.assertEqual(actual, [False, True, True, False, False, True])
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("w", 1.25)] * 3)
        entry.quest_reading.assert_not_called()

    def test_ferry_hall_resumes_at_the_connector_and_limits_stationary_moves(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._move_camera_or_character = Mock(return_value=True)
        entry.ferry_hall_reading = Mock(return_value=StreetBridgeReading(62, -1, 179))
        action = Action("approach", "d", map_guide=True, exit_marker=True, gravity_ramp=True, ferry_hall=True)

        self.assertFalse(driver._approach(action))
        self.assertFalse(driver.ferry_door.passed)
        self.assertEqual([driver._approach(action) for _ in range(6)], [True, True, True, False, False, False])
        self.assertTrue(driver.ferry_door.passed)
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("w", 1.25)] * 3)
        self.assertIn("达到恢复上限", driver.action_status)

    def test_ferry_hall_moves_off_the_west_edge_of_the_divider_before_turning_south(self):
        tracker = StreetBridgeSteering()
        blocked = StreetBridgeReading(-8, -20, 2.5)
        self.assertEqual(tracker.choose(blocked, ferry_hall=True), (True, None))
        self.assertEqual(tracker.choose(blocked, ferry_hall=True), (True, ("s", .56)))
        tracker.moved(blocked, "s")
        clear = StreetBridgeReading(-17, -20, 2.5)
        self.assertEqual(tracker.choose(clear, ferry_hall=True), (True, ("d", .75)))

    def test_ferry_stair_exit_clears_the_jamb_before_turning_onto_the_outdoor_path(self):
        tracker = StreetBridgeSteering()
        at_jamb = StreetBridgeReading(76, -651, -22.5, western_corridor=True, ferry_north=True)
        self.assertEqual(tracker.choose(at_jamb, ferry_hall=True), (True, None))
        self.assertEqual(tracker.choose(at_jamb, ferry_hall=True), (True, ("a", .65)))
        tracker.moved(at_jamb, "a")

        inside_threshold = StreetBridgeReading(71, -656, -22.5, western_corridor=True, ferry_north=True)
        self.assertEqual(tracker.choose(inside_threshold, ferry_hall=True), (True, ("a", .65)))
        tracker.moved(inside_threshold, "a")

        outside = StreetBridgeReading(66, -667, -90, western_corridor=True, ferry_north=True)
        self.assertEqual(tracker.choose(outside, ferry_hall=True), (True, ("turn", 825)))
        self.assertEqual(tracker.stalls, 0)

    def test_ferry_promenade_follows_parallel_curbs_and_corrects_from_a_single_curb(self):
        hsv = np.zeros((180, 200, 3), dtype=np.uint8)
        hsv[59:62, 86:173, 2] = 215
        hsv[119:122, 86:173, 2] = 215
        hsv[90:94, 114:134, 2] = 240  # 短横线是小地图图标。
        bearing, paired = _promenade_lane(hsv, 0)
        self.assertTrue(paired)
        self.assertAlmostEqual(bearing, 0, delta=3)

        hsv[119:122] = 0
        hsv[59:62] = 0
        hsv[34:37, 86:166, 2] = 215  # 角色贴着右沿，只看清左侧边界。
        bearing, paired = _promenade_lane(hsv, 0)
        self.assertFalse(paired)
        self.assertLess(bearing, -20)

    def test_ferry_promenade_rejects_distance_from_a_conflicting_screen_marker(self):
        frame = Image.new("RGB", (1920, 1080))
        with (patch("tasks.field_route_vision._ferry_north_camera", return_value=10),
              patch("tasks.field_route_vision._promenade_minimap_passage", return_value=40),
              patch("tasks.field_route_vision._promenade_lane", return_value=(-10, True)),
              patch("tasks.field_route_vision.quest_passage_reading", return_value=((280, 420), 8))):
            reading = ferry_promenade_reading(frame, Mock(), active=True)
        self.assertEqual(reading, FerryPromenadeReading(20, None, 40))

    def test_ferry_promenade_limits_walking_when_distance_disappears(self):
        tracker = FerryPromenadeSteering()
        reading = FerryPromenadeReading(1, None, 58)
        self.assertIsNone(tracker.choose(reading))
        for _ in range(6):
            self.assertEqual(tracker.choose(reading), ("w", .82))
            tracker.sent("w", reading)
        self.assertIsNone(tracker.choose(reading))
        near = FerryPromenadeReading(1, 12, 58)
        self.assertIsNone(tracker.choose(near))
        self.assertFalse(tracker.complete)
        self.assertIsNone(tracker.choose(near))
        self.assertTrue(tracker.complete)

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
            ((1630, 440), None), ((1628, 443), ("turn", 240)),
            (None, ("turn", 90)), (None, ("turn", 90)),
            ((278, 478), None), ((270, 558), None), ((273, 553), ("turn", -240)),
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
        driver._match = Mock(side_effect=lambda mark: mark == entry.FIELD)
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

    def test_stair_approach_moves_to_side_before_following_elevated_marker(self):
        steering = QuestSteering()
        self.assertEqual(steering.choose((888, 172), 12, "a", stairs=True), ("a", 1.15))
        self.assertEqual(steering.choose((1250, 176), 12, "a", stairs=True), ("w", 1.42))
        self.assertEqual(steering.choose((888, 172), 12, "a", stairs=True), ("w", .50))

    def test_courtyard_lift_waits_for_two_consistent_arrival_markers(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._has_focus = Mock(return_value=True)
        driver._match = Mock(side_effect=lambda mark: mark == entry.FIELD)
        driver._nearby_interaction = Mock(side_effect=lambda names, **_: "上升" if names == ("上升",) else None)
        driver._adjacent_interaction = Mock(return_value=None)
        driver._move_camera_or_character = Mock(return_value=True)
        entry.cfg.get_game_hotkey.return_value = "f"
        entry.minimap_quest_reading = Mock(return_value=None)
        entry.quest_reading = Mock(side_effect=[
            ((1028, 742), 1), (None, None), ((905, 323), 39), ((910, 327), 40), ((912, 323), 40),
        ])
        action = Action("approach", "d", primary=True, map_guide=True,
                        interact_with=("上升",), resume_distance=10)

        self.assertFalse(driver.act(action))
        driver._nearby_interaction.assert_called_with(("上升",), exact=True)
        entry.auto.press_key.assert_not_called()
        self.assertTrue(driver.act(action))
        self.assertFalse(driver.act(action))  # 电梯仍显示上升键
        entry.quest_reading.assert_not_called()
        driver._nearby_interaction.side_effect = None
        driver._nearby_interaction.return_value = None
        for _ in range(4):
            self.assertFalse(driver.act(action))
            driver._move_camera_or_character.assert_not_called()
        self.assertTrue(driver.interaction_arrived)
        self.assertTrue(driver.act(action))
        driver._move_camera_or_character.assert_called_once_with("w", .85)
        entry.auto.press_key.assert_called_once_with("f", .12)

    def test_academy_lift_accepts_two_frames_of_the_reverse_prompt_without_a_distance(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._has_focus = Mock(return_value=True)
        driver._match = Mock(side_effect=lambda mark: mark == entry.FIELD)
        driver._adjacent_interaction = Mock(return_value=None)
        driver._move_camera_or_character = Mock(return_value=True)
        entry.quest_reading = Mock(return_value=(None, None))
        entry.cfg.get_game_hotkey.return_value = "f"
        action = Action("approach", "a", primary=True, map_guide=True, search=True,
                        interact_with=("上升",), resume_distance=10)
        prompt = "上升"
        driver._nearby_interaction = Mock(side_effect=lambda names, **_: prompt if prompt in names else None)

        self.assertFalse(driver.act(action))
        self.assertTrue(driver.act(action))
        prompt = "下降"
        self.assertFalse(driver.act(action))
        self.assertFalse(driver.interaction_arrived)
        prompt = None
        self.assertFalse(driver.act(action))
        prompt = "下降"
        self.assertFalse(driver.act(action))
        self.assertFalse(driver.interaction_arrived)
        self.assertFalse(driver.act(action))
        self.assertTrue(driver.interaction_arrived)
        entry.quest_reading.assert_called_once()
        entry.auto.press_key.assert_called_once_with("f", .12)
        driver._move_camera_or_character.assert_not_called()

        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 2
        driver._has_focus = Mock(return_value=True)
        driver._match = Mock(side_effect=lambda mark: mark == entry.FIELD)
        driver._nearby_interaction = Mock(side_effect=lambda names, **_: prompt if prompt in names else None)
        entry.auto.press_key.reset_mock()
        self.assertFalse(driver.act(action))
        self.assertFalse(driver.act(action))
        self.assertTrue(driver.interaction_arrived)
        entry.auto.press_key.assert_not_called()

    def test_smooth_approach_lengthens_a_confirmed_walk_and_shortens_the_final_step(self):
        steering = QuestSteering()
        for point, distance, expected in (
            ((980, 540), 26, ("w", .85)),
            ((986, 544), 24, ("w", .98)),
            ((998, 552), 20, ("w", .68)),
            ((1004, 559), 5, ("w", .34)),
        ):
            with self.subTest(distance=distance):
                self.assertEqual(steering.choose(point, distance, "d", smooth=True), expected)

    def test_low_close_passage_strafes_only_while_realigning_the_opening(self):
        steering = QuestSteering()
        self.assertEqual(steering.choose((1500, 650), 2, "a", passage=True), ("d", .38))
        self.assertEqual(steering.choose((1280, 745), 1, "a", passage=True), ("d", .24))
        self.assertEqual(steering.choose((1270, 740), 1, "a", passage=True), ("turn", 130))
        self.assertEqual(steering.choose((777, 745), 1, "a", passage=True), ("turn", -77))
        self.assertEqual(steering.choose((976, 740), 1, "a", passage=True), ("w", .21))

    def test_smooth_approach_does_not_keep_speeding_up_on_an_oscillating_distance(self):
        steering = QuestSteering()
        commands = [steering.choose((980, 530), distance, "d", smooth=True) for distance in (12, 11, 12, 11)]
        self.assertEqual(commands, [("w", .50), ("w", .68), ("w", .50), ("d", 1.12)])

    def test_smooth_approach_rechecks_the_frame_before_turning_after_a_missing_marker(self):
        steering = QuestSteering()
        self.assertEqual(steering.choose((980, 530), 12, "d", smooth=True, search=True), ("w", .50))
        self.assertIsNone(steering.choose(None, None, "d", smooth=True, search=True))
        self.assertEqual(steering.choose((982, 532), 11, "d", smooth=True, search=True), ("w", .50))
        self.assertIsNone(steering.choose(None, None, "d", smooth=True, search=True))
        self.assertEqual(steering.choose(None, None, "d", smooth=True, search=True), ("turn", 135))

    def test_smooth_approach_turns_if_a_short_sidestep_did_not_help(self):
        steering = QuestSteering()
        self.assertEqual(steering.choose((1110, 525), 12, "d", smooth=True), ("d", .23))
        self.assertEqual(steering.choose((1120, 523), 12, "d", smooth=True), ("turn", 67))
        self.assertEqual(steering.choose((994, 525), 11, "d", smooth=True), ("w", .50))
        self.assertEqual(steering.choose((1100, 532), 9, "d", smooth=True), ("d", .23))
        self.assertEqual(QuestSteering().choose((1110, 174), 12, "d", smooth=True), ("turn", 63))

    def test_unsent_approach_input_does_not_use_the_sidestep_or_report_movement(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._has_focus = Mock(return_value=True)
        driver._match = Mock(side_effect=lambda mark: mark == entry.TRACKED)
        driver._move_camera_or_character = Mock(side_effect=[False, True])
        entry.quest_reading = Mock(return_value=((1110, 525), 12))
        action = Action("approach", "d")

        self.assertFalse(driver.act(action))
        self.assertIsNone(driver.steering.strafe_at)
        entry.log.info.assert_not_called()
        self.assertTrue(driver.act(action))
        self.assertEqual(driver._move_camera_or_character.call_args_list, [call("d", .23), call("d", .23)])
        self.assertEqual(driver.steering.strafe_at, 12)
        entry.log.info.assert_called_once()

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

    def test_anonymous_prompt_needs_three_dotted_glyphs_in_the_selected_dialogue_row(self):
        image = Image.new("RGB", (1920, 1080))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((1158, 601, 1191, 623), radius=4, fill="white")
        for x in (1216, 1242, 1268):
            draw.line([(x, 609), (x, 604), (x + 9, 604), (x + 9, 611), (x + 4, 616)], fill="white", width=3)
            draw.rectangle((x + 3, 620, x + 6, 623), fill="white")
        self.assertTrue(anonymous_dialogue_prompt(image, (1097, 614)))
        self.assertFalse(anonymous_dialogue_prompt(image, (1097, 666)))
        draw.rectangle((1268, 619, 1279, 625), fill="black")
        self.assertFalse(anonymous_dialogue_prompt(image, (1097, 614)))

    def test_anon_contact_waits_for_two_in_range_frames_then_only_interacts_once(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = Image.new("RGB", (1920, 1080)), (0, 0, 1920, 1080), 1
        driver._has_focus = Mock(return_value=True)
        driver._match = Mock(side_effect=lambda mark: ((1080, 597), (1114, 631))
                             if mark == entry.INTERACT_KEY else None)
        driver._nearby_interaction = Mock(return_value=None)
        driver._adjacent_interaction = Mock(return_value=None)
        driver._move_camera_or_character = Mock(return_value=False)
        driver._read_marker_distance = Mock(return_value=2)
        entry.cfg.get_game_hotkey.return_value = "f"
        entry.anonymous_dialogue_prompt = Mock(return_value=True)
        entry.quest_reading = Mock(return_value=((895, 193), 7))
        self.assertIsNone(driver._anonymous_quest_contact())
        entry.quest_reading.return_value = (1370, 193), 2
        self.assertIsNone(driver._anonymous_quest_contact())
        entry.quest_reading.return_value = (895, 193), 2
        action = Action("approach", "a", primary=True, interact_with=("伊安奇",),
                        stop_after_interact=True, anonymous_contact=True)
        self.assertFalse(driver._approach(action))
        entry.auto.press_key.assert_not_called()
        self.assertTrue(driver._approach(action))
        self.assertFalse(driver._approach(action))
        entry.auto.press_key.assert_called_once_with("f", .12)
        driver._move_camera_or_character.assert_not_called()

    def test_studio_sound_waits_for_consecutive_nearby_question_mark_rows(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = Image.new("RGB", (1920, 1080)), (0, 0, 1920, 1080), 1
        driver._has_focus = Mock(return_value=True)
        driver._match = Mock(side_effect=lambda mark: ((1080, 597), (1114, 631))
                             if mark == entry.INTERACT_KEY else None)
        driver._nearby_interaction = Mock(return_value=None)
        driver._adjacent_interaction = Mock(return_value=None)
        driver._follow_gravity_waypoint = Mock(return_value=False)
        driver._read_marker_distance = Mock(side_effect=[1, 7, 1, 1])
        entry.anonymous_dialogue_prompt = Mock(return_value=True)
        entry.quest_reading = Mock()
        entry.cfg.get_game_hotkey.return_value = "f"
        action = Action("approach", "d", primary=True, exit_marker=True, gravity_ramp=True,
                        gravity_waypoint=True, stop_after_interact=True, anonymous_contact=True,
                        interact_with=("纸箱",))
        for _ in range(3):
            self.assertFalse(driver._approach(action))
        entry.auto.press_key.assert_not_called()
        self.assertTrue(driver._approach(action))
        self.assertFalse(driver._approach(action))
        entry.auto.press_key.assert_called_once_with("f", .12)
        driver._read_marker_distance.assert_called_with((1259, 622), passage=True)
        entry.quest_reading.assert_not_called()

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

    def test_minimap_reads_a_split_quest_marker_only_with_its_distant_outline(self):
        for with_outline, target in ((True, (82, 96)), (False, (82, 96)), (True, (110, 129))):
            with self.subTest(with_outline=with_outline, target=target):
                frame = Image.new("RGB", (1920, 1080), (55, 55, 55))
                draw = ImageDraw.Draw(frame)
                draw.pieslice((72, 84, 208, 220), start=10, end=65, fill=(56, 72, 76))
                x, y = target
                if with_outline:
                    boundary = ((x, y - 26), (x + 26, y), (x, y + 26), (x - 26, y), (x, y - 26))
                    draw.line(boundary, fill=(201, 173, 130), width=2)
                draw.polygon(((x, y - 16), (x + 8, y - 4), (x - 8, y - 4)), fill=(242, 185, 57))
                draw.polygon(((x, y + 16), (x + 8, y + 4), (x - 8, y + 4)), fill=(242, 185, 57))
                reading = minimap_quest_reading(frame)
                if with_outline and target == (82, 96):
                    bearing, radius = reading
                    self.assertLess(bearing, -150)
                    self.assertAlmostEqual(radius, 81, delta=3)
                else:
                    self.assertIsNone(reading)

    def test_minimap_identifies_fading_camera_cone_over_flat_blue_map_terrain(self):
        frame = Image.new("RGB", (1920, 1080), (55, 55, 55))
        draw = ImageDraw.Draw(frame)
        draw.pieslice((67, 79, 213, 225), start=113, end=235, fill=(55, 73, 78))
        for radius, tint in ((62, 5), (43, 12), (33, 20), (26, 29)):
            draw.pieslice((140 - radius, 152 - radius, 140 + radius, 152 + radius),
                          start=340, end=420, fill=(55, 55 + tint, 60 + tint))
        x, y = 84, 96
        draw.polygon(((x, y - 16), (x + 16, y), (x, y + 16), (x - 16, y)), fill=(244, 183, 57))
        bearing, radius = minimap_quest_reading(frame)
        self.assertAlmostEqual(bearing, -155, delta=7)
        self.assertAlmostEqual(radius, 79, delta=3)

    def test_street_bridge_preserves_calibration_and_waits_for_the_west_exit(self):
        before = StreetBridgeReading(-47, -8, 178)
        tracker = StreetBridgeSteering(previous=before, crossing=True, heading=180)
        tracker.moved(before, "w")
        self.assertEqual(tracker.choose(None), (True, None))
        near_exit = StreetBridgeReading(-53, -7, 169)
        owns, command = tracker.choose(near_exit)
        self.assertTrue(owns)
        self.assertEqual(command[0], "w")
        self.assertEqual(tracker.heading, 180)
        self.assertFalse(tracker.complete)
        tracker.moved(near_exit, "w")
        self.assertEqual(tracker.choose(StreetBridgeReading(-64, -7, 177)), (False, None))
        self.assertTrue(tracker.complete)

    def test_street_lane_follows_the_curve_when_a_clipped_marker_is_across_it(self):
        frame = Image.new("RGB", (1920, 1080), (52, 52, 52))
        draw = ImageDraw.Draw(frame)
        for radius, tint in ((62, 5), (43, 12), (33, 20), (26, 29)):
            draw.pieslice((140 - radius, 152 - radius, 140 + radius, 152 + radius),
                          start=197, end=270, fill=(52, 52 + tint, 57 + tint))
        draw.line([(107, 83), (123, 109), (140, 158), (149, 218)], fill=(191, 191, 191), width=2)
        draw.line([(190, 85), (197, 118), (169, 155), (178, 213)], fill=(191, 191, 191), width=2)
        self.assertIsNone(street_lane_reading(frame))  # No quest landmark.
        draw.polygon([(100, 48), (112, 71), (100, 88), (87, 71)], fill=(250, 184, 58))
        reading = street_lane_reading(frame)
        self.assertIsNotNone(reading)
        self.assertGreater(reading.bearing, 26)
        self.assertGreaterEqual(reading.offset, 0)

    def test_street_lane_waits_on_a_lost_frame_and_confirms_turn_reversal(self):
        tracker = StreetLaneSteering()
        right = StreetLaneReading(32, 6, (-41, -76))
        left = StreetLaneReading(-22, 6, (-41, -76))
        self.assertEqual(tracker.choose(right), (True, None))
        self.assertEqual(tracker.choose(right), (True, ("turn", 224)))
        tracker.moved("turn")
        self.assertEqual(tracker.choose(left), (True, None))
        self.assertEqual(tracker.choose(left), (True, ("turn", -154)))
        self.assertEqual(tracker.choose(None), (True, None))
        self.assertEqual(tracker.choose(None), (True, None))
        self.assertEqual(tracker.choose(None), (False, None))

    def test_street_stairs_require_a_near_beacon_and_treads_on_both_sides(self):
        frame = Image.new("RGB", (1920, 1080), (52, 52, 52))
        draw = ImageDraw.Draw(frame)
        gold = (243, 180, 69)
        draw.polygon([(960, 98), (965, 106), (955, 106)], fill=gold)
        draw.rectangle((953, 115, 965, 123), fill=gold)
        for depth in (411, 449, 499, 558):
            draw.rectangle((338, depth, 550, depth + 6), fill=gold)
            draw.rectangle((1240, depth + 2, 1460, depth + 8), fill=gold)
        self.assertIsNone(street_stair_reading(frame))
        draw.ellipse((132, 138, 142, 148), fill=gold)
        self.assertEqual(street_stair_reading(frame), (960, 98))
        draw.rectangle((1200, 400, 1500, 580), fill=(52, 52, 52))
        self.assertIsNone(street_stair_reading(frame))

    def test_street_detour_chooses_clear_side_instead_of_using_the_fixed_direction(self):
        frame = Image.new("RGB", (1920, 1080), (52, 52, 52))
        draw = ImageDraw.Draw(frame)
        for radius, tint in ((62, 5), (43, 12), (33, 20), (26, 29)):
            draw.pieslice((140 - radius, 152 - radius, 140 + radius, 152 + radius),
                          start=230, end=310, fill=(52, 52 + tint, 57 + tint))
        self.assertIsNone(street_detour_side(frame))
        draw.line([(153, 112), (153, 187)], fill=(195, 195, 195), width=2)
        self.assertEqual(street_detour_side(frame), "a")
        draw.line([(128, 112), (128, 187)], fill=(195, 195, 195), width=2)
        self.assertIsNone(street_detour_side(frame))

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

    def test_tutorial_button_is_checked_on_the_same_frame_only_after_matching_title(self):
        data, hud, tutorial = self.terrace_tutorial_route()
        route = self.read(data)
        title = route.steps[0].tutorials[0].title
        close = route.steps[0].tutorials[0].close

        class CurrentFramePlayback(Playback):
            def match_current_frame(self, landmarks):
                self.button_scans.append((set(self.scene), landmarks))
                return {landmark for landmark in landmarks if landmark.target in self.scene}

        playback = CurrentFramePlayback([hud | {close.target}] * 5
                                        + [hud | tutorial, hud | {title.target}, hud | tutorial, hud | tutorial]
                                        + [tutorial, set()] + [hud] * 2 + [{"新任务"}] * 2)
        playback.button_scans = []
        result = run_route(route, playback, check=lambda: None, report=lambda _: None,
                           clock=lambda: playback.now, sleep=playback.sleep)

        self.assertTrue(result.ok)
        self.assertEqual([action.kind for action in playback.actions], ["jump", "click", "jump"])
        self.assertNotIn(close.target, set().union(*playback.scans))
        self.assertEqual(len(playback.button_scans), 4)
        self.assertTrue(all(title.target in scene and controls == {close}
                            for scene, controls in playback.button_scans))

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
        self.assertIn(TRAIN_RETURN_PHONE_SCENE, phone_step.unless)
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
        restaurant = checkpoints["倒悬餐厅"]
        self.assertTrue(restaurant.action.exit_marker)
        self.assertTrue(restaurant.action.gravity_ramp)
        self.assertEqual(restaurant.action.interact_with, ("倒悬餐厅",))
        self.assertEqual([tutorial.title.target for tutorial in restaurant.tutorials], ["梦想引力"])
        passage = checkpoints["看看斯科特去哪了"]
        self.assertTrue(passage.action.passage)
        self.assertIn("千星城中心城区", {landmark.target for landmark in passage.when})
        self.assertTrue(any(step.resume and step.when == {MARCH_PHONE_SCENE} for step in route.steps))
        ticket = next(step for step in route.steps if "售票员" in step.action.interact_with)
        self.assertFalse(ticket.action.street_bridge)
        self.assertTrue(ticket.action.gravity_ramp)
        self.assertEqual(checkpoints["咨询一下前台"].action.interact_with, ("前台",))
        self.assertTrue(checkpoints["前往B7-03办公室"].resume)
        news = checkpoints["公司高层密会"]
        self.assertTrue(news.resume and news.play_after)
        self.assertEqual(news.read_for, 45)
        self.assertEqual(news.action.kind, "back")
        self.assertTrue(checkpoints["前往全景大厅"].resume)
        self.assertTrue(checkpoints["与主持人对话"].action.anonymous_contact)
        self.assertTrue(checkpoints["贸易峰会"].action.summit_platform)
        studio_entry, studio_control, studio_host = [step for step in route.steps
                                                    if any(mark.target == "走近星穹" for mark in step.when)]
        self.assertEqual(studio_entry.story_overlay, STUDIO_PHONE_SCENE)
        self.assertEqual(studio_entry.action.transfer_prompt, "前往全景大厅")
        self.assertEqual(studio_entry.action.transfer_via, "前往接待大厅")
        self.assertEqual(studio_control.when - studio_entry.when, {STUDIO_CONTROL_SCENE})
        self.assertTrue(studio_control.action.stop_after_interact)
        self.assertEqual(studio_control.action.interact_with, ("切换至《走近星穹》演播厅",))
        self.assertIn(STUDIO_HOST_SCENE, studio_control.unless)
        self.assertEqual(studio_host.when - studio_entry.when, {STUDIO_HOST_SCENE})
        self.assertEqual(studio_host.action.interact_with, ("吉米仔",))
        self.assertIn("公司员工", checkpoints["向工作人员询问情况"].action.interact_with)
        self.assertTrue(checkpoints["查看声音的来源"].action.gravity_ramp)
        self.assertTrue(checkpoints["查看声音的来源"].action.anonymous_contact)
        escape_ramp, escape_gate = [step for step in route.steps
                                    if any(mark.target == "逃出演播厅" for mark in step.when)]
        self.assertTrue(escape_ramp.action.gravity_waypoint)
        self.assertEqual(escape_gate.when - escape_ramp.when, {STUDIO_JUMP_GATE_SCENE})
        self.assertEqual(escape_gate.action.gate_level, 2)
        escape_course = next(step for step in route.steps if step.when == {STUDIO_JUMP_SCENE})
        self.assertTrue(escape_course.resume)
        self.assertEqual(escape_course.action.key, "studio-escape")
        self.assertEqual(escape_course.tutorials[0].title.target, "引力环")
        office_escape = checkpoints["杀出环形办公室"]
        self.assertTrue(office_escape.resume and office_escape.action.primary)
        self.assertEqual({mark.target for mark in office_escape.when}, {"身份与抵抗", "杀出环形办公室", "指针塔"})
        panorama = checkpoints["回到全景大厅"]
        self.assertTrue(panorama.resume and panorama.action.summit_platform)
        self.assertEqual(panorama.action.transfer_prompt, "前往环形办公室")
        self.assertEqual({mark.target for mark in panorama.when}, {"艺术的共谋", "回到全景大厅", "指针塔"})
        self.assertEqual(checkpoints["击败公司的安保部队"].action.kind, "watch")
        self.assertEqual(checkpoints["与肯尼斯对话"].action.interact_with, ("肯尼斯",))
        self.assertEqual(checkpoints["与肯尼斯对话"].story_overlay, TOWER_KENNETH_SCENE)
        crossing = next(step for step in route.steps if {mark.target for mark in step.when}
                        == {"艺术的共谋", "前往空声院", "指针塔"})
        self.assertTrue(crossing.action.stop_after_interact)
        self.assertEqual(crossing.action.interact_with, ("前往空声院",))
        meeting = checkpoints["前去会见在田"]
        self.assertEqual({mark.target for mark in meeting.when}, {"神话哲学与公正游戏", "前去会见在田", "空声院"})
        self.assertEqual(meeting.action.interact_with, ("上升",))
        self.assertEqual(meeting.action.resume_distance, 10)
        for scene in (COURTYARD_PHONE_SCENE, TRAIN_RETURN_PHONE_SCENE, SILVER_WOLF_PHONE_SCENE, JADE_PEARL_PHONE_SCENE):
            phone = next(step for step in route.steps if step.when == {scene})
            self.assertTrue(phone.resume)
            self.assertEqual(phone.action.kind, "watch")
        reservation = next(step for step in route.steps if {mark.target for mark in step.when}
                           == {"神话哲学与公正游戏", "赴虚照的约", "千星城中心城区"})
        self.assertTrue(reservation.resume and reservation.action.passage and reservation.action.waypoint_arrows)
        self.assertEqual(reservation.action.interact_with, ("虚照",))
        followup = next(step for step in route.steps if any(mark.target == "向虚照追问现况" for mark in step.when))
        self.assertTrue(followup.resume and followup.action.stop_after_interact)
        self.assertEqual(followup.action.interact_with, ("虚照",))
        tavern = next(step for step in route.steps if any(mark.target == "向前台打听线索" for mark in step.when))
        self.assertEqual({mark.target for mark in tavern.when}, {"剧场及其复象", "向前台打听线索", "世界尽头"})
        self.assertTrue(tavern.resume and tavern.action.strict_primary and tavern.action.stop_after_interact)
        self.assertEqual(tavern.action.interact_with, ("前台",))
        academy_scenes = {"academy-jump", "academy-balance", "academy-shaft"}
        academy_steps = [step for step in route.steps if any(mark.target in academy_scenes for mark in step.when)]
        self.assertTrue(all(step.resume for step in academy_steps))
        self.assertEqual(
            [({landmark.target for landmark in step.when}, step.action.key) for step in academy_steps],
            [({"academy-jump"}, "academy-springs"),
             ({"academy-balance"}, "academy-balance"),
             ({"academy-shaft"}, "academy-shaft")],
        )
        academy_escort = next(step for step in route.steps
                              if any(mark.target == "跟随虚照，去见见老朋友" for mark in step.when))
        self.assertTrue(academy_escort.resume and academy_escort.action.map_guide)
        self.assertEqual(academy_escort.action.interact_with, ("上升",))
        self.assertEqual(academy_escort.action.resume_distance, 10)
        self.assertEqual({landmark.target for landmark in academy_escort.when},
                         {"知识、沉默、擦肩而过", "跟随虚照，去见见老朋友", "生研院"})
        academy_door = next(step for step in route.steps
                            if any(mark.target == "乘车前往幻造种生产区" for mark in step.when))
        self.assertTrue(academy_door.resume and academy_door.action.exit_marker)
        self.assertTrue(academy_door.action.academy_threshold)
        self.assertEqual({landmark.target for landmark in academy_door.when},
                         {"知识、沉默、擦肩而过", "乘车前往幻造种生产区", "生研院"})
        academy_car = next(step for step in route.steps
                           if any(mark.target == "乘坐赛车，深入生研院" for mark in step.when))
        self.assertTrue(academy_car.resume and academy_car.action.stop_after_interact)
        self.assertEqual(academy_car.action.interact_with, ("乘坐",))
        production_hall = next(step for step in route.steps
                               if any(mark.target == "继续往前，挖掘生研院的秘密" for mark in step.when))
        self.assertTrue(production_hall.resume and production_hall.action.academy_production_door)
        self.assertEqual(production_hall.action.kind, "approach")
        workshop = next(step for step in route.steps
                        if any(mark.target == "实地参观赛车生产线" for mark in step.when))
        self.assertTrue(workshop.resume and workshop.action.jump_gate and workshop.action.stop_after_interact)
        self.assertIn("二次元JUMP", workshop.action.interact_with)
        self.assertEqual({landmark.target for landmark in route.finish},
                         {"次元JUMP", "打造超级幻造赛车", "压制危险的不明原料"})

    def test_production_distance_cleans_label_and_only_trusts_unique_high_confidence_reading(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = Image.new("RGB", (1920, 1080), (255, 201, 85)), (0, 0, 1920, 1080), 1
        driver.frame[0].putpixel((1018, 350), (245, 244, 243))
        driver._read_marker_distance = Mock(return_value=5)
        saved_ocr = entry.auto.ocr_result = []

        def perform_ocr(*, recognition_only=False):
            self.assertTrue(recognition_only)
            self.assertEqual(entry.auto.screenshot.getpixel((0, 0)), (255, 255, 255))
            self.assertEqual(entry.auto.screenshot.getpixel((17, 8)), (0, 0, 0))
            entry.auto.ocr_result = labels

        entry.auto.perform_ocr.side_effect = perform_ocr
        labels = [(None, ("8米", .995))]
        self.assertEqual(driver._read_production_distance((1018, 320)), 8)
        driver._read_marker_distance.assert_not_called()
        labels = [(None, ("8米", .995)), (None, ("9米", .994))]
        self.assertEqual(driver._read_production_distance((1018, 320)), 5)
        driver._read_marker_distance.assert_called_once_with((1018, 320), passage=True)
        self.assertIs(entry.auto.ocr_result, saved_ocr)

    def test_full_tracker_recovers_a_punctuated_objective_on_the_same_field_frame(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = Image.new("RGB", (1920, 1080)), (0, 0, 1920, 1080), 1
        entry.auto.find_element.side_effect = lambda target, *_args, **_kwargs: (
            ((5, 50), (20, 75)) if target == entry.FIELD.target else None)
        objective = "继续往前，挖掘生研院的秘密"

        def perform_ocr(*, recognition_only=False):
            words = ["继续往前", "挖掘生研院的秘密"]
            if recognition_only:
                words = [objective] if entry.auto.screenshot.height <= 31 else ["知识、沉默、擦肩而过"]
            entry.auto.ocr_result = [(None, (word, .98)) for word in words]

        entry.auto.perform_ocr.side_effect = perform_ocr
        goal = Landmark("text", objective, entry.STORY_TRACKER, include=True)
        other_goal = Landmark("text", "实地参观赛车生产线", entry.STORY_TRACKER, include=True)
        self.assertIsNotNone(driver._match(goal))
        self.assertIsNone(driver._match(other_goal))
        self.assertEqual(entry.auto.perform_ocr.call_count, 3)
        driver.matches = {entry.FIELD: None}
        self.assertIsNone(driver._match(goal))
        self.assertEqual(entry.auto.perform_ocr.call_count, 3)

    def test_compact_tracker_checks_both_rows_before_deferring_a_new_chapter(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.steer_action = Action("approach", "d")
        driver._match = Mock(return_value=True)
        driver._read_tracker_row = Mock(return_value=True)
        title = Landmark("text", "神话哲学与公正游戏", entry.STORY_TRACKER, include=True)
        goal = Landmark("text", "赴虚照的约", entry.STORY_TRACKER, include=True)
        area = Landmark("text", "千星城中心城区", entry.STORY_TRACKER_AREA, include=True)
        successor = Landmark("text", "剧场及其复象", entry.STORY_TRACKER, include=True)
        current = frozenset((title, goal, area))
        groups = ((current, frozenset()), (frozenset((successor,)), frozenset()))
        for lines, expected in (([title.target, "前往倒悬餐厅，赴虚照的约"], current),
                                ([title.target, None], frozenset()),
                                ([successor.target, "跟随虚照"], frozenset()),
                                ([title.target, "赴虚照的约・剧场及其复象"], frozenset())):
            driver._read_tracker_text = Mock(side_effect=lines)
            self.assertEqual(driver._fast_tracking_checkpoint(groups), expected)

    def test_story_playback_leaves_the_field_interaction_alone(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = object(), None, 1
        driver._has_focus = Mock(return_value=True)
        driver.dismiss_story_reward = Mock(return_value=None)
        driver._phone_reply = Mock(return_value=None)
        driver._match = Mock(side_effect=lambda landmark: landmark in (entry.FIELD, entry.CONTINUE, entry.DIALOG_LOG))
        self.assertFalse(driver.play_story())
        self.assertNotIn(call(entry.CONTINUE), driver._match.call_args_list)
        entry.auto.press_key.assert_not_called()

    def test_tower_dialogue_resume_keeps_playing_when_the_speaker_changes(self):
        data = definition(action={"kind": "approach", "key": "d"})
        data["steps"][0]["story_overlay"] = {"scene": TOWER_KENNETH_SCENE.target}
        result, playback = self.drive(data, [{TOWER_KENNETH_SCENE.target}] * 3
                                      + [set()] * 5 + [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual(playback.actions, [])
        self.assertEqual(playback.story_ticks, 6)

    def test_tower_dialogue_bypasses_an_unobserved_battle_checkpoint(self):
        data = definition(action={"kind": "approach", "key": "d"})
        data["steps"] += [
            {"when": [marker("短暂的战斗目标")], "action": {"kind": "watch"}},
            {"when": [marker("肯尼斯")], "story_overlay": {"scene": TOWER_KENNETH_SCENE.target},
             "action": {"kind": "approach", "key": "d"}},
        ]
        result, playback = self.drive(data, [{"起点"}] * 4 + [set()] * 5
                                      + [{TOWER_KENNETH_SCENE.target}] * 5 + [{"新任务"}] * 2)
        self.assertTrue(result.ok)
        self.assertEqual([action.kind for action in playback.actions], ["approach"])

    def test_tower_dialogue_checkpoint_requires_speaker_and_a_dialogue_control(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (None, None, None)
        box = ((900, 798), (1018, 836))
        for name, toolbar in ((True, True), (True, False), (False, True)):
            with self.subTest(name=name, toolbar=toolbar):
                driver.matches = {entry.HIDE: box if toolbar else None, entry.DIALOG_LOG: None,
                                  entry.TOWER_KENNETH_SPEAKER: box if name else None}
                self.assertEqual(driver._match(TOWER_KENNETH_SCENE), box if name and toolbar else None)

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
        driver._story_option_key = Mock(return_value=None)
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

    def test_story_reward_blocks_navigation_until_the_same_popup_has_closed(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._has_focus = Mock(return_value=True)
        driver._approach = Mock(return_value=True)
        driver._click = Mock(return_value=True)
        old_box = ((850, 690), (1040, 714))
        latest_box = ((862, 702), (1061, 727))
        visible = {entry.FIELD: True, entry.STORY_ITEM_DISMISS: old_box, entry.STORY_ITEM_TITLE: True}
        driver._match = Mock(side_effect=visible.get)
        action = Action("approach", "d", primary=True)
        driver.frame = object(), None, 1

        self.assertFalse(driver.act(action))
        self.assertFalse(driver.play_story())
        driver._click.assert_not_called()
        driver._approach.assert_not_called()
        driver.frame = object(), None, 1
        visible[entry.STORY_ITEM_DISMISS] = latest_box

        self.assertTrue(driver.act(action))
        driver.frame = object(), None, 1
        self.assertFalse(driver.act(action))
        driver._click.assert_called_once_with(latest_box)
        driver._approach.assert_not_called()

        driver.frame = object(), None, 1
        del visible[entry.STORY_ITEM_DISMISS]
        self.assertTrue(driver.act(action))
        driver._approach.assert_called_once_with(action)

    def test_story_reward_requires_a_title_before_clicking_its_close_hint(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._has_focus = Mock(return_value=True)
        driver._approach = Mock(return_value=True)
        driver._click = Mock()
        hint = ((850, 690), (1040, 714))
        driver._match = Mock(side_effect={entry.FIELD: True, entry.STORY_ITEM_DISMISS: hint}.get)
        action = Action("approach", "d", primary=True)

        for _ in range(2):
            driver.frame = object(), None, 1
            self.assertTrue(driver.act(action))
        driver._click.assert_not_called()

    def test_playback_progress_is_a_transition_instead_of_a_static_continue_icon(self):
        entry = load_windows_route_entry(Mock())
        entry.dialogue_buttons = Mock(return_value=(False, False))
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (None, None, None)
        driver._has_focus = Mock(return_value=True)
        driver._phone_reply = Mock(return_value=None)
        visible = {entry.HIDE}
        driver._match = Mock(side_effect=lambda mark: mark in visible)

        self.assertFalse(driver.play_story())
        visible.add(entry.CONTINUE)
        self.assertTrue(driver.play_story())

    def test_moving_option_detection_uses_the_latest_box_and_waits_for_menu_to_close(self):
        entry = load_windows_route_entry(Mock())
        clock = Mock(return_value=10.0)
        entry.time = SimpleNamespace(monotonic=clock)
        entry.dialogue_buttons = Mock(return_value=(False, False))
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (None, None, None)
        driver._has_focus = Mock(return_value=True)
        driver._phone_reply = Mock(return_value=None)
        driver._click = Mock(return_value=True)
        driver._story_option_key = Mock(return_value=None)
        first = ((1310, 656), (1345, 690))
        second = ((1311, 739), (1346, 772))
        visible = {entry.HIDE: first, entry.OPTIONS[0]: first}
        driver._match = Mock(side_effect=lambda marker: visible.get(marker))

        driver.play_story()
        clock.return_value += entry.CHOICE_DELAY / 2
        visible[entry.OPTIONS[0]] = second
        driver.play_story()
        driver._click.assert_not_called()
        clock.return_value += entry.CHOICE_DELAY / 2 + .01
        driver.play_story()
        driver._click.assert_called_once_with(second)

        visible.pop(entry.OPTIONS[0])
        driver.play_story()
        visible[entry.OPTIONS[0]] = first
        clock.return_value += 1.5
        driver.play_story()
        clock.return_value += 1.5
        driver.play_story()
        driver._click.assert_called_once()

        visible.pop(entry.OPTIONS[0])
        driver.play_story()
        driver.play_story()
        visible[entry.OPTIONS[0]] = first
        driver.play_story()
        clock.return_value += entry.CHOICE_DELAY + .01
        driver.play_story()
        self.assertEqual(driver._click.call_args_list, [call(second), call(first)])

    def test_story_number_keys_follow_visible_rows_even_when_icon_matches_are_unordered(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver._crop = Mock(side_effect=lambda _: nullcontext())
        rows = [((1310, y), (1338, y + 29)) for y in (520, 595, 670, 745)]
        icons = {entry.Img.SELECT: [rows[3], rows[1]], entry.Img.MESSAGE: [rows[0], rows[1]],
                 entry.Img.EXIT: [rows[2]]}
        entry.auto.find_element.side_effect = lambda target, *_a, **_kw: icons[target]

        self.assertEqual([driver._story_option_key(row) for row in rows], ["1", "2", "3", "4"])
        self.assertIsNone(driver._story_option_key(((1310, 557), (1338, 586))))

    def test_story_option_waits_for_a_number_key_receipt_before_using_the_latest_box(self):
        entry = load_windows_route_entry(Mock())
        clock = Mock(return_value=10.0)
        entry.time = SimpleNamespace(monotonic=clock)
        entry.dialogue_buttons = Mock(return_value=(False, False))
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (None, None, None)
        driver._has_focus = Mock(return_value=True)
        driver._phone_reply = Mock(return_value=None)
        driver._story_option_key = Mock(return_value="2")
        driver._click = Mock(return_value=True)
        first = ((1310, 735), (1345, 770))
        latest = ((1312, 737), (1347, 772))
        visible = {entry.HIDE: first, entry.OPTIONS[0]: first}
        driver._match = Mock(side_effect=visible.get)

        driver.play_story()
        clock.return_value += entry.CHOICE_DELAY + .01
        driver.play_story()
        entry.auto.press_key.assert_called_once_with("2", .12)
        driver._click.assert_not_called()
        clock.return_value += entry.STORY_KEY_RECEIPT_DELAY - .1
        visible[entry.OPTIONS[0]] = latest
        driver.play_story()
        driver._click.assert_not_called()
        clock.return_value += .2
        driver.play_story()
        driver._click.assert_called_once_with(latest)
        driver.play_story()
        entry.auto.press_key.assert_called_once()
        driver._click.assert_called_once()

    def test_story_does_not_click_after_a_number_key_dismisses_the_menu(self):
        entry = load_windows_route_entry(Mock())
        clock = Mock(return_value=10.0)
        entry.time = SimpleNamespace(monotonic=clock)
        entry.dialogue_buttons = Mock(return_value=(False, False))
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (None, None, None)
        driver._has_focus = Mock(return_value=True)
        driver._phone_reply = Mock(return_value=None)
        driver._story_option_key = Mock(return_value="1")
        driver._click = Mock(return_value=True)
        box = ((1310, 735), (1345, 770))
        visible = {entry.HIDE: box, entry.OPTIONS[0]: box}
        driver._match = Mock(side_effect=visible.get)
        driver.play_story()
        clock.return_value += entry.CHOICE_DELAY + .01
        driver.play_story()
        del visible[entry.OPTIONS[0]]
        clock.return_value += entry.STORY_KEY_RECEIPT_DELAY + .1

        self.assertTrue(driver.play_story())
        entry.auto.press_key.assert_called_once_with("1", .12)
        driver._click.assert_not_called()

    def test_story_uses_space_once_per_confirmed_arrow_when_autoplay_stays_off(self):
        entry = load_windows_route_entry(Mock())
        clock = Mock(return_value=10.0)
        entry.time = SimpleNamespace(monotonic=clock)
        entry.dialogue_buttons = Mock(return_value=(False, False))
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (None, None, None)
        driver._has_focus = Mock(return_value=True)
        driver._phone_reply = Mock(return_value=None)
        driver._click = Mock(return_value=True)
        visible = {entry.HIDE, entry.CONTINUE}
        driver._match = Mock(side_effect=visible.__contains__)

        driver.play_story()
        clock.return_value += 3
        driver.play_story()
        entry.auto.press_key.assert_not_called()
        entry.dialogue_buttons.return_value = (True, False)
        driver.movie_acted.add("play")
        driver.play_story()
        clock.return_value += entry.CHOICE_DELAY + .01
        driver.play_story()
        entry.auto.press_key.assert_called_once_with("space", .12)
        visible.remove(entry.CONTINUE)
        driver.play_story()
        visible.add(entry.CONTINUE)
        driver.play_story()
        clock.return_value += 4
        driver.play_story()
        entry.auto.press_key.assert_called_once()
        driver._click.assert_not_called()

    def test_playback_progress_requires_the_continue_icon_to_disappear_before_rearming(self):
        entry = load_windows_route_entry(Mock())
        entry.dialogue_buttons = Mock(return_value=(False, False))
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (None, None, None)
        driver._has_focus = Mock(return_value=True)
        driver._phone_reply = Mock(return_value=None)
        visible = {entry.HIDE, entry.CONTINUE}
        driver._match = Mock(side_effect=lambda mark: mark in visible)

        self.assertFalse(driver.play_story())
        visible.remove(entry.CONTINUE)
        self.assertFalse(driver.play_story())
        visible.add(entry.CONTINUE)
        self.assertTrue(driver.play_story())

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

    def test_courtyard_phone_requires_sender_message_and_reply_row_on_the_same_frame(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (object(), None, None)
        row = ((1146, 694), (1756, 745))
        entry.phone_reply_row = Mock(return_value=True)
        driver._read_phone_reply = Mock(return_value=("没错。", row))
        evidence = {entry.COURTYARD_PHONE_HEADER, entry.COURTYARD_PHONE_MESSAGE}
        match = driver._match

        def match_scene_or_text(mark):
            if mark == COURTYARD_PHONE_SCENE:
                return match(mark)
            return row if mark in evidence else None

        driver._match = Mock(side_effect=match_scene_or_text)
        self.assertEqual(driver._phone_reply(), ("没错。", row))
        driver._read_phone_reply.assert_called_once_with(entry.Crop.PHONE_MSG)
        for missing in (entry.COURTYARD_PHONE_HEADER, entry.COURTYARD_PHONE_MESSAGE, None):
            with self.subTest(missing=missing):
                driver.matches.clear()
                evidence = {entry.COURTYARD_PHONE_HEADER, entry.COURTYARD_PHONE_MESSAGE} - {missing}
                entry.phone_reply_row.return_value = missing is not None
                driver._read_phone_reply.reset_mock()
                self.assertIsNone(driver._phone_reply())
                driver._read_phone_reply.assert_not_called()

    def test_train_chat_falls_back_to_a_readable_second_reply(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (object(), None, None)
        row = ((1146, 759), (1756, 810))
        evidence = {entry.PHONE_THREAD, entry.TRAIN_RETURN_MESSAGE}
        match = driver._match

        def match_scene_or_text(mark):
            if mark in (COURTYARD_PHONE_SCENE, TRAIN_RETURN_PHONE_SCENE):
                return match(mark)
            return row if mark in evidence else None

        entry.phone_reply_row = Mock(side_effect=lambda image, crop: crop in entry.PHONE_REPLY_ROWS)
        driver._match = Mock(side_effect=match_scene_or_text)
        driver._read_phone_reply = Mock(side_effect=lambda crop: ("我好想你们！", row)
                                       if crop == entry.PHONE_REPLY_ROWS[1] else None)

        self.assertTrue(driver._match(TRAIN_RETURN_PHONE_SCENE))
        self.assertEqual(driver._phone_reply(), ("我好想你们！", row))
        self.assertEqual(driver._read_phone_reply.call_args_list, [call(crop) for crop in entry.PHONE_REPLY_ROWS])

        evidence.remove(entry.TRAIN_RETURN_MESSAGE)
        driver.matches.clear()
        self.assertIsNone(driver._match(TRAIN_RETURN_PHONE_SCENE))

    def test_silver_wolf_chat_requires_its_message_title_and_reply_row(self):
        entry = load_windows_route_entry(Mock())
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (object(), None, None)
        row = ((1146, 694), (1756, 745))
        evidence = {entry.SILVER_WOLF_PHONE_HEADER, entry.SILVER_WOLF_PHONE_MESSAGE}
        match = driver._match

        def match_scene_or_text(mark):
            if mark == SILVER_WOLF_PHONE_SCENE:
                return match(mark)
            return row if mark in evidence else None

        entry.phone_reply_row = Mock(return_value=True)
        driver._match = Mock(side_effect=match_scene_or_text)
        driver._read_phone_reply = Mock(return_value=("生分了！", row))
        self.assertEqual(driver._match(SILVER_WOLF_PHONE_SCENE), row)
        self.assertEqual(driver._phone_reply(), ("生分了！", row))
        for missing in (entry.SILVER_WOLF_PHONE_HEADER, entry.SILVER_WOLF_PHONE_MESSAGE, None):
            with self.subTest(missing=missing):
                driver.matches.clear()
                driver.movie_phone_header = None
                entry.phone_reply_row.return_value = missing is not None
                evidence = {entry.SILVER_WOLF_PHONE_HEADER, entry.SILVER_WOLF_PHONE_MESSAGE} - {missing}
                self.assertIsNone(driver._match(SILVER_WOLF_PHONE_SCENE))
                self.assertIsNone(driver._phone_reply())

        entry.phone_reply_row.return_value = True
        evidence = {entry.SILVER_WOLF_PHONE_HEADER, entry.SILVER_WOLF_PHONE_MESSAGE}
        driver.matches.clear()
        self.assertIsNotNone(driver._phone_reply())
        driver.matches.clear()
        evidence.remove(entry.SILVER_WOLF_PHONE_MESSAGE)
        driver._read_phone_reply.return_value = ("走一步看一步吧", row)
        self.assertEqual(driver._phone_reply(), ("走一步看一步吧", row))
        driver.matches.clear()
        evidence.clear()
        self.assertIsNone(driver._phone_reply())

    def test_consecutive_story_messages_each_close_only_once(self):
        entry = load_windows_route_entry(Mock())
        clock = Mock(return_value=10.)
        entry.time = SimpleNamespace(monotonic=clock)
        driver = entry.WindowsRouteDriver(Mock())
        driver.frame = (None, None, None)
        driver._has_focus = Mock(return_value=True)
        driver._click = Mock(return_value=True)
        driver._phone_reply = Mock(return_value=None)
        close = ((1620, 802), (1740, 840))
        row = ((1146, 694), (1756, 745))
        finished = True
        driver._match = Mock(side_effect=lambda mark: close if finished and mark in (
            entry.PHONE_CLOSE, entry.PHONE_FINISHED) else None)

        def confirm_and_repeat():
            self.assertFalse(driver.play_story())
            clock.return_value += entry.CHOICE_DELAY + .1
            self.assertTrue(driver.play_story())
            clock.return_value += .2
            self.assertFalse(driver.play_story())

        confirm_and_repeat()
        finished = False
        driver._phone_reply.return_value = ("生分了！", row)
        confirm_and_repeat()
        finished = True
        driver._phone_reply.return_value = None
        driver.movie_phone_header = entry.SILVER_WOLF_PHONE_HEADER
        confirm_and_repeat()
        self.assertIsNone(driver.movie_phone_header)
        self.assertEqual(driver._click.call_args_list, [call(close), call(row), call(close)])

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

        marks[entry.FIELD_REPORT_TAIL] = link
        driver.play_story()
        clock.return_value = 15.0
        driver.play_story()
        driver._click.assert_not_called()
        clock.return_value = 15.2
        driver.play_story()
        driver.play_story()
        driver._click.assert_called_once_with(close)

    def test_route_recovers_the_clipped_right_edge_without_resizing(self):
        entry = load_windows_route_entry(Mock())
        controller = Mock()
        controller.get_window_handle.return_value = 41
        entry.win32gui = Mock()
        entry.win32gui.GetWindowRect.return_value = (856, 90, 2792, 1210)
        entry.win32gui.GetClientRect.return_value = (0, 0, 1920, 1080)
        entry.win32gui.ClientToScreen.side_effect = [(864, 122), (632, 122), (632, 122)]
        api = Mock()
        api.GetMonitorInfo.return_value = {"Monitor": (0, 0, 2560, 1440), "Work": (0, 0, 2560, 1392)}
        constants = SimpleNamespace(MONITOR_DEFAULTTONEAREST=2, SWP_NOACTIVATE=16, SWP_NOZORDER=4,
                                    SWP_NOSIZE=1, SWP_ASYNCWINDOWPOS=16384)

        with patch.dict(sys.modules, {"win32api": api, "win32con": constants,
                                      "pywintypes": SimpleNamespace(error=OSError)}):
            self.assertTrue(entry._ensure_visible_game_client(controller))
            self.assertTrue(entry._ensure_visible_game_client(controller))

        entry.win32gui.SetWindowPos.assert_called_once_with(41, 0, 624, 90, 0, 0, 16405)

    def test_story_task_entry_uses_active_time_excluding_pauses(self):
        # 舍弃硬件依赖，保留真实暂停控制器的属性接口及任务入口。
        controller = Mock()
        controller.switch_to_game.return_value = True
        game = SimpleNamespace(ensure_game_ready=lambda: True, get_game_controller=lambda: controller)
        pause = PauseController()
        pause._paused_total = 12.5

        def check_active_clock(route, driver, *, check, report, clock, pause_time):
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
            entry._ensure_visible_game_client = Mock(return_value=True)
            entry.pause_ctl = pause
            entry.time = SimpleNamespace(monotonic=lambda: 50.0)
            entry.run_route = check_active_clock
            self.assertTrue(entry.run("story", Mock()))
