import logging
import os
import pytest
import glob
import datetime

from forex.params import tradebot_params, pivots_params
from forex.trade_bot.trade_bot import TradeBot
from forex.candle import CandleList
from datadir import DATA_DIR
from forex.utils import load_config_yaml_file

# create logger
tb_logger = logging.getLogger(__name__)
tb_logger.setLevel(logging.DEBUG)


@pytest.fixture
def clO_pickled():
    clO = CandleList.pickle_load(DATA_DIR+"/clist_audusd_2010_2020.pckl")
    clO.calc_rsi()

    return clO


@pytest.fixture
def tb_object():
    tb = TradeBot(
            pair='EUR_GBP',
            timeframe='D',
            start='2020-06-29 22:00:00',
            end='2020-07-01 22:00:00')
    return tb


@pytest.fixture
def scan_pickled(clO_pickled, tmp_path):
    """Prepare a pickled file with potential trades identified by scan"""
    tb = TradeBot(
        pair='AUD_USD',
        timeframe='D',
        start='2016-01-05 22:00:00',
        end='2016-02-11 22:00:00',
        clist=clO_pickled)
    outfile = tb.scan(prefix=f"{tmp_path}")
    return outfile


@pytest.fixture
def clean_tmp():
    yield
    print("Cleanup files")
    files = glob.glob(DATA_DIR+"/out/*")

    for f in files:
        os.remove(f)


def test_scan(tb_object, tmp_path):
    """Check the 'scan' function"""
    outfile = tb_object.scan(prefix=f"{tmp_path}")
    assert os.path.isfile(outfile)


def test_scan1(monkeypatch, tmp_path):
    """
    Test the scan() function with a certain TradeBot interval
    """
    monkeypatch.setattr(pivots_params, "th_bounces", 0.02)
    tb = TradeBot(
        pair='AUD_USD',
        timeframe='D',
        start='2016-01-05 22:00:00',
        end='2016-02-11 22:00:00')
    outfile = tb.scan(prefix=f"{tmp_path}/")
    assert os.path.isfile(outfile)


def test_scan_withsrlist(monkeypatch, tmp_path):
    """
    Test the scan() function with the SR list passed
    in a .yaml file
    """
    monkeypatch.setattr(pivots_params, "th_bounces", 0.05)
    tb = TradeBot(
        pair='AUD_USD',
        timeframe='D',
        start='2016-01-05 22:00:00',
        end='2016-02-11 22:00:00')
    srlist_dict = load_config_yaml_file(f"{DATA_DIR}/harealist_file.yaml")
    outfile = tb.scan(prefix=f"{tmp_path}/",
                      srlist=srlist_dict["AUD_USD"])
    assert os.path.isfile(outfile)


def test_scan_withclist(monkeypatch, clO_pickled, tmp_path):
    """
    Test the scan() method using a pickled CandleList
    """
    monkeypatch.setattr(pivots_params, "th_bounces", 0.02)
    tb = TradeBot(
        pair='AUD_USD',
        timeframe='D',
        start='2016-01-05 22:00:00',
        end='2016-02-11 22:00:00',
        clist=clO_pickled)
    outfile = tb.scan(prefix=f"{tmp_path}")
    assert os.path.isfile(outfile)


def test_scan_withclist_future(clO_pickled, tmp_path):
    """
    Test tradebot using a pickled CandleList and using an end TradeBot time
    post clO_pickled end time. This scan() invokation will not return any
    preTrade
    """

    tb = TradeBot(
        pair='AUD_USD',
        timeframe='D',
        start='2020-11-15 22:00:00',
        end='2020-11-23 22:00:00',
        clist=clO_pickled)
    outfile = tb.scan(prefix=f"{tmp_path}")
    with pytest.raises(TypeError):
        assert os.path.isfile(outfile)


def test_prepare_trades(clO_pickled, scan_pickled):
    """
    Test the prepare_trades() method with a pickled list
    of preTrade objects
    """
    tb = TradeBot(
        pair='AUD_USD',
        timeframe='D',
        start='2016-01-05 22:00:00',
        end='2016-02-11 22:00:00',
        clist=clO_pickled)
    tl = tb.prepare_trades(pretrades=scan_pickled)
    assert len(tl) == 5 or len(tl) == 4


