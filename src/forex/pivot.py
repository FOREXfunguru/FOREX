import copy
import logging
import datetime
import matplotlib.pyplot as plt
import numpy as np

from forex.utils import substract_pips2price, add_pips2price
from forex.params import gparams, pivots_params
from forex.segment import SegmentList, Segment
from forex.zigzag import peak_valley_pivots, pivots_to_modes
from statistics import mean

# create logger
p_logger = logging.getLogger(__name__)
p_logger.setLevel(logging.INFO)


class Pivot(object):
    """
    Class representing a single Pivot

    Class variables:
        type : Type of pivot. It can be 1 or -1
        candle : Candle object ovrerlapping this pivot
        pre : Segment object before this pivot. When type=-1, pre.type will
              be 1. When type=1, pre.type will be -1
        aft : Segment object after this pivot. When type=-1, aft.type will
              be -1. When type=1, aft.type will be 1
        score : Result of adding the number
                of candles of the 'pre' and 'aft' segment (if defined)
    """
    __slots__ = ["type", "candle", "pre", "aft", "score"]

    def __init__(self, type: int, candle, pre, aft, score: int = None):
        self.type = type
        self.candle = candle
        self.pre = pre
        self.aft = aft
        self.score = score

    def merge_pre(self, slist, n_candles: int, diff_th: int) -> None:
        """Function to merge 'pre' Segment. It will merge self.pre with
        previous segment if self.pre and previous segment are of the same
        type (1 or -1) or count of previous segment is less than
        pivots_params.n_candles

        Arguments:
            slist : SegmentList object
                    SegmentList for PivotList of this Pivot.
            n_candles : Skip merge if Segment is greater than 'n_candles'
            diff_th : % of diff in pips threshold
        """
        p_logger.debug("Running merge_pre")
        p_logger.debug(f"Analysis of pivot {self.candle.time}")
        p_logger.debug(f"self.pre start pre-merge: {self.pre.start()}")

        extension_needed = True
        while extension_needed is True:
            # the previous segment: the last one ending before self.pre
            # starts. Looking it up by time order, rather than one candle
            # before the start, works across weekends, and can't return
            # self.pre itself, as a lookup with a tolerance could on H1
            s = next((seg for seg in reversed(slist.slist)
                      if seg.end() < self.pre.start()), None)
            if s is None:
                # This is not necessarily an error, it could be that there is
                # not the required Segment in slist because it is out of the
                # time period
                p_logger.debug("No Segment before the one starting at "
                               f"{self.pre.start()} for pivot falling in time "
                               f"{self.candle.time} in function 'merge_pre'")
                extension_needed = False
                continue
            if self.pre.type == s.type:
                # merge if type of previous (s) is equal to self.pre
                p_logger.debug("Merge because of same Segment type")
                self.pre.prepend(s)
            elif self.pre.type != s.type and len(s.clist) < n_candles:
                # merge if types of previous segment and self.pre are
                # different but len(s.clist) is less than n_candles
                # calculate the % that s.diff is with respect to self.pre.diff
                perc_diff = s.diff*100/self.pre.diff
                # do not merge if perc_diff that s represents with respect
                # to s.pre is > than the defined threshold
                if perc_diff < diff_th:
                    p_logger.debug("Merge because of len(s.clist) < n_candles")
                    self.pre.prepend(s)
                else:
                    p_logger.debug("Skipping merge because of %_diff")
                    extension_needed = False
            else:
                # exit the while loop, as type of previous (s) and self.pre
                # are different and s.count is greater than n_candles
                extension_needed = False

        p_logger.debug(f"self.pre start after-merge: {self.pre.start()}")
        p_logger.debug("Done merge_pre")

    def merge_aft(self, slist, n_candles: int, diff_th: int) -> None:
        """Function to merge 'aft' Segment. It will merge self.aft with
        next segment if self.aft and next segment are of the same type
        (1 or -1) or count of next segment is less than 'n_candles'

        Arguments:
            slist : SegmentList object
                    SegmentList for PivotList of this Pivot.
            n_candles : Skip merge if Segment is greater than 'n_candles'
            diff_th : % of diff in pips threshold
        """
        p_logger.debug("Running merge_aft")
        p_logger.debug(f"Analysis of pivot {self.candle.time}")
        p_logger.debug(f"self.aft end before the merge: {self.aft.end()}")

        extension_needed = True
        while extension_needed is True:
            # the next segment: the first one starting after self.aft ends
            s = next((seg for seg in slist.slist
                      if seg.start() > self.aft.end()), None)
            if s is None:
                # This is not necessarily an error, it could be that there is
                # not the required Segment in slist
                # because it is out of the time period
                p_logger.debug("No Segment after the one ending at "
                               f"{self.aft.end()} for pivot falling in time "
                               f"{self.candle.time} in function 'merge_aft'")
                extension_needed = False
                continue
            if self.aft.type == s.type:
                p_logger.debug("Merge because of same Segment type")
                self.aft.append(s)
            elif self.aft.type != s.type and len(s.clist) < n_candles:
                # calculate the % that s.diff is with respect to self.pre.diff
                perc_diff = s.diff * 100 / self.aft.diff
                # do not merge if perc_diff that s represents with respect
                # to s.aft is > than the defined threshold
                if perc_diff < diff_th:
                    p_logger.debug("Merge because of len(s.clist) < n_candles")
                    self.aft.append(s)
                else:
                    p_logger.debug("Skipping merge because of %_diff")
                    extension_needed = False
            else:
                extension_needed = False

        p_logger.debug("self.aft end after-merge: {0}".format(self.aft.end()))
        p_logger.debug("Done merge_aft")

    def calc_score(self, type='diff') -> float:
        """
        Function to calculate the score for this Pivot
        The score will be the result of adding the 'diff'
        values or adding the number of candles of the 'pre' and 'aft'
        segments (if defined)

        Arguments:
            type : Type of score that will be
                   calculated. Possible values: 'diff' , 'candles'
        """
        if self.pre:
            score_pre = 0
            if type == 'diff':
                score_pre = self.pre.diff
            elif type == 'candles':
                score_pre = len(self.pre.clist)
        else:
            score_pre = 0.0

        if self.aft:
            score_aft = 0
            if type == 'diff':
                score_aft = self.aft.diff
            elif type == 'candles':
                score_aft = len(self.aft.clist)
        else:
            score_aft = 0.0

        return round(score_pre+score_aft, 2)

    def adjust_pivottime(self, clistO, type: int = None):
        """Function to adjust the pivot time
        This is necessary as sometimes the Zigzag algorithm
        does not find the correct pivot.

        For a valley (type 1) it returns the last candle of 'clistO' if it's
        red, and otherwise the candle before the run of green candles at its
        end. For a peak (type -1) it's the same with the colours swapped.

        Arguments:
            clistO : CandleList object used to identify the
                     PivotList
            type : 1 or -1, to search as for that type instead of self.type
        Returns:
            New adjusted datetime
        """
        type = self.type if type is None else type
        # reduce index by 1 so start candle+1
        # is not included
        clist = clistO.candles
        new_pc, pre_colour = None, None
        it = True
        ix = -1
        while it is True:
            cObj = clist[ix]
            if cObj.colour == "undefined":
                it = False
                new_pc = cObj
                continue
            if pre_colour is None:
                if cObj.colour == 'green' and type == -1:
                    new_pc = cObj
                    it = False
                elif cObj.colour == 'red' and type == 1:
                    new_pc = cObj
                    it = False
                pre_colour = cObj.colour
                ix -= 1
            elif type == -1:
                if cObj.colour == 'red' and cObj.colour == pre_colour:
                    ix -= 1
                    continue
                else:
                    new_pc = cObj
                    it = False
            elif type == 1:
                if cObj.colour == 'green' and cObj.colour == pre_colour:
                    ix -= 1
                    continue
                else:
                    new_pc = cObj
                    it = False
        return new_pc.time

    def __repr__(self):
        return "Pivot"

    def __str__(self):
        sb = []
        for key in self.__slots__:
            if hasattr(self, key):
                sb.append("{key}='{value}'".format(key=key,
                                                   value=getattr(self, key)))
        return ', '.join(sb)


