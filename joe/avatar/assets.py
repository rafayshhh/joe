"""Bounded square rigs. All anchors use cell pixels, in viewer order."""

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QBuffer, QIODevice, QSize
from PyQt6.QtGui import QImage, QImageReader


def _validate(rig):
    if not isinstance(rig, dict) or type(rig.get("version")) is not int:
        raise ValueError("Missing rig version")
    version, projection = rig["version"], rig.get("projection")
    pixel = projection == "pixel-layers"
    if not (
        version == 1
        and projection == "frontal-relief"
        or version == 2
        and projection in ("frontal-relief", "pixel-layers")
    ):
        raise ValueError("Unsupported rig")
    size = rig.get("size")
    if type(size) is not int or not 64 <= size <= (512 if pixel else 2048):
        raise ValueError("Invalid cell size")
    name = rig.get("texture")
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}\.png", name)
        or Path(name).is_reserved()
    ):
        raise ValueError("Expected local PNG name")
    eyes = rig.get("eyes")
    if not isinstance(eyes, list) or len(eyes) != 2:
        raise ValueError("Missing eyes")
    for pair in [*eyes, *(rig.get(key) for key in ("nose", "mouth", "chin", "neck"))]:
        if (
            not isinstance(pair, list)
            or len(pair) != 2
            or any(type(n) is not int or not 0 <= n < size for n in pair)
        ):
            raise ValueError("Invalid landmark")
    (lx, ly), (rx, ry) = eyes
    mx, my = rig["mouth"]
    nx, ny = rig["nose"]
    width = rig.get("lip_width")
    if not (
        size * 0.09 <= rx - lx <= size * 0.42
        and abs(ly - ry) < (rx - lx) * 0.3
        and lx < nx < rx
        and lx < mx < rx
        and max(ly, ry) < ny < my < rig["chin"][1] < rig["neck"][1]
        and type(width) is int
        and 4 <= width <= min(size * 0.36, 2 * mx, 2 * (size - mx))
    ):
        raise ValueError("Invalid facial proportions")
    if pixel:
        for key, limit in (
            ("eye_width", rx - lx - 2),
            ("jaw_travel", rig["neck"][1] - rig["chin"][1]),
        ):
            val = rig.get(key)
            if type(val) is not int or not 1 <= val <= limit:
                raise ValueError("Invalid " + key)
    return QSize(size * (2 if pixel else 1), size)


@dataclass(frozen=True)
class Portrait:
    image: QImage
    anchors: dict

    @classmethod
    def load(cls, folder: Path):
        path = folder / "rig.json"
        if path.is_symlink() or path.stat().st_size > 8192:
            raise ValueError("Unsupported manifest")
        try:
            rig = json.loads(path.read_text("utf8"))
        except RecursionError as exc:
            raise ValueError("Manifest nested too deeply") from exc
        expected = _validate(rig)
        texture = folder / rig["texture"]
        if texture.is_symlink() or texture.stat().st_size > 12_000_000:
            raise ValueError("Unsupported portrait file")
        data = texture.read_bytes()
        if hashlib.sha256(data).hexdigest() != rig.get("sha256"):
            raise ValueError("Portrait checksum mismatch")
        buffer = QBuffer()
        buffer.setData(data)
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buffer, b"png")
        reader.setAutoDetectImageFormat(False)
        if reader.size() != expected:
            raise ValueError("Wrong texture dimensions")
        image = reader.read()
        if image.isNull() or not image.hasAlphaChannel():
            raise ValueError("Expected alpha portrait")
        # Validate each cell separately. An RGBA file may still be empty
        # or contain a solid backdrop with just two transparent corners.
        mask = image.convertToFormat(QImage.Format.Format_Alpha8)
        alpha = np.frombuffer(mask.constBits().asstring(mask.sizeInBytes()), np.uint8)
        alpha = alpha.reshape(mask.height(), mask.bytesPerLine())
        n = rig["size"]
        for x in range(0, expected.width(), n):
            cell = alpha[:, x : x + n]
            if not cell.any() or np.count_nonzero(cell == 0) < n * n // 100:
                raise ValueError("Expected visible layer with transparent surround")
            if cell[0, 0] or cell[0, -1]:
                raise ValueError("Expected transparent surround")
        return cls(image, rig)
