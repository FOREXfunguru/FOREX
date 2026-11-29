import pytest
import datetime

from forex.utils import calculate_profit, is_even_hour

prices = [((0.69200, 0.68750), "short", "AUD_USD", -45),
          ((0.69200, 0.68750), "long", "AUD_USD", 45),
          ((155.770, 158.245), "long", "EUR_JPY", -247.5),
          ((155.770, 158.245), "short", "EUR_JPY", 247.5)]


@pytest.mark.parametrize("bi_price,type,pair,expected", prices)
def test_calc_profit(bi_price, type, pair, expected):
    """Test function 'calc_profit'"""
    assert expected == calculate_profit(prices=bi_price, type=type, pair=pair)


datetimes = [(datetime.datetime(2015, 2, 28, 22, 0, 0), True),
             (datetime.datetime(2015, 5, 28, 9, 0, 0), False)]


@pytest.mark.parametrize("datetime,expected", datetimes)
def test_is_even_hour(datetime, expected):
    res = is_even_hour(datetime)
    assert res == expected, "Non-correct time info"


# Pip arithmetic: JPY pairs are quoted with 2 decimals, others with 4

from forex.utils import (add_pips2price, calculate_pips, is_week_day,
                         load_config_yaml_file, periodToDelta,
                         substract_pips2price, try_parsing_date)


@pytest.mark.parametrize("pair,price_diff,pips", [
    ("AUD_USD", 0.0025, "25.0"),
    ("USD_JPY", 0.25, "25.0"),
    ("EUR_JPY", 1.5, "150.0"),
])
def test_calculate_pips(pair, price_diff, pips):
    assert calculate_pips(pair, price_diff) == pips


@pytest.mark.parametrize("pair,price,pips,added,subtracted", [
    ("AUD_USD", 0.70000, 25, 0.7025, 0.6975),
    ("USD_JPY", 110.000, 25, 110.25, 109.75),
    # prices are rounded to the pair's precision first
    ("AUD_USD", 0.700049, 10, 0.7010, 0.6990),
])
def test_add_and_substract_pips(pair, price, pips, added, subtracted):
    assert add_pips2price(pair, price, pips) == pytest.approx(added)
    assert substract_pips2price(pair, price, pips) == pytest.approx(subtracted)


@pytest.mark.parametrize("value", [
    "2019-06-03T21:00:00",
    "2019-06-03 21:00:00",
    "03/06/2019 21:00:00",
    datetime.datetime(2019, 6, 3, 21, 0),
])
def test_try_parsing_date(value):
    assert try_parsing_date(value) == datetime.datetime(2019, 6, 3, 21, 0)


def test_try_parsing_date_rejects_unknown_format():
    with pytest.raises(ValueError, match="no valid date format"):
        try_parsing_date("June 3rd 2019")


@pytest.mark.parametrize("ncandles,timeframe,hours", [
    (1, "D", 24),
    (3, "D", 72),
    (2, "H8", 16),
    (5, "H1", 5),
])
def test_periodToDelta(ncandles, timeframe, hours):
    assert periodToDelta(ncandles, timeframe) == datetime.timedelta(hours=hours)


def test_periodToDelta_rejects_multi_day_timeframe():
    with pytest.raises(Exception, match="not valid"):
        periodToDelta(1, "2D")


@pytest.mark.parametrize("d,expected", [
    (datetime.datetime(2019, 6, 3), True),    # Monday
    (datetime.datetime(2019, 6, 7), True),    # Friday
    (datetime.datetime(2019, 6, 8), False),   # Saturday
    (datetime.datetime(2019, 6, 9), False),   # Sunday
])
def test_is_week_day(d, expected):
    assert is_week_day(d) is expected


def test_load_config_yaml_file(tmp_path):
    f = tmp_path / "levels.yaml"
    f.write_text("AUD_USD:\n  - 0.69185\n  - 0.71600\n")
    assert load_config_yaml_file(str(f)) == {"AUD_USD": [0.69185, 0.716]}


# Pip sizes as OANDA defines them, not just "JPY or not"

from forex.utils import pip_location, pip_size


@pytest.mark.parametrize("pair,location", [
    ("AUD_USD", -4), ("EUR_GBP", -4), ("USD_SGD", -4), ("ZAR_JPY", -2),
    ("USD_JPY", -2), ("EUR_JPY", -2),
    # exceptions to "0.01 for JPY pairs, 0.0001 otherwise"
    ("USD_THB", -2), ("USD_HUF", -2), ("EUR_HUF", -2), ("HKD_JPY", -4),
    ("XAU_USD", -2), ("XAG_USD", -4), ("XAU_JPY", 1),
])
def test_pip_location(pair, location):
    assert pip_location(pair) == location
    assert pip_size(pair) == pytest.approx(10.0 ** location)


def test_pip_location_needs_a_pair():
    with pytest.raises(ValueError):
        pip_location("AUDUSD")


@pytest.mark.parametrize("pair,price_diff,pips", [
    ("USD_THB", 0.62, "62.0"),       # was 6200.0: THB was taken as 0.0001
    ("USD_HUF", 1.5, "150.0"),
    ("HKD_JPY", 0.0025, "25.0"),     # was 0.2: HKD_JPY was taken as 0.01
    ("XAU_USD", 12.5, "1250.0"),
])
def test_calculate_pips_other_pip_sizes(pair, price_diff, pips):
    assert calculate_pips(pair, price_diff) == pips


def test_thb_prices_and_profit():
    assert add_pips2price("USD_THB", 31.07, 25) == pytest.approx(31.32)
    assert substract_pips2price("USD_THB", 31.07, 25) == pytest.approx(30.82)
    # the USD_THB trades from the journal: 62, 51 and 31 pips, not thousands
    assert calculate_profit(prices=(31.69, 31.07), type="long", pair="USD_THB") == 62.0
    assert calculate_profit(prices=(32.252, 32.763), type="short", pair="USD_THB") == pytest.approx(51.1)
    assert calculate_profit(prices=(33.441, 33.748), type="short", pair="USD_THB") == pytest.approx(30.7)
