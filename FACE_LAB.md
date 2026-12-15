# Joe face timing lab

This Windows experiment uses an original stylized head to check timing, jaw and eyelid movement and alpha compositing. It runs separately from the desktop companion. It reads no application keys and uses no portrait files.

With the project requirements installed, Windows PowerShell 5.1 and a US English desktop voice, run from the repository root in PowerShell.

```powershell
.\.venv\Scripts\python.exe tools\face_lab.py
```

Space interrupts speech and returns to listening. Press Space again for replay or Esc to close. Synthesis runs locally before the window opens. Policy restrictions or a voice without viseme events can prevent startup.

The lab selects Qt's Windows media backend by default. The default FFmpeg backend reported playback with a stationary clock during an offscreen trial. An explicit QT_MEDIA_BACKEND setting takes precedence. If speech stalls, check the selected audio device and backend.

For a repeatable render without speaker playback, choose an empty output directory. Reusing the directory replaces the generated files.

```powershell
.\.venv\Scripts\python.exe tools\face_lab.py --export logs\face-review
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_face_track.py
```

Inspect sample.mp4 with sound, poses.png on alternating backgrounds and alpha.png over your desktop. Metrics report offscreen render time, process CPU seconds and resident memory at two sizes. These exclude synthesis, encoding and desktop presentation. They cannot establish delivered FPS, perceptual sync or realism.

System.Speech produces a 16 kHz mono WAV and timed US English visemes. The rig interpolates jaw, rounding, spread and lip contact ahead of each cue. Playback samples media position. Export samples video time. The two paths share the renderer. Unsupported languages and other voices need separate validation.
