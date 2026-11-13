"""Dark and light themes expressed as a palette plus one generated stylesheet."""

import tempfile
from pathlib import Path

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QApplication

DARK = {
    "bg": "#15171b",
    "panel": "#1d2025",
    "field": "#262a31",
    "hover": "#313741",
    "text": "#e7e9ec",
    "muted": "#9099a6",
    "accent": "#45c8ff",
    "accent_hover": "#78d9ff",
    "accent_text": "#04202c",
    "border": "#2f343c",
    "canvas": "#0e1013",
    "keyframe": "#ffb84d",
    "danger": "#ff5d6c",
    "success": "#52d273",
}
LIGHT = {
    "bg": "#eef0f4",
    "panel": "#ffffff",
    "field": "#f2f4f7",
    "hover": "#e3e7ee",
    "text": "#1b1f26",
    "muted": "#667085",
    "accent": "#0a84c6",
    "accent_hover": "#0b97e0",
    "accent_text": "#ffffff",
    "border": "#d6dbe4",
    "canvas": "#dfe3ea",
    "keyframe": "#d9840b",
    "danger": "#d92d3f",
    "success": "#1d9e4a",
}
THEMES = {"dark": DARK, "light": LIGHT}
JOB_COLORS = (
    "#45c8ff",
    "#ffb84d",
    "#a78bfa",
    "#52d273",
    "#ff6b81",
    "#37cfc5",
    "#f2df4e",
    "#f08cdd",
)

_current = "dark"


def palette() -> dict[str, str]:
    return THEMES[_current]


def current_theme() -> str:
    return _current


def system_theme(app: QApplication) -> str:
    try:
        scheme = app.styleHints().colorScheme()
        return "light" if scheme == Qt.ColorScheme.Light else "dark"
    except AttributeError:  # Qt < 6.5
        return "dark"


