"""Orthographic facial relief. Inverse projection is first order for small rotations."""

import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage

from .assets import Portrait
from .motion import Pose


def bell(x, y):
    return np.exp(-x * x - y * y)


class Surface:
    def __init__(self, portrait: Portrait, size: int):
        self.size = size
        rig = portrait.anchors
        image = portrait.image.convertToFormat(
            QImage.Format.Format_RGBA8888_Premultiplied
        )
        if rig["projection"] != "frontal-relief":
            raise ValueError("Expected a relief texture")
        # Work in eye-distance units so that displacement scales with the face.
        unit = 210 / (rig["eyes"][1][0] - rig["eyes"][0][0])
        self.extent = rig["size"] * unit
        self.side = min(rig["size"], size * 3)
        image = image.scaled(
            self.side,
            self.side,
            transformMode=Qt.TransformationMode.SmoothTransformation,
        )
        self.texture = np.frombuffer(
            image.constBits().asstring(image.sizeInBytes()), np.uint32
        )
        y, x = (np.indices((size, size), dtype=np.float32) + 0.5) * (
            self.extent / size
        ) - 0.5 * unit
        self.x, self.y = x, y

        def point(pair):
            return pair[0] * unit, pair[1] * unit

        nx, ny = point(rig["nose"])
        mx, my = point(rig["mouth"])
        cx, cy = point(rig["chin"])
        _, neck = point(rig["neck"])
        self.head = np.clip((neck - y) / (neck - cy), 0, 1)
        # Ellipsoid plus a nose bridge and a forward-projecting muzzle.
        self.depth = 215 * np.sqrt(
            np.maximum(0, 1 - ((x - nx) / 307) ** 2 - ((y - ny + 104) / 450) ** 2)
        )
        self.depth += 92 * bell((x - nx) / 54, (y - ny) / 105) + 48 * bell(
            (x - mx) / 120, (y - my) / 96
        )
        self.mandible = bell((x - cx) / 198, (y - cy + 104) / 150) * np.clip(
            (y - my) / 45, 0, 1
        )
        self.brows = self.eyes = self.lids = 0
        for ex, ey in map(point, rig["eyes"]):
            u, v = (x - ex) / 53, y - ey
            self.brows += bell(u * 0.68, (v + 40) / 21)
            self.eyes += bell(u * 1.4, v / 14)
            # Pull the lid margins together, keeping canthi fixed.
            self.lids += (
                np.clip(1 - u * u, 0, 1)
                * np.exp(-((v / 23) ** 2))
                * np.where(v < 6, -22.0, 15.0).astype("f")
            )
        self.radius = rig["lip_width"] * unit / 2
        self.u = (x - mx) / self.radius
        self.v = y - my + 3 * self.u**2
        self.smile = bell((np.abs(self.u) - 0.94) / 0.45, self.v / 47)
        self.cheeks = bell((np.abs(x - mx) - 135) / 78, (y - my + 82) / 80)
        self.lips = bell(self.u * 0.8, self.v / 51)
        self.lip_dx = (x - mx) * self.lips
        self.top = np.exp(-((self.v / 35) ** 2))
        self.region = np.s_[
            max(0, int((my - 100) * size / self.extent)) : int(
                (my + 100) * size / self.extent
            )
            + 1,
            max(0, int((mx - 1.8 * self.radius) * size / self.extent)) : int(
                (mx + 1.8 * self.radius) * size / self.extent
            )
            + 1,
        ]
        self.breath = 1 + 0.7 * (1 - self.head)

    def render(self, p: Pose):
        # Sample a single identity. Depth controls parallax around the neck pivot.
        x = self.x - p.yaw * self.depth - p.gaze * self.eyes
        y = self.y + p.pitch * self.depth + p.breath * self.breath
        y += p.brow * 9 * self.brows + p.blink * self.lids
        y += p.smile * (10 * self.smile + 4 * self.cheeks)
        y -= 20 * p.jaw * self.mandible
        x += (0.46 * p.round - 0.16 * p.spread) * self.lip_dx
        # Separate the two vermilion surfaces and expose an occluded oral layer.
        idx = self.region
        u = (x[idx] - self.x[idx]) / self.radius + self.u[idx]
        v = y[idx] - self.y[idx] + self.v[idx]
        arch = np.clip(1 - u * u, 0, 1)
        up = 6 * p.jaw * arch
        down = (37 * p.jaw - 3 * p.contact) * arch
        inside = (v > -up) & (v < down)
        y[idx] += np.where(v < 0, up, -down) * self.top[idx]
        # Prefilter once, then gather packed premultiplied texels.
        scale = self.side / self.extent
        base = np.clip(y * scale, 0, self.side - 1).astype("i") * self.side
        base += np.clip(x * scale, 0, self.side - 1).astype("i")
        rgba = self.texture[base].view("uint8").reshape(self.size, self.size, 4)
        if inside.any():
            patch = rgba[idx]
            depth = v[inside] + up[inside]
            shade = arch[inside, None]
            teeth = depth < np.minimum(10, 16 * p.jaw + p.contact * 4) * arch[inside]
            tongue = (v[inside] > down[inside] * 0.72) & (p.jaw > 0.45)
            color = np.where(
                teeth[:, None],
                [188, 161, 137],
                np.where(tongue[:, None], [104, 48, 45], [43, 20, 21]),
            )
            patch[inside, :3] = color * (0.42 + 0.58 * shade)
            rgba[idx] = patch
        return QImage(
            rgba.data,
            self.size,
            self.size,
            self.size * 4,
            QImage.Format.Format_RGBA8888_Premultiplied,
        ).copy()
