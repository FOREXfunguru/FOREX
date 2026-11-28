'''
@date: 22/11/2020
@author: Ernesto Lowy
@email: ernestolowy@gmail.com
'''
import pytest

from forex.candle import Candle

candle_feats = [
    ("2023-11-14T10:00:00", 0.87106, 0.87309, 0.87000, 0.87003),
    ("2018-11-14T14:00:00", 0.87003, 0.87104, 0.86890, 0.87035),
    ("2018-11-03T13:00:00", 0.86979, 0.87016, 0.86690, 0.86730)
]


@pytest.fixture
def CandleFactory():
    """Candle object factory"""
    candle_list = []
    for feats in candle_feats:
        candle_dict = {
              "time": feats[0],
              "o": feats[1],
              "h": feats[2],
              "l": feats[3],
              "c": feats[4]}
        candle_list.append(Candle(**candle_dict))
    return candle_list


@pytest.mark.parametrize("colour, perc_body", [
    (["red", "green", "red"], [33.33, 14.95, 76.38])
])
def test_check_candle_feats(CandleFactory, colour, perc_body):
    """Check that candle has the right attributes"""
    for ix in range(len(CandleFactory)):
        assert CandleFactory[ix].colour == colour[ix]
        assert CandleFactory[ix].perc_body == perc_body[ix]


@pytest.mark.parametrize("indecision_candle", [
    ([False, False, False])
])
def test_indecision_c(CandleFactory, indecision_candle):
    """Test function to check if a certain Candle has the
    typical indecission pattern"""

    for ix in range(len(CandleFactory)):
        assert CandleFactory[ix].indecision_c() is indecision_candle[ix]


@pytest.mark.parametrize("height", [
    ([30.9, 21.4, 32.6])
])
def test_height(CandleFactory, height):

    for ix in range(len(CandleFactory)):
        assert CandleFactory[ix].height(pair="EUR_GBP") == height[ix]


@pytest.mark.parametrize("middle_pts", [
    ([0.87155, 0.86997, 0.86853])
])
def test_middle_point(CandleFactory, middle_pts):
    """Test for the middle_point function"""
    for ix in range(len(CandleFactory)):
        assert CandleFactory[ix].middle_point() == middle_pts[ix]


def test_candles_are_equal_when_times_match():
    a = Candle(time="2019-06-03T21:00:00", o=1, h=2, c=1.5, l=0.5)
    b = Candle(time="2019-06-03T21:00:00", o=9, h=9, c=9, l=9)
    c = Candle(time="2019-06-04T21:00:00", o=1, h=2, c=1.5, l=0.5)
    assert a == b
    assert a != c
    assert a != "2019-06-03T21:00:00"
    assert len({a, b, c}) == 2


@pytest.mark.parametrize("o,c,ic_perc,expected", [
    (1.0000, 1.0001, 20, True),    # body is 1% of the range
    (1.0000, 1.0050, 20, False),   # body is 50% of the range
])
def test_indecision_c(o, c, ic_perc, expected):
    candle = Candle(time="2019-06-03T21:00:00", o=o, h=1.0060, c=c, l=0.9960)
    assert candle.indecision_c(ic_perc=ic_perc) is expected


def test_height_and_middle_point():
    candle = Candle(time="2019-06-03T21:00:00", o=0.70504, h=0.70546,
                    c=0.69854, l=0.69819)
    assert candle.height(pair="AUD_USD") == pytest.approx(72.7)
    assert candle.middle_point() == pytest.approx(0.70182)
