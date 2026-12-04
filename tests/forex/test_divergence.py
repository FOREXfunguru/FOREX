import datetime as dt

import pytest

from forex.candle import Candle
from forex.divergence import DivergenceParams, detect_divergence

T0 = dt.datetime(2026, 3, 2, 5)     # H8 bars from here
H8 = dt.timedelta(hours=8)


def bars(rows):
    """H8 candles from (high, low, rsi) rows"""
    out = []
    for i, (h, l, rsi) in enumerate(rows):
        c = Candle(time=(T0 + H8 * i).isoformat(), o=l, h=h, c=h, l=l)
        c.rsi = rsi
        out.append(c)
    return out


def start_after(candles, n=1):
    """A start inside the bar n bars after the last one"""
    return candles[-1].time + H8 * n + dt.timedelta(minutes=30)


FLAT = (0.7000, 0.6990, 50)


def short_setup(cur_high, cur_rsi, prev_high=0.7100, prev_rsi=70):
    """A swing high at bar 10, then a current high in the last bars"""
    rows = [FLAT] * 7 + [(0.7050, 0.7040, 60), (0.7070, 0.7060, 65),
                         (0.7085, 0.7075, 68), (prev_high, 0.7090, prev_rsi),
                         (0.7080, 0.7070, 64), (0.7060, 0.7050, 58),
                         (0.7040, 0.7030, 52)]
    rows += [FLAT] * 6 + [(0.7060, 0.7050, 56), (cur_high, 0.7080, cur_rsi),
                          (0.7070, 0.7060, 55)]
    return bars(rows)


# fixed settings for these tests, independent of the defaults
P = DivergenceParams(lookback=60, pivot_width=3, current_bars=5, min_gap=5,
                     rsi_margin=2.0, price_tolerance_pips=5, rsi_window=0,
                     previous="recent")


def run(candles, type="short", params=P, n=1):
    return detect_divergence(candles, start_after(candles, n), type, "AUD_USD",
                             "H8", params)


def test_bearish_divergence():
    r = run(short_setup(cur_high=0.7110, cur_rsi=62))
    assert r.divergence and r.reason == "divergence"
    assert (r.previous.price, r.previous.rsi) == (0.71, 70)
    assert (r.current.price, r.current.rsi) == (0.711, 62)
    assert r.previous.time == T0 + H8 * 10


def test_no_divergence_when_rsi_also_higher():
    r = run(short_setup(cur_high=0.7110, cur_rsi=72))
    assert not r.divergence and r.reason == "RSI didn't make a lower high"


def test_double_top_within_tolerance():
    # 3 pips under the previous high: still a "higher high" with 5 pips
    assert run(short_setup(cur_high=0.7097, cur_rsi=62)).divergence
    r = run(short_setup(cur_high=0.7090, cur_rsi=62))
    assert not r.divergence and r.reason == "price didn't make a higher high"


def test_rsi_margin():
    # 1 point lower is within the margin of 2
    assert not run(short_setup(cur_high=0.7110, cur_rsi=69)).divergence
    assert run(short_setup(cur_high=0.7110, cur_rsi=67.5)).divergence


def test_bullish_divergence():
    # mirror the short setup: lows instead of highs
    mirror = [(2 * 0.7 - c.l, 2 * 0.7 - c.h, 100 - c.rsi)
              for c in short_setup(cur_high=0.7110, cur_rsi=62)]
    r = run(bars(mirror), type="long")
    assert r.divergence
    assert r.current.price == pytest.approx(0.689) and r.current.rsi == 38


def test_the_bar_containing_the_start_is_not_used():
    candles = short_setup(cur_high=0.7110, cur_rsi=62)
    # a start inside the last bar: that bar hasn't closed, so the current
    # swing comes from the bars before it
    r = detect_divergence(candles, candles[-1].time + dt.timedelta(hours=2),
                          "short", "AUD_USD", "H8", P)
    assert r.current.time == candles[-2].time
    with_it = DivergenceParams(**{**P.__dict__, "include_start_bar": True})
    r = detect_divergence(candles, candles[-1].time + dt.timedelta(hours=2),
                          "short", "AUD_USD", "H8", with_it)
    assert r.current.time == candles[-2].time   # still the highest of them


def test_recent_or_prominent_previous_swing():
    # two pivots: a high one at bar 4 and a lower, more recent one at bar 14
    rows = [FLAT] * 1 + [(0.7050, 0.7040, 60), (0.7080, 0.7070, 64),
                         (0.7090, 0.7080, 66), (0.7150, 0.7140, 75),
                         (0.7090, 0.7080, 66), (0.7060, 0.7050, 60),
                         (0.7040, 0.7030, 55), FLAT, FLAT,
                         (0.7040, 0.7030, 55), (0.7060, 0.7050, 58),
                         (0.7080, 0.7070, 61), (0.7090, 0.7080, 63),
                         (0.7110, 0.7100, 72), (0.7090, 0.7080, 62),
                         (0.7060, 0.7050, 57), (0.7040, 0.7030, 53)]
    rows += [FLAT] * 5 + [(0.7120, 0.7100, 60), (0.7080, 0.7070, 55)]
    candles = bars(rows)
    recent = run(candles)
    assert recent.previous.price == 0.711 and recent.divergence
    prominent = run(candles, params=DivergenceParams(
        **{**P.__dict__, "previous": "prominent"}))
    assert prominent.previous.price == 0.715
    assert not prominent.divergence
    assert prominent.reason == "price didn't make a higher high"
    # the higher pivot has RSI 75, the recent one 72: strongest is the first
    strongest = run(candles, params=DivergenceParams(
        **{**P.__dict__, "previous": "strongest"}))
    assert strongest.previous.price == 0.715 and strongest.previous.rsi == 75


