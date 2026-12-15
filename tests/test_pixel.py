import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from joe.avatar.assets import Portrait
from joe.avatar.motion import Mode, Motion, Pose
from joe.avatar.pixel import PixelSurface
from joe.avatar.speech import target

PACK = Path(__file__).resolve().parents[1] / "assets/pixel"


class PixelTests(unittest.TestCase):
    def test_rig(self):
        rig = Portrait.load(PACK).anchors
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            for change in (
                {"eyes": rig["eyes"][::-1]},
                {"jaw_travel": 99},
                {"eye_width": True},
                {"version": 1},
            ):
                (path / "rig.json").write_text(json.dumps(rig | change))
                with self.assertRaises(ValueError):
                    Portrait.load(path)

    def test_empty_head_or_opaque_backdrop(self):
        from PyQt6.QtCore import QRect
        from PyQt6.QtGui import QColor, QPainter

        pack = Portrait.load(PACK)
        n = pack.anchors["size"]
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / pack.anchors["texture"]
            for cell in (0, 1):
                for color in (0, 0xFF112233):
                    frame = pack.image.copy()
                    painter = QPainter(frame)
                    painter.setCompositionMode(
                        QPainter.CompositionMode.CompositionMode_Source
                    )
                    painter.fillRect(QRect(cell * n, 0, n, n), QColor.fromRgba(color))
                    painter.end()
                    frame.setPixel(cell * n, 0, 0)
                    frame.setPixel(cell * n + n - 1, 0, 0)
                    self.assertTrue(frame.save(str(path)))
                    rig = pack.anchors | {
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest()
                    }
                    (folder / "rig.json").write_text(json.dumps(rig))
                    with self.assertRaisesRegex(ValueError, "visible layer"):
                        Portrait.load(folder)

    def test_attention_and_recovery(self):
        surface = PixelSurface(Portrait.load(PACK))
        motion = Motion(11)
        motion.mode = Mode.THINKING
        for i in range(1, 16):
            pose = motion.step(i / 30, target(0))
        self.assertLess(pose.gaze_y, -0.8)
        self.assertGreater(abs(pose.tilt), 1)
        neutral = surface.render(Pose())
        for angle in (-2, 2):
            turned = surface.render(Pose(tilt=angle))
            self.assertNotEqual(neutral, turned)
            self.assertEqual(turned.copy(0, 96, 120, 24), neutral.copy(0, 96, 120, 24))
        self.assertEqual(
            surface.render(Pose(blink=1, gaze_y=-1)),
            surface.render(Pose(blink=1, gaze_y=1)),
        )
        motion.mode = Mode.LISTENING
        for i in range(16, 40):
            motion.step(i / 30, target(0))
        self.assertAlmostEqual(pose.gaze_y, 0, places=2)
        self.assertAlmostEqual(pose.tilt, 0, places=1)
        motion.mode = Mode.SKEPTICAL
        self.assertEqual(motion.step(1.5, target(0), True).tilt, 0)

    def test_output_grid_motion(self):
        face = PixelSurface(Portrait.load(PACK))
        rest = face.render(Pose(), 3)
        self.assertEqual(rest.width(), 360)
        self.assertEqual(rest.pixelColor(0, 0).alpha(), 0)
        for pose in (Pose(yaw=0.009), Pose(tilt=0.36), Pose(gaze=0.9), Pose(jaw=0.07)):
            moved = face.render(pose, 3)
            self.assertNotEqual(moved, rest)
            self.assertEqual(rest.copy(0, 270, 360, 90), moved.copy(0, 270, 360, 90))
        self.assertEqual(face.render(Pose(), 2).width(), 240)
        self.assertEqual(face.render(Pose(), 100).width(), 480)
        self.assertEqual(face.render(Pose(), 3), rest)

    def test_lip_motion_between_source_pixels(self):
        face = PixelSurface(Portrait.load(PACK))

        def lips(pose):
            return face.render(pose, 3).copy(144, 195, 72, 33)

        # Each pair previously snapped to the same source-pixel shape.
        self.assertNotEqual(lips(Pose(round=0.04)), lips(Pose(round=0.1)))
        self.assertNotEqual(lips(Pose(jaw=0.38)), lips(Pose(jaw=0.44)))
        self.assertNotEqual(lips(Pose(contact=1)), lips(Pose()))
        self.assertEqual(lips(Pose()), lips(Pose(jaw=target(21)[0])))

    def test_no_automatic_nod_on_listening_entry(self):
        motion = Motion(22)
        motion.mode = Mode.LISTENING
        motion.step(0.1, target(0))
        self.assertLess(motion.gesture, 0)
        motion.step(motion.next_nod + 0.01, target(0))
        self.assertGreater(motion.gesture, 1)

    def test_layers(self):
        face = PixelSurface(Portrait.load(PACK))
        rest = face.render(Pose())
        for p in [
            Pose(blink=1),
            Pose(brow=1),
            Pose(gaze=-4),
            Pose(breath=3),
            Pose(yaw=0.03),
        ]:
            frame = face.render(p)
            self.assertNotEqual(rest, frame)
            self.assertEqual(frame.pixelColor(0, 0).alpha(), 0)
            self.assertEqual(frame.pixelColor(60, 119).alpha(), 255)
        self.assertEqual(rest, face.render(Pose()))
        self.assertEqual(rest, face.render(Pose()))
        mouths = []
        for code in (21, 18, 8, 1, 6):
            j, r, s, c = target(code)
            image = face.render(Pose(jaw=j, round=r, spread=s, contact=c))
            patch = image.copy(47, 64, 26, 12)
            self.assertNotIn(patch, mouths)
            mouths.append(patch)
            self.assertEqual(image.copy(0, 0, 120, 62), rest.copy(0, 0, 120, 62))
            self.assertEqual(image.copy(0, 90, 120, 30), rest.copy(0, 90, 120, 30))
