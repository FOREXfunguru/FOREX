"""The trend that brought the price to a trade's support/resistance level.

A countertrend trade is placed against the trend that brought the price to
its level: a short sells at resistance after the price rose to it, a long
buys at support after it fell to it. find_trend finds where that trend
started, for a short (a long is the mirror image):

1. **swings:** a swing low is confirmed when the price then rises
   'swing_atr' ATRs above it, and a swing high when it then falls that far
   below it. Smaller moves are part of the leg they are in;
2. **walk back:** from the start, through the swing lows. A low with a lower
   one after it isn't where the trend started. Nor is a low the price fell
   to after it had reached the level: that is a pullback between tests of
   the level, and the trend began before the first test. Nor is a retrace:
   a low that gave back no more than 'max_retrace' of the rise from the
   swing low before it, as the trend went on after it;
3. **the trend's start** is the first low that is none of these: the lowest
   point before the price rose to the level. If there's none, it's the
   lowest low of the candles;
4. **the trend's length** runs from its start to the first candle that
   reached the level: the time the price then spent testing the level isn't
   part of the trend.

The caller can stop the walk at the last clear break of the level (see
forex.breaks): the price can't have started rising to the level while it was
above it.

The level is reached when the price gets into its area, the S/R price
+- 'sr_atr' ATRs. The number of times it was reached since the trend's
start, each in a separate leg up, is the number of tests of the level.

The ATR is the average range (high - low) of the last 'atr_candles'
candles, in the candles' own timeframe, so the rules mean the same on every
pair, however big its pips are against its moves.

Example:
    clist = Connect(instrument="GBP_AUD", granularity="H12").query(
        "2018-06-01T21:00:00", "2018-10-11T09:00:00")
    t = find_trend(clist.candles, 1.87074, "short")
    t.start.time, t.start.l, t.length, t.retests
    # 2018-08-08 21:00:00 1.72834 90 1
"""
from dataclasses import dataclass
from typing import List, Optional, Tuple

from forex.candle import Candle


@dataclass
class TrendParams:
    """Settings for find_trend."""
    # a swing low (high) is confirmed when the price then rises (falls) this
    # many ATRs from it
    swing_atr: float = 4.0
    # candles the ATR is averaged over: the last ones
    atr_candles: int = 100
    # half-width of the level's area, in ATRs
    sr_atr: float = 0.25
    # a pullback low that gave back at most this share of the rise (fall,
    # for a long) from the swing low before it is a retrace in the trend,
    # not its start; 0 makes every pullback a new start
    max_retrace: float = 0.618
    # completed candles before a trade's start that forex-journal looks for
    # the trend's start in; find_trend itself uses all the candles it's given
    lookback: int = 3000

    def __post_init__(self):
        if self.swing_atr <= 0:
            raise ValueError(f"swing_atr must be positive, got {self.swing_atr}")
        if self.atr_candles < 1:
            raise ValueError(f"atr_candles must be at least 1, got {self.atr_candles}")
        if self.sr_atr < 0:
            raise ValueError(f"sr_atr can't be negative, got {self.sr_atr}")
        if not 0 <= self.max_retrace < 1:
            raise ValueError(f"max_retrace must be at least 0 and below 1, "
                             f"got {self.max_retrace}")
        if self.lookback < 1:
            raise ValueError(f"lookback must be at least 1, got {self.lookback}")


@dataclass
class Trend:
    """The trend that brought the price to the level."""
    # where it started: the lowest low for a short, the highest high for a long
    start: Candle
    # candles from its start to the first one that reached the level, both
    # counted; to the last candle if none did
    length: int
    # times the price reached the level since then, each in a separate leg
    retests: int


