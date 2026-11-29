"""Tests for how open trades move their stop-loss and how a run ends."""
import datetime

import pytest

import forex.trading_journal.open_trade as open_trade_module
from forex.candle import Candle
from forex.params import trade_management_params
from forex.trading_journal.open_trade import OpenTrade, UnawareTrade


def make_candles(lows_highs):
    """H8 candles with the given (low, high); the middle point follows them"""
    start = datetime.datetime(2019, 4, 18, 5)
    return [Candle(time=(start + datetime.timedelta(hours=8 * i)).isoformat(),
                   o=low, h=high, c=high, l=low)
            for i, (low, high) in enumerate(lows_highs)]


@pytest.fixture
def make_trade(monkeypatch):
    """Build an OpenTrade whose trade-management candles the test sets"""
    # keep 'preceding_candles' as the test sets them
    monkeypatch.setattr(OpenTrade, "append_trademanagement_candles",
                        lambda self, d, fraction: None)

    def make(type, entry, SL, TP, candles):
        trade = OpenTrade(start="2019-04-17 22:00:00", pair="AUD_USD",
                          timeframe="D", type=type, SR=entry, entry=entry,
                          SL=SL, TP=TP, init_clist=False)
        trade.preceding_candles = make_candles(candles)
        return trade
    return make


D = datetime.datetime(2019, 4, 19, 21)

# candles falling against a long trade, all lows above the current SL
FALLING = [(0.6960, 0.6990), (0.6950, 0.6980), (0.6940, 0.6970)]
# candles rising against a short trade, all highs below the current SL
RISING = [(0.7010, 0.7040), (0.7020, 0.7050), (0.7030, 0.7060)]


def test_long_SL_tightens_when_candles_go_against(make_trade):
    trade = make_trade("long", entry=0.7000, SL=0.6900, TP=0.7200,
                       candles=FALLING)
    trade.process_trademanagement(d=D, fraction=3)
    # 10 pips below the lowest low
    assert trade.SL.price == pytest.approx(0.6930)


def test_short_SL_tightens_when_candles_go_against(make_trade):
    trade = make_trade("short", entry=0.7000, SL=0.7100, TP=0.6800,
                       candles=RISING)
    trade.process_trademanagement(d=D, fraction=3)
    # 10 pips above the highest high
    assert trade.SL.price == pytest.approx(0.7070)


def test_SL_kept_when_candles_go_with_the_trade(make_trade):
    trade = make_trade("long", entry=0.7000, SL=0.6900, TP=0.7200,
                       candles=RISING)
    trade.process_trademanagement(d=D, fraction=3)
    assert trade.SL.price == 0.6900


def test_SL_moves_regardless_of_direction_without_check(make_trade):
    """TrackingTrade calls process_trademanagement with check_against=False"""
    trade = make_trade("long", entry=0.7050, SL=0.6900, TP=0.7200,
                       candles=RISING)
    trade.process_trademanagement(d=D, fraction=3, check_against=False)
    assert trade.SL.price == pytest.approx(0.7000)


def test_SL_never_loosens(make_trade):
    # the proposed SL (10 pips under 0.6850) is further away than the current
    trade = make_trade("long", entry=0.7000, SL=0.6900, TP=0.7200,
                       candles=[(0.6870, 0.6990), (0.6860, 0.6980),
                                (0.6850, 0.6970)])
    trade.process_trademanagement(d=D, fraction=3)
    assert trade.SL.price == 0.6900


def test_SL_not_reviewed_before_enough_candles(make_trade):
    trade = make_trade("long", entry=0.7000, SL=0.6900, TP=0.7200,
                       candles=FALLING[:2])
    trade.process_trademanagement(d=D, fraction=3)
    assert trade.SL.price == 0.6900
    assert len(trade.preceding_candles) == 2


@pytest.mark.parametrize("strategy,remaining", [("wipe", 0), ("queue", 2)])
def test_preceding_candles_after_review(make_trade, monkeypatch, strategy,
                                        remaining):
    monkeypatch.setattr(trade_management_params, "preceding_clist_strat",
                        strategy)
    trade = make_trade("long", entry=0.7000, SL=0.6900, TP=0.7200,
                       candles=FALLING)
    trade.process_trademanagement(d=D, fraction=3)
    assert len(trade.preceding_candles) == remaining
    if strategy == "queue":
        # the oldest candle is the one dropped
        assert trade.preceding_candles[0].l == FALLING[1][0]


