import pytest

from forex.range_setup import RangeParams, is_range

# A range long: 4 bounces off a support last broken 100 days before, a fall
# of 20 candles into it, and a rise before that whose line broke 30 times,
# 70% of it given back
RANGE = dict(bounces=4, days_since_break=100, trend_length=20,
             retracement=0.7, line_breaks=30)


@pytest.mark.parametrize("changes,expected", [
    ({}, True),
    ({"bounces": 2}, False),            # too few bounces
    ({"bounces": 3}, True),             # the limits count
    ({"retracement": 0.35}, False),     # a pullback's: little given back
    ({"retracement": 0.36}, True),
    ({"line_breaks": 10}, False),       # the line held
    ({"line_breaks": 11}, True),
    ({"trend_length": 50}, False),      # a long trend into the level
    ({"trend_length": 49}, True),
    ({"days_since_break": 365}, False),  # a level held a year
    ({"days_since_break": 10000}, False),  # never broken
    ({"days_since_break": 0}, True),
    ({"retracement": None}, False),     # no trend the trade goes with
    ({"line_breaks": None}, False),     # no line for it
    # a fast return to the level: the line barely broke, but nearly all the
    # rise was given back
    ({"line_breaks": 2, "retracement": 0.95}, True),
    ({"line_breaks": 2, "retracement": 0.94}, False),
    ({"line_breaks": None, "retracement": 0.97}, True),
    ({"bounces": None}, None),          # no SR, or too few candles
    ({"days_since_break": None}, None),
    ({"trend_length": None}, None),
])
def test_is_range(changes, expected):
    assert is_range(**{**RANGE, **changes}) is expected


def test_divergence_is_ignored_by_default():
    assert is_range(**RANGE, divergence="Y", divergence_D="Y") is True


@pytest.mark.parametrize("div,div_d,expected", [
    ("N", "N", True),
    ("Y", "N", False),                  # a divergence on the trade's timeframe
    ("N", "Y", False),                  # or on the daily chart
    (None, "N", None),                  # none found, one unknown
    (None, "Y", False),
])
def test_no_divergence(div, div_d, expected):
    p = RangeParams(no_divergence=True)
    assert is_range(**RANGE, divergence=div, divergence_D=div_d,
                    params=p) is expected
    # too few bounces: not a range whatever the divergence
    assert is_range(**{**RANGE, "bounces": 2}, divergence=div,
                    divergence_D=div_d, params=p) is False


def test_settings():
    p = RangeParams(min_bounces=1, min_retrace=0, line_breaks=0,
                    max_trend=1000, max_days=20000)
    assert is_range(1, 10000, 200, 0.01, 1, params=p) is True
    assert is_range(0, 10000, 200, 0.01, 1, params=p) is False
    # the line breaks alone: a give-back of more than 1 never ends the trend
    p = RangeParams(ended_retrace=1.01)
    assert is_range(**{**RANGE, "line_breaks": 2, "retracement": 1.0},
                    params=p) is False


@pytest.mark.parametrize("kwargs", [{"min_bounces": -1}, {"min_retrace": -0.1},
                                    {"line_breaks": -1}, {"max_trend": -1},
                                    {"max_days": -1}, {"ended_retrace": -0.1}])
def test_bad_settings(kwargs):
    with pytest.raises(ValueError):
        RangeParams(**kwargs)
