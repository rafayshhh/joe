"""Sci-fi hardware diagnostic dialogs for Storage Health, Temperatures, and System Specs."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from joe.actions.system_specs import HardwareDialogPlan
from joe.ui import theme

_STATUS_COLORS = {
    "green": "#50fa7b",
    "amber": "#ffb86c",
    "red": "#ff5555",
}


class HardwareDiagnosticDialog(QDialog):
    """Frameless sci-fi dialog rendering Storage Health, Temperatures, or System Properties."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(620, 460)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._root = QWidget(self)
        self._root.setObjectName("hwRoot")
        self._root.setStyleSheet(
            f"""
            QWidget#hwRoot {{
                background: rgba(10, 10, 14, 246);
                border: 2px solid {theme.ACCENT};
                border-radius: 12px;
            }}
            QFrame#hwCard {{
                background: rgba(22, 14, 18, 220);
                border: 1px solid {theme.BORDER_SUBTLE};
                border-radius: 8px;
            }}
            QPushButton#hwClose {{
                background: {theme.BACKGROUND_ALT};
                color: {theme.ACCENT};
                border: 1px solid {theme.ACCENT};
                border-radius: 6px;
                padding: 5px 14px;
                font-family: Consolas, monospace;
            }}
            QPushButton#hwClose:hover {{
                background: {theme.ACCENT};
                color: {theme.BACKGROUND};
            }}
            """
        )
        outer.addWidget(self._root)

        lay = QVBoxLayout(self._root)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        hdr = QHBoxLayout()
        self._title_lbl = QLabel("HARDWARE DIAGNOSTICS", self._root)
        self._title_lbl.setStyleSheet(
            f"color: {theme.ACCENT}; font-family: Consolas, monospace; font-size: 13px; font-weight: bold; letter-spacing: 1px;"
        )
        hdr.addWidget(self._title_lbl)
        hdr.addStretch(1)
        close_btn = QPushButton("CLOSE", self._root)
        close_btn.setObjectName("hwClose")
        close_btn.clicked.connect(self.hide)
        hdr.addWidget(close_btn)
        lay.addLayout(hdr)

        self._admin_lbl = QLabel("", self._root)
        self._admin_lbl.setWordWrap(True)
        self._admin_lbl.setStyleSheet("color: #ffb86c; font-size: 11px;")
        self._admin_lbl.hide()
        lay.addWidget(self._admin_lbl)

        self._scroll = QScrollArea(self._root)
        self._scroll.setWidgetResizable(True)
        self._scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self._body = QWidget(self._scroll)
        self._body_lay = QVBoxLayout(self._body)
        self._body_lay.setSpacing(8)
        self._scroll.setWidget(self._body)
        lay.addWidget(self._scroll, 1)

    def show_plan(self, plan: HardwareDialogPlan) -> None:
        self._title_lbl.setText(plan.title)
        if plan.admin_note:
            self._admin_lbl.setText(f"Note: {plan.admin_note}")
            self._admin_lbl.show()
        else:
            self._admin_lbl.hide()

        while self._body_lay.count():
            item = self._body_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if plan.kind == "storage":
            self._render_storage(plan.payload)
        elif plan.kind == "temperatures":
            self._render_temperatures(plan.payload)
        else:
            self._render_system(plan.payload)
        self._body_lay.addStretch(1)

        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            self.move(geo.center().x() - self.width() // 2, geo.center().y() - self.height() // 2)
        self.show()
        self.raise_()

    def _add_card(self, title: str, body: str, status: str | None = None) -> None:
        card = QFrame(self._body)
        card.setObjectName("hwCard")
        box = QVBoxLayout(card)
        box.setContentsMargins(10, 8, 10, 8)
        box.setSpacing(3)

        top = QHBoxLayout()
        t_lbl = QLabel(title, card)
        t_lbl.setStyleSheet(f"color: {theme.TEXT}; font-family: Consolas, monospace; font-size: 12px; font-weight: bold;")
        top.addWidget(t_lbl)
        top.addStretch(1)
        if status:
            col = _STATUS_COLORS.get(status, theme.ACCENT)
            badge = QLabel(status.upper(), card)
            badge.setStyleSheet(
                f"color: {col}; border: 1px solid {col}; border-radius: 4px; padding: 1px 7px; font-family: Consolas, monospace; font-size: 10px;"
            )
            top.addWidget(badge)
        box.addLayout(top)

        b_lbl = QLabel(body, card)
        b_lbl.setWordWrap(True)
        b_lbl.setStyleSheet(f"color: {theme.TEXT_DIM}; font-family: Consolas, monospace; font-size: 11px;")
        box.addWidget(b_lbl)
        self._body_lay.addWidget(card)

    def _render_storage(self, payload: dict) -> None:
        for d in payload.get("devices", []):
            self._add_card(
                f"{d.get('model', 'Unknown')} [{d.get('type', 'Drive')} · {d.get('size_gb', '?')} GB]",
                f"Health: {d.get('health', 'N/A')} | Wear: {d.get('wear', 'N/A')} | Power-On: {d.get('power_on_hours', 'N/A')} | Temp: {d.get('temp', 'N/A')} | Warnings: {d.get('warnings', '0')}",
                status=d.get("status", "green"),
            )
        for v in payload.get("volumes", []):
            self._add_card(
                f"Volume {v.get('mount', '?')} ({v.get('fstype', '?')})",
                f"Used: {v.get('used_gb', '?')} GB | Free: {v.get('free_gb', '?')} GB | Total: {v.get('total_gb', '?')} GB",
            )

    def _render_temperatures(self, payload: dict) -> None:
        self._add_card("CPU Temperature", str(payload.get("cpu", "N/A")))
        self._add_card("GPU Temperature", str(payload.get("gpu", "N/A")))
        for d in payload.get("drives", []):
            self._add_card(f"Drive: {d.get('model', 'Unknown')}", f"Temperature: {d.get('temp', 'N/A')}", status=d.get("status"))

    def _render_system(self, payload: dict) -> None:
        for label, key in (
            ("OS", "os"),
            ("CPU", "cpu"),
            ("RAM", "ram"),
            ("GPU / VRAM", "gpu"),
            ("Motherboard", "motherboard"),
            ("BIOS", "bios"),
            ("Uptime", "uptime"),
        ):
            self._add_card(label, str(payload.get(key, "Unknown")))
        adapters = payload.get("adapters", [])
        if adapters:
            lines = "\n".join(f"{a.get('name', 'Adapter')}: {a.get('ip', 'N/A')}" for a in adapters)
            self._add_card("Network Adapters & IP", lines)
