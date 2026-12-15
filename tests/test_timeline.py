import unittest
from pathlib import Path

from joe.avatar.speech import REST, Samples, Timeline
from joe.avatar.words import word_samples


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

    def test_word_estimates(self):
        line = word_samples(
            [
                (0.1, 0.3, "moon"),
                (0.6, 0.4, "five"),
                (1.2, 0.2, "باب"),
                (1.4, 0.08, "पी"),
            ],
            75,
        ).timeline
        self.assertTrue(line.estimated)
        self.assertEqual(line.at(100), REST)
        self.assertGreater(line.at(204)[1], 0.8)
        self.assertEqual(line.at(598), REST)
        self.assertEqual(line.at(600)[3], 1)
        self.assertEqual(line.at(1200), REST)
        self.assertEqual(line.at(1400), REST)
        self.assertEqual(line.at(1480), REST)

    def test_invalid_cues(self):
        with self.assertRaises(ValueError):
            Timeline(Path("fixture.wav"), 100, 1, ((180, 21),))
