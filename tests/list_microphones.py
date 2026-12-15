"""List the microphones Joe can use and write them into config.json.

    .\\.venv\\Scripts\\python.exe tests\\list_microphones.py

The names land in config.json under voice._available_input_devices purely as a
reference list. To pick one, set voice.input_device to its index number or to
any part of its name.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from joe.core.config import CONFIG_FILENAME, PROJECT_ROOT, load_config
from joe.voice.speech import list_input_devices


def main() -> int:
    config = load_config()
    devices = list_input_devices()

    if not devices:
        print("No microphones found. Joe will fall back to the typed command box.")
        entries = ["none detected - plug in a microphone and run this again"]
    else:
        print(f"{len(devices)} microphone(s) found:\n")
        for device in devices:
            print(f"  {device.describe()}  {device.channels}ch @ {device.sample_rate} Hz")
        entries = [f"{d.index}: {d.name} ({d.host_api})" for d in devices]
        print(f"\nCurrent setting: voice.input_device = {config.voice.input_device!r}")
        print("Set it to an index number or part of a name, or leave null for the Windows default.")

    path = PROJECT_ROOT / CONFIG_FILENAME
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("voice", {})["_available_input_devices"] = entries
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"\nUpdated {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
