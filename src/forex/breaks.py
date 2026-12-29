"""The last clear break of a trade's support/resistance level before the
trade.

A short sells at resistance, so the level breaks when the price closes
clearly above it; a long buys at support, which breaks when the price closes
clearly below it. The level's area is the S/R price +- 'sr_pips' pips, and
a break is clear when at least 'min_candles' closes out of 'min_candles' +
'max_back' in a row are beyond the far side of the area (above it, for a
short): one close back doesn't end it. A shorter poke through the level, or
wicks through it, don't count.

The last clear break is the most recent such run of closes; the price came
back to the trade's side of the level after its last candle. How long ago
that was tells how long the level has held.

Example:
    clist = Connect(instrument="GBP_AUD", granularity="D").query(
        "2010-01-01T22:00:00", "2018-10-10T21:00:00")
    b = find_last_break(clist.candles, 1.87074, "short", "GBP_AUD")
    b.first.time, b.last.time
"""
from dataclasses import dataclass
from typing import List, Optional

from forex.candle import Candle
from forex.utils import pip_size


@dataclass
class BreakParams:
    """Settings for find_last_break."""
    # half-width of the level's area, in pips
    sr_pips: float = 10.0
    # a clear break is at least this many closes beyond the area ...
    # (with fewer, 4 daily closes say, the price often comes back to test
    # the level again, a false break)
    min_candles: int = 5
    # ... of any 'min_candles' + 'max_back' closes in a row, so this many
    # closes back on the trade's side don't end the break: 1 makes it 5 of
    # 6 closes; 0 needs them all in a row
    max_back: int = 1
    # days before a trade's start that forex-journal looks for a break in:
    # more than OANDA's history, which starts in 2002 to 2004 for most pairs
    lookback_days: int = 10000
    # the days forex-journal gives when there's no break in that time
    never: int = 10000

    def __post_init__(self):
        if self.sr_pips < 0:
            raise ValueError(f"sr_pips can't be negative, got {self.sr_pips}")
        if self.min_candles < 1:
            raise ValueError(f"min_candles must be at least 1, got {self.min_candles}")
        if self.max_back < 0:
            raise ValueError(f"max_back can't be negative, got {self.max_back}")
        if self.lookback_days < 1:
            raise ValueError(f"lookback_days must be at least 1, got {self.lookback_days}")


@dataclass
class Break:
    """A clear break of the level: a run of closes beyond its area."""
    # the run's first candle: its first close beyond the area
    first: Candle
    # its last candle: the last close beyond the area
    last: Candle


def find_last_break(candles: List[Candle], sr: float, type: str, pair: str,
                    params: Optional[BreakParams] = None) -> Optional[Break]:
    """The last clear break of the level 'sr' in 'candles', against a trade
    of 'type': closes above the level for a "short", below it for a "long".

    Arguments:
        candles: candles in time order, all of one timeframe, ending before
                 the trade. Every one of them is looked at
        sr: the support/resistance price
        type: "short" or "long"
        pair: the instrument, for the pip size
        params: BreakParams; defaults if not given

    Returns:
        The most recent run of closes beyond the far side of the area, or
        None if there isn't one. A run has at least 'min_candles' closes
        beyond the area out of 'min_candles' + 'max_back' in a row, and goes
        on while no more than 'max_back' closes in a row are back on the
        trade's side. A run still going at the last candle counts, and so
        does one at the first candle, though it may have started earlier.
    """
    p = params or BreakParams()
    if type not in ("short", "long"):
        raise ValueError(f"type must be 'short' or 'long', got {type!r}")
    width = p.sr_pips * pip_size(pair)

    def beyond(c: Candle) -> bool:
        """closes beyond the far side of the area"""
        return c.c > sr + width if type == "short" else c.c < sr - width

    out = [i for i, c in enumerate(candles) if beyond(c)]
    span = p.min_candles + p.max_back
    # walk back through the runs: closes beyond the area with no more than
    # 'max_back' closes in a row between them on the trade's side
    end = len(out)
    while end > 0:
        start = end - 1
        while start > 0 and out[start] - out[start - 1] - 1 <= p.max_back:
            start -= 1
        run = out[start:end]
        # a clear break: 'min_candles' of them within 'span' candles
        if any(run[k + p.min_candles - 1] - run[k] < span
               for k in range(len(run) - p.min_candles + 1)):
            return Break(candles[run[0]], candles[run[-1]])
        end = start
    return None
