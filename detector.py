"""Pure gap detection and lifecycle helpers.

This module performs no I/O and mirrors the Pine Script reference logic.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from config import WINDOW_SIZE
from models import (
    DIRECTION_BEAR,
    DIRECTION_BULL,
    ActiveGap,
    Gap,
    HtfBar,
)


@dataclass(frozen=True)
class GapDetection:
    """Raw detection result before it becomes a :class:`Gap`."""

    direction: str
    low: float
    high: float

    @property
    def size(self) -> float:
        return self.high - self.low

    @property
    def fail_level(self) -> float:
        return self.low if self.direction == DIRECTION_BULL else self.high


def _round_half_away(value: float) -> float:
    """Pine's math.round behaviour for the positive prices used here."""
    return math.floor(value + 0.5) if value >= 0 else math.ceil(value - 0.5)


def round_to_tick(price: float, tick: float) -> float:
    """Equivalent of Pine ``math.round_to_mintick``."""
    if tick <= 0:
        raise ValueError("tick size must be positive")
    return _round_half_away(price / tick) * tick


def detect_gap(
    first: HtfBar,
    last: HtfBar,
    tick: float,
    min_gap_usd: float,
) -> GapDetection | None:
    """Detect a gap using only the oldest and newest bars of the window.

    ``middle`` is intentionally not part of this comparison, exactly like the
    Pine reference.  The minimum is inclusive (``>= min_gap_usd``).
    """
    bull = first.high < last.low
    bear = last.high < first.low
    if not bull and not bear:
        return None

    low = round_to_tick(first.high if bull else last.high, tick)
    high = round_to_tick(last.low if bull else first.low, tick)
    if high - low < min_gap_usd:
        return None
    return GapDetection(
        direction=DIRECTION_BULL if bull else DIRECTION_BEAR,
        low=low,
        high=high,
    )


def make_gap(
    detection: GapDetection,
    symbol: str,
    htf: str,
    first: HtfBar,
    last: HtfBar,
) -> Gap:
    """Attach context to a raw detection."""
    return Gap(
        symbol=symbol,
        htf=htf,
        direction=detection.direction,
        low=detection.low,
        high=detection.high,
        fail_level=detection.fail_level,
        formed_at=first.open_time,
        last_close_time=last.close_time,
    )


def purge_filled(
    gaps: list[ActiveGap],
    bar_low: float,
    bar_high: float,
) -> tuple[list[ActiveGap], list[ActiveGap]]:
    """Remove gaps whose invalidation level lies inside a candle range.

    Mirrors Pine: ``low <= failLvl and high >= failLvl``.
    Returns ``(remaining, removed)`` preserving chronological order.
    """
    remaining: list[ActiveGap] = []
    removed: list[ActiveGap] = []
    for active in gaps:
        level = active.gap.fail_level
        if bar_low <= level <= bar_high:
            removed.append(active)
        else:
            remaining.append(active)
    return remaining, removed


def touched_by_price(gap: Gap, price: float, tick: float) -> bool:
    """Whether a live tick reached/crossed a gap's invalidation level.

    A tick has no range, so crossing is evaluated in the adverse direction
    with half-tick tolerance.  Bearish gaps invalidate upward, bullish down.
    """
    tolerance = tick / 2
    if gap.is_bull:
        return price <= gap.fail_level + tolerance
    return price >= gap.fail_level - tolerance


def cap_size(
    gaps: list[ActiveGap],
    max_active: int,
) -> tuple[list[ActiveGap], list[ActiveGap]]:
    """Keep only the newest ``max_active`` gaps.

    Returns ``(kept, removed)``; removed entries are oldest first, matching
    Pine's repeated ``array.shift``.
    """
    if max_active < 1:
        raise ValueError("max_active must be at least 1")
    overflow = max(0, len(gaps) - max_active)
    removed = gaps[:overflow]
    kept = gaps[overflow:]
    return kept, removed


def push_window(window: list[HtfBar], bar: HtfBar, size: int = WINDOW_SIZE) -> list[HtfBar]:
    """Append a bar and keep the rolling window at ``size`` entries."""
    updated = [*window, bar]
    if len(updated) > size:
        updated = updated[-size:]
    return updated
