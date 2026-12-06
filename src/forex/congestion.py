"""Congestion after the indecision candle (IC): a window of candles where
the trade's side isn't in control.

Each candle is compared with the one before it:

- buyers are in control when it makes a higher high, by more than
  'step_pips' pips, without a lower low, and closes up (a green candle);
- sellers are in control when it makes a lower low, by more than
  'step_pips' pips, without a higher high, and closes down (a red candle);
- otherwise neither is: the candle is inside or outside the one before,
  only a few pips past it, or closes against its step, like a green candle
  with a lower low.

The congestion window of a trade is the run of consecutive candles that
move sideways or against the trade, starting with the candle right after
the IC (see forex.indecision). It ends when the trade's side breaks out: a
candle where sellers (for a short) or buyers (for a long) are in control,
and that closes more than 'breakout_pips' pips outside the range of the
bodies of the IC and the window so far, below their lowest open or close
for a short, above their highest for a long. Wicks don't count, so the range
doesn't creep along with a slow trend. A candle of the trade's side that
closes inside the range, or only just outside it, is a dip within the
congestion and belongs to the window. If the trade ends first, the window
stops with the candle where it hit its SL or TP. Only windows of at least
'min_candles' candles count.

Example:
    ic = find_ic(clist.candles, start, "short", "H8", sr=0.63755, pair="AUD_USD")
    congestion_after(clist.candles, ic, "AUD_USD", "short")   # 5, 0, or None
"""
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional

from forex.candle import Candle
from forex.utils import pip_size


@dataclass
class CongestionParams:
    """Settings for congestion_after."""
    # for buyers (sellers) to be in control, a candle's high (low) must be
    # more than this many pips past the previous candle's
    step_pips: float = 3.0
    # shorter congestion windows don't count: congestion_after gives 0
    min_candles: int = 3
    # the trade's side breaks out of the congestion when a candle it
    # controls closes more than this many pips past the range
    breakout_pips: float = 5.0


def in_control(candle: Candle, previous: Candle, pair: str,
               step_pips: float = CongestionParams.step_pips) -> Optional[str]:
    """Who is in control in 'candle', compared with 'previous': "buyers"
    (a higher high by more than 'step_pips', no lower low, and a green
    candle), "sellers" (a lower low by more than 'step_pips', no higher
    high, and a red candle), or None for neither."""
    step = step_pips * pip_size(pair)
    if candle.h - previous.h > step and candle.l >= previous.l \
            and candle.c > candle.o:
        return "buyers"
    if previous.l - candle.l > step and candle.h <= previous.h \
            and candle.c < candle.o:
        return "sellers"
    return None


def congestion_after(candles: List[Candle], ic: Candle, pair: str, type: str,
                     params: Optional[CongestionParams] = None,
                     end: Optional[datetime] = None) -> Optional[int]:
    """The number of candles in the congestion window right after the IC.

    Arguments:
        candles: candles in time order, including 'ic' and those after it
        ic: the trade's indecision candle, one of 'candles'
        pair: the instrument, for the pip size
        type: "short" (the window ends when sellers are in control) or
              "long" (when buyers are)
        params: CongestionParams; defaults if not given
        end: when the trade ended, e.g. hit its SL or TP, if it has: the
             window stops with the candle containing it

    Returns:
        The number of candles in the window, from the one after the IC to
        the one before the trade's side breaks out, or 0 if that's fewer
        than params.min_candles. None if the window runs to the last of
        'candles', so its length isn't known yet.
    """
    p = params or CongestionParams()
    if type not in ("short", "long"):
        raise ValueError(f"type must be 'short' or 'long', got {type!r}")
    trade_side = "sellers" if type == "short" else "buyers"
    times = [c.time for c in candles]
    if ic.time not in times:
        raise ValueError(f"the IC ({ic.time}) isn't one of the candles")
    i = times.index(ic.time)
    # the range of the bodies of the IC and the window
    low, high = min(ic.o, ic.c), max(ic.o, ic.c)
    margin = p.breakout_pips * pip_size(pair)
    n = 0
    for previous, candle in zip(candles[i:], candles[i + 1:]):
        if end is not None and candle.time > end:
            break       # the trade was over
        if in_control(candle, previous, pair, p.step_pips) == trade_side:
            out = (candle.c < low - margin if type == "short"
                   else candle.c > high + margin)
            if out:
                break   # the trade's side broke out of the range
        n += 1
        low = min(low, candle.o, candle.c)
        high = max(high, candle.o, candle.c)
    else:
        return None     # still running at the last candle
    return n if n >= p.min_candles else 0
