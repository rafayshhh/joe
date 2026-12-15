"""QApplication setup: wires Joe's hologram, brain, TTS, state machine, voice, and tray."""

from __future__ import annotations

import logging
import random
import threading
from datetime import datetime

from dotenv import load_dotenv
from PyQt6.QtCore import (
    QBuffer,
    QByteArray,
    QIODevice,
    QLockFile,
    QObject,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from joe.actions.clipboard_read import ClipboardPlan
from joe.actions.delete_file import DeletePlan, send_to_recycle_bin
from joe.actions.draw_screen import DrawPlan
from joe.actions.file_ops import CopyPlan, PastePlan
from joe.actions.forensics import HashLookupPlan, execute_hash_lookup
from joe.actions.organize_files import MovePlan
from joe.actions.play_song import update_yt_dlp
from joe.actions.screen_vision import LookoutPlan, VisionPlan
from joe.actions.system_control import RiskyActionPlan, TimerPlan, execute_risky_action
from joe.actions.system_specs import HardwareDialogPlan
from joe.actions.take_screenshot import ScreenshotPlan
from joe.audio.sounds import SoundPlayer
from joe.audio.voice_out import VoiceResponder
from joe.core.autostart import disable as disable_autostart
from joe.core.autostart import enable as enable_autostart
from joe.core.autostart import is_enabled as autostart_enabled
from joe.core.config import Config, load_config
from joe.core.eq import time_bucket
from joe.core.log import setup_logging
from joe.core.lookout import LookoutWatcher
from joe.core.proactive import FocusGuard
from joe.core.runner import CommandRunner, TurnOutcome
from joe.core.state import State, StateMachine
from joe.ui.chat_window import ChatWindow
from joe.ui.dashboard import DashboardWindow
from joe.ui.hardware_dialogs import HardwareDiagnosticDialog
from joe.ui.hologram import make_joe_tray_icon
from joe.ui.ink_overlay import InkOverlay
from joe.ui.onboarding import OnboardingWindow
from joe.ui.organize_preview import OrganizePreviewWindow
from joe.ui.perch import is_fullscreen_app_active
from joe.ui.results import FileResultsWindow
from joe.ui.window import JoeWindow
from joe.voice.dictation import DictationController, paste_text_to_focused_window
from joe.voice.hotkey import HotkeyListener
from joe.voice.listener import LOADING_MESSAGE, VoiceListener
from joe.voice.wake_listener import WakeWordListener

log = logging.getLogger(__name__)

# Quiet gap after audio playback before the microphone reopens.
AUDIO_TAIL_MS = 150

_INTERACTIVE_JOE_LINES: tuple[str, ...] = (
    "Need something, or just checking I'm still paying attention?",
    "I'm watching the system. What are we looking into?",
    "All quiet on the surface. Run a scan or tell me what's on your mind.",
)


def _build_tray(
    config: Config,
    window: JoeWindow,
    machine: StateMachine,
    on_mute_toggled,
    on_sounds_toggled,
    on_tts_toggled,
    on_clear_memory,
    on_update_ytdlp,
    chat=None,
    dashboard=None,
) -> QSystemTrayIcon:
    tray = QSystemTrayIcon(make_joe_tray_icon())
    tray.setToolTip("Joe")

    menu = QMenu()
    menu.addAction(f"Wake Joe ({config.voice.hotkey.upper()})", machine.wake)
    mute = menu.addAction("Mute microphone")
    mute.setCheckable(True)
    mute.toggled.connect(on_mute_toggled)

    tts_action = menu.addAction("Voice replies (TTS)")
    tts_action.setCheckable(True)
    tts_action.setChecked(config.tts.enabled)
    tts_action.toggled.connect(on_tts_toggled)

    chime_action = menu.addAction("Hologram chimes")
    chime_action.setCheckable(True)
    chime_action.setChecked(config.sounds.enabled)
    chime_action.toggled.connect(on_sounds_toggled)

    start_with_windows = menu.addAction("Start with Windows")
    start_with_windows.setCheckable(True)

    def refresh_autostart() -> None:
        start_with_windows.blockSignals(True)
        start_with_windows.setChecked(autostart_enabled())
        start_with_windows.blockSignals(False)

    def on_autostart(checked: bool) -> None:
        try:
            if checked:
                enable_autostart()
            else:
                disable_autostart()
            log.info("Start with Windows %s", "on" if checked else "off")
        except OSError:
            log.exception("Could not change Start with Windows")
            refresh_autostart()

    menu.aboutToShow.connect(refresh_autostart)
    start_with_windows.toggled.connect(on_autostart)
    menu.addSeparator()
    menu.addAction("Clear Memory", on_clear_memory)
    menu.addAction("Update yt-dlp", on_update_ytdlp)
    menu.addAction("Show Joe", window.show)
    menu.addAction("Hide Joe", window.hide)
    click_through_act = menu.addAction("Click-through hologram")
    click_through_act.setCheckable(True)
    click_through_act.setChecked(config.hologram.click_through)
    click_through_act.toggled.connect(window.set_click_through)

    hide_capture_act = menu.addAction("Hide from screen share")
    hide_capture_act.setCheckable(True)
    hide_capture_act.setChecked(config.hologram.exclude_from_capture)
    hide_capture_act.toggled.connect(window.set_exclude_from_capture)

    compact_act = menu.addAction("Compact hologram")
    compact_act.setCheckable(True)
    compact_act.setChecked(config.hologram.compact_mode)
    compact_act.toggled.connect(window.set_compact_mode)

    tuck_act = menu.addAction("Tuck under taskbar")
    tuck_act.setCheckable(True)
    tuck_act.toggled.connect(window.set_tucked)

    menu.addAction("Perch on active window", window.perch_on_active_window)
    if chat is not None:
        menu.addAction(
            "Chat with Joe",
            lambda: (chat.set_anchor(window.frameGeometry()), chat.show()),
        )
    if dashboard is not None:
        menu.addAction("Open Dashboard", dashboard.open_and_refresh)
    menu.addSeparator()
    menu.addAction("Quit", QApplication.quit)
    tray.setContextMenu(menu)
    tray.mute_action = mute
    tray.tts_action = tts_action

    tray.activated.connect(
        lambda reason: window.show()
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick
        else None
    )
    tray.show()
    return tray


def run(autostart: bool = False) -> int:
    config = load_config()
    load_dotenv(config.root / ".env")
    setup_logging(config.log_path)
    log.info("Starting Joe")

    app = QApplication([])
    app.setApplicationName("Joe")
    app.setQuitOnLastWindowClosed(False)

    instance_lock = QLockFile(str(config.log_path.parent / "joe.instance.lock"))
    if not instance_lock.tryLock(0):
        log.info("Joe is already running; this launch is exiting")
        return 0
    app.instance_lock = instance_lock

    machine = StateMachine(config.timeouts, parent=app)
    window = JoeWindow(config)
    chat = ChatWindow(reduced_motion=config.ui.reduced_motion)
    chat.set_tts_enabled(config.tts.enabled)
    runner = CommandRunner(config, parent=app)
    chat.load_history(runner.brain.history_db.recent_chronological(40))
    results = FileResultsWindow()
    organize_preview = OrganizePreviewWindow(config.organize_history_path)
    dashboard = DashboardWindow(
        runner.brain.history_db,
        runner.brain.memory,
        config=config,
        usage_tracker=runner.brain.usage,
    )
    dashboard.studio.applied.connect(window.apply_display)
    app.aboutToQuit.connect(dashboard.studio.shutdown)
    machine.state_changed.connect(lambda state: dashboard.studio.set_busy(state is not State.SLEEPING))
    hw_dialog = HardwareDiagnosticDialog()
    onboarding = OnboardingWindow()
    ink_overlay = InkOverlay()
    lookout_watcher = LookoutWatcher()
    focus_guard = FocusGuard()
    dictation = DictationController(parent=app)
    dictation.state_changed.connect(window.set_dictating)
    fullscreen_hidden = [False]
    services: dict = {}

    def on_state(state: State) -> None:
        """Hand the microphone cleanly between WakeWordListener, VoiceListener, and TTS."""
        voice = services.get("voice")
        wake_word = services.get("wake_word")
        sounds = services.get("sounds")
        tts = services.get("tts")
        if voice is None or wake_word is None or sounds is None:
            return

        # Update chat mic button feedback
        chat.set_mic_active(state is State.LISTENING)
        chat.set_thinking(state is State.WORKING)
        mic_label = "Muted" if wake_word.muted else ("Listening" if state is State.LISTENING else "Ready")
        dashboard.set_runtime_status(state.name, mic_label)

        if state is State.LISTENING:
            wake_word.set_barge_in(False)
            wake_word.pause()
            if tts is not None:
                tts.stop()
            if voice.enabled:
                machine.hold_listening(True)
                voice.start_capture()
            return

        voice.cancel()
        if state is not State.SPEAKING and tts is not None:
            tts.stop()
        if state is State.SPEAKING:
            if config.voice.barge_in_enabled and not sounds.is_playing and not wake_word.muted:
                wake_word.set_barge_in(True)
                wake_word.resume()
            else:
                wake_word.set_barge_in(False)
                wake_word.pause()
            return

        wake_word.set_barge_in(False)
        if (
            state is State.SLEEPING
            and not sounds.is_playing
            and not wake_word.muted
        ):
            wake_word.resume()
        else:
            wake_word.pause()

    def on_audio_cue(state: State) -> None:
        sounds = services.get("sounds")
        if sounds is None:
            return
        if state is State.WAKING:
            machine.hold_waking(True)
            sounds.play_wake()
            _show_wake_presence()
        elif state is State.WORKING:
            sounds.play_task()

    def _show_wake_presence() -> None:
        if machine.in_conversation:
            return
        mem = runner.brain.memory
        loops = mem.open_loops()
        bucket = time_bucket(datetime.now().hour)
        name = mem.user_name()
        prefix = f"Hey {name}" if name else "Hey"
        if loops:
            greeting = f"{prefix}... how did things go with {loops[-1]}?"
        elif bucket == "late_night":
            greeting = f"{prefix}... up late again? Talk to me."
        else:
            return
        window.show_dialogue(greeting, status="with you", duration_ms=config.ui.bubble_ms)

    def resume_wake_word() -> None:
        sounds = services.get("sounds")
        wake_word = services.get("wake_word")
        if sounds is None or wake_word is None:
            return
        if dashboard.studio.current or sounds.is_playing or wake_word.muted:
            return
        if machine.state is State.SPEAKING and config.voice.barge_in_enabled:
            wake_word.set_barge_in(True)
            wake_word.resume()
        elif machine.state is State.SLEEPING:
            wake_word.set_barge_in(False)
            wake_word.resume()

    def on_playing(playing: bool) -> None:
        wake_word = services.get("wake_word")
        if wake_word is None:
            return
        if playing:
            wake_word.pause()
        else:
            QTimer.singleShot(AUDIO_TAIL_MS, resume_wake_word)

    def on_mute_toggled(muted: bool) -> None:
        wake_word = services.get("wake_word")
        sounds = services.get("sounds")
        voice = services.get("voice")
        if wake_word is None or sounds is None or voice is None:
            return
        wake_word.set_muted(muted)
        window.set_muted(muted)
        if muted:
            voice.cancel()
            if machine.state is State.LISTENING:
                machine.hold_listening(False)
            window.say("microphone muted")
        else:
            window.say("microphone on")
            resume_wake_word()

    def on_recognized(text: str) -> None:
        if config.stt.log_transcripts:
            log.info("Heard %r", text)
        else:
            log.info("Heard a command (%d words)", len(text.split()))
        if onboarding.isVisible():
            machine.hold_listening(False)
            machine.sleep()
            onboarding.receive_voice_answer(text)
            return
        if dictation.active:
            consumed = dictation.handle_transcript(text, services.get("voice"))
            if not dictation.active:
                machine.hold_listening(False)
                machine.sleep()
                window.say("Dictation stopped. Check editor focus." if consumed else "Stopped dictation.")
            return
        if organize_preview.isVisible():
            norm_ans = text.strip().lower().strip(".!?")
            if norm_ans in {"yes", "confirm", "apply", "haan", "do it", "go ahead"}:
                machine.hold_listening(False)
                machine.sleep()
                organize_preview._on_apply()
                return
            if norm_ans in {"no", "cancel", "nahi", "stop"}:
                machine.hold_listening(False)
                machine.sleep()
                organize_preview.hide()
                window.say("Organize cancelled.")
                return
        window.say(f'"{text}"')
        chat.append_user(text)
        machine.hold_listening(False)
        machine.heard_command(text)

    def on_voice_failed(message: str) -> None:
        log.info("Voice unavailable: %s", message)
        chat.set_user_speaking(False)
        window.say(message)
        machine.hold_listening(False)

    def on_typed(text: str) -> None:
        voice = services.get("voice")
        tts = services.get("tts")
        if voice is not None:
            voice.cancel()
        if machine.state is State.SPEAKING:
            heard = tts.estimated_heard_text() if tts is not None else ""
            if tts is not None:
                tts.stop()
            runner.brain.memory.mark_interrupted(heard)
        chat.append_user(text)
        machine.submit_text(text)

    def on_chat_entered(text: str) -> None:
        voice = services.get("voice")
        tts = services.get("tts")
        if voice is not None:
            voice.cancel()
        if machine.state is State.SPEAKING:
            heard = tts.estimated_heard_text() if tts is not None else ""
            if tts is not None:
                tts.stop()
            runner.brain.memory.mark_interrupted(heard)
        chat.append_user(text)
        machine.submit_text(text)

    def interrupt_speaking() -> None:
        if machine.state is not State.SPEAKING:
            return
        tts = services.get("tts")
        heard = tts.estimated_heard_text() if tts is not None else ""
        if tts is not None:
            tts.stop()
        runner.brain.memory.mark_interrupted(heard)
        log.info("User interrupted Joe mid-speech (barge-in)")
        machine.interrupt_speaking()

    def trigger_joe_reaction() -> None:
        if machine.state in {State.WORKING, State.SPEAKING}:
            return
        line = random.choice(_INTERACTIVE_JOE_LINES)
        window.trigger_joe_gesture()
        window.show_dialogue(line, status="observing", duration_ms=config.ui.bubble_ms)
        tts = services.get("tts")
        if tts is not None and tts.enabled:
            tts.speak(line, "attentive")

    def on_hologram_clicked() -> None:
        if machine.state is State.SPEAKING:
            interrupt_speaking()
        elif machine.state in {State.SLEEPING, State.DONE}:
            trigger_joe_reaction()
        else:
            window.trigger_joe_gesture()

    def schedule_ambient_joe() -> None:
        return

    def _grab_screen_png_and_thumb() -> tuple[bytes | None, object]:
        import numpy as np

        screen = app.primaryScreen()
        if screen is None:
            return None, None
        pixmap = screen.grabWindow(0)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pixmap.save(buf, "PNG")
        buf.close()
        png_bytes = bytes(ba.data())

        thumb_img = pixmap.toImage().scaled(
            64,
            64,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        ptr = thumb_img.bits()
        if ptr is not None:
            ptr.setsize(thumb_img.sizeInBytes())
            arr = np.frombuffer(ptr, dtype=np.uint8).copy()
        else:
            arr = np.zeros((1,), dtype=np.uint8)
        return png_bytes, arr

    lookout_timer = QTimer(app)
    lookout_timer.setInterval(4000)

    def _on_lookout_tick() -> None:
        if not lookout_watcher.active or machine.state in {State.WORKING, State.SPEAKING}:
            return
        png_bytes, thumb = _grab_screen_png_and_thumb()
        if png_bytes is None or thumb is None:
            return
        if lookout_watcher.should_inspect(thumb):
            runner.submit(
                f'[LOOKOUT CHECK] Watch condition: "{lookout_watcher.condition}". '
                'If the screen clearly meets this condition, reply with a short alert (<14 words); '
                'otherwise return reply "".',
                input_mode="text",
                skip_memory=True,
                image_bytes=png_bytes,
                background=True,
            )

    lookout_timer.timeout.connect(_on_lookout_tick)

    focus_timer = QTimer(app)
    focus_timer.setInterval(15000)

    def _on_focus_tick() -> None:
        if not config.hologram.ambient_joi or machine.state is not State.SLEEPING:
            return
        nudge = focus_guard.poll()
        if nudge:
            window.show_dialogue(nudge, status="with you", duration_ms=config.ui.bubble_ms)
            tts = services.get("tts")
            if tts is not None and tts.enabled:
                tts.speak(nudge, "warm")

    focus_timer.timeout.connect(_on_focus_tick)
    focus_timer.start()

    fullscreen_timer = QTimer(app)
    fullscreen_timer.setInterval(1200)

    def _on_fullscreen_tick() -> None:
        hwnd = int(window.winId()) if window.isVisible() else 0
        fs = is_fullscreen_app_active(exclude_hwnd=hwnd)
        if fs and window.isVisible():
            fullscreen_hidden[0] = True
            window.hide()
        elif not fs and fullscreen_hidden[0]:
            fullscreen_hidden[0] = False
            window.show()

    fullscreen_timer.timeout.connect(_on_fullscreen_tick)
    fullscreen_timer.start()

    def on_clear_memory() -> None:
        runner.brain.memory.clear()
        runner.brain.history_db.clear()
        if dashboard.isVisible():
            dashboard.refresh()
        window.say("Memory cleared")
        log.info("Cleared Joe conversation memory")

    def on_outcome(outcome: TurnOutcome) -> None:
        """Render Joe's emotional reply, hologram pose, TTS voice, and action windows."""
        resp = outcome.response
        act = outcome.action_result

        if outcome.background:
            alert_text = (resp.reply or "").strip()
            if not alert_text or resp.action == "unknown":
                return
            window.show_emotion(resp.emotion)
            chat.append_ana(alert_text, resp.emotion)
            window.show_dialogue(alert_text, status="LOOKOUT", duration_ms=config.ui.bubble_ms)
            tts = services.get("tts")
            if tts is not None and tts.enabled:
                tts.speak(alert_text, resp.emotion)
            return

        window.show_emotion(resp.emotion)
        sounds = services.get("sounds")
        if resp.emotion == "lonely_fix" and sounds is not None:
            sounds.play_lonely_cue()

        if resp.action == "open_dashboard":
            dashboard.open_and_refresh(resp.argument)
        elif dashboard.isVisible():
            dashboard.refresh()

        if act is not None:
            if act.files:
                results.show_results(act.message, act.files, window.frameGeometry())
            if isinstance(act.plan, MovePlan):
                organize_preview.show_plan(act.plan, window.frameGeometry())
            elif isinstance(act.plan, HardwareDialogPlan):
                hw_dialog.show_plan(act.plan)
            elif isinstance(act.plan, TimerPlan):
                timer_ms = max(1000, act.plan.seconds * 1000)
                timer_label = act.plan.label

                def _fire_timer(lbl: str = timer_label) -> None:
                    msg = f"Timer finished: {lbl}"
                    chat.append_ana(msg, "attentive")
                    window.show_dialogue(msg, status="TIMER", duration_ms=8000)
                    tts_obj = services.get("tts")
                    if tts_obj is not None and tts_obj.enabled:
                        tts_obj.speak(msg, "attentive")

                QTimer.singleShot(timer_ms, _fire_timer)
            elif isinstance(act.plan, RiskyActionPlan):
                choice = QMessageBox.question(
                    window,
                    "Confirm System Action",
                    f"Are you sure you want to: {act.plan.label}?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if choice == QMessageBox.StandardButton.Yes:
                    exec_res = execute_risky_action(act.plan)
                    act.ok = exec_res.ok
                    act.message = exec_res.message
                else:
                    act.ok = False
                    act.message = f"Cancelled: {act.plan.label}."
            elif isinstance(act.plan, HashLookupPlan):
                choice = QMessageBox.question(
                    window,
                    "Confirm VirusTotal Hash Lookup",
                    f"Send ONLY the SHA-256 hash (no file upload) to VirusTotal?\n\n{act.plan.label}\n{act.plan.sha256}",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if choice == QMessageBox.StandardButton.Yes:
                    vt_res = execute_hash_lookup(act.plan)
                    act.ok = vt_res.ok
                    act.message = vt_res.message
                else:
                    act.ok = False
                    act.message = "VirusTotal hash lookup cancelled."
            elif isinstance(act.plan, DrawPlan):
                ink_overlay.show_shapes(act.plan.shapes, duration_ms=act.plan.duration_ms)
            elif isinstance(act.plan, CopyPlan):
                cb = app.clipboard()
                if cb is not None:
                    cb.setText(act.plan.text)
            elif isinstance(act.plan, PastePlan):
                if act.plan.text:
                    if not paste_text_to_focused_window(act.plan.text):
                        window.say("Could not enter text. Check editor focus.")
                        return
                else:
                    cb = app.clipboard()
                    cb_text = cb.text() if cb is not None else ""
                    if not cb_text or not paste_text_to_focused_window(cb_text):
                        window.say("Could not enter text. Check clipboard and editor focus.")
                        return
            elif isinstance(act.plan, VisionPlan):
                png_bytes, _thumb = _grab_screen_png_and_thumb()
                if png_bytes:
                    window.show_dialogue("Looking at your screen...", status="...", duration_ms=3000)
                    runner.submit(
                        f"Look at this screenshot and answer: {act.plan.question}",
                        input_mode="text",
                        image_bytes=png_bytes,
                    )
                    return
                act.ok = False
                act.message = "No screen available to capture."
            elif isinstance(act.plan, ClipboardPlan):
                cb = app.clipboard()
                cb_text = cb.text().strip() if cb is not None else ""
                if cb_text:
                    runner.submit(
                        f"{act.plan.instruction}\n\n[CLIPBOARD CONTENT]\n{cb_text[:3000]}",
                        input_mode="text",
                    )
                    return
                act.ok = False
                act.message = "Your clipboard is empty."
            elif isinstance(act.plan, LookoutPlan):
                if act.plan.stop:
                    lookout_watcher.stop()
                    lookout_timer.stop()
                else:
                    lookout_watcher.start(act.plan.condition)
                    lookout_timer.start()
            elif isinstance(act.plan, ScreenshotPlan):
                screen = app.primaryScreen()
                if screen is not None:
                    act.plan.destination.parent.mkdir(parents=True, exist_ok=True)
                    pixmap = screen.grabWindow(0)
                    if pixmap.save(str(act.plan.destination), "PNG"):
                        clipboard = app.clipboard()
                        if clipboard is not None:
                            clipboard.setImage(pixmap.toImage())
                        act.message = f"Screenshot saved to {act.plan.destination.name} and copied to clipboard."
                    else:
                        act.ok = False
                        act.message = "Could not save screenshot."
                else:
                    act.ok = False
                    act.message = "No screen available to capture."
            elif isinstance(act.plan, DeletePlan):
                choice = QMessageBox.question(
                    window,
                    "Confirm Delete",
                    f"Move this file to the Recycle Bin?\n\n{act.plan.target}",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if choice == QMessageBox.StandardButton.Yes:
                    if send_to_recycle_bin(act.plan.target):
                        act.ok = True
                        act.message = f"Moved {act.plan.target.name} to Recycle Bin."
                    else:
                        act.ok = False
                        act.message = f"Could not delete {act.plan.target.name}."
                else:
                    act.ok = False
                    act.message = "Delete cancelled. File kept."
            if resp.action in {"system_status", "system_specs", "storage_health", "temperatures", "read_metadata", "read_file", "forensic_inspect"} and act.ok and act.message:
                display_text = act.message
            else:
                display_text = resp.reply if resp.reply and act.ok else (act.message or resp.reply)
        else:
            display_text = resp.reply

        # Mirror Joe's reply into the chat window
        if display_text:
            chat.append_ana(display_text, resp.emotion)

        if resp.action == "start_dictation":
            dictation.start()
            window.show_dialogue("I'm listening—speak and I'll type for you. Say 'stop writing' when done.", status="DICTATING", duration_ms=5000)
            machine.command_finished(keep_listening=True)
            return

        if resp.action == "stop_dictation":
            dictation.stop()
            window.show_dialogue("Stopped dictation.", status="with you", duration_ms=3000)
            machine.sleep()
            return

        if resp.action == "sleep":
            window.show_dialogue(display_text, status="RESTING", duration_ms=config.ui.bubble_ms)
            tts = services.get("tts")
            if tts is not None and tts.speak(display_text, resp.emotion):
                machine.begin_speaking(keep_listening=False)
            else:
                machine.sleep()
            return

        if act is not None and not act.ok:
            window.trigger_error_glitch()

        if display_text:
            duration = None if resp.keep_listening else config.ui.bubble_ms
            tts = services.get("tts")
            window.show_dialogue(
                display_text,
                status="with you",
                duration_ms=duration,
                thought=resp.thought,
                audio_synced=bool(tts is not None and tts.enabled),
            )

        tts = services.get("tts")
        if tts is not None and display_text and tts.speak(display_text, resp.emotion):
            machine.begin_speaking(keep_listening=resp.keep_listening)
        else:
            machine.command_finished(keep_listening=resp.keep_listening)

    organize_preview.action_completed.connect(
        lambda msg: window.show_dialogue(msg, status="ORGANIZED", duration_ms=config.ui.bubble_ms)
    )

    machine.state_changed.connect(window.show_state)
    machine.state_changed.connect(on_state)
    machine.state_changed.connect(on_audio_cue)
    machine.command_requested.connect(runner.submit)
    runner.completed.connect(on_outcome)

    window.command_entered.connect(on_typed)
    window.typing.connect(lambda: interrupt_speaking() if machine.state is State.SPEAKING else machine.keep_listening())
    window.sleep_requested.connect(ink_overlay.clear)
    window.sleep_requested.connect(machine.sleep)
    window.clear_memory_requested.connect(on_clear_memory)
    window.quit_requested.connect(app.quit)
    window.clicked.connect(on_hologram_clicked)
    window.joe_moment_requested.connect(trigger_joe_reaction)
    window.open_chat_requested.connect(
        lambda: (chat.set_anchor(window.frameGeometry()), chat.show())
    )
    window.open_dashboard_requested.connect(dashboard.open_and_refresh)
    chat.command_entered.connect(on_chat_entered)
    chat.wake_requested.connect(machine.wake)
    dashboard.action_requested.connect(
        lambda act, arg: runner.submit(f"{act.replace('_', ' ')} {arg}".strip(), input_mode="text")
    )

    def start_speech_and_audio() -> None:
        if services.get("ready"):
            return
        wake_word = WakeWordListener(config, parent=app)
        dashboard.studio.audition.connect(
            lambda active: wake_word.pause() if active else QTimer.singleShot(AUDIO_TAIL_MS, resume_wake_word)
        )
        dashboard._mic_test_begin = wake_word.pause
        dashboard._mic_test_wait = lambda: wake_word.wait_until_paused(2.0)
        dashboard._mic_test_end = lambda: (
            wake_word.resume()
            if machine.state is State.SLEEPING and not wake_word.muted
            else None
        )
        voice = VoiceListener(
            config,
            before_record=lambda: wake_word.wait_until_paused(0.5),
            parent=app,
        )
        hotkey = HotkeyListener(config, parent=app)
        sounds = SoundPlayer(config, parent=app)
        tts = VoiceResponder(config, parent=app)
        services.update(
            voice=voice,
            hotkey=hotkey,
            wake_word=wake_word,
            sounds=sounds,
            tts=tts,
            ready=True,
        )

        def on_sounds_toggled(on: bool) -> None:
            sounds.set_muted(not on)
            log.info("Hologram chimes %s", "on" if on else "off")

        def on_tts_toggled(on: bool) -> None:
            tts.set_muted(not on)
            chat.set_tts_enabled(on)
            tray_obj = services.get("tray")
            if tray_obj is not None and hasattr(tray_obj, "tts_action"):
                tray_obj.tts_action.blockSignals(True)
                tray_obj.tts_action.setChecked(on)
                tray_obj.tts_action.blockSignals(False)
            log.info("Voice replies (TTS) %s", "on" if on else "off")

        chat.tts_toggled.connect(on_tts_toggled)

        class _UpdateNotice(QObject):
            finished = pyqtSignal(str)

        notice = _UpdateNotice(app)
        notice.finished.connect(window.say)
        app.ytdlp_notice = notice

        def on_update_ytdlp() -> None:
            window.say("Updating yt-dlp...")

            def work() -> None:
                notice.finished.emit(update_yt_dlp())

            threading.Thread(target=work, name="joe-ytdlp-update", daemon=True).start()

        sounds.wake_finished.connect(
            lambda: QTimer.singleShot(AUDIO_TAIL_MS, lambda: machine.hold_waking(False))
        )
        sounds.playing_changed.connect(on_playing)

        tts.started.connect(lambda: wake_word.pause() if machine.state is not State.SPEAKING else None)
        tts.finished.connect(lambda: tts.after_tail(AUDIO_TAIL_MS, resume_wake_word))
        tts.started.connect(lambda: window.set_speaking(True))
        tts.started.connect(machine.extend_speaking)
        window.bind_voice(tts)
        tts.playback_progress.connect(window.sync_dialogue_progress)
        tts.finished.connect(lambda: window.set_speaking(False))
        tts.finished.connect(window.finish_dialogue_sync)
        tts.failed.connect(lambda _: window.say("Speech unavailable. Check voice settings."))
        tts.finished.connect(lambda: tts.after_tail(AUDIO_TAIL_MS, machine.finish_speaking))

        voice.model_loading.connect(lambda: window.say(LOADING_MESSAGE))
        voice.speech_started.connect(lambda: chat.set_user_speaking(True, 0.25))
        voice.speech_level.connect(lambda lvl: chat.set_user_speaking(True, lvl))
        voice.transcribing.connect(chat.set_user_transcribing)
        voice.recognized.connect(on_recognized)
        voice.failed.connect(on_voice_failed)
        wake_word.detected.connect(machine.wake)
        wake_word.barge_in_detected.connect(
            lambda: interrupt_speaking() if not tts.may_echo_stop() else None
        )
        wake_word.failed.connect(on_voice_failed)
        hotkey.pressed.connect(machine.wake)
        window.wake_requested.connect(machine.wake)
        app.aboutToQuit.connect(voice.cancel)
        app.aboutToQuit.connect(wake_word.pause)
        app.aboutToQuit.connect(tts.stop)

        tray = _build_tray(
            config,
            window,
            machine,
            on_mute_toggled,
            on_sounds_toggled,
            on_tts_toggled,
            on_clear_memory,
            on_update_ytdlp,
            chat=chat,
            dashboard=dashboard,
        )
        services["tray"] = tray
        app.tray = tray

        hotkey.start()
        voice.preload()
        runner.brain.warmup()
        if machine.state is State.SLEEPING and not wake_word.muted and not sounds.is_playing:
            wake_word.resume()
        schedule_ambient_joe()

        def _on_onboard_speak(q: str) -> None:
            window.show_dialogue(q, status="SYNCING", duration_ms=8000)
            if tts.enabled:
                tts.speak(q, "warm")

        def _on_onboard_complete(answers: dict) -> None:
            runner.brain.memory.set_profile(
                name=answers.get("name", ""),
                age=answers.get("age", ""),
                country=answers.get("country", ""),
                parents=answers.get("parents", ""),
                interests=answers.get("interests", ""),
                onboarded=True,
            )
            name = answers.get("name", "").strip()
            greeting = f"Got it, {name}. I'm right here whenever you need me." if name else "Got it. I'm right here whenever you need me."
            chat.append_ana(greeting, "warm")
            window.show_dialogue(greeting, status="with you", duration_ms=config.ui.bubble_ms)
            if tts.enabled:
                tts.speak(greeting, "warm")

        onboarding.speak_question.connect(_on_onboard_speak)
        onboarding.voice_requested.connect(machine.wake)
        onboarding.completed.connect(_on_onboard_complete)
        if not runner.brain.memory.is_onboarded():
            QTimer.singleShot(350, onboarding.start)

        log.info("Speech, hologram, and TTS are ready")

    window.show()
    window.raise_()
    window.activateWindow()
    window.setFocus()
    window.show_state(State.SLEEPING)

    delay = config.autostart_delay_seconds if autostart else 0
    if delay > 0:
        log.info("Waiting %s seconds before speech and audio", delay)
        window.say("waking hologram...", duration_ms=delay * 1000)
        QTimer.singleShot(delay * 1000, start_speech_and_audio)
    else:
        start_speech_and_audio()

    exit_code = app.exec()

    log.info("Shutting down")
    hotkey = services.get("hotkey")
    wake_word = services.get("wake_word")
    voice = services.get("voice")
    tts = services.get("tts")
    if hotkey is not None:
        hotkey.stop()
    if wake_word is not None:
        wake_word.stop()
    if voice is not None:
        voice.shutdown()
    if tts is not None:
        tts.shutdown()
    sounds = services.get("sounds")
    if sounds is not None:
        sounds.shutdown()
    runner.shutdown()
    from joe.actions.browser_agent import SESSION
    SESSION.shutdown()
    log.info("Joe stopped")
    logging.shutdown()
    instance_lock.unlock()
    return exit_code
