"""Regular RSI divergence at a trade's entry.

A short has (bearish) divergence when price makes a higher high while the
RSI makes a lower high: momentum fading into resistance. A long has
(bullish) divergence when price makes a lower low while the RSI makes a
higher low. Both comparisons are strict. A price tolerance, 20 pips on H8
and 40 on D by default, also admits near double tops and bottoms: a current
swing that falls short of the previous one by less than that. With a
tolerance of 0 only canonical divergences count.

The two swings compared are:

- the current swing: the highest high (short) or lowest low (long) of the
  last few completed bars before the trade starts. At entry the latest swing
  isn't confirmed yet, so no bar after the start is used.
- the previous swing: a confirmed pivot, a bar whose high (low) is the
  extreme of the 'pivot_width' bars on each side, within the 'lookback' bars
  before the start and at least 'min_gap' bars before the current swing.
  Its RSI must be overbought (short: at least OVERBOUGHT, 70) or oversold
  (long: at most OVERSOLD, 30). Among the pivots that are: the most recent
  one, the most prominent one (the highest high or lowest low), or the
  strongest one (the highest or lowest RSI).
  The current swing's RSI isn't restricted: its drop out of the zone is
  usually the divergence.

Example, with candles from at least 'lookback' + RSI_WARMUP (400) candles
before the start:
    clist = Connect(instrument="GBP_AUD", granularity="H12").query(
        "2017-11-01T00:00:00", "2018-10-11T21:00:00")
    clist.calc_rsi()
    result = detect_divergence(clist.candles, datetime(2018, 10, 11, 21),
                               "short", "GBP_AUD", "H12")
    result.divergence, result.previous, result.current
"""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional

from forex.candle import Candle
from forex.utils import periodToDelta, pip_size

# The previous swing's RSI must be at least OVERBOUGHT for a short, or at most
# OVERSOLD for a long
OVERBOUGHT = 70
OVERSOLD = 30

# how detect_divergence picks the previous swing among the candidates
PREVIOUS_CHOICES = ("recent", "prominent", "strongest")

# price tolerance for timeframes not in DivergenceParams.tolerance_by_timeframe
DEFAULT_PRICE_TOLERANCE_PIPS = 20.0

# Bars before the lookback for the RSI to settle: the RSI is an exponential
# average, so its value at a bar depends on where the candles start. With 250
# bars more the difference is far below the RSI's 2 decimals.
RSI_WARMUP = 250


@dataclass
class DivergenceParams:
    """Settings for detect_divergence.

    The defaults come from comparing with hand-made divergence labels on 88
    trades. With them, 77 of 88 H8 labels and 78 of 87 daily labels agree.
    Without a price tolerance (canonical divergences only), 67 and 74 agree.
    """
    # bars before the start in which the previous swing is looked for
    # (150 bars is about 10 weeks of H8 or 7 months of D)
    lookback: int = 150
    # bars on each side a pivot must be the extreme of
    pivot_width: int = 2
    # completed bars before the start the current swing is taken from
    current_bars: int = 8
    # minimum bars between the previous and the current swing
    min_gap: int = 5
    # the RSI must be lower (short) or higher (long) by more than this much
    rsi_margin: float = 0.0
    # the current swing may fall short of the previous one by up to this many
    # pips and still count as a higher high (lower low): a near double top or
    # bottom. 0 requires a strictly higher high / lower low (canonical
    # divergence). None takes it from 'tolerance_by_timeframe'.
    price_tolerance_pips: Optional[float] = None
    # the tolerance per timeframe when 'price_tolerance_pips' is None: wider
    # for longer timeframes, whose swings are bigger. Timeframes not listed
    # use DEFAULT_PRICE_TOLERANCE_PIPS (20).
    tolerance_by_timeframe: Dict[str, float] = field(
        default_factory=lambda: {"H8": 20.0, "D": 40.0})
    # read the RSI as its extreme within this many bars of each swing bar
    # (RSI peaks can come a bar before or after the price's)
    rsi_window: int = 1
    # "recent": the most recent pivot; "prominent": the highest high (lowest
    # low) among the pivots; "strongest": the highest (lowest) RSI
    previous: str = "strongest"
    # also use the bar containing the start, which hasn't closed at entry
    include_start_bar: bool = False

    def __post_init__(self):
        if self.previous not in PREVIOUS_CHOICES:
            raise ValueError(f"previous must be one of {PREVIOUS_CHOICES}, "
                             f"got {self.previous!r}")

    def tolerance_pips(self, timeframe: str) -> float:
        """The price tolerance in pips for 'timeframe'."""
        if self.price_tolerance_pips is not None:
            return self.price_tolerance_pips
        return self.tolerance_by_timeframe.get(timeframe, DEFAULT_PRICE_TOLERANCE_PIPS)


@dataclass
class Swing:
    """A swing used in the comparison."""
    time: datetime
    price: float
    rsi: float


@dataclass
class DivergenceResult:
    divergence: bool
    previous: Optional[Swing]
    current: Optional[Swing]
    # why: "divergence", or what was missing
    reason: str


def _bars_before(candles: List[Candle], start: datetime, timeframe: str,
                 include_start_bar: bool) -> List[Candle]:
    """The bars available at 'start': completed ones, plus optionally the one
    containing 'start'."""
    period = periodToDelta(1, timeframe)
    if include_start_bar:
        return [c for c in candles if c.time <= start]
    return [c for c in candles if c.time + period <= start]


