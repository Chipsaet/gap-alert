"""Application configuration and shared constants.

No detection value is hard-coded outside this module or ``detector.py``.
"""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

# ---------------------------------------------------------------------------
# Detection constants (mirrors the Pine reference)
# ---------------------------------------------------------------------------
WINDOW_SIZE = 3
OLDEST_IDX = 0
NEWEST_IDX = WINDOW_SIZE - 1

HTF_OPTIONS: tuple[str, ...] = ("M5", "M15", "M30", "H1", "H4", "D1")
HTF_SECONDS: dict[str, int] = {
    "M5": 5 * 60,
    "M15": 15 * 60,
    "M30": 30 * 60,
    "H1": 60 * 60,
    "H4": 4 * 60 * 60,
    "D1": 24 * 60 * 60,
}

DEFAULT_SYMBOL = "us100"
DEFAULT_HTF = "M5"
DEFAULT_AUTO_START_ENGINE = True
DEFAULT_MIN_GAP_USD = 10.0
DEFAULT_POLL_INTERVAL_SEC = 5
DEFAULT_MAX_ACTIVE_GAPS = 50
DEFAULT_REMOVE_FILLED = True
DEFAULT_ALERT_DURATION_SEC = 15
DEFAULT_SOUND_ENABLED = True
DEFAULT_ALERT_COLOR_BULL = "#00A651"
DEFAULT_ALERT_COLOR_BEAR = "#D32F2F"
DEFAULT_DISPLAY_MODE = "fullscreen"
DEFAULT_TIMEZONE = "Asia/Tehran"
DEFAULT_BROKER_OFFSET_MINUTES = 0
DEFAULT_BOOTSTRAP_BARS = 500
DEFAULT_TELEGRAM_TIMEOUT_SEC = 10
DEFAULT_TELEGRAM_RETRIES = 2
DEFAULT_LOG_LEVEL = "INFO"

DISPLAY_MODES: tuple[str, ...] = ("fullscreen", "large_center")
DISPLAY_MODE_LABELS: dict[str, str] = {
    "fullscreen": "تمام‌صفحه",
    "large_center": "پنجرهٔ بزرگ مرکزی",
}

MIN_POLL_INTERVAL_SEC = 1
MAX_POLL_INTERVAL_SEC = 3600
MIN_ACTIVE_GAPS = 1
MAX_ACTIVE_GAPS = 500
MIN_ALERT_DURATION_SEC = 1
MAX_ALERT_DURATION_SEC = 600
MIN_BOOTSTRAP_BARS = 10
MAX_BOOTSTRAP_BARS = 10_000
MIN_BROKER_OFFSET_MINUTES = -14 * 60
MAX_BROKER_OFFSET_MINUTES = 14 * 60
MIN_TELEGRAM_TIMEOUT_SEC = 1
MAX_TELEGRAM_TIMEOUT_SEC = 120
MAX_TELEGRAM_RETRIES = 5

CONFIG_FILENAME = "config.json"
ALERTS_DB_FILENAME = "alerts.db"
LOG_DIRNAME = "logs"
LOG_FILENAME = "alarm.log"
LOG_MAX_BYTES = 2 * 1024 * 1024
LOG_BACKUP_COUNT = 5

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


class ConfigError(ValueError):
    """Raised when config.json cannot be loaded or validated."""


