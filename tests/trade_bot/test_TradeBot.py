import logging
import os
import pytest
import glob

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


def test_scan1(tmp_path):
    """
    Test the scan() function with a certain TradeBot interval
    """
    pivots_params.th_bounces = 0.05
    tb = TradeBot(
        pair='AUD_USD',
        timeframe='D',
        start='2016-01-05 22:00:00',
        end='2016-02-11 22:00:00')
    outfile = tb.scan(prefix=f"{tmp_path}/")
    assert os.path.isfile(outfile)


def test_scan_withsrlist(tmp_path):
    """
    Test the scan() function with the SR list passed
    in a .yaml file
    """
    pivots_params.th_bounces = 0.05
    tb = TradeBot(
        pair='AUD_USD',
        timeframe='D',
        start='2016-01-05 22:00:00',
        end='2016-02-11 22:00:00')
    srlist_dict = load_config_yaml_file(f"{DATA_DIR}/harealist_file.yaml")
    outfile = tb.scan(prefix=f"{tmp_path}/",
                      srlist=srlist_dict["AUD_USD"])
    assert os.path.isfile(outfile)


def test_scan_withclist(clO_pickled, tmp_path):
    """
    Test the scan() method using a pickled CandleList
    """
    pivots_params.th_bounces = 0.05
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


def test_prepare_trades_nextSR(clO_pickled,
                               scan_pickled):
    """
    Test tradebot using a pickled CandleList and
      tradebot_params.adj_SL = 'nextSR'
    """
    tradebot_params.adj_SL = 'nextSR'

    tb = TradeBot(
        pair='AUD_USD',
        timeframe='D',
        start='2016-01-05 22:00:00',
        end='2016-02-11 22:00:00',
        clist=clO_pickled)
    tl = tb.prepare_trades(pretrades=scan_pickled)
    assert len(tl) == 5 or len(tl) == 4


def test_prepare_trades_pips(clO_pickled,
                             scan_pickled):
    """
    Test tradebot using a pickled CandleList and
      tradebot_params.adj_SL = 'pips'
    """
    tradebot_params.adj_SL = "pips"

    tb = TradeBot(
        pair="AUD_USD",
        timeframe="D",
        start="2016-01-05 22:00:00",
        end="2016-02-11 22:00:00",
        clist=clO_pickled)
    tl = tb.prepare_trades(pretrades=scan_pickled)
    assert len(tl) == 5 or len(tl) == 4
