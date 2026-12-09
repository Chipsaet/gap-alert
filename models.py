"""Plain data models shared by detection, storage and UI."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

DIRECTION_BULL = "bull"
DIRECTION_BEAR = "bear"

STATUS_ACTIVE = "active"
STATUS_FILLED = "filled"
STATUS_EXPIRED = "expired"

DIRECTION_LABELS: dict[str, str] = {
    DIRECTION_BULL: "صعودی",
    DIRECTION_BEAR: "نزولی",
}
STATUS_LABELS: dict[str, str] = {
    STATUS_ACTIVE: "فعال",
    STATUS_FILLED: "پر شد",
    STATUS_EXPIRED: "منقضی",
}


@dataclass(frozen=True)
class HtfBar:
    """A fully closed HTF candle."""

    high: float
    low: float
    open_time: int
    close_time: int


@dataclass(frozen=True)
class BarSnapshot:
    """Serializable copy of one candle for alert details."""

    high: float
    low: float
    open_time: int
    close_time: int

    @classmethod
    def from_bar(cls, bar: HtfBar) -> "BarSnapshot":
        return cls(
            high=bar.high,
            low=bar.low,
            open_time=bar.open_time,
            close_time=bar.close_time,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "high": self.high,
            "low": self.low,
            "open_time": self.open_time,
            "close_time": self.close_time,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BarSnapshot":
        return cls(
            high=float(data["high"]),
            low=float(data["low"]),
            open_time=int(data["open_time"]),
            close_time=int(data["close_time"]),
        )


@dataclass(frozen=True)
class Gap:
    """A detected price gap and its invalidation level."""

    symbol: str
    htf: str
    direction: str
    low: float
    high: float
    fail_level: float
    formed_at: int
    last_close_time: int

    @property
    def size(self) -> float:
        return self.high - self.low

    @property
    def is_bull(self) -> bool:
        return self.direction == DIRECTION_BULL

    @property
    def key(self) -> str:
        """Stable dedupe key: symbol + HTF + first candle open time + direction."""
        return f"{self.symbol}|{self.htf}|{self.formed_at}|{self.direction}"


@dataclass
class ActiveGap:
    """Persisted active gap (may be silent or linked to an alert record)."""

    gap: Gap
    created_at: int
    alert_id: int | None = None
    filled_at: int | None = None

    @property
    def key(self) -> str:
        return self.gap.key


@dataclass
class AlertRecord:
    """A real (non-test) alert stored in the history database."""

    id: int | None
    created_at: int
    symbol: str
    htf: str
    direction: str
    low: float
    high: float
    size: float
    fail_level: float
    status: str = STATUS_ACTIVE
    filled_at: int | None = None
    first_bar: BarSnapshot | None = None
    middle_bar: BarSnapshot | None = None
    last_bar: BarSnapshot | None = None

    @classmethod
    def from_gap(
        cls,
        gap: Gap,
        created_at: int,
        first: HtfBar,
        middle: HtfBar,
        last: HtfBar,
        status: str = STATUS_ACTIVE,
    ) -> "AlertRecord":
        return cls(
            id=None,
            created_at=created_at,
            symbol=gap.symbol,
            htf=gap.htf,
            direction=gap.direction,
            low=gap.low,
            high=gap.high,
            size=gap.size,
            fail_level=gap.fail_level,
            status=status,
            first_bar=BarSnapshot.from_bar(first),
            middle_bar=BarSnapshot.from_bar(middle),
            last_bar=BarSnapshot.from_bar(last),
        )

    @property
    def window_bars(self) -> list[BarSnapshot]:
        return [b for b in (self.first_bar, self.middle_bar, self.last_bar) if b is not None]
