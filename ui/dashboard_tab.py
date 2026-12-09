"""Dashboard tab: connection state, controls, active gaps and live log."""
from __future__ import annotations

import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from config import AppConfig
from models import DIRECTION_LABELS, ActiveGap
from notifier import telegram_readiness
from time_utils import format_server_epoch, format_utc_epoch
from ui.theme import GREEN, MUTED, RED, YELLOW

LOG_COLORS = {
    "DEBUG": MUTED,
    "INFO": GREEN,
    "WARNING": YELLOW,
    "ERROR": RED,
    "CRITICAL": RED,
}
STATUS_DOT_SIZE = 16


class DashboardTab(QWidget):
    """Live dashboard with Start/Stop and a colored log."""

    start_requested = Signal()
    stop_requested = Signal()
    test_alert_requested = Signal()

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._config = config
        self._build_ui()

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        status_box = QGroupBox("وضعیت")
        status_layout = QGridLayout(status_box)
        status_layout.setHorizontalSpacing(18)
        status_layout.setVerticalSpacing(8)

        self._status_dot = QLabel()
        self._status_dot.setFixedSize(STATUS_DOT_SIZE, STATUS_DOT_SIZE)
        self._status_text = QLabel("متصل نشده")
        self._symbol_label = QLabel(f"نماد: {self._config.symbol}")
        self._htf_label = QLabel(f"HTF: {self._config.htf}")
        self._last_check_label = QLabel("آخرین بررسی: —")
        self._telegram_label = QLabel("تلگرام: تنظیم نشده")

        status_layout.addWidget(QLabel("MT5:"), 0, 0)
        status_layout.addWidget(self._status_dot, 0, 1)
        status_layout.addWidget(self._status_text, 0, 2)
        status_layout.addWidget(self._symbol_label, 0, 3)
        status_layout.addWidget(self._htf_label, 0, 4)
        status_layout.addWidget(self._last_check_label, 0, 5)
        status_layout.addWidget(self._telegram_label, 0, 6)
        status_layout.setColumnStretch(6, 1)

        button_row = QHBoxLayout()
        self._start_button = QPushButton("شروع")
        self._start_button.setObjectName("primary")
        self._stop_button = QPushButton("توقف")
        self._stop_button.setObjectName("danger")
        self._stop_button.setEnabled(False)
        self._test_button = QPushButton("تست آلارم")
        self._start_button.clicked.connect(self.start_requested.emit)
        self._stop_button.clicked.connect(self.stop_requested.emit)
        self._test_button.clicked.connect(self.test_alert_requested.emit)
        button_row.addWidget(self._start_button)
        button_row.addWidget(self._stop_button)
        button_row.addWidget(self._test_button)
        button_row.addStretch(1)
        status_layout.addLayout(button_row, 1, 0, 1, 7)
        layout.addWidget(status_box)

        self._active_table = QTableWidget(0, 6)
        self._active_table.setHorizontalHeaderLabels(
            ["جهت", "Low", "High", "اندازه", "سطح ابطال", "زمان شکل‌گیری"]
        )
        self._active_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._active_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._active_table.setAlternatingRowColors(True)
        self._active_table.verticalHeader().setVisible(False)
        self._active_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        active_box = QGroupBox("گپ‌های فعال")
        active_layout = QVBoxLayout(active_box)
        active_layout.addWidget(self._active_table)
        self._active_count = QLabel("تعداد: 0")
        active_layout.addWidget(self._active_count)
        layout.addWidget(active_box, 2)

        log_box = QGroupBox("لاگ زنده")
        log_layout = QVBoxLayout(log_box)
        self._log_view = QTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.document().setMaximumBlockCount(2000)
        self._log_view.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        log_layout.addWidget(self._log_view)
        layout.addWidget(log_box, 3)

        self.set_mt5_status(False, "MT5 متصل نیست")
        self.set_config(self._config)

    # ------------------------------------------------------------------
    def set_mt5_status(self, connected: bool, message: str = "") -> None:
        color = GREEN if connected else RED
        self._status_dot.setStyleSheet(
            f"background-color: {color}; border-radius: {STATUS_DOT_SIZE // 2}px;"
        )
        self._status_text.setText(message or ("متصل" if connected else "قطع"))
        self._status_text.setStyleSheet(f"color: {color}; font-weight: bold;")

    def set_running(self, running: bool) -> None:
        self._start_button.setEnabled(not running)
        self._stop_button.setEnabled(running)

    def set_context(self, symbol: str, htf: str) -> None:
        self._symbol_label.setText(f"نماد: {symbol}")
        self._htf_label.setText(f"HTF: {htf}")

    def set_config(self, config: AppConfig) -> None:
        self._config = config
        self.set_context(config.symbol, config.htf)
        self._update_telegram_status()

    def _update_telegram_status(self) -> None:
        ready, status = telegram_readiness(self._config)
        if ready:
            color = GREEN
        elif status == "تنظیم نشده":
            color = MUTED
        else:
            color = YELLOW
        self._telegram_label.setText(f"تلگرام: {status}")
        self._telegram_label.setStyleSheet(f"color: {color}; font-weight: bold;")

    def set_last_check(self, epoch: int) -> None:
        self._last_check_label.setText(
            f"آخرین بررسی: {format_utc_epoch(epoch, self._config.timezone)}"
        )

    def update_active_gaps(self, gaps: list[ActiveGap]) -> None:
        table = self._active_table
        table.setRowCount(len(gaps))
        for row, active in enumerate(gaps):
            gap = active.gap
            direction = DIRECTION_LABELS.get(gap.direction, gap.direction)
            values = [
                direction,
                f"{gap.low:,.5f}",
                f"{gap.high:,.5f}",
                f"{gap.size:,.5f}",
                f"{gap.fail_level:,.5f}",
                format_server_epoch(
                    gap.formed_at,
                    self._config.timezone,
                    self._config.broker_offset_minutes,
                ),
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if column == 0:
                    item.setForeground(
                        QColor(GREEN if gap.is_bull else RED)
                    )
                table.setItem(row, column, item)
        self._active_count.setText(f"تعداد: {len(gaps)}")

    def append_log(self, level: str, message: str) -> None:
        color = LOG_COLORS.get(level.upper(), MUTED)
        safe = html.escape(message).replace("\n", "<br>")
        self._log_view.append(
            f'<span style="color:{color};">{safe}</span>'
        )
        scrollbar = self._log_view.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def clear_log(self) -> None:
        self._log_view.clear()
