"""The Joe hologram window: frameless, transparent, always-on-top, draggable.

Owns the HologramRenderer canvas and satellite windows (SpeechBubble,
DialoguePanel, CommandInput).
"""

from __future__ import annotations

import ctypes
import logging
import os
from dataclasses import replace

from PyQt6.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QCursor, QMouseEvent
from PyQt6.QtWidgets import QApplication, QMenu, QWidget

from joe.avatar.widget import PortraitWidget, create_renderer
from joe.core.autostart import disable as disable_autostart
from joe.core.autostart import enable as enable_autostart
from joe.core.autostart import is_enabled as autostart_enabled
from joe.core.config import Config
from joe.core.state import State
from joe.ui.bubble import SpeechBubble
from joe.ui.command_input import CommandInput
from joe.ui.dialogue import DialoguePanel
from joe.ui.mic_badge import MicOffBadge
from joe.ui.perch import find_active_window_perch

log = logging.getLogger(__name__)


class JoeWindow(QWidget):
    """Renders Joe's procedural hologram and turns user input into wake/command signals."""

    wake_requested = pyqtSignal()
    clicked = pyqtSignal()
    joe_moment_requested = pyqtSignal()
    open_chat_requested = pyqtSignal()
    open_dashboard_requested = pyqtSignal()
    command_entered = pyqtSignal(str)
    sleep_requested = pyqtSignal()
    typing = pyqtSignal()
    clear_memory_requested = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self, config: Config) -> None:
        super().__init__()
        self._config = config
        self._drag_offset: QPoint | None = None
        self._drag_start: QPoint | None = None
        self._last_drag_x: int | None = None
        self._drag_moved = False
        self._user_moved = False
        self._click_through = config.hologram.click_through
        self._exclude_from_capture = config.hologram.exclude_from_capture
        self._compact_mode = config.hologram.compact_mode
        self._tucked = False

        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if config.always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if self._click_through:
            flags |= Qt.WindowType.WindowTransparentForInput
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle("Joe")
        initial_size = int(config.sprite_size * 0.58) if self._compact_mode else config.sprite_size
        self.setFixedSize(initial_size, initial_size)

        self._dictating = False
        self._hologram = create_renderer(config, self)
        self._hologram.set_display_size(initial_size)
        self._hologram.setGeometry(0, 0, initial_size, initial_size)

        self._badge = MicOffBadge(self)
        self._badge.move(initial_size - self._badge.width() - 4, 4)

        self._bubble = SpeechBubble()
        self._dialogue = DialoguePanel(
            width=config.ui.dialogue_width,
            max_height=config.ui.dialogue_max_height,
            reduced_motion=config.ui.reduced_motion,
        )
        self._dialogue.sleep_clicked.connect(self.sleep_requested.emit)

        self._input = CommandInput(
            config.ui.input_width,
            placeholder="talk to Joe, Esc to rest",
        )
        self._input.submitted.connect(self.command_entered.emit)
        self._input.dismissed.connect(self.sleep_requested.emit)
        self._input.typing.connect(self.typing.emit)

        self.setMouseTracking(True)
        self._cursor_timer = QTimer(self)
        self._cursor_timer.setInterval(66)
        self._cursor_timer.timeout.connect(self._poll_cursor)
        if config.hologram.cursor_tracking:
            self._cursor_timer.start()

        self._place_window()
        self.show_state(State.SLEEPING)

    def set_dictating(self, active: bool):
        self._dictating = active
        if active:
            self._input.close_input()

    def show_state(self, state: State) -> None:
        self._hologram.set_state(state)
        self.setToolTip(f"Joe: {state.name.lower()}")

        if state is State.LISTENING:
            self._sync_satellites()
            if not self._dictating:
                self._input.open()
            if self._dialogue.isVisible():
                self._dialogue.set_status("listening")
        else:
            self._input.close_input()
            if state is State.WORKING and self._dialogue.isVisible():
                self._dialogue.set_status("...")
            elif state is State.SPEAKING and self._dialogue.isVisible():
                self._dialogue.set_status("with you")
            elif state is State.SLEEPING:
                self._hologram.set_speaking(False)
                self._dialogue.hide()

    def show_emotion(self, emotion: str) -> None:
        self._hologram.set_emotion(emotion)

    def set_speaking(self, speaking: bool) -> None:
        self._hologram.set_speaking(speaking)

    def set_speech_level(self, level: float) -> None:
        if isinstance(self._hologram, PortraitWidget):
            self._hologram.set_articulation((level, 0., 0., 0.))
        else:
            self._hologram.set_speech_level(level)

    def set_speech_frame(self, level: float, mouth_shape: str) -> None:
        if not isinstance(self._hologram, PortraitWidget):
            self._hologram.set_speech_frame(level, mouth_shape)

    def bind_voice(self, responder):
        if isinstance(self._hologram, PortraitWidget):
            responder.articulation.connect(self._hologram.set_articulation)
        else:
            responder.speech_frame_changed.connect(self.set_speech_frame)

    def trigger_error_glitch(self) -> None:
        self._hologram.trigger_error_glitch()

    def sync_dialogue_progress(self, position_ms: int, duration_ms: int) -> None:
        self._dialogue.sync_audio_progress(position_ms, duration_ms)

    def finish_dialogue_sync(self) -> None:
        self._dialogue.finish_audio_sync()

    def _poll_cursor(self) -> None:
        if not self.isVisible() or not self._config.hologram.cursor_tracking:
            return
        pos = QCursor.pos()
        center = self.frameGeometry().center()
        span = max(120.0, float(self.width()) * 1.8)
        nx = max(-1.0, min(1.0, (pos.x() - center.x()) / span))
        ny = max(-1.0, min(1.0, (pos.y() - center.y()) / span))
        self._hologram.set_cursor_offset(nx, ny)

    def trigger_joe_gesture(self) -> None:
        """Activate Joe's interactive focus hologram gesture."""
        self._hologram.trigger_joe_gesture()

    def set_muted(self, muted: bool) -> None:
        """Show or hide the mic-off badge in Joe's corner."""
        self._badge.setVisible(muted)
        self._badge.raise_()

    def say(self, text: str, duration_ms: int | None = None) -> None:
        """Show a short status message in the floating bubble above Joe."""
        self._sync_satellites()
        self._bubble.say(text, self._config.ui.bubble_ms if duration_ms is None else duration_ms)

    def show_dialogue(
        self,
        text: str,
        *,
        status: str = "PRESENT",
        duration_ms: int | None = None,
        thought: str = "",
        audio_synced: bool = False,
    ) -> None:
        """Display Joe's emotional reply in the cyberpunk dialogue panel."""
        self._sync_satellites()
        rendered = f"({thought})\n{text}" if thought else text
        self._dialogue.show_message(rendered, status=status, duration_ms=duration_ms, audio_synced=audio_synced)

    def set_click_through(self, enabled: bool) -> None:
        self._click_through = bool(enabled)
        self.setWindowFlag(Qt.WindowType.WindowTransparentForInput, self._click_through)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, self._click_through)
        self.show()
        self._apply_win32_flags()

    def set_exclude_from_capture(self, enabled: bool) -> None:
        self._exclude_from_capture = bool(enabled)
        self._apply_win32_flags()

    def apply_display(self, portrait, settings, size):
        self._config = replace(self._config, hologram=settings, sprite_size=size)
        if isinstance(self._hologram, PortraitWidget):
            self._hologram.configure(settings)
            self._hologram.select(portrait)
            if not settings.lip_sync:
                self._hologram.set_speaking(False)
        if settings.cursor_tracking and self.isVisible():
            self._cursor_timer.start()
        else:
            self._cursor_timer.stop()
        self._resize_avatar(size)

    def set_compact_mode(self, compact: bool) -> None:
        self._compact_mode = bool(compact)
        size = int(self._config.sprite_size * 0.58) if self._compact_mode else self._config.sprite_size
        self.setFixedSize(size, size)
        self._hologram.set_display_size(size)
        self._hologram.setGeometry(0, 0, size, size)
        self._badge.move(size - self._badge.width() - 4, 4)
        self._sync_satellites()

    def set_tucked(self, tucked: bool) -> None:
        """Tuck Joe partially below the taskbar edge for extra screen space."""
        self._tucked = bool(tucked)
        screen = self.screen()
        if screen is None:
            return
        full = screen.geometry()
        avail = screen.availableGeometry()
        if self._tucked:
            self.move(self.x(), full.bottom() - int(self.height() * 0.28))
            self.setWindowOpacity(0.45)
        else:
            self.move(self.x(), avail.bottom() - self.height() - 24)
            self.setWindowOpacity(1.0)
        self._sync_satellites()

    def perch_on_active_window(self) -> bool:
        hwnd = int(self.winId()) if self.isVisible() else 0
        screen = self.screen() or QApplication.primaryScreen()
        dpr = screen.devicePixelRatio() if screen is not None else 1.0
        pos = find_active_window_perch(self.width(), exclude_hwnd=hwnd, dpr=dpr)
        if pos is None:
            return False
        self._user_moved = True
        self.move(pos[0], pos[1])
        self._sync_satellites()
        return True

    def _apply_win32_flags(self) -> None:
        if os.name != "nt" or not self.isVisible():
            return
        try:
            from ctypes import wintypes

            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.GetWindowLongW.restype = ctypes.c_long
            user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
            user32.SetWindowLongW.restype = ctypes.c_long
            user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
            gwl_exstyle = -20
            ws_ex_noactivate = 0x08000000
            style = user32.GetWindowLongW(hwnd, gwl_exstyle)
            if not (style & ws_ex_noactivate):
                user32.SetWindowLongW(hwnd, gwl_exstyle, style | ws_ex_noactivate)
            affinity = 0x00000011 if self._exclude_from_capture else 0x00000000
            user32.SetWindowDisplayAffinity(hwnd, affinity)
        except Exception:
            log.debug("Could not apply Win32 hologram window flags")

    def _place_window(self) -> None:
        if self._config.start_position is not None:
            self.move(*self._config.start_position)
            return
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        margin = 24
        self.move(
            area.right() - self.width() - margin,
            area.bottom() - self.height() - margin,
        )

    def _sync_satellites(self) -> None:
        frame = self.frameGeometry()
        self._bubble.set_anchor(QPoint(frame.center().x(), frame.top()))
        self._dialogue.set_anchor(frame)
        self._input.set_anchor(frame)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self._config.start_position is None and not self._user_moved:
            self._place_window()
        if self._config.hologram.cursor_tracking and not self._cursor_timer.isActive():
            self._cursor_timer.start()
        self._apply_win32_flags()
        self._sync_satellites()

    def moveEvent(self, event) -> None:
        super().moveEvent(event)
        self._sync_satellites()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._cursor_timer.stop()
        self._bubble.hide()
        self._dialogue.hide()
        self._input.close_input()

    def closeEvent(self, event) -> None:
        self._cursor_timer.stop()
        self._hologram.shutdown()
        self._bubble.close()
        self._dialogue.close()
        self._input.close()
        super().closeEvent(event)

    def enterEvent(self, event) -> None:
        self._hologram.set_hovered(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hologram.set_hovered(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.globalPosition().toPoint()
            self._drag_offset = pos - self.frameGeometry().topLeft()
            self._drag_start = pos
            self._last_drag_x = pos.x()
            self._drag_moved = False
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            pos = event.globalPosition().toPoint()
            if self._drag_start is not None and (pos - self._drag_start).manhattanLength() >= 5:
                if not self._drag_moved:
                    self._hologram.set_dragging(True)
                self._drag_moved = True
            if self._last_drag_x is not None:
                self._hologram.set_drag_velocity(float(pos.x() - self._last_drag_x))
            self._last_drag_x = pos.x()
            self._user_moved = True
            self.move(pos - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        was_click = (
            event.button() == Qt.MouseButton.LeftButton
            and self._drag_offset is not None
            and not self._drag_moved
        )
        if self._drag_moved:
            self._hologram.set_dragging(False)
        self._drag_offset = None
        self._drag_start = None
        self._last_drag_x = None
        self._drag_moved = False
        if was_click:
            self._hologram.trigger_click_reaction(event.position())
            self.clicked.emit()
        event.accept()

    def wheelEvent(self, event) -> None:
        """Scroll over Joe to smoothly resize the hologram (160px - 420px)."""
        delta = event.angleDelta().y()
        if delta == 0:
            return
        step = 16 if delta > 0 else -16
        new_size = max(160, min(420, self.width() + step))
        if new_size == self.width():
            return
        self._resize_avatar(new_size)
        event.accept()

    def _resize_avatar(self, new_size):
        old_bottom_right = self.frameGeometry().bottomRight()
        self._compact_mode = False
        self.setFixedSize(new_size, new_size)
        self._hologram.set_display_size(new_size)
        self._hologram.setGeometry(0, 0, new_size, new_size)
        self._badge.move(new_size - self._badge.width() - 4, 4)
        new_x = old_bottom_right.x() - new_size + 1
        new_y = old_bottom_right.y() - new_size + 1
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            new_x = max(area.left(), min(new_x, area.right() - new_size + 1))
            new_y = max(area.top(), min(new_y, area.bottom() - new_size + 1))
        self.move(new_x, new_y)
        self._sync_satellites()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.wake_requested.emit()
            event.accept()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space:
            self.wake_requested.emit()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            self.sleep_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.addAction(f'Wake Joe (say "{self._config.assistant_name}")', self.wake_requested.emit)
        menu.addAction("Sleep", self.sleep_requested.emit)
        menu.addSeparator()
        menu.addAction("Open Chat", self.open_chat_requested.emit)
        menu.addAction("Open Dashboard", self.open_dashboard_requested.emit)
        menu.addSeparator()
        compact_act = menu.addAction("Compact hologram")
        compact_act.setCheckable(True)
        compact_act.setChecked(self._compact_mode)
        compact_act.toggled.connect(self.set_compact_mode)
        click_act = menu.addAction("Click-through hologram")
        click_act.setCheckable(True)
        click_act.setChecked(self._click_through)
        click_act.toggled.connect(self.set_click_through)
        menu.addAction("Perch on active window", self.perch_on_active_window)
        menu.addSeparator()
        menu.addAction("Clear Memory", self.clear_memory_requested.emit)
        start_with_windows = menu.addAction("Start with Windows")
        start_with_windows.setCheckable(True)
        start_with_windows.setChecked(autostart_enabled())
        start_with_windows.toggled.connect(self._set_autostart)
        menu.addSeparator()
        menu.addAction("Quit", self.quit_requested.emit)
        menu.exec(event.globalPos())
        menu.deleteLater()

    def _set_autostart(self, enabled: bool) -> None:
        try:
            if enabled:
                enable_autostart()
            else:
                disable_autostart()
        except OSError:
            log.exception("Could not change Start with Windows")
            # Re-sync the checkbox to the actual registry state so it isn't
            # left showing the failed requested value.
            action = self.sender()
            if action is not None:
                action.blockSignals(True)
                action.setChecked(autostart_enabled())
                action.blockSignals(False)