def test_strongest_previous_swing_by_rsi_not_price():
    # an older, higher pivot with RSI 71 and a lower one with RSI 79:
    # strongest takes the RSI peak
    rows = [FLAT] * 1 + [(0.7050, 0.7040, 60), (0.7080, 0.7070, 64),
                         (0.7150, 0.7140, 71), (0.7090, 0.7080, 66),
                         (0.7060, 0.7050, 60), FLAT, FLAT,
                         (0.7060, 0.7050, 58), (0.7090, 0.7080, 63),
                         (0.7130, 0.7120, 79), (0.7090, 0.7080, 62),
                         (0.7060, 0.7050, 57)]
    rows += [FLAT] * 5 + [(0.7140, 0.7130, 72), (0.7080, 0.7070, 55)]
    candles = bars(rows)
    params = {**P.__dict__, "rsi_margin": 0}
    r = run(candles, params=DivergenceParams(**{**params, "previous": "strongest"}))
    assert (r.previous.price, r.previous.rsi) == (0.713, 79) and r.divergence
    r = run(candles, params=DivergenceParams(**{**params, "previous": "prominent"}))
    assert r.previous.price == 0.715 and not r.divergence


def test_no_previous_swing():
    r = run(bars([FLAT] * 20))
    assert not r.divergence and r.reason == "no previous swing"


def test_invalid_settings():
    with pytest.raises(ValueError, match="previous"):
        DivergenceParams(previous="biggest")
    with pytest.raises(ValueError, match="type"):
        run(short_setup(cur_high=0.7110, cur_rsi=62), type="sideways")


def test_previous_swing_must_be_overbought():
    # previous swing RSI 72: overbought, so it's compared
    assert run(short_setup(cur_high=0.7110, cur_rsi=62, prev_rsi=72)).divergence
    # exactly 70 counts as overbought
    assert run(short_setup(cur_high=0.7110, cur_rsi=62, prev_rsi=70)).divergence
    # previous swing RSI 68: not overbought, so it isn't a candidate
    r = run(short_setup(cur_high=0.7110, cur_rsi=62, prev_rsi=68))
    assert not r.divergence
    assert r.reason == "no overbought (RSI >= 70) previous swing"
    # the current swing's RSI isn't restricted: 62 is below 70


def test_previous_swing_must_be_oversold():
    def mirror(prev_rsi):
        return bars([(2 * 0.7 - c.l, 2 * 0.7 - c.h, 100 - c.rsi)
                     for c in short_setup(cur_high=0.7110, cur_rsi=62, prev_rsi=prev_rsi)])
    assert run(mirror(72), type="long").divergence          # previous RSI 28
    r = run(mirror(68), type="long")                         # previous RSI 32
    assert not r.divergence
    assert r.reason == "no oversold (RSI <= 30) previous swing"


def test_defaults():
    """The settings that best matched hand-made labels on 88 H8 trades"""
    d = DivergenceParams()
    assert (d.lookback, d.pivot_width, d.current_bars, d.rsi_margin,
            d.rsi_window, d.previous) == (150, 2, 8, 0.0, 1, "strongest")
    assert (d.tolerance_pips("H8"), d.tolerance_pips("D")) == (20.0, 40.0)


def test_tolerance_by_timeframe():
    d = DivergenceParams()
    assert d.tolerance_pips("H4") == 20.0                 # not listed: default
    assert DivergenceParams(price_tolerance_pips=5).tolerance_pips("D") == 5
    assert DivergenceParams(
        tolerance_by_timeframe={"H8": 3}).tolerance_pips("H8") == 3
    # used by detect_divergence: 8 pips under the previous high
    candles = short_setup(cur_high=0.7092, cur_rsi=62)
    common = {**P.__dict__, "price_tolerance_pips": None}
    assert run(candles, params=DivergenceParams(
        **{**common, "tolerance_by_timeframe": {"H8": 10}})).divergence
    assert not run(candles, params=DivergenceParams(
        **{**common, "tolerance_by_timeframe": {"H8": 5}})).divergence


def test_canonical_divergence_is_strict():
    canonical = DivergenceParams(**{**P.__dict__, "price_tolerance_pips": 0,
                                    "rsi_margin": 0})
    # a higher high with a lower RSI
    assert run(short_setup(cur_high=0.7101, cur_rsi=69), params=canonical).divergence
    # an exact double top isn't a higher high
    r = run(short_setup(cur_high=0.7100, cur_rsi=62), params=canonical)
    assert not r.divergence and r.reason == "price didn't make a higher high"
    # an equal RSI isn't a lower high
    r = run(short_setup(cur_high=0.7110, cur_rsi=70), params=canonical)
    assert not r.divergence and r.reason == "RSI didn't make a lower high"
