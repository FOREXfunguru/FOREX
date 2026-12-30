import datetime as dt

import pytest

from forex.candle import Candle
from forex.pullback import PullbackParams, find_pullback, is_pullback
from forex.trend import TrendParams

T0 = dt.datetime(2026, 1, 5, 5)
H8 = dt.timedelta(hours=8)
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
    """Candles opening at their close, 10 pips high: the ATR is 10 pips, and
    the bodies are the closes"""
    return [Candle(time=(T0 + H8 * i).isoformat(), o=c, h=round(c + 5 * PIP, 5),
                   l=round(c - 5 * PIP, 5), c=c) for i, c in enumerate(closes)]


# Down from 0.7000 to 0.6700 in 30 candles, then a staircase up: 60 pips up,
# 20 down, five times, then up to 0.6960. The dips are on a line rising 5
# pips a candle from the 0.6700 low; the pullback from the top meets it at
# 0.6940, two candles later
START = 30
STAIRS = walk(0.7000, 0.6700, 0.6760, 0.6740, 0.6800, 0.6780, 0.6840, 0.6820,
              0.6880, 0.6860, 0.6920, 0.6900, 0.6960, 0.6940)
TOP = 76
LAST_DIP = 70
# where the line is at the trade's start, the candle after the last one
LINE = 0.6700 + 0.0005 * (len(STAIRS) - START)


def long(closes, sr, **kwargs):
    return find_pullback(candles(closes), sr, "long",
                         PullbackParams(**kwargs) if kwargs else None)


def test_a_pullback_to_the_trend_line():
    p = long(STAIRS, 0.6945)
    assert p.start.time == T0 + H8 * START and p.start.l == pytest.approx(0.6695)
    assert p.top.time == T0 + H8 * TOP and p.top.h == pytest.approx(0.6965)
    # from the low to the trade's start, the low counted
    assert p.length == len(STAIRS) - START == 49
    # 20 of the 270 pips from the low to the top given back
    assert p.retracement == pytest.approx(20 / 270)
    line = p.line
    # through the low's body and the last dip's, the five dips on it
    assert (line.first.time, line.second.time) == (T0 + H8 * START,
                                                   T0 + H8 * LAST_DIP)
    assert (line.first_price, line.second_price) == (0.6700, 0.6900)
    assert line.price == pytest.approx(LINE) == pytest.approx(0.69450)
    assert line.breaks == 0
    assert line.distance == pytest.approx(0, abs=1e-6) and line.on_line
    assert is_pullback(p.retracement, line.breaks, "N", "N")


def test_the_sr_away_from_the_line():
    # 0.6960, 1.5 ATRs above the line: on the trend's side, but off it
    line = long(STAIRS, 0.6960).line
    assert line.distance == pytest.approx(1.5)
    assert not line.on_line
    assert long(STAIRS, 0.6960, on_line_atr=2).line.on_line


def test_a_deep_pullback_breaks_the_line():
    # on down to 0.6850, 90 pips below the line by then: 9 closes more
    # than a quarter of an ATR below it
    closes = STAIRS + walk(0.6940, 0.6850)[1:]
    p = long(closes, 0.6850)
    assert p.retracement == pytest.approx(115 / 270)
    assert p.line.breaks == 9
    assert p.line.distance < 0
    assert not is_pullback(p.retracement, p.line.breaks, "N", "N")
    # the same pullback with more allowed
    assert is_pullback(p.retracement, p.line.breaks, "N", "N",
                       PullbackParams(max_retrace=0.5, max_breaks=9))


def test_a_short_is_the_mirror_image():
    mirrored = [round(1.4 - c, 5) for c in STAIRS]
    p = find_pullback(candles(mirrored), round(1.4 - 0.6945, 5), "short")
    assert p.start.time == T0 + H8 * START and p.start.h == pytest.approx(0.7305)
    assert p.top.time == T0 + H8 * TOP
    assert p.retracement == pytest.approx(20 / 270)
    # through the tops of the bodies
    assert (p.line.first_price, p.line.second_price) == (0.7300, 0.7100)
    assert p.line.price == pytest.approx(1.4 - LINE)
    assert p.line.on_line and p.line.breaks == 0


