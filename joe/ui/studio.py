"""The studio shares the desktop compositor and its playback controls."""

import json
import time
from dataclasses import replace

from PyQt6.QtCore import QIODevice, QSaveFile, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from joe.avatar.assets import Portrait
from joe.avatar.motion import Mode
from joe.avatar.widget import PortraitWidget
from joe.core.config import Config
from joe.ui import theme

PROFILES = {
    "auto": ("Balanced", 30),
    "low": ("Lightweight", 18),
    "high": ("Maximum", 60),
}


def save_display(path, settings, size):
    data = json.loads(path.read_text("utf8")) if path.exists() else {}
    if not isinstance(data, dict) or not isinstance(data.get("hologram", {}), dict):
        raise TypeError("Invalid configuration")
    data["sprite_size"] = size
    keys = (
        "avatar",
        "quality",
        "fps",
        "gestures",
        "breathing",
        "cursor_tracking",
        "active_opacity",
        "idle_opacity",
        "lip_sync",
        "compact_mode",
    )
    data.setdefault("hologram", {}).update({k: getattr(settings, k) for k in keys})
    output = QSaveFile(str(path))
    raw = (json.dumps(data, indent=2) + "\n").encode()
    if (
        not output.open(QIODevice.OpenModeFlag.WriteOnly)
        or output.write(raw) != len(raw)
        or not output.commit()
    ):
        raise OSError("Could not save display preferences")


