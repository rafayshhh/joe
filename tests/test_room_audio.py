import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from joe.core.config import AudioSettings, VoiceSettings
from joe.voice import speech
from joe.voice.gain import ActivityGate


class RoomAudioTests(unittest.TestCase):
    def record(self, levels):
        samples = np.arange(512)
        stream = Mock()
        # Steady low-frequency fan with a fluctuating narrow speech band.
        fan = 190 * np.sin(2 * np.pi * 4 * samples / 512)
        voice = np.sin(2 * np.pi * 21 * samples / 512)
        frames = iter(levels)

        def read(n):
            self.assertEqual(n, 512)
            return (fan + next(frames) * voice).astype(np.int16), False

        stream.read.side_effect = read
        devices = SimpleNamespace(InputStream=Mock(return_value=stream))
        started = Mock()
        recorder = speech.Recorder(
            VoiceSettings(speech_start_timeout_s=1.0, max_record_s=4),
            AudioSettings(silence_end_seconds=0.64),
        )
        with (
            patch.object(speech, "sounddevice", return_value=devices),
            patch.object(speech, "resolve_device", return_value=None),
            patch.object(speech, "open_rate_for_device", return_value=16000),
            patch.object(speech, "describe_input", return_value=("fixture", 0)),
        ):
            clip = recorder.record(on_speech_started=started)
        stream.close.assert_called_once()
        return clip, started, stream.read.call_count

    def test_fan_and_isolated_click_never_start(self):
        clip, started, count = self.record([0] * 14 + [12000] + [0] * 100)
        self.assertIsNone(clip)
        started.assert_not_called()
        self.assertEqual(count, 31)

    def test_fan_below_speech_and_mid_sentence_pause(self):
        levels = [0] * 20 + [1400] * 9 + [0] * 15 + [900] * 10
        clip, started, count = self.record(levels + [0] * 100)
        started.assert_called_once()
        self.assertEqual(count, len(levels) + 20)
        self.assertGreater(len(clip), 34 * 512)
        self.assertLess(len(clip), count * 512)

    def test_preserve_first_syllable(self):
        clip, started, count = self.record([2700, 0, 0, 1600, 1600] + [950] * 8 + [0] * 100)
        started.assert_called_once()
        self.assertGreater(np.max(clip[:512]), 2600)
        self.assertEqual(count, 33)

    def test_quiet_voice_and_manual_gain_cap(self):
        for gain, expected in [(1, False), (20, True)]:
            gate = ActivityGate(AudioSettings(max_gain=gain))
            for rms in [0.0001] * 12 + [0.0008] * 2:
                active = gate.update(rms, False)
            self.assertEqual(active, expected)
