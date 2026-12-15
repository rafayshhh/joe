# Install Joe on Windows

Use a standard Windows account and Python 3.12. Open PowerShell in the folder containing main.py.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

For optional browser automation, run `.\.venv\Scripts\python.exe -m playwright install chromium`.

## Before launch

1. Review config.json. To use cloud chat, copy .env.example to .env only if .env does not already exist. Fill in keys for approved services. Keep this file private.
2. Choose a matching provider and model under llm. Leave fallback_providers empty to avoid automatic cross-provider text retries. Do not send credentials to an untrusted compatible endpoint.
3. Check voice and microphone settings. Online recognition and synthesis can send recordings or text to a service. The local wake model may need an initial download. SAPI timing requires Windows PowerShell 5.1, System.Speech and a US English desktop voice with viseme support.
4. Run `.\.venv\Scripts\python.exe main.py` or double-click **4_run_joe.bat**. Open the tray menu for settings. Restart after changing audio or provider settings.

## Recording in a noisy room

Joe measures background levels before amplifying a command. A brief click should leave the recorder waiting for speech. A short buffer keeps the start of your first word. **Reduce steady background noise in commands** is on by default under Dashboard → Settings → Microphone. When at least half a second of audio precedes speech, Joe estimates steady noise locally and reduces it before transcription. This setting applies to recorded commands, including cloud transcription, and leaves the wake detector unchanged. Try turning it off if soft consonants sound clipped. Save and restart Joe after changes. Speaker echo and nearby conversations can still interfere.

## Multilingual voice input

Set **STT Language Hint** in Settings to `auto` or leave it blank for automatic Groq language detection. Use `en`, `ur` or `hi` to request one language. Restart Joe after saving. Joe keeps Urdu and Hindi transcripts in their returned script by default. The optional Roman spelling setting sends those transcripts to Gemini separately when Gemini chat is enabled and selected. This can incur API charges. Ordinary chat may still send messages to your configured provider. The bundled configuration uses an English local fallback model.

## Privacy and troubleshooting

Transcript logging defaults to off. Local history, memory, forensic reports and other diagnostics can still contain sensitive data. Keep logs private. Review operations involving the screen, files or browser before allowing them. Missing credentials alone do not guarantee offline use.

If speech is unavailable, check Windows microphone access and the selected input and output devices. Test with F9. If Joe falls back to another renderer, restore the matching rig.json and PNG in assets/pixel or assets/portrait. JOE_RENDERER accepts pixel, portrait or legacy and overrides the saved avatar. Use the [face lab](FACE_LAB.md) to isolate speech timing problems.

For existing installations, back up .env, config.json and logs before updating. Keep the old database under logs/ana_history.db for the existing history migration. Verify the new archive before removing any backups. See [usage and limitations](README.md).
