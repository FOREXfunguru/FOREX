import datetime as dt

import pytest

from forex.candle import Candle
from forex.smma import SMMAParams, smma, smma_distance

T0 = dt.datetime(2026, 1, 5, 5)
H8 = dt.timedelta(hours=8)


def candles(closes):
    """H8 candles from their closes"""
    return [Candle(time=(T0 + H8 * i).isoformat(), o=c, h=round(c + 0.0005, 5),
                   l=round(c - 0.0005, 5), c=c) for i, c in enumerate(closes)]


def test_smma_starts_with_the_plain_average():
    # (1 + 2 + 3) / 3, then (2 * 2 + 4) / 3 and (8 / 3 * 2 + 5) / 3
    assert smma([1, 2, 3, 4, 5], 3) == pytest.approx(
        [None, None, 2, 8 / 3, 31 / 9])


def test_smma_with_too_few_values():
    assert smma([1, 2], 3) == [None, None]
    assert smma([], 3) == []


def test_smma_of_length_1_is_the_values():
    assert smma([1, 5, 2], 1) == [1, 5, 2]


def test_smma_of_a_constant():
    assert smma([1.5] * 10, 4)[3:] == pytest.approx([1.5] * 7)


def test_smma_matches_its_recursive_definition():
    # TradingView: alpha * value + (1 - alpha) * previous, alpha = 1 / length
    values = [1.1 + 0.001 * ((i * 7) % 11) for i in range(300)]
    got = smma(values, 200)
    current = sum(values[:200]) / 200
    for v, g in zip(values[200:], got[200:]):
        current = v / 200 + (1 - 1 / 200) * current
        assert g == pytest.approx(current)


# EUR_USD: 200 closes at 1.1000, then 5 at 1.0900. The SMMA is
# (1.1000 * 199 + 1.0900) / 200 = 1.09995 after the first of them, and
# 1.09975 after the fifth: 97.5 pips above the last close.
DOWN = [1.1000] * 200 + [1.0900] * 5


def test_distance_of_an_smma_above_the_price():
    d = smma_distance(candles(DOWN), "long", "EUR_USD")
    assert d.smma == pytest.approx(1.1000 - 0.0100 * (1 - (199 / 200) ** 5))
    assert d.price == 1.0900
    # above the price: the TP side of a long
    assert d.pips == 97.5


def test_a_short_has_its_tp_side_below():
    assert smma_distance(candles(DOWN), "short", "EUR_USD").pips == -97.5
    up = [1.1000] * 200 + [1.1100] * 5
    assert smma_distance(candles(up), "short", "EUR_USD").pips == 97.5


def test_the_pip_size_follows_the_pair():
    jpy = [150.00] * 200 + [149.00] * 5
    assert smma_distance(candles(jpy), "long", "USD_JPY").pips == 97.5


def test_settings():
    d = smma_distance(candles([1.0] * 5 + [1.0003]), "short", "EUR_USD",
                      SMMAParams(length=3, candles=3))
    # (1.0 * 2 + 1.0003) / 3 = 1.0001: 2 pips below the last close
    assert d.pips == 2.0


def test_too_few_candles():
    assert smma_distance(candles([1.1] * 199), "long", "EUR_USD") is None


def test_invalid_type():
    with pytest.raises(ValueError, match="type must be"):
        smma_distance(candles(DOWN), "sideways", "EUR_USD")


@pytest.mark.parametrize("kwargs", [{"length": 0}, {"length": 200, "candles": 199}])
def test_bad_settings(kwargs):
    with pytest.raises(ValueError):
        SMMAParams(**kwargs)
