"""Parse example commands and emotional inputs through JoeBrain."""

from __future__ import annotations

import logging
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from joe.core.brain import API_KEY_ENV, JoeBrain
from joe.core.config import load_config

EXAMPLES = [
    "yo joe launch valo for me",
    "play shape of you by ed sheeran",
    "joe, open chrome please",
    "organize my downloads",
    "find file tax return pdf",
    "hey joe, I feel really lonely tonight",
    "google how to center a div",
    "goodnight joe",
]


def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    config = load_config()
    load_dotenv(config.root / ".env")
    brain = JoeBrain(config)

    has_key = bool(os.environ.get(API_KEY_ENV, "").strip())
    print(f"model: {config.llm.model}   timeout: {config.llm.timeout_s}s")
    print(f"{API_KEY_ENV}: {'set' if has_key else 'NOT SET (expect offline fallback)'}\n")

    print(f"{'input':<45} {'action':<15} {'emotion':<12} {'source'}")
    print("-" * 95)
    for text in EXAMPLES:
        started = time.perf_counter()
        resp = brain.respond(text)
        elapsed_ms = (time.perf_counter() - started) * 1000
        print(
            f"{text:<45} {resp.action:<15} {resp.emotion:<12} {resp.source} ({elapsed_ms:.0f}ms)"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
