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
   the level, and the trend began before the first test. That's so if the
   price reached the level since the swing low before it, or if it had come
   up to the level from a lower low and the pullback gave back no more than
   'tested_retrace' of that rise. Nor is a retrace:
   a low that gave back no more than 'max_retrace' of the rise from the
   swing low before it, as the trend went on after it;
3. **the trend's start** is the first low that is none of these: the lowest
   point before the price rose to the level. If there's none, it's the
   lowest low of the candles;
4. **a range at the start:** if the price then went sideways under a high
   it touched at least 'range_touches' times before rising through it, the
   trend starts where it left the range: at the lowest low between the
   last touch and the first close more than 'range_break_atr' ATRs above
   that high. The touches are swing highs of 'range_swing_atr' ATRs within
   'range_atr' ATRs of the first one, and the range has to last at least
   'range_candles' candles from the start. A swing high further above the
   first one means the trend made progress first: there's no range at its
   start. Nor is there one if the range was a pullback in a rising channel:
   if its top and later swing highs, at least 'channel_touches' in all and
   one after the close that left it, lie within 'channel_atr' ATRs of a
   line that rose more than 'range_atr' ATRs from the top to that close,
   and the price stayed between that line and a parallel one through the
   trend's start, closing no further than 'channel_atr' ATRs outside them;
5. **the trend's length** runs from its start to the first candle that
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
    # a swing low (high) after the price came up (down) to the level from a
    # lower (higher) low is a pullback between tests of the level, not the
    # trend's start, if it gave back at most this share of that move; 0
    # turns the check off
    tested_retrace: float = 0.382
    # completed candles before a trade's start that forex-journal looks for
    # the trend's start in; find_trend itself uses all the candles it's given
    lookback: int = 3000
    # a range at the trend's start: the price touched a high (a low, for a
    # long) at least this many times before leaving the range through it,
    # and the trend starts where it left; 0 turns the rule off
    range_touches: int = 2
    # the touches are swing highs (lows) of this many ATRs ...
    range_swing_atr: float = 2.0
    # ... within this many ATRs of the first one
    range_atr: float = 1.0
    # the price leaves the range with a close more than this many ATRs
    # beyond the touched high (low)
    range_break_atr: float = 0.25
    # a range lasts at least this many candles, from the trend's start to the
    # close that leaves it
    range_candles: int = 45
    # no range if it was a pullback in a rising channel: the range's top and
    # later swing highs (lows), this many in all, on a rising line, and the
    # price inside that line and a parallel one through the trend's start;
    # 0 turns the check off
    channel_touches: int = 3
    # the highs (lows) are within this many ATRs of the line, and no close
    # is further than this outside the channel
    channel_atr: float = 0.25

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
        if not 0 <= self.tested_retrace < 1:
            raise ValueError(f"tested_retrace must be at least 0 and below 1, "
                             f"got {self.tested_retrace}")
        if self.lookback < 1:
            raise ValueError(f"lookback must be at least 1, got {self.lookback}")
        if self.range_touches < 0:
            raise ValueError(f"range_touches can't be negative, got {self.range_touches}")
        if self.range_swing_atr <= 0:
            raise ValueError(f"range_swing_atr must be positive, got {self.range_swing_atr}")
        if self.range_atr < 0:
            raise ValueError(f"range_atr can't be negative, got {self.range_atr}")
        if self.range_break_atr < 0:
            raise ValueError(f"range_break_atr can't be negative, got {self.range_break_atr}")
        if self.range_candles < 0:
            raise ValueError(f"range_candles can't be negative, got {self.range_candles}")
        if self.channel_touches < 0:
            raise ValueError(f"channel_touches can't be negative, got {self.channel_touches}")
        if self.channel_atr < 0:
            raise ValueError(f"channel_atr can't be negative, got {self.channel_atr}")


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


