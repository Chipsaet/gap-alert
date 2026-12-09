"""Non-blocking sound and Telegram notifications."""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Callable

import requests
from PySide6.QtCore import QObject, Signal

from config import (
    DEFAULT_TELEGRAM_RETRIES,
    DEFAULT_TELEGRAM_TIMEOUT_SEC,
    AppConfig,
)
from models import Gap
from time_utils import format_server_epoch

LOGGER = logging.getLogger(__name__)

TELEGRAM_API_ROOT = "https://api.telegram.org"
TELEGRAM_RETRY_BASE_SEC = 1.0
TELEGRAM_RETRY_MAX_SEC = 5.0


def telegram_readiness(config: AppConfig) -> tuple[bool, str]:
    """Return whether real alerts can be sent, plus a short Persian status."""
    token = config.telegram_token.strip()
    chat_id = config.telegram_chat_id.strip()
    if not token and not chat_id:
        return False, "تنظیم نشده"
    if not token or not chat_id:
        return False, "پیکربندی ناقص"
    if not config.telegram_enabled:
        return False, "غیرفعال"
    return True, "فعال"


def build_alert_message(
    gap: Gap, tz_name: str, broker_offset_minutes: int
) -> str:
    """Persian Telegram/alert summary for a detected gap."""
    if gap.is_bull:
        direction = "صعودی 🟢"
        emoji = "📈"
    else:
        direction = "نزولی 🔴"
        emoji = "📉"
    formed = format_server_epoch(gap.formed_at, tz_name, broker_offset_minutes)
    return (
        f"🚨 آلارم گپ قیمتی\n"
        f"{emoji} جهت: {direction}\n"
        f"📊 نماد: {gap.symbol} | تایم‌فریم: {gap.htf}\n"
        f"💰 بازهٔ گپ: {gap.low:.5f} تا {gap.high:.5f}\n"
        f"📏 اندازه: {gap.size:.5f} دلار\n"
        f"🛑 سطح ابطال: {gap.fail_level:.5f}\n"
        f"🕒 زمان شکل‌گیری: {formed}"
    )


def send_telegram_message(
    token: str,
    chat_id: str,
    text: str,
    timeout: int = DEFAULT_TELEGRAM_TIMEOUT_SEC,
    retries: int = DEFAULT_TELEGRAM_RETRIES,
) -> tuple[bool, str]:
    """Send one Telegram message with retries. Never raises or logs the token."""
    token = token.strip()
    chat_id = chat_id.strip()
    if not token or not chat_id:
        return False, "توکن یا chat_id تنظیم نشده است."
    url = f"{TELEGRAM_API_ROOT}/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "disable_web_page_preview": True,
    }
    attempts = max(0, retries) + 1
    last_message = "ارسال تلگرام ناموفق بود."
    for attempt in range(attempts):
        try:
            response = requests.post(url, json=payload, timeout=timeout)
            try:
                data = response.json()
            except ValueError:
                data = {}
            if response.ok and data.get("ok"):
                return True, "پیام تلگرام ارسال شد."
            description = str(data.get("description") or f"HTTP {response.status_code}")
            last_message = f"تلگرام: {description}"
            if response.status_code in (400, 401, 403, 404):
                break  # configuration errors will not fix themselves
        except requests.RequestException as exc:
            last_message = "خطای شبکه در ارسال تلگرام."
            LOGGER.warning(
                "Telegram request failed (attempt %s/%s): %s",
                attempt + 1,
                attempts,
                type(exc).__name__,
            )
        if attempt + 1 < attempts:
            time.sleep(min(TELEGRAM_RETRY_BASE_SEC * (2**attempt), TELEGRAM_RETRY_MAX_SEC))
    return False, last_message


class AlertSoundPlayer:
    """Play an optional WAV or the Windows notification beep asynchronously."""

    def play(self, enabled: bool, sound_file: str = "") -> None:
        if not enabled:
            return
        try:
            import winsound

            if sound_file and Path(sound_file).is_file():
                winsound.PlaySound(
                    str(sound_file),
                    winsound.SND_FILENAME
                    | winsound.SND_ASYNC
                    | winsound.SND_NODEFAULT,
                )
            else:
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except Exception as exc:  # noqa: BLE001 - sound must never break alerts
            LOGGER.debug("Sound playback failed: %s", exc)


class TelegramNotifier(QObject):
    """Runs Telegram I/O in daemon threads and reports results via signals."""

    result = Signal(bool, str, str)  # success, message, context

    def __init__(
        self,
        config_provider: Callable[[], AppConfig] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._config: AppConfig | None = None
        self._lock = threading.Lock()
        self._config_provider = config_provider

    def update_config(self, config: AppConfig) -> None:
        with self._lock:
            self._config = config

    def _snapshot(self) -> AppConfig | None:
        if self._config_provider is not None:
            return self._config_provider()
        with self._lock:
            return self._config

    def _emit_result(self, ok: bool, message: str, context: str) -> None:
        """Emit safely even if the window closed while a worker was running."""
        try:
            self.result.emit(ok, message, context)
        except RuntimeError:
            pass

    def send_text(self, text: str, context: str = "alert", force: bool = False) -> None:
        """Queue a message in a worker thread (never blocks the UI)."""
        config = self._snapshot()
        if config is None:
            self._emit_result(False, "تنظیمات تلگرام در دسترس نیست.", context)
            return
        if not force:
            ready, _status = telegram_readiness(config)
            if not ready:
                return
        token = config.telegram_token
        chat_id = config.telegram_chat_id
        timeout = config.telegram_timeout_sec
        retries = config.telegram_retries

        def worker() -> None:
            ok, message = send_telegram_message(
                token, chat_id, text, timeout=timeout, retries=retries
            )
            self._emit_result(ok, message, context)

        threading.Thread(
            target=worker, name="telegram-sender", daemon=True
        ).start()
