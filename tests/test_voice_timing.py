import subprocess
import unittest
from unittest.mock import patch

import imageio_ffmpeg
import numpy as np

from joe.audio.voice_out import _audio_controls, _edge_audio_envelope
from joe.avatar.speech import REST, Timeline


class TimingTests(unittest.TestCase):
    def test_mp3_without_boundaries(self):
        t = np.arange(4800) / 24000
        tone = (15000 * np.sin(2 * np.pi * 1150 * t)).astype("<i2")
        pad = np.zeros(3600, dtype="<i2")
        clip = np.concatenate([pad, tone, pad]).tobytes()
        encoded = subprocess.run(
            [
                imageio_ffmpeg.get_ffmpeg_exe(),
                "-v",
                "error",
                "-f",
                "s16le",
                "-ar",
                "24000",
                "-ac",
                "1",
                "-i",
                "pipe:0",
                "-f",
                "mp3",
                "pipe:1",
            ],
            input=clip,
            capture_output=True,
            check=True,
            timeout=15,
        )
        frames = _edge_audio_envelope(encoded.stdout, 75)
        self.assertGreater(len(frames), 30)
        self.assertEqual(_audio_controls(frames, 0), REST)
        self.assertTrue(
            any(_audio_controls(frames, i)[2] > 0.3 for i in range(len(frames)))
        )
        self.assertEqual(_audio_controls(frames, len(frames) - 1), REST)

    def test_decoder_unavailable(self):
        with patch("imageio_ffmpeg.get_ffmpeg_exe", side_effect=OSError("missing")):
            self.assertEqual(_edge_audio_envelope(b"mp3", 75), [])

    def test_filter_respects_silence_and_stops(self):
        frames = [(0.9, "wide"), (0.9, "o"), (0.9, "wide"), (0.04, "closed")]
        jaw, rounded, spread, _ = _audio_controls(frames, 1)
        self.assertGreater(jaw, 0.65)
        self.assertGreater(rounded, 0.25)
        self.assertGreater(spread, 0.2)
        self.assertEqual(_audio_controls(frames, 3), REST)
        line = Timeline(
            None, 500, 3, ((0, 0), (100, 1), (230, 21), (300, 18), (400, 0))
        )
        self.assertEqual(line.at(99), REST)
        self.assertLess(line.at(105)[0], 0.1)
        self.assertGreater(line.at(145)[0], 0.8)
        self.assertEqual(line.at(230), REST)
        self.assertEqual(line.at(300)[3], 1)
        self.assertEqual(line.at(400), REST)
