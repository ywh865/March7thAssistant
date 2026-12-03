import unittest
from unittest.mock import Mock

from PIL import Image

from tasks.field_tablet import Tablet, read_tablet, run_tablet, tablet_moves, tablet_plan


def square(left, top, size):
    return sum(15 << (4 * (16 * y + x))
               for y in range(top, top + size) for x in range(left, left + size))


class TabletTest(unittest.TestCase):
    def test_overlap_cancels_to_leave_a_hole(self):
        pieces = (square(2, 8, 3), square(11, 8, 1))
        target = square(7, 6, 3) ^ square(8, 7, 1)
        board = Tablet(target, sum(pieces), pieces)
        offsets = tablet_plan(board)
        self.assertEqual(offsets, ((5, -2), (-3, -1)))
        moves = tablet_moves(board, offsets)
        self.assertEqual(len(moves), 2)
        self.assertEqual(moves[0][2], board.current)
        self.assertEqual(moves[0][3], moves[1][2])
        self.assertEqual(moves[1][3], target)

    def test_wrong_drag_or_early_exit_stops_before_another_drag(self):
        pieces = (square(2, 8, 3), square(11, 8, 1))
        target = square(7, 6, 3) ^ square(8, 7, 1)
        start = Tablet(target, sum(pieces), pieces)
        for invalid in ("field", Tablet(target, square(3, 4, 2), ())):
            with self.subTest(invalid=invalid):
                elapsed = iter(range(100))
                observe = Mock(side_effect=[start, start, *([invalid] * 100)])
                drag = Mock(return_value=True)
                self.assertFalse(run_tablet(observe, drag, check=lambda: None,
                                            clock=lambda: next(elapsed) / 10, sleep=lambda _: None))
                drag.assert_called_once()

    def test_image_without_rings_is_unreadable(self):
        self.assertIsNone(read_tablet(Image.new("RGB", (960, 540))))
