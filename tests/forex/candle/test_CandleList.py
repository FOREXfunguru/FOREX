import pytest
'''
@date: 22/11/2020
@author: Ernesto Lowy
@email: ernestolowy@gmail.com
'''
import os
import logging
import datetime

from datadir import DATA_DIR
from forex.candle import CandleList


def test_candlelist_inst(clO):
    log = logging.getLogger('Test CandleList instantiation')
    log.debug('CandleList instantation')
    assert clO.type == 'short'
    assert clO.candles[0].colour == 'red'
    assert len(clO) == 2


def test_pickle_dump(clO, tmp_path):
    log = logging.getLogger('Test for pickle_dump')
    log.debug('pickle_dump')

    clO.pickle_dump(f"{tmp_path}/clist.pckl")

    assert os.path.exists(DATA_DIR+"/clist.pckl") == 1


def test_pickle_load():
    log = logging.getLogger('Test for pickle_load')
    log.debug('pickle_load')

    loadedCL = CandleList.pickle_load(DATA_DIR+"/clist.pckl")
    assert loadedCL.instrument == 'AUD_USD'
    assert len(loadedCL) == 2


def test_calc_rsi(clO_pickled):
    log = logging.getLogger('Test for calc_rsi function')
    log.debug('calc_rsi')

    clO_pickled.calc_rsi()

    assert clO_pickled.candles[15].rsi == 61.54
    assert clO_pickled.candles[50].rsi == 48.59


def test_rsibounces(clO_pickled):
    log = logging.getLogger('Test for rsi_bounces function')
    log.debug('rsi_bounces')

    clO_pickled.calc_rsi()
    dict1 = clO_pickled.calc_rsi_bounces()

    dict2 = {'number': 31,
             'lengths': [1, 1, 3, 4, 5, 7, 1, 1,
                         4, 5, 4, 3, 1, 1, 4, 5,
                         1, 2, 1, 1, 1, 1, 12, 7, 
                         14, 3, 8, 2, 3, 1, 3]}

    assert dict1 == dict2


def test_get_length_pips(clO_pickled):
    '''
    This test check the functions for getting the length of
    the CandleList in number of pips and candles
    '''
    log = logging.getLogger('Test for different length functions')
    log.debug('get_length')

    assert clO_pickled.get_length_pips() == 2493


def test_fetch_by_time_q1(clO_pickled):
    """Test __getitem__ with query time 1"""

    adatetime = datetime.datetime(2019, 5, 7, 22, 0)
    c = clO_pickled[adatetime]

    assert c.o == 0.70118
    assert c.h == 0.70270


def test_fetch_by_time_q2(clO_pickled):
    """Test __getitem__ with query time 2"""

    adatetime = datetime.datetime(2019, 5, 7, 21, 0)
    c = clO_pickled[adatetime]

    assert c.o == 0.70118
    assert c.h == 0.70270


def test_fetch_by_time_q3(clO_pickled):
    """Test __getitem__ with query time 3"""

    adatetime = datetime.datetime(2019, 12, 4, 21, 0)
    c = clO_pickled[adatetime]

    assert c.o == 0.68487
    assert c.h == 0.68546
    assert c.time == datetime.datetime(2019, 12, 4, 22, 0)


def test_fetch_by_time_q4(clO_pickled):
    """Test __getitem__ with weekend query time"""

    adatetime = datetime.datetime(2019, 5, 4, 22, 0)
    c = clO_pickled[adatetime]

    assert c is None


def test_slice_with_start_end(clO_pickled):

    startdatetime = datetime.datetime(2019, 5, 7, 21, 0)
    endatetime = datetime.datetime(2019, 7, 1, 21, 0)

    clO_pickled.slice(start=startdatetime,
                      end=endatetime,
                      inplace=True)

    assert len(clO_pickled) == 40


def test_last_time(clO_pickled):
    log = logging.getLogger('Test for last_time function')
    log.debug('last_time')
    subCl1 = clO_pickled.slice(start=clO_pickled.candles[0].time,
                               end=datetime.datetime(2017, 1, 3, 22, 0))
    subCl2 = clO_pickled.slice(start=clO_pickled.candles[0].time,
                               end=datetime.datetime(2019, 7, 19, 22, 0))
    subCl3 = clO_pickled.slice(start=clO_pickled.candles[0].time,
                               end=datetime.datetime(2018, 1, 26, 22, 0))

    lt1 = subCl1.get_lasttime(price=0.71754, type='long')
    lt2 = subCl2.get_lasttime(price=0.70621, type='short')
    lt3 = subCl3.get_lasttime(price=0.80879, type='short')
    assert lt1.isoformat() == '2016-02-28T22:00:00'
    assert lt2.isoformat() == '2019-04-22T21:00:00'
    assert lt3.isoformat() == '2015-01-19T22:00:00'


def test_get_highest(clO_pickled):
    log = logging.getLogger('Test get_highest')
    log.debug('get_highest')

    clO_pickled.get_highest()

    assert clO_pickled.get_highest() == 1.10307


def test_get_lowest(clO_pickled):
    log = logging.getLogger('Test get_lowest')
    log.debug('get_lowest')

    clO_pickled.get_lowest()

    assert clO_pickled.get_lowest() == 0.57444


def test_add_two_clists(clO, clO1):
    log = logging.getLogger('Test get_lowest')
    log.debug('get_lowest')

    newClO = clO + clO1
    assert len(newClO.candles) == 4


def _clist_with_rsi(closes, rsis):
    """CandleList with the given closes (which decide its type) and RSIs"""
    start = datetime.datetime(2019, 1, 1, 22)
    data = [{"time": start + datetime.timedelta(days=i), "o": c, "h": c,
             "l": c, "c": c} for i, c in enumerate(closes)]
    clist = CandleList(instrument="AUD_USD", granularity="D", data=data)
    for candle, rsi in zip(clist.candles, rsis):
        candle.rsi = rsi
    return clist


@pytest.mark.parametrize("closes,rsis,expected", [
    # long list (close rises): counts visits below 30
    ([0.70, 0.71, 0.72, 0.73, 0.74, 0.75, 0.76, 0.77],
     [50, 25, 20, 40, 28, 29, 27, 35],
     {"number": 2, "lengths": [2, 3]}),
    # a visit still open at the end of the list is counted too
    ([0.70, 0.71, 0.72, 0.73], [40, 25, 35, 20],
     {"number": 2, "lengths": [1, 1]}),
    # short list (close falls): counts visits above 70
    ([0.77, 0.76, 0.75, 0.74, 0.73], [50, 75, 80, 60, 72],
     {"number": 2, "lengths": [2, 1]}),
])
def test_rsibounces_by_type(closes, rsis, expected):
    clist = _clist_with_rsi(closes, rsis)
    assert clist.calc_rsi_bounces() == expected


def test_rsibounces_needs_rsi():
    clist = _clist_with_rsi([0.70, 0.71], [None, None])
    with pytest.raises(Exception, match="run calc_rsi first"):
        clist.calc_rsi_bounces()


def test_get_length_pips_thb():
    clist = _clist_with_rsi([31.07, 31.20, 31.69], [50, 50, 50])
    clist.instrument = "USD_THB"
    assert clist.get_length_pips() == 62
