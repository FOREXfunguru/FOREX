import datetime as dt

import pytest

from forex.bounces import BounceParams, find_bounces
from forex.candle import Candle

T0 = dt.datetime(2026, 1, 5, 5)
H8 = dt.timedelta(hours=8)
# EUR_USD resistance at 1.0000: the area is 0.9990-1.0010. Every candle is
# 10 pips high, so the ATR is 10 pips: getting away means closing below
# 0.9980, breaking the level closing above 1.00175.
SR = 1.0000


def candles(rows):
    """Candles from (low, close) rows, each 10 pips high"""
    return [Candle(time=(T0 + H8 * i).isoformat(), o=c, h=round(l + 0.0010, 5),
                   l=l, c=c) for i, (l, c) in enumerate(rows)]


def flipped(rows):
    """The same candles upside down around SR: a long's support"""
    return [(round(2 * SR - (l + 0.0010), 5), round(2 * SR - c, 5)) for l, c in rows]


WARM = [(0.9950, 0.9955)] * 14        # well below: for the ATR, and from away
APPROACH = [(0.9965, 0.9970), (0.9975, 0.9980)]   # up to just below the area
TOUCH = (0.9985, 0.9988)              # high 0.9995: into the area
TOP = (0.9992, 0.9995)                # high 1.0002: the turning point
FALL = (0.9978, 0.9982)               # not far enough yet
AWAY = (0.9965, 0.9968)               # closes 12 pips below the area
STAY = [(0.9955, 0.9960)] * 5         # stays below
BOUNCE = APPROACH + [TOUCH, TOP, FALL, AWAY] + STAY


def short(rows, **kwargs):
    return find_bounces(candles(rows), SR, "short", "EUR_USD",
                        BounceParams(**kwargs) if kwargs else None)


def test_a_resistance_bounce():
    bounces = short(WARM + BOUNCE)
    assert len(bounces) == 1
    b = bounces[0]
    assert b.first_touch.time == T0 + H8 * 16
    assert (b.turning_point.time, b.turning_point.h) == (T0 + H8 * 17, 1.0002)
    assert b.away.time == T0 + H8 * 19
    assert b.atr == pytest.approx(0.0010)


def test_two_bounces():
    assert len(short(WARM + BOUNCE + BOUNCE)) == 2


def test_a_long_counts_support_bounces():
    bounces = find_bounces(candles(flipped(WARM + BOUNCE)), SR, "long", "EUR_USD")
    assert len(bounces) == 1
    assert bounces[0].turning_point.time == T0 + H8 * 17
    assert bounces[0].turning_point.l == pytest.approx(0.9998)
    # and a short counts none there: that's support, not resistance
    assert find_bounces(candles(flipped(WARM + BOUNCE)), SR, "short", "EUR_USD") == []


def test_the_level_breaking_is_no_bounce():
    # a close at 1.0020, more than 0.75 ATR above the area
    rows = WARM + APPROACH + [TOUCH, (1.0012, 1.0020), AWAY] + STAY
    assert short(rows) == []


def test_a_poke_through_the_area_is_part_of_the_visit():
    # a close at 1.0015, only 0.5 ATR above the area
    rows = WARM + APPROACH + [TOUCH, (1.0005, 1.0015), FALL, AWAY] + STAY
    bounces = short(rows)
    assert len(bounces) == 1
    assert bounces[0].turning_point.h == 1.0015


def test_price_must_come_from_away():
    # from above the level, down to just below the area (not 1 ATR below),
    # back up and away: that's the level breaking, then a retest
    rows = [(1.0030, 1.0035)] * 14 + [(0.9980, 0.9985)] * 3 + [TOUCH, TOP, FALL, AWAY] + STAY
    assert short(rows) == []
    # once it has been 1 ATR below, the next visit counts
    assert len(short(rows + BOUNCE)) == 1


def test_falling_through_the_area_is_no_bounce():
    # from above the level, down to just below the area, then a candle that
    # wicks back into it and closes 15 pips below: that close gets away, but
    # the price came from above, not from away below
    cs = candles([(1.0030, 1.0035)] * 14 + [(0.9980, 0.9985)] * 2
                 + [(0.9970, 0.9975)] + STAY)
    tall = cs[16]
    cs[16] = Candle(time=tall.time.isoformat(), o=0.9985, h=0.9992, l=0.9970,
                    c=0.9975)
    assert find_bounces(cs, SR, "short", "EUR_USD") == []


def test_it_must_stay_away():
    # a close back inside the area within 5 candles cancels the bounce
    rows = WARM + APPROACH + [TOUCH, TOP, FALL, AWAY, (0.9970, 0.9975),
                              (0.9980, 0.9991)] + STAY[:3]
    assert short(rows) == []
    # a wick into it doesn't
    rows = WARM + APPROACH + [TOUCH, TOP, FALL, AWAY, (0.9982, 0.9984)] + STAY[:4]
    assert len(short(rows)) == 1


def test_the_time_to_get_away_counts_from_the_last_touch():
    # 12 more candles in the area, then away: still the same visit
    rows = WARM + APPROACH + [TOUCH] * 13 + [FALL, AWAY] + STAY
    bounces = short(rows)
    assert len(bounces) == 1 and bounces[0].first_touch.time == T0 + H8 * 16
    # 16 candles near but not in the area after the touch: too slow
    rows = WARM + APPROACH + [TOUCH] + [(0.9978, 0.9984)] * 16 + [AWAY] + STAY
    assert short(rows) == []


def test_settings():
    # getting away by 3 ATRs: the fall isn't enough
    assert short(WARM + BOUNCE, away_atr=3) == []
    # a narrower area (0.9996-1.0004): the touch candle's high (0.9995)
    # doesn't reach it, but the top's (1.0002) does
    bounces = short(WARM + BOUNCE, sr_pips=4)
    assert len(bounces) == 1 and bounces[0].first_touch.time == T0 + H8 * 17


def test_not_enough_candles():
    assert short(WARM[:10]) == []


def test_invalid_type():
    with pytest.raises(ValueError, match="type"):
        find_bounces(candles(WARM + BOUNCE), SR, "sideways", "EUR_USD")
