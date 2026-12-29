import datetime as dt

import pytest

from forex.breaks import BreakParams, find_last_break
from forex.candle import Candle

T0 = dt.datetime(2026, 1, 5, 22)
DAY = dt.timedelta(days=1)
# EUR_USD resistance at 1.0000: the area is 0.9990-1.0010, so the level
# breaks with closes above 1.0010
SR = 1.0000
BELOW = 0.9950
INSIDE = 1.0005         # above the level, but inside the area
ABOVE = 1.0050


def candles(closes, wick=0.0005):
    """Daily candles from their closes"""
    return [Candle(time=(T0 + DAY * i).isoformat(), o=c, h=round(c + wick, 5),
                   l=round(c - wick, 5), c=c) for i, c in enumerate(closes)]


def short(closes, **kwargs):
    return find_last_break(candles(closes), SR, "short", "EUR_USD",
                           BreakParams(**kwargs) if kwargs else None)


def test_a_break_above_resistance():
    b = short([BELOW] * 5 + [ABOVE] * 6 + [BELOW] * 6)
    assert (b.first.time, b.last.time) == (T0 + DAY * 5, T0 + DAY * 10)


def test_the_most_recent_break():
    b = short([ABOVE] * 5 + [BELOW] * 5 + [ABOVE] * 5 + [BELOW] * 2)
    assert (b.first.time, b.last.time) == (T0 + DAY * 10, T0 + DAY * 14)


def test_a_short_poke_is_no_break():
    # 4 closes above the area, after a clear break: a false break
    b = short([ABOVE] * 5 + [BELOW] * 5 + [ABOVE] * 4 + [BELOW] * 2)
    assert b.last.time == T0 + DAY * 4
    assert short([BELOW] * 5 + [ABOVE] * 4 + [BELOW] * 2) is None


def test_one_close_back_is_still_the_break():
    # 5 closes above the area out of 6, one of them back below
    b = short([BELOW] * 3 + [ABOVE] * 3 + [BELOW] + [ABOVE] * 2 + [BELOW] * 3)
    assert (b.first.time, b.last.time) == (T0 + DAY * 3, T0 + DAY * 8)
    # with no closes back allowed, they must all be in a row
    assert short([BELOW] * 3 + [ABOVE] * 3 + [BELOW] + [ABOVE] * 2 + [BELOW] * 3,
                 max_back=0) is None


def test_the_closes_must_be_close_together():
    # two closes back in a row end it: 3 and 3 are two short pokes
    assert short([ABOVE] * 3 + [BELOW] * 2 + [ABOVE] * 3 + [BELOW]) is None
    # every other close above: 6 of 12, never 5 of 6
    assert short([ABOVE, BELOW] * 6) is None


def test_closes_inside_the_area_or_wicks_are_no_break():
    assert short([BELOW] * 3 + [INSIDE] * 10 + [BELOW] * 3) is None
    # wicks 100 pips above the area
    wicks = candles([BELOW] * 10, wick=0.0150)
    assert find_last_break(wicks, SR, "short", "EUR_USD") is None


def test_a_long_looks_below_support():
    closes = [ABOVE] * 3 + [BELOW] * 5 + [ABOVE] * 4
    b = find_last_break(candles(closes), SR, "long", "EUR_USD")
    assert (b.first.time, b.last.time) == (T0 + DAY * 3, T0 + DAY * 7)
    assert find_last_break(candles([ABOVE] * 10), SR, "long", "EUR_USD") is None


def test_runs_at_the_ends_count():
    # still beyond the level at the last candle
    b = short([BELOW] * 5 + [ABOVE] * 5)
    assert (b.first.time, b.last.time) == (T0 + DAY * 5, T0 + DAY * 9)
    # beyond it from the first candle
    b = short([ABOVE] * 5 + [BELOW] * 5)
    assert (b.first.time, b.last.time) == (T0, T0 + DAY * 4)


def test_the_pip_size_follows_the_pair():
    # USD_JPY resistance at 150.00: the area is 149.90-150.10
    closes = [149.50] * 3 + [150.08] * 5 + [149.50] * 3
    assert find_last_break(candles(closes), 150.0, "short", "USD_JPY") is None
    b = find_last_break(candles(closes), 150.0, "short", "USD_JPY",
                        BreakParams(sr_pips=5))
    assert b.first.time == T0 + DAY * 3


def test_settings():
    closes = [BELOW] * 5 + [ABOVE] * 2 + [BELOW] * 2
    assert short(closes, min_candles=2).first.time == T0 + DAY * 5
    assert short([BELOW] * 5 + [INSIDE] * 5, sr_pips=0).first.time == T0 + DAY * 5


def test_no_candles():
    assert short([]) is None


def test_invalid_type():
    with pytest.raises(ValueError, match="type must be"):
        find_last_break(candles([BELOW]), SR, "sideways", "EUR_USD")


@pytest.mark.parametrize("kwargs", [{"sr_pips": -1}, {"min_candles": 0},
                                    {"max_back": -1}, {"lookback_days": 0}])
def test_bad_settings(kwargs):
    with pytest.raises(ValueError):
        BreakParams(**kwargs)
