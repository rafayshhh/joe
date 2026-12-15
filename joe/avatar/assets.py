"""Strict, bounded loader for the calibrated frontal surface."""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtGui import QImage, QImageReader


@dataclass(frozen=True)
class Portrait:
    image: QImage
    anchors: dict

    @classmethod
    def load(cls, folder: Path):
        path = folder / "rig.json"
        if path.stat().st_size > 8192:
            raise ValueError("Oversized portrait manifest")
        rig = json.loads(path.read_text("utf8"))
        if (
            not isinstance(rig, dict)
            or type(rig.get("version")) is not int
            or rig["version"] != 1
            or rig.get("projection") != "frontal-relief"
            or rig.get("texture") != "neutral.png"
            or rig.get("size") != 1254
        ):
            raise ValueError("Incompatible portrait rig")
        eyes = rig.get("eyes")
        if not isinstance(eyes, list) or len(eyes) != 2:
            raise ValueError("Missing eye anchors")
        for pair, (x, y) in zip(
            [*eyes, *(rig.get(k) for k in ("nose", "mouth", "chin", "neck"))],
            [(528, 436), (738, 436), (637, 553), (639, 673), (635, 850), (632, 953)],
            strict=True,
        ):
            if (
                not isinstance(pair, list)
                or len(pair) != 2
                or any(type(n) is not int for n in pair)
                or abs(pair[0] - x) > 8
                or abs(pair[1] - y) > 8
            ):
                raise ValueError("Invalid portrait landmarks")
        if type(rig.get("lip_width")) is not int or not 160 <= rig["lip_width"] <= 190:
            raise ValueError("Invalid mouth width")
        texture = folder / "neutral.png"
        if texture.is_symlink() or texture.stat().st_size > 12000000:
            raise ValueError("Unsupported portrait file")
        reader = QImageReader(str(texture))
        if reader.size().width() != 1254 or reader.size().height() != 1254:
            raise ValueError("Wrong texture dimensions")
        if hashlib.sha256(texture.read_bytes()).hexdigest() != rig.get("sha256"):
            raise ValueError("Portrait checksum mismatch")
        image = reader.read()
        if (
            image.isNull()
            or not image.hasAlphaChannel()
            or image.pixelColor(0, 0).alpha()
        ):
            raise ValueError("Expected alpha portrait")
        return cls(image, rig)
