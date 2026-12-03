import unittest
from unittest.mock import Mock

from tasks.field_ticker import Ticker, run_ticker


class TickerTest(unittest.TestCase):
    def test_uses_new_gear_as_receipt_before_returning_block(self):
        states = [Ticker("silver", "far"), Ticker("gold", "near"), Ticker("gold", "far"), "field"]
        observe = iter(frame for frame in states for _ in range(2)).__next__
        drag = Mock(return_value=True)
        ticks = iter(range(100))
        self.assertTrue(run_ticker(observe, drag, check=lambda: None, clock=lambda: next(ticks) / 10,
                                   sleep=lambda _: None))
        self.assertEqual([call.args[0] for call in drag.call_args_list], states[:-1])

    def test_unconfirmed_gear_leaves_camera_and_mirror_in_place(self):
        board = Ticker("silver", "far")
        drag = Mock(return_value=True)
        ticks = iter(range(200))
        self.assertFalse(run_ticker(lambda: board, drag, check=lambda: None, clock=lambda: next(ticks) / 10,
                                    sleep=lambda _: None))
        drag.assert_called_once()
