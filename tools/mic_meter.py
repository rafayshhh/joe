"""Show the microphone level for 10 seconds.

    .\\.venv\\Scripts\\python.exe tools\\mic_meter.py

Uses audio.input_device from config.json. null is the Windows default.
Stay quiet for the first second so the noise floor is real, then speak.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from joe.core.config import load_config
from joe.voice.speech import (
    describe_input,
    list_input_devices,
    resolve_device,
    sounddevice,
)

SECONDS = 10
RATE = 16000
BLOCK = 1600  # 0.1 second


def _levels(frame: np.ndarray) -> tuple[float, float]:
    samples = np.abs(frame.astype(np.float32) / 32768.0)
    if samples.size == 0:
        return 0.0, 0.0
    peak = float(np.max(samples))
    rms = float(np.sqrt(np.mean(np.square(samples))))
    return peak, rms


def _bar(peak: float) -> str:
    width = 40
    filled = max(0, min(width, int(peak * width / 0.3)))
    return "#" * filled + "-" * (width - filled)


def main() -> int:
    config = load_config()
    devices = list_input_devices()
    print("Input devices:")
    if not devices:
        print("  none")
        return 1
    for device in devices:
        print(f"  {device.describe()}  {device.channels}ch @ {device.sample_rate} Hz")

    chosen = config.audio.input_device
    index = resolve_device(chosen)
    name, _shown = describe_input(index)
    print(f"\nUsing {name!r} (config audio.input_device={chosen!r})")
    print("Quiet for the first second, then speak or whisper.\n")

    sd = sounddevice()
    peaks: list[float] = []
    rms_values: list[float] = []
    started = time.monotonic()
    with sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=BLOCK, device=index) as stream:
        while time.monotonic() - started < SECONDS:
            frame, _overflow = stream.read(BLOCK)
            peak, rms = _levels(frame.reshape(-1))
            peaks.append(peak)
            rms_values.append(rms)
            elapsed = time.monotonic() - started
            print(f"\r{elapsed:4.1f}s  peak {peak:.4f}  rms {rms:.4f}  [{_bar(peak)}]", end="", flush=True)

    first_second = max(1, int(RATE / BLOCK))
    noise = float(np.mean(rms_values[:first_second])) if rms_values else 0.0
    loudest = max(peaks) if peaks else 0.0
    print("\n")
    print(f"Noise floor (first second RMS): {noise:.4f}")
    print(f"Loudest peak:                   {loudest:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
