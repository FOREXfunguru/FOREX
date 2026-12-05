import datetime as dt

import pytest

from forex.candle import Candle
from forex.indecision import completed_candles, find_ic, swing_index

T0 = dt.datetime(2026, 3, 2, 5)     # H8 candles from here
H8 = dt.timedelta(hours=8)


def candles(rows):
    """H8 candles from (high, low) rows, with small bodies"""
    return [Candle(time=(T0 + H8 * i).isoformat(), o=(h + l) / 2,
                   c=(h + l) / 2 + 0.0001, h=h, l=l)
            for i, (h, l) in enumerate(rows)]


ROWS = [(0.7300, 0.7100),                        # 0: highest of all, but old
        (0.7050, 0.7000), (0.7060, 0.7010),
        (0.7090, 0.7040), (0.7120, 0.7070),      # 4: the swing high
        (0.7100, 0.7060), (0.7080, 0.7020),
        (0.7070, 0.6990), (0.7060, 0.6995),      # 7: the lowest low
        (0.7065, 0.7005),
        (0.7200, 0.6900)]                        # 10: the candle being formed


def start_in_last():
    """A start inside the last candle, which hasn't closed"""
    return T0 + H8 * (len(ROWS) - 1) + dt.timedelta(hours=2)


def test_short_ic_is_the_highest_high_of_the_last_candles():
    ic = find_ic(candles(ROWS), start_in_last(), "short", "H8")
    # candle 0 is more than 8 completed candles back; candle 10 hasn't closed
    assert ic.time == T0 + H8 * 4 and ic.h == 0.7120


def test_long_ic_is_the_lowest_low():
    ic = find_ic(candles(ROWS), start_in_last(), "long", "H8")
    assert ic.time == T0 + H8 * 7 and ic.l == 0.6990


def test_number_of_candles_looked_at():
    # the last 3 completed candles are 7, 8 and 9
    ic = find_ic(candles(ROWS), start_in_last(), "short", "H8", bars=3)
    assert ic.time == T0 + H8 * 7
    # all 10 completed candles: the old high wins
    ic = find_ic(candles(ROWS), start_in_last(), "short", "H8", bars=10)
    assert ic.time == T0


def test_start_on_a_candle_open():
    # when candle 5 opens, candle 4 has just closed and can be the IC
    start = T0 + H8 * 5
    assert find_ic(candles(ROWS), start, "short", "H8", bars=4).time == T0 + H8 * 4
    assert len(completed_candles(candles(ROWS), start, "H8")) == 5
    assert len(completed_candles(candles(ROWS), start, "H8",
                                 include_start_candle=True)) == 6


def test_equal_extremes_give_the_earliest():
    cs = candles([(0.7100, 0.7000), (0.7100, 0.7050), (0.7080, 0.7000)])
    assert swing_index(cs, "high") == 0
    assert swing_index(cs, "low") == 0


def test_no_completed_candle():
    assert find_ic(candles(ROWS), T0 + dt.timedelta(hours=1), "short", "H8") is None


def test_invalid_arguments():
    with pytest.raises(ValueError, match="type"):
        find_ic(candles(ROWS), start_in_last(), "sideways", "H8")
    with pytest.raises(ValueError, match="side"):
        swing_index(candles(ROWS), "middle")
    with pytest.raises(ValueError, match="no candles"):
        swing_index([], "high")
