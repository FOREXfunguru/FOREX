import pytest
import logging

from datetime import datetime, timedelta, timezone
from forex.api.oanda.connect import Connect


@pytest.fixture
def conn_o():
    log = logging.getLogger("connect_o")
    log.debug("Create a Connect object")

    conn = Connect(instrument="AUD_USD", granularity="D")
    return conn


def test_query_s_e(conn_o):
    log = logging.getLogger("test_query_s_e")
    log.debug("Test for 'query' function with a start and end datetimes")
    clO = conn_o.query("2018-11-16T22:00:00", "2018-11-20T22:00:00")
    assert clO.instrument == "AUD_USD"
    assert clO.granularity == "D"
    assert len(clO) == 3
    assert isinstance(clO.times[0], datetime)


def test_query_c(conn_o):
    log = logging.getLogger("test_query_c")
    log.debug("Test for 'query' function with a start and count parameters")
    clO = conn_o.query("2018-11-16T22:00:00", count=1)
    assert clO.instrument == "AUD_USD"
    assert clO.granularity == "D"
    assert len(clO) == 1


@pytest.mark.parametrize(
    "i,g,s,e,l",
    [
        ("GBP_NZD", "D", "2018-11-23T22:00:00", "2019-01-02T22:00:00", 27),
        ("GBP_AUD", "D", "2002-11-23T22:00:00", "2007-01-02T22:00:00", 877),
        ("EUR_NZD", "D", "2002-11-23T22:00:00", "2007-01-02T22:00:00", 881),
        ("AUD_USD", "D", "2015-01-25T22:00:00", "2015-01-26T22:00:00", 2),
        ("AUD_USD", "D", "2018-11-16T22:00:00", "2018-11-20T22:00:00", 3),
        ("AUD_USD", "H12", "2018-11-12T10:00:00", "2018-11-14T10:00:00", 5),
        # End date falling in the daylight savings discrepancy(US/EU) period
        ("AUD_USD", "D", "2018-03-26T22:00:00", "2018-03-29T22:00:00", 4),
        # End date falling in Saturday at 21h
        ("AUD_USD", "D", "2018-05-21T21:00:00", "2018-05-26T21:00:00", 4),
        # Start and End data fall on closed market
        ("AUD_USD", "D", "2018-04-27T21:00:00", "2018-04-28T21:00:00", 0),
        # Start date before the start of historical record
        ("AUD_USD", "H12", "2000-11-21T22:00:00", "2002-06-15T22:00:00", 32),
    ],
)
def test_m_queries(i, g, s, e, l):
    log = logging.getLogger("test_query_ser")
    log.debug(
        "Test for 'query' function with a mix of " "instruments and different datetimes"
    )

    conn = Connect(instrument=i, granularity=g)

    clO = conn.query(start=s, end=e)
    assert len(clO) == l


def test_query_M30():
    log = logging.getLogger("test_query_M30")
    log.debug("Test for 'query' function with granularity M30")

    conn = Connect(instrument="AUD_USD", granularity="M30")

    clO = conn.query(start="2018-05-21T21:00:00", end="2018-05-23T21:00:00")
    assert len(clO) == 97


def test_validate_datetime():
    log = logging.getLogger("test_validate_datetime")
    log.debug("Test for function with wrong datetime format")

    conn = Connect(instrument="AUD_USD", granularity="D")

    with pytest.raises(ValueError):
        conn.validate_datetime("2018-05-23T21")


@pytest.mark.live
def test_query_in_future():
    """Query from a time in the future: OANDA rejects it (HTTP 400) and
    query returns no candles. Depends on today's date, so it runs against
    the real API instead of saved responses."""
    tomorrow = datetime.now(timezone.utc) + timedelta(days=1)
    start = tomorrow.replace(tzinfo=None, microsecond=0).isoformat()

    conn = Connect(instrument="AUD_USD", granularity="D")
    assert conn.query(start, count=1).candles == []


date_data = [
    (datetime(2023, 10, 4, 17, 0), datetime(2023, 10, 4, 17, 0)),
    (datetime(2023, 10, 8, 18, 0), None),
    (datetime(2023, 10, 8, 21, 0), datetime(2023, 10, 8, 21, 0)),
    (datetime(2022, 11, 30, 21, 0), datetime(2022, 11, 30, 22, 0)),
    (datetime(2022, 11, 18, 21, 0), None)
]


