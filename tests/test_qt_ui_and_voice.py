"""Offline Qt regression tests for StateMachine, HologramRenderer, DialoguePanel, OrganizePreview, and Voice."""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from joe.actions.organize_files import FileMove, MovePlan
from joe.audio.sounds import ensure_default_chime
from joe.core.config import Config, SttSettings, Timeouts, VoiceSettings
from joe.core.state import State, StateMachine
from joe.ui.bubble import SpeechBubble
from joe.ui.dialogue import DialoguePanel
from joe.ui.hologram import HologramMood, HologramRenderer
from joe.ui.organize_preview import OrganizePreviewWindow
from joe.ui.results import FileResultsWindow
from joe.voice.hotkey import HotkeyListener
from joe.voice.listener import VoiceListener
from joe.voice.wake_listener import WakeWordListener

_APP: QApplication | None = None


def _ensure_qapp() -> QApplication:
    global _APP
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        _APP = QApplication([])
        app = _APP
    return app


class StateMachineTests(unittest.TestCase):
    def test_waking_hold_watchdog_and_speaking_multi_turn(self) -> None:
        app = _ensure_qapp()
        machine = StateMachine(
            Timeouts(waking_ms=20, listening_ms=500, chat_listening_ms=900, done_ms=50),
            max_waking_hold_ms=60,
        )
        machine.wake()
        self.assertEqual(machine.state, State.WAKING)
        machine.hold_waking(True)

        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and machine.state is State.WAKING:
            app.processEvents()
            time.sleep(0.01)

        self.assertEqual(machine.state, State.LISTENING)
        machine.heard_command("I feel lonely")
        self.assertEqual(machine.state, State.WORKING)

        machine.begin_speaking(keep_listening=True)
        self.assertEqual(machine.state, State.SPEAKING)
        self.assertTrue(machine.in_conversation)
        self.assertEqual(machine.listening_timeout_ms(), 900)

        machine.finish_speaking()
        self.assertEqual(machine.state, State.LISTENING)

        machine.sleep()
        self.assertEqual(machine.state, State.SLEEPING)
        self.assertFalse(machine.in_conversation)
        QCoreApplication.processEvents()

    def test_wake_ignores_active_states_and_wakes_from_done(self) -> None:
        _ensure_qapp()
        machine = StateMachine(
            Timeouts(waking_ms=200, listening_ms=500, chat_listening_ms=900, done_ms=200),
            max_speaking_hold_ms=80,
        )
        machine.wake()
        self.assertEqual(machine.state, State.WAKING)
        # Repeated wake() while WAKING or LISTENING should be a quiet no-op
        with self.assertNoLogs("joe.core.state", level="WARNING"):
            machine.wake()
            machine._transition(State.LISTENING)
            machine.wake()
            self.assertEqual(machine.state, State.LISTENING)

        machine.heard_command("hi")
        machine.begin_speaking(keep_listening=False)
        machine.extend_speaking()
        self.assertEqual(machine.state, State.SPEAKING)
        machine.finish_speaking()
        self.assertEqual(machine.state, State.DONE)

        # Waking from DONE should transition cleanly through SLEEPING -> WAKING
        machine.wake()
        self.assertEqual(machine.state, State.WAKING)
        QCoreApplication.processEvents()

    def test_hotkey_listener_debounces_key_repeats(self) -> None:
        app = _ensure_qapp()
        listener = HotkeyListener(Config(), debounce_s=0.3)
        hits: list[int] = []
        listener.pressed.connect(lambda: hits.append(1))
        listener._on_press()
        listener._on_press()
        listener._on_press()
        app.processEvents()
        self.assertEqual(len(hits), 1)


