import pytest
import datetime

from forex.trading_journal.open_trade import Trade
from data_for_tests import trades1, last_times


trade_data1 = [(*trade, alast_time) for trade, alast_time in zip(trades1, last_times)]


@pytest.mark.parametrize("start,type,SR,SL,TP,entry,lasttime", trade_data1)
def test_get_lasttime(start, type, SR, SL, TP, entry, lasttime, clO_pickled):
    """Check function get_lasttime"""
    t = Trade(
        id="test",
        start=start,
        pair="AUD_USD",
        timeframe="D",
        type=type,
        SR=SR,
        SL=SL,
        TP=TP,
        entry=entry,
        clist=clO_pickled,
    )

    assert t.get_lasttime() == lasttime


@pytest.mark.parametrize(
    "start," "type," "SR," "SL," "TP," "entry," "lasttime",
    [
        (
            "2017-12-10 22:00:00",
            "long",
            0.74986,
            0.74720,
            0.76521,
            0.75319,
            datetime.datetime(2017, 6, 1, 21, 0),
        ),
        (
            "2017-03-21 22:00:00",
            "short",
            0.77103,
            0.77876,
            0.73896,
            0.76717,
            datetime.datetime(2016, 4, 19, 21, 0),
        ),
    ],
)
def test_get_lasttime_with_pad(start, type, SR, SL, TP, entry, lasttime,
                               clO_pickled):
    """Check function get_lasttime"""
    t = Trade(
        id="test",
        start=start,
        pair="AUD_USD",
        timeframe="D",
        type=type,
        SR=SR,
        SL=SL,
        TP=TP,
        entry=entry,
        clist=clO_pickled,
    )

    assert t.get_lasttime(pad=30) == lasttime


# add a non initialised trade
trades_for_test_initialise = trades1[:]
trades_for_test_initialise.append(
    ("2018-12-23 22:00:00", "long", 0.70112, 0.69637, 0.72756, 0.70895)
)
entry_data = [
    (True, "2016-12-29T08:00:00"),
    (True, "2017-04-12T19:00:00"),
    (True, "2017-09-12T01:00:00"),
    (True, "2018-05-04T01:00:00"),
    (False, "n.a."),
]
trade_data2 = [
    (*trade, pip) for trade, pip in zip(trades_for_test_initialise, entry_data)
]


@pytest.mark.parametrize("start,type,SR,SL,TP,entry,entry_data", trade_data2)
def test_initialise(start, type, SR, SL, TP, entry, entry_data, clO_pickled):
    t = Trade(
        id="test",
        start=start,
        pair="AUD_USD",
        timeframe="D",
        type=type,
        SR=SR,
        SL=SL,
        TP=TP,
        entry=entry,
        clist=clO_pickled,
        clist_tm=clO_pickled,
    )
    t.initialise()
    assert t.entered == entry_data[0]
    if hasattr(t, "entry_time"):
        assert t.entry_time == entry_data[1]


trades_for_entry_onrsi = trades1[:]
trades_for_entry_onrsi.append(
    ("2017-07-25 22:00:00", "short", 0.79743, 0.80577, 0.77479, 0.79343)
)

is_on_rsi = [False, False, False, False, True]
trade_data3 = [(*trade, pip) for trade, pip in zip(trades_for_entry_onrsi,
                                                   is_on_rsi)]


@pytest.mark.parametrize("start,type,SR,SL,TP,entry,entry_onrsi", trade_data3)
def test_is_entry_onrsi(start, type, SR, SL, TP, entry, entry_onrsi,
                        clO_pickled):
    """Test is_entry_onrsi function"""
    t = Trade(
        id="test",
        start=start,
        pair="AUD_USD",
        timeframe="D",
        type=type,
        SR=SR,
        SL=SL,
        TP=TP,
        entry=entry,
        clist=clO_pickled,
        clist_tm=clO_pickled,
    )
    newclist = t.clist
    newclist.calc_rsi()
    t.clist = newclist
    assert entry_onrsi == t.is_entry_onrsi()


def test_init_rejects_clist_for_another_pair(clO_pickled):
    """clO_pickled holds AUD_USD daily candles"""
    with pytest.raises(ValueError, match="Incompatible clist"):
        Trade(id="test", start="2017-12-10 22:00:00", pair="EUR_USD",
              timeframe="D", type="long", SR=0.74986, SL=0.74720,
              TP=0.76521, entry=0.75319, clist=clO_pickled)


# Empty spreadsheet cells reach Trade as NaN, and must count as missing

NaN = float("nan")


def test_RR_calculated_when_missing(clO_pickled):
    t = Trade(id="test", start="2017-12-10 22:00:00", pair="AUD_USD",
              timeframe="D", type="long", SR=0.74986, SL=0.74720,
              TP=0.76521, entry=0.75319, RR=NaN, clist=clO_pickled)
    # prices are rounded to 4 decimals: (0.76521-0.7532)/(0.7532-0.7472)
    assert t.RR == 2.0


def test_TP_calculated_when_missing(clO_pickled):
    t = Trade(id="test", start="2017-12-10 22:00:00", pair="AUD_USD",
              timeframe="D", type="long", SR=0.74986, SL=0.74720,
              TP=NaN, entry=0.75319, RR=1.5, clist=clO_pickled)
    # 0.7532 + 1.5 * (0.7532-0.7472)
    assert t.TP.price == 0.7622


def test_TP_and_RR_both_missing_raises(clO_pickled):
    with pytest.raises(ValueError, match="Neither the RR"):
        Trade(id="test", start="2017-12-10 22:00:00", pair="AUD_USD",
              timeframe="D", type="long", SR=0.74986, SL=0.74720,
              TP=NaN, entry=0.75319, RR=NaN, clist=clO_pickled)
