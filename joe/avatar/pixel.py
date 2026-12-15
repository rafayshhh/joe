"""Grid-aligned, layered character. Paint moving features in head coordinates."""

from PyQt6.QtCore import QRect
from PyQt6.QtGui import QColor, QImage, QPainter

from .assets import Portrait
from .motion import Pose

INK = QColor("#100e1c")
IRIS = QColor("#424658")
WHITE = QColor("#fff1d9")
SHADE = QColor("#c1b4ae")
LIP = QColor("#883f43")
CAVITY = QColor("#341623")
TONGUE = QColor("#bc5856")
LIGHT = QColor("#ffbc91")


class PixelSurface:
    def __init__(self, portrait: Portrait):
        self.rig = r = portrait.anchors
        if r["projection"] != "pixel-layers":
            raise ValueError("Expected a pixel atlas")
        self.size = n = r["size"]
        self.body = portrait.image.copy(0, 0, n, n)
        self.head = portrait.image.copy(n, 0, n, n)
        self.scale = (r["eyes"][1][0] - r["eyes"][0][0]) / 20
        self.last_key = self.frame = None

    def render(self, p: Pose, density: int = 1):
        r, n, s = self.rig, self.size, self.scale
        # Move rigid layers on the output grid while preserving original texels.
        d = max(1, min(4, int(density)))
        mx, my = r["mouth"]
        # Quantize once, including the cache key. Never resample previous frames.
        dx = round(d * s * p.yaw * 46)
        dy = round(d * s * (-p.pitch * 43 - p.breath * 0.19))
        shoulder = -round(d * s * p.breath * 0.32)
        drop = round(d * p.jaw * r["jaw_travel"])
        height = round(d * max(p.contact, p.jaw * r["jaw_travel"] * 1.65))
        width = max(
            2 * d, round(d * r["lip_width"] * (1 - 0.48 * p.round + 0.21 * p.spread) / 2)
        )
        smile = round(d * p.smile * 2 * s)
        enamel = max(p.contact, min(1, p.jaw * 2 + p.spread))
        teeth = round(d * enamel * (1 - p.round) * s)
        eyes = tuple(self._eye_pose(p, i, d) for i in range(2))
        tilt = round(d * max(-2, min(2, p.tilt))) / d
        key = d, dx, dy, tilt, shoulder, drop, height, width, smile, teeth, eyes
        if key == self.last_key:
            return QImage(self.frame)
        frame = QImage(n * d, n * d, QImage.Format.Format_ARGB32_Premultiplied)
        frame.fill(0)
        q = QPainter(frame)
        try:
            q.drawImage(QRect(0, shoulder, n * d, n * d), self.body)
            if shoulder < 0:
                q.drawImage(
                    QRect(0, n * d + shoulder, n * d, -shoulder),
                    self.body,
                    QRect(0, n - 1, n, 1),
                )
            q.translate(dx, dy)
            q.scale(d, d)
            if tilt:
                # Grid-aligned steps avoid shimmer between gestures.
                cx, cy = r["nose"]
                q.translate(cx, cy)
                q.rotate(tilt)
                q.translate(-cx, -cy)
            seam = my + 1
            # A fractional jaw offset is an integer number of output pixels.
            q.save()
            q.scale(1 / d, 1 / d)
            q.drawImage(QRect(0, 0, n * d, seam * d), self.head, QRect(0, 0, n, seam))
            if drop:
                q.drawImage(
                    QRect(0, seam * d, n * d, drop), self.head, QRect(0, seam - 1, n, 1)
                )
            q.drawImage(
                QRect(0, seam * d + drop, n * d, (n - seam) * d),
                self.head,
                QRect(0, seam, n, n - seam),
            )
            q.restore()
            for i, eye in enumerate(eyes):
                self._eye(q, i, d, *eye)
            q.translate(mx, my)
            q.scale(1 / d, 1 / d)
            self._lips(q, d, width, height, smile, teeth)
        finally:
            q.end()
        self.last_key, self.frame = key, frame
        return QImage(frame)

    def _eye_pose(self, p, i, d):
        s = self.scale * d
        blink = min(1, p.blink * (1.08 if i else 1))
        openness = round(max(0, 3.1 + p.brow * 1.2) * (1 - blink) * s)
        return (
            round((p.brow * (3 if i else 2) + (2 if i else -2) * p.asymmetry) * s),
            openness,
            round(max(-1.45, min(1.45, p.gaze * 0.31)) * s),
            round(p.gaze_y * s),
        )

    def _eye(self, q, i, d, lift, opening, gaze, vertical):
        x, y = self.rig["eyes"][i]
        w = self.rig["eye_width"] * d
        s = max(1, round(self.scale)) * d
        q.save()
        q.translate(x, y)
        q.scale(1 / d, 1 / d)
        if i:
            q.scale(-1, 1)
            gaze = -gaze
        # Brow and tapered upper lid. Paint the iris only inside the aperture.
        left = -w // 2
        top = -8 * s - lift
        q.fillRect(left - s, top + s, w // 2 + s, 2 * s, INK)
        q.fillRect(left + s, top, w // 2, 2 * s, INK)
        q.fillRect(0, top + s, w // 3 + s, 2 * s, INK)
        q.fillRect(w // 3, top + 2 * s, 2 * s, 2 * s, INK)
        lid = s - opening
        if opening:
            q.setClipRect(left + s, lid, w - 2 * s, opening)
            q.fillRect(left, lid, w, opening, SHADE)
            q.fillRect(left, lid + s, w, opening, WHITE)
            q.fillRect(gaze - 2 * s, -3 * s + vertical, 4 * s, 4 * s, IRIS)
            q.fillRect(gaze - s, -3 * s + vertical, 2 * s, 4 * s, INK)
            q.fillRect(gaze - s if not i else gaze, -s + vertical, s, s, WHITE)
            q.setClipping(False)
        q.fillRect(left, lid - s, w, s, INK)
        q.fillRect(left - s, lid, 2 * s, s, INK)
        q.fillRect(w // 2 - s, lid, s, s, INK)
        q.fillRect(left + 2 * s, 2 * s, w // 2, s, LIP)
        q.restore()

    def _lips(self, q, d, w, h, smile, teeth):
        s = max(1, round(self.scale)) * d
        # Keep the middle columns as chunky as the artwork. Only the outer
        # columns change width as the lips round. The opening moves with the jaw.
        for u in range(0, w, d):
            width = min(d, w - u)
            t = (u + width / 2) / w
            arch = 1 - t * t
            top = -round(smile * t * t) - round(0.22 * h * arch)
            gap = round(h * arch)
            for x in (u, -u - width):
                q.fillRect(x, top - s, width, s, LIP)
                q.fillRect(x, top, width, max(s, gap), CAVITY)
                if gap and t < 0.73 and teeth:
                    color = WHITE if t < 0.45 else SHADE
                    q.fillRect(x, top, width, min(gap, teeth), color)
                if gap >= 3 * s:
                    q.fillRect(x, top + gap - s, width, s, TONGUE)
                if t < 0.6:
                    color = LIGHT if t < 0.33 else LIP
                    q.fillRect(x, top + max(s, gap), width, s, color)
