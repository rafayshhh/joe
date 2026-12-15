import unittest

from tools.face_rig import Track, render, target


class FaceTrackTests(unittest.TestCase):
    def test_closure_rounding_and_silence(self):
        track = Track([(0, 21), (110, 7), (210, 0)])
        self.assertEqual(track.mouth(0), target(0))
        self.assertLess(0, track.mouth(95)[1])
        self.assertEqual(track.mouth(110)[1], 1)
        self.assertEqual(track.mouth(210), target(0))
        self.assertEqual(track.mouth(999), target(0))

    def test_alpha_blink_and_interrupt(self):
        track = Track([(0, 2)], seed=13)
        self.assertEqual(track.blink(track.blinks[0] + 0.075), 1)
        image = render(track, 0)
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(image.pixelColor(160, 100).alpha(), 255)
        self.assertEqual(render(track, 0, listening=True), render(Track([(0, 0)]), 0, listening=True))
