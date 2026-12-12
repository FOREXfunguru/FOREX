import datetime as dt

import pytest

from forex.candle import Candle
from forex.reversal import ReversalParams, find_reversal

T0 = dt.datetime(2026, 1, 5, 5)     # a Monday
H8 = dt.timedelta(hours=8)

# A EUR_USD short: entry 1.0000, SL 1.0060 (60 pips), TP 0.9900. Its swing
# is the 4th candle's high, 1.0050. The SL is hit in the 8th candle; the
# price turns at 1.0080, 30 pips past the swing, and hits the TP 4 candles
# after the SL.
ENTRY, SL, TP = 1.0000, 1.0060, 0.9900
ROWS = [(1.0020, 0.9990), (1.0030, 1.0000), (1.0040, 1.0010),
        (1.0050, 1.0020),                   # the trade's swing
        (1.0030, 1.0000),
        (1.0010, 0.9990),                   # the trade starts
        (1.0040, 1.0000),
        (1.0065, 1.0030),                   # SL hit
        (1.0080, 1.0040),                   # the turning point
        (1.0060, 1.0000), (1.0010, 0.9950),
        (0.9960, 0.9890)]                   # TP hit
START = T0 + H8 * 5 + dt.timedelta(hours=1)
SL_HIT = T0 + H8 * 7 + dt.timedelta(hours=2)


def candles(rows, **sides):
    """Candles from (high, low) rows, opening and closing half way"""
    return [Candle(time=(T0 + H8 * i).isoformat(), o=round((h + l) / 2, 5),
                   h=h, l=l, c=round((h + l) / 2, 5), **sides)
            for i, (h, l) in enumerate(rows)]


def flipped(rows):
    """The same candles upside down around 1.0000: a long"""
    return [(round(2 - l, 5), round(2 - h, 5)) for h, l in rows]


def short(rows=ROWS, sl_hit=SL_HIT, **kwargs):
    return find_reversal(candles(rows), START, "short", ENTRY, SL, TP, sl_hit,
                         "EUR_USD", "H8",
                         ReversalParams(**kwargs) if kwargs else None)


def test_a_short_that_reversed():
    r = short()
    assert (r.swing.time, r.swing.h) == (T0 + H8 * 3, 1.0050)
    assert (r.turning_point.time, r.turning_point.h) == (T0 + H8 * 8, 1.0080)
    assert r.tp_hit.time == T0 + H8 * 11
    assert r.pips == 30.0


def test_a_long_is_the_mirror_image():
    r = find_reversal(candles(flipped(ROWS)), START, "long", 1.0000, 0.9940,
                      1.0100, SL_HIT, "EUR_USD", "H8")
    assert (r.swing.time, r.turning_point.time) == (T0 + H8 * 3, T0 + H8 * 8)
    assert r.turning_point.l == 0.9920 and r.pips == 30.0


def test_the_tp_must_come_soon_enough():
    # the TP is hit 4 candles after the SL
    assert short(max_candles=3) is False
    assert short(max_candles=4).pips == 30.0


def test_the_turn_must_not_be_too_far_past_the_swing():
    # 30 pips past the swing: within half the 60-pip SL distance, not 0.45
    assert short(max_beyond=0.5).pips == 30.0
    assert short(max_beyond=0.45) is False


def test_the_sl_candle_can_be_the_turning_point():
    rows = ROWS[:7] + [(1.0090, 1.0030)] + ROWS[8:]
    r = short(rows)
    assert r.turning_point.time == T0 + H8 * 7 and r.pips == 40.0


def test_turning_before_the_swing_gives_negative_pips():
    # an SL inside the swing: hit at 1.0045, turning at 1.0048
    rows = ROWS[:6] + [(1.0048, 1.0000), (1.0045, 1.0000), (1.0030, 0.9990)] + ROWS[10:]
    r = find_reversal(candles(rows), START, "short", ENTRY, 1.0045, TP,
                      T0 + H8 * 6, "EUR_USD", "H8")
    assert r.turning_point.time == T0 + H8 * 6 and r.pips == -2.0


def test_a_candle_past_the_tp_counts():
    # the price gaps past the TP without touching it
    rows = ROWS[:11] + [(0.9890, 0.9850)]
    assert short(rows).tp_hit.time == T0 + H8 * 11


def test_too_early_to_tell():
    # the candles end 2 candles after the SL hit, with no TP yet
    assert short(ROWS[:10]) is None
    # ... which is enough to tell, when the TP had 2 candles to come
    assert short(ROWS[:10], max_candles=2) is False
    # too few candles before the start for the swing
    assert short(swing_candles=6) is None
    # no candle at the SL hit
    assert short(sl_hit=T0 - H8) is None


def test_the_tp_is_checked_on_the_given_side():
    # a short's TP fills on the ask, 3 pips above the mid prices here
    cs = candles(ROWS)
    for c in cs:
        c.ask_l, c.ask_h = round(c.l + 0.0003, 5), round(c.h + 0.0003, 5)
    # the mid low of the last candle, 0.9890, reaches the TP; the ask, 0.9893,
    # doesn't
    tp = 0.9892
    mid = find_reversal(cs, START, "short", ENTRY, SL, tp, SL_HIT, "EUR_USD", "H8")
    ask = find_reversal(cs, START, "short", ENTRY, SL, tp, SL_HIT, "EUR_USD",
                        "H8", side="ask")
    assert mid.tp_hit.time == T0 + H8 * 11 and ask is None


def test_bad_settings():
    with pytest.raises(ValueError, match="type must be"):
        find_reversal(candles(ROWS), START, "buy", ENTRY, SL, TP, SL_HIT,
                      "EUR_USD", "H8")
    for kwargs in ({"swing_candles": 0}, {"max_candles": 0}, {"max_beyond": 0}):
        with pytest.raises(ValueError):
            ReversalParams(**kwargs)
