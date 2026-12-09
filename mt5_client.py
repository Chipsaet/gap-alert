"""Thin, defensive wrapper around the MetaTrader5 Python package."""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

import MetaTrader5 as mt5

from config import HTF_SECONDS, HTF_OPTIONS
from models import HtfBar

LOGGER = logging.getLogger(__name__)

TIMEFRAME_CONSTANTS: dict[str, int] = {
    "M5": mt5.TIMEFRAME_M5,
    "M15": mt5.TIMEFRAME_M15,
    "M30": mt5.TIMEFRAME_M30,
    "H1": mt5.TIMEFRAME_H1,
    "H4": mt5.TIMEFRAME_H4,
    "D1": mt5.TIMEFRAME_D1,
}
CONNECTION_TEST_BARS = 5


class Mt5Error(RuntimeError):
    """A recoverable MetaTrader5 failure with a user-facing message."""


@dataclass(frozen=True)
class SymbolMeta:
    name: str
    tick_size: float
    digits: int
    point: float
    currency: str


@dataclass(frozen=True)
class Tick:
    bid: float
    ask: float
    last: float
    time: int

    @property
    def price(self) -> float:
        if self.last > 0:
            return self.last
        if self.bid > 0 and self.ask > 0:
            return (self.bid + self.ask) / 2
        return self.bid or self.ask


@dataclass(frozen=True)
class ConnectionTest:
    ok: bool
    message: str
    symbol: str
    htf: str
    bars_received: int
    last_price: float | None
    tick_size: float | None


def timeframe_constant(htf: str) -> int:
    """Map a UI timeframe name to its MT5 constant."""
    if htf not in TIMEFRAME_CONSTANTS:
        raise Mt5Error(f"تایم‌فریم HTF نامعتبر است: {htf}. مجاز: {', '.join(HTF_OPTIONS)}")
    return TIMEFRAME_CONSTANTS[htf]


def _mt5_error(prefix: str) -> Mt5Error:
    code, message = mt5.last_error()
    return Mt5Error(f"{prefix} (کد {code}: {message})")


