import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from joe.avatar.assets import Portrait
from joe.avatar.motion import Mode, Motion, Pose
from joe.avatar.surface import Surface

ROOT = Path(__file__).resolve().parents[1] / "assets/portrait"


class PortraitTests(unittest.TestCase):
    def test_invalid_rigs(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with self.assertRaises(OSError):
                Portrait.load(folder)
            manifest = json.loads((ROOT / "rig.json").read_text())
            for change in (
                {"eyes": []},
                {"size": 40},
                {"version": 3},
                {"version": True},
                {"texture": "C:evil.png"},
                {"mouth": None},
                {"texture": "../neutral.png"},
                {"lip_width": 0},
            ):
                (folder / "rig.json").write_text(json.dumps(manifest | change))
                with self.assertRaises(ValueError):
                    Portrait.load(folder)
            (folder / "rig.json").write_text(json.dumps(manifest))
            (folder / "neutral.png").write_bytes(b"broken")
            with self.assertRaises(ValueError):
                Portrait.load(folder)

    def test_scaled_and_repositioned_v2(self):
        old = Portrait.load(ROOT)
        rig = old.anchors | {
            "version": 2,
            "size": 627,
            "texture": "smaller.png",
            "lip_width": 87,
        }

        def shift(pair):
            return [pair[0] // 2, pair[1] // 2 + 65]

        rig["eyes"] = list(map(shift, rig["eyes"]))
        for key in ("mouth", "chin", "neck", "nose"):
            rig[key] = shift(rig[key])
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            texture = folder / rig["texture"]
            self.assertTrue(old.image.scaled(627, 627).save(str(texture)))
            rig["sha256"] = hashlib.sha256(texture.read_bytes()).hexdigest()
            (folder / "rig.json").write_text(json.dumps(rig))
            surface = Surface(Portrait.load(folder), 240)
            self.assertIn(154, range(240)[surface.region[0]])
            self.assertNotEqual(surface.render(Pose()), surface.render(Pose(jaw=0.9)))
            texture.write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "checksum"):
                Portrait.load(folder)

    def test_layer_animation(self):
        surface = Surface(Portrait.load(ROOT), 240)
        neutral = surface.render(Pose())
        self.assertEqual(neutral.pixelColor(0, 0).alpha(), 0)
        for pose in (Pose(blink=1), Pose(jaw=0.7), Pose(yaw=0.02), Pose(gaze=5)):
            self.assertNotEqual(neutral, surface.render(pose))
        motion = Motion(seed=1)
        motion.mode = Mode.LISTENING
        self.assertGreater(motion.step(0.1, (0, 0, 0, 0)).brow, 0)
        self.assertEqual(motion.step(0.2, (0, 0, 0, 0), reduced=True).yaw, 0)
