# Windows installation

1. Install [Python 3.12 for Windows](https://www.python.org/downloads/windows/) with the Python launcher. Open PowerShell in the extracted project directory.
2. Create the virtual environment and install packages as a standard user.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip check
```

3. If you use browser automation, install its browser with `.\.venv\Scripts\python.exe -m playwright install chromium`.
4. Review config.json and .env.example. Put only approved service credentials in a private .env file. Check cloud speech, transcript logging and fallback choices before speaking. Model downloads and some services require internet access.
5. Start with `.\.venv\Scripts\python.exe main.py` or double-click **4_run_ana.bat**. Use F9 for push-to-talk. Grant microphone permission only for voice use. Screen capture and clipboard operations can expose private data.

If startup fails, inspect logs locally. Remove private information before sharing diagnostics. For a separate local rendering test, see the [face timing lab](FACE_LAB.md).
