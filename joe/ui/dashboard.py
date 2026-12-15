"""Crimson Dashboard for Joe: desktop controls and diagnostics."""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from PyQt6.QtCore import QPoint, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QProgressBar,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from joe.core.config import Config
from joe.core.history_db import HistoryDB
from joe.core.memory import MemoryStore
from joe.core.providers import DEFAULT_MODELS, NVIDIA_FREE_MODELS
from joe.ui import theme
from joe.ui.studio import HologramStudio
from joe.voice.speech import list_input_devices, open_rate_for_device, portaudio_lock, resolve_device, sounddevice

log = logging.getLogger(__name__)

DASHBOARD_WIDTH = 920
DASHBOARD_HEIGHT = 620

SIDEBAR_TABS: tuple[str, ...] = (
    "Overview",
    "Hologram Studio",
    "Chat History",
    "Memory",
    "Storage",
    "System",
    "Forensics",
    "Token Usage",
    "Settings",
)

_DASHBOARD_STYLE = f"""
QWidget#dashboardRoot {{
    background: {theme.BACKGROUND};
    border: 1px solid {theme.BORDER};
    border-radius: 14px;
}}
QLabel#dashTitle {{
    color: {theme.TEXT};
    font: bold 24px Georgia;
}}
QLabel#dashSub {{
    color: {theme.TEXT_DIM};
    font-family: 'Segoe UI';
    font-size: 12px;
    letter-spacing: 1px;
}}
QFrame#sidebar {{
    background: rgba(16, 12, 16, 225);
    border: 1px solid {theme.BORDER_SUBTLE};
    border-radius: 10px;
}}
QPushButton#navBtn {{
    background: transparent;
    color: {theme.TEXT_DIM};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 9px 12px;
    text-align: left;
    font-family: 'Segoe UI';
    font-size: 13px;
}}
QPushButton#navBtn:hover {{
    color: {theme.TEXT};
    border: 1px solid rgba(255, 59, 78, 0.35);
    background: rgba(255, 59, 78, 0.08);
}}
QPushButton#navBtn:checked {{
    background: {theme.BORDER};
    color: {theme.TEXT};
    border: 1px solid {theme.BORDER};
    font-weight: bold;
}}
QFrame#telemetryCard, QFrame#memoryCard {{
    background: rgba(20, 14, 18, 220);
    border: 1px solid {theme.BORDER_SUBTLE};
    border-radius: 8px;
}}
QLabel#telemetryVal {{
    color: {theme.ACCENT};
    font-family: 'Consolas', 'Cascadia Mono', monospace;
    font-size: 17px;
    font-weight: bold;
}}
QLabel#telemetryKey {{
    color: {theme.TEXT_DIM};
    font-family: 'Consolas', 'Cascadia Mono', monospace;
    font-size: 10px;
    letter-spacing: 1px;
}}
QLabel#sectionHeader {{
    color: {theme.ACCENT};
    font-family: 'Consolas', 'Cascadia Mono', monospace;
    font-size: 12px;
    font-weight: bold;
    letter-spacing: 1px;
}}
QLabel#badgeReadOnly {{
    background: {theme.ACCENT_SOFT};
    color: {theme.ACCENT};
    border: 1px solid {theme.ACCENT};
    border-radius: 5px;
    padding: 2px 8px;
    font-family: 'Consolas', 'Cascadia Mono', monospace;
    font-size: 10px;
    font-weight: bold;
}}
QLineEdit#dashSearch {{
    background: {theme.BACKGROUND_ALT};
    color: {theme.TEXT};
    border: 1px solid {theme.BORDER};
    border-radius: 8px;
    padding: 7px 12px;
    font-family: 'Consolas', 'Cascadia Mono', monospace;
    font-size: 12px;
}}
QLineEdit#dashSearch:focus {{
    border: 1px solid {theme.ACCENT};
}}
QListWidget, QTextEdit {{
    background: rgba(14, 10, 14, 215);
    color: {theme.TEXT};
    border: 1px solid {theme.BORDER_SUBTLE};
    border-radius: 8px;
    font-family: 'Consolas', 'Cascadia Mono', monospace;
    font-size: 12px;
    outline: none;
}}
QListWidget::item {{
    padding: 7px 10px;
    border-bottom: 1px solid rgba(255, 59, 78, 0.08);
}}
QListWidget::item:selected {{
    background: rgba(225, 29, 72, 0.22);
    color: {theme.TEXT};
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QPushButton#dashBtn {{
    background: {theme.BACKGROUND_ALT};
    color: {theme.ACCENT};
    border: 1px solid {theme.ACCENT};
    border-radius: 6px;
    padding: 5px 11px;
    font-family: 'Consolas', 'Cascadia Mono', monospace;
    font-size: 11px;
}}
QPushButton#dashBtn:hover {{
    background: {theme.ACCENT};
    color: {theme.BACKGROUND};
}}
QPushButton#dashDangerBtn {{
    background: {theme.BORDER_SOFT};
    color: {theme.BORDER};
    border: 1px solid {theme.BORDER};
    border-radius: 6px;
    padding: 5px 11px;
    font-family: 'Consolas', 'Cascadia Mono', monospace;
    font-size: 11px;
}}
QPushButton#dashDangerBtn:hover {{
    background: {theme.BORDER};
    color: {theme.BACKGROUND};
}}
QPushButton#dashClose {{
    background: transparent;
    color: {theme.TEXT_DIM};
    border: none;
    font-size: 15px;
    padding: 2px 6px;
}}
QPushButton#dashClose:hover {{
    color: {theme.BORDER};
}}
"""


