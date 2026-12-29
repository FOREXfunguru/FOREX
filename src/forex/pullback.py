"""Pullback trades: in the direction of a trend, at a pullback to its trend
line.

A pullback trade goes with the trend: a long buys at support after a rise
pulled back to it, a short sells at resistance after a fall bounced up to it.
find_pullback measures that trend and the pullback, for a long (a short is
the mirror image):

1. **the trend:** its start is found as forex.trend finds the start of a
   trend into a level, walking back through the swing lows of 'swing_atr'
   ATRs (see TrendParams), without the rule on tests of the level: the
   lowest point the price rose from without going under it again, retraces
   skipped. If the price went sideways in a range there first, the trend
   starts where it left the range;
2. **its top:** the highest high after the start's candle. The start's own
   high doesn't count: a candle's prices don't tell whether its high came
   before or after its low. When the price spiked down to the start in one
   candle, its high came first, and the rise hadn't begun;
3. **the retracement:** the share of the rise, from the start's low to the
   top's high, that the price gives back down to the SR;
4. **the trend line:** through the bottoms of the candle bodies, the lower
   of their open and close. Stretched under the bodies from the start to
   the top like a rubber band, a line rests on a few of them and runs
   straight in between: no body is below any of its pieces. The trend line
   is the longest rising piece, the line the price kept to the longest;
5. **its breaks:** the closes more than 'line_atr' ATRs below the line
   after the top;
6. **on the line:** the SR is within 'on_line_atr' ATRs of the line where
   it is at the trade's start.

is_pullback flags a trade as a pullback one when the price gave back at most
'max_retrace' of the trend, broke its line with at most 'max_breaks' closes,
and showed no divergence (see forex.divergence), a sign that the trend is
ending.

The ATR is the average range (high - low) of the last 'atr_candles' candles
of TrendParams, in the candles' own timeframe.
"""
from dataclasses import dataclass
from typing import List, Optional, Tuple

from forex.candle import Candle
from forex.trend import TrendParams, _left_range, _walk_back, swings


@dataclass
class PullbackParams:
    """Settings for find_pullback and is_pullback."""
    # a close more than this many ATRs beyond the trend line breaks it
    line_atr: float = 0.25
    # the SR is on the trend line when it's within this many ATRs of it at
    # the trade's start
    on_line_atr: float = 0.75
    # a pullback gives back at most this share of the trend, down to the SR
    # for a long (up to it for a short) ...
    max_retrace: float = 0.35
    # ... and closes beyond the trend line at most this many times after the
    # trend's top
    max_breaks: int = 5
    # no divergence is allowed at the start, on the trade's timeframe or the
    # daily chart
    no_divergence: bool = True

    def __post_init__(self):
        if self.line_atr < 0:
            raise ValueError(f"line_atr can't be negative, got {self.line_atr}")
        if self.on_line_atr < 0:
            raise ValueError(f"on_line_atr can't be negative, got {self.on_line_atr}")
        if self.max_retrace < 0:
            raise ValueError(f"max_retrace can't be negative, got {self.max_retrace}")
        if self.max_breaks < 0:
            raise ValueError(f"max_breaks can't be negative, got {self.max_breaks}")


@dataclass
class TrendLine:
    """A trend line through two candle bodies: their bottoms for a long,
    their tops for a short."""
    first: Candle
    first_price: float
    second: Candle
    second_price: float
    # where the line is at the trade's start, the candle after the last one
    price: float
    # closes more than 'line_atr' ATRs beyond it after the trend's top
    breaks: int
    # the SR minus the line at the trade's start, in ATRs: positive on the
    # trend's side of it (above for a long, below for a short)
    distance: float
    # whether the SR is within 'on_line_atr' ATRs of the line
    on_line: bool


@dataclass
class Pullback:
    """The trend a trade goes with, and the pullback to its SR."""
    # where it started: the lowest low for a long, the highest high for a
    # short
    start: Candle
    # its end: the highest high for a long, the lowest low for a short
    top: Candle
    # candles from its start to the trade's start, the first counted
    length: int
    # share of the move from the start to the top given back at the SR; None
    # if the price didn't move
    retracement: Optional[float]
    # None if the bodies from the start to the top have no rising line
    line: Optional[TrendLine]


