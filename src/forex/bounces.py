"""Bounces off a trade's support/resistance level before the trade.

A bounce is a visit of the price to the level that it was pushed back from.
Only bounces from the side the trade is on count:

- for a short, resistance bounces: price came up to the level from below
  and was pushed back down;
- for a long, support bounces: price came down to the level from above and
  bounced back up.

The level's area (its HArea) is the S/R price +- 'sr_pips' pips. A visit
counts as a bounce when:

1. price enters the area from the bounce side (from below for a short),
   having got more than 1 ATR away on that side, before the candle that
   enters it, since it was last beyond the level, so it isn't just passing
   through after a break;
2. it gets away again: a close more than 'away_atr' ATRs beyond the area, on
   the bounce side, within 'max_candles' candles of its last touch of the
   area. The visit lasts while price keeps coming back into the area;
3. the level doesn't break first: a close more than 'break_atr' ATRs beyond
   the far side of the area (above it for a short) ends the visit. A smaller
   poke through it is part of the visit;
4. it stays away: for the next 'min_away' candles, no close is back inside
   the area. Wicks may poke in.

The ATR is the average range (high - low) of the 'atr_candles' candles
before the visit, in the candles' own timeframe, so the rules mean the same
on every pair and timeframe.

Example:
    clist = Connect(instrument="GBP_AUD", granularity="H12").query(
        "2016-01-01T21:00:00", "2018-10-11T21:00:00")
    for b in find_bounces(clist.candles, 1.87074, "short", "GBP_AUD"):
        b.turning_point.time, b.turning_point.h
"""
from dataclasses import dataclass
from typing import List, Optional

from forex.candle import Candle
from forex.utils import pip_size


@dataclass
class BounceParams:
    """Settings for find_bounces. The defaults count the bounces marked by
    hand on several H8 trades."""
    # half-width of the level's area, in pips
    sr_pips: float = 10.0
    # a bounce gets more than this many ATRs beyond the area
    away_atr: float = 1.0
    # ... within this many candles of the visit's last touch of the area
    max_candles: int = 15
    # after getting away, no close back inside the area for this many candles
    min_away: int = 5
    # the level breaks with a close more than this many ATRs beyond the far
    # side of the area; a smaller poke is part of the visit
    break_atr: float = 0.75
    # candles the ATR is averaged over
    atr_candles: int = 14
    # candles before a trade's start that forex-journal counts bounces in;
    # find_bounces itself uses all the candles it's given
    lookback: int = 1000


@dataclass
class Bounce:
    """One bounce off the level."""
    # the candle where the visit started, entering the area
    first_touch: Candle
    # the visit's highest candle for resistance, lowest for support: where
    # the price turned
    turning_point: Candle
    # the candle whose close got far enough away
    away: Candle
    # the ATR the visit was judged with
    atr: float


def find_bounces(candles: List[Candle], sr: float, type: str, pair: str,
                 params: Optional[BounceParams] = None) -> List[Bounce]:
    """The bounces off the level 'sr' in 'candles', from the side of a trade
    of 'type': resistance bounces for a "short", support bounces for a
    "long".

    Arguments:
        candles: candles in time order, all of one timeframe. Every one of
                 them is looked at; the first 'atr_candles' only for the ATR
        sr: the support/resistance price
        type: "short" or "long"
        pair: the instrument, for the pip size
        params: BounceParams; defaults if not given

    Returns:
        The bounces, oldest first
    """
    p = params or BounceParams()
    if type not in ("short", "long"):
        raise ValueError(f"type must be 'short' or 'long', got {type!r}")
    support = type == "long"
    width = p.sr_pips * pip_size(pair)
    low, high = sr - width, sr + width

    def atr_at(i: int) -> float:
        before = candles[i - p.atr_candles:i]
        return sum(c.h - c.l for c in before) / len(before)

    def enters(c: Candle) -> bool:
        """reaches the area from the bounce side"""
        return c.l <= high if support else c.h >= low

    def away(c: Candle, atr: float) -> bool:
        """closes far enough beyond the area on the bounce side"""
        if support:
            return c.c > high + p.away_atr * atr
        return c.c < low - p.away_atr * atr

    def broke(c: Candle, atr: float) -> bool:
        """closes far enough beyond the far side of the area"""
        if support:
            return c.c < low - p.break_atr * atr
        return c.c > high + p.break_atr * atr

    def inside(c: Candle) -> bool:
        """closes back inside the area, or beyond it"""
        return c.c <= high if support else c.c >= low

    def side(c: Candle, atr: float) -> int:
        """+1: closes on the bounce side, outside the area; -1: the level
        broke; 0: in between"""
        if broke(c, atr):
            return -1
        if support:
            return 1 if c.c > high else 0
        return 1 if c.c < low else 0

    bounces: List[Bounce] = []
    last_side = 0           # the side of the last close outside the area
    established = False     # 1 ATR away on the bounce side since a break
    i = p.atr_candles
    while i < len(candles):
        c = candles[i]
        atr = atr_at(i)
        # a visit needs the price to have got away before this candle: one
        # that falls through the area and closes far below it (for a short)
        # comes from the other side
        if not (last_side == 1 and established and enters(c)):
            if broke(c, atr):
                established = False
            elif away(c, atr):
                established = True
            s = side(c, atr)
            if s != 0:
                last_side = s
            i += 1
            continue

        # a visit: until price gets away, the level breaks, or it's been
        # max_candles candles since its last touch of the area
        result, j, last_touch = None, i, i
        while j < len(candles):
            if broke(candles[j], atr):
                result = "broke"
                break
            if away(candles[j], atr):
                result = "bounce"
                break
            if enters(candles[j]):
                last_touch = j
            if j - last_touch >= p.max_candles:
                break
            j += 1
        j = min(j, len(candles) - 1)
        visit = candles[i:j + 1]

        if result == "bounce":
            after = candles[j + 1:j + 1 + p.min_away]
            last_side = 1
            if len(after) == p.min_away and not any(inside(a) for a in after):
                turning = (min(visit, key=lambda v: v.l) if support
                           else max(visit, key=lambda v: v.h))
                bounces.append(Bounce(c, turning, candles[j], atr))
                # no new visit while the bounce is being confirmed
                i = j + 1 + p.min_away
                continue
        elif result == "broke":
            last_side = -1
            established = False
        else:
            outside = [side(v, atr) for v in visit if side(v, atr) != 0]
            last_side = outside[-1] if outside else 0
        i = j + 1
    return bounces
