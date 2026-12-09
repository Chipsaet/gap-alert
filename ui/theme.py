"""Dark theme, palette, app font and small native Windows touches."""
from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QWidget

BG = "#0F1115"
SURFACE = "#171A21"
SURFACE_ALT = "#1F232C"
BORDER = "#2C3240"
TEXT = "#E6E8EC"
MUTED = "#9AA3B2"
ACCENT = "#4F8EF7"
GREEN = "#2ECC71"
RED = "#FF5C5C"
YELLOW = "#F4C542"

DARK_QSS = f"""
QWidget {{
    color: {TEXT};
}}
QMainWindow, QDialog {{
    background: {BG};
}}
QTabWidget::pane {{
    border: 1px solid {BORDER};
    border-radius: 8px;
    background: {SURFACE};
    top: -1px;
}}
QTabBar::tab {{
    background: {SURFACE_ALT};
    color: {MUTED};
    padding: 10px 22px;
    margin-left: 2px;
    border-top-right-radius: 8px;
    border-top-left-radius: 8px;
}}
QTabBar::tab:selected {{
    background: {SURFACE};
    color: {TEXT};
    border-bottom: 2px solid {ACCENT};
}}
QGroupBox {{
    border: 1px solid {BORDER};
    border-radius: 8px;
    margin-top: 14px;
    padding: 12px;
    font-weight: bold;
    background: {SURFACE};
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    right: 14px;
    padding: 0 6px;
    color: {ACCENT};
}}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QTextEdit, QPlainTextEdit {{
    background: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 6px 8px;
    selection-background-color: {ACCENT};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QDateEdit:focus {{
    border: 1px solid {ACCENT};
}}
QComboBox QAbstractItemView {{
    background: {SURFACE_ALT};
    border: 1px solid {BORDER};
    selection-background-color: {ACCENT};
}}
QPushButton {{
    background: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 7px 16px;
}}
QPushButton:hover {{
    border-color: {ACCENT};
}}
QPushButton:pressed {{
    background: {BORDER};
}}
QPushButton:disabled {{
    color: {MUTED};
    background: {SURFACE};
}}
QPushButton#primary {{
    background: {ACCENT};
    color: white;
    border: none;
    font-weight: bold;
}}
QPushButton#danger {{
    background: #8E2A2A;
    color: white;
    border: none;
}}
QTableWidget, QTableView {{
    background: {SURFACE};
    alternate-background-color: {SURFACE_ALT};
    border: 1px solid {BORDER};
    border-radius: 6px;
    gridline-color: {BORDER};
    selection-background-color: #2E4C7A;
}}
QHeaderView::section {{
    background: {SURFACE_ALT};
    color: {MUTED};
    padding: 8px;
    border: none;
    border-left: 1px solid {BORDER};
    font-weight: bold;
}}
QCheckBox {{
    spacing: 8px;
}}
QSlider::groove:horizontal {{
    height: 5px;
    background: {BORDER};
    border-radius: 2px;
}}
QSlider::handle:horizontal {{
    background: {ACCENT};
    width: 16px;
    margin: -6px 0;
    border-radius: 8px;
}}
QScrollBar:vertical {{
    background: {SURFACE};
    width: 12px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {BORDER};
    min-height: 24px;
    border-radius: 5px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar:horizontal {{
    background: {SURFACE};
    height: 12px;
}}
QScrollBar::handle:horizontal {{
    background: {BORDER};
    min-width: 24px;
    border-radius: 5px;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
}}
QToolTip {{
    background: {SURFACE_ALT};
    color: {TEXT};
    border: 1px solid {BORDER};
}}
QMessageBox {{
    background: {SURFACE};
}}
"""


def _best_font() -> QFont:
    families = set(QFontDatabase.families())
    for name in (
        "Vazirmatn",
        "IRANSans",
        "Segoe UI Variable Text",
        "Segoe UI",
        "Tahoma",
    ):
        if name in families:
            return QFont(name, 10)
    return QFont("Tahoma", 10)


def set_windows_app_user_model_id(app_id: str = "Sina.OverlapGapAlarm") -> None:
    """Give the process its own taskbar identity instead of python.exe's."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except Exception:  # pragma: no cover - cosmetic Windows integration
        pass


def apply_native_window_frame(window: QWidget) -> None:
    """Enable Windows' dark title bar and rounded corners where supported."""
    if sys.platform != "win32":
        return
    try:
        hwnd = int(window.winId())
        dwm = ctypes.windll.dwmapi

        def set_dwm(attribute: int, value) -> None:
            dwm.DwmSetWindowAttribute(
                hwnd,
                attribute,
                ctypes.byref(value),
                ctypes.sizeof(value),
            )

        # Attribute 20 is current; 19 is the pre-20H1 fallback.
        for attribute in (20, 19):
            set_dwm(attribute, ctypes.c_int(1))
        caption = ctypes.c_uint(0x0015110F)  # COLORREF for #0F1115
        text = ctypes.c_uint(0x00FFFFFF)
        border = ctypes.c_uint(0x0040322C)  # COLORREF for #2C3240
        rounded = ctypes.c_uint(2)  # DWMWCP_ROUND
        for attribute, value in ((35, caption), (36, text), (34, border), (33, rounded)):
            try:
                set_dwm(attribute, value)
            except Exception:
                pass
    except Exception:  # pragma: no cover - older Windows or non-DWM session
        pass


def apply_dark_theme(app: QApplication) -> None:
    """Apply Fusion style, a dark palette, RTL direction and the app font."""
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BG))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(SURFACE))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(SURFACE_ALT))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(SURFACE_ALT))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(SURFACE_ALT))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.BrightText, QColor(RED))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(MUTED))
    app.setPalette(palette)
    app.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    app.setFont(_best_font())
    app.setStyleSheet(DARK_QSS)
