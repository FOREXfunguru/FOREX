"""The indecision candle (IC) at a trade's start.

The IC is the candle where the move into the trade's level stalled before
the trade: the highest high (short) or lowest low (long) of the last few
completed candles before the trade starts. Buyers and sellers fought over
the level there, so it usually has long wicks and a small body, a doji or
spinning top. Candle.indecision_c checks that shape.

Only completed candles count: the candle containing the start hasn't closed
when the trade is entered.

Example:
    clist = Connect(instrument="GBP_AUD", granularity="H12").query(
        "2018-09-20T21:00:00", "2018-10-11T21:00:00")
    ic = find_ic(clist.candles, datetime(2018, 10, 11, 21), "short", "H12")
    ic.time, ic.indecision_c(gparams.ic_perc)
"""
from datetime import datetime
from typing import List, Optional

from forex.candle import Candle
from forex.utils import periodToDelta

# completed candles before the start in which the IC is looked for
IC_BARS = 8


def completed_candles(candles: List[Candle], start: datetime, timeframe: str,
                      include_start_candle: bool = False) -> List[Candle]:
    """The candles available at 'start': those that closed by then, plus
    optionally the one containing 'start', which is still forming."""
    period = periodToDelta(1, timeframe)
    if include_start_candle:
        return [c for c in candles if c.time <= start]
    return [c for c in candles if c.time + period <= start]


def swing_index(candles: List[Candle], side: str) -> int:
    """Index of the highest high (side "high") or the lowest low (side
    "low") in 'candles', the earliest if several are equal."""
    if side not in ("high", "low"):
        raise ValueError(f"side must be 'high' or 'low', got {side!r}")
    if not candles:
        raise ValueError("no candles")
    best = 0
    for i, c in enumerate(candles):
        if (c.h > candles[best].h) if side == "high" else (c.l < candles[best].l):
            best = i
    return best


def find_ic(candles: List[Candle], start: datetime, type: str, timeframe: str,
            bars: int = IC_BARS) -> Optional[Candle]:
    """The indecision candle of a trade starting at 'start'.

    Arguments:
        candles: candles of 'timeframe', in time order, covering at least
                 'bars' candles before 'start'
        start: when the trade starts, in UTC like the candles
        type: "short" (the IC is the highest high) or "long" (lowest low)
        timeframe: the candles' timeframe, e.g. "H8" or "D"
        bars: how many completed candles before 'start' to look in

    Returns:
        The IC, or None if no candle closed before 'start'
    """
    if type not in ("short", "long"):
        raise ValueError(f"type must be 'short' or 'long', got {type!r}")
    recent = completed_candles(candles, start, timeframe)[-bars:]
    if not recent:
        return None
    return recent[swing_index(recent, "high" if type == "short" else "low")]
