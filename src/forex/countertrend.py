"""Whether a trade is a countertrend one: placed against a trend that is
ending.

A countertrend trade sells at resistance after a long rise, or buys at
support after a long fall. is_countertrend looks for three signs that the
trend is ending:

1. **the level has held a long time:** the price last broke it clearly at
   least 'min_days' days before the start (see forex.breaks);
2. **the trend into it is long:** at least 'min_trend' candles from where it
   started (see forex.trend);
3. **a divergence:** a regular RSI divergence at the start, on the trade's
   timeframe or the daily chart (see forex.divergence), if 'divergence'.

The defaults favour being right over finding every countertrend trade. On
two journals whose setups were labelled by hand, they were chosen on one,
where 90% of the trades they flag are countertrend ones, and they find 52
of its 82; on the other, 90%, finding 36 of 68.
"""
from dataclasses import dataclass
from typing import Optional


@dataclass
class CountertrendParams:
    """Settings for is_countertrend."""
    # the level last broke at least this many days before the start
    min_days: int = 150
    # the trend into the level is at least this many candles long
    min_trend: int = 50
    # a divergence on the trade's timeframe or the daily chart is needed
    divergence: bool = True

    def __post_init__(self):
        if self.min_days < 0:
            raise ValueError(f"min_days can't be negative, got {self.min_days}")
        if self.min_trend < 0:
            raise ValueError(f"min_trend can't be negative, got {self.min_trend}")


def is_countertrend(days_since_break: Optional[int], trend_length: Optional[int],
                    divergence: Optional[str], divergence_D: Optional[str],
                    params: Optional[CountertrendParams] = None) -> Optional[bool]:
    """Whether a trade shows the signs of a countertrend one.

    Arguments:
        days_since_break: days since the level last broke clearly
        trend_length: candles in the trend into the level
        divergence, divergence_D: "Y" or "N", whether there was a divergence
                                  at the start on the trade's timeframe and on
                                  the daily chart; None if it can't be told
        params: CountertrendParams; defaults if not given

    Returns:
        True or False; None if a sign it needs can't be told: no days or
        trend length (the trade has no SR), or, when a divergence is needed,
        neither divergence and one of them unknown.
    """
    p = params or CountertrendParams()
    if days_since_break is None or trend_length is None:
        return None
    if days_since_break < p.min_days or trend_length < p.min_trend:
        return False
    if not p.divergence:
        return True
    if "Y" in (divergence, divergence_D):
        return True
    if divergence is None or divergence_D is None:
        return None
    return False
