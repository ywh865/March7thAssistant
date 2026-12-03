import unittest
from unittest.mock import Mock

from PIL import Image

from tasks.field_jade import GOAL, JadeBoard, jade_plan, read_jade, rotate, run_jade


class JadePuzzleTest(unittest.TestCase):
    initial = ((-1, -1), (-1, 1), (0, 2))

    def simulate(self, *, wrong_turn=False, early_exit=False):
        board = JadeBoard(self.initial, (0, 0), {})
        now = 0
        turns = []

        def sleep(t):
            nonlocal now
            now += t

        def select(expected, axis):
            nonlocal board
            self.assertEqual(expected, board)
            board = JadeBoard(board.pieces, axis, {})
            return True

        def turn(expected, direction):
            nonlocal board
            self.assertEqual(expected, board)
            turns.append(direction)
            pieces = rotate(board.pieces, board.selected, -direction if wrong_turn else direction)
            board = "field" if early_exit or pieces == GOAL else JadeBoard(pieces, board.selected, {})
            return True

        result = run_jade(lambda: board, select, turn, check=lambda: None, clock=lambda: now, sleep=sleep)
        return result, len(turns), now

    def test_solves_from_start_and_partially_completed_boards(self):
        ok, turns, _ = self.simulate()
        self.assertTrue(ok)
        self.assertEqual(turns, 4)
        for state, expected in [(GOAL, 0), (((-1, 1), (0, 4), (1, 1)), 1)]:
            self.assertEqual(len(jade_plan(state)), expected)

    def test_unexpected_turn_and_premature_exit_stop_before_second_input(self):
        for settings in ({"wrong_turn": True}, {"early_exit": True}):
            ok, turns, elapsed = self.simulate(**settings)
            self.assertFalse(ok)
            self.assertEqual(turns, 1)
            self.assertLess(elapsed, 7)

    def test_unreadable_board_never_rotates(self):
        self.assertIsNone(read_jade(Image.new("RGB", (1280, 720))))
        self.assertIsNone(read_jade(Image.new("RGB", (640, 480))))
        check = Mock()
        ticks = iter(range(100))
        press = Mock()
        self.assertFalse(run_jade(lambda: None, press, press, check=check,
                                  clock=lambda: next(ticks), sleep=lambda _: None))
        press.assert_not_called()
