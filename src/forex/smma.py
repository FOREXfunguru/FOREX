"""The smoothed moving average (SMMA) of the closes, and how far it is from
the price when a trade starts.

The SMMA is TradingView's Smoothed Moving Average (ta.rma): the plain average
of the first 'length' closes, then for each candle after them

    SMMA = (previous SMMA * (length - 1) + close) / length

Each value still depends a little on where the candles start, but less and
less: after 2000 candles, a 200-candle SMMA has forgotten more than 99.98%
of its starting point, so it matches the one on a chart with more history.

How far the SMMA is from a trade is measured from the close of the last
candle completed before the trade's start, in pips: positive when the SMMA
is on the TP side (above the price for a long, below it for a short),
negative when it's on the SL side.

Example:
    clist = Connect(instrument="GBP_AUD", granularity="H12").query(
        "2015-06-01T21:00:00", "2018-10-11T09:00:00")
    d = smma_distance(clist.candles, "short", "GBP_AUD")
    d.smma, d.price, d.pips
"""
from dataclasses import dataclass
from typing import List, Optional, Sequence

from forex.candle import Candle
from forex.utils import pip_size


@dataclass
class SMMAParams:
    """Settings for smma_distance."""
    # closes the SMMA is averaged over
    length: int = 200
    # completed candles before a trade's start that forex-journal calculates
    # the SMMA from: enough for its starting point not to matter
    candles: int = 2000

    def __post_init__(self):
        if self.length < 1:
            raise ValueError(f"length must be at least 1, got {self.length}")
        if self.candles < self.length:
            raise ValueError(f"candles must be at least length ({self.length}), "
                             f"got {self.candles}")


@dataclass
class SMMADistance:
    """The SMMA at a trade's start, and how far it is from the price."""
    # the SMMA of the last candle completed before the start
    smma: float
    # that candle's close
    price: float
    # the SMMA's distance from the price, in pips: positive on the TP side,
    # negative on the SL side
    pips: float


def smma(values: Sequence[float], length: int) -> List[Optional[float]]:
    """The SMMA of 'values' over 'length' values: None for the first
    length - 1, their plain average at the length-th, then
    (previous * (length - 1) + value) / length."""
    if length < 1:
        raise ValueError(f"length must be at least 1, got {length}")
    out: List[Optional[float]] = [None] * min(length - 1, len(values))
    if len(values) < length:
        return out
    current = sum(values[:length]) / length
    out.append(current)
    for v in values[length:]:
        current = (current * (length - 1) + v) / length
        out.append(current)
    return out


def smma_distance(candles: List[Candle], type: str, pair: str,
                  params: Optional[SMMAParams] = None) -> Optional[SMMADistance]:
    """The SMMA of the closes of 'candles' at the last one, and how far it is
    from that candle's close, for a trade of 'type'.

    Arguments:
        candles: candles in time order, all of one timeframe, ending with the
                 last one completed before the trade's start. Every one of
                 them is used
        type: "short" or "long": the TP side is below the price for a
              short, above it for a long
        pair: the instrument, for the pip size
        params: SMMAParams; defaults if not given

    Returns:
        The SMMADistance, or None if there are fewer than 'length' candles
    """
    p = params or SMMAParams()
    if type not in ("short", "long"):
        raise ValueError(f"type must be 'short' or 'long', got {type!r}")
    if len(candles) < p.length:
        return None
    value = smma([c.c for c in candles], p.length)[-1]
    price = candles[-1].c
    towards_tp = value - price if type == "long" else price - value
    return SMMADistance(value, price, round(towards_tp / pip_size(pair), 1))