def test_no_rising_line():
    # still falling: the trend, from the last low, has no line yet
    p = long(walk(0.7000, 0.6700), 0.6700)
    assert p.length == 1 and p.line is None
    assert is_pullback(p.retracement, None, "N", "N") is False


def test_the_top_is_after_the_start_candle():
    # down to 0.6700, then a candle from 0.6690 to 0.6990, which closes at
    # 0.6980: the rise starts at its low, but which of its low and high came
    # first can't be told, so the top is looked for from the next candle.
    # The price climbs on from 0.6900 to 0.6960, then pulls back to 0.6940
    spike = Candle(time=(T0 + H8 * START).isoformat(), o=0.6700, h=0.6990,
                   l=0.6690, c=0.6980)
    before = candles(walk(0.7000, 0.6700))[:START]
    after = candles(walk(0.6900, 0.6960, 0.6940))
    for i, c in enumerate(after):
        c.time = T0 + H8 * (START + 1 + i)
    p = find_pullback(before + [spike] + after, 0.6945, "long")
    assert p.start.time == T0 + H8 * START and p.start.l == 0.6690
    # the top is 0.6965, six candles after the spike, not the spike's 0.6990
    assert p.top.time == T0 + H8 * (START + 7) and p.top.h == pytest.approx(0.6965)
    assert p.retracement == pytest.approx(20 / 275)
    assert p.line is not None
    # a short, with a candle down from 0.7310 to 0.7010: the mirror image
    mirrored = [Candle(time=c.time.isoformat(), o=round(1.4 - c.o, 5),
                       h=round(1.4 - c.l, 5), l=round(1.4 - c.h, 5),
                       c=round(1.4 - c.c, 5)) for c in before + [spike] + after]
    p = find_pullback(mirrored, round(1.4 - 0.6945, 5), "short")
    assert p.top.time == T0 + H8 * (START + 7) and p.top.l == pytest.approx(0.7035)
    assert p.retracement == pytest.approx(20 / 275)


def test_the_trend_settings():
    # with swings of 2 ATRs, the 30-pip dips (with the wicks) are swing lows
    # that gave back too little to start the trend again: the same start
    p = find_pullback(candles(STAIRS), 0.6945, "long",
                      trend=TrendParams(swing_atr=2))
    assert p.start.time == T0 + H8 * START
    # unless every pullback starts it again: then the last dip does
    p = find_pullback(candles(STAIRS), 0.6945, "long",
                      trend=TrendParams(swing_atr=2, max_retrace=0))
    assert p.start.time == T0 + H8 * LAST_DIP


def test_no_candles_or_bad_type():
    assert find_pullback([], 0.6945, "long") is None
    with pytest.raises(ValueError, match="type must be"):
        find_pullback(candles(STAIRS), 0.6945, "sideways")


@pytest.mark.parametrize("retracement,breaks,div,div_d,expected", [
    (0.2, 0, "N", "N", True),
    (0.35, 5, "N", "N", True),          # at the limits
    (0.36, 0, "N", "N", False),         # gave back too much
    (0.2, 6, "N", "N", False),          # broke the line too often
    (None, 0, "N", "N", False),         # no move
    (0.2, None, "N", "N", False),       # no line
    (0.2, 0, "Y", "N", False),          # a divergence: the trend is ending
    (0.2, 0, "N", "Y", False),
    (0.2, 0, "Y", None, False),
    (0.2, 0, None, "N", None),          # can't tell
    (0.5, 0, None, None, False),        # not a pullback either way
])
def test_is_pullback(retracement, breaks, div, div_d, expected):
    assert is_pullback(retracement, breaks, div, div_d) is expected


def test_divergence_not_needed():
    p = PullbackParams(no_divergence=False)
    assert is_pullback(0.2, 0, "Y", None, p) is True


@pytest.mark.parametrize("kwargs", [{"line_atr": -1}, {"on_line_atr": -1},
                                    {"max_retrace": -0.1}, {"max_breaks": -1}])
def test_bad_settings(kwargs):
    with pytest.raises(ValueError):
        PullbackParams(**kwargs)
