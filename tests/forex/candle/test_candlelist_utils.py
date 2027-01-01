import datetime
import logging

import pandas as pd

from forex.candlelist_utils import calc_SR, calc_atr, calc_diff
from forex.params import clist_params, pivots_params
from forex.pivot import PivotList


def test_calc_SR(pivotlist, tmp_path):
    """Check 'calc_SR' function"""
    harealst = calc_SR(pivotlist, outfile=f"{tmp_path}/calc_sr.png")

    assert len(harealst.halist) == 13


def test_calc_SR_counts_only_the_pivots_in_each_area(pivotlist):
    """Each area's pivots are the ones in it: the last pivot isn't added
    to every area"""
    for area in calc_SR(pivotlist).halist:
        inarea = pivotlist.inarea_pivots(price=area.price, last_pivot=False)
        assert area.no_pivots == len(inarea)


def test_calc_SR_warns_about_gaps(pivotlist, monkeypatch, caplog):
    """The levels are 2*i_pips apart and their areas 2*hr_pips wide, so
    an i_pips greater than hr_pips leaves pivots uncounted"""
    assert clist_params.i_pips <= pivots_params.hr_pips
    with caplog.at_level(logging.WARNING, logger="forex.candlelist_utils"):
        calc_SR(pivotlist)
    assert "aren't counted" not in caplog.text

    monkeypatch.setattr(clist_params, "i_pips", pivots_params.hr_pips + 5)
    with caplog.at_level(logging.WARNING, logger="forex.candlelist_utils"):
        calc_SR(pivotlist)
    assert "aren't counted" in caplog.text


def test_calc_SR_narrow_range(clO_pickled):
    """A price range with a single level doesn't crash"""
    narrow = clO_pickled.slice(start=datetime.datetime(2011, 2, 2, 22, 0),
                               end=datetime.datetime(2011, 2, 7, 22, 0))
    assert calc_SR(PivotList(clist=narrow)).halist == []


def _levels(*rows):
    return pd.DataFrame([{"price": p, "bounces": b, "scores": 0.0,
                          "tot_score": t} for p, b, t in rows])


def test_calc_diff_keeps_the_best_nearby_level():
    """Of two levels closer than clist_params.times increments, the one
    with the higher total score is kept; on a tie, the one with more bounces;
    on a tie of both, the lower one"""
    def kept(*rows):
        return calc_diff(_levels(*rows), 0.005)[0]["price"].tolist()

    assert kept((0.700, 5, 100.0), (0.705, 2, 200.0)) == [0.705]
    assert kept((0.700, 2, 200.0), (0.705, 5, 100.0)) == [0.700]
    assert kept((0.700, 4, 100.0), (0.705, 3, 100.0)) == [0.700]
    assert kept((0.700, 3, 100.0), (0.705, 4, 100.0)) == [0.705]
    assert kept((0.700, 3, 100.0), (0.705, 3, 100.0)) == [0.700]
    # levels far enough apart are both kept
    assert kept((0.700, 3, 100.0), (0.720, 3, 100.0)) == [0.700, 0.720]


def test_calc_SR_H8(clOH8_pickled, tmp_path):
    """Check 'calc_SR' function for H8 dataframe"""
    # these are the recommended params for H8
    pivots_params.th_bounces = 0.02
    pivotlistH8 = PivotList(clist=clOH8_pickled.
                            slice(start=clOH8_pickled.candles[0].time,
                                  end=datetime.datetime(2021, 10, 29, 5, 0)))
    harealst = calc_SR(pivotlistH8, outfile=f"{tmp_path}/calc_sr_h8.png")
    assert len(harealst.halist) == 3


def test_calc_atr(clO):
    """Check 'calc_atr' function"""
    atr = calc_atr(clO)

    assert atr == 374.1
