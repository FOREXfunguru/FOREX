import datetime
import os

import pytest

from forex.params import pivots_params
from forex.pivot import PivotList


def test_get_score(pivotlist):
    """
    Test 'get_score' function
    """
    assert pivotlist.get_score() == 90358.0


def test_get_avg_score(pivotlist):
    """
    Test 'get_avg_score' function
    """
    assert pivotlist.get_avg_score() == 654.8


def test_in_area(pivotlist):
    """
    Test 'inarea_pivots' function
    """
    pl_inarea = pivotlist.inarea_pivots(price=0.75)

    # check the len of pl.plist after getting the pivots in the S/R area
    assert len(pl_inarea) == 6
    # the last one is the last pivot, recalculated as part of the setup
    assert [p.candle.time.date() for p in pl_inarea.pivots] == [
        datetime.date(2016, 4, 6), datetime.date(2016, 8, 29),
        datetime.date(2016, 12, 12), datetime.date(2017, 3, 8),
        datetime.date(2017, 12, 7), datetime.date(2020, 11, 18)]


def test_in_area_judges_valleys_by_low_and_peaks_by_high(pivotlist):
    """A valley (type 1) is in the area when its close or low is, a peak
    (type -1) when its close or high is. The area is 0.7475-0.7525"""
    times = {p.candle.time.date(): p for p in pivotlist.pivots}
    # a valley with its low and close in the area
    assert times[datetime.date(2016, 4, 6)].type == 1
    # a peak with only its low in the area, and a valley with only its high
    assert times[datetime.date(2016, 6, 22)].type == -1
    assert times[datetime.date(2016, 7, 21)].type == 1

    found = {p.candle.time.date()
             for p in pivotlist.inarea_pivots(price=0.75,
                                              last_pivot=False).pivots}
    assert datetime.date(2016, 4, 6) in found
    assert datetime.date(2016, 6, 22) not in found
    assert datetime.date(2016, 7, 21) not in found


def test_in_area_last_pivot_only_where_it_is(pivotlist):
    """With last_pivot=False the last pivot is only counted in its area"""
    far = pivotlist.clist.get_highest() + 0.05
    assert len(pivotlist.inarea_pivots(price=far, last_pivot=False)) == 0
    assert len(pivotlist.inarea_pivots(price=far)) == 1


def test_in_area_leaves_the_pivotlist_unchanged(pivotlist):
    """The merges are done on copies: the pivots and their segments, which
    neighbouring pivots share, keep their bounds and scores"""
    def state(pl):
        return ([(s.start(), s.end(), s.diff) for s in pl.slist.slist],
                [(p.pre.start() if p.pre else None,
                  p.aft.end() if p.aft else None, p.score)
                 for p in pl.pivots])

    before = state(pivotlist)
    for price in (0.70, 0.75, 0.80, 0.90, 1.00):
        pivotlist.inarea_pivots(price=price)
    assert state(pivotlist) == before


def test_in_area_scores_the_merged_segments(pivotlist):
    """A pivot returned by inarea_pivots has its segments merged, and its
    score is recalculated from them"""
    pivot = pivotlist.pivots[80]
    assert pivot.aft.end() == datetime.datetime(2016, 6, 21, 21, 0)
    assert pivot.score == 947.2

    found = pivotlist.inarea_pivots(price=pivot.candle.c, last_pivot=False)
    merged = next(p for p in found.pivots
                  if p.candle.time == pivot.candle.time)
    assert merged.aft.end() == datetime.datetime(2016, 11, 6, 22, 0)
    assert merged.score == pytest.approx(merged.pre.diff + merged.aft.diff)
    assert merged.score == pytest.approx(1038.7)
    assert pivot.aft.end() == datetime.datetime(2016, 6, 21, 21, 0)


def test_pivot_type_is_the_direction_after_it(pivotlist):
    """Every pivot, the last one too, has the opposite type of the segment
    before it: a valley (1) ends a fall, a peak (-1) a rise"""
    assert all(p.type == -p.pre.type for p in pivotlist.pivots if p.pre)
    last = pivotlist.pivots[-1]
    assert last.pre.type == 1 and last.type == -1


def test_th_bounces_is_kept(clO_pickled):
    """The threshold is stored, and kept by the PivotLists made from it"""
    assert PivotList(clist=clO_pickled).th_bounces == pivots_params.th_bounces
    pl = PivotList(clist=clO_pickled, th_bounces=0.05)
    assert pl.th_bounces == 0.05
    assert pl.fetch_by_type(type=1).th_bounces == 0.05
    assert pl.inarea_pivots(price=0.75).th_bounces == 0.05


def test_plot_pivots(pivotlist, tmp_path):
    """
    Test plot_pivots
    """
    outfile = f"{tmp_path}/{pivotlist.clist.instrument}.png"
    outfile_rsi = f"{tmp_path}/{pivotlist.clist.instrument}.final_rsi.png"

    pivotlist.clist.calc_rsi()
    pivotlist.plot_pivots(outfile_prices=outfile,
                          outfile_rsi=outfile_rsi)

    assert os.path.exists(outfile) == 1
    assert os.path.exists(outfile_rsi) == 1


def test_print_pivots_dates(pivotlist):
    dtl = pivotlist.print_pivots_dates()
    assert len(dtl) == 138


def test_fetch_by_type(pivotlist):
    """Obtain a pivotlist of a certain type"""

    newpl = pivotlist.fetch_by_type(type=-1)
    assert len(newpl.pivots) == 69


def test_fetch_by_time(pivotlist):
    """Obtain a Pivot object by datetime"""

    adt = datetime.datetime(2014, 10, 2, 21, 0)
    rpt = pivotlist.fetch_by_time(adt)
    assert rpt.candle.time == datetime.datetime(2014, 10, 2, 21, 0)


def test_pivots_report(pivotlist, tmp_path):
    """Get a PivotList report"""

    outfile = f"{tmp_path}/{pivotlist.clist.instrument}.preport.txt"
    pivotlist.pivots_report(outfile=outfile)


def test_calc_itrend(clO_pickled):
    """Calc init of trend"""
    
    subCl1 = clO_pickled.slice(start=clO_pickled.candles[0].time,
                               end=datetime.datetime(2020, 6, 10, 22, 0))
    subCl2 = clO_pickled.slice(start=clO_pickled.candles[0].time,
                               end=datetime.datetime(2020, 3, 19, 22, 0))
    subCl3 = clO_pickled.slice(start=clO_pickled.candles[0].time,
                               end=datetime.datetime(2017, 12, 8, 22, 0))

    pl1 = PivotList(clist=subCl1)
    pl2 = PivotList(clist=subCl2)
    pl3 = PivotList(clist=subCl3)

    assert pl1.calc_itrend().start() == datetime.datetime(2020, 3, 18, 21, 0)
    assert pl2.calc_itrend().start() == datetime.datetime(2019, 12, 30, 22, 0)
    assert pl3.calc_itrend().start() == datetime.datetime(2017, 9, 7, 21, 0)


def test_iteration(pivotlist):
    pivots = list(pivotlist)
    assert len(pivots) == len(pivotlist) == len(pivotlist.pivots)
    # iterating twice at once works, as each loop gets its own iterator
    pairs = [(a, b) for a in pivotlist for b in pivotlist]
    assert len(pairs) == len(pivots) ** 2
