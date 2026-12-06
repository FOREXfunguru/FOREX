import datetime as dt

import pytest

from forex.candle import Candle
from forex.congestion import CongestionParams, congestion_after, in_control

T0 = dt.datetime(2026, 11, 11, 14)     # H8 candles from here
H8 = dt.timedelta(hours=8)


def candles(rows):
    """H8 EUR_GBP candles from (high, low), (high, low, colour) or
    (open, high, low, close) rows. A colour of "green" or "red" makes the
    candle close near its high or low; without one it opens and closes in
    the middle, a doji."""
    out = []
    for i, row in enumerate(rows):
        if len(row) == 4:
            o, h, l, c = row
        else:
            h, l, *colour = row
            o = c = round((h + l) / 2, 5)
            if colour == ["green"]:
                o, c = l + 0.0001, h - 0.0001
            elif colour == ["red"]:
                o, c = h - 0.0001, l + 0.0001
        out.append(Candle(time=(T0 + H8 * i).isoformat(), o=o, c=c, h=h, l=l))
    return out


def one(h, l, colour=None):
    return candles([(h, l, colour) if colour else (h, l)])[0]


PREV = one(0.8360, 0.8350)


@pytest.mark.parametrize("h,l,colour,expected", [
    (0.8365, 0.8355, "green", "buyers"),   # higher high by 5, higher low
    (0.8355, 0.8345, "red", "sellers"),    # lower low by 5, lower high
    (0.8360, 0.8340, "red", "sellers"),    # lower low; the high only level
    (0.8365, 0.8350, "green", "buyers"),   # higher high; the low only level
    (0.8361, 0.8340, "red", None),         # a lower low, but a higher high
    (0.8365, 0.8349, "green", None),       # a higher high, but a lower low
    (0.8355, 0.8345, "green", None),       # steps down but closes up
    (0.8365, 0.8355, "red", None),         # steps up but closes down
    (0.8365, 0.8355, None, None),          # a doji
    (0.8358, 0.8352, "red", None),         # inside
    (0.8365, 0.8345, "green", None),       # outside: higher high, lower low
    (0.8362, 0.8352, "green", None),       # only 2 pips higher: too small
])
def test_in_control(h, l, colour, expected):
    assert in_control(one(h, l, colour), PREV, "EUR_GBP") == expected


def test_in_control_step_size_and_pips():
    two_up = one(0.8362, 0.8352, "green")
    assert in_control(two_up, PREV, "EUR_GBP", step_pips=1) == "buyers"
    # JPY pairs: a pip is 0.01
    prev, up = one(150.00, 149.50), one(150.05, 149.55, "green")
    assert in_control(up, prev, "USD_JPY") == "buyers"
    assert in_control(up, prev, "USD_JPY", step_pips=6) is None


IC = (0.8360, 0.8349)
INSIDE = (0.8358, 0.8351)
DOWN = (0.8350, 0.8340, "red")  # sellers: lower high and lower low by 8+ pips


def test_window_after_the_ic():
    cs = candles([IC] + [INSIDE] * 4 + [DOWN, INSIDE])
    assert congestion_after(cs, cs[0], "EUR_GBP", "short") == 4


def test_short_windows_count_as_0():
    cs = candles([IC] + [INSIDE] * 2 + [DOWN, INSIDE])
    assert congestion_after(cs, cs[0], "EUR_GBP", "short") == 0
    # sellers in control straight after the IC
    cs = candles([IC, DOWN] + [INSIDE] * 5)
    assert congestion_after(cs, cs[0], "EUR_GBP", "short") == 0
    # 3 candles are enough
    cs = candles([IC] + [INSIDE] * 3 + [DOWN, INSIDE])
    assert congestion_after(cs, cs[0], "EUR_GBP", "short") == 3
    # unless the minimum is raised
    assert congestion_after(cs, cs[0], "EUR_GBP", "short",
                            CongestionParams(min_candles=4)) == 0


UP = (0.8368, 0.8358, "green")  # buyers: higher high and higher low than INSIDE
UP_INSIDE = (0.8366, 0.8360)   # inside UP
DOWN_INSIDE = (0.8348, 0.8342)  # inside DOWN


def test_candles_against_the_trade_are_congestion():
    # for a short, buyers in control is a move against the trade: part of
    # the window, which only sellers end
    cs = candles([IC, INSIDE, UP, UP_INSIDE, UP_INSIDE, DOWN, INSIDE])
    assert congestion_after(cs, cs[0], "EUR_GBP", "short") == 4
    # for a long, buyers end the window: UP is the 2nd candle, so only 1
    # candle of congestion, too few
    assert congestion_after(cs, cs[0], "EUR_GBP", "long") == 0
    # and sellers (DOWN) are part of a long's window
    cs = candles([IC, INSIDE, INSIDE, DOWN, DOWN_INSIDE, DOWN_INSIDE, UP, INSIDE])
    assert congestion_after(cs, cs[0], "EUR_GBP", "long") == 5


def test_candles_closing_against_their_step_are_congestion():
    # lower highs and lows, but closing up: the trade's sellers aren't in
    # control of a short
    DOWN_GREEN = (0.8350, 0.8340, "green")
    cs = candles([IC, DOWN_GREEN, (0.8342, 0.8332, "green"), (0.8335, 0.8325, "green"),
                  (0.8328, 0.8318, "green"), (0.8320, 0.8310, "red"), INSIDE])
    assert congestion_after(cs, cs[0], "EUR_GBP", "short") == 4


