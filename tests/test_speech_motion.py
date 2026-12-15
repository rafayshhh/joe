import unittest

from joe.avatar.motion import Mode, Motion
from joe.avatar.speech import REST, target


class SpeechMotionTests(unittest.TestCase):
    def test_vowel_accent_requires_new_phrase(self):
        m = Motion(11)
        m.mode = Mode.SPEAKING
        for i in range(100):
            m.step(i / 30, REST)
        self.assertLess(m.gesture, 0)
        m.step(3.4, target(18))
        self.assertLess(m.gesture, 0)
        m.step(3.5, target(1))
        self.assertEqual(m.gesture, 3.5)
        for i in range(106, 225):
            m.step(i / 30, REST if i % 5 == 0 else target(1))
            if i == 112:
                self.assertGreater(m.pose.brow, 0.2)
        self.assertEqual(m.gesture, 3.5)
        m.step(8.0, REST)
        m.step(8.1, target(1))
        self.assertEqual(m.gesture, 8.1)
        m.mode = Mode.INTERRUPTED
        m.step(8.2, REST)
        self.assertLess(m.gesture, 0)

    def test_gaze_returns_after_glance(self):
        m = Motion(7)
        m.step(0, REST)
        m.aim, m.turn, m.peek_until, m.next_shift = 5, 0.03, 0.6, 5
        for i in range(1, 16):
            m.step(i / 30, REST)
        self.assertGreater(m.pose.gaze, 3)
        for i in range(16, 50):
            m.step(i / 30, REST)
        self.assertAlmostEqual(m.pose.gaze, 0, places=3)
        self.assertLess(abs(m.pose.yaw), 0.01)

    def test_reduced_motion_and_blink(self):
        m = Motion(13)
        m.mode = Mode.SPEAKING
        m.step(1, target(1), True)
        self.assertLess(m.gesture, 0)
        m.next_blink = 2
        m.step(2, REST)
        self.assertEqual(m.step(2.09, REST).blink, m.blink_depth)
        self.assertGreater(m.step(2.15, REST).blink, 0)
        self.assertEqual(m.step(2.3, REST).blink, 0)
