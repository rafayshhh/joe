"""Entry point for Joe. All setup lives in joe.app."""

import os
import sys
import traceback
from pathlib import Path

if getattr(sys, "frozen", False):
    ROOT = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
if sys.platform == "win32":
    os.environ.setdefault("QT_MEDIA_BACKEND", "windows")

if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _write_startup_failure(exc: BaseException) -> None:
    """pythonw has no console, so a failed start is recorded in the log file."""
    log_path = ROOT / "logs" / "joe.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write("Startup failed\n")
            traceback.print_exception(type(exc), exc, exc.__traceback__, file=handle)
    except OSError:
        return


if __name__ == "__main__":
    exit_code = 1
    try:
        from joe.core.log import setup_logging

        setup_logging(ROOT / "logs" / "joe.log")
        from joe.core.autostart import disable, enable

        if "--enable-autostart" in sys.argv:
            enable()
            print("Start with Windows enabled")
            exit_code = 0
        elif "--disable-autostart" in sys.argv:
            disable()
            print("Start with Windows disabled")
            exit_code = 0
        else:
            from joe.app import run

            exit_code = run(autostart="--autostart" in sys.argv)
    except SystemExit as exc:
        raise SystemExit(exc.code) from exc
    except Exception as exc:
        _write_startup_failure(exc)
        try:
            import logging

            logging.getLogger("joe").critical("Startup failed", exc_info=True)
            logging.shutdown()
        except Exception:
            pass
        exit_code = 1
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(exit_code)