def _hull(body: List[float], start: int, end: int) -> List[int]:
    """The lower hull of the points (i, body[i]) from 'start' to 'end': the
    indices it rests on, in order"""
    hull: List[int] = []
    for i in range(start, end + 1):
        while len(hull) >= 2:
            a, b = hull[-2], hull[-1]
            # b is on or above the line from a to i: the hull goes past it
            if (body[b] - body[a]) * (i - a) >= (body[i] - body[a]) * (b - a):
                hull.pop()
            else:
                break
        hull.append(i)
    return hull


def _top(highs: List[float], start: int) -> int:
    """The highest high after the candle at 'start', whose own high may have
    come before its low. The start itself if it's the last."""
    after = range(min(start + 1, len(highs) - 1), len(highs))
    return max(after, key=lambda i: highs[i])


def find_pullback(candles: List[Candle], sr: float, type: str,
                  params: Optional[PullbackParams] = None,
                  trend: Optional[TrendParams] = None) -> Optional[Pullback]:
    """The trend in the direction of a trade of 'type' at 'sr', and its
    trend line: a rise for a "long", a fall for a "short".

    Arguments:
        candles: candles in time order, all of one timeframe, ending with the
                 last one completed before the trade's start
        sr: the support/resistance price
        type: "long" or "short"
        params: PullbackParams; defaults if not given
        trend: TrendParams for the trend's start; defaults if not given

    Returns:
        The Pullback, or None if there are no candles
    """
    p = params or PullbackParams()
    t = trend or TrendParams()
    if type not in ("short", "long"):
        raise ValueError(f"type must be 'short' or 'long', got {type!r}")
    if not candles:
        return None
    n = len(candles)
    last = candles[-t.atr_candles:]
    atr = sum(c.h - c.l for c in last) / len(last)
    # a short is the mirror image of a long: work on negated prices
    s = 1 if type == "long" else -1
    highs = [c.h if s > 0 else -c.l for c in candles]
    lows = [c.l if s > 0 else -c.h for c in candles]
    closes = [s * c.c for c in candles]
    body = [min(s * c.o, s * c.c) for c in candles]
    level = s * sr

    found = swings(highs, lows, t.swing_atr * atr)
    start = _walk_back(highs, lows, [i for i, kind in found if kind == -1],
                       t.max_retrace)
    top = _top(highs, start)
    # a range at the start, before the top
    start = _left_range(highs, lows, closes, start, top, atr, t)
    top = _top(highs, start)
    move = highs[top] - lows[start]
    retracement = (highs[top] - level) / move if move > 0 else None

    hull = _hull(body, start, top)
    rising = [(a, b) for a, b in zip(hull, hull[1:]) if body[b] > body[a]]
    line = None
    if rising:
        a, b = max(rising, key=lambda e: e[1] - e[0])
        slope = (body[b] - body[a]) / (b - a)

        def at(i: int) -> float:
            return body[a] + slope * (i - a)

        breaks = sum(1 for i in range(top + 1, n)
                     if closes[i] < at(i) - p.line_atr * atr)
        distance = (level - at(n)) / atr
        line = TrendLine(candles[a], s * body[a], candles[b], s * body[b],
                         s * at(n), breaks, distance,
                         abs(distance) <= p.on_line_atr)
    return Pullback(candles[start], candles[top], n - start, retracement, line)


def is_pullback(retracement: Optional[float], breaks: Optional[int],
                divergence: Optional[str], divergence_D: Optional[str],
                params: Optional[PullbackParams] = None) -> Optional[bool]:
    """Whether a trade shows the signs of a pullback one.

    Arguments:
        retracement: the share of the trend given back at the SR, as
                     find_pullback measures it; None if the price didn't move
        breaks: closes beyond the trend line after the trend's top; None if
                there's no line
        divergence: "Y", "N" or None (couldn't be told), on the trade's
                    timeframe (see forex.divergence)
        divergence_D: the same on the daily chart
        params: PullbackParams; defaults if not given

    Returns:
        True or False; None if neither divergence is "Y" and one of them
        couldn't be told, when the settings ask for no divergence
    """
    p = params or PullbackParams()
    if retracement is None or breaks is None:
        return False            # no trend, or no line to pull back to
    if retracement > p.max_retrace or breaks > p.max_breaks:
        return False
    if not p.no_divergence:
        return True
    if "Y" in (divergence, divergence_D):
        return False
    if divergence is None or divergence_D is None:
        return None
    return True
