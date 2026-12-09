"""Application entry point."""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from config import (
    ALERTS_DB_FILENAME,
    CONFIG_FILENAME,
    LOG_BACKUP_COUNT,
    LOG_DIRNAME,
    LOG_FILENAME,
    LOG_MAX_BYTES,
    AppConfig,
    ConfigError,
    application_dir,
    load_config,
    resource_path,
)
from mt5_client import Mt5Client
from storage import Storage
from ui.log_bridge import LogBridge
from ui.main_window import MainWindow
from ui.theme import (
    apply_dark_theme,
    apply_native_window_frame,
    set_windows_app_user_model_id,
)

LOGGER = logging.getLogger(__name__)
APP_DIR = application_dir()
APP_VERSION = "1.0.0"
SMOKE_TEST_ARG = "--smoke-test"
SMOKE_TEST_ENGINE_ARG = "--smoke-test-engine"
SMOKE_TEST_CLOSE_MS = 1500
SMOKE_TEST_ENGINE_CLOSE_MS = 7000


def configure_logging(log_dir: Path, level: str = "INFO") -> LogBridge:
    """Configure rotating file logging plus the Qt log bridge."""
    log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    for handler in list(root.handlers):
        root.removeHandler(handler)
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        "%Y-%m-%d %H:%M:%S",
    )
    file_handler = RotatingFileHandler(
        log_dir / LOG_FILENAME,
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    bridge = LogBridge()
    bridge.setLevel(root.level)
    root.addHandler(bridge)
    # Never let third-party HTTP debug logs expose a Telegram token embedded in a URL.
    for noisy in ("urllib3", "requests", "http.client"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return bridge


def main() -> int:
    set_windows_app_user_model_id()
    app = QApplication(sys.argv)
    app.setApplicationName("Overlap Gap Alarm")
    app.setApplicationDisplayName("Overlap Gap Alarm")
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName("Sina")
    icon = QIcon(str(resource_path("assets/app.ico")))
    if not icon.isNull():
        app.setWindowIcon(icon)
    apply_dark_theme(app)
    log_bridge = configure_logging(APP_DIR / LOG_DIRNAME)

    startup_error = ""
    try:
        config = load_config(APP_DIR / CONFIG_FILENAME)
    except ConfigError as exc:
        config = AppConfig()
        startup_error = str(exc)
        LOGGER.error("Config fallback to defaults: %s", exc)
    logging.getLogger().setLevel(getattr(logging, config.log_level.upper(), logging.INFO))
    log_bridge.setLevel(logging.getLogger().level)

    try:
        storage = Storage(APP_DIR / ALERTS_DB_FILENAME)
    except Exception as exc:  # noqa: BLE001 - show a clear fatal message
        LOGGER.exception("Storage initialization failed")
        QMessageBox.critical(None, "خطای دیتابیس", f"باز کردن alerts.db ناموفق بود:\n{exc}")
        return 1

    mt5_client = Mt5Client()
    window = MainWindow(
        config=config,
        storage=storage,
        mt5_client=mt5_client,
        log_bridge=log_bridge,
        config_path=APP_DIR / CONFIG_FILENAME,
    )
    window.show()
    apply_native_window_frame(window)
    smoke_test = SMOKE_TEST_ARG in sys.argv
    smoke_engine = SMOKE_TEST_ENGINE_ARG in sys.argv
    if startup_error and not smoke_test and not smoke_engine:
        QTimer.singleShot(
            0,
            lambda: QMessageBox.warning(
                None,
                "تنظیمات",
                f"config.json خوانده نشد و مقادیر پیش‌فرض استفاده شد:\n{startup_error}",
            ),
        )
    if smoke_engine:
        QTimer.singleShot(0, window.start_engine)
        QTimer.singleShot(SMOKE_TEST_ENGINE_CLOSE_MS, window.close)
    elif smoke_test:
        QTimer.singleShot(SMOKE_TEST_CLOSE_MS, window.close)
    elif config.auto_start_engine:
        QTimer.singleShot(0, window.start_engine)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
