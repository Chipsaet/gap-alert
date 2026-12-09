"""Frameless always-on-top alert window."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from config import AppConfig
from models import DIRECTION_LABELS, AlertRecord
from time_utils import format_utc_epoch

ALERT_WINDOW_RATIO = 0.8


class AlertWindow(QWidget):
    """Large visual alarm. One instance is shown at a time by MainWindow."""

    closed = Signal(bool)  # test mode: user asked to send Telegram too

    def __init__(
        self,
        record: AlertRecord,
        config: AppConfig,
        is_test: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._record = record
        self._config = config
        self._is_test = is_test
        self._closing = False
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("آلارم گپ قیمتی")
        self._build_ui()
        self._auto_close = QTimer(self)
        self._auto_close.setSingleShot(True)
        self._auto_close.timeout.connect(self.close)
        self._auto_close.start(max(1, config.alert_duration_sec) * 1000)

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        record = self._record
        background = (
            self._config.alert_color_bull
            if record.direction == "bull"
            else self._config.alert_color_bear
        )
        self.setStyleSheet(
            f"QWidget {{ background-color: {background}; color: white; }}"
            "QLabel { background: transparent; }"
            "QCheckBox { background: transparent; font-size: 18px; padding: 8px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(48, 36, 48, 36)
        layout.setSpacing(14)

        title = QLabel("آلارم گپ قیمتی")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 26px; font-weight: bold; color: rgba(255,255,255,0.85);")

        direction = QLabel(
            ("▲ " if record.direction == "bull" else "▼ ")
            + DIRECTION_LABELS.get(record.direction, record.direction)
        )
        direction.setAlignment(Qt.AlignmentFlag.AlignCenter)
        direction.setStyleSheet("font-size: 76px; font-weight: 900;")

        symbol = QLabel(f"{record.symbol}  •  {record.htf}")
        symbol.setAlignment(Qt.AlignmentFlag.AlignCenter)
        symbol.setStyleSheet("font-size: 34px; font-weight: bold;")

        price_range = QLabel(f"{record.low:,.5f}  ←  {record.high:,.5f}")
        price_range.setAlignment(Qt.AlignmentFlag.AlignCenter)
        price_range.setStyleSheet("font-size: 44px; font-weight: bold;")
        price_range.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        details = QLabel(
            f"اندازهٔ گپ: <b>{record.size:,.5f}$</b>"
            f" &nbsp;&nbsp;|&nbsp;&nbsp; سطح ابطال: <b>{record.fail_level:,.5f}</b>"
        )
        details.setAlignment(Qt.AlignmentFlag.AlignCenter)
        details.setStyleSheet("font-size: 26px;")

        timestamp = QLabel(
            f"زمان: {format_utc_epoch(record.created_at, self._config.timezone)}"
            f"  ({self._config.timezone})"
        )
        timestamp.setAlignment(Qt.AlignmentFlag.AlignCenter)
        timestamp.setStyleSheet("font-size: 20px; color: rgba(255,255,255,0.9);")

        self._test_telegram = QCheckBox("ارسال تلگرام هم شود")
        self._test_telegram.setVisible(self._is_test)
        self._test_telegram.setLayoutDirection(Qt.LayoutDirection.RightToLeft)

        dismiss = QPushButton("تأیید / Dismiss")
        dismiss.setMinimumHeight(64)
        dismiss.setStyleSheet(
            "QPushButton { background: white; color: #111; border: none; "
            "border-radius: 10px; font-size: 26px; font-weight: bold; }"
            "QPushButton:hover { background: #E8E8E8; }"
        )
        dismiss.clicked.connect(self.close)

        layout.addStretch(1)
        layout.addWidget(title)
        layout.addWidget(direction)
        layout.addWidget(symbol)
        layout.addWidget(price_range)
        layout.addWidget(details)
        layout.addWidget(timestamp)
        layout.addWidget(self._test_telegram, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addSpacing(12)
        layout.addWidget(dismiss)
        layout.addStretch(1)

    # ------------------------------------------------------------------
    def show_alert(self) -> None:
        """Show fullscreen or as a large centered window."""
        if self._config.alert_display_mode == "large_center":
            screen = self.screen()
            if screen is not None:
                available = screen.availableGeometry()
                width = int(available.width() * ALERT_WINDOW_RATIO)
                height = int(available.height() * ALERT_WINDOW_RATIO)
                self.resize(width, height)
                self.move(available.center().x() - width // 2, available.center().y() - height // 2)
            self.show()
        else:
            self.showFullScreen()
        self.raise_()
        self.activateWindow()

    def wants_telegram(self) -> bool:
        return self._is_test and self._test_telegram.isChecked()

    # ------------------------------------------------------------------
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._closing:
            self._closing = True
            self._auto_close.stop()
            self.closed.emit(self.wants_telegram())
        event.accept()
