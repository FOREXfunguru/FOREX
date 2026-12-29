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


def test_a_pullback_after_a_test_from_a_lower_low_is_skipped():
    # after the first test, down to 1.0800, up to 1.0960 short of the level,
    # down to 1.0850 and up to the level again. The 1.0850 low gave back 120
    # of the 170 pips since 1.0800, but the price had already come up to the
    # level from the lower 1.0500 low, and it gave back only 30% of that
    # rise: both lows are pullbacks between tests
    closes = walk(1.0800, 1.0500, 1.0995, 1.0800, 1.0960, 1.0850, 1.0995)
    t = short(closes)
    assert t.start.time == T0 + H8 * LOW
    assert t.length == TEST - LOW + 1
    assert t.retests == 2
    # with the check off, the fall to 1.0850 starts the trend again
    assert short(closes, tested_retrace=0).start.c == 1.0850
    # and so it does with the first rise short of the level
    closes = walk(1.0800, 1.0500, 1.0950, 1.0800, 1.0960, 1.0850, 1.0995)
    assert short(closes).start.c == 1.0850


def test_a_deep_pullback_after_a_test_starts_the_trend_again():
    # after the first test, down to 1.0600, up to 1.0960, down to 1.0700: it
    # gave back 60% of the rise from 1.0500 to the level
    closes = walk(1.0800, 1.0500, 1.0995, 1.0600, 1.0960, 1.0700, 1.0995)
    assert short(closes).start.c == 1.0700
    assert short(closes, tested_retrace=0.62).start.time == T0 + H8 * LOW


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


# A range at the start: up from 1.0500 to 1.0700, then 7 times down to
# 1.0680 and back, before rising through 1.0700 to the level. The dips are
# 30-pip swings with the wicks: they touch the range's top again, but are
# too small for the 40-pip swings of the walk back
CYCLE = [1.0690, 1.0680, 1.0690, 1.0700]
RANGE = walk(1.0800, 1.0500, 1.0700) + CYCLE * 7 + walk(1.0700, 1.0995)[1:]
LAST_DIP = LOW + 20 + 4 * 6 + 2     # the last 1.0680 close, before the break


def test_a_range_at_the_start():
    t = short(RANGE)
    # the trend starts where the price left the range: at the lowest low
    # between its last touch of 1.0700 and the close above it
    assert t.start.time == T0 + H8 * LAST_DIP
    assert t.start.l == pytest.approx(1.0675)
    # up to the last candle, the first test
    assert t.length == len(RANGE) - LAST_DIP
    # without the rule, at the low before the rise
    assert short(RANGE, range_touches=0).start.time == T0 + H8 * LOW


def test_a_short_range_is_part_of_the_trend():
    # two touches, but only 29 candles from the start to the break
    closes = walk(1.0800, 1.0500, 1.0700) + CYCLE * 2 + walk(1.0700, 1.0995)[1:]
    assert short(closes).start.time == T0 + H8 * LOW
    assert short(closes, range_candles=20).start.time == T0 + H8 * (LOW + 26)


def test_one_touch_is_no_range():
    closes = walk(1.0800, 1.0500, 1.0700, 1.0680) + walk(1.0680, 1.0995)[1:]
    assert short(closes, range_candles=0).start.time == T0 + H8 * LOW


def test_a_higher_high_first_means_the_trend_went_on():
    # up to 1.0700, then on to 1.0750, 5 ATRs above it, before going
    # sideways: the range is a pause in the trend, not its start
    closes = (walk(1.0800, 1.0500, 1.0700, 1.0680, 1.0750)
              + [1.0740, 1.0730, 1.0740, 1.0750] * 7 + walk(1.0750, 1.0995)[1:])
    assert short(closes, range_candles=0).start.time == T0 + H8 * LOW


def channel(slope, x1, x2):
    """The start of RANGE, but the dip after the touches goes down to
    1.0600, and the price then touches a line rising 'slope' a candle from
    the range's top, the 1.0705 high at LOW + 20: at x1 and x2, falling 20
    pips after each (30 with the wicks: swings of 2 ATRs but not of 4),
    before going on to the level"""
    return walk(1.0800, 1.0500, 1.0700, 1.0670, 1.0695, 1.0600,
                x1, round(x1 - 0.0020, 5), x2, round(x2 - 0.0020, 5), 1.0995)


def test_a_rising_channel_is_no_range():
    # 2 pips a candle: the highs at 1.0771 (candle 83) and 1.0781 (88) are on
    # the line, and the dip to 1.0600 stays above the parallel line through
    # the 1.0495 low, 0.0170 below it
    closes = channel(0.0002, 1.0766, 1.0776)
    assert short(closes).start.time == T0 + H8 * LOW
    # with a fourth touch needed, or without the check, the range rule moves
    # the start to the dip
    dip = T0 + H8 * (LOW + 36)
    assert short(closes, channel_touches=4).start.time == dip
    assert short(closes, channel_touches=0).start.time == dip


def test_a_dip_out_of_the_channel_is_a_range():
    # 4 pips a candle: the lower line is at 1.0639 by the dip to 1.0600, which
    # leaves the channel. The trend started again at the dip
    closes = channel(0.0004, 1.0876, 1.0904)
    assert short(closes).start.time == T0 + H8 * (LOW + 36)
    assert short(closes).start.l == pytest.approx(1.0595)
    # 3.9 ATRs below the line: with 4 allowed, it's in the channel
    assert short(closes, channel_atr=4).start.time == T0 + H8 * LOW


def test_a_range_at_the_start_of_a_fall():
    mirrored = [round(2 * SR - c, 5) for c in RANGE]
    t = find_trend(candles(mirrored), SR, "long")
    assert t.start.time == T0 + H8 * LAST_DIP
    assert t.start.h == pytest.approx(2 * SR - 1.0675)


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
                                    {"max_retrace": 1}, {"lookback": 0},
                                    {"range_touches": -1}, {"range_swing_atr": 0},
                                    {"range_atr": -1}, {"range_break_atr": -1},
                                    {"range_candles": -1}, {"channel_touches": -1},
                                    {"channel_atr": -1}, {"tested_retrace": -0.1},
                                    {"tested_retrace": 1}])
def test_bad_settings(kwargs):
    with pytest.raises(ValueError):
        TrendParams(**kwargs)
