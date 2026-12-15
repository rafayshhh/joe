"""Obsidian Black & Crimson Red noir theme for Joe's UI."""

BACKGROUND = "#0B0809"
BACKGROUND_GLASS = "rgba(10, 10, 14, 242)"
BACKGROUND_ALT = "#10090B"
OBSIDIAN_CARD = "#201216"
OBSIDIAN_USER = "#1a0b11"
OBSIDIAN_HEADER = "#0d090c"
BORDER = "#920F25"        # crimson red rim
BORDER_SUBTLE = "#3d1520" # subtle dark crimson divider
ACCENT = "#DC3554"        # bright scarlet highlight
ACCENT_SOFT = "rgba(255, 59, 78, 0.14)"
BORDER_SOFT = "rgba(225, 29, 72, 0.22)"
CRIMSON_GLOW = "rgba(225, 29, 72, 0.28)"
TEXT = "#F5EEEE"          # crisp warm-white
TEXT_DIM = "#C2A8AD"      # muted ash-rose

RADIUS = 12
PADDING = 12
TAIL_HEIGHT = 10
MAX_BUBBLE_WIDTH = 290

INPUT_STYLE = f"""
QLineEdit {{
    background: {BACKGROUND_GLASS};
    color: {TEXT};
    border: 2px solid {ACCENT};
    border-radius: {RADIUS}px;
    padding: 8px 12px;
    font-size: 13px;
    selection-background-color: {BORDER};
    selection-color: {TEXT};
}}
"""

DIALOGUE_STYLE = f"""
QWidget#dialogueRoot {{
    background: {BACKGROUND_GLASS};
    border: 2px solid {BORDER};
    border-radius: {RADIUS}px;
}}
QLabel#dialogueHeader {{
    color: {ACCENT};
    font-size: 11px;
    font-weight: bold;
    letter-spacing: 1px;
}}
QLabel#dialogueText {{
    color: {TEXT};
    font-size: 13px;
    line-height: 1.35;
}}
QPushButton#dialogueClose {{
    background: transparent;
    color: {TEXT_DIM};
    border: none;
    font-size: 13px;
    padding: 0 4px;
}}
QPushButton#dialogueClose:hover {{
    color: {ACCENT};
}}
"""

LIST_WINDOW_STYLE = f"""
QWidget#resultsRoot {{
    background: {BACKGROUND};
    border: 2px solid {BORDER};
    border-radius: {RADIUS}px;
}}
QLabel#resultsTitle {{
    color: {ACCENT};
    font-size: 13px;
    font-weight: bold;
    padding: 2px;
}}
QLabel#resultsHint {{
    color: {TEXT_DIM};
    font-size: 11px;
    padding: 2px;
}}
QListWidget {{
    background: {BACKGROUND_ALT};
    color: {TEXT};
    border: 1px solid {BORDER_SUBTLE};
    border-radius: 6px;
    font-size: 12px;
    outline: none;
}}
QListWidget::item {{ padding: 5px 6px; }}
QListWidget::item:selected {{ background: {BORDER}; color: {TEXT}; }}
QPushButton {{
    background: {BACKGROUND_ALT};
    color: {TEXT};
    border: 1px solid {ACCENT};
    border-radius: 6px;
    padding: 6px 12px;
    font-size: 12px;
}}
QPushButton:hover {{ background: {ACCENT}; color: {BACKGROUND}; }}
"""

STUDIO_STYLE = f"""
QLabel, QCheckBox {{ color: {TEXT}; font: 13px "Segoe UI"; }}
QLabel#studioTitle {{ font: bold 24px Georgia; }}
QLabel#readout {{ color: {TEXT_DIM}; font: 12px Consolas; }}
QFrame#stage {{ background: {OBSIDIAN_CARD}; border: 1px solid {BORDER_SUBTLE}; border-radius: {RADIUS}px; }}
QComboBox, QSpinBox, QLineEdit, QPushButton {{
  background: {BACKGROUND_ALT}; color: {TEXT}; font: 13px "Segoe UI";
  padding: 5px 9px; border: 1px solid #65404a; border-radius: 6px; min-height: 18px;
}}
QComboBox QAbstractItemView {{ background: {OBSIDIAN_CARD}; color: {TEXT}; selection-background-color: {BORDER}; }}
QCheckBox::indicator:unchecked {{ background: {BACKGROUND_ALT}; border: 1px solid {TEXT_DIM}; border-radius: 3px; }}
QPushButton#primary {{ background: {BORDER}; border-color: {ACCENT}; font-weight: bold; }}
QPushButton:hover, QSpinBox:focus, QLineEdit:focus, QComboBox:focus, QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: {TEXT_DIM}; background: {OBSIDIAN_CARD}; }}
"""
