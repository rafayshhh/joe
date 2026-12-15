import unittest

import numpy as np

from joe.voice.noise import reduce_noise


class NoiseReductionTests(unittest.TestCase):
    def test_steady_hum_and_quiet_speech_band(self):
        for rate in (16000, 44100, 48000):
            t = np.arange(rate + 71) / rate
            room = 500 * np.sin(2 * np.pi * 120 * t)
            speech = (t > 0.6) * 1250 * np.sin(2 * np.pi * 950 * t)
            audio = (room + speech).astype(np.int16)
            clean = reduce_noise(audio, rate, int(rate * 0.55))
            self.assertEqual(clean.shape, audio.shape)
            self.assertEqual(clean.dtype, np.int16)
            self.assertLess(clean[rate // 8 : rate // 2].std(), 0.25 * room.std())
            voiced = slice(round(rate * 0.65), rate)
            residual = clean[voiced] - speech[voiced]
            self.assertLess(residual.std(), 0.25 * room.std())

    def test_no_profile_or_speech_at_start_is_unchanged(self):
        audio = np.full(16000, -12000, dtype=np.int16)
        self.assertIs(reduce_noise(audio, 16000, 2000), audio)
        audio[:8000] = 0
        self.assertIs(reduce_noise(audio, 16000, 8000), audio)

    def test_extreme_levels_do_not_wrap(self):
        rng = np.random.default_rng(12)
        audio = rng.integers(-100, 100, 16003, dtype=np.int16)
        audio[9999:10001] = [-32768, 32767]
        clean = reduce_noise(audio, 16000, 8600)
        self.assertLess(clean[9999], -30000)
        self.assertGreater(clean[10000], 30000)