class PivotList(object):
    """Class that represents a list of Pivots as identified
    by the Zigzag indicator.

    Class variables:
        clist: CandleList object
        pivots: List with Pivot objects
        slist: SegmentList object"""

    __slots__ = ["clist", "pivots", "slist",
                 "th_bounces"]

    def __init__(self, clist, pivots=None, slist=None,
                 th_bounces: float = None) -> None:
        self.clist = clist
        # the zigzag threshold, kept so that pivots recomputed on part of
        # self.clist use the same one
        self.th_bounces = th_bounces if th_bounces is not None \
            else pivots_params.th_bounces
        if pivots is not None:
            assert slist is not None, "Error!. SegmentList needs to "
            "be provided"
            self.slist = slist
            self.pivots = pivots
        else:
            po_l, segs = self._get_pivotlist(self.th_bounces)
            self.pivots = po_l
            self.slist = SegmentList(slist=segs,
                                     instrument=clist.instrument)

    def __iter__(self):
        return iter(self.pivots)

    def __getitem__(self, key):
        return self.pivots[key]

    def __len__(self):
        return len(self.pivots)

    def _get_pivotlist(self, th_bounces: float):
        """Function to obtain a pivotlist object containing pivots identified
        using the Zigzag indicator.

        Arguments:
            th_bounces: Value used by ZigZag to identify pivots. The lower the
                        value the higher the sensitivity

        Returns:
            List with Pivot objects
            List with Segment objects
        """
        yarr = np.array([cl.c for cl in self.clist.candles])
        pivots = peak_valley_pivots(yarr, th_bounces,
                                    th_bounces*-1)
        modes = pivots_to_modes(pivots)

        segs = []  # this list will hold the Segment objects
        plist_o = []  # this list will hold the Pivot objects
        pre_s = None  # Variable that will hold pre Segments
        ixs = list(np.where(np.logical_or(pivots == 1, pivots == -1))[0])
        tuples_lst = [(ixs[i], ixs[i+1]) for i in range(len(ixs)-1)]
        for pair in tuples_lst:
            if pivots[pair[0]+1] == 0:
                submode = modes[pair[0]+1:pair[1]]
            else:
                submode = [modes[pair[0]+1]]
            # checking if all elements in submode are the same:
            assert len(np.unique(submode).tolist()) == 1, "more than one type in modes"
            s = Segment(
                type=submode[0],
                clist=self.clist.candles[pair[0]: pair[1]],
                instrument=self.clist.instrument,
            )
            # create Pivot object
            cl = self.clist.candles[pair[0]]
            # add granularity to object
            cl.granularity = self.clist.granularity
            pobj = Pivot(type=submode[0],
                         candle=cl,
                         pre=pre_s,
                         aft=s)
            pobj.score = pobj.calc_score()
            # Append it to list
            plist_o.append(pobj)
            # Append it to segs
            segs.append(s)
            pre_s = s

        # add last Pivot. Its type is the direction after it, like the
        # others': the opposite of the leg into it, whose direction is
        # modes[ixs[-1]]
        cl = self.clist.candles[ixs[-1]]
        cl.granularity = self.clist.granularity
        l_pivot = Pivot(type=-modes[ixs[-1]],
                        candle=cl,
                        pre=pre_s,
                        aft=None)
        l_pivot.score = l_pivot.calc_score()
        plist_o.append(l_pivot)
        return plist_o, segs

    def fetch_by_time(self, d: datetime) -> Pivot:
        '''Function to fetch a Pivot object using a datetime'''
        p = next((p for p in self.pivots if p.candle.time == d), None)
        return p

    def fetch_by_type(self, type: int) -> 'PivotList':
        '''Function to get all pivots from a certain type.

        Arguments:
            type : 1 or -1
        '''

        pl = [p for p in self.pivots if p.type == type]

        return PivotList(pivots=pl,
                         clist=self.clist,
                         slist=self.slist,
                         th_bounces=self.th_bounces)

    def print_pivots_dates(self) -> list:
        '''Function to generate a list with the datetimes of the different
          Pivots in PivotList'''

        datelist = []
        for p in self.pivots:
            datelist.append(p.candle.time)

        return datelist

    def get_score(self) -> float:
        '''Function to calculate the score after adding the score
        for each individual pivot'''

        tot_score = sum(p.score for p in self.pivots)
        return round(tot_score, 1)

    def get_avg_score(self) -> float:
        '''Function to calculate the avg score
        for all pivots in this PivotList.
        This calculation is done by dividing the
        total score by the number of pivots
        '''
        avg = mean(p.score for p in self.pivots)
        return round(avg, 1)

    def inarea_pivots(self, price: float, last_pivot: bool = True):
        '''
        Function to identify the pivots for which price is in the area
        defined by price+hr_pips and price-hr_pips

        A pivot is in the area when its candle's close is, or its low for a
        valley (type 1) or its high for a peak (type -1). Each pivot
        returned is a copy, with its 'pre' and 'aft' segments merged with
        their neighbours as set in pivots_params, and its score recalculated
        from the merged segments. The pivots and segments of this PivotList
        are left as they are.

        Arguments:
            price: price of the S/R area
            last_pivot: If True, then the last pivot will be considered as
                        it is part of the setup, wherever it is.

        Returns:
            PivotList with the pivots that are in the area centered at 'price'
        '''
        # get bounces in the horizontal SR area
        lower = substract_pips2price(self.clist.instrument,
                                     price,
                                     pivots_params.hr_pips)
        upper = add_pips2price(self.clist.instrument,
                               price,
                               pivots_params.hr_pips)

        p_logger.debug("SR U-limit: {0}; L-limit: {1}".format(round(upper, 4),
                                                              round(lower, 4)))

        pl = []
        for p in self.pivots:
            # always consider the last pivot in bounces.plist as in_area as
            # this part of the entry setup
            if p is self.pivots[-1] and last_pivot is True:
                # back to where the last run of candles into it began: the
                # search for the type of the leg into it
                adj_t = p.adjust_pivottime(clistO=self.clist, type=-p.type)
                newclist = self.clist.slice(start=self.clist.candles[0].time,
                                            end=adj_t)
                newp = PivotList(clist=newclist,
                                 th_bounces=self.th_bounces).pivots[-1]
                pl.append(self._merged(newp))
                continue
            # the close, and the low of a valley or the high of a peak
            parts = ("c", "l" if p.type == 1 else "h")
            if any(lower <= getattr(p.candle, part) <= upper
                   for part in parts):
                p_logger.debug(f"Pivot {p.candle.time} identified in area")
                pl.append(self._merged(p))

        return PivotList(clist=self.clist,
                         pivots=pl,
                         slist=self.slist,
                         th_bounces=self.th_bounces)

    def _merged(self, p: Pivot) -> Pivot:
        """A copy of 'p' whose 'pre' and 'aft' segments are merged with
        their neighbours in self.slist, as set in pivots_params, and whose
        score is recalculated from them. 'p' and its segments, which it
        shares with the neighbouring pivots, aren't changed."""
        new = Pivot(type=p.type, candle=p.candle, pre=copy.copy(p.pre),
                    aft=copy.copy(p.aft), score=p.score)
        if pivots_params.runmerge_pre is True and new.pre is not None:
            new.merge_pre(slist=self.slist,
                          n_candles=pivots_params.n_candles,
                          diff_th=pivots_params.diff_th)
        if pivots_params.runmerge_aft is True and new.aft is not None:
            new.merge_aft(slist=self.slist,
                          n_candles=pivots_params.n_candles,
                          diff_th=pivots_params.diff_th)
        new.score = new.calc_score()
        return new

    def calc_itrend(self):
        '''Function to calculate the datetime for the start of this CandleList,
        assuming that this CandleList is trending. This function will calculate
          the start of the trend by using the self.get_pivots function

        Returns:
            Merged Segment object containing the trend_i
        '''
        p_logger.debug("Running calc_itrend")
        # back to where the last run of candles into the last pivot began:
        # the search for the type of the leg into it
        last = self.pivots[-1]
        adj_t = last.adjust_pivottime(clistO=self.clist, type=-last.type)
        newclist = self.clist.slice(start=self.pivots[0].candle.time,
                                    end=adj_t)
        newp = PivotList(clist=newclist, th_bounces=self.th_bounces).pivots[-1]
        newp.merge_pre(slist=self.slist,
                       n_candles=pivots_params.n_candles,
                       diff_th=pivots_params.diff_th)
        p_logger.debug("Done calc_itrend")
        return newp.pre

    def plot_pivots(self, outfile_prices: str, outfile_rsi: str):
        '''Function to plot all pivots that are in the area

        Arguments:
            outfile_prices : Output file for prices plot.
            outfile_rsi : Output file for rsi plot.
        '''
        p_logger.debug("Running plot_pivots")

        prices, rsi, datetimes = ([] for i in range(3))
        for c in self.clist.candles:
            prices.append(c.c)
            rsi.append(c.rsi)
            datetimes.append(c.time)

        # plotting the rsi values
        fig_rsi = plt.figure(figsize=gparams.size)
        ax_rsi = plt.axes()
        ax_rsi.plot(datetimes, rsi, color="black")
        fig_rsi.savefig(outfile_rsi, format='png')

        # plotting the prices for part
        fig = plt.figure(figsize=gparams.size)
        ax = plt.axes()
        ax.plot(datetimes, prices, color="black")

        for p in self.pivots:
            dt = p.candle.time
            ix = datetimes.index(dt)
            # prepare the plot for 'pre' segment
            if p.pre is not None:
                ix_pre_s = datetimes.index(p.pre.start())
                plt.scatter(datetimes[ix_pre_s], prices[ix_pre_s],
                            s=200, c='green', marker='v')
            # prepare the plot for 'aft' segment
            if p.aft is not None:
                ix_aft_e = datetimes.index(p.aft.end())
                plt.scatter(datetimes[ix_aft_e], prices[ix_aft_e],
                            s=200, c='red', marker='v')
            # plot
            plt.scatter(datetimes[ix], prices[ix], s=50)

        fig.savefig(outfile_prices, format='png')

        p_logger.debug("plot_pivots Done")

    def pivots_report(self, outfile: str) -> str:
        """Function to generate a report of the pivots in the PivotList

        Arguments:
            outfile : Path to file with report

        Returns:
            file with PivotList report with Pivots information.
             This file will have the following format:
             #pre.start|p.candle.time|p.aft.end
        """
        f = open(outfile, 'w')
        f.write("#pre.start|p.candle['time']|p.aft.end\n")
        for p in self.pivots:
            if p.pre is None and p.aft is not None:
                f.write("{0}|{1}|{2}\n".format("n.a.",
                                               p.candle.time, p.aft.end()))
            elif p.pre is not None and p.aft is not None:
                f.write("{0}|{1}|{2}\n".format(p.pre.start(),
                                               p.candle.time, p.aft.end()))
            elif p.pre is not None and p.aft is None:
                f.write("{0}|{1}|{2}\n".format(p.pre.start(),
                                               p.candle.time, "n.a."))
        f.close

        return outfile

    def __str__(self):
        sb = []
        for key in self.__slots__:
            if hasattr(self, key):
                sb.append("{key}='{value}'".format(key=key,
                                                   value=getattr(self, key)))
        return ', '.join(sb)

    def __repr__(self):
        return self.__str__()