@pytest.mark.parametrize("day,expected_datetime", date_data)
def test_fetch_candle(day, expected_datetime):
    conn = Connect(instrument="AUD_USD", granularity="H4")
    candle = conn.fetch_candle(d=day)
    if expected_datetime is not None:
        assert candle.time == expected_datetime
    else:
        assert candle is None


# Error handling. These replace requests.get, so they never use the network.

import requests as real_requests

import forex.api.oanda.connect as connect_module
from forex.api.oanda.connect import OandaAuthError
from forex.api.params import Params as apiparams
from oanda_replay import FakeResponse


@pytest.fixture
def fake_get(monkeypatch):
    """Replace requests.get with a function the test controls.

    Set 'fake_get.responses' to a list of FakeResponse objects or exceptions;
    each call takes the next one. Calls are recorded in 'fake_get.calls'.
    """
    class Fake:
        responses = []
        calls = []

        def __call__(self, url, **kwargs):
            self.calls.append(kwargs)
            item = self.responses.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

    fake = Fake()
    monkeypatch.setattr(connect_module.requests, "get", fake)
    monkeypatch.setattr(apiparams, "retry_cooloff", 0)
    return fake


def ok(candles=()):
    return FakeResponse("url", 200, {"candles": list(candles)})


def test_query_without_token_raises(conn_o, monkeypatch):
    monkeypatch.delenv("TOKEN", raising=False)
    with pytest.raises(OandaAuthError, match="TOKEN environment variable"):
        conn_o.query("2018-11-16T22:00:00", count=1)


@pytest.mark.parametrize("status", [401, 403])
def test_query_rejected_token_raises(conn_o, fake_get, status):
    fake_get.responses = [FakeResponse("url", status, {"errorMessage": "x"})]
    with pytest.raises(OandaAuthError, match=f"HTTP {status}"):
        conn_o.query("2018-11-16T22:00:00", count=1)


def test_query_other_http_error_returns_empty(conn_o, fake_get):
    fake_get.responses = [FakeResponse("url", 500, {"errorMessage": "x"})]
    clO = conn_o.query("2018-11-16T22:00:00", count=1)
    assert clO.candles == []


def test_query_sends_timeout(conn_o, fake_get):
    fake_get.responses = [ok()]
    conn_o.query("2018-11-16T22:00:00", count=1)
    assert fake_get.calls[0]["timeout"] == apiparams.timeout


@pytest.mark.parametrize("error", [real_requests.exceptions.ConnectionError(),
                                   real_requests.exceptions.Timeout()])
def test_query_retries_then_succeeds(conn_o, fake_get, error):
    fake_get.responses = [error, ok()]
    assert conn_o.query("2018-11-16T22:00:00", count=1).candles == []
    assert len(fake_get.calls) == 2


def test_query_gives_up_after_max_tries(conn_o, fake_get):
    fake_get.responses = [real_requests.exceptions.ConnectionError()
                          for _ in range(apiparams.max_tries)]
    with pytest.raises(real_requests.exceptions.ConnectionError):
        conn_o.query("2018-11-16T22:00:00", count=1)
    assert len(fake_get.calls) == apiparams.max_tries


def test_query_needs_end_or_count(conn_o):
    with pytest.raises(Exception, match="'end' or the 'count'"):
        conn_o.query("2018-11-16T22:00:00")


def api_candle(time):
    return {"complete": True, "volume": 1, "time": f"{time}.000000000Z",
            "mid": {"o": "0.7", "h": "0.71", "l": "0.69", "c": "0.705"}}


def test_fetch_candle_returns_the_candle(conn_o, fake_get):
    fake_get.responses = [ok([api_candle("2019-06-03T21:00:00")])]
    candle = conn_o.fetch_candle(datetime(2019, 6, 3, 21))
    assert candle.time == datetime(2019, 6, 3, 21) and candle.c == 0.705


