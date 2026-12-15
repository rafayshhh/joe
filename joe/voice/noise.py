"""Local, per-utterance attenuation of steady microphone noise."""

import numpy as np


def reduce_noise(audio: np.ndarray, rate: int, preroll_samples: int) -> np.ndarray:
    """Preserve mono int16 length. Skip immediate speech without a room sample."""
    if rate < 8000 or min(preroll_samples, audio.size) < rate * 0.5:
        return audio
    # Weighted overlap-add with a square-root Hann analysis/synthesis pair.
    hop = max(1, round(rate * 0.016))
    size = hop * 2
    win = np.hanning(size + 1)[:-1] ** 0.5
    padded = np.pad(audio.astype(float), (hop, hop + (-len(audio) % hop)))
    frames = np.lib.stride_tricks.sliding_window_view(padded, size)[::hop]
    # Estimate the stationary spectrum from the first 320 ms, well before
    # the two frames that triggered capture. Skip digitally silent input.
    if not np.any(frames[1:20]):
        return audio
    spec = np.fft.rfft(frames * win, axis=1)
    power = abs(spec) ** 2
    floor = np.median(power[1:20], axis=0)
    smooth = np.pad(power, ((1, 1), (0, 0)), mode="edge")
    local = (smooth[:-2] + 2 * power + smooth[2:]) * 0.25
    gain = np.maximum(0.1, 1 - 2.1 * floor / np.maximum(local, 1))
    restored = np.fft.irfft(spec * gain, n=size, axis=1) * win
    result = np.zeros_like(padded)
    result[:-hop] += restored[:, :hop].ravel()
    result[hop:] += restored[:, hop:].ravel()
    return np.clip(np.rint(result[hop : hop + len(audio)]), -32768, 32767).astype(
        np.int16
    )
