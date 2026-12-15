"""Render a local sample with the application's SAPI cues and portrait backend."""

import argparse
import math
import subprocess
import sys
from pathlib import Path

import imageio_ffmpeg
from PyQt6.QtGui import QColor, QImage, QPainter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from joe.audio.local_voice import synthesize
from joe.avatar.assets import Portrait
from joe.avatar.motion import Mode, Motion
from joe.avatar.surface import Surface


def render(out, phrase):
    out.mkdir(parents=True, exist_ok=True)
    face = Surface(Portrait.load(ROOT / "assets/portrait"), 360)
    motion = Motion(13)
    motion.mode = Mode.SPEAKING
    wav, samples = synthesize(phrase, 1)
    try:
        line = samples.timeline
        cmd = [
            imageio_ffmpeg.get_ffmpeg_exe(),
            "-v",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgra",
            "-s",
            "360x360",
            "-r",
            "30",
            "-i",
            "-",
            "-i",
            str(wav),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(out / "portrait.mp4"),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as encoder:
            for i in range(math.ceil(line.duration * 0.03) + 30):
                t = i / 30
                if t * 1000 >= line.duration:
                    motion.mode = Mode.LISTENING
                pose = motion.step(t, line.at(t * 1000))
                frame = QImage(360, 360, QImage.Format.Format_RGB32)
                frame.fill(QColor("#201216"))
                painter = QPainter(frame)
                painter.drawImage(0, 0, face.render(pose))
                painter.end()
                encoder.stdin.write(frame.constBits().asstring(frame.sizeInBytes()))
        if encoder.returncode:
            raise RuntimeError("Failed to encode review")
        print(
            "Audio ms",
            line.duration,
            "cue times",
            len(line.times),
            "video frames",
            i + 1,
        )
    finally:
        wav.unlink(missing_ok=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--out", type=Path, default=ROOT / "logs/portrait")
    cli.add_argument("--stdin", action="store_true")
    args = cli.parse_args()
    render(
        args.out,
        sys.stdin.read()
        if args.stdin
        else "Maybe a bishop can protect the blue pawn. Let's look at the board again.",
    )
