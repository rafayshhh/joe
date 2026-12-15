import unittest
from pathlib import Path

from joe.avatar.speech import REST, Samples, Timeline


class TimelineTests(unittest.TestCase):
    def test_buffer_pause_seek_cancel(self):
        line = Timeline(
            Path("fixture.wav"), 500, 3, ((0, 21), (120, 7), (240, 21), (400, 0))
        )
        self.assertEqual(line.sample(3, 0, "buffering"), REST)
        self.assertEqual(line.sample(3, 30, "playing"), REST)
        self.assertGreater(line.at(110)[1], 0)
        pose = line.sample(3, 130, "playing")
        self.assertGreater(pose[1], 0.9)
        self.assertEqual(line.sample(3, 280, "paused"), pose)
        self.assertEqual(line.sample(3, 250, "playing"), REST)
        self.assertEqual(line.sample(3, 130, "playing"), pose)
        self.assertEqual(line.sample(4, 130, "playing"), REST)
        self.assertEqual(line.sample(3, 500, "ended"), REST)
        self.assertIs(Samples(line, 75).timeline, line)
        line.cancel()
        self.assertEqual(line.sample(3, 130, "playing"), REST)

    def test_invalid_cues(self):
        with self.assertRaises(ValueError):
            Timeline(Path("fixture.wav"), 100, 1, ((180, 21),))
