"""The indecision candle (IC) at a trade's start.

The IC is the candle where the move into a trade's level stalled or turned
before the trade, at the trade's support/resistance level (its HArea). Of
the last few completed candles before the start, the candidates are those
that touch the HArea, the area 'sr_pips' pips either side of the trade's
S/R level, if one is given (touching the area is enough: the candle needn't
reach the S/R price itself), and that are either:

- a doji: a body of at most 'max_body' % of the range, with long wicks; or
- a reversal candle: one that turns in the trade's direction, red after a
  green candle for a short, green after a red one for a long.

Of the candidates, the IC is the one reaching furthest towards the swing:
the highest high for a short, the lowest low for a long (the latest, if
several are equal).

The candle containing the start hasn't closed when the trade is entered, so
it's never the IC.

Example:
    clist = Connect(instrument="AUD_USD", granularity="H8").query(
        "2025-04-10T21:00:00", "2025-04-15T21:00:00")
    ic = find_ic(clist.candles, datetime(2025, 4, 15, 18, 11), "short", "H8",
                 sr=0.63755, pair="AUD_USD")
"""
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional

from forex.candle import Candle
from forex.utils import periodToDelta, pip_size


@dataclass
class ICParams:
    """Settings for find_ic. The defaults pick the ICs marked by hand on
    eight H8 trades."""
    # completed candles before the start in which the IC is looked for
    bars: int = 8
    # a doji's body is at most this % of its range
    max_body: float = 25.0
    # reversal candles can be the IC too
    reversals: bool = True
    # half-width of the HArea, in pips: the IC's range overlaps the trade's
    # S/R level +- this many pips
    sr_pips: float = 15.0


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


def _body_perc(c: Candle) -> float:
    rng = c.h - c.l
    return 0.0 if rng == 0 else 100 * abs(c.c - c.o) / rng


def _reverses(c: Candle, previous: Candle, type: str) -> bool:
    """Whether 'c' turns in the trade's direction after 'previous'"""
    if type == "short":
        return c.c < c.o and previous.c > previous.o
    return c.c > c.o and previous.c < previous.o


def find_ic(candles: List[Candle], start: datetime, type: str, timeframe: str,
            sr: Optional[float] = None, pair: Optional[str] = None,
            params: Optional[ICParams] = None) -> Optional[Candle]:
    """The indecision candle of a trade starting at 'start'.

    Arguments:
        candles: candles of 'timeframe', in time order, covering at least
                 'params.bars' candles before 'start'
        start: when the trade starts, in UTC like the candles
        type: "short" or "long"
        timeframe: the candles' timeframe, e.g. "H8" or "D"
        sr: the trade's support/resistance level. If given, the IC's range
            must overlap its HArea, sr +- params.sr_pips pips.
        pair: the instrument, for the pip size; needed with 'sr'
        params: ICParams; defaults if not given

    Returns:
        The IC, or None if none of the candles qualifies
    """
    p = params or ICParams()
    if type not in ("short", "long"):
        raise ValueError(f"type must be 'short' or 'long', got {type!r}")
    if sr is not None and pair is None:
        raise ValueError("pair is needed with sr, for the pip size")
    done = completed_candles(candles, start, timeframe)
    first = max(0, len(done) - p.bars)
    found = [c for i, c in enumerate(done) if i >= first and (
        _body_perc(c) <= p.max_body
        or (p.reversals and i > 0 and _reverses(c, done[i - 1], type)))]
    if sr is not None:
        width = p.sr_pips * pip_size(pair)
        found = [c for c in found if c.l - width <= sr <= c.h + width]
    if not found:
        return None
    # the furthest towards the swing; the latest of equals
    if type == "short":
        return max(reversed(found), key=lambda c: c.h)
    return min(reversed(found), key=lambda c: c.l)
