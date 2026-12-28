"""Whether a trade is a range one: placed at a level the price keeps
bouncing off, with neither a trend that the trade goes with nor a long one
into the level.

A range trade sells at a resistance, or buys at a support, that has turned
the price back several times while it went back and forth. is_range looks
for the bounces, and for signs that the trade is neither a pullback one (see
forex.pullback) nor a countertrend one (see forex.countertrend). For a long:

1. **bounces:** at least 'min_bounces' bounces off the level before the
   start, from the trade's side (see forex.bounces);
2. **the rise before it has ended:** the price gave back more than
   'min_retrace' of the trend the trade goes with, down to the level, and
   either closed below its trend line more than 'line_breaks' times since
   its top, or gave back at least 'ended_retrace' of it (see
   forex.pullback). A pullback trade's trend gives back less and holds its
   line. A fast return to the level leaves no time for many closes below
   the line, but giving back nearly the whole rise ends it as well;
3. **a short fall into the level:** the trend that brought the price to it
   is shorter than 'max_trend' candles (see forex.trend). A countertrend
   trade's is longer;
4. **the level is fairly new:** it last broke clearly less than 'max_days'
   days before the start (see forex.breaks). A level that has held for
   longer is more often a countertrend trade's;
5. **no divergence**, if 'no_divergence': no regular RSI divergence at the
   start, on the trade's timeframe or the daily chart (see
   forex.divergence). It's off by default: the other signs already rule out
   most countertrend trades, and a divergence was found at the start of 4
   range trades in 10.

A short is the mirror image: the trend it goes with is a fall, and the one
into its level a rise.

On two journals whose setups were labelled by hand, the defaults find 30 of
the 63 range trades in one, 75% of the trades they flag being range ones,
and 23 of the 55 in the other, 72%. Most of the others are countertrend
trades with a short trend into the level.
"""
from dataclasses import dataclass
from typing import Optional


@dataclass
class RangeParams:
    """Settings for is_range."""
    # at least this many bounces off the level before the start
    min_bounces: int = 3
    # the price gave back more than this share of the trend the trade goes
    # with (a pullback trade gives back 0.35 or less, see PullbackParams)
    min_retrace: float = 0.35
    # ... and closed beyond its trend line more than this many times since
    # its top (a pullback trade's does 5 times or fewer) ...
    line_breaks: int = 10
    # ... or gave back at least this share of it, however fast: a quick
    # return to the level leaves no time to close beyond the line
    ended_retrace: float = 0.95
    # the trend into the level is shorter than this many candles (a
    # countertrend trade's is at least 50, see CountertrendParams)
    max_trend: int = 50
    # the level last broke less than this many days before the start
    max_days: int = 365
    # no divergence on the trade's timeframe or the daily chart is allowed
    no_divergence: bool = False

    def __post_init__(self):
        for name in ("min_bounces", "min_retrace", "line_breaks",
                     "ended_retrace", "max_trend", "max_days"):
            if getattr(self, name) < 0:
                raise ValueError(
                    f"{name} can't be negative, got {getattr(self, name)}")


def is_range(bounces: Optional[int], days_since_break: Optional[int],
             trend_length: Optional[int], retracement: Optional[float],
             line_breaks: Optional[int], divergence: Optional[str] = None,
             divergence_D: Optional[str] = None,
             params: Optional[RangeParams] = None) -> Optional[bool]:
    """Whether a trade shows the signs of a range one.

    Arguments:
        bounces: bounces off the level before the start
        days_since_break: days since the level last broke clearly
        trend_length: candles in the trend that brought the price to the
                      level (see forex.trend)
        retracement: the share of the trend the trade goes with that the
                     price gave back at the level (see forex.pullback); None
                     if there's no such trend
        line_breaks: closes beyond that trend's line since its top; None if
                     it has no line
        divergence, divergence_D: "Y" or "N", whether there was a divergence
                                  at the start on the trade's timeframe and on
                                  the daily chart; None if it can't be told.
                                  Only used with 'no_divergence'
        params: RangeParams; defaults if not given

    Returns:
        True or False; None if a sign it needs can't be told: no bounces,
        days or trend (the trade has no SR, or too few candles), or, when no
        divergence is allowed, neither divergence "Y" and one of them
        unknown. False without a trend the trade goes with, or without a
        line for it unless the price gave back 'ended_retrace' of it.
    """
    p = params or RangeParams()
    if bounces is None or days_since_break is None or trend_length is None:
        return None
    if (bounces < p.min_bounces or days_since_break >= p.max_days
            or trend_length >= p.max_trend):
        return False
    # no trend the trade goes with
    if retracement is None or retracement <= p.min_retrace:
        return False
    # it ended: its line broke many times, or nearly all of it was given back
    broke = line_breaks is not None and line_breaks > p.line_breaks
    if not broke and retracement < p.ended_retrace:
        return False
    if not p.no_divergence:
        return True
    if "Y" in (divergence, divergence_D):
        return False
    if divergence is None or divergence_D is None:
        return None
    return True
