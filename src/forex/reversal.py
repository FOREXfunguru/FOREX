"""Whether a losing trade reversed after its stop-loss and went on to its TP.

For a trade that hit its SL, the question is whether the price then turned
back and reached the TP, the move the trade was after, soon enough to count
as the same move. For a short (a long is the mirror image):

1. **the trade's swing:** the highest high of the 'swing_candles' completed
   candles before the start, the swing the trade was placed against;
2. **the reversal swing:** the highest high from the candle where the SL was
   hit to the candle before the one where the TP was hit;
3. the trade **reversed** if the TP was hit within 'max_candles' candles of
   the SL hit, and the reversal swing is at most 'max_beyond' times the SL
   distance (entry to SL) above the trade's swing. Further than that, the
   price went on to a different move.

How far the price went past the trade's swing before turning, in pips, is
the reversal's size: negative if it turned before getting there. The swings
are wicks, on mid prices.

Example:
    clist = Connect(instrument="EUR_USD", granularity="H8").query(
        "2024-01-15T22:00:00", "2024-03-15T21:00:00")
    r = find_reversal(clist.candles, datetime(2024, 1, 18, 23), "short",
                      1.08746, 1.09118, 1.08188, datetime(2024, 1, 23, 6),
                      "EUR_USD", "H8")
    r.turning_point.time, r.pips
"""
from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional, Union

from forex.candle import Candle
from forex.indecision import completed_candles, swing_index
from forex.trading_journal.trade_utils import price_range
from forex.utils import pip_size


@dataclass
class ReversalParams:
    """Settings for find_reversal. The defaults agree with 113 of 137
    losing trades marked by hand as reversed or not."""
    # completed candles before the start whose highest high (short) or
    # lowest low (long) is the trade's swing
    swing_candles: int = 5
    # the TP must be hit within this many candles of the SL hit
    max_candles: int = 60
    # the reversal swing is at most this many SL distances (entry to SL)
    # past the trade's swing
    max_beyond: float = 2.0

    def __post_init__(self):
        if self.swing_candles < 1:
            raise ValueError(f"swing_candles must be at least 1, got {self.swing_candles}")
        if self.max_candles < 1:
            raise ValueError(f"max_candles must be at least 1, got {self.max_candles}")
        if self.max_beyond <= 0:
            raise ValueError(f"max_beyond must be positive, got {self.max_beyond}")


@dataclass
class Reversal:
    """A losing trade that reversed and hit its TP."""
    # the trade's swing: the candle before the start it was placed against
    swing: Candle
    # the reversal swing: the candle where the price turned after the SL
    turning_point: Candle
    # the candle where the TP was hit
    tp_hit: Candle
    # how far the turning point went past the trade's swing, in pips;
    # negative if it didn't get there
    pips: float


def find_reversal(candles: List[Candle], start: datetime, type: str,
                  entry: float, SL: float, TP: float, sl_hit: datetime,
                  pair: str, timeframe: str,
                  params: Optional[ReversalParams] = None,
                  side: str = "mid") -> Union[Reversal, bool, None]:
    """Whether a trade that hit its SL then reversed and hit its TP.

    Arguments:
        candles: candles in time order, all of 'timeframe', from at least
                 'swing_candles' candles before the start to 'max_candles'
                 candles after the SL hit (or the TP hit, if sooner)
        start: when the trade started; the candles that closed by then give
               the trade's swing
        type: "short" or "long"
        entry, SL, TP: the trade's prices
        sl_hit: when the SL was hit, any time inside that candle
        pair: the instrument, for the pip size
        timeframe: the candles' timeframe, e.g. "H8"
        params: ReversalParams; defaults if not given
        side: the prices the TP is checked on, "mid", "bid" or "ask" (see
              trade_utils.price_range). The swings use mid prices.

    Returns:
        A Reversal if the trade reversed; False if it didn't: the TP wasn't
        hit within 'max_candles' candles of the SL hit, or the price went
        too far past the trade's swing first; None if it can't be told:
        fewer than 'swing_candles' candles before the start, no candle at
        the SL hit, or the candles end before the TP or 'max_candles'.
    """
    p = params or ReversalParams()
    if type not in ("short", "long"):
        raise ValueError(f"type must be 'short' or 'long', got {type!r}")
    short = type == "short"
    before = completed_candles(candles, start, timeframe)[-p.swing_candles:]
    if len(before) < p.swing_candles:
        return None
    swing = before[swing_index(before, "high" if short else "low")]
    hit = next((i for i in range(len(candles) - 1, -1, -1)
                if candles[i].time <= sl_hit), None)
    if hit is None:
        return None

    def further(a: Candle, b: Candle) -> bool:
        """a goes further against the trade than b"""
        return a.h > b.h if short else a.l < b.l

    turning = candles[hit]
    for i in range(hit + 1, min(len(candles), hit + p.max_candles + 1)):
        c = candles[i]
        low, high = price_range(c, side)
        if (low <= TP) if short else (high >= TP):
            pip = pip_size(pair)
            pips = round(((turning.h - swing.h) if short
                          else (swing.l - turning.l)) / pip, 1)
            if pips > p.max_beyond * abs(entry - SL) / pip:
                return False
            return Reversal(swing, turning, c, pips)
        if further(c, turning):
            turning = c
    return None if len(candles) <= hit + p.max_candles else False
