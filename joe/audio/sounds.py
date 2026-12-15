"""Sci-fi hologram chimes and optional user-supplied dialogue cues for Joe."""

from __future__ import annotations

import logging
import math
import struct
import wave
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QObject, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer

from joe.core.config import Config

log = logging.getLogger(__name__)


@dataclass
class _Clip:
    player: QMediaPlayer
    output: QAudioOutput
    path: Path
    available: bool


def ensure_default_chime(path: Path) -> None:
    """Synthesize a gentle crystalline sci-fi chime WAV if no file exists yet."""
    if path.is_file():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        rate = 24000
        duration = 0.55
        total = int(rate * duration)
        freqs = (523.25, 659.25, 987.77)  # C5 - E5 - B5 soft hologram shimmer
        frames = bytearray()
        for i in range(total):
            t = i / rate
            env = min(1.0, t / 0.03) * math.exp(-t * 5.2)
            sample = sum(math.sin(2.0 * math.pi * f * t) for f in freqs) / len(freqs)
            value = int(max(-1.0, min(1.0, sample * env * 0.45)) * 32767)
            frames.extend(struct.pack("<h", value))
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes(bytes(frames))
        log.info("Generated default hologram chime at %s", path)
    except OSError:
        log.warning("Could not generate default chime at %s", path)


class SoundPlayer(QObject):
    """Plays Joe's wake chime, ambient cue, and task chime."""

    wake_finished = pyqtSignal()
    playing_changed = pyqtSignal(bool)

    def __init__(self, config: Config, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._muted = not config.sounds.enabled
        self._volume = _clamp(config.sounds.volume)
        self._playing = False
        self._wake_pending = False

        wake_path = _resolve(config.root, config.sounds.wake_file)
        if wake_path.name == "holo_chime.wav":
            ensure_default_chime(wake_path)

        self._wake = self._load(config, config.sounds.wake_file, "wake")
        self._lonely = self._load(config, config.sounds.lonely_file, "lonely")
        self._task = self._load(config, config.sounds.task_file, "task")

        self._wake.player.mediaStatusChanged.connect(self._on_wake_status)
        self._wake.player.errorOccurred.connect(self._on_wake_error)
        self._wake.player.playbackStateChanged.connect(self._refresh_playing)
        self._lonely.player.playbackStateChanged.connect(self._refresh_playing)
        self._task.player.playbackStateChanged.connect(self._refresh_playing)
        self._task.player.errorOccurred.connect(self._on_task_error)

    @property
    def is_playing(self) -> bool:
        return self._playing

    @property
    def muted(self) -> bool:
        return self._muted

    def play_wake(self) -> None:
        """Play wake chime. `wake_finished` always follows, even on failure."""
        self._wake_pending = True
        if not self._start(self._wake, "wake"):
            self._release_wake()

    def play_lonely_cue(self) -> bool:
        """Play optional custom lonely dialogue cue if user placed one in assets/sounds/."""
        return self._start(self._lonely, "lonely")

    def play_task(self) -> None:
        self._start(self._task, "task")

    def stop(self) -> None:
        self._wake_pending = False
        self._wake.player.stop()
        self._lonely.player.stop()
        self._task.player.stop()
        self._refresh_playing()

    def shutdown(self) -> None:
        self.stop()
        for clip in (self._wake, self._lonely, self._task):
            clip.player.setSource(QUrl())

    def set_volume(self, volume: float) -> None:
        self._volume = _clamp(volume)
        self._wake.output.setVolume(self._volume)
        self._lonely.output.setVolume(self._volume)
        self._task.output.setVolume(self._volume)

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        self._wake.output.setMuted(muted)
        self._lonely.output.setMuted(muted)
        self._task.output.setMuted(muted)
        if not muted:
            return
        was_waiting = self._wake_pending
        self._wake.player.stop()
        self._lonely.player.stop()
        self._task.player.stop()
        self._refresh_playing()
        if was_waiting:
            self._release_wake()

    def _load(self, config: Config, configured: str, label: str) -> _Clip:
        path = _resolve(config.root, configured)
        output = QAudioOutput(self)
        output.setVolume(self._volume)
        output.setMuted(self._muted)
        player = QMediaPlayer(self)
        player.setAudioOutput(output)

        if not path.is_file():
            log.debug("Optional sound file for %s not present: %s", label, path)
            return _Clip(player, output, path, False)

        player.setSource(QUrl.fromLocalFile(str(path)))
        log.info("Preloaded %s sound %s", label, path)
        return _Clip(player, output, path, True)

    def _start(self, clip: _Clip, label: str) -> bool:
        if self._muted:
            return False
        if not clip.available:
            return False
        default_out = QMediaDevices.defaultAudioOutput()
        if not default_out.isNull():
            clip.output.setDevice(default_out)
        clip.player.setPosition(0)
        clip.player.play()
        log.info("Playing %s cue", label)
        self._refresh_playing()
        return True

    def _on_wake_status(self, status: QMediaPlayer.MediaStatus) -> None:
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._release_wake()
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            log.warning("Wake sound could not be decoded: %s", self._wake.path)
            self._release_wake()

    def _on_wake_error(self, _error: QMediaPlayer.Error, message: str) -> None:
        log.warning("Wake sound failed: %s", message)
        self._release_wake()

    def _on_task_error(self, _error: QMediaPlayer.Error, message: str) -> None:
        log.warning("Task sound failed: %s", message)

    def _release_wake(self) -> None:
        if not self._wake_pending:
            return
        self._wake_pending = False
        self.wake_finished.emit()

    def _refresh_playing(self, *_args) -> None:
        playing = any(
            clip.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
            for clip in (self._wake, self._lonely, self._task)
        )
        if playing == self._playing:
            return
        self._playing = playing
        self.playing_changed.emit(playing)


def _resolve(root: Path, configured: str) -> Path:
    path = Path(configured)
    if not path.is_absolute():
        path = root / path
    return path


def _clamp(volume: float) -> float:
    return max(0.0, min(1.0, float(volume)))
