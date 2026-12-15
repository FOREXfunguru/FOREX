import datetime as dt

import pytest

from forex.candle import Candle
from forex.trend import TrendParams, find_trend, swings

T0 = dt.datetime(2026, 1, 5, 5)
H8 = dt.timedelta(hours=8)
# EUR_USD resistance at 1.1000. Every candle is 10 pips high, so the ATR is
# 10 pips: a swing needs a 40-pip move, and the area is 1.09975-1.10025.
SR = 1.1000
PIP = 0.0001


def walk(*points):
    """Closes going from each point to the next, 10 pips a candle"""
    closes = [points[0]]
    for target in points[1:]:
        while abs(closes[-1] - target) > PIP / 2:
            step = 10 * PIP if target > closes[-1] else -10 * PIP
            if abs(target - closes[-1]) < 10 * PIP:
                step = target - closes[-1]
            closes.append(round(closes[-1] + step, 5))
    return closes


def candles(closes):
    return [Candle(time=(T0 + H8 * i).isoformat(), o=c, h=round(c + 5 * PIP, 5),
                   l=round(c - 5 * PIP, 5), c=c) for i, c in enumerate(closes)]


def short(closes, **kwargs):
    since = kwargs.pop("since", 0)
    return find_trend(candles(closes), SR, "short",
                      TrendParams(**kwargs) if kwargs else None, since)


# down to 1.0500, then up to the level: 30 candles down, 50 up (the last
# one 5 pips)
RISE = walk(1.0800, 1.0500, 1.0995)
LOW = 30        # the index of the 1.0500 candle
TEST = 80       # the first candle to reach the area: its close is 1.0995


def test_the_trend_starts_at_the_low_before_the_rise():
    t = short(RISE)
    assert t.start.time == T0 + H8 * LOW
    assert t.start.l == pytest.approx(1.0495)
    # from the low to the first test of the level, both counted
    assert t.length == TEST - LOW + 1 == 51
    assert t.retests == 1


def test_pullbacks_between_tests_of_the_level_are_skipped():
    # the price reaches the level three times, pulling back 95 and 75 pips
    closes = walk(1.0800, 1.0500, 1.0995, 1.0900, 1.0995, 1.0920, 1.0995)
    t = short(closes)
    assert t.start.time == T0 + H8 * LOW
    # the trend ends at the first test: the retests after it aren't part of it
    assert t.length == TEST - LOW + 1
    assert t.retests == 3


def test_a_retrace_is_part_of_the_trend():
    # 60 pips back on the way up from 1.0500, short of the level: a swing
    # low at 1.0740 that gave back 70 of the 310 pips of the rise
    closes = walk(1.0800, 1.0500, 1.0800, 1.0740, 1.0995)
    assert short(closes).start.time == T0 + H8 * LOW
    # with no retraces allowed, it starts the trend again
    assert short(closes, max_retrace=0).start.c == 1.0740
    # as without the swing: with 80-pip swings, it's part of the leg up
    assert short(closes, swing_atr=8, max_retrace=0).start.time == T0 + H8 * LOW


def test_a_deep_pullback_starts_the_trend_again():
    # back to 1.0600 after the rise to 1.0800: 210 of the 310 pips, 68%
    closes = walk(1.0800, 1.0500, 1.0800, 1.0600, 1.0995)
    assert short(closes).start.c == 1.0600
    assert short(closes, max_retrace=0.7).start.time == T0 + H8 * LOW


def test_a_low_undercut_later_is_not_the_start():
    # down to 1.0600, up 100 pips, down to 1.0500, then up to the level
    closes = walk(1.0800, 1.0600, 1.0700, 1.0500, 1.0995)
    assert short(closes).start.c == 1.0500


def test_the_trend_starts_after_since():
    # from candle 40 on, ten candles into the rise
    t = short(RISE, since=40)
    assert t.start.time == T0 + H8 * 40
    assert t.length == TEST - 40 + 1
    assert short(RISE, since=len(RISE)) is None


def test_no_swing_low_gives_the_lowest_low():
    # a steady rise from the first candle
    closes = walk(1.0900, 1.0995)
    t = short(closes)
    # the last candle, its high at 1.1000, is the first test
    assert t.start.time == T0 and t.length == len(closes)


def test_a_long_is_the_mirror_image():
    mirrored = [round(2 * SR - c, 5) for c in walk(1.0800, 1.0500, 1.0995, 1.0900, 1.0995)]
    t = find_trend(candles(mirrored), SR, "long")
    assert t.start.time == T0 + H8 * LOW
    assert t.start.h == pytest.approx(1.1505)
    assert t.length == TEST - LOW + 1
    assert t.retests == 2


def test_not_reaching_the_level_is_no_test():
    closes = walk(1.0800, 1.0500, 1.0900)
    t = short(closes)
    assert t.retests == 0
    # without a test, the trend runs to the last candle
    assert t.length == len(closes) - LOW


def test_swings():
    highs = [1, 2, 3, 2, 1, 2, 3, 4]
    lows = [0, 1, 2, 1, 0, 1, 2, 3]
    # up 3 from the first low, down 3 from the top, up 3 again
    assert swings(highs, lows, 3) == [(0, -1), (2, 1), (4, -1)]
    assert swings(highs, lows, 5) == []
    assert swings([], [], 1) == []


def test_invalid_type():
    with pytest.raises(ValueError, match="type must be"):
        find_trend(candles(RISE), SR, "sideways")


@pytest.mark.parametrize("kwargs", [{"swing_atr": 0}, {"atr_candles": 0},
                                    {"sr_atr": -1}, {"max_retrace": -0.1},
                                    {"max_retrace": 1}, {"lookback": 0}])
def test_bad_settings(kwargs):
    with pytest.raises(ValueError):
        TrendParams(**kwargs)
