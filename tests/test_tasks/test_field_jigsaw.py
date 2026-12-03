import unittest
from unittest.mock import Mock

from tasks.field_jigsaw import Jigsaw, run_jigsaw


class JigsawTest(unittest.TestCase):
    def test_resumes_last_piece_and_waits_for_close(self):
        remaining = (False, False, True)
        done = (False, False, False)
        states = [Jigsaw(remaining, remaining, ((0,) * 12,) * 3, 1.6)]
        for value in (51, 76, 102):
            states.append(Jigsaw(done, done, ((0,) * 12, (0,) * 12, (value,) * 12), 1.6))
        states.append("field")
        frame = iter(value for value in states for _ in range(2)).__next__
        ticks = iter(range(100))
        act = Mock(return_value=True)
        self.assertTrue(run_jigsaw(frame, act, check=lambda: None, clock=lambda: next(ticks) / 10,
                                   sleep=lambda _: None))
        self.assertEqual([entry.args[1:] for entry in act.call_args_list],
                         [(2, "drag"), (2, "rotate"), (2, "rotate"), (2, "rotate")])

    def test_closed_before_last_rotation_is_a_failure(self):
        remaining = (False, False, True)
        frame = Jigsaw(remaining, remaining, ((0,) * 12,) * 3, 1.6)
        observe = Mock(side_effect=[frame, frame, *(["field"] * 100)])
        act = Mock(return_value=True)
        ticks = iter(range(100))
        self.assertFalse(run_jigsaw(observe, act, check=lambda: None, clock=lambda: next(ticks) / 10,
                                    sleep=lambda _: None))
        act.assert_called_once()
