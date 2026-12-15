"""Check the Joe command and brain pipeline without opening the hologram window.

    .\\.venv\\Scripts\\python.exe -m joe.tools.selftest
"""

from __future__ import annotations

import os
import sys
import time

from dotenv import load_dotenv

from joe.core.brain import API_KEY_ENV, GEMINI_MIN_DEADLINE_MS, JoeBrain
from joe.core.config import load_config
from joe.core.log import setup_logging
from joe.core.parser import parse as keyword_parse
from joe.voice.speech import VadSegmenter, list_input_devices, sounddevice

SAMPLES = (
    ("open chrome", "open_app", "chrome"),
    ("play shape of you", "play_song", "shape of you"),
    ("organize my downloads", "organize_files", "downloads"),
)


def _api_key() -> tuple[bool, str]:
    key = os.environ.get(API_KEY_ENV, "").strip()
    if not key:
        return False, f"{API_KEY_ENV} is not set"
    return True, f"{API_KEY_ENV} is set ({len(key)} characters)"


def _gemini_reachable(config) -> tuple[bool, str]:
    key = os.environ.get(API_KEY_ENV, "").strip()
    if not key:
        return False, f"skipped, {API_KEY_ENV} is not set"
    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=key)
        response = client.models.generate_content(
            model=config.llm.model,
            contents='Reply with {"ok": true}',
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0,
                http_options=types.HttpOptions(
                    timeout=max(config.llm.timeout_ms, GEMINI_MIN_DEADLINE_MS)
                ),
            ),
        )
        text = (response.text or "").strip()
        if not text:
            return False, f"model {config.llm.model} returned an empty response"
        return True, f"model {config.llm.model} replied {text[:80]!r}"
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"


def _sample(brain: JoeBrain, text: str, action: str, target: str) -> tuple[bool, str]:
    resp = brain.respond(text)
    ok = resp.action == action and resp.argument.strip().lower() == target.strip().lower()
    return ok, f"{resp.action}({resp.argument!r}) via {resp.source}"


def _keyword(text: str, action: str, target: str) -> tuple[bool, str]:
    command = keyword_parse(text)
    if command is None:
        return False, "no match"
    ok = command.action == action and command.argument == target
    return ok, f"{command.action}({command.argument!r})"


def _microphone(seconds: float = 3.0) -> tuple[bool, str]:
    devices = list_input_devices()
    if not devices:
        return False, "no input devices"
    sd = sounddevice()
    rate = 16000
    block = 512
    levels: list[float] = []
    try:
        info = sd.query_devices(kind="input")
        name = str(info["name"]).strip()
        with sd.InputStream(samplerate=rate, channels=1, dtype="int16", blocksize=block) as stream:
            deadline = time.monotonic() + seconds
            while time.monotonic() < deadline:
                frame, _overflow = stream.read(block)
                levels.append(VadSegmenter.rms(frame.reshape(-1)))
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"

    peak = max(levels) if levels else 0.0
    mean = sum(levels) / len(levels) if levels else 0.0
    detail = f"device={name!r} peak={peak:.4f} mean={mean:.4f} over {seconds:.0f}s"
    if peak <= 0.0:
        return False, detail + " (no signal)"
    return True, detail


def main() -> int:
    config = load_config()
    load_dotenv(config.root / ".env")
    setup_logging(config.log_path)
    brain = JoeBrain(config)
    checks = [
        _report("API key present", _api_key()),
        _report("Gemini reachable", _gemini_reachable(config)),
    ]
    for text, action, target in SAMPLES:
        checks.append(_report(f"brain {text!r}", _sample(brain, text, action, target)))
    for text, action, target in SAMPLES:
        checks.append(_report(f"keyword {text!r}", _keyword(text, action, target)))
    checks.append(_report("microphone level", _microphone()))

    passed = sum(checks)
    print(f"\n{passed}/{len(checks)} passed")
    return 0 if all(checks) else 1


def _report(name: str, outcome: tuple[bool, str]) -> bool:
    ok, detail = outcome
    print(f"{'PASS' if ok else 'FAIL'}  {name} — {detail}")
    return ok


if __name__ == "__main__":
    sys.exit(main())