def _rsi_at(bars: List[Candle], i: int, window: int, side: str) -> Optional[float]:
    """The RSI at bar i, or its extreme within 'window' bars (only bars
    available, i.e. in 'bars')."""
    values = [getattr(b, "rsi", None) for b in bars[max(0, i - window):i + window + 1]]
    values = [v for v in values if v is not None and v == v]   # skip None/NaN
    if not values:
        return None
    return max(values) if side == "high" else min(values)


def detect_divergence(candles: List[Candle], start: datetime, type: str,
                      pair: str, timeframe: str,
                      params: Optional[DivergenceParams] = None) -> DivergenceResult:
    """Regular RSI divergence at 'start' for a 'short' or 'long' trade.

    Arguments:
        candles: candles of 'timeframe', in time order, with their 'rsi' set
                 (CandleList.calc_rsi), covering at least 'lookback' bars
                 before 'start' plus the RSI's warm-up (~200 more bars)
        start: when the trade starts, in UTC like the candles
        type: "short" (bearish divergence) or "long" (bullish)
        pair: the instrument, for the pip size of the price tolerance
        timeframe: the candles' timeframe, e.g. "H8" or "D"
        params: DivergenceParams; defaults if not given

    Returns:
        DivergenceResult with the two swings compared, so the answer can be
        checked on a chart
    """
    p = params or DivergenceParams()
    if type not in ("short", "long"):
        raise ValueError(f"type must be 'short' or 'long', got {type!r}")
    side = "high" if type == "short" else "low"
    bars = _bars_before(candles, start, timeframe, p.include_start_bar)
    bars = bars[-p.lookback:]
    if len(bars) < max(p.current_bars, 2 * p.pivot_width + 1):
        return DivergenceResult(False, None, None, "not enough bars")

    def price(b: Candle) -> float:
        return b.h if side == "high" else b.l

    def beyond(a: float, b: float) -> bool:
        """a strictly beyond b in the direction of the swing"""
        return a > b if side == "high" else a < b

    # current swing: the extreme of the last 'current_bars' bars
    first_current = len(bars) - p.current_bars
    cur_i = first_current
    for i in range(first_current, len(bars)):
        if beyond(price(bars[i]), price(bars[cur_i])):
            cur_i = i
    cur_rsi = _rsi_at(bars, cur_i, p.rsi_window, side)
    if cur_rsi is None:
        return DivergenceResult(False, None, None, "no RSI at the current swing")
    current = Swing(bars[cur_i].time, price(bars[cur_i]), cur_rsi)

    # previous swing: confirmed pivots, min_gap bars before the current swing
    L = p.pivot_width
    pivots = []
    for i in range(L, min(len(bars) - L, cur_i - p.min_gap + 1)):
        here = price(bars[i])
        left = [price(b) for b in bars[i - L:i]]
        right = [price(b) for b in bars[i + 1:i + L + 1]]
        # the extreme of its neighbourhood; strictly beyond the left side so a
        # flat top counts once
        if all(beyond(here, x) for x in left) and \
                all(not beyond(x, here) for x in right):
            pivots.append(i)
    if not pivots:
        return DivergenceResult(False, None, current, "no previous swing")

    # only a previous swing with the RSI overbought (short) or oversold (long)
    def in_zone(i):
        rsi = _rsi_at(bars, i, p.rsi_window, side)
        if rsi is None:
            return False
        return rsi >= OVERBOUGHT if side == "high" else rsi <= OVERSOLD
    pivots = [i for i in pivots if in_zone(i)]
    if not pivots:
        zone = (f"overbought (RSI >= {OVERBOUGHT})" if side == "high"
                else f"oversold (RSI <= {OVERSOLD})")
        return DivergenceResult(False, None, current, f"no {zone} previous swing")
    if p.previous == "recent":
        prev_i = pivots[-1]
    elif p.previous == "strongest":
        # the most overbought (oversold) RSI; the latest among ties
        rsis = {i: _rsi_at(bars, i, p.rsi_window, side) for i in pivots}
        prev_i = pivots[0]
        for i in pivots[1:]:
            if (rsis[i] >= rsis[prev_i]) if side == "high" else (rsis[i] <= rsis[prev_i]):
                prev_i = i
    else:
        prev_i = pivots[0]
        for i in pivots[1:]:
            if not beyond(price(bars[prev_i]), price(bars[i])):
                prev_i = i      # as extreme or more: the latest such one
    prev_rsi = _rsi_at(bars, prev_i, p.rsi_window, side)
    if prev_rsi is None:
        return DivergenceResult(False, None, current, "no RSI at the previous swing")
    previous = Swing(bars[prev_i].time, price(bars[prev_i]), prev_rsi)

    tolerance = p.tolerance_pips(timeframe) * pip_size(pair)
    if side == "high":
        price_ok = current.price > previous.price - tolerance
        rsi_ok = current.rsi < previous.rsi - p.rsi_margin
        what = ("price didn't make a higher high", "RSI didn't make a lower high")
    else:
        price_ok = current.price < previous.price + tolerance
        rsi_ok = current.rsi > previous.rsi + p.rsi_margin
        what = ("price didn't make a lower low", "RSI didn't make a higher low")
    if not price_ok:
        return DivergenceResult(False, previous, current, what[0])
    if not rsi_ok:
        return DivergenceResult(False, previous, current, what[1])
    return DivergenceResult(True, previous, current, "divergence")
