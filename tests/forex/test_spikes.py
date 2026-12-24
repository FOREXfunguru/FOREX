import datetime as dt

import pytest

from forex.candle import Candle
from forex.spikes import SpikeParams, find_spikes

T0 = dt.datetime(2026, 1, 5, 0, 0)    # a Monday
M5 = dt.timedelta(minutes=5)
PIP = 0.0001
QUIET = 300       # quiet candles before the trade's entry: 2 pips each
ATR = 0.0040      # the trade's timeframe: 40 pips, 3/4 of it 30


def quiet(price=1.1000):
    return (price, price + PIP, price - PIP, price)


def candles(rows, start=T0):
    """5-minute candles from (open, high, low, close) rows, one after the
    other; a row of None skips a day"""
    out, t = [], start
    for row in rows:
        if row is None:
            t += dt.timedelta(days=1)
            continue
        o, h, l, c = row
        out.append(Candle(time=t.isoformat(), o=o, h=round(h, 5), l=round(l, 5), c=c))
        t += M5
    return out


ENTRY = T0 + M5 * QUIET
# up 40 pips in 5 minutes from 1.1000: 41 pips from the low to the high,
# 20 times the 2 pips of a quiet candle
UP = (1.1000, 1.1040, 1.0999, 1.1035)


def test_a_sudden_move():
    cs = candles([quiet()] * QUIET + [quiet()] * 10 + [UP] + [quiet(1.1035)] * 5)
    (s,) = find_spikes(cs, ENTRY, ATR, "EUR_USD")
    assert s.start.time == s.end.time == ENTRY + M5 * 10
    assert s.pips == 41.0
    assert s.up and not s.gap


def test_small_for_the_trade():
    cs = candles([quiet()] * QUIET + [UP])
    # 41 pips: under 3/4 of an ATR of 70 pips
    assert find_spikes(cs, ENTRY, 0.0070, "EUR_USD") == []
    # unless a smaller share is enough
    assert len(find_spikes(cs, ENTRY, 0.0070, "EUR_USD",
                           SpikeParams(min_atr=0.5))) == 1


def test_only_after_the_start():
    cs = candles([quiet()] * (QUIET - 5) + [UP] + [quiet(1.1035)] * 10)
    assert find_spikes(cs, ENTRY, ATR, "EUR_USD") == []
    # the candles before the start set what's typical
    assert len(find_spikes(cs, ENTRY - M5 * 5, ATR, "EUR_USD")) == 1


def test_close_candles_are_one_move():
    # a jump of 20 pips, a quiet candle, then 20 more: one move of 40 pips,
    # from the close before the first, 1.1000, to 1.1040
    step1 = (1.1000, 1.1020, 1.1000, 1.1020)
    step2 = (1.1020, 1.1040, 1.1020, 1.1040)
    cs = candles([quiet()] * QUIET + [step1, quiet(1.1020), step2]
                 + [quiet(1.1040)] * 5)
    (s,) = find_spikes(cs, ENTRY, ATR, "EUR_USD")
    assert (s.start.time, s.end.time) == (ENTRY, ENTRY + M5 * 2)
    assert s.pips == 40.0
    # each half is too small for the trade on its own: none with a window
    # of 2 candles
    assert find_spikes(cs, ENTRY, ATR, "EUR_USD", SpikeParams(window=2)) == []


def rising(price, n, pips=10):
    """n candles rising 'pips' each from 'price', from open to close"""
    step = pips * PIP
    return [(round(price + step * k, 5), round(price + step * (k + 1), 5),
             round(price + step * k, 5), round(price + step * (k + 1), 5))
            for k in range(n)]


def test_a_move_goes_on():
    # the jump, then two candles of 10 pips, 5 times a quiet one: one move,
    # from 1.0999 up to 1.1055
    cs = candles([quiet()] * QUIET + [UP] + rising(1.1035, 2)
                 + [quiet(1.1055)] * 5)
    (s,) = find_spikes(cs, ENTRY, ATR, "EUR_USD")
    assert (s.start.time, s.end.time) == (ENTRY, ENTRY + M5 * 2)
    assert s.pips == 56.0
    # unless a move only goes on through sudden candles
    (s,) = find_spikes(cs, ENTRY, ATR, "EUR_USD", SpikeParams(continue_ratio=6))
    assert s.end.time == ENTRY
    assert s.pips == 41.0