# Full runs on the 2019 AUD_USD data, with the SL and TP far away so neither
# is hit

def far_trade(clO_pickled, clOH8_2019_pickled):
    return UnawareTrade(start="2019-04-17 22:00:00", pair="AUD_USD",
                        timeframe="D", type="short", SR=0.71600,
                        entry=0.71433, SL=0.80000, TP=0.50000,
                        clist=clO_pickled, clist_tm=clOH8_2019_pickled,
                        connect=False)


def test_run_gives_up_after_numperiods(monkeypatch, clO_pickled,
                                       clOH8_2019_pickled):
    monkeypatch.setattr(trade_management_params, "numperiods", 3)
    trade = far_trade(clO_pickled, clOH8_2019_pickled)
    trade.initialise(connect=False)
    assert trade.entered
    trade.run()
    assert trade.outcome == "n.a."
    assert trade.end == "n.a."
    assert isinstance(trade.pips, float)


def test_run_stops_at_today(monkeypatch, clO_pickled, clOH8_2019_pickled):
    """A trade still open today has outcome 'future'"""
    class FakeDatetime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2019, 4, 24, 12, 0)

    monkeypatch.setattr(open_trade_module, "datetime", FakeDatetime)
    trade = far_trade(clO_pickled, clOH8_2019_pickled)
    trade.initialise(connect=False)
    trade.run()
    assert trade.outcome == "future"
    assert trade.pips == "n.a."
    assert trade.end == "n.a."


def test_fetch_candle_returns_sunday_candles(clO_pickled):
    """OANDA dates daily candles by their open: Monday's session opens on
    Sunday evening UTC, so 1 in 5 daily candles is dated Sunday"""
    trade = OpenTrade(start="2019-04-17 22:00:00", pair="AUD_USD",
                      timeframe="D", type="short", SR=0.71600, entry=0.71433,
                      SL=0.72187, RR=1.5, clist=clO_pickled, connect=False)
    sunday = datetime.datetime(2019, 4, 21, 21)
    assert sunday.weekday() == 6
    candle = trade.fetch_candle(sunday)
    assert candle is not None and candle.time == sunday


def test_fetch_candle_saturday_without_candle_skips_api(monkeypatch,
                                                         clO_pickled):
    import forex.trading_journal.open_trade as module

    def no_api(*args, **kwargs):
        raise AssertionError("the API must not be called for a Saturday")

    monkeypatch.setattr(module.Connect, "fetch_candle", no_api)
    trade = OpenTrade(start="2019-04-17 22:00:00", pair="AUD_USD",
                      timeframe="D", type="short", SR=0.71600, entry=0.71433,
                      SL=0.72187, RR=1.5, clist=clO_pickled, connect=True)
    assert trade.fetch_candle(datetime.datetime(2019, 4, 20, 21)) is None


# Every strategy: the end-of-run paths

from forex.candle import CandleList
from forex.trading_journal.open_trade import (AwareTrade, BreakEvenTrade,
                                              TrackingAwareTrade,
                                              TrackingTrade)

ALL_STRATEGIES = [UnawareTrade, AwareTrade, BreakEvenTrade, TrackingTrade,
                  TrackingAwareTrade]


def far(cls, clist, clist_tm):
    """A short trade whose SL and TP are too far away to be hit"""
    return cls(start="2019-04-17 22:00:00", pair="AUD_USD", timeframe="D",
               type="short", SR=0.71600, entry=0.71433, SL=0.80000,
               TP=0.50000, clist=clist, clist_tm=clist_tm, connect=False)


@pytest.mark.parametrize("cls", ALL_STRATEGIES)
def test_every_strategy_gives_up_after_numperiods(monkeypatch, cls,
                                                  clO_pickled,
                                                  clOH8_2019_pickled):
    monkeypatch.setattr(trade_management_params, "numperiods", 3)
    trade = far(cls, clO_pickled, clOH8_2019_pickled)
    trade.initialise(connect=False)
    trade.run()
    assert trade.outcome == "n.a."
    # exits at the close of the 3rd candle: 17, 18 and 21 April
    assert trade.exit == 0.71353