def swings(highs: List[float], lows: List[float],
           threshold: float) -> List[Tuple[int, int]]:
    """The confirmed swings of a price series, alternating: (index, -1) for
    a swing low, confirmed when a later high is 'threshold' above it before
    the price goes lower, and (index, 1) for a swing high, confirmed when a
    later low is 'threshold' below it. The last, unconfirmed extreme isn't
    included."""
    out: List[Tuple[int, int]] = []
    if not highs:
        return out
    lo_i = hi_i = 0
    direction = 0       # 1: rising from a swing low; -1: falling from a high
    for i in range(1, len(highs)):
        if direction >= 0 and highs[i] > highs[hi_i]:
            hi_i = i
        if direction <= 0 and lows[i] < lows[lo_i]:
            lo_i = i
        if direction == 0:
            if highs[i] - lows[lo_i] >= threshold and lo_i < i:
                out.append((lo_i, -1))
                direction, hi_i = 1, i
            elif highs[hi_i] - lows[i] >= threshold and hi_i < i:
                out.append((hi_i, 1))
                direction, lo_i = -1, i
        elif direction == 1 and highs[hi_i] - lows[i] >= threshold:
            out.append((hi_i, 1))
            direction, lo_i = -1, i
        elif direction == -1 and highs[i] - lows[lo_i] >= threshold:
            out.append((lo_i, -1))
            direction, hi_i = 1, i
    return out


def _gave_back(highs: List[float], lows: List[float], prev: int,
               low: int) -> float:
    """The share of the rise from the swing low at 'prev' to the top before
    the swing low at 'low' that the price gave back by 'low': 1 or more if
    'low' is as low or lower than 'prev'"""
    top = max(highs[prev:low + 1])
    rise = top - lows[prev]
    return (top - lows[low]) / rise if rise > 0 else 1.0


def find_trend(candles: List[Candle], sr: float, type: str,
               params: Optional[TrendParams] = None,
               since: int = 0) -> Optional[Trend]:
    """The trend that brought the price to the level 'sr' in 'candles',
    before a trade of 'type': a rise to it for a "short", a fall to it for a
    "long".

    Arguments:
        candles: candles in time order, all of one timeframe, ending with the
                 last one completed before the trade's start
        sr: the support/resistance price
        type: "short" or "long"
        params: TrendParams; defaults if not given
        since: the index of the first candle the trend can start at, e.g. the
               first after the last clear break of the level

    Returns:
        The Trend, or None if there are no candles from 'since' on
    """
    p = params or TrendParams()
    if type not in ("short", "long"):
        raise ValueError(f"type must be 'short' or 'long', got {type!r}")
    since = max(0, since)
    window = candles[since:]
    if not window:
        return None
    last = window[-p.atr_candles:]
    atr = sum(c.h - c.l for c in last) / len(last)
    # a long is the mirror image of a short: work on negated prices
    if type == "short":
        highs, lows = [c.h for c in window], [c.l for c in window]
        edge = sr - p.sr_atr * atr
    else:
        highs, lows = [-c.l for c in window], [-c.h for c in window]
        edge = -(sr + p.sr_atr * atr)
    found = swings(highs, lows, p.swing_atr * atr)
    swing_lows = [i for i, kind in found if kind == -1]

    # the lowest low after each candle, to tell whether a low was undercut
    n = len(window)
    lowest_after = [float("inf")] * (n + 1)
    for i in range(n - 1, -1, -1):
        lowest_after[i] = min(lows[i], lowest_after[i + 1])

    start = None
    for k in range(len(swing_lows) - 1, -1, -1):
        i = swing_lows[k]
        if lows[i] > lowest_after[i + 1]:
            continue            # a lower low came later
        before = swing_lows[k - 1] if k > 0 else 0
        if max(highs[before:i + 1]) >= edge:
            continue            # a pullback between tests of the level
        if k > 0 and _gave_back(highs, lows, before, i) <= p.max_retrace:
            continue            # a retrace in the trend
        start = i
        break
    if start is None:
        start = min(range(n), key=lambda i: lows[i])

    # the tests of the level: legs up from the start that reached its area.
    # Each confirmed swing high ends one; the last leg may still be going.
    retests = sum(1 for i, kind in found
                  if kind == 1 and i > start and highs[i] >= edge)
    lows_after = [i for i in swing_lows if i > start]
    last_low = lows_after[-1] if lows_after else start
    ended = any(kind == 1 and i > last_low for i, kind in found)
    if not ended and max(highs[last_low:]) >= edge:
        retests += 1
    # the trend ends at the first test of the level
    first_test = next((i for i in range(start, n) if highs[i] >= edge), n - 1)
    return Trend(window[start], first_test - start + 1, retests)
