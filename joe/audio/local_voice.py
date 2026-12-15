"""Collect offline audio and timestamped cues without putting speech on the command line."""

import os
import subprocess
import tempfile
import wave
from pathlib import Path

from joe.avatar.speech import Samples, Timeline


def synthesize(text, generation, fps=75):
    script = Path(__file__).resolve().parents[2] / "tools/visemes.ps1"
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-File", str(script), tmp, "-ReadInput"],
            input=text.encode("utf8"),
            capture_output=True,
            timeout=60,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        wav = folder / "speech.wav"
        with wave.open(str(wav)) as audio:
            duration = round(1000 * audio.getnframes() / audio.getframerate())
        cues = tuple(
            tuple(map(int, line.split(",")))
            for line in (folder / "cues.csv").read_text().splitlines()
        )
        with tempfile.NamedTemporaryFile(
            prefix="joe_voice_", suffix=".wav", delete=False
        ) as f:
            dest = Path(f.name)
        try:
            samples = Samples(Timeline(dest, duration, generation, cues), fps)
            os.replace(wav, dest)
            return dest, samples
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
