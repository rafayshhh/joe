# Joe · Windows desktop companion

Joe brings a voice interface, local history and desktop actions into a draggable Qt window. The current Windows development build includes an animated pixel character, optional speech services and a separate timing lab. Start with the [installation guide](SETUP_GUIDE.md).

[Pixel character and rig](assets/pixel/README.md) · [Alternative portrait](assets/portrait/README.md)

## First launch on Windows

Follow the [setup guide](SETUP_GUIDE.md) to create a Python 3.12 virtual environment and install dependencies. Review the microphone and provider settings before enabling online services. Once setup is complete, run the command below from the repository root.

```powershell
.\.venv\Scripts\python.exe main.py
```

1. Open the tray menu and confirm that the dashboard opens.
2. In **Hologram Studio**, preview an expression with offline Windows speech to check animation and playback separately from cloud chat.
3. To try dictation, focus a blank document first. Review the text there before using dictation in another application.

Restart Joe after changing audio or provider settings. For a problem with voice input, check the selected microphone before adjusting the wake phrase or noise reduction.

## Using Joe

- Say **Joe** or **Hey Joe**, or press F9 or Ctrl+Space. Use the tray for chat and settings.
- Scroll over the portrait to resize it. Drag to reposition. Click to interrupt speech. With voice interruption enabled, “stop” or “Joe stop” can interrupt while speaking. Wake and stop use separate cooldowns. Joe keeps about a quarter second of recent audio in memory to catch soft starts. The buffer clears on pause, mode changes and stream reconnection. A spoken reply containing “stop” can suppress voice interruption during playback to limit self-echo. Click Joe in that case. Headphones help reduce false triggers.
- Ask to open the dashboard, check system specs, or find a file. Hardware details depend on available Windows sensors.
- Say “Joe, write for me” with an editor focused. Use “stop writing” to finish. Dictation uses Unicode keyboard events. Some applications reject simulated input.
- Browser automation opens a separate Chromium window and reuses its tab. Avoid unsaved work in that tab. Quit Joe to close the automation session.

## Hologram Studio

Open **Dashboard → Hologram Studio**. Choose an expression under the preview. Test a phrase with offline Windows speech or choose Edge to send the sample online. Preview playback stops when you leave the tab. Save to desktop applies the character, size, opacity, motion, lip sync and performance preferences. Drag Joe to reposition him. The preview reports Qt paint events and smoothed paint cost. Actual display refresh depends on your hardware.

## Face and voice

Joe uses an original transparent pixel character by default. The head, shoulders, eyes, brows, jaw and lips respond to attention and playback. Use 240 or 360 px for integer scaling at 100% display scale. Movement is stepped at this resolution, with small head shifts, tilts up to two degrees and horizontal and vertical glances. Head, jaw and eye movement use finer steps at larger display scales. Listening nods vary in timing and depth. Speaking gestures follow phrase openings, and glances settle back toward the viewer. Set `hologram.avatar` to `portrait` in config.json for the alternate renderer.

The [original texture and calibration](assets/portrait/README.md) drive a shallow facial surface with gaze, breathing, blinking and speech controls. This frontal prototype has limited head rotation and approximate eyelid and lip motion. The mouth interior is procedural. Set the JOE_RENDERER environment variable to legacy for the fallback renderer. Old portrait packs are optional and excluded from this distribution.

Edge Ryan is the default online voice. Select **sapi** in Settings and restart for local English synthesis with timed visemes from a compatible Windows desktop voice. English vowel glides change shape within a timed cue. Edge uses approximate spelling cues within provider word timestamps when available. Spelling can differ from pronunciation. If word cues are missing, Joe tries local FFmpeg decoding for the first three minutes of each Edge segment. This fallback and Gemini speech use approximate audio analysis with short smoothing and immediate closure on silence. Neither provides phoneme alignment here. Gemini speech requires separate cloud access. If online synthesis fails before playback, Joe tries local SAPI. A gap between arriving audio segments keeps the turn open. Interruption discards queued audio. If playback stops advancing for ten seconds outside an intentional pause, Joe cancels the utterance and signals a playback failure.

Generate an offline review clip with `.\.venv\Scripts\python.exe tools\portrait_review.py`. The file is written to logs/portrait/portrait.mp4. Use --stdin to supply a sentence through standard input. The older [face timing lab](FACE_LAB.md) remains available for comparison.

## Architecture and limitations

[main.py](main.py) starts the [Qt application](joe/app.py). The [runner](joe/core/runner.py) connects the [brain](joe/core/brain.py) to the [action registry](joe/actions/__init__.py). The [voice worker](joe/audio/voice_out.py) sends playback-driven controls to the [portrait compositor](joe/avatar/widget.py).

Conversation providers include Gemini, OpenAI, Anthropic, Groq, NVIDIA, OpenRouter and local Ollama. Configure the model for your selected provider. Availability and pricing vary. Cross-provider text retries require an explicit fallback list. Image input currently requires Gemini.

File inspection supports hashes, signatures, entropy, timestamps and local reports. Recompute hashes for files larger than 16 MiB if inspected with earlier builds. Forensic reports can contain private data. File conversion and organization can change files. Use copies for testing.

Metadata removal writes a new numbered `_clean` copy alongside the original. Joe checks supported tags and image dimensions, PDF page counts or audio duration before saving. Photos are re-encoded with orientation applied. Multi-frame images and encrypted PDFs are rejected. PDF checks cover document info and catalog XMP. Rewriting breaks digital signatures. Embedded objects, visible content, annotations, artwork and format-specific fields may still identify you. Review the copy before sharing.

## Verification

Run `.\.venv\Scripts\python.exe tools\check_offline.py` for unit tests. It blocks common Python network calls and disables dotenv loading. It does not isolate native OS operations. Device, cloud and real-world desktop behavior require separate testing.
