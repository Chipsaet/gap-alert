"""Detection engine running the Pine-equivalent lifecycle in a QThread."""
from __future__ import annotations

import logging
import threading
import time

from PySide6.QtCore import QThread, Signal

from config import (
    AppConfig,
    HTF_SECONDS,
    NEWEST_IDX,
    OLDEST_IDX,
    WINDOW_SIZE,
)
from detector import (
    cap_size,
    detect_gap,
    make_gap,
    purge_filled,
    push_window,
    touched_by_price,
)
from models import (
    STATUS_ACTIVE,
    STATUS_EXPIRED,
    STATUS_FILLED,
    ActiveGap,
    AlertRecord,
    HtfBar,
)
from mt5_client import Mt5Client, Mt5Error, SymbolMeta
from storage import Storage

LOGGER = logging.getLogger(__name__)

RECENT_BARS_FOR_POLL = 10
MAX_CATCHUP_BARS = 5000
MIN_LOOP_WAIT_SEC = 0.2


class EngineThread(QThread):
    """Polls MT5, applies the detector, and emits UI-safe signals."""

    mt5_status_changed = Signal(bool, str)
    last_check_updated = Signal(int)  # UTC epoch
    active_gaps_changed = Signal(object)  # list[ActiveGap]
    alert_raised = Signal(object)  # AlertRecord
    history_changed = Signal()
    context_changed = Signal(str, str)  # symbol, htf

    def __init__(
        self,
        config: AppConfig,
        mt5_client: Mt5Client,
        storage: Storage,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._config = config
        self._client = mt5_client
        self._storage = storage
        self._config_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._context_dirty = threading.Event()

        # Engine-thread-only state
        self._context_key: tuple[str, str] | None = None
        self._window: list[HtfBar] = []
        self._active: list[ActiveGap] = []
        self._last_processed_open: int | None = None
        self._last_status: tuple[bool, str] | None = None
        self._last_logged_error: str | None = None

    # ------------------------------------------------------------------
    # Public thread-safe API
    # ------------------------------------------------------------------
    def request_stop(self) -> None:
        """Ask the loop to finish at the next safe point."""
        self._stop_event.set()

    def apply_config(self, config: AppConfig) -> None:
        """Apply settings live; symbol/HTF changes reinitialize the context."""
        with self._config_lock:
            previous = self._config
            self._config = config
        if (previous.symbol, previous.htf) != (config.symbol, config.htf):
            self._context_dirty.set()

    def _snapshot(self) -> AppConfig:
        with self._config_lock:
            return self._config

    # ------------------------------------------------------------------
    # QThread entry point
    # ------------------------------------------------------------------
    def run(self) -> None:  # noqa: D401 - Qt entry point
        LOGGER.info("Detection engine started")
        while not self._stop_event.is_set():
            started = time.monotonic()
            config = self._snapshot()
            try:
                self._poll_once(config)
                if self._last_logged_error is not None:
                    LOGGER.info("MT5 connection recovered")
                    self._last_logged_error = None
                self._set_status(True, "MT5 متصل است")
            except Mt5Error as exc:
                message = str(exc)
                if message != self._last_logged_error:
                    LOGGER.error("MT5 error: %s", message)
                    self._last_logged_error = message
                self._set_status(False, message)
            except Exception:  # noqa: BLE001 - engine must never crash the app
                LOGGER.exception("Unexpected engine error")
                self._set_status(False, "خطای غیرمنتظره در موتور تشخیص")
            self.last_check_updated.emit(int(time.time()))
            elapsed = time.monotonic() - started
            wait_seconds = max(MIN_LOOP_WAIT_SEC, config.poll_interval_sec - elapsed)
            self._stop_event.wait(wait_seconds)
        LOGGER.info("Detection engine stopped")

    def _set_status(self, connected: bool, message: str) -> None:
        """Avoid repainting the dashboard with an identical status every poll."""
        status = (connected, message)
        if status != self._last_status:
            self._last_status = status
            self.mt5_status_changed.emit(connected, message)

    # ------------------------------------------------------------------
    # Main poll
    # ------------------------------------------------------------------
    def _poll_once(self, config: AppConfig) -> None:
        if self._context_dirty.is_set():
            self._context_dirty.clear()
            self._context_key = None
            self._window = []
            self._active = []
            self._last_processed_open = None

        self._client.ensure_connected()
        info = self._client.symbol_meta(config.symbol)

        if self._context_key != (config.symbol, config.htf):
            self._initialize_context(config, info)

        bars = self._fetch_bars_for_processing(config)
        now = int(time.time())
        for bar in bars:
            if (
                self._last_processed_open is None
                or bar.open_time > self._last_processed_open
            ):
                self._process_bar(config, info, bar, now)

        if config.remove_filled:
            self._remove_already_filled()

        tick = self._client.tick(config.symbol)
        if tick.price > 0:
            self._purge_tick(config, tick.price, info.tick_size, now)

        self._cap_active(config)

    def _fetch_bars_for_processing(self, config: AppConfig) -> list[HtfBar]:
        """Fetch recent bars, widening the request after a long disconnect."""
        recent = self._client.closed_htf_bars(
            config.symbol, config.htf, RECENT_BARS_FOR_POLL
        )
        cursor = self._last_processed_open
        if not recent or cursor is None or cursor >= recent[0].open_time:
            return recent
        seconds = HTF_SECONDS[config.htf]
        needed = (
            (recent[-1].open_time - cursor) // seconds
        ) + WINDOW_SIZE + 1
        if needed <= len(recent):
            return recent
        requested = needed
        needed = min(needed, MAX_CATCHUP_BARS)
        if requested > needed:
            LOGGER.warning(
                "Catch-up needs %s bars but the limit is %s; older bars are skipped",
                requested,
                needed,
            )
        LOGGER.info("Catching up on %s closed bar(s) after a pause", needed)
        return self._client.closed_htf_bars(config.symbol, config.htf, needed)

    def _initialize_context(self, config: AppConfig, info: SymbolMeta) -> None:
        """Load persisted state, or silently bootstrap on first ever run."""
        self._active = self._storage.list_active_gaps(config.symbol, config.htf)
        cursor = self._storage.get_meta(self._cursor_key(config))
        bootstrapped = self._storage.get_meta(self._bootstrap_key(config)) == "1"
        bars = self._client.closed_htf_bars(
            config.symbol, config.htf, config.bootstrap_bars
        )
        if bootstrapped and cursor is not None and bars:
            cursor_int = int(cursor)
            if cursor_int < bars[0].open_time:
                seconds = HTF_SECONDS[config.htf]
                requested = (
                    (bars[-1].open_time - cursor_int) // seconds
                ) + WINDOW_SIZE + 1
                needed = min(MAX_CATCHUP_BARS, requested)
                if requested > needed:
                    LOGGER.warning(
                        "Restore needs %s bars but the limit is %s; older bars are skipped",
                        requested,
                        needed,
                    )
                LOGGER.info("Restoring %s missed closed bars", needed)
                bars = self._client.closed_htf_bars(
                    config.symbol, config.htf, needed
                )
        if not bootstrapped or cursor is None:
            self._bootstrap(config, info, bars)
        else:
            cursor_int = int(cursor)
            if bars and cursor_int > bars[-1].open_time:
                LOGGER.warning(
                    "Saved cursor %s is ahead of MT5 history; resetting to %s",
                    cursor_int,
                    bars[-1].open_time,
                )
                self._last_processed_open = bars[-1].open_time
                self._window = bars[-WINDOW_SIZE:]
                self._storage.set_meta(
                    self._cursor_key(config), str(bars[-1].open_time)
                )
                self._emit_active()
            else:
                self._last_processed_open = cursor_int
                self._window = self._window_before(bars, cursor_int)
                now = int(time.time())
                for bar in bars:
                    if bar.open_time > self._last_processed_open:
                        self._process_bar(config, info, bar, now)
                self._emit_active()
        self._context_key = (config.symbol, config.htf)
        self.context_changed.emit(config.symbol, config.htf)

    def _window_before(self, bars: list[HtfBar], cursor: int) -> list[HtfBar]:
        """Rebuild the rolling window ending at (or just before) the cursor."""
        for index, bar in enumerate(bars):
            if bar.open_time == cursor:
                start = max(0, index - WINDOW_SIZE + 1)
                return bars[start : index + 1]
            if bar.open_time > cursor:
                break
        eligible = [bar for bar in bars if bar.open_time < cursor]
        if eligible:
            LOGGER.warning("Cursor bar %s missing; using the nearest earlier bars", cursor)
            return eligible[-WINDOW_SIZE:]
        LOGGER.warning("Cursor bar %s is older than fetched history", cursor)
        return []

    # ------------------------------------------------------------------
    # First-run bootstrap (silent by design)
    # ------------------------------------------------------------------
    def _bootstrap(
        self, config: AppConfig, info: SymbolMeta, bars: list[HtfBar]
    ) -> None:
        LOGGER.info(
            "First run for %s %s: bootstrapping from %s closed bars (silent)",
            config.symbol,
            config.htf,
            len(bars),
        )
        now = int(time.time())
        window: list[HtfBar] = []
        filled_during_replay = 0
        for bar in bars:
            filled_during_replay += self._purge_range(
                config,
                bar.low,
                bar.high,
                now,
                emit=False,
                log_fills=False,
                bar_close_time=bar.close_time,
            )
            window = push_window(window, bar)
            if len(window) != WINDOW_SIZE:
                continue
            detection = detect_gap(
                window[OLDEST_IDX], window[NEWEST_IDX], info.tick_size, config.min_gap_usd
            )
            if detection is None:
                continue
            gap = make_gap(
                detection,
                config.symbol,
                config.htf,
                window[OLDEST_IDX],
                window[NEWEST_IDX],
            )
            if any(item.key == gap.key for item in self._active):
                continue
            active = ActiveGap(gap=gap, created_at=now)
            if not self._storage.record_silent_gap(active):
                continue
            self._active.append(active)
            self._cap_active(config, emit=False)
        self._window = window
        if bars:
            self._last_processed_open = bars[-1].open_time
            self._storage.set_meta(self._cursor_key(config), str(bars[-1].open_time))
        self._storage.set_meta(self._bootstrap_key(config), "1")
        self._emit_active()
        if filled_during_replay:
            self.history_changed.emit()
        LOGGER.info(
            "Bootstrap complete: %s active gap(s), %s filled during replay",
            len(self._active),
            filled_during_replay,
        )

    # ------------------------------------------------------------------
    # Incremental processing
    # ------------------------------------------------------------------
    def _process_bar(
        self, config: AppConfig, info: SymbolMeta, bar: HtfBar, now: int
    ) -> None:
        self._purge_range(
            config, bar.low, bar.high, now, bar_close_time=bar.close_time
        )
        new_window = push_window(self._window, bar)
        if len(new_window) == WINDOW_SIZE:
            first = new_window[OLDEST_IDX]
            middle = new_window[WINDOW_SIZE // 2]
            last = new_window[NEWEST_IDX]
            detection = detect_gap(first, last, info.tick_size, config.min_gap_usd)
            if detection is not None:
                gap = make_gap(detection, config.symbol, config.htf, first, last)
                record = AlertRecord.from_gap(gap, now, first, middle, last)
                active = ActiveGap(gap=gap, created_at=now)
                alert_id = self._storage.record_alert_gap(record, active)
                if alert_id is not None:
                    self._window = new_window
                    self._last_processed_open = bar.open_time
                    self._storage.set_meta(
                        self._cursor_key(config), str(bar.open_time)
                    )
                    self._active.append(active)
                    self._cap_active(config)
                    self._emit_active()
                    self.history_changed.emit()
                    LOGGER.info(
                        "New %s gap on %s %s: %.5f - %.5f (%.5f)",
                        gap.direction,
                        gap.symbol,
                        gap.htf,
                        gap.low,
                        gap.high,
                        gap.size,
                    )
                    self.alert_raised.emit(record)
                    return
        self._window = new_window
        self._last_processed_open = bar.open_time
        self._storage.set_meta(self._cursor_key(config), str(bar.open_time))

    # ------------------------------------------------------------------
    # Gap lifecycle
    # ------------------------------------------------------------------
    def _purge_range(
        self,
        config: AppConfig,
        bar_low: float,
        bar_high: float,
        now: int,
        emit: bool = True,
        log_fills: bool = True,
        bar_close_time: int | None = None,
    ) -> int:
        """Purge gaps touched by a candle range; return the number removed."""
        candidates = [
            a
            for a in self._active
            if a.filled_at is None
            and (
                bar_close_time is None
                or a.gap.last_close_time < bar_close_time
            )
        ]
        _remaining, filled = purge_filled(candidates, bar_low, bar_high)
        if not filled:
            return 0
        for active in filled:
            self._handle_fill(config, active, now, log=log_fills)
        if emit:
            self._emit_active()
            self.history_changed.emit()
        return len(filled)

    def _purge_tick(
        self, config: AppConfig, price: float, tick_size: float, now: int
    ) -> None:
        touched = [
            active
            for active in self._active
            if active.filled_at is None
            and touched_by_price(active.gap, price, tick_size)
        ]
        if not touched:
            return
        for active in touched:
            self._handle_fill(config, active, now)
        self._emit_active()
        self.history_changed.emit()

    def _handle_fill(
        self, config: AppConfig, active: ActiveGap, now: int, log: bool = True
    ) -> None:
        if active.alert_id is not None:
            self._storage.update_alert_status(active.alert_id, STATUS_FILLED, now)
        if config.remove_filled:
            self._storage.remove_active_gap(active.key)
            if active in self._active:
                self._active.remove(active)
        else:
            active.filled_at = now
            self._storage.mark_active_filled(active.key, now)
        if log:
            LOGGER.info("Gap filled: %s", active.key)

    def _remove_already_filled(self) -> None:
        stale = [a for a in self._active if a.filled_at is not None]
        if not stale:
            return
        for active in stale:
            self._storage.remove_active_gap(active.key)
            self._active.remove(active)
        self._emit_active()

    def _cap_active(self, config: AppConfig, emit: bool = True) -> None:
        kept, removed = cap_size(self._active, config.max_active_gaps)
        if not removed:
            return
        for active in removed:
            self._storage.remove_active_gap(active.key)
            if active.alert_id is not None:
                record = self._storage.get_alert(active.alert_id)
                if record is not None and record.status == STATUS_ACTIVE:
                    self._storage.update_alert_status(
                        active.alert_id, STATUS_EXPIRED, int(time.time())
                    )
        self._active = kept
        if emit:
            self._emit_active()
            self.history_changed.emit()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _emit_active(self) -> None:
        self.active_gaps_changed.emit(list(self._active))

    @staticmethod
    def _cursor_key(config: AppConfig) -> str:
        return f"cursor:{config.symbol}:{config.htf}"

    @staticmethod
    def _bootstrap_key(config: AppConfig) -> str:
        return f"bootstrapped:{config.symbol}:{config.htf}"