def test_fetch_candle_rejects_several_candles(conn_o, fake_get):
    fake_get.responses = [ok([api_candle("2019-06-03T21:00:00"),
                              api_candle("2019-06-04T21:00:00")])]
    with pytest.raises(Exception, match="No valid number of candles"):
        conn_o.fetch_candle(datetime(2019, 6, 3, 21))


def test_fetch_candle_retries_an_hour_away(conn_o, fake_get):
    """Daylight-saving shifts move candles by an hour: if nothing is found,
    fetch_candle tries again an hour later (odd hours) or earlier (even)"""
    fake_get.responses = [ok(), ok([api_candle("2019-06-03T22:00:00")])]
    candle = conn_o.fetch_candle(datetime(2019, 6, 3, 21))
    assert candle.time == datetime(2019, 6, 3, 22)
    assert fake_get.calls[1]["params"]["from"] == "2019-06-03T22:00:00Z"


# raise_errors=True: HTTP errors raise instead of looking like "no candles"

from forex.api.oanda.connect import OandaAPIError, OandaTemporaryError


def test_raise_errors_on_permanent_error(conn_o, fake_get):
    fake_get.responses = [FakeResponse("url", 400, {"errorMessage": "bad"})]
    with pytest.raises(OandaAPIError, match="HTTP 400.*bad"):
        conn_o.query("2018-11-16T22:00:00", count=1, raise_errors=True)
    assert len(fake_get.calls) == 1   # not retried


@pytest.mark.parametrize("status", [429, 503])
def test_raise_errors_retries_temporary_errors(conn_o, fake_get, status):
    fake_get.responses = [FakeResponse("url", status, {"errorMessage": "busy"}),
                          ok([api_candle("2018-11-16T22:00:00")])]
    clist = conn_o.query("2018-11-16T22:00:00", count=1, raise_errors=True)
    assert len(clist.candles) == 1 and len(fake_get.calls) == 2


def test_raise_errors_gives_up_on_persistent_temporary_error(conn_o, fake_get):
    fake_get.responses = [FakeResponse("url", 503, {"errorMessage": "down"})
                          for _ in range(apiparams.max_tries)]
    with pytest.raises(OandaTemporaryError, match="HTTP 503"):
        conn_o.query("2018-11-16T22:00:00", count=1, raise_errors=True)
    assert len(fake_get.calls) == apiparams.max_tries


def test_default_still_returns_empty_on_error(conn_o, fake_get):
    fake_get.responses = [FakeResponse("url", 503, {"errorMessage": "down"})]
    assert conn_o.query("2018-11-16T22:00:00", count=1).candles == []


def test_query_sends_utc_times(conn_o, fake_get):
    """Without a trailing Z, OANDA reads times in New York time, 4-5 hours off"""
    fake_get.responses = [ok(), ok()]
    conn_o.query("2018-11-16T22:00:00", "2018-11-20T22:00:00")
    conn_o.query("2018-11-16T22:00:00", count=3)
    assert fake_get.calls[0]["params"]["from"] == "2018-11-16T22:00:00Z"
    assert fake_get.calls[0]["params"]["to"] == "2018-11-20T22:01:00Z"
    assert fake_get.calls[1]["params"]["from"] == "2018-11-16T22:00:00Z"


def test_query_bid_ask_prices(conn_o, fake_get):
    fake_get.responses = [ok([{"complete": True, "volume": 1,
                               "time": "2019-06-03T21:00:00.000000000Z",
                               "mid": {"o": "0.7", "h": "0.71", "l": "0.69", "c": "0.705"},
                               "bid": {"o": "0.6999", "h": "0.7099", "l": "0.6899", "c": "0.7049"},
                               "ask": {"o": "0.7001", "h": "0.7101", "l": "0.6901", "c": "0.7051"}}]),
                          ok()]
    c = conn_o.query("2019-06-03T21:00:00", count=1, price="MBA").candles[0]
    assert (c.l, c.h, c.bid_l, c.bid_h, c.ask_l, c.ask_h) == (0.69, 0.71, 0.6899, 0.7099, 0.6901, 0.7101)
    assert fake_get.calls[0]["params"]["price"] == "MBA"
    # mid prices are OANDA's default: no price parameter is sent
    conn_o.query("2019-06-03T21:00:00", count=1)
    assert "price" not in fake_get.calls[1]["params"]
