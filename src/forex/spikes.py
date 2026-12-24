"""Sudden price moves while a trade is open, such as those after news.

The moves are looked for on short candles, 5 minutes by default, from the
one in which the trade's entry is reached to the one in which it ends:

1. **a sudden candle:** its true range, from its high to its low stretched
   to the previous candle's close so that a jump between them counts, is at
   least 'min_ratio' times the typical one: the median true range of the
   'normal_candles' candles before it, a day of 5-minute candles;
2. **one move:** it starts at a sudden candle and goes on through the
   candles of at least 'continue_ratio' times the typical one that follow,
   less than 'window' candles apart, for at most 'max_length' candles. It
   runs from the close before its first candle to the end of its last, and
   may end after the trade did;
3. **big for the trade:** the move covers at least 'min_atr' ATRs of the
   trade's own timeframe. A move that's sudden on 5-minute candles but
   small next to the trade's candles doesn't count.

Each move has a start, the open time of its first sudden candle; a size in
pips, from its lowest price to its highest, the close before it included;
the way it went furthest from that close; and whether it came after a gap
of more than 'gap_minutes' without candles, such as a weekend.

find_spikes doesn't tell what caused a move. A news release at the time it
started is the likely cause of many.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import List, Optional, Tuple

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from forex.candle import Candle
from forex.utils import calculate_pips


@dataclass
class SpikeParams:
    """Settings for find_spikes."""
    # the short candles the moves are looked for on
    timeframe: str = "M5"
    # a candle is sudden when its true range is at least this many times
    # the typical one ...
    min_ratio: float = 6.0
    # ... the median true range of this many candles before it (a day of
    # 5-minute candles). With fewer than half of them, it isn't judged
    normal_candles: int = 288
    # once a move has started, it goes on through the candles of at least
    # this many times the typical one that follow ...
    continue_ratio: float = 4.0
    # ... less than this many candles apart ...
    window: int = 3
    # ... for at most this many candles (an hour of 5-minute candles)
    max_length: int = 12
    # a move counts when it covers at least this many ATRs of the trade's
    # timeframe ...
    min_atr: float = 0.75
    # ... the average range (high - low) of this many of its candles before
    # the start
    atr_candles: int = 14
    # a candle that opens more than this many minutes after the previous one
    # comes after a gap, such as a weekend
    gap_minutes: int = 60

    def __post_init__(self):
        if self.min_ratio <= 0:
            raise ValueError(f"min_ratio must be positive, got {self.min_ratio}")
        if self.normal_candles < 2:
            raise ValueError(
                f"normal_candles must be at least 2, got {self.normal_candles}")
        if not 0 < self.continue_ratio <= self.min_ratio:
            raise ValueError(
                f"continue_ratio must be positive and at most min_ratio "
                f"({self.min_ratio}), got {self.continue_ratio}")
        if self.window < 1:
            raise ValueError(f"window must be at least 1, got {self.window}")
        if self.max_length < 1:
            raise ValueError(
                f"max_length must be at least 1, got {self.max_length}")
        if self.min_atr < 0:
            raise ValueError(f"min_atr can't be negative, got {self.min_atr}")
        if self.atr_candles < 1:
            raise ValueError(
                f"atr_candles must be at least 1, got {self.atr_candles}")
        if self.gap_minutes < 0:
            raise ValueError(
                f"gap_minutes can't be negative, got {self.gap_minutes}")


@dataclass
class Spike:
    """A sudden move."""
    start: Candle   # its first sudden candle
    end: Candle     # its last candle
    pips: float     # from its lowest price to its highest, the close before
                    # it included
    up: bool        # whether it went further up than down from that close
    gap: bool       # whether its first candle opened after a gap


def find_spikes(candles: List[Candle], start: datetime, atr: float, pair: str,
                params: Optional[SpikeParams] = None,
                end: Optional[datetime] = None) -> List[Spike]:
    """The sudden moves among 'candles' that start from 'start' to 'end'.

    Arguments:
        candles: short candles, on the timeframe of 'params', in time order:
                 a day or so before 'start', which set the typical range,
                 and those the moves are looked for in
        start: open time of the first candle a move can start at, the one in
               which the trade's entry is reached
        atr: the ATR of the trade's own timeframe, in price units
        pair: the instrument, for the pips
        params: SpikeParams; defaults if not given
        end: open time of the last candle a move can start at, the one in
             which the trade ended. The candles after it only finish a move.
             None: any candle.

    Returns:
        The moves, in time order.
    """
    p = params or SpikeParams()
    n = len(candles)
    if n == 0:
        return []
    opens = np.array([c.o for c in candles], dtype=float)
    highs = np.array([c.h for c in candles], dtype=float)
    lows = np.array([c.l for c in candles], dtype=float)
    closes = np.array([c.c for c in candles], dtype=float)
    # the close before each candle; the first one's own open
    before = np.concatenate([opens[:1], closes[:-1]])
    true_range = np.maximum(highs, before) - np.minimum(lows, before)

    # typical[i]: the median true range of the normal_candles before i
    big_n = p.normal_candles
    typical = np.full(n, np.nan)
    if n > big_n:
        typical[big_n:] = np.median(sliding_window_view(true_range, big_n)[:n - big_n],
                                    axis=1)
    for i in range(min(n, big_n)):
        if i >= big_n / 2:
            typical[i] = np.median(true_range[:i])

    def at_least(i: int, ratio: float) -> bool:
        return bool(not np.isnan(typical[i]) and true_range[i] > 0
                    and true_range[i] >= ratio * typical[i])

    first = next((i for i, c in enumerate(candles) if c.time >= start), n)
    last = n - 1 if end is None else next(
        (i for i in range(n - 1, -1, -1) if candles[i].time <= end), -1)
    groups: List[Tuple[int, int]] = []
    i = first
    while i <= last:
        if not at_least(i, p.min_ratio):
            i += 1
            continue
        a = b = i
        j = i + 1
        while j < n and j - b < p.window and j - a < p.max_length:
            if at_least(j, p.continue_ratio):
                b = j
            j += 1
        groups.append((a, b))
        i = b + 1

    gap = timedelta(minutes=p.gap_minutes)
    spikes = []
    for a, b in groups:
        ref = before[a]
        high = max(highs[a:b + 1].max(), ref)
        low = min(lows[a:b + 1].min(), ref)
        if high - low < p.min_atr * atr:
            continue
        spikes.append(Spike(
            start=candles[a], end=candles[b],
            # calculate_pips gives a string with one decimal
            pips=float(calculate_pips(pair, high - low)),
            up=bool(high - ref >= ref - low),
            gap=a > 0 and candles[a].time - candles[a - 1].time > gap))
    return spikes
