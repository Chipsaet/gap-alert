"""Main window: tab wiring, alert queue and engine lifecycle."""
from __future__ import annotations

import logging
import time
from collections import deque
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QMainWindow, QMessageBox, QTabWidget, QWidget

from config import AppConfig, ConfigError, save_config
from engine import EngineThread
from models import (
    DIRECTION_BEAR,
    DIRECTION_BULL,
    AlertRecord,
    Gap,
    HtfBar,
)
from mt5_client import Mt5Client
from notifier import (
    AlertSoundPlayer,
    TelegramNotifier,
    build_alert_message,
    telegram_readiness,
)
from storage import Storage
from ui.alert_window import AlertWindow
from ui.dashboard_tab import DashboardTab
from ui.history_tab import HistoryTab
from ui.log_bridge import LogBridge
from ui.settings_tab import SettingsTab

LOGGER = logging.getLogger(__name__)

ENGINE_STOP_TIMEOUT_MS = 5000
TEST_BASE_PRICE = 20_000.0
TEST_GAP_SIZE = 50.0
HTF_MILLISECONDS = 5 * 60 * 1000


class MainWindow(QMainWindow):
    """Owns the long-lived services and coordinates the three tabs."""

    def __init__(
        self,
        config: AppConfig,
        storage: Storage,
        mt5_client: Mt5Client,
        log_bridge: LogBridge,
        config_path: Path,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._storage = storage
        self._mt5 = mt5_client
        self._config_path = config_path
        self._engine: EngineThread | None = None
        self._closing = False
        self._alert_queue: deque[tuple[AlertRecord, bool]] = deque()
        self._current_alert: AlertWindow | None = None
        self._test_counter = 0
        self._telegram_disabled_warned = False

        self._sound = AlertSoundPlayer()
        self._telegram = TelegramNotifier(parent=self)
        self._telegram.update_config(config)
        self._telegram.result.connect(self._on_telegram_result)

        self.setWindowTitle("سیستم آلارم گپ قیمتی — Overlap Gap HTF")
        self.resize(1280, 820)
        self.setMinimumSize(1000, 680)
        self._build_ui()
        self._connect_signals(log_bridge)
        LOGGER.info("Application ready. Symbol=%s HTF=%s", config.symbol, config.htf)

    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self._tabs = QTabWidget()
        self._dashboard = DashboardTab(self._config)
        self._settings = SettingsTab(self._config, self._mt5)
        self._history = HistoryTab(self._storage, self._config)
        self._tabs.addTab(self._dashboard, "داشبورد")
        self._tabs.addTab(self._settings, "تنظیمات")
        self._tabs.addTab(self._history, "تاریخچهٔ آلارم‌ها")
        self.setCentralWidget(self._tabs)
        self._dashboard.update_active_gaps(
            self._storage.list_active_gaps(self._config.symbol, self._config.htf)
        )

    def _connect_signals(self, log_bridge: LogBridge) -> None:
        self._dashboard.start_requested.connect(self.start_engine)
        self._dashboard.stop_requested.connect(self.stop_engine)
        self._dashboard.test_alert_requested.connect(self.show_test_alert)
        self._settings.config_saved.connect(self.apply_config)
        self._tabs.currentChanged.connect(self._on_tab_changed)
        log_bridge.message.connect(self._dashboard.append_log)

    # ------------------------------------------------------------------
    # Config
    # ------------------------------------------------------------------
    def apply_config(self, config: AppConfig) -> None:
        """Persist and apply settings without restarting the process."""
        old_context = (self._config.symbol, self._config.htf)
        try:
            save_config(config, self._config_path)
        except (ConfigError, OSError) as exc:
            LOGGER.error("Saving configuration failed: %s", exc)
            QMessageBox.warning(self, "ذخیرهٔ تنظیمات", str(exc))
            self._settings.load_config(self._config)
            return
        self._config = config
        self._dashboard.set_config(config)
        self._history.set_config(config)
        self._telegram.update_config(config)
        if self._engine is not None:
            self._engine.apply_config(config)
        if config.telegram_enabled:
            self._telegram_disabled_warned = False
        if old_context != (config.symbol, config.htf):
            self._dashboard.set_context(config.symbol, config.htf)
            self._dashboard.update_active_gaps(
                self._storage.list_active_gaps(config.symbol, config.htf)
            )
            LOGGER.info(
                "Context changed to %s %s; engine context will restart automatically",
                config.symbol,
                config.htf,
            )
        LOGGER.info("Settings saved and applied")

    # ------------------------------------------------------------------
    # Engine lifecycle
    # ------------------------------------------------------------------
    def start_engine(self) -> None:
        if self._engine is not None and self._engine.isRunning():
            return
        engine = EngineThread(self._config, self._mt5, self._storage)
        engine.mt5_status_changed.connect(self._dashboard.set_mt5_status)
        engine.last_check_updated.connect(self._dashboard.set_last_check)
        engine.active_gaps_changed.connect(self._on_active_gaps)
        engine.alert_raised.connect(self._on_alert_raised)
        engine.history_changed.connect(self._on_history_changed)
        engine.context_changed.connect(self._dashboard.set_context)
        engine.finished.connect(self._on_engine_finished)
        self._engine = engine
        self._dashboard.set_running(True)
        engine.start()
        LOGGER.info("Engine start requested")

    def stop_engine(self) -> None:
        if self._engine is None:
            return
        LOGGER.info("Engine stop requested")
        self._engine.request_stop()

    def _on_engine_finished(self) -> None:
        engine = self._engine
        self._engine = None
        self._dashboard.set_running(False)
        if engine is not None:
            engine.deleteLater()
        LOGGER.info("Engine stopped")

    def _on_active_gaps(self, gaps: object) -> None:
        if isinstance(gaps, list):
            self._dashboard.update_active_gaps(gaps)

    def _on_history_changed(self) -> None:
        if self._tabs.currentWidget() is self._history:
            self._history.refresh()

    def _on_tab_changed(self, index: int) -> None:
        if self._tabs.widget(index) is self._history:
            self._history.refresh()

    # ------------------------------------------------------------------
    # Alerts
    # ------------------------------------------------------------------
    def _on_alert_raised(self, record: object) -> None:
        if isinstance(record, AlertRecord):
            self._enqueue_alert(record, is_test=False)

    def show_test_alert(self) -> None:
        """Show the same alarm UI with fake data; never touches history."""
        self._test_counter += 1
        bullish = self._test_counter % 2 == 1
        now = int(time.time())
        base = TEST_BASE_PRICE
        size = TEST_GAP_SIZE
        first = HtfBar(
            high=base if bullish else base + size,
            low=base if bullish else base + size,
            open_time=now - 900,
            close_time=now - 600,
        )
        middle = HtfBar(
            high=base + size / 2,
            low=base + size / 2,
            open_time=now - 600,
            close_time=now - 300,
        )
        last = HtfBar(
            high=base + size if bullish else base,
            low=base + size if bullish else base,
            open_time=now - 300,
            close_time=now,
        )
        gap = Gap(
            symbol=self._config.symbol,
            htf=self._config.htf,
            direction=DIRECTION_BULL if bullish else DIRECTION_BEAR,
            low=base,
            high=base + size,
            fail_level=base if bullish else base + size,
            formed_at=first.open_time,
            last_close_time=last.close_time,
        )
        record = AlertRecord.from_gap(gap, now, first, middle, last)
        self._enqueue_alert(record, is_test=True)

    def _enqueue_alert(self, record: AlertRecord, is_test: bool) -> None:
        if not is_test:
            self._send_telegram_for_record(record)
        self._alert_queue.append((record, is_test))
        self._show_next_alert()

    def _send_telegram_for_record(self, record: AlertRecord) -> None:
        """Send Telegram at detection time, independent of the visual queue."""
        gap = self._gap_from_record(record)
        telegram_ready, telegram_status = telegram_readiness(self._config)
        if telegram_ready:
            self._telegram.send_text(
                build_alert_message(
                    gap,
                    self._config.timezone,
                    self._config.broker_offset_minutes,
                ),
                context="alert",
            )
        elif telegram_status == "غیرفعال" and not self._telegram_disabled_warned:
            self._telegram_disabled_warned = True
            LOGGER.warning(
                "تلگرام پیکربندی شده اما غیرفعال است؛ این آلارم ارسال نشد. "
                "در تنظیمات «فعال» را بزنید و Save کنید."
            )

    def _show_next_alert(self) -> None:
        if self._closing or self._current_alert is not None or not self._alert_queue:
            return
        record, is_test = self._alert_queue.popleft()
        window = AlertWindow(record, self._config, is_test=is_test, parent=self)
        window.closed.connect(
            lambda wants_telegram, rec=record: self._on_alert_closed(
                wants_telegram, rec
            )
        )
        self._current_alert = window
        self._sound.play(
            self._config.alert_sound_enabled, self._config.alert_sound_file
        )
        window.show_alert()

    def _on_alert_closed(self, wants_telegram: bool, record: AlertRecord) -> None:
        self._current_alert = None
        if wants_telegram:
            gap = self._gap_from_record(record)
            text = (
                "🧪 آلارم تستی\n"
                + build_alert_message(
                    gap,
                    self._config.timezone,
                    self._config.broker_offset_minutes,
                )
            )
            self._telegram.send_text(text, context="test-alert", force=True)
        QTimer.singleShot(0, self._show_next_alert)

    def _gap_from_record(self, record: AlertRecord) -> Gap:
        formed_at = (
            record.first_bar.open_time if record.first_bar else record.created_at
        )
        last_close = (
            record.last_bar.close_time if record.last_bar else record.created_at
        )
        return Gap(
            symbol=record.symbol,
            htf=record.htf,
            direction=record.direction,
            low=record.low,
            high=record.high,
            fail_level=record.fail_level,
            formed_at=formed_at,
            last_close_time=last_close,
        )

    def _on_telegram_result(self, ok: bool, message: str, context: str) -> None:
        if ok:
            LOGGER.info("Telegram (%s): %s", context, message)
        else:
            LOGGER.warning("Telegram (%s): %s", context, message)

    # ------------------------------------------------------------------
    def closeEvent(self, event: QCloseEvent) -> None:
        self._closing = True
        if self._current_alert is not None:
            self._current_alert.close()
        if self._engine is not None:
            self._engine.request_stop()
            if not self._engine.wait(ENGINE_STOP_TIMEOUT_MS):
                LOGGER.warning("Engine did not stop in time; terminating thread")
                self._engine.terminate()
                self._engine.wait(1000)
        self._settings.shutdown()
        try:
            self._storage.close()
        finally:
            self._mt5.shutdown()
        event.accept()
