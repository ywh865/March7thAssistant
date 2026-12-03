import unittest
from unittest.mock import Mock

from PIL import Image

from tasks.field_scapegoat import POSITIONS, STEPS, Scapegoat, read_scapegoat, run_scapegoat


class ScapegoatTest(unittest.TestCase):
    def test_reads_each_landing_before_the_next_step(self):
        boards = [Scapegoat(position, min(index, 3), 3 <= index)
                  for index, position in enumerate(POSITIONS)]
        readings = [board for board in boards for _ in range(2)]
        clock = iter(range(100))
        press = Mock(return_value=True)
        self.assertTrue(run_scapegoat(iter(readings).__next__, press, check=lambda: None,
                                      clock=lambda: next(clock) / 10, sleep=lambda _: None))
        self.assertEqual([call.args for call in press.call_args_list], list(zip(boards, STEPS)))

    def test_wrong_position_or_incomplete_recording_stops_input(self):
        start = Scapegoat(POSITIONS[0], 0, False)
        invalid = Scapegoat(POSITIONS[2], 1, False)
        clock = iter(range(100))
        press = Mock(return_value=True)
        readings = iter([start, start, *([invalid] * 100)])
        self.assertFalse(run_scapegoat(readings.__next__, press, check=lambda: None,
                                       clock=lambda: next(clock) / 10, sleep=lambda _: None))
        press.assert_called_once()

    def test_missing_platforms_never_matches(self):
        self.assertIsNone(read_scapegoat(Image.new("RGB", (1920, 1080))))