class VoiceAndAudioQtTests(unittest.TestCase):
    def test_chime_generation_creates_valid_wav(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            chime = Path(tmp) / "holo_chime.wav"
            ensure_default_chime(chime)
            self.assertTrue(chime.is_file())
            self.assertGreater(chime.stat().st_size, 1000)

    def test_voice_listener_per_job_cancel_isolation(self) -> None:
        _ensure_qapp()
        listener = VoiceListener(Config(voice=VoiceSettings(enabled=True)))
        listener._available = True
        listener._engine.transcriber._model = object()

        first_entered = threading.Event()
        release_first = threading.Event()
        second_entered = threading.Event()
        seen_calls: list[str] = []

        def fake_record(cancelled=None):
            if not first_entered.is_set():
                first_entered.set()
                release_first.wait(timeout=2.0)
                seen_calls.append(f"first_cancelled={cancelled()}")
                return
            seen_calls.append(f"second_cancelled={cancelled()}")
            second_entered.set()

        listener._engine.recorder.record = fake_record
        listener.start_capture()
        self.assertTrue(first_entered.wait(timeout=2.0))

        listener.start_capture()
        release_first.set()
        self.assertTrue(second_entered.wait(timeout=2.0))
        listener.shutdown(timeout_ms=2000)

        self.assertIn("first_cancelled=True", seen_calls)
        self.assertIn("second_cancelled=False", seen_calls)

    def test_cancel_after_worker_completion_drops_queued_events(self) -> None:
        app = _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Config(root=Path(tmp), voice=VoiceSettings(enabled=True), stt=SttSettings(provider="groq"))
            listener = VoiceListener(cfg)
            listener._available = True
            received = []
            listener.speech_started.connect(lambda: received.append("speech"))
            listener.speech_level.connect(received.append)
            listener.transcribing.connect(lambda: received.append("transcribing"))
            listener.recognized.connect(received.append)
            listener.failed.connect(received.append)

            def record(**callbacks):
                callbacks["on_speech_started"]()
                callbacks["on_level"](0.5)
                return object()

            listener._engine.recorder.record = record
            listener._engine.prepare = mock.Mock(side_effect=AssertionError("unexpected model load"))
            listener._groq.transcribe = mock.Mock(return_value=mock.Mock(text="open dashboard"))
            try:
                listener.preload()
                listener.start_capture()
                self.assertTrue(listener._pool.waitForDone(3000))
                listener.cancel()
                app.processEvents()
                self.assertEqual(received, [])
                listener._before_record = lambda: False
                listener.start_capture()
                self.assertTrue(listener._pool.waitForDone(3000))
                listener._before_record = None
                listener.start_capture()
                self.assertTrue(listener._pool.waitForDone(3000))
                app.processEvents()
                self.assertEqual(received, ["speech", 0.5, "transcribing", "open dashboard"])
                self.assertEqual(listener._groq.transcribe.call_count, 2)
                listener._engine.prepare.assert_not_called()
            finally:
                listener.shutdown()

    def test_wake_listener_wait_until_paused_and_no_mic_guard(self) -> None:
        _ensure_qapp()
        wake = WakeWordListener(Config())
        self.assertTrue(wake.wait_until_paused(0.01))
        wake._no_mic = True
        wake.resume()
        self.assertFalse(wake.running)

    def test_hotkey_listener_registers_primary_and_ctrl_space(self) -> None:
        _ensure_qapp()
        hk = HotkeyListener(Config())
        added: list[str] = []
        removed: list[object] = []
        fake_kb = mock.Mock()
        fake_kb.add_hotkey.side_effect = lambda key, _cb: (added.append(key), f"h:{key}")[1]
        fake_kb.remove_hotkey.side_effect = removed.append
        with mock.patch.dict(sys.modules, {"keyboard": fake_kb}):
            self.assertTrue(hk.start())
            self.assertTrue(hk.active)
            self.assertEqual(added, ["f9", "ctrl+space"])
            hk.stop()
            self.assertFalse(hk.active)
            self.assertEqual(removed, ["h:f9", "h:ctrl+space"])


class UiTests(unittest.TestCase):
    def test_hologram_renderer_emotion_and_dialogue_panel(self) -> None:
        _ensure_qapp()
        cfg = Config()
        renderer = HologramRenderer(cfg)
        renderer.set_state(State.WAKING)
        self.assertEqual(renderer._mood, HologramMood.WAKING)
        renderer.set_emotion("error")
        self.assertGreater(renderer._error_glitch_ticks, 0)

        panel = DialoguePanel()
        panel.show_message("You look lonely... I can fix that.", status="PRESENT")
        self.assertTrue(panel.isVisible())
        self.assertFalse(panel._scroll.viewport().autoFillBackground())
        self.assertIn("transparent", panel._scroll.viewport().styleSheet())
        panel.hide()

    def test_speech_bubble_clamped_to_screen(self) -> None:
        _ensure_qapp()
        bubble = SpeechBubble()
        bubble.say("Hello Joe", 1000)
        bubble.set_anchor(bubble.screen().availableGeometry().topLeft())
        bubble._reposition()
        area = bubble.screen().availableGeometry()
        self.assertGreaterEqual(bubble.x(), area.left())
        self.assertGreaterEqual(bubble.y(), area.top())

    def test_organize_preview_and_results_missing_file(self) -> None:
        _ensure_qapp()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "note.txt"
            src.write_text("hi", encoding="utf-8")
            plan = MovePlan(
                root=root,
                moves=[FileMove(src, root / "Documents" / "note.txt", "Documents")],
                summary={"Documents": 1},
            )
            preview = OrganizePreviewWindow(root / "history.json")
            preview.show_plan(plan, preview.geometry())
            self.assertEqual(preview._list.count(), 1)
            preview._on_apply()
            self.assertTrue((root / "Documents" / "note.txt").is_file())

            win = FileResultsWindow()
            missing = root / "gone.txt"
            win.show_results("Found", [missing], win.geometry())
            item = win._list.item(0)
            with mock.patch("joe.ui.results.os.startfile") as startfile_mock:
                win._list.itemDoubleClicked.emit(item)
                win._list.itemActivated.emit(item)
            startfile_mock.assert_not_called()
            self.assertIn("File missing", win._title.text())

    def test_state_machine_interrupt_and_interactive_hologram_gesture(self) -> None:
        _ensure_qapp()
        cfg = Config()
        sm = StateMachine(cfg.timeouts)
        sm.wake()
        sm._transition(State.LISTENING)
        sm.heard_command("tell me something")
        sm.begin_speaking(keep_listening=False)
        self.assertEqual(sm.state, State.SPEAKING)
        self.assertTrue(sm.interrupt_speaking())
        self.assertEqual(sm.state, State.LISTENING)
        self.assertTrue(sm.in_conversation)

        renderer = HologramRenderer(cfg)
        renderer.set_hovered(True)
        self.assertTrue(renderer._hovered)
        renderer.trigger_joe_gesture()
        self.assertGreater(renderer._click_pulse, 0.5)

    def test_wake_buffers_soft_onset_only_for_current_stream_and_mode(self) -> None:
        import numpy as np

        _ensure_qapp()
        heard = []
        detector = mock.Mock(sample_rate=16000, frame_samples=512)

        def decode(frame):
            heard.append(int(frame[0]))
            return False

        detector.process.side_effect = decode
        wake = WakeWordListener(Config(), detector=detector)
        stream = mock.Mock()
        reads = iter([11, 12, "change", 14, 2000, "reopen", *range(21, 32), 2000, 0])

        def read(_n):
            event = next(reads)
            if event == "change":
                wake.set_barge_in(True)
                event = 13
            if event == "reopen":
                raise OSError("device disconnected")
            if event == 0:
                wake._stop.set()
            return np.full(512, event, dtype=np.int16), False

        stream.read.side_effect = read
        wake._active.set()
        wake._capture_samples = 512
        wake._capture_rate = 16000
        wake._gain.apply = lambda x: (x, mock.Mock(rms_after=x[0] / 32768))
        with (
            mock.patch("joe.voice.wake_listener.sounddevice", return_value=mock.Mock(PortAudioError=OSError)),
            mock.patch.object(wake, "_open_stream", return_value=stream),
            mock.patch("joe.voice.wake_listener._reset_portaudio"),
            mock.patch("joe.voice.wake_listener.time.sleep"),
        ):
            wake._loop()
        self.assertEqual(heard, [14, 2000, *range(24, 32), 2000, 0])
        self.assertEqual(detector.reset.call_count, 3)

    def test_wake_listener_recovers_from_portaudio_error_and_feeds_silence_tail(self) -> None:
        import numpy as np

        from joe.voice.wakeword import WakeWordDetector

        _ensure_qapp()

        class _FakePortAudioError(Exception):
            pass

        class _FakeDetector(WakeWordDetector):
            def __init__(self) -> None:
                self.frames = 0

            @property
            def sample_rate(self) -> int:
                return 16000

            @property
            def frame_samples(self) -> int:
                return 512

            def prepare(self) -> None:
                pass

            def process(self, frame: np.ndarray) -> bool:
                self.frames += 1
                # Fire on the trailing quiet frame (2nd frame)
                return self.frames >= 2

        detector = _FakeDetector()
        wake = WakeWordListener(Config(), detector=detector)
        fired: list[bool] = []
        wake.detected.connect(lambda: fired.append(True))

        loud = np.ones((512, 1), dtype=np.int16) * 2000
        quiet = np.zeros((512, 1), dtype=np.int16)
        reads = [_FakePortAudioError("MME error 6"), (loud, False), (quiet, False)]

        class _FakeStream:
            def start(self) -> None:
                pass

            def stop(self) -> None:
                pass

            def close(self) -> None:
                pass

            def read(self, _n: int):
                if reads:
                    item = reads.pop(0)
                    if isinstance(item, Exception):
                        raise item
                    return item
                wake._stop.set()
                return (quiet, False)

        fake_sd = mock.Mock()
        fake_sd.PortAudioError = _FakePortAudioError
        fake_sd.InputStream.return_value = _FakeStream()
        fake_sd.query_devices.return_value = [
            {"name": "Internal Mic", "max_input_channels": 2, "default_samplerate": 16000, "hostapi": 0}
        ]
        fake_sd.query_hostapis.return_value = {"name": "MME"}

        with (
            mock.patch("joe.voice.wake_listener.sounddevice", return_value=fake_sd),
            mock.patch("joe.voice.wake_listener.resolve_device", return_value=None),
            mock.patch("joe.voice.wake_listener.open_rate_for_device", return_value=16000),
            mock.patch("joe.voice.wake_listener.time.sleep"),
        ):
            wake._active.set()
            wake._loop()

        fake_sd._terminate.assert_called()
        fake_sd._initialize.assert_called()
        self.assertGreaterEqual(detector.frames, 2)

    def test_ink_overlay_window_modes_and_voice_generation_guard(self) -> None:
        from joe.audio.voice_out import VoiceResponder
        from joe.ui.ink_overlay import InkOverlay
        from joe.ui.window import JoeWindow

        _ensure_qapp()
        cfg = Config()
        win = JoeWindow(cfg)
        win.set_compact_mode(True)
        self.assertLess(win.width(), cfg.sprite_size)
        win.set_compact_mode(False)
        self.assertEqual(win.width(), cfg.sprite_size)

        ink = InkOverlay()
        ink.show_shapes([{"type": "arrow", "x1": 0.2, "y1": 0.2, "x2": 0.5, "y2": 0.5}], duration_ms=500)
        self.assertTrue(ink.isVisible())
        ink.clear()
        self.assertFalse(ink.isVisible())

        tts = VoiceResponder(cfg)
        tts._current_text = "I am right here with you tonight."
        self.assertEqual(tts.estimated_heard_text(), "")  # Still buffering
        gen_before = tts._speech_generation
        tts.stop()
        self.assertGreater(tts._speech_generation, gen_before)

    def test_discard_queued_wakes_and_allow_immediate_stop(self):
        from joe.voice.wake_listener import WakeWordListener

        app = _ensure_qapp()
        wake = WakeWordListener(Config())
        wake._active.set()  # No capture thread or microphone.
        events = []
        wake.detected.connect(lambda: events.append("wake"))
        wake.barge_in_detected.connect(lambda: events.append("stop"))
        wake._detection.emit(wake._epoch, False)
        wake.pause()
        wake._active.set()
        app.processEvents()
        self.assertEqual(events, [])
        wake._detection.emit(wake._epoch, False)
        wake._detection.emit(wake._epoch, False)
        app.processEvents()
        self.assertEqual(events, ["wake"])
        wake.set_barge_in(True)
        wake._detection.emit(wake._epoch, True)
        app.processEvents()
        self.assertEqual(events, ["wake", "stop"])
        wake.stop()

    def test_wakeword_stop_only_accepted_in_barge_in_mode(self) -> None:
        from joe.core.config import Config, VoiceSettings, WakeWordSettings
        from joe.voice.wake_listener import WakeWordListener
        from joe.voice.wakeword import VoskWakeWordDetector

        detector = VoskWakeWordDetector(WakeWordSettings(), VoiceSettings())
        self.assertFalse(detector._accepts("stop"))
        self.assertFalse(detector._accepts("joe stop"))
        self.assertTrue(detector._accepts("joe"))

        listener = WakeWordListener(Config(), detector=detector)
        listener.set_barge_in(True)
        self.assertFalse(detector._accepts("joe"))
        self.assertFalse(detector._accepts("hey joe"))
        self.assertTrue(detector._accepts("stop"))
        self.assertTrue(detector._accepts("joe stop"))
        listener.set_barge_in(False)
        self.assertFalse(detector._accepts("stop"))


if __name__ == "__main__":
    unittest.main()
