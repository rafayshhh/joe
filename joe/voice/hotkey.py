"""Global push-to-talk hotkey.

The `keyboard` package installs a system-wide hook and fires its callback on its
own thread, so the press is bounced onto the UI thread before `pressed` goes
out. If the hook cannot be installed, Joe logs it and carries on: double-click
and Space still wake Joe.
"""

from __future__ import annotations

import logging
import threading
import time

from PyQt6.QtCore import QMetaObject, QObject, Qt, pyqtSignal, pyqtSlot

from joe.core.config import Config

log = logging.getLogger(__name__)


class HotkeyListener(QObject):
    """Emits `pressed` when the configured hotkey is hit anywhere in Windows."""

    pressed = pyqtSignal()

    def __init__(
        self,
        config: Config,
        parent: QObject | None = None,
        debounce_s: float = 0.4,
    ) -> None:
        super().__init__(parent)
        self._hotkey = config.voice.hotkey
        self._handles: list[object] = []
        self._debounce_s = max(0.0, debounce_s)
        self._last_press = 0.0
        self._press_lock = threading.Lock()

    @property
    def active(self) -> bool:
        return bool(self._handles)

    def start(self) -> bool:
        if not self._hotkey or self._handles:
            return bool(self._handles)

        keys_to_bind = [self._hotkey]
        if self._hotkey.lower() != "ctrl+space":
            keys_to_bind.append("ctrl+space")

        try:
            import keyboard

            for key in keys_to_bind:
                handle = keyboard.add_hotkey(key, self._on_press)
                self._handles.append(handle)
                log.info("Push-to-talk hotkey %s registered", key.upper())
            return bool(self._handles)
        except Exception:
            # Typically a permissions problem installing the low-level hook.
            log.exception(
                "Could not register the %s hotkey; use double-click or Space to wake Joe",
                self._hotkey.upper(),
            )
            self._handles.clear()
            return False

    def _on_press(self) -> None:
        """Called on a thread owned by the keyboard package, not by Qt.

        invokeMethod is the thread-safe way back into Qt from a foreign thread:
        it queues `_fire` onto the UI thread's event loop.
        """
        now = time.monotonic()
        with self._press_lock:
            if now - self._last_press < self._debounce_s:
                return
            self._last_press = now
        log.info("Hotkey %s pressed", self._hotkey.upper())
        try:
            QMetaObject.invokeMethod(self, "_fire", Qt.ConnectionType.QueuedConnection)
        except RuntimeError:
            return

    @pyqtSlot()
    def _fire(self) -> None:
        self.pressed.emit()

    def stop(self) -> None:
        if not self._handles:
            return
        try:
            import keyboard

            for handle in self._handles:
                try:
                    keyboard.remove_hotkey(handle)
                except KeyError:
                    pass
            keyboard.unhook_all()  # drop the low-level hook too, so exit is clean
            log.info("Hotkey %s released", self._hotkey.upper())
        except Exception:
            log.exception("Could not remove the %s hotkey", self._hotkey)
        finally:
            self._handles.clear()