@pytest.mark.parametrize("cls", ALL_STRATEGIES)
def test_missing_candle_does_not_count(monkeypatch, cls, clO_pickled,
                                       clOH8_2019_pickled):
    monkeypatch.setattr(trade_management_params, "numperiods", 3)
    gap = CandleList(instrument="AUD_USD", granularity="D",
                     candles=[c for c in clO_pickled.candles
                              if c.time != datetime.datetime(2019, 4, 18, 21)])
    trade = far(cls, gap, clOH8_2019_pickled)
    trade.initialise(connect=False)
    trade.run()
    assert trade.outcome == "n.a."
    # without 18 April, the 3 candles are 17, 21 and 22 April
    assert trade.exit == 0.71022


@pytest.mark.parametrize("cls", ALL_STRATEGIES)
def test_run_past_the_end_of_clist_raises(cls, clO_pickled,
                                          clOH8_2019_pickled):
    short = clO_pickled.slice(start=datetime.datetime(2019, 1, 1, 22),
                              end=datetime.datetime(2019, 4, 23, 21))
    trade = far(cls, short, clOH8_2019_pickled)
    trade.initialise(connect=False)
    with pytest.raises(ValueError, match="No candle is available"):
        trade.run()


# TrackingAwareTrade moves the SL like TrackingTrade, but only while the
# trade is in profit

@pytest.mark.parametrize("ix,expected", [
    (0, ("success", 114.0, datetime.datetime(2019, 4, 23, 21))),
    (1, ("failure", -17.0, datetime.datetime(2019, 5, 20, 21))),
    # in loss early on, so the SL stays wider than TrackingTrade's (-24)
    (2, ("failure", -56.0, datetime.datetime(2019, 7, 23, 21))),
    # waiting for profit before tightening avoids TrackingTrade's -40
    (3, ("failure", 74.0, datetime.datetime(2019, 9, 16, 21))),
])
def test_tracking_aware_trade_run(ix, expected, clO_pickled,
                                  clOH8_2019_pickled):
    from data_for_tests import trades_entered

    features = ["start", "pair", "timeframe", "type", "SR", "SL", "entry"]
    trade = TrackingAwareTrade(**dict(zip(features, trades_entered[ix])),
                               RR=1.5, clist=clO_pickled,
                               clist_tm=clOH8_2019_pickled, connect=False)
    trade.initialise()
    trade.run()
    assert (trade.outcome, trade.pips, trade.end) == expected


# Price moves before the entry is reached don't count

from forex.trading_journal.open_trade import FixedTrade


@pytest.mark.parametrize("cls", ALL_STRATEGIES + [FixedTrade])
def test_tp_before_entry_is_ignored(cls):
    start = datetime.datetime(2019, 4, 15, 21)
    rows = [(0.7200, 0.7350, 0.7150, 0.7300),   # reaches the TP, not the entry
            (0.7150, 0.7160, 0.7050, 0.7080),   # entry reached
            (0.7080, 0.7090, 0.6850, 0.6870)]   # SL
    clist = CandleList(instrument="AUD_USD", granularity="D", candles=[
        Candle(time=(start + datetime.timedelta(days=i)).isoformat(),
               o=o, h=h, l=l, c=c) for i, (o, h, l, c) in enumerate(rows)])
    trade = cls(start=start.isoformat(sep=" "), pair="AUD_USD", timeframe="D",
                type="long", SR=0.71, entry=0.7100, SL=0.6900, TP=0.7300,
                clist=clist,
                clist_tm=CandleList(instrument="AUD_USD", granularity="H8"),
                connect=False)
    trade.initialise(connect=False)
    assert trade.entry_date == start + datetime.timedelta(days=1)
    trade.run()
    assert (trade.outcome, trade.pips) == ("failure", -200.0)


def test_both_hit_defaults_to_sl():
    candle = Candle(time="2019-04-16T21:00:00", o=0.71, h=0.735, l=0.685, c=0.70)
    trade = FixedTrade(start="2019-04-15 21:00:00", pair="AUD_USD",
                       timeframe="D", type="long", SR=0.71, entry=0.7100,
                       SL=0.6900, TP=0.7300, init_clist=False)
    trade.calculate_overlap(candle)
    assert (trade.outcome, trade.both_hit) == ("failure", True)

    trade = FixedTrade(start="2019-04-15 21:00:00", pair="AUD_USD",
                       timeframe="D", type="long", SR=0.71, entry=0.7100,
                       SL=0.6900, TP=0.7300, init_clist=False)
    trade.resolve_both_hit = lambda t, c: "TP"
    trade.calculate_overlap(candle)
    assert (trade.outcome, trade.both_hit) == ("success", True)