def _walk_back(highs: List[float], lows: List[float], swing_lows: List[int],
               max_retrace: float, edge: Optional[float] = None,
               tested_retrace: float = 0) -> int:
    """Where a rise to the last candle started: walking back through the
    swing lows, the first that the price didn't go under later, that isn't
    a retrace (a low giving back at most 'max_retrace' of the rise from the
    swing low before it) and, with an 'edge', that the price didn't fall to
    after reaching it, as a pullback between tests of the level. A low is
    such a pullback if the price reached the level since the swing low
    before it, or if it rose to the level from a lower low before and the
    low gave back at most 'tested_retrace' of that rise. The lowest low if
    no swing low is any of that."""
    # the lowest low after each candle, to tell whether a low was undercut
    n = len(lows)
    lowest_after = [float("inf")] * (n + 1)
    for i in range(n - 1, -1, -1):
        lowest_after[i] = min(lows[i], lowest_after[i + 1])
    # with an edge, the lowest low before the last test of the level before
    # each candle: the rise from it reached the level
    tested_from = [-1] * (n + 1)
    if edge is not None and tested_retrace > 0:
        lowest = -1
        for j in range(n):
            tested_from[j + 1] = lowest if highs[j] >= edge else tested_from[j]
            if lowest < 0 or lows[j] < lows[lowest]:
                lowest = j
    for k in range(len(swing_lows) - 1, -1, -1):
        i = swing_lows[k]
        if lows[i] > lowest_after[i + 1]:
            continue            # a lower low came later
        before = swing_lows[k - 1] if k > 0 else 0
        if edge is not None and max(highs[before:i + 1]) >= edge:
            continue            # a pullback between tests of the level
        low = tested_from[i]
        if low >= 0 and lows[low] < lows[i]:
            if _gave_back(highs, lows, low, i) <= tested_retrace:
                continue        # the same, after a rise from a lower low
        if k > 0 and _gave_back(highs, lows, before, i) <= max_retrace:
            continue            # a retrace in the trend
        return i
    return min(range(n), key=lambda i: lows[i])


def _in_channel(highs: List[float], lows: List[float], closes: List[float],
                tops: List[int], start: int, top: int, left: int, end: int,
                atr: float, p: TrendParams) -> bool:
    """Whether a range at the start of a rise from 'start' was a pullback in
    a rising channel: its 'top' and later swing highs ('tops', in order), one
    of them at or after the close that left the range ('left') and none
    after 'end', on a line that rose more than a touch of the range from
    'top' to 'left'; and the price inside that line and a parallel one
    through 'start'."""
    tol = p.channel_atr * atr
    for j in tops:
        if j < left or j > end:
            continue
        slope = (highs[j] - highs[top]) / (j - top)
        # a line that rose no more than that is the range's top itself
        if slope * (left - top) <= p.range_atr * atr:
            continue

        def line(i: int) -> float:
            return highs[top] + slope * (i - top)

        width = line(start) - lows[start]
        if any(closes[i] > line(i) + tol for i in range(top, j + 1)):
            continue
        if any(closes[i] < line(i) - width - tol for i in range(start, j + 1)):
            continue
        on = sum(1 for i in tops if top <= i <= j and abs(highs[i] - line(i)) <= tol)
        if on >= p.channel_touches:
            return True
    return False


def _left_range(highs: List[float], lows: List[float], closes: List[float],
                start: int, end: int, atr: float, p: TrendParams) -> int:
    """Where a rise from 'start' left a range it began in, scanning the
    candles up to 'end' in order: the lowest low between the range's last
    touch and the close that left it. 'start' if there was no range, or if
    it was a pullback in a rising channel."""
    if p.range_touches == 0 or end - start < 2:
        return start
    found = swings(highs[start:end + 1], lows[start:end + 1],
                   p.range_swing_atr * atr)
    order = [start + i for i, kind in found if kind == 1]
    tops = set(order)
    first = ceiling = None
    touches: List[int] = []
    for i in range(start, end + 1):
        if (len(touches) >= p.range_touches
                and closes[i] > ceiling + p.range_break_atr * atr):
            if i - start < p.range_candles:
                return start        # too short to be a range
            top = max(touches, key=lambda j: highs[j])
            if p.channel_touches and _in_channel(highs, lows, closes, order,
                                                 start, top, i, end, atr, p):
                return start
            return min(range(touches[-1], i + 1), key=lambda j: lows[j])
        if i in tops:
            if first is None:
                first = ceiling = highs[i]
                touches = [i]
            elif highs[i] > first + p.range_atr * atr:
                return start        # a higher high: the trend went on
            elif highs[i] >= ceiling - p.range_atr * atr:
                touches.append(i)
                ceiling = max(ceiling, highs[i])
    return start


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
        closes = [c.c for c in window]
        edge = sr - p.sr_atr * atr
    else:
        highs, lows = [-c.l for c in window], [-c.h for c in window]
        closes = [-c.c for c in window]
        edge = -(sr + p.sr_atr * atr)
    found = swings(highs, lows, p.swing_atr * atr)
    swing_lows = [i for i, kind in found if kind == -1]
    n = len(window)
    start = _walk_back(highs, lows, swing_lows, p.max_retrace, edge,
                       p.tested_retrace)
    # a range at the start, before the first test of the level
    first_test = next((i for i in range(start, n) if highs[i] >= edge), n - 1)
    start = _left_range(highs, lows, closes, start, first_test, atr, p)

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
