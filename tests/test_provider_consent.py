import json
import tempfile
import unittest
from pathlib import Path

from joe.core.config import load_config


class ProviderConsentTests(unittest.TestCase):
    def test_cross_provider_fallback_requires_explicit_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for settings, expected in [
                ({}, ()),
                ({"fallback_providers": []}, ()),
                ({"fallback_providers": ["groq", "ollama"]}, ("groq", "ollama")),
            ]:
                (root / "config.json").write_text(json.dumps({"llm": settings}))
                self.assertEqual(load_config(root).llm.fallback_providers, expected)
