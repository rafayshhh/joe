"""Run unit tests without loading personal provider credentials or connecting via Python sockets."""

import os
import subprocess
import sys
import unittest
from pathlib import Path


def deny_network(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
        raise OSError("Network disabled during unit tests")


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    sys.path.insert(0, str(root))
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    for name in list(os.environ):
        if "API_KEY" in name or name in {"OLLAMA_BASE_URL", "GOOGLE_APPLICATION_CREDENTIALS"}:
            del os.environ[name]
    if len(sys.argv) == 1:
        # Isolate the event-loop suite from queued callbacks left by widget tests.
        codes = [subprocess.run([sys.executable, __file__, group], check=False).returncode
                 for group in ("core", "qt", "portrait")]
        sys.exit(int(any(codes)))
    sys.addaudithook(deny_network)
    suite = unittest.TestSuite()
    for path in sorted(Path("tests").glob("test_*.py")):
        group = {"test_qt_ui_and_voice.py": "qt", "test_portrait_window.py": "portrait"}.get(path.name, "core")
        if group == sys.argv[1]:
            suite.addTests(unittest.defaultTestLoader.discover("tests", pattern=path.name))
    sys.exit(not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful())
