import math
import unittest

from PIL import Image, ImageDraw

from tasks.field_compass import ALIGNED, CompassReading, compass_plan, read_compass, run_compass


class CompassTest(unittest.TestCase):
    def test_reads_three_clear_axes_and_rejects_an_ambiguous_axis(self):
        image = Image.new("RGB", (960, 540), "#172737")
        draw = ImageDraw.Draw(image)

        def axis(direction, start, end, color):
            angle = math.radians(direction * 60)
            points = [(480 + math.cos(angle) * radius, 234 + math.sin(angle) * radius) for radius in (start, end)]
            draw.line(points, fill=color, width=9)

        axis(5, 36, 67, "#ffaf03")
        axis(0, 83, 110, "#ffaf03")
        axis(3, 128, 151, "#61f2ff")
        for x in (455, 505):
            draw.ellipse((x - 4, 470, x + 4, 478), fill="#ffc36c")
        self.assertEqual(read_compass(image), CompassReading((5, 0, 3), 5))
        axis(1, 36, 67, "#ffaf03")
        self.assertIsNone(read_compass(image))

    def test_learns_linked_rotations_and_reaches_alignment(self):
        rotations = {1: (1, 0, 0), 3: (0, 2, 2), 5: (2, 0, 4)}
        positions = (1, 3, 5)
        reading = CompassReading((0, 1, 5), positions[0])
        seconds = 0.0

        def press(command, expected):
            nonlocal reading
            self.assertEqual(reading, expected)
            if command == "switch":
                index = positions.index(reading.selection)
                reading = CompassReading(reading.rings, positions[(index + 1) % len(positions)])
            else:
                angles = tuple((x + y) % 6 for x, y in zip(reading.rings, rotations[reading.selection]))
                reading = CompassReading(angles, reading.selection)
            return True

        def advance(duration):
            nonlocal seconds
            seconds += duration

        self.assertTrue(run_compass(lambda: reading, press, check=lambda: None, clock=lambda: seconds, sleep=advance))
        self.assertEqual(reading.rings, ALIGNED)
        self.assertIsNone(compass_plan((1, 1, 1), {1: (0, 2, 0)}))

    def test_missing_feedback_sends_no_second_rotation(self):
        reading = CompassReading((1, 3, 2), 4)
        actions = []
        seconds = 0.0

        def sleep(duration):
            nonlocal seconds
            seconds += duration

        self.assertFalse(run_compass(lambda: reading, lambda action, _: actions.append(action) or True,
                                     check=lambda: None, clock=lambda: seconds, sleep=sleep))
        self.assertEqual(actions, ["rotate"])
        self.assertLess(seconds, 5)
