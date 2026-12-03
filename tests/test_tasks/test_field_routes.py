import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PIL import Image

import tasks
from tasks.field_chests import COMPASS_PUZZLE, JUMP_PUZZLE, ChestCount, ChestFrame, run_hunt
from tasks.field_route_vision import (
    QuestSteering, SideScrollSteering, chest_reading, fraction_label, quest_reading, treasure_tool_box,
)
from tasks.field_routes import Result, RouteError, load_route, run_route, select_puzzle_route
from utils.pause import PauseController


def marker(text):
    return {"text": text, "crop": [0.1, 0.2, 0.3, 0.2]}


def definition(mode="story", action=None):
    return {
        "schema": 1, "mode": mode, "title": "路线", "anchor": "起点",
        "steps": [{"when": [marker("起点")], "action": action or {"kind": "interact"}, "timeout": 8}],
        "verify": [marker("新任务" if mode == "story" else "本箱奖励")],
        "evidence": "确认完成",
    }


def load_game_entry(game, data_dir, auto):
    repo = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("field_route_entry_under_test", repo / "tasks/field_route_game.py")
    entry = importlib.util.module_from_spec(spec)
    stubs = {
        "win32gui": SimpleNamespace(GetForegroundWindow=lambda: 0),
        "module.automation": SimpleNamespace(auto=auto),
        "module.automation.automation": SimpleNamespace(screenshot_retry_timeout=Mock()),
        "module.config": SimpleNamespace(cfg=Mock()),
        "module.logger": SimpleNamespace(log=Mock()),
        "utils.paths": SimpleNamespace(data_dir=data_dir),
    }
    with patch.dict(sys.modules, stubs), patch.object(tasks, "game", game, create=True):
        spec.loader.exec_module(entry)
    return entry


class Playback:
    def __init__(self, scenes, *, input_ok=True):
        self.scenes = iter(scenes)
        self.scene = set()
        self.now = 0.0
        self.actions = []
        self.story_ticks = 0
        self.input_ok = input_ok

    def observe(self, landmarks):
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

    def test_ambiguous_start_does_not_issue_input(self):
        result, playback = self.drive(definition(), [{"起点", "新任务"}])
        self.assertFalse(result.ok)
        self.assertFalse(playback.actions)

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
                self.assertLessEqual(playback.actions.count("select-tool"), 1)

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
        entry = load_game_entry(Mock(), lambda: "", Mock())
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
            entry = load_game_entry(game, lambda: directory, Mock())
            entry.pause_ctl = pause
            entry.time = SimpleNamespace(monotonic=lambda: 50.0)
            entry.run_route = check_active_clock
            self.assertTrue(entry.run("story", Mock()))