def test_prepare_trades_nextSR(monkeypatch, clO_pickled,
                               scan_pickled):
    """
    Test tradebot using a pickled CandleList and
      tradebot_params.adj_SL = 'nextSR'
    """
    monkeypatch.setattr(tradebot_params, "adj_SL", "nextSR")

    tb = TradeBot(
        pair='AUD_USD',
        timeframe='D',
        start='2016-01-05 22:00:00',
        end='2016-02-11 22:00:00',
        clist=clO_pickled)
    tl = tb.prepare_trades(pretrades=scan_pickled)
    assert len(tl) == 5 or len(tl) == 4


def test_prepare_trades_pips(monkeypatch, clO_pickled,
                             scan_pickled):
    """
    Test tradebot using a pickled CandleList and
      tradebot_params.adj_SL = 'pips'
    """
    monkeypatch.setattr(tradebot_params, "adj_SL", "pips")

    tb = TradeBot(
        pair="AUD_USD",
        timeframe="D",
        start="2016-01-05 22:00:00",
        end="2016-02-11 22:00:00",
        clist=clO_pickled)
    tl = tb.prepare_trades(pretrades=scan_pickled)
    assert len(tl) == 5 or len(tl) == 4


def test_hourly_timeframe(clOH8_2019_pickled):
    tb = TradeBot(pair="AUD_USD", timeframe="H8",
                  start="2019-03-01 21:00:00", end="2019-03-08 21:00:00",
                  clist=clOH8_2019_pickled)
    assert tb.delta == datetime.timedelta(hours=8)
    assert tb.delta_period == datetime.timedelta(
        hours=8 * tradebot_params.period_range)


def test_init_clist_stays_within_api_limit(monkeypatch, clO_pickled):
    """OANDA returns at most 5000 candles, so the history is capped at 4899"""
    import forex.trade_bot.trade_bot as trade_bot_module

    queried = {}

    def fake_query(self, start, end=None, count=None):
        queried["start"] = start
        return clO_pickled

    monkeypatch.setattr(tradebot_params, "period_range", 6000)
    monkeypatch.setattr(trade_bot_module.Connect, "query", fake_query)
    tb = TradeBot(pair="AUD_USD", timeframe="D",
                  start="2019-01-01 22:00:00", end="2019-02-01 22:00:00")

    start = datetime.datetime.fromisoformat(queried["start"])
    assert tb.start - start == datetime.timedelta(days=4899)
    assert tb.delta_period == datetime.timedelta(days=4899)
    # the shared parameters are left unchanged
    assert tradebot_params.period_range == 6000


@pytest.mark.parametrize("timeframe", ["W", "M30", "2D", "H"])
def test_rejects_unsupported_timeframe(timeframe, clO_pickled):
    with pytest.raises(ValueError, match="Unsupported timeframe"):
        TradeBot(pair="AUD_USD", timeframe=timeframe,
                 start="2016-01-05 22:00:00", end="2016-02-11 22:00:00",
                 clist=clO_pickled)


def test_scan_writes_plots(monkeypatch, tmp_path, clO_pickled):
    """With pivots_params.plot on, each S/R calculation is saved as a .png
    plot and a .txt report in gparams.outdir"""
    from forex.params import gparams

    monkeypatch.setattr(pivots_params, "plot", True)
    monkeypatch.setattr(pivots_params, "th_bounces", 0.05)
    monkeypatch.setattr(gparams, "outdir", str(tmp_path))
    tb = TradeBot(pair="AUD_USD", timeframe="D",
                  start="2016-01-05 22:00:00", end="2016-02-11 22:00:00",
                  clist=clO_pickled)
    tb.scan(prefix=f"{tmp_path}/pretrades")

    pngs = sorted(p.name for p in tmp_path.glob("*.halist.png"))
    txts = sorted(p.name for p in tmp_path.glob("*.halist.txt"))
    assert pngs == ["AUD_USD.D.05_01_2016_22_00.halist.png"]
    assert txts == ["AUD_USD.D.05_01_2016_22_00.halist.txt"]
    report = (tmp_path / txts[0]).read_text()
    assert report.startswith("#pair timeframe upper-price-lower")