class HologramStudio(QWidget):
    applied = pyqtSignal(object, object, int)
    audition = pyqtSignal(bool)

    def __init__(self, config: Config, parent=None):
        super().__init__(parent)
        self.config = config
        self.preview = None
        self.voices = {}
        self.current = None
        self.busy = False
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._metrics)
        self.setStyleSheet(theme.STUDIO_STYLE)
        h = config.hologram
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 2, 4, 2)
        outer.setSpacing(12)
        title = QLabel("Hologram Studio")
        title.setObjectName("studioTitle")
        outer.addWidget(title)
        row = QHBoxLayout()
        row.setSpacing(22)
        outer.addLayout(row, 1)
        stage = QFrame()
        stage.setObjectName("stage")
        self.stage_layout = QVBoxLayout(stage)
        self.stage_layout.setContentsMargins(14, 12, 14, 12)
        self.stage_layout.setSpacing(9)
        row.addWidget(stage, 1)
        self.backend = QLabel("Checking artwork…")
        self.backend.setObjectName("readout")
        self.stage_layout.addWidget(self.backend)
        self.stage_layout.addStretch()
        self.stage_layout.addStretch()
        self.meter = QLabel()
        self.meter.setObjectName("readout")
        self.stage_layout.addWidget(self.meter)
        self.pose = QComboBox()
        self.pose.setAccessibleName("Preview expression")
        for mode in Mode:
            if mode != Mode.SPEAKING:
                self.pose.addItem(mode.value.capitalize(), mode.value)
        self.pose.setCurrentText("Listening")
        self.pose.currentIndexChanged.connect(self._pose)
        self.stage_layout.addWidget(self.pose)
        controls = QVBoxLayout()
        row.addLayout(controls, 1)
        form = QFormLayout()
        form.setVerticalSpacing(9)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        controls.addLayout(form)
        self.avatar = QComboBox()
        self.avatar.addItem("Pixel suit", "pixel")
        self.avatar.addItem("Studio portrait", "portrait")
        self.avatar.setCurrentIndex(max(0, self.avatar.findData(h.avatar)))
        self.avatar.currentIndexChanged.connect(self._load)
        form.addRow("&Character", self.avatar)
        self.quality = QComboBox()
        for key, (name, rate) in PROFILES.items():
            self.quality.addItem(f"{name} · {rate} fps", key)
        self.quality.setCurrentIndex(max(0, self.quality.findData(h.quality)))
        self.quality.currentIndexChanged.connect(self._configure)
        form.addRow("&Profile", self.quality)

        def number(name, value, minimum=0, maximum=150, suffix=" %"):
            spin = QSpinBox()
            spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            spin.setRange(minimum, maximum)
            spin.setSuffix(suffix)
            spin.setValue(round(value))
            spin.setSingleStep(5)
            spin.valueChanged.connect(self._configure)
            field = QHBoxLayout()
            field.setSpacing(4)
            field.addWidget(spin, 1)
            for symbol, action, verb in (
                ("−", spin.stepDown, "Decrease"),
                ("+", spin.stepUp, "Increase"),
            ):
                button = QPushButton(symbol)
                button.setFixedWidth(34)
                button.setAccessibleName(verb + " " + name.replace("&", ""))
                button.setAutoRepeat(True)
                button.clicked.connect(action)
                field.addWidget(button)
            label = QLabel(name)
            label.setBuddy(spin)
            form.addRow(label, field)
            return spin

        self.side = number("Desktop si&ze", config.sprite_size, 160, 420, " px")
        self.opacity = number("&Opacity", 100 * h.active_opacity, 10, 100)
        self.resting = number("Idle opacity", 100 * h.idle_opacity, 10, 100)
        self.breath = number("&Breathing", 100 * h.breathing)
        self.nods = number("&Nods", 100 * h.gestures)
        checks = QHBoxLayout()
        self.tracking = QCheckBox("Glance at cursor")
        self.sync = QCheckBox("Lip sync")
        for check, value in (
            (self.tracking, h.cursor_tracking),
            (self.sync, h.lip_sync),
        ):
            check.setChecked(value)
            check.toggled.connect(self._configure)
            checks.addWidget(check)
        controls.addLayout(checks)
        controls.addStretch()
        self.apply = QPushButton("Save to desktop")
        self.apply.setObjectName("primary")
        self.apply.clicked.connect(self._save)
        controls.addWidget(self.apply)
        self.text = QLineEdit("Maybe the bishop can protect the blue pawn.")
        self.text.setAccessibleName("Speech sample")
        self.text.setMaxLength(320)
        outer.addWidget(self.text)
        bottom = QHBoxLayout()
        outer.addLayout(bottom)
        self.voice = QComboBox()
        self.voice.setAccessibleName("Preview voice")
        self.voice.addItem("Windows · offline", "sapi")
        self.voice.addItem(f"Edge · {config.tts.edge_voice} · online", "edge")
        bottom.addWidget(self.voice, 1)
        self.play = QPushButton("Play sample")
        self.play.clicked.connect(self._toggle)
        bottom.addWidget(self.play)
        self.status = QLabel("Drag Joe to position him. Preview size is fixed.")
        self.status.setObjectName("readout")
        outer.addWidget(self.status)
        self.voice.currentIndexChanged.connect(self._disclose)

    def _disclose(self):
        self.status.setText(
            "Edge sends the sample text online. Local fallback uses Windows speech."
            if self.voice.currentData() == "edge"
            else "Local English speech with Windows viseme timing."
        )

    def _settings(self):
        profile = self.quality.currentData()
        return replace(
            self.config.hologram,
            avatar=self.avatar.currentData(),
            quality=profile,
            fps=PROFILES[profile][1],
            gestures=self.nods.value() / 100,
            breathing=self.breath.value() / 100,
            active_opacity=self.opacity.value() / 100,
            idle_opacity=self.resting.value() / 100,
            lip_sync=self.sync.isChecked(),
            cursor_tracking=self.tracking.isChecked(),
            compact_mode=False,
        )

    def _configure(self):
        if self.preview:
            settings = self._settings()
            self.preview.configure(settings)
            if not settings.lip_sync:
                self.preview.set_speaking(False)
            self.preview.set_display_size(self.preview.width())

    def _load(self):
        self.stop()
        try:
            portrait = Portrait.load(
                self.config.root / "assets" / self.avatar.currentData()
            )
        except (OSError, TypeError, ValueError):
            if self.preview:
                self.preview.hide()
            self.apply.setEnabled(False)
            self.play.setEnabled(False)
            self.backend.setText("Asset validation failed")
            self.status.setText(
                "Restore this character’s rig and PNG, then reselect it."
            )
            return
        if self.preview is None:
            self.preview = PortraitWidget(self.config, portrait, self)
            self.preview.setFixedSize(240, 240)
            self.stage_layout.insertWidget(
                2, self.preview, 0, Qt.AlignmentFlag.AlignCenter
            )
        else:
            self.preview.select(portrait)
        self.preview.show()
        self._configure()
        self._pose()
        self.apply.setEnabled(True)
        self.play.setEnabled(not self.busy)
        self.backend.setText(f"Qt  /  {portrait.anchors['projection']}  /  verified")
        self._disclose()

    def _pose(self):
        if self.preview and not self.current:
            self.preview.motion.mode = Mode(self.pose.currentData())
            self.preview.trigger_joe_gesture()
            self.preview.update()

    def _save(self):
        try:
            settings = self._settings()
            portrait = Portrait.load(self.config.root / "assets" / settings.avatar)
            save_display(self.config.config_path, settings, self.side.value())
        except (OSError, TypeError, ValueError):
            self.status.setText("Save failed. Check the avatar files and config.json.")
            return
        self.applied.emit(portrait, settings, self.side.value())
        self.status.setText(
            "Saved. JOE_RENDERER overrides the character at startup if set."
        )

    def _toggle(self):
        if self.current:
            self.stop()
            return
        if self.busy or not self.preview:
            return
        from joe.audio.voice_out import VoiceResponder

        provider = self.voice.currentData()
        if provider not in self.voices:
            cfg = replace(
                self.config,
                tts=replace(self.config.tts, enabled=True, provider=provider),
            )
            player = VoiceResponder(cfg, self)
            player.articulation.connect(self.preview.set_articulation)
            player.finished.connect(self._finish)
            player.failed.connect(self.status.setText)
            self.voices[provider] = player
        player = self.voices[provider]
        if not player.speak(self.text.text()):
            self.status.setText("Enter a phrase to preview.")
            return
        self.current = player
        self.audition.emit(True)
        self.play.setText("Stop")
        self.voice.setEnabled(False)
        self.pose.setEnabled(False)
        self.pose.setToolTip("Speech temporarily overrides this pose")
        self.preview.motion.mode = Mode.SPEAKING
        self.status.setText("Preparing speech…")

    def _finish(self):
        if not self.current:
            return
        self.current = None
        self.play.setText("Play sample")
        self.voice.setEnabled(True)
        self.pose.setEnabled(True)
        self.pose.setToolTip("")
        self.preview.set_speaking(False)
        self._pose()
        self.audition.emit(False)
        if self.status.text().startswith(("Preparing", "Visemes", "Estimate")):
            self.status.setText("Sample ended.")

    def stop(self):
        if self.current:
            self.current.stop()
            self._finish()

    def set_busy(self, busy):
        self.busy = busy
        if busy:
            self.stop()
        self.play.setEnabled(not busy and self.apply.isEnabled())

    def _metrics(self):
        w = self.preview
        if w is None or not w.isVisible():
            self.meter.clear()
            return
        if w.settings.cursor_tracking:
            offset = QCursor.pos() - w.mapToGlobal(w.rect().center())
            w.set_cursor_offset(offset.x() / 380, offset.y() / 380)
        now = time.monotonic()
        rate = (w.frames - self.frames) / (now - self.since)
        self.frames, self.since = w.frames, now
        self.meter.setText(f"{rate:.1f} paints/s   ·   {w.cost:.2f} ms/paint")
        if self.current and self.current.timeline:
            track = self.current.timeline
            kind = "Estimate" if track.estimated else "Visemes"
            self.status.setText(
                f"{kind}   /   {track.position} of {track.duration} ms   /   {track.state}"
            )

    def showEvent(self, event):
        if not self.preview:
            self._load()
        self.frames = self.preview.frames if self.preview else 0
        self.since = time.monotonic()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        self.stop()

    def shutdown(self):
        self.stop()
        self.timer.stop()
        for player in self.voices.values():
            player.shutdown()