@dataclass
class AppConfig:
    """Serializable runtime settings shared by the UI and engine."""

    symbol: str = DEFAULT_SYMBOL
    htf: str = DEFAULT_HTF
    auto_start_engine: bool = DEFAULT_AUTO_START_ENGINE
    min_gap_usd: float = DEFAULT_MIN_GAP_USD
    poll_interval_sec: int = DEFAULT_POLL_INTERVAL_SEC
    max_active_gaps: int = DEFAULT_MAX_ACTIVE_GAPS
    remove_filled: bool = DEFAULT_REMOVE_FILLED
    alert_duration_sec: int = DEFAULT_ALERT_DURATION_SEC
    alert_sound_enabled: bool = DEFAULT_SOUND_ENABLED
    alert_sound_file: str = ""
    alert_color_bull: str = DEFAULT_ALERT_COLOR_BULL
    alert_color_bear: str = DEFAULT_ALERT_COLOR_BEAR
    alert_display_mode: str = DEFAULT_DISPLAY_MODE
    telegram_enabled: bool = False
    telegram_token: str = ""
    telegram_chat_id: str = ""
    timezone: str = DEFAULT_TIMEZONE
    broker_offset_minutes: int = DEFAULT_BROKER_OFFSET_MINUTES
    bootstrap_bars: int = DEFAULT_BOOTSTRAP_BARS
    telegram_timeout_sec: int = DEFAULT_TELEGRAM_TIMEOUT_SEC
    telegram_retries: int = DEFAULT_TELEGRAM_RETRIES
    log_level: str = DEFAULT_LOG_LEVEL

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-safe representation."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        """Build a config from a possibly partial/legacy dictionary."""
        defaults = cls().to_dict()
        merged: dict[str, Any] = {}
        for key, default in defaults.items():
            value = data.get(key, default)
            try:
                if isinstance(default, bool):
                    if isinstance(value, str):
                        merged[key] = value.strip().lower() in {"1", "true", "yes", "on"}
                    else:
                        merged[key] = bool(value)
                elif isinstance(default, int):
                    merged[key] = int(value)
                elif isinstance(default, float):
                    merged[key] = float(value)
                else:
                    merged[key] = str(value)
            except (TypeError, ValueError) as exc:
                raise ConfigError(f"مقدار تنظیمات «{key}» نامعتبر است: {value!r}") from exc
        try:
            return cls(**merged)
        except TypeError as exc:  # pragma: no cover - defensive
            raise ConfigError(f"ساختار تنظیمات نامعتبر است: {exc}") from exc

    def validate(self) -> list[str]:
        """Return a list of human-readable validation errors (empty = valid)."""
        errors: list[str] = []
        if not self.symbol.strip():
            errors.append("نام نماد نمی‌تواند خالی باشد.")
        if self.htf not in HTF_OPTIONS:
            errors.append(f"تایم‌فریم HTF نامعتبر است: {self.htf}")
        if self.min_gap_usd < 0:
            errors.append("حداقل اندازهٔ گپ نمی‌تواند منفی باشد.")
        if not MIN_POLL_INTERVAL_SEC <= self.poll_interval_sec <= MAX_POLL_INTERVAL_SEC:
            errors.append(
                f"فاصلهٔ بررسی باید بین {MIN_POLL_INTERVAL_SEC} و "
                f"{MAX_POLL_INTERVAL_SEC} ثانیه باشد."
            )
        if not MIN_ACTIVE_GAPS <= self.max_active_gaps <= MAX_ACTIVE_GAPS:
            errors.append(
                f"حداکثر گپ فعال باید بین {MIN_ACTIVE_GAPS} و {MAX_ACTIVE_GAPS} باشد."
            )
        if not MIN_ALERT_DURATION_SEC <= self.alert_duration_sec <= MAX_ALERT_DURATION_SEC:
            errors.append(
                f"مدت نمایش آلارم باید بین {MIN_ALERT_DURATION_SEC} و "
                f"{MAX_ALERT_DURATION_SEC} ثانیه باشد."
            )
        if self.alert_display_mode not in DISPLAY_MODES:
            errors.append("حالت نمایش آلارم نامعتبر است.")
        if not _HEX_COLOR_RE.match(self.alert_color_bull):
            errors.append("رنگ گپ صعودی باید به شکل #RRGGBB باشد.")
        if not _HEX_COLOR_RE.match(self.alert_color_bear):
            errors.append("رنگ گپ نزولی باید به شکل #RRGGBB باشد.")
        if not MIN_BOOTSTRAP_BARS <= self.bootstrap_bars <= MAX_BOOTSTRAP_BARS:
            errors.append(
                f"تعداد کندل تاریخی برای شروع باید بین {MIN_BOOTSTRAP_BARS} و "
                f"{MAX_BOOTSTRAP_BARS} باشد."
            )
        if not MIN_BROKER_OFFSET_MINUTES <= self.broker_offset_minutes <= MAX_BROKER_OFFSET_MINUTES:
            errors.append("اختلاف زمان سرور بروکر خارج از بازهٔ مجاز است.")
        if not MIN_TELEGRAM_TIMEOUT_SEC <= self.telegram_timeout_sec <= MAX_TELEGRAM_TIMEOUT_SEC:
            errors.append("Timeout تلگرام نامعتبر است.")
        if not 0 <= self.telegram_retries <= MAX_TELEGRAM_RETRIES:
            errors.append("تعداد تلاش مجدد تلگرام نامعتبر است.")
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError:
            errors.append(f"منطقهٔ زمانی نامعتبر است: {self.timezone}")
        if self.telegram_enabled:
            if not self.telegram_token.strip():
                errors.append("برای فعال بودن تلگرام، توکن ربات لازم است.")
            if not self.telegram_chat_id.strip():
                errors.append("برای فعال بودن تلگرام، chat_id لازم است.")
        if self.alert_sound_enabled and self.alert_sound_file:
            if not Path(self.alert_sound_file).is_file():
                errors.append("فایل صدای انتخاب‌شده وجود ندارد.")
        return errors

    def copy(self, **changes: Any) -> "AppConfig":
        """Return a validated copy with selected fields changed."""
        updated = replace(self, **changes)
        errors = updated.validate()
        if errors:
            raise ConfigError("\n".join(errors))
        return updated


def load_config(path: str | Path = CONFIG_FILENAME) -> AppConfig:
    """Load config.json, returning defaults when it does not exist."""
    config_path = Path(path)
    if not config_path.exists():
        return AppConfig()
    try:
        data = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"خواندن تنظیمات ناموفق بود: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("فایل تنظیمات باید یک شیء JSON باشد.")
    config = AppConfig.from_dict(data)
    errors = config.validate()
    if errors:
        raise ConfigError("\n".join(errors))
    return config


def save_config(config: AppConfig, path: str | Path = CONFIG_FILENAME) -> None:
    """Atomically write config.json."""
    errors = config.validate()
    if errors:
        raise ConfigError("\n".join(errors))
    config_path = Path(path)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix="config.", suffix=".tmp", dir=str(config_path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(config.to_dict(), handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, config_path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def application_dir() -> Path:
    """Directory for user data: next to the exe when frozen, else the source."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_path(relative: str) -> Path:
    """Resolve a bundled read-only resource in source and PyInstaller modes."""
    bundle_dir = Path(getattr(sys, "_MEIPASS", application_dir()))
    return bundle_dir / relative


def project_path(name: str) -> Path:
    """Resolve a runtime file (config, database, logs) next to the application."""
    return application_dir() / name
