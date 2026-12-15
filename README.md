# Joe · Windows desktop companion

This branch still runs the **Ana** application. Use its existing launcher and wake word. The separate [Joe face timing lab](FACE_LAB.md) demonstrates offline speech animation with an original diagnostic rig.

## Getting started

Follow the [Windows installation guide](SETUP_GUIDE.md). Press F9 to speak, try “Open dashboard” and check the selected input device if recognition fails. Close the application from the tray. Review actions before executing them, especially those involving files, the screen or external services.

## What the application includes

- A draggable Qt overlay, chat interface, dashboard and local history.
- Voice input, speech playback, dictation and an offline command parser.
- Application launching, media commands, browser automation, file organization and undo support for selected operations.
- Hardware information and forensic inspection tools. Missing sensors or permissions can limit results. Metadata removal and file conversion can write files.

## Architecture and privacy

[main.py](main.py) starts [the application](ana/app.py). Qt signals connect the overlay and voice listeners to the [command runner](ana/core/runner.py). The [brain](ana/core/brain.py) selects a conversational response or a registered [action](ana/actions/__init__.py). Speech synthesis drives an audio-reactive overlay.

Provider requests may include conversation context, audio or screen content. Model access, pricing and quotas depend on the provider. Review fallback settings before adding keys. Logs and history can contain sensitive text. Keep them private. A missing key file does not guarantee offline operation.
