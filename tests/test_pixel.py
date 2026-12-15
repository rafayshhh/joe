import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from joe.avatar.assets import Portrait
from joe.avatar.motion import Pose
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
