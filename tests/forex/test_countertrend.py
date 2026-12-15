import pytest

from forex.countertrend import CountertrendParams, is_countertrend


@pytest.mark.parametrize("days,trend,div,div_d,expected", [
    (400, 100, "Y", "N", True),         # all three signs
    (400, 100, "N", "Y", True),         # a divergence on the daily chart
    (100, 100, "Y", "Y", False),        # the level broke 100 days before
    (400, 45, "Y", "Y", False),         # a short trend
    (400, 100, "N", "N", False),        # no divergence
    (150, 50, "Y", "N", True),          # the limits count
    (None, 100, "Y", "Y", None),        # no SR
    (400, None, "Y", "Y", None),
    (400, 100, None, "N", None),        # no divergence found, one unknown
    (400, 100, None, "Y", True),
    (100, 100, None, None, False),      # too recent a break anyway
])
def test_is_countertrend(days, trend, div, div_d, expected):
    assert is_countertrend(days, trend, div, div_d) is expected


def test_settings():
    p = CountertrendParams(min_days=50, min_trend=0, divergence=False)
    assert is_countertrend(60, 1, "N", "N", p) is True
    assert is_countertrend(40, 1, "Y", "Y", p) is False


@pytest.mark.parametrize("kwargs", [{"min_days": -1}, {"min_trend": -1}])
def test_bad_settings(kwargs):
    with pytest.raises(ValueError):
        CountertrendParams(**kwargs)