class DashboardWindow(QWidget):
    """Crimson Sidebar Dashboard for Joe."""

    closed = pyqtSignal()
    action_requested = pyqtSignal(str, str)  # (action_name, argument)
    mic_test_level = pyqtSignal(int)
    mic_test_done = pyqtSignal(str)

    def __init__(
        self,
        history_db: HistoryDB,
        memory: MemoryStore,
        trainer: object | None = None,
        config: Config | None = None,
        usage_tracker=None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db = history_db
        self._memory = memory
        self._trainer = trainer
        self._config = config
        self._usage = usage_tracker
        self._drag_offset: QPoint | None = None
        self._current_state = "SLEEPING"
        self._mic_status = "Ready"
        self._nav_buttons: dict[str, QPushButton] = {}
        self._mic_test_running = False
        self._mic_test_begin = None
        self._mic_test_wait = None
        self._mic_test_end = None
        self._tab_indices: dict[str, int] = {}

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Joe")
        self.resize(DASHBOARD_WIDTH, DASHBOARD_HEIGHT)

        self._build_ui()
        self.mic_test_level.connect(self._mic_meter.setValue)
        self.mic_test_done.connect(self._finish_mic_test)
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(self._refresh_chats)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        root = QWidget(self)
        root.setObjectName("dashboardRoot")
        root.setStyleSheet(_DASHBOARD_STYLE)
        outer.addWidget(root)

        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(14, 12, 14, 12)
        main_layout.setSpacing(10)

        # Header
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        title = QLabel("Joe", root)
        title.setObjectName("dashTitle")
        sub = QLabel("Desktop companion", root)
        sub.setObjectName("dashSub")
        title_box.addWidget(title)
        title_box.addWidget(sub)
        header.addLayout(title_box)
        header.addStretch(1)

        refresh_btn = QPushButton("Refresh", root)
        refresh_btn.setObjectName("dashBtn")
        refresh_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        refresh_btn.clicked.connect(self.refresh)
        header.addWidget(refresh_btn)

        close_btn = QPushButton("✕", root)
        close_btn.setObjectName("dashClose")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.hide)
        header.addWidget(close_btn)
        main_layout.addLayout(header)

        # Body: Sidebar + Stacked Pages
        body = QHBoxLayout()
        body.setSpacing(12)

        sidebar = QFrame(root)
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(168)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(8, 10, 8, 10)
        sb_layout.setSpacing(4)

        self._stack = QStackedWidget(root)

        self.studio = HologramStudio(self._config or Config(), root)
        pages = {
            "Hologram Studio": self.studio,
            "Overview": self._build_overview_page(root),
            "Chat History": self._build_chat_page(root),
            "Memory": self._build_memory_page(root),
            "Storage": self._build_storage_page(root),
            "System": self._build_system_page(root),
            "Forensics": self._build_forensics_page(root),
            "Token Usage": self._build_usage_page(root),
            "Settings": self._build_settings_page(root),
        }

        for idx, name in enumerate(SIDEBAR_TABS):
            btn = QPushButton(name, sidebar)
            btn.setObjectName("navBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _checked=False, tab=name: self.switch_tab(tab))
            sb_layout.addWidget(btn)
            self._nav_buttons[name] = btn
            self._tab_indices[name] = idx
            self._stack.addWidget(pages[name])

        sb_layout.addStretch(1)
        body.addWidget(sidebar)
        body.addWidget(self._stack, 1)
        main_layout.addLayout(body, 1)

        self.switch_tab("Overview")

    def switch_tab(self, name: str) -> None:
        idx = self._tab_indices.get(name, 0)
        self._stack.setCurrentIndex(idx)
        for tab_name, btn in self._nav_buttons.items():
            btn.setChecked(tab_name == name)

    # ── Page builders ────────────────────────────────────────────────────────

    def _build_overview_page(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        cards = QHBoxLayout()
        cards.setSpacing(8)
        self._ov_state_card, self._ov_state_val = self._make_stat_card(page, "STATE")
        self._ov_mic_card, self._ov_mic_val = self._make_stat_card(page, "MICROPHONE")
        self._ov_tokens_card, self._ov_tokens_val = self._make_stat_card(page, "TOKENS TODAY")
        self._ov_convs_card, self._ov_convs_val = self._make_stat_card(page, "MESSAGES")
        for c in (self._ov_state_card, self._ov_mic_card, self._ov_tokens_card, self._ov_convs_card):
            cards.addWidget(c)
        lay.addLayout(cards)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(8)
        for label, act, arg in (
            ("Storage Health", "storage_health", ""),
            ("Temperatures", "temperatures", ""),
            ("System Specs", "system_specs", ""),
            ("Export Chats", "export_chats", ""),
        ):
            b = QPushButton(label, page)
            b.setObjectName("dashBtn")
            if act == "export_chats":
                b.clicked.connect(self._export_chats_markdown)
            else:
                b.clicked.connect(lambda _c=False, a=act, g=arg: self.action_requested.emit(a, g))
            quick_row.addWidget(b)
        quick_row.addStretch(1)
        lay.addLayout(quick_row)

        lbl = QLabel("RECENT ACTIONS", page)
        lbl.setObjectName("sectionHeader")
        lay.addWidget(lbl)

        self._ov_tasks_list = QListWidget(page)
        self._ov_tasks_list.setWordWrap(True)
        lay.addWidget(self._ov_tasks_list, 1)
        return page

    def _build_chat_page(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        top = QHBoxLayout()
        self._search = QLineEdit(page)
        self._search.setObjectName("dashSearch")
        self._search.setPlaceholderText("Search conversations...")
        self._search.textChanged.connect(lambda _: self._search_timer.start(120))
        top.addWidget(self._search, 1)

        export_btn = QPushButton("Export MD", page)
        export_btn.setObjectName("dashBtn")
        export_btn.clicked.connect(self._export_chats_markdown)
        top.addWidget(export_btn)

        del_btn = QPushButton("Delete Selected", page)
        del_btn.setObjectName("dashDangerBtn")
        del_btn.clicked.connect(self._delete_selected_chat)
        top.addWidget(del_btn)
        lay.addLayout(top)

        self._conv_list = QListWidget(page)
        self._conv_list.setWordWrap(True)
        lay.addWidget(self._conv_list, 1)
        return page

    def _build_memory_page(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        bar = QHBoxLayout()
        lbl = QLabel("STORED MEMORY CARDS", page)
        lbl.setObjectName("sectionHeader")
        bar.addWidget(lbl)
        bar.addStretch(1)

        add_btn = QPushButton("+ Add Fact", page)
        add_btn.setObjectName("dashBtn")
        add_btn.clicked.connect(self._add_fact)
        bar.addWidget(add_btn)

        clear_btn = QPushButton("Clear All", page)
        clear_btn.setObjectName("dashDangerBtn")
        clear_btn.clicked.connect(self._clear_all_memory)
        bar.addWidget(clear_btn)
        lay.addLayout(bar)

        self._mem_scroll = QScrollArea(page)
        self._mem_scroll.setWidgetResizable(True)
        self._mem_container = QWidget(self._mem_scroll)
        self._mem_cards_layout = QVBoxLayout(self._mem_container)
        self._mem_cards_layout.setContentsMargins(2, 2, 2, 2)
        self._mem_cards_layout.setSpacing(6)
        self._mem_scroll.setWidget(self._mem_container)
        lay.addWidget(self._mem_scroll, 1)
        return page

    def _build_storage_page(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        top = QHBoxLayout()
        lbl = QLabel("STORAGE HEALTH & VOLUMES", page)
        lbl.setObjectName("sectionHeader")
        top.addWidget(lbl)
        top.addStretch(1)
        btn = QPushButton("Open Storage Dialog", page)
        btn.setObjectName("dashBtn")
        btn.clicked.connect(lambda: self.action_requested.emit("storage_health", ""))
        top.addWidget(btn)
        lay.addLayout(top)

        self._storage_text = QTextEdit(page)
        self._storage_text.setReadOnly(True)
        lay.addWidget(self._storage_text, 1)
        return page

    def _build_system_page(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        top = QHBoxLayout()
        lbl = QLabel("SYSTEM PROPERTIES & TEMPERATURES", page)
        lbl.setObjectName("sectionHeader")
        top.addWidget(lbl)
        top.addStretch(1)
        b_temp = QPushButton("Temps Dialog", page)
        b_temp.setObjectName("dashBtn")
        b_temp.clicked.connect(lambda: self.action_requested.emit("temperatures", ""))
        b_sys = QPushButton("System Dialog", page)
        b_sys.setObjectName("dashBtn")
        b_sys.clicked.connect(lambda: self.action_requested.emit("system_specs", ""))
        top.addWidget(b_temp)
        top.addWidget(b_sys)
        lay.addLayout(top)

        self._system_text = QTextEdit(page)
        self._system_text.setReadOnly(True)
        lay.addWidget(self._system_text, 1)
        return page

    def _build_forensics_page(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        top = QHBoxLayout()
        lbl = QLabel("DIGITAL FORENSICS", page)
        lbl.setObjectName("sectionHeader")
        badge = QLabel("READ-ONLY", page)
        badge.setObjectName("badgeReadOnly")
        top.addWidget(lbl)
        top.addWidget(badge)
        top.addStretch(1)
        for btn_lbl, arg in (
            ("Persistence", "persistence"),
            ("Processes", "processes"),
            ("Timeline", "timeline"),
            ("Events", "events"),
        ):
            b = QPushButton(btn_lbl, page)
            b.setObjectName("dashBtn")
            b.clicked.connect(lambda _c=False, g=arg: self.action_requested.emit("forensic_inspect", g))
            top.addWidget(b)

        self._forensics_scan_combo = QComboBox(page)
        for label, arg in (
            ("Defender & Exclusions", "defender audit"),
            ("Services & Drivers", "services audit"),
            ("Browser Extensions", "browser extensions"),
            ("PowerShell History", "powershell history"),
            ("Hosts & Proxy", "hosts check"),
            ("Ports & Firewall", "ports firewall"),
            ("Accounts & Admins", "accounts audit"),
            ("USB History", "usb history"),
            ("WMI Persistence", "wmi persistence"),
            ("Temp & Public Triage", "temp triage"),
            ("Browser Forensics", "browser forensics"),
            ("Execution Artifacts", "execution artifacts"),
        ):
            self._forensics_scan_combo.addItem(label, arg)
        run_scan_btn = QPushButton("Run Scan", page)
        run_scan_btn.setObjectName("dashBtn")
        run_scan_btn.clicked.connect(
            lambda: self.action_requested.emit(
                "forensic_inspect", str(self._forensics_scan_combo.currentData() or "")
            )
        )
        lay.addLayout(top)
        scan_row = QHBoxLayout()
        scan_row.addWidget(self._forensics_scan_combo, 1)
        scan_row.addWidget(run_scan_btn)
        lay.addLayout(scan_row)

        self._forensics_list = QListWidget(page)
        self._forensics_list.setWordWrap(True)
        lay.addWidget(self._forensics_list, 1)
        return page

    def _build_usage_page(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        lay = QVBoxLayout(page)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        top = QHBoxLayout()
        lbl = QLabel("API TOKEN & AUDIO USAGE", page)
        lbl.setObjectName("sectionHeader")
        top.addWidget(lbl)
        top.addStretch(1)
        self._usage_range = QComboBox(page)
        self._usage_range.addItems(["Today", "7 Days", "30 Days", "All Time"])
        self._usage_range.currentIndexChanged.connect(lambda _: self._refresh_usage_tab())
        top.addWidget(self._usage_range)
        self._usage_export_btn = QPushButton("Export CSV", page)
        self._usage_export_btn.setObjectName("dashBtn")
        self._usage_export_btn.clicked.connect(self._export_usage_csv)
        top.addWidget(self._usage_export_btn)
        lay.addLayout(top)

        self._usage_note = QLabel(
            'Tracks API usage from your configured keys. Antigravity app usage is separate. '
            '<a style="color:#ff3b4e;" href="https://aistudio.google.com/">AI Studio</a> · '
            '<a style="color:#ff3b4e;" href="https://build.nvidia.com/">NVIDIA NIM</a>',
            page,
        )
        self._usage_note.setOpenExternalLinks(True)
        self._usage_note.setWordWrap(True)
        self._usage_note.setStyleSheet(f"color: {theme.TEXT_DIM}; font-size: 11px;")
        lay.addWidget(self._usage_note)

        self._usage_text = QTextEdit(page)
        self._usage_text.setReadOnly(True)
        lay.addWidget(self._usage_text, 1)
        return page

    def _build_settings_page(self, parent: QWidget) -> QWidget:
        page = QWidget(parent)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget(scroll)
        lay = QVBoxLayout(body)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(10)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        lbl = QLabel("RUNTIME SETTINGS (config.json)", page)
        lbl.setObjectName("sectionHeader")
        lay.addWidget(lbl)

        form = QFormLayout()
        form.setSpacing(10)

        self._set_llm_provider = QComboBox(page)
        self._set_llm_provider.addItems(["gemini", "openai", "anthropic", "groq", "nvidia", "openrouter", "ollama", "openai_compatible"])
        self._set_llm_model = QComboBox(page)
        self._set_llm_model.setEditable(True)

        def _populate_llm_models(prov: str) -> None:
            current = self._set_llm_model.currentText().strip()
            self._set_llm_model.clear()
            if prov == "nvidia":
                self._set_llm_model.addItems(list(NVIDIA_FREE_MODELS))
            elif prov == "gemini":
                self._set_llm_model.addItems([
                    "gemini-flash-lite-latest",
                    "gemini-2.5-flash",
                    "gemini-3-flash-preview",
                ])
            elif prov in DEFAULT_MODELS:
                self._set_llm_model.addItem(DEFAULT_MODELS[prov])
            if current and prov == (self._config.llm.provider if self._config else "gemini"):
                self._set_llm_model.setCurrentText(current)

        self._set_llm_provider.currentTextChanged.connect(_populate_llm_models)

        self._set_tts_enabled = QCheckBox("Enable Voice Replies (TTS)", page)
        self._set_tts_enabled.setStyleSheet(f"color: {theme.TEXT};")
        self._set_tts_provider = QComboBox(page)
        self._set_tts_provider.addItems(["edge", "gemini", "sapi"])
        self._set_tts_speed = QDoubleSpinBox(page)
        self._set_tts_speed.setRange(0.75, 1.75)
        self._set_tts_speed.setSingleStep(0.05)
        self._set_stt_lang = QLineEdit(page)
        self._set_stt_lang.setObjectName("dashSearch")
        self._set_stt_lang.setPlaceholderText("auto, en, ur or hi")
        self._set_stt_lang.setToolTip("Use auto for multilingual Groq recognition. Restart Joe after saving.")
        self._romanize = QCheckBox("Use Gemini for Roman Urdu and Hindi (may incur charges)", page)
        self._romanize.setToolTip("Only when Gemini chat is selected and enabled. Sends the transcript separately.")
        self._set_temp = QDoubleSpinBox(page)
        self._set_temp.setRange(0.0, 1.2)
        self._set_temp.setSingleStep(0.05)

        if self._config is not None:
            self._set_llm_provider.setCurrentText(self._config.llm.provider)
            _populate_llm_models(self._config.llm.provider)
            self._set_llm_model.setCurrentText(self._config.llm.model)
            self._set_tts_enabled.setChecked(self._config.tts.enabled)
            self._set_tts_provider.setCurrentText(self._config.tts.provider)
            self._set_tts_speed.setValue(self._config.tts.speed)
            self._set_stt_lang.setText(self._config.stt.language_hint)
            self._romanize.setChecked(self._config.stt.romanize_with_gemini)
            self._set_temp.setValue(self._config.conversation.temperature)
        else:
            _populate_llm_models("gemini")

        form.addRow(self._make_form_label(page, "LLM Provider"), self._set_llm_provider)
        form.addRow(self._make_form_label(page, "LLM Model"), self._set_llm_model)
        form.addRow(self._make_form_label(page, "TTS Enabled"), self._set_tts_enabled)
        form.addRow(self._make_form_label(page, "TTS Provider"), self._set_tts_provider)
        form.addRow(self._make_form_label(page, "TTS Speed"), self._set_tts_speed)
        form.addRow(self._make_form_label(page, "STT Language Hint"), self._set_stt_lang)
        form.addRow(self._romanize)
        form.addRow(self._make_form_label(page, "LLM Temperature"), self._set_temp)
        mic_heading = QLabel("MICROPHONE", page)
        mic_heading.setObjectName("sectionHeader")
        form.addRow(mic_heading)
        self._set_mic_device = QComboBox(page)
        self._set_mic_device.setObjectName("micDevice")
        self._refresh_microphones()
        refresh_mics = QPushButton("Refresh microphones", page)
        refresh_mics.clicked.connect(self._refresh_microphones)
        form.addRow(self._make_form_label(page, "Input device"), self._set_mic_device)
        form.addRow("", refresh_mics)

        self._reduce_noise = QCheckBox("Reduce steady background noise in commands", page)
        self._reduce_noise.setChecked(True)
        self._reduce_noise.setToolTip("Uses room sound before speech. Restart Joe after saving.")
        self._set_mic_gain = QDoubleSpinBox(page)
        self._set_mic_gain.setRange(1.0, 30.0)
        self._set_mic_gain.setSuffix("×")
        self._set_mic_gain.setToolTip("Maximum automatic gain for quiet speech")
        self._set_mic_floor = QDoubleSpinBox(page)
        self._set_mic_floor.setDecimals(4)
        self._set_mic_floor.setSingleStep(0.0005)
        self._set_mic_floor.setRange(0.0001, 0.05)
        self._set_mic_floor.setToolTip("Lower values detect quieter speech but may pick up room noise")
        self._set_mic_silence = QDoubleSpinBox(page)
        self._set_mic_silence.setRange(0.4, 4.0)
        self._set_mic_silence.setSingleStep(0.1)
        self._set_mic_silence.setSuffix(" s")
        self._set_wake_sensitivity = QDoubleSpinBox(page)
        self._set_wake_sensitivity.setRange(0.0, 1.0)
        self._set_wake_sensitivity.setSingleStep(0.05)
        form.addRow(self._make_form_label(page, "Maximum gain"), self._set_mic_gain)
        form.addRow(self._reduce_noise)
        form.addRow(self._make_form_label(page, "Speech sensitivity floor"), self._set_mic_floor)
        form.addRow(self._make_form_label(page, "Stop after silence"), self._set_mic_silence)
        form.addRow(self._make_form_label(page, "Wake-word sensitivity"), self._set_wake_sensitivity)
        self._mic_meter = QProgressBar(page)
        self._mic_meter.setRange(0, 100)
        self._mic_meter.setValue(0)
        self._mic_meter.setFormat("Input level: %p%")
        self._mic_test_btn = QPushButton("Test selected microphone", page)
        self._mic_test_btn.clicked.connect(self._start_mic_test)
        self._mic_test_status = QLabel("Select a microphone, then test it.", page)
        form.addRow(self._make_form_label(page, "Input test"), self._mic_meter)
        form.addRow("", self._mic_test_btn)
        form.addRow("", self._mic_test_status)
        reset_mic = QPushButton("Reset microphone settings", page)
        reset_mic.clicked.connect(self._reset_mic_settings)
        form.addRow("", reset_mic)
        if self._config is not None:
            self._set_mic_gain.setValue(self._config.audio.max_gain)
            self._reduce_noise.setChecked(self._config.audio.noise_reduction)
            self._set_mic_floor.setValue(self._config.audio.vad_floor)
            self._set_mic_silence.setValue(self._config.audio.silence_end_seconds)
            self._set_wake_sensitivity.setValue(self._config.wake_word.sensitivity)
        lay.addLayout(form)

        save_btn = QPushButton("Save Settings", page)
        save_btn.setObjectName("dashBtn")
        save_btn.clicked.connect(self._save_settings)
        lay.addWidget(save_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        lay.addStretch(1)
        return page

    def _refresh_microphones(self) -> None:
        current = self._set_mic_device.currentData() if self._set_mic_device.count() else (
            self._config.audio.input_device if self._config else None
        )
        self._set_mic_device.clear()
        self._set_mic_device.addItem("System default", None)
        try:
            devices = list_input_devices()
        except Exception as exc:
            log.warning("Could not list microphones: %s", exc)
            devices = []
        for device in devices:
            identity = f"{device.host_api}|{device.name}"
            self._set_mic_device.addItem(f"{device.name} ({device.host_api})", identity)
            if current in (identity, device.index, device.name) or (
                isinstance(current, str) and current.casefold() in device.name.casefold()
            ):
                self._set_mic_device.setCurrentIndex(self._set_mic_device.count() - 1)
        if current is not None and self._set_mic_device.currentIndex() == 0:
            self._set_mic_device.addItem(f"Unavailable: {current} (uses system default)", current)
            self._set_mic_device.setCurrentIndex(self._set_mic_device.count() - 1)

    def _reset_mic_settings(self) -> None:
        self._set_mic_device.setCurrentIndex(0)
        self._set_mic_gain.setValue(30.0)
        self._reduce_noise.setChecked(True)
        self._set_mic_floor.setValue(0.0018)
        self._set_mic_silence.setValue(1.6)
        self._set_wake_sensitivity.setValue(0.45)

    def _start_mic_test(self) -> None:
        if self._mic_test_running:
            return
        self._mic_test_running = True
        self._mic_test_btn.setEnabled(False)
        self._mic_meter.setValue(0)
        self._mic_test_status.setText("Listening for two seconds…")
        if self._mic_test_begin is not None:
            self._mic_test_begin()
        selected = self._set_mic_device.currentData()
        threading.Thread(target=self._run_mic_test, args=(selected,), daemon=True).start()

    def _run_mic_test(self, selected) -> None:
        try:
            import numpy as np

            if self._mic_test_wait is not None and not self._mic_test_wait():
                self.mic_test_done.emit("Microphone is busy; try again when Joe is idle.")
                return
            sd = sounddevice()
            device = resolve_device(selected)
            rate = open_rate_for_device(sd, device, 16000)
            frame_samples = max(1, rate // 10)
            peak = 0.0
            with portaudio_lock:
                with sd.InputStream(device=device, samplerate=rate, channels=1, dtype="float32") as stream:
                    for _ in range(20):
                        frame, _ = stream.read(frame_samples)
                        level = float(np.sqrt(np.mean(np.square(frame))))
                        peak = max(peak, level)
                        self.mic_test_level.emit(min(100, round(level * 500)))
            self.mic_test_done.emit("Microphone detected speech." if peak >= 0.003 else "No clear input detected. Check the device and Windows microphone permissions.")
        except Exception as exc:
            self.mic_test_done.emit(f"Microphone test failed: {exc}")

    def _finish_mic_test(self, message: str) -> None:
        self._mic_test_running = False
        self._mic_test_btn.setEnabled(True)
        self._mic_test_status.setText(message)
        if self._mic_test_end is not None:
            self._mic_test_end()

    @staticmethod
    def _make_form_label(parent: QWidget, text: str) -> QLabel:
        lbl = QLabel(text, parent)
        lbl.setStyleSheet(f"color: {theme.TEXT_DIM}; font-family: Consolas, monospace; font-size: 11px;")
        return lbl

    @staticmethod
    def _make_stat_card(parent: QWidget, label: str) -> tuple[QFrame, QLabel]:
        card = QFrame(parent)
        card.setObjectName("telemetryCard")
        box = QVBoxLayout(card)
        box.setContentsMargins(10, 6, 10, 6)
        box.setSpacing(1)
        val = QLabel("—", card)
        val.setObjectName("telemetryVal")
        key = QLabel(label, card)
        key.setObjectName("telemetryKey")
        box.addWidget(val)
        box.addWidget(key)
        return card, val

    # ── Public Status & Refresh ──────────────────────────────────────────────

    def set_runtime_status(self, state_name: str, mic_status: str) -> None:
        self._current_state = state_name
        self._mic_status = mic_status
        self._ov_state_val.setText(state_name)
        self._ov_mic_val.setText(mic_status)

    def open_and_refresh(self, query: str = "") -> None:
        if query:
            self._search.setText(query)
            self.switch_tab("Chat History")
        self.refresh()
        self._center_on_screen()
        self.show()
        self.raise_()
        self.activateWindow()

    def _center_on_screen(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.move(
            geo.center().x() - self.width() // 2,
            geo.center().y() - self.height() // 2,
        )

    def _refresh_chats(self) -> None:
        query = self._search.text().strip() if hasattr(self, "_search") else ""
        self._conv_list.clear()
        grouped = self._db.conversations_by_date(query, limit=250)
        if not grouped:
            self._conv_list.addItem("No archived conversations yet.")
        else:
            for day in sorted(grouped.keys(), reverse=True):
                hdr = QListWidgetItem(f"══ {day} ({len(grouped[day])} messages) ══")
                hdr.setData(Qt.ItemDataRole.UserRole, ("day", day))
                hdr.setForeground(Qt.GlobalColor.cyan)
                self._conv_list.addItem(hdr)
                for rec in grouped[day]:
                    speaker = "YOU" if rec.role == "user" else "JOE"
                    time_part = rec.timestamp[11:19] if len(rec.timestamp) >= 19 else rec.timestamp
                    item = QListWidgetItem(f"[{time_part}] {speaker} ({rec.emotion}): {rec.text}")
                    item.setData(Qt.ItemDataRole.UserRole, ("msg", rec.id))
                    self._conv_list.addItem(item)

    def refresh(self) -> None:
        stats = self._db.stats()

        # Overview
        self._ov_state_val.setText(self._current_state)
        self._ov_mic_val.setText(self._mic_status)
        self._ov_convs_val.setText(str(stats["conversations"]))
        if self._usage is not None:
            today_summary = self._usage.summary(days=1)
            self._ov_tokens_val.setText(f"{today_summary.get('total_tokens', 0):,}")
        else:
            self._ov_tokens_val.setText("0")

        self._ov_tasks_list.clear()
        recent_tasks = self._db.search_tasks("", limit=6)
        if not recent_tasks:
            self._ov_tasks_list.addItem("No recent actions yet.")
        else:
            for t in recent_tasks:
                badge = "OK" if t.ok else "FAIL"
                tgt = f" -> {t.target}" if t.target else ""
                self._ov_tasks_list.addItem(f"[{t.timestamp}] [{badge}] {t.action}{tgt} ({t.duration_ms}ms)")

        self._refresh_chats()

        # Memory cards
        self._refresh_memory_cards()
        # Storage & System quick view
        self._refresh_hardware_tabs()
        # Forensics recent items
        self._refresh_forensics_tab()
        # Token Usage
        self._refresh_usage_tab()

    def _refresh_memory_cards(self) -> None:
        while self._mem_cards_layout.count():
            child = self._mem_cards_layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.deleteLater()

        cards_data: list[tuple[str, str, str, object]] = []
        if self._memory.user_name():
            cards_data.append(("USER", self._memory.user_name(), "name", None))
        for idx, f in enumerate(self._memory.facts()):
            cards_data.append(("FACT", f, "fact", idx))
        for idx, m in enumerate(self._memory.micro_details()):
            cards_data.append(("MICRO-DETAIL", m, "micro", idx))
        for person, rel in self._memory.people().items():
            cards_data.append(("PERSON", f"{person}: {rel}", "person", person))
        for idx, pat in enumerate(self._memory.patterns()):
            cards_data.append(("PATTERN", pat, "pattern", idx))
        for idx, loop in enumerate(self._memory.open_loops()):
            cards_data.append(("OPEN LOOP", loop, "loop", idx))
        for idx, mood in enumerate(self._memory.moods()):
            cards_data.append(("MOOD", f"{mood.get('emotion', '')} ({mood.get('time', '')})", "mood", idx))

        if not cards_data:
            empty = QLabel("No stored memory items yet.", self._mem_container)
            empty.setStyleSheet(f"color: {theme.TEXT_DIM}; padding: 12px;")
            self._mem_cards_layout.addWidget(empty)
        else:
            for category, text, kind, ident in cards_data:
                card = QFrame(self._mem_container)
                card.setObjectName("memoryCard")
                row = QHBoxLayout(card)
                row.setContentsMargins(10, 7, 10, 7)
                row.setSpacing(8)

                cat_lbl = QLabel(category, card)
                cat_lbl.setStyleSheet(
                    f"color: {theme.BORDER}; font-family: Consolas, monospace; font-size: 10px; font-weight: bold;"
                )
                cat_lbl.setFixedWidth(92)
                row.addWidget(cat_lbl)

                txt_lbl = QLabel(text, card)
                txt_lbl.setWordWrap(True)
                txt_lbl.setStyleSheet(f"color: {theme.TEXT}; font-size: 12px;")
                row.addWidget(txt_lbl, 1)

                if kind in {"fact", "micro", "person", "pattern", "loop"}:
                    edit_btn = QPushButton("Edit", card)
                    edit_btn.setObjectName("dashBtn")
                    edit_btn.clicked.connect(
                        lambda _c=False, k=kind, i=ident, cur=text: self._edit_memory_item(k, i, cur)
                    )
                    row.addWidget(edit_btn)

                if ident is not None:
                    del_btn = QPushButton("Delete", card)
                    del_btn.setObjectName("dashDangerBtn")
                    del_btn.clicked.connect(
                        lambda _c=False, k=kind, i=ident: self._delete_memory_item(k, i)
                    )
                    row.addWidget(del_btn)

                self._mem_cards_layout.addWidget(card)
        self._mem_cards_layout.addStretch(1)

    def _refresh_hardware_tabs(self) -> None:
        import platform
        import shutil

        root = self._config.root if self._config else Path.cwd()
        usage = shutil.disk_usage(root)
        self._storage_text.setPlainText(
            f"Primary Volume ({root.drive or root}):\n"
            f"  Free:  {usage.free / (1024**3):.1f} GB\n"
            f"  Used:  {usage.used / (1024**3):.1f} GB\n"
            f"  Total: {usage.total / (1024**3):.1f} GB\n\n"
            "Click 'Open Storage Dialog' or say 'storage health' for full SMART & drive wear details."
        )
        self._system_text.setPlainText(
            f"OS: {platform.system()} {platform.release()} ({platform.machine()})\n"
            f"Processor: {platform.processor() or 'Unknown'}\n\n"
            "Click 'System Dialog' or 'Temps Dialog' (or ask by voice) for live CPU/GPU/RAM/temps."
        )

    def _refresh_forensics_tab(self) -> None:
        self._forensics_list.clear()
        tasks = [t for t in self._db.search_tasks("", limit=100) if "forensic" in t.action.lower()]
        if not tasks:
            self._forensics_list.addItem("No forensic scans run yet. Use the buttons above to run a read-only scan.")
        else:
            for t in tasks[:25]:
                self._forensics_list.addItem(f"[{t.timestamp}] {t.target or 'network'}: {t.summary}")

    def _refresh_usage_tab(self) -> None:
        if self._usage is None:
            self._usage_text.setPlainText("Token usage tracker initializes with JoeBrain.")
            return
        idx = self._usage_range.currentIndex() if hasattr(self, "_usage_range") else 0
        days = {0: 1, 1: 7, 2: 30, 3: 0}.get(idx, 1)
        self._usage_text.setPlainText(self._usage.format_report(days=days))

    # ── Actions ──────────────────────────────────────────────────────────────

    def _export_chats_markdown(self) -> None:
        query = self._search.text().strip() if hasattr(self, "_search") else ""
        md = self._db.export_markdown(query)
        default_dir = str((self._config.root / "logs") if self._config else Path.cwd())
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export Chat History", str(Path(default_dir) / "joe_chats.md"), "Markdown (*.md)"
        )
        if path_str:
            Path(path_str).write_text(md, encoding="utf-8")

    def _delete_selected_chat(self) -> None:
        item = self._conv_list.currentItem()
        if item is None:
            return
        meta = item.data(Qt.ItemDataRole.UserRole)
        if not meta:
            return
        kind, ident = meta
        if kind == "msg":
            if self._db.delete_conversation(int(ident)):
                self.refresh()
        elif kind == "day":
            ans = QMessageBox.question(
                self,
                "Delete Day",
                f"Delete all messages from {ident}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans == QMessageBox.StandardButton.Yes:
                self._db.delete_conversations_for_date(str(ident))
                self.refresh()

    def _add_fact(self) -> None:
        text, ok = QInputDialog.getText(self, "Add Memory Fact", "Fact to remember:")
        if ok and text.strip() and self._memory.add_fact(text.strip()):
            self.refresh()

    def _edit_memory_item(self, kind: str, ident: object, current: str) -> None:
        initial = current.split(": ", 1)[1] if kind == "person" and ": " in current else current
        text, ok = QInputDialog.getText(self, f"Edit {kind.title()}", "Update value:", text=initial)
        if not ok or not text.strip():
            return
        val = text.strip()
        changed = False
        if kind == "fact":
            changed = self._memory.update_fact(int(ident), val)
        elif kind == "micro":
            changed = self._memory.update_micro_detail(int(ident), val)
        elif kind == "person":
            changed = self._memory.update_person(str(ident), val)
        elif kind == "pattern":
            changed = self._memory.update_pattern(int(ident), val)
        elif kind == "loop":
            changed = self._memory.update_open_loop(int(ident), val)
        if changed:
            self.refresh()

    def _delete_memory_item(self, kind: str, ident: object) -> None:
        changed = False
        if kind == "fact":
            changed = self._memory.delete_fact(int(ident))
        elif kind == "micro":
            changed = self._memory.delete_micro_detail(int(ident))
        elif kind == "person":
            changed = self._memory.delete_person(str(ident))
        elif kind == "pattern":
            changed = self._memory.delete_pattern(int(ident))
        elif kind == "loop":
            changed = self._memory.delete_open_loop(int(ident))
        elif kind == "mood":
            changed = self._memory.delete_mood(int(ident))
        if changed:
            self.refresh()

    def _clear_all_memory(self) -> None:
        ans = QMessageBox.question(
            self,
            "Clear All Memory",
            "Delete all stored facts, micro-details, people, patterns, open loops, and moods?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ans == QMessageBox.StandardButton.Yes:
            self._memory.clear()
            self.refresh()

    def _export_usage_csv(self) -> None:
        if self._usage is None:
            return
        default_dir = str((self._config.root / "logs") if self._config else Path.cwd())
        path_str, _ = QFileDialog.getSaveFileName(
            self, "Export Token Usage CSV", str(Path(default_dir) / "joe_usage.csv"), "CSV (*.csv)"
        )
        if path_str:
            Path(path_str).write_text(self._usage.export_csv(), encoding="utf-8")

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self.closed.emit()

    def closeEvent(self, event) -> None:
        self.closed.emit()
        super().closeEvent(event)

    def _save_settings(self) -> None:
        if self._config is None:
            return
        cfg_path = self._config.config_path
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.is_file() else {}
            if not isinstance(raw, dict):
                raw = {}
            for section in ("llm", "tts", "stt", "conversation", "audio", "wake_word"):
                if not isinstance(raw.get(section), dict):
                    raw[section] = {}
            raw["llm"]["provider"] = self._set_llm_provider.currentText()
            raw["llm"]["model"] = self._set_llm_model.currentText().strip()
            raw["tts"]["enabled"] = self._set_tts_enabled.isChecked()
            raw["tts"]["provider"] = self._set_tts_provider.currentText()
            raw["tts"]["speed"] = round(self._set_tts_speed.value(), 2)
            raw["stt"]["language_hint"] = self._set_stt_lang.text().strip()
            raw["stt"]["romanize_with_gemini"] = self._romanize.isChecked()
            raw["conversation"]["temperature"] = round(self._set_temp.value(), 2)
            raw["audio"]["input_device"] = self._set_mic_device.currentData()
            raw["audio"]["max_gain"] = round(self._set_mic_gain.value(), 2)
            raw["audio"]["noise_reduction"] = self._reduce_noise.isChecked()
            raw["audio"]["vad_floor"] = round(self._set_mic_floor.value(), 4)
            raw["audio"]["silence_end_seconds"] = round(self._set_mic_silence.value(), 2)
            raw["wake_word"]["sensitivity"] = round(self._set_wake_sensitivity.value(), 2)
            cfg_path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
            import dataclasses

            object.__setattr__(
                self._config,
                "llm",
                dataclasses.replace(
                    self._config.llm,
                    provider=raw["llm"]["provider"],
                    model=raw["llm"]["model"] or self._config.llm.model,
                ),
            )
            QMessageBox.information(self, "Settings Saved", "Saved to config.json. Restart Joe to apply microphone changes.")
        except (OSError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, "Save Failed", f"Could not save config.json: {exc}")

    # Dragging
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_offset = None
        event.accept()