class Mt5Client:
    """Thread-safe MT5 connection shared by the engine and settings UI."""

    def __init__(self, terminal_path: str = "") -> None:
        self.terminal_path = terminal_path
        self._lock = threading.RLock()
        self._initialized = False
        self.last_error = ""

    @property
    def initialized(self) -> bool:
        with self._lock:
            return self._initialized

    def connect(self) -> tuple[bool, str]:
        """Initialize the terminal connection. Idempotent and thread-safe."""
        with self._lock:
            if self._initialized:
                terminal = mt5.terminal_info()
                if terminal is not None and terminal.connected:
                    return True, "MT5 متصل است."
            kwargs = {"path": self.terminal_path} if self.terminal_path else {}
            if not mt5.initialize(**kwargs):
                self._initialized = False
                error = _mt5_error("اتصال به MetaTrader 5 ناموفق بود")
                self.last_error = str(error)
                LOGGER.debug("%s", error)
                return False, str(error)
            self._initialized = True
            terminal = mt5.terminal_info()
            if terminal is None or not terminal.connected:
                message = "MetaTrader 5 باز است اما به سرور بروکر متصل نیست."
                self.last_error = message
                LOGGER.debug("%s", message)
                return False, message
            self.last_error = ""
            LOGGER.info("MetaTrader 5 initialized")
            return True, "MT5 متصل شد."

    def ensure_connected(self) -> None:
        ok, message = self.connect()
        if not ok:
            raise Mt5Error(message)

    def is_connected(self) -> bool:
        """Best-effort connection indicator for the dashboard."""
        with self._lock:
            if not self._initialized:
                return False
            terminal = mt5.terminal_info()
            return bool(terminal is not None and terminal.connected)

    def shutdown(self) -> None:
        with self._lock:
            if self._initialized:
                try:
                    mt5.shutdown()
                finally:
                    self._initialized = False

    def list_symbols(self) -> list[str]:
        """Return every symbol exposed by the broker terminal."""
        self.ensure_connected()
        with self._lock:
            symbols = mt5.symbols_get()
        if symbols is None:
            raise _mt5_error("دریافت لیست نمادها ناموفق بود")
        return sorted({s.name for s in symbols})

    def symbol_meta(self, symbol: str) -> SymbolMeta:
        """Validate a symbol, make it visible, and return tick metadata."""
        if not symbol.strip():
            raise Mt5Error("نام نماد خالی است.")
        self.ensure_connected()
        with self._lock:
            info = mt5.symbol_info(symbol)
            if info is None:
                raise Mt5Error(
                    f"نماد «{symbol}» در ترمینال پیدا نشد. نام نماد بروکر خود را بررسی کنید."
                )
            if not info.visible and not mt5.symbol_select(symbol, True):
                raise _mt5_error(f"انتخاب نماد «{symbol}» ناموفق بود")
            tick_size = float(getattr(info, "trade_tick_size", 0) or info.point or 0)
            if tick_size <= 0:
                raise Mt5Error(f"tick size برای نماد «{symbol}» معتبر نیست.")
            return SymbolMeta(
                name=info.name,
                tick_size=tick_size,
                digits=int(info.digits),
                point=float(info.point),
                currency=str(getattr(info, "currency_profit", "") or ""),
            )

    def closed_htf_bars(self, symbol: str, htf: str, count: int) -> list[HtfBar]:
        """Fetch closed HTF candles only.

        ``copy_rates_from_pos(..., start_pos=1, ...)`` deliberately skips
        position 0, the candle still being formed, as required by the spec.
        Returned bars are sorted oldest -> newest.
        """
        if count < 1:
            return []
        timeframe = timeframe_constant(htf)
        self.symbol_meta(symbol)  # ensures symbol selected
        with self._lock:
            rates = mt5.copy_rates_from_pos(symbol, timeframe, 1, count)
        if rates is None:
            raise _mt5_error(
                f"دریافت کندل‌های {symbol} {htf} ناموفق بود"
            )
        if len(rates) == 0:
            raise Mt5Error(f"هیچ کندل بسته‌شده‌ای برای {symbol} {htf} موجود نیست.")
        seconds = HTF_SECONDS[htf]
        by_time: dict[int, HtfBar] = {}
        for rate in rates:
            open_time = int(rate["time"])
            by_time[open_time] = HtfBar(
                high=float(rate["high"]),
                low=float(rate["low"]),
                open_time=open_time,
                close_time=open_time + seconds,
            )
        return [by_time[t] for t in sorted(by_time)]

    def tick(self, symbol: str) -> Tick:
        """Return the latest tick, using last price when available."""
        self.ensure_connected()
        with self._lock:
            raw = mt5.symbol_info_tick(symbol)
        if raw is None:
            raise _mt5_error(f"دریافت قیمت لحظه‌ای {symbol} ناموفق بود")
        return Tick(
            bid=float(raw.bid),
            ask=float(raw.ask),
            last=float(raw.last),
            time=int(raw.time),
        )

    def test_connection(self, symbol: str, htf: str) -> ConnectionTest:
        """Non-raising check used by the settings tab."""
        try:
            meta = self.symbol_meta(symbol)
            bars = self.closed_htf_bars(symbol, htf, CONNECTION_TEST_BARS)
            tick = self.tick(symbol)
            return ConnectionTest(
                ok=True,
                message="اتصال برقرار است.",
                symbol=symbol,
                htf=htf,
                bars_received=len(bars),
                last_price=tick.price,
                tick_size=meta.tick_size,
            )
        except Exception as exc:  # noqa: BLE001 - UI needs a message, never a crash
            return ConnectionTest(
                ok=False,
                message=str(exc),
                symbol=symbol,
                htf=htf,
                bars_received=0,
                last_price=None,
                tick_size=None,
            )