def _arrow(color: str) -> str:
    """Render a small chevron once per colour; QSS can only reference files."""
    directory = Path(tempfile.gettempdir()) / "video-reframer-theme"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"arrow-{color.lstrip('#')}.png"
    if not path.exists():
        image = QImage(24, 16, QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(color), 2.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline([QPointF(6, 5), QPointF(12, 11), QPointF(18, 5)])
        painter.end()
        image.save(str(path))
    return path.as_posix()


def stylesheet(p: dict[str, str]) -> str:
    arrow = _arrow(p["muted"])
    return f"""
* {{ outline: 0; }}
QWidget {{ background: {p['bg']}; color: {p['text']}; font-size: 13px; }}
QMainWindow, QDialog {{ background: {p['bg']}; }}
QToolTip {{ background: {p['panel']}; color: {p['text']}; border: 1px solid {p['border']};
    padding: 4px 6px; border-radius: 4px; }}
QLabel {{ background: transparent; }}
QLabel#title {{ font-size: 17px; font-weight: 700; }}
QLabel#version {{ color: {p['muted']}; font-size: 11px; }}
QLabel#muted {{ color: {p['muted']}; }}
QLabel#metadata {{ color: {p['accent']}; }}
QLabel#section {{ color: {p['muted']}; font-size: 11px; font-weight: 700; }}
QLabel#status {{ color: {p['muted']}; }}
QFrame#card {{ background: {p['panel']}; border: 1px solid {p['border']}; border-radius: 12px; }}
QFrame#card QLabel, QFrame#card QWidget#flat, QStackedWidget, QTabWidget {{ background: transparent; }}
QWidget#flat {{ background: transparent; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {p['field']}; border: 1px solid {p['border']}; border-radius: 8px;
    padding: 6px 10px; min-height: 18px; selection-background-color: {p['accent']};
    selection-color: {p['accent_text']}; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QComboBox:on {{
    border: 1px solid {p['accent']}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {p['muted']}; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{ image: url({arrow}); width: 12px; height: 8px; }}
QComboBox QAbstractItemView {{ background: {p['panel']}; border: 1px solid {p['border']};
    selection-background-color: {p['accent']}; selection-color: {p['accent_text']};
    padding: 4px; outline: 0; }}

QPushButton {{ background: {p['field']}; border: 1px solid {p['border']}; border-radius: 8px;
    padding: 7px 14px; }}
QPushButton:hover {{ background: {p['hover']}; }}
QPushButton:pressed {{ background: {p['border']}; }}
QPushButton:disabled {{ color: {p['muted']}; background: {p['panel']}; }}
QPushButton[accent="true"] {{ background: {p['accent']}; color: {p['accent_text']};
    border: none; font-weight: 700; padding: 11px 14px; }}
QPushButton[accent="true"]:hover {{ background: {p['accent_hover']}; }}
QPushButton[accent="true"]:disabled {{ background: {p['field']}; color: {p['muted']}; }}
QPushButton:checked {{ background: {p['accent']}; color: {p['accent_text']}; border: 1px solid {p['accent']}; font-weight: 600; }}
QPushButton[danger="true"] {{ color: {p['danger']}; }}
QPushButton[ghost="true"] {{ background: transparent; border: 1px solid transparent; }}
QPushButton[ghost="true"]:hover {{ background: {p['hover']}; }}
QPushButton[ghost="true"][active="true"] {{ color: {p['accent']}; }}

QTabWidget::pane {{ border: none; background: transparent; top: -1px; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{ background: transparent; color: {p['muted']}; padding: 8px 14px;
    border: none; border-bottom: 2px solid transparent; margin-right: 2px; font-weight: 600; }}
QTabBar::tab:hover {{ color: {p['text']}; }}
QTabBar::tab:selected {{ color: {p['accent']}; border-bottom: 2px solid {p['accent']}; }}

QListWidget {{ background: {p['field']}; border: 1px solid {p['border']}; border-radius: 8px;
    padding: 4px; font-family: Consolas, 'Cascadia Mono', monospace; font-size: 12px; }}
QListWidget::item {{ padding: 5px 6px; border-radius: 5px; }}
QListWidget::item:hover {{ background: {p['hover']}; }}
QListWidget::item:selected {{ background: {p['accent']}; color: {p['accent_text']}; }}

QTableWidget {{ background: {p['panel']}; border: 1px solid {p['border']}; border-radius: 8px;
    gridline-color: transparent; selection-background-color: {p['hover']};
    selection-color: {p['text']}; }}
QTableWidget::item {{ padding: 6px; border: none; }}
QHeaderView::section {{ background: {p['field']}; color: {p['muted']}; border: none;
    padding: 6px 8px; font-weight: 700; }}

QProgressBar {{ background: {p['field']}; border: none; border-radius: 5px; height: 10px;
    text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {p['accent']}; border-radius: 5px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p['hover']}; border-radius: 4px; min-height: 28px; }}
QScrollBar::handle:vertical:hover {{ background: {p['muted']}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p['hover']}; border-radius: 4px; min-width: 28px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 10px; }}
QMenu {{ background: {p['panel']}; border: 1px solid {p['border']}; border-radius: 8px;
    padding: 6px; }}
QMenu::item {{ padding: 7px 22px; border-radius: 5px; }}
QMenu::item:selected {{ background: {p['accent']}; color: {p['accent_text']}; }}
QMenu::separator {{ height: 1px; background: {p['border']}; margin: 5px 8px; }}
QMessageBox {{ background: {p['panel']}; }}
"""


def apply_theme(app: QApplication, name: str) -> None:
    global _current
    _current = name if name in THEMES else "dark"
    app.setStyle("Fusion")
    font = QFont()
    font.setFamilies(["Segoe UI Variable", "Segoe UI", "SF Pro Text", "Inter", "Ubuntu", "Sans Serif"])
    font.setPointSizeF(9.5)
    app.setFont(font)
    app.setStyleSheet(stylesheet(THEMES[_current]))
