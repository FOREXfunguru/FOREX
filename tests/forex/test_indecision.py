import datetime as dt

import pytest

from forex.candle import Candle
from forex.indecision import ICParams, completed_candles, find_ic, swing_index

T0 = dt.datetime(2025, 4, 11, 13)     # H8 candles from here
H8 = dt.timedelta(hours=8)


def candles(rows):
    """H8 AUD_USD candles from (open, high, low, close) rows"""
    return [Candle(time=(T0 + H8 * i).isoformat(), o=o, h=h, l=l, c=c)
            for i, (o, h, l, c) in enumerate(rows)]


# A big green candle makes the highest high (candle 4), and the doji after
# it (candle 5) stalls just below it, at the resistance SR
ROWS = [(0.62604, 0.63009, 0.62227, 0.62902),
        (0.63017, 0.63144, 0.62783, 0.62967),
        (0.62966, 0.63428, 0.62948, 0.62960),   # 2: doji, far below the level
        (0.62963, 0.63412, 0.62752, 0.63264),
        (0.63224, 0.63777, 0.63161, 0.63696),   # 4: swing high, big body
        (0.63694, 0.63750, 0.63443, 0.63714),   # 5: doji at the level: the IC
        (0.63716, 0.63832, 0.63412, 0.63447)]   # 6: the start's, still forming
SR = 0.63755
START = T0 + H8 * 6 + dt.timedelta(hours=5)


def ic(rows=ROWS, **kwargs):
    kwargs.setdefault("sr", SR)
    kwargs.setdefault("pair", "AUD_USD")
    return find_ic(candles(rows), START, kwargs.pop("type", "short"), "H8",
                   **kwargs)


def test_the_ic_is_the_doji_at_the_level():
    # not the big candle with the highest high, nor the doji far from the
    # level, nor the candle the trade starts in
    assert ic().time == T0 + H8 * 5


def test_without_a_level_the_highest_candidate():
    assert ic(sr=None).time == T0 + H8 * 5
    # a looser body limit lets the big candle in
    assert ic(sr=None, params=ICParams(max_body=80)).time == T0 + H8 * 4


def test_reversal_candle():
    # a red candle after a green one, at the level and higher than the doji
    rows = ROWS[:5] + [(0.63694, 0.63750, 0.63443, 0.63714),
                       (0.63716, 0.63765, 0.63500, 0.63520),   # 6: reversal
                       (0.63520, 0.63600, 0.63400, 0.63450)]   # 7: forming
    start = T0 + H8 * 7 + dt.timedelta(hours=1)
    found = find_ic(candles(rows), start, "short", "H8", sr=SR, pair="AUD_USD")
    assert found.time == T0 + H8 * 6
    # without reversals, the doji
    found = find_ic(candles(rows), start, "short", "H8", sr=SR, pair="AUD_USD",
                    params=ICParams(reversals=False))
    assert found.time == T0 + H8 * 5
    # for a long, a red candle isn't a reversal
    assert find_ic(candles(rows), start, "long", "H8", sr=0.63765,
                   pair="AUD_USD").time == T0 + H8 * 5


def test_the_harea_width():
    # the doji's high is 0.5 pips under the level: inside a 1-pip area
    assert ic(params=ICParams(sr_pips=1)).time == T0 + H8 * 5
    # 12 pips above it is inside the default 15-pip area, 30 pips isn't
    assert ic(sr=0.63870).time == T0 + H8 * 5
    assert ic(sr=0.64050) is None
    assert ic(sr=0.64050, params=ICParams(sr_pips=30)).time == T0 + H8 * 5


def test_long_ic_is_the_doji_furthest_down():
    rows = [(0.7050, 0.7060, 0.7000, 0.7051),   # doji, low 0.7000
            (0.7040, 0.7050, 0.6990, 0.7041),   # doji, low 0.6990: the IC
            (0.7040, 0.7045, 0.6980, 0.6985),   # lowest low, big body
            (0.7000, 0.7100, 0.6995, 0.7090)]
    got = find_ic(candles(rows), T0 + H8 * 4, "long", "H8",
                  sr=0.6990, pair="AUD_USD")
    assert got.time == T0 + H8


def test_equal_extremes_give_the_latest_doji():
    rows = [(0.7050, 0.7100, 0.7000, 0.7051),
            (0.7050, 0.7100, 0.7000, 0.7052)]
    assert find_ic(candles(rows), T0 + H8 * 2, "short", "H8").time == T0 + H8


def test_number_of_candles_looked_at():
    # the last 2 completed candles are 4 and 5; the doji is 5
    assert ic(params=ICParams(bars=2)).time == T0 + H8 * 5
    # only the last completed candle: red after green, a reversal; it's no
    # doji, so without reversals there's no IC
    rows = ROWS[:5] + [ROWS[6], ROWS[6]]
    assert ic(rows, params=ICParams(bars=1)).time == T0 + H8 * 5
    assert ic(rows, params=ICParams(bars=1, reversals=False)) is None


def test_completed_candles():
    start = T0 + H8 * 5     # when candle 5 opens, candle 4 has closed
    assert len(completed_candles(candles(ROWS), start, "H8")) == 5
    assert len(completed_candles(candles(ROWS), start, "H8",
                                 include_start_candle=True)) == 6


def test_swing_index():
    cs = candles([(0.7, 0.7100, 0.7000, 0.7), (0.7, 0.7100, 0.7050, 0.7),
                  (0.7, 0.7080, 0.7000, 0.7)])
    # the earliest of equal extremes
    assert swing_index(cs, "high") == 0 and swing_index(cs, "low") == 0


def test_no_completed_candle():
    assert find_ic(candles(ROWS), T0 + dt.timedelta(hours=1), "short", "H8") is None


def test_invalid_arguments():
    with pytest.raises(ValueError, match="type"):
        ic(type="sideways")
    with pytest.raises(ValueError, match="pair"):
        ic(pair=None)
    with pytest.raises(ValueError, match="side"):
        swing_index(candles(ROWS), "middle")
    with pytest.raises(ValueError, match="no candles"):
        swing_index([], "high")