def test_candles_under_the_continue_ratio_end_a_move():
    # candles of 7 pips, 3.5 times a quiet one, after the jump
    cs = candles([quiet()] * QUIET + [UP] + rising(1.1035, 5, pips=7))
    (s,) = find_spikes(cs, ENTRY, ATR, "EUR_USD")
    assert s.end.time == ENTRY
    assert s.pips == 41.0


def test_a_move_lasts_an_hour_at_most():
    # 20 candles of 10 pips after the jump: the move ends with the 11th, its
    # 12th candle, at 1.1035 + 11 * 10 pips; the rest aren't sudden enough to
    # start another
    cs = candles([quiet()] * QUIET + [UP] + rising(1.1035, 20))
    (s,) = find_spikes(cs, ENTRY, ATR, "EUR_USD")
    assert s.end.time == ENTRY + M5 * 11
    assert s.pips == 146.0
    (s,) = find_spikes(cs, ENTRY, ATR, "EUR_USD", SpikeParams(max_length=1))
    assert s.end.time == ENTRY
    assert s.pips == 41.0


def test_moves_start_up_to_the_end():
    cs = candles([quiet()] * QUIET + [quiet()] * 10 + [UP] + rising(1.1035, 2)
                 + [quiet(1.1055)] * 5)
    jump = ENTRY + M5 * 10
    # a move that starts in the trade's last candle is measured past it
    (s,) = find_spikes(cs, ENTRY, ATR, "EUR_USD", end=jump)
    assert s.end.time == jump + M5 * 2
    assert s.pips == 56.0
    # one that starts after it doesn't count
    assert find_spikes(cs, ENTRY, ATR, "EUR_USD", end=jump - M5) == []


def test_two_moves():
    down = (1.1035, 1.1036, 1.0995, 1.1000)
    cs = candles([quiet()] * QUIET + [UP] + [quiet(1.1035)] * 5 + [down]
                 + [quiet()] * 5)
    first, second = find_spikes(cs, ENTRY, ATR, "EUR_USD")
    assert first.up and not second.up
    # from the close before, 1.1035, down to 1.0995 and up to 1.1036
    assert second.pips == 41.0


def test_a_gap():
    # the weekend: Friday's last candle at 1.1000, Monday's first at 1.1040
    cs = candles([quiet()] * QUIET + [None, None] + [quiet(1.1040)] * 10)
    (s,) = find_spikes(cs, ENTRY, ATR, "EUR_USD")
    assert s.gap and s.up
    assert s.start.time == ENTRY + dt.timedelta(days=2)
    assert s.pips == 41.0


@pytest.mark.parametrize("high,found", [(1.1011, True), (1.1010, False)])
def test_the_ratio(high, found):
    # from 1.0999 to 1.1011: 12 pips, 6 times the 2 of a quiet candle
    cs = candles([quiet()] * QUIET + [(1.1000, high, 1.0999, 1.1000)])
    assert bool(find_spikes(cs, ENTRY, 0, "EUR_USD")) is found


def test_too_few_candles_to_tell_what_is_typical():
    cs = candles([quiet()] * 143 + [UP])
    assert find_spikes(cs, T0 + M5 * 143, ATR, "EUR_USD") == []
    cs = candles([quiet()] * 144 + [UP])
    assert len(find_spikes(cs, T0 + M5 * 144, ATR, "EUR_USD")) == 1


def test_pips_of_a_jpy_pair():
    # a pip is 0.01: 2 pips a quiet candle, then 41
    cs = candles([(150.00, 150.01, 149.99, 150.00)] * QUIET
                 + [(150.00, 150.40, 149.99, 150.35)])
    (s,) = find_spikes(cs, ENTRY, 0.40, "USD_JPY")
    assert s.pips == 41.0


def test_no_candles():
    assert find_spikes([], ENTRY, ATR, "EUR_USD") == []


@pytest.mark.parametrize("kwargs", [{"min_ratio": 0}, {"normal_candles": 1},
                                    {"continue_ratio": 0},
                                    {"continue_ratio": 7}, {"window": 0},
                                    {"max_length": 0}, {"min_atr": -1},
                                    {"atr_candles": 0}, {"gap_minutes": -1}])
def test_bad_settings(kwargs):
    with pytest.raises(ValueError):
        SpikeParams(**kwargs)