def test_a_dip_inside_the_range_belongs_to_the_window():
    # a red candle 4 pips lower in its high and 7 in its low than INSIDE
    # (sellers in control), but closing at 0.8350, less than 5 pips below
    # the bodies so far (the IC and INSIDE are dojis at 0.83545): the window
    # goes on until BREAK closes well below
    DIP = (0.8354, 0.8354, 0.8344, 0.8350)
    # closes at 0.8332, 18 pips below the lowest body (the DIP's close)
    BREAK = (0.8352, 0.8352, 0.8330, 0.8332)
    cs = candles([IC, INSIDE, DIP, INSIDE, INSIDE, BREAK, INSIDE])
    assert in_control(cs[2], cs[1], "EUR_GBP") == "sellers"
    assert congestion_after(cs, cs[0], "EUR_GBP", "short") == 4
    # for a long, a green candle closing less than 5 pips above the bodies
    RISE = (0.8356, 0.8365, 0.8355, 0.8359)
    # closes at 0.8378, 19 pips above the highest body (RISE's close)
    BREAK_UP = (0.8356, 0.8380, 0.8355, 0.8378)
    cs = candles([IC, INSIDE, RISE, INSIDE, INSIDE, BREAK_UP, INSIDE])
    assert in_control(cs[2], cs[1], "EUR_GBP") == "buyers"
    assert congestion_after(cs, cs[0], "EUR_GBP", "long") == 4


def test_breakouts_must_close_more_than_breakout_pips_out():
    # sellers in control, closing 3 pips below the bodies so far (dojis at
    # 0.83545): too little to break out, so the window runs on
    NEAR = (0.8353, 0.8353, 0.8344, 0.83515)
    cs = candles([IC, INSIDE, INSIDE, INSIDE, INSIDE, NEAR] + [(0.8350, 0.8345)] * 3)
    assert in_control(cs[5], cs[4], "EUR_GBP") == "sellers"
    assert congestion_after(cs, cs[0], "EUR_GBP", "short") is None
    # with no margin, it breaks out
    assert congestion_after(cs, cs[0], "EUR_GBP", "short",
                            CongestionParams(breakout_pips=0)) == 4
    # with a 2-pip margin too
    assert congestion_after(cs, cs[0], "EUR_GBP", "short",
                            CongestionParams(breakout_pips=2)) == 4


def test_the_range_is_made_of_bodies_not_wicks():
    # a slow climb in a long: each green candle has buyers in control and
    # closes 3 pips above the previous wick, but 6 pips or more above the
    # bodies so far: the 1st breaks out
    cs = candles([(0.8350, 0.8360, 0.8345, 0.8352),     # IC, body up to 0.8352
                  (0.8352, 0.8364, 0.8350, 0.8363),     # closes 11 above it
                  (0.8363, 0.8370, 0.8360, 0.8368)])
    assert congestion_after(cs, cs[0], "EUR_GBP", "long") == 0
    # measured from the wicks (the IC's high, 0.8360) it closes only 3 pips
    # above, and would have been a dip


def test_window_stops_when_the_trade_ends():
    cs = candles([IC] + [INSIDE] * 6 + [DOWN])
    # the trade ended in the 5th candle after the IC: the window stops with it
    assert congestion_after(cs, cs[0], "EUR_GBP", "short", end=cs[5].time) == 5
    # in the 3rd: just enough; in the 2nd, or even the 1st: too short
    assert congestion_after(cs, cs[0], "EUR_GBP", "short", end=cs[3].time) == 3
    assert congestion_after(cs, cs[0], "EUR_GBP", "short", end=cs[2].time) == 0
    assert congestion_after(cs, cs[0], "EUR_GBP", "short",
                            end=cs[1].time + dt.timedelta(hours=3)) == 0
    # after the window: no difference
    assert congestion_after(cs, cs[0], "EUR_GBP", "short",
                            end=cs[-1].time + H8) == 6
    # a window still running at the last candle, but the trade ended in it
    cs = candles([IC] + [INSIDE] * 6)
    assert congestion_after(cs, cs[0], "EUR_GBP", "short", end=cs[4].time) == 4


def test_window_still_running():
    cs = candles([IC] + [INSIDE] * 6)
    assert congestion_after(cs, cs[0], "EUR_GBP", "short") is None
    # nothing after the IC yet
    assert congestion_after(cs[:1], cs[0], "EUR_GBP", "short") is None


def test_candles_before_the_ic_are_ignored():
    cs = candles([DOWN, (0.8370, 0.8360), IC] + [INSIDE] * 4 + [DOWN])
    assert congestion_after(cs, cs[2], "EUR_GBP", "short") == 4


def test_invalid_type():
    cs = candles([IC, INSIDE])
    with pytest.raises(ValueError, match="type"):
        congestion_after(cs, cs[0], "EUR_GBP", "sideways")


def test_ic_must_be_one_of_the_candles():
    cs = candles([IC, INSIDE])
    other = Candle(time=(T0 - H8).isoformat(), o=0.835, h=0.836, l=0.834, c=0.835)
    with pytest.raises(ValueError, match="IC"):
        congestion_after(cs, other, "EUR_GBP", "short")
