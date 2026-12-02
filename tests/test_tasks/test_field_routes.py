import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import tasks
from tasks.field_routes import Result, RouteError, load_route, run_route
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

    def test_ambiguous_start_does_not_issue_input(self):
        result, playback = self.drive(definition(), [{"起点", "新任务"}])
        self.assertFalse(result.ok)
        self.assertFalse(playback.actions)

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
        self.assertEqual(route.steps[0].action.kind, "interact")
        self.assertIn("逃离电视塔天台", {landmark.target for landmark in route.finish})

    def test_story_task_entry_uses_active_time_excluding_pauses(self):
        # 舍弃硬件依赖，保留真实暂停控制器的属性接口及任务入口。
        repo = Path(__file__).resolve().parents[2]
        spec = importlib.util.spec_from_file_location("field_route_entry_under_test", repo / "tasks/field_route_game.py")
        entry = importlib.util.module_from_spec(spec)
        controller = Mock()
        controller.switch_to_game.return_value = True
        game = SimpleNamespace(ensure_game_ready=lambda: True, get_game_controller=lambda: controller)
        pause = PauseController()
        pause._paused_total = 12.5
        stubs = {
            "win32gui": SimpleNamespace(),
            "module.automation": SimpleNamespace(auto=Mock()),
            "module.automation.automation": SimpleNamespace(screenshot_retry_timeout=Mock()),
            "module.config": SimpleNamespace(cfg=Mock()),
            "module.logger": SimpleNamespace(log=Mock()),
            "utils.paths": SimpleNamespace(data_dir=lambda: directory),
        }

        def check_active_clock(route, driver, *, check, report, clock):
            self.assertEqual(clock(), 37.5)
            self.assertEqual(check, pause.checkpoint)
            self.assertEqual(route.mode, "story")
            return Result(True, 1, route.evidence)

        with TemporaryDirectory() as directory:
            route_dir = Path(directory) / "field_routes"
            route_dir.mkdir()
            (route_dir / "story.json").write_text(json.dumps(definition()), encoding="utf-8")
            with patch.dict(sys.modules, stubs), patch.object(tasks, "game", game, create=True):
                spec.loader.exec_module(entry)
            entry.pause_ctl = pause
            entry.time = SimpleNamespace(monotonic=lambda: 50.0)
            entry.run_route = check_active_clock
            self.assertTrue(entry.run("story", Mock()))
