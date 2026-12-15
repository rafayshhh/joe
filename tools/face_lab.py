"""Run with Windows PowerShell 5.1 and the project venv. No app configuration is read."""

import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import imageio_ffmpeg
import psutil
from face_rig import Track, render

# Choose before QApplication initializes the multimedia integration. Respect
# explicit backend overrides and leave the desktop application's settings alone.
if sys.platform == "win32":
    os.environ.setdefault("QT_MEDIA_BACKEND", "windows")
from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
from PyQt6.QtWidgets import QApplication, QWidget


def export(folder, out, track):
    out.mkdir(parents=True, exist_ok=True)
    with wave.open(str(folder / "speech.wav")) as audio:
        seconds = audio.getnframes() / audio.getframerate()
    if track.times[-1] > seconds * 1000 + 30:
        raise ValueError("Events exceed audio length")
    stats = []
    for size in (240, 480):
        render(track, 0, size)
        samples = []
        cpu = time.process_time()
        for i in range(600):
            start = time.perf_counter()
            render(track, i * 1000 / 75, size)
            samples.append((time.perf_counter() - start) * 1000)
        stats.append({"size": size, "frames": len(samples), "median_ms": statistics.median(samples),
                          "p95_ms": sorted(samples)[569], "cpu_s": time.process_time() - cpu,
                          "rss_mb": psutil.Process().memory_info().rss / 1048576})
    result = {"seconds": seconds, "events": len(track.times), "render_only": stats}
    print(result, flush=True)
    (out / "metrics.json").write_text(json.dumps(result, indent=2))
    strip = QImage(960, 240, QImage.Format.Format_RGB32)
    p = QPainter(strip)
    def first(code):
        return next((t for t in track.times if track.codes[t] == code), 0)

    for i, ms in enumerate([first(21), first(7), track.blinks[0] * 1000 + 75, first(1)]):
        p.fillRect(i * 240, 0, 240, 240, QColor("#10090b" if i % 2 == 0 else "#f5eeee"))
        p.drawImage(i * 240, 0, render(track, ms, 240))
    p.end()
    if not strip.save(str(out / "poses.png")) or not render(track, first(7)).save(str(out / "alpha.png")):
        raise OSError("Image write failed")
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel", "error", "-y", "-f", "rawvideo",
           "-pix_fmt", "bgra", "-s", "480x480", "-r", "30", "-i", "-",
           "-i", str(folder / "speech.wav"), "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-c:a", "aac", str(out / "sample.mp4")]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder:
        for i in range(math.ceil(seconds * 30)):
            frame = QImage(480, 480, QImage.Format.Format_RGB32)
            frame.fill(QColor("#201216"))
            p = QPainter(frame)
            p.drawImage(0, 0, render(track, i * 1000 / 30, 480))
            p.end()
            encoder.stdin.write(frame.constBits().asstring(frame.sizeInBytes()))
    if encoder.returncode:
        raise RuntimeError("Video encoding failed")


class Preview(QWidget):
    def __init__(self, folder, track):
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(360, 360)
        self.track = track
        self.audio = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio)
        self.player.errorOccurred.connect(lambda _, message: print(message))
        self.player.setSource(QUrl.fromLocalFile(str(folder / "speech.wav")))
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)
        self.started = time.monotonic()
        self.player.play()

    def showEvent(self, event):
        self.timer.start(33)

    def hideEvent(self, event):
        self.timer.stop()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.player.stop()
            self.close()
        if event.key() == Qt.Key.Key_Space:
            if self.player.isPlaying():
                self.player.stop()
                self.update()
            else:
                self.player.setPosition(0)
                self.player.play()

    def paintEvent(self, event):
        listening = not self.player.isPlaying()
        ms = (time.monotonic() - self.started) * 1000 if listening else self.player.position()
        p = QPainter(self)
        p.drawImage(0, 0, render(self.track, ms, self.width(), listening))
        p.end()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--export", type=Path)
    args = parser.parse_args()
    app = QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        subprocess.run(["powershell.exe", "-NoProfile", "-File",
                        str(Path(__file__).with_name("visemes.ps1")), tmp], check=True, timeout=40)
        track = Track.load(folder, seed=13 if args.export else None)
        if args.export:
            export(folder, args.export, track)
        else:
            preview = Preview(folder, track)
            preview.show()
            app.exec()
            preview.player.setSource(QUrl())
