"""Tests for running a trading journal from a .csv or .xlsx file."""
import datetime as dt

import pandas as pd
import pytest

import forex.trading_journal.journal_runner as runner
from forex.api.oanda.connect import OandaAPIError
from forex.candle import Candle, CandleList
from forex.trading_journal.journal_runner import (CandleFetcher, JournalError,
                                                  load_journal, main,
                                                  run_journal, summarise)
from datadir import DATA_DIR

HEADER = "pair,timeframe,start,type,entry,SL,TP,RR,strat\n"


@pytest.fixture(autouse=True)
def utc_journals(monkeypatch):
    """The made-up trades and the sample journal in these tests are written
    in UTC; the default time zone for journals is UK time. Tests of time
    zones set it explicitly."""
    from forex.params import tjournal_params

    monkeypatch.setattr(tjournal_params, "timezone", "UTC")


def write_csv(tmp_path, body, header=HEADER, name="journal.csv"):
    path = tmp_path / name
    path.write_text(header + body)
    return path


# Loading and checking a journal

def test_load_csv(tmp_path):
    path = write_csv(tmp_path, " AUD_USD , D ,2019-04-17 22:00:00, Short ,"
                               "0.71433,0.72187,n.a.,1.5,counter\n")
    df = load_journal(path)
    row = df.iloc[0]
    assert (row["pair"], row["timeframe"], row["type"]) == ("AUD_USD", "D", "short")
    assert row["start"] == dt.datetime(2019, 4, 17, 22)
    assert pd.isna(row["TP"]) and row["RR"] == 1.5
    assert row["strat"] == "counter"


def test_load_xlsx(tmp_path):
    path = tmp_path / "journal.xlsx"
    pd.DataFrame({"pair": ["AUD_USD"], "timeframe": ["D"],
                  "start": [dt.datetime(2019, 4, 17, 22)], "type": ["short"],
                  "entry": [0.71433], "SL": [0.72187], "TP": [0.7030]}
                 ).to_excel(path, sheet_name="trading_journal", index=False)
    df = load_journal(path)
    assert len(df) == 1 and pd.isna(df.iloc[0]["RR"])


def test_load_reports_missing_columns(tmp_path):
    path = write_csv(tmp_path, "D,2019-04-17 22:00:00,short,0.7,0.72\n",
                     header="timeframe,start,type,entry,SL\n")
    with pytest.raises(JournalError, match="missing column.*pair.*TP or RR"):
        load_journal(path)


def test_load_reports_every_bad_row(tmp_path):
    path = write_csv(tmp_path,
                     "AUD_USD,D,2019-04-17 22:00:00,short,0.71433,0.72187,0.703,,c\n"
                     "AUDUSD,W,17/04/2019,sideways,abc,,,,c\n"
                     "AUD_USD,D,2019-04-17 22:00:00,long,0.71433,0.72187,0.703,,c\n"
                     "AUD_USD,H4,2019-04-17 22:00:00,short,0.71433,0.72187,,,c\n")
    with pytest.raises(JournalError) as err:
        load_journal(path)
    message = str(err.value)
    # row 2 is fine: problems are reported by spreadsheet row
    assert "row 2" not in message
    for expected in ["row 3: pair must look like AUD_USD",
                     "row 3: timeframe must be D or H<hours>",
                     "row 3: type must be long or short",
                     "row 3: start must be a date and time",
                     "row 3: entry must be a number",
                     "row 3: SL is missing",
                     "row 3: give a TP or an RR",
                     "row 4: SL must be below the entry for a long trade",
                     "row 4: TP must be above the entry for a long trade",
                     "row 5: give a TP or an RR"]:
        assert expected in message


def test_load_rejects_other_file_types(tmp_path):
    path = tmp_path / "journal.txt"
    path.write_text("x")
    with pytest.raises(JournalError, match="expected a .csv or .xlsx"):
        load_journal(path)


# Fetching candles in bulk

def daily(start, closes, pair="AUD_USD"):
    """Daily candles opening at 'start', one per day, with flat prices"""
    return CandleList(instrument=pair, granularity="D", candles=[
        Candle(time=(start + dt.timedelta(days=i)).isoformat(),
               o=c, h=c, l=c, c=c) for i, c in enumerate(closes)])


def fake_api(monkeypatch, latest=dt.datetime(2030, 1, 1)):
    """Replace Connect.query with one serving a daily candle every day up to
    'latest'. Returns the list of (start, count) it was asked for."""
    asked = []

    def fake_query(self, start, end=None, count=None, raise_errors=False,
                   price="M"):
        assert end is None and count, "only start + count is used"
        assert raise_errors, "bulk downloads must ask for errors to be raised"
        asked.append((start, count))
        s = dt.datetime.fromisoformat(start)
        days = max(0, min(count, (latest - s).days + 1))
        return daily(s, [0.7] * days)

    monkeypatch.setattr(runner.Connect, "query", fake_query)
    return asked


def test_fetcher_downloads_in_chunks_and_once(monkeypatch):
    asked = fake_api(monkeypatch)
    monkeypatch.setattr(runner, "CHUNK_CANDLES", 10)
    fetcher = CandleFetcher()
    start = dt.datetime(2019, 1, 1, 22)
    clist = fetcher.candles("AUD_USD", "D", start, start + dt.timedelta(days=24))
    assert len(clist.candles) == 25
    # 25 days in chunks of 10 candles, each starting after the last
    assert asked == [("2019-01-01T22:00:00", 10), ("2019-01-11T22:00:00", 10),
                     ("2019-01-21T22:00:00", 5)]
    # a range inside one already fetched is served from memory
    fetcher.candles("AUD_USD", "D", start + dt.timedelta(days=5),
                    start + dt.timedelta(days=9))
    assert fetcher.requests == 3


def test_fetcher_one_request_for_a_small_range(monkeypatch):
    asked = fake_api(monkeypatch)
    fetcher = CandleFetcher()
    start = dt.datetime(2019, 1, 1, 22)
    fetcher.candles("AUD_USD", "D", start, start + dt.timedelta(days=74))
    assert asked == [("2019-01-01T22:00:00", 75)]


def test_fetcher_stops_at_the_latest_price(monkeypatch):
    """Near the present (or at the weekend) fewer candles come back than
    asked for: that's the end of the data, not an error"""
    latest = dt.datetime(2019, 1, 10, 22)
    asked = fake_api(monkeypatch, latest=latest)
    monkeypatch.setattr(runner, "CHUNK_CANDLES", 5)
    fetcher = CandleFetcher()
    clist = fetcher.candles("AUD_USD", "D", dt.datetime(2019, 1, 1, 22),
                            dt.datetime(2019, 3, 1, 22))
    assert clist.candles[-1].time == latest
    # 1-5 and 6-10 January come back full; the 3rd, empty, reply shows the
    # data has ended
    assert [start[:10] for start, _ in asked] == ["2019-01-01", "2019-01-06",
                                                  "2019-01-11"]
    assert fetcher.requests == len(asked)


@pytest.mark.parametrize("workers", [1, 4])
def test_fetcher_prefetch(monkeypatch, workers):
    """prefetch keeps what candles() would, with one download per range
    not held yet, however many run at the same time"""
    asked = fake_api(monkeypatch)
    monkeypatch.setattr(runner.apiparams, "max_workers", workers)
    monkeypatch.setattr(runner, "CHUNK_CANDLES", 10)
    start = dt.datetime(2019, 1, 1, 22)
    ranges = [("AUD_USD", "D", start, start + dt.timedelta(days=24)),
              ("EUR_USD", "D", start, start + dt.timedelta(days=4)),
              ("AUD_USD", "D", start + dt.timedelta(days=100),
               start + dt.timedelta(days=104))]
    fetcher = CandleFetcher()
    fetcher.add(daily(start, [0.7] * 5, pair="GBP_USD"))
    fetcher.prefetch(ranges + [("GBP_USD", "D", start,
                                start + dt.timedelta(days=4))])
    # 3 + 1 + 1 requests, in any order; GBP_USD is held already
    assert fetcher.requests == 5
    day = lambda n: (start + dt.timedelta(days=n)).isoformat()   # noqa: E731
    assert sorted(asked) == sorted([(day(0), 10), (day(10), 10), (day(20), 5),
                                    (day(0), 5), (day(100), 5)])

    sequential = CandleFetcher()
    for pair, tf, s, e in ranges:
        sequential.candles(pair, tf, s, e)
    for pair, tf, s, e in ranges:
        assert ([c.time for c in fetcher.candles(pair, tf, s, e).candles]
                == [c.time for c in sequential.candles(pair, tf, s, e).candles])
    assert fetcher.requests == 5   # all served from memory now


def test_fetcher_prefetch_raises_a_failed_download(monkeypatch):
    """An error in one download is raised, and nothing is kept for it"""
    fake_api(monkeypatch)
    real = runner.Connect.query

    def failing(self, start, **kwargs):
        if self.instrument == "EUR_USD":
            raise OandaAPIError("HTTP 400")
        return real(self, start, **kwargs)

    monkeypatch.setattr(runner.Connect, "query", failing)
    start = dt.datetime(2019, 1, 1, 22)
    fetcher = CandleFetcher()
    with pytest.raises(OandaAPIError):
        fetcher.prefetch([("AUD_USD", "D", start, start + dt.timedelta(days=4)),
                          ("EUR_USD", "D", start, start + dt.timedelta(days=4))])
    assert not fetcher._has(("EUR_USD", "D"), start,
                            start + dt.timedelta(days=4))


def test_fetcher_prefetch_needs_a_worker(monkeypatch):
    monkeypatch.setattr(runner.apiparams, "max_workers", 0)
    with pytest.raises(ValueError, match="max_workers"):
        CandleFetcher().prefetch([])


def test_fetcher_never_asks_for_the_future(monkeypatch):
    asked = fake_api(monkeypatch)
    fetcher = CandleFetcher()
    fetcher.candles("AUD_USD", "D", fetcher.now - dt.timedelta(days=3),
                    fetcher.now + dt.timedelta(days=30))
    # the range is cut at "now", and only a start and a count are sent
    assert [count for _, count in asked] == [4]


# Replaying trades on made-up candles (no API calls)

START = dt.datetime(2019, 4, 15, 21)   # a Monday


def candles(rows, start=START, step=dt.timedelta(days=1), granularity="D"):
    """Candles from (o, h, l, c) rows"""
    return CandleList(instrument="AUD_USD", granularity=granularity, candles=[
        Candle(time=(start + step * i).isoformat(), o=o, h=h, l=l, c=c)
        for i, (o, h, l, c) in enumerate(rows)])


def offline_fetcher(*clists):
    """A fetcher that already holds 'clists' and won't call the API. Pairs
    given no 1-minute candles get none, so whole candles are used; pairs
    given no daily candles get none, so there's no daily divergence and no
    break of the SR; pairs given no 5-minute candles get none, so no sudden
    moves are looked for. The candles cover 1970 to 2030: breaks are looked
    for 10000 days back."""
    fetcher = CandleFetcher()
    for clist in clists:
        fetcher.add(clist, start=dt.datetime(1970, 1, 1),
                    end=dt.datetime(2030, 1, 1))
    for pair in {c.instrument for c in clists}:
        for granularity in ("M1", "D", "M5"):
            if not any(c.instrument == pair and c.granularity == granularity
                       for c in clists):
                fetcher.add(CandleList(instrument=pair, granularity=granularity),
                            start=dt.datetime(1970, 1, 1),
                            end=dt.datetime(2030, 1, 1))
    return fetcher


def run_rows(tmp_path, body, fetcher, **kwargs):
    return run_journal(write_csv(tmp_path, body), fetcher=fetcher, **kwargs)


LONG = "AUD_USD,D,2019-04-15 21:00:00,long,0.7100,0.6900,0.7300,,c\n"
FLAT = (0.7150, 0.7160, 0.7140, 0.7150)   # touches none of the prices above


def test_tp_hit(tmp_path):
    fetcher = offline_fetcher(candles([
        (0.7100, 0.7120, 0.7090, 0.7110),   # entry reached
        FLAT,
        (0.7200, 0.7310, 0.7190, 0.7300),   # TP
    ]))
    r = run_rows(tmp_path, LONG, fetcher).iloc[0]
    assert (r["entered"], r["exit_reason"], r["pips"]) == (True, "TP", 200.0)
    assert r["entry_time"] == START
    assert r["exit_time"] == START + dt.timedelta(days=2)
    assert r["exit_price"] == 0.73


def test_sl_hit(tmp_path):
    fetcher = offline_fetcher(candles([
        (0.7100, 0.7120, 0.7090, 0.7110),
        (0.7000, 0.7010, 0.6880, 0.6890),   # SL
    ]))
    r = run_rows(tmp_path, LONG, fetcher).iloc[0]
    assert (r["exit_reason"], r["pips"], r["exit_price"]) == ("SL", -200.0, 0.69)


def test_moves_before_entry_do_not_count(tmp_path):
    fetcher = offline_fetcher(candles([
        (0.7200, 0.7350, 0.7150, 0.7300),   # reaches the TP, not the entry
        (0.7150, 0.7160, 0.7050, 0.7080),   # entry reached
        (0.7080, 0.7090, 0.6850, 0.6870),   # SL
    ]))
    r = run_rows(tmp_path, LONG, fetcher).iloc[0]
    assert r["entry_time"] == START + dt.timedelta(days=1)
    assert (r["exit_reason"], r["pips"]) == ("SL", -200.0)


def test_not_entered(tmp_path):
    fetcher = offline_fetcher(candles([FLAT, FLAT, FLAT, FLAT]))
    r = run_rows(tmp_path, LONG, fetcher, expires=2).iloc[0]
    assert (r["entered"], r["exit_reason"]) == (False, "not_entered")
    assert pd.isna(r["pips"])


def test_timeout(tmp_path):
    fetcher = offline_fetcher(candles(
        [(0.7100, 0.7120, 0.7090, 0.7110)] + [FLAT] * 10))
    r = run_rows(tmp_path, LONG, fetcher, max_candles=5).iloc[0]
    assert r["exit_reason"] == "timeout"
    # exits at the close of the 5th candle, counting the entry candle
    assert r["exit_price"] == FLAT[3] and r["pips"] == 50.0


def test_start_inside_a_candle_is_aligned(tmp_path):
    """A daily trade started at 14:00 belongs to the candle that opened at
    21:00 the day before"""
    fetcher = offline_fetcher(candles([
        (0.7100, 0.7120, 0.7090, 0.7110),
        (0.7200, 0.7310, 0.7190, 0.7300),
    ]))
    body = LONG.replace("2019-04-15 21:00:00", "2019-04-16 14:00:00")
    r = run_rows(tmp_path, body, fetcher).iloc[0]
    assert r["entry_time"] == START and r["exit_reason"] == "TP"


# One candle touching both the SL and the TP

BOTH = (0.7100, 0.7350, 0.6850, 0.7000)


def hourly(rows):
    return candles(rows, start=START + dt.timedelta(days=1),
                   step=dt.timedelta(hours=1), granularity="H1")


@pytest.mark.parametrize("first,reason,pips", [
    ((0.7200, 0.7310, 0.7190, 0.7300), "TP", 200.0),
    ((0.7000, 0.7010, 0.6880, 0.6890), "SL", -200.0),
])
def test_both_hit_resolved_with_smaller_candles(tmp_path, first, reason, pips):
    fetcher = offline_fetcher(
        candles([(0.7100, 0.7120, 0.7090, 0.7110), BOTH]),
        hourly([FLAT, first, BOTH]))
    r = run_rows(tmp_path, LONG, fetcher).iloc[0]
    assert (r["exit_reason"], r["pips"]) == (reason, pips)
    # the results don't say that one candle touched both
    assert "both_hit" not in r.index


def test_both_hit_unresolved_counts_as_sl(tmp_path):
    # the hourly candles can't tell either: the SL is assumed first
    fetcher = offline_fetcher(
        candles([(0.7100, 0.7120, 0.7090, 0.7110), BOTH]),
        hourly([FLAT, BOTH]))
    r = run_rows(tmp_path, LONG, fetcher).iloc[0]
    assert r["exit_reason"] == "SL"


# Recent trades

def test_open_and_pending_trades(tmp_path):
    fetcher = CandleFetcher()
    # two daily candles ending yesterday, or earlier so that neither opens
    # on a Saturday: there are no Saturday candles, and Trade.initialise
    # skips Saturdays when looking for the entry
    first = fetcher.now.replace(hour=0, minute=0, second=0) - dt.timedelta(days=2)
    while 5 in (first.weekday(), (first + dt.timedelta(days=1)).weekday()):
        first -= dt.timedelta(days=1)
    recent = candles([(0.7100, 0.7120, 0.7090, 0.7110), FLAT], start=first)
    fetcher.add(recent, start=dt.datetime(2000, 1, 1), end=fetcher.now)
    # no 1-minute or 5-minute candles: the open trade's would change every day
    for granularity in ("M1", "M5"):
        fetcher.add(CandleList(instrument="AUD_USD", granularity=granularity),
                    start=dt.datetime(2000, 1, 1), end=fetcher.now)
    body = (f"AUD_USD,D,{recent.candles[0].time},long,0.7100,0.6900,0.7300,,c\n"
            f"AUD_USD,D,{recent.candles[1].time},long,0.7000,0.6900,0.7300,,c\n")
    results = run_rows(tmp_path, body, fetcher)
    assert results["exit_reason"].tolist() == ["open", "pending"]


# The sample journal, replayed from recorded OANDA responses

@pytest.fixture
def sample_csv(tmp_path):
    df = pd.read_excel(DATA_DIR + "/testCounter.xlsx", sheet_name="trading_journal")
    df.insert(0, "pair", df["id"].str.split(" ").str[0])
    path = tmp_path / "sample.csv"
    df.to_csv(path, index=False)
    return path


@pytest.mark.parametrize("strategy,expected", [
    ("fixed", [("TP", 208.0), ("TP", 142.0), ("TP", 444.0), ("SL", -75.0)]),
    # the same trades as the old engine gives
    ("unaware", [("TP", 208.0), ("TP", 142.0), ("SL", -133.0), ("SL", -75.0)]),
])
def test_sample_journal(sample_csv, strategy, expected):
    fetcher = CandleFetcher()
    results = run_journal(sample_csv, strategy=strategy, fetcher=fetcher)
    assert list(zip(results["exit_reason"], results["pips"])) == expected
    # 4 trades on 4 pairs: 1 request per pair and timeframe, including the
    # daily candles for the H12 trade's divergence and for each trade's
    # breaks, plus 1 more each for EUR_AUD's, as 4500 daily candles from the
    # start of its history in 2004 end before its trade, and for GBP_AUD's
    # H12 trend, as 4500 H12 candles from 2010 end in August 2018; 1 per
    # trade for the 1-minute candles of its entry candle, 1 per trade that
    # hit its SL for the candles after it, to tell whether it reversed, and
    # 1 per trade for its 5-minute candles, to find sudden moves
    sl_trades = sum(reason == "SL" for reason, _ in expected)
    assert fetcher.requests == ((7 if strategy == "fixed" else 11) + 4
                                + sl_trades + 4)


def test_summarise_by_strat(sample_csv):
    results = run_journal(sample_csv, fetcher=CandleFetcher())
    summary = summarise(results, by="strat")
    counter = summary.loc["counter"]
    assert (counter["trades"], counter["TP"], counter["SL"]) == (3, 2, 1)
    assert counter["win_rate"] == 66.67 and counter["pips"] == 275.0
    assert summarise(results).loc["all", "trades"] == 4


@pytest.mark.parametrize("suffix", [".csv", ".xlsx"])
def test_results_written(sample_csv, tmp_path, suffix):
    output = tmp_path / f"results{suffix}"
    run_journal(sample_csv, output=output, fetcher=CandleFetcher())
    read = pd.read_csv if suffix == ".csv" else pd.read_excel
    # as written: pandas would read a lone boolean as 0.0 in a float column
    written = read(output, dtype={runner.REVERSAL_COLUMNS[0]: object})
    expected = (runner.RESULT_COLUMNS
                + runner.DIVERGENCE_COLUMNS
                + [runner.IC_COLUMN, runner.CONG_COLUMN, runner.CONG_AFTER_START_COLUMN]
                + runner.BOUNCES_COLUMNS
                + runner.BREAK_COLUMNS
                + [runner.SMMA_COLUMN]
                + runner.TREND_COLUMNS
                + [runner.COUNTERTREND_COLUMN]
                + runner.PULLBACK_COLUMNS
                + [runner.PULLBACK_COLUMN, runner.RANGE_COLUMN]
                + runner.REVERSAL_COLUMNS
                + runner.SPIKE_COLUMNS)
    assert list(written.columns[-len(expected):]) == expected
    assert written["exit_reason"].tolist() == ["TP", "TP", "TP", "SL"]
    # on the trade's timeframe (H12 for the first trade, D for the others)
    # and on the daily chart
    assert written[runner.DIVERGENCE_COLUMNS].values.tolist() == [
        ["Y", "Y"], ["Y", "Y"], ["N", "N"], ["N", "N"]]
    assert pd.to_datetime(written[runner.IC_COLUMN]).dt.strftime(
        "%Y-%m-%d %H:%M").tolist() == ["2018-10-10 21:00", "2018-12-02 22:00",
                                       "2008-11-04 22:00", "2007-04-22 21:00"]
    # the trade's side takes control within 4 candles of the first three
    # ICs; the CAD_JPY short goes sideways or up for 13 candles, but hits its
    # SL in the 2nd, which ends the window
    assert written[runner.CONG_COLUMN].tolist() == [0, 0, 0, 0]
    # after the start's candle, no window reaches 3 candles either
    assert written[runner.CONG_AFTER_START_COLUMN].tolist() == [0, 0, 0, 0]
    # bounces off each SR in the 1000 candles before the start, and when;
    # NZD_USD crashed through its SR from above in October 2008, which is
    # no bounce
    assert written[runner.BOUNCES_COLUMNS[0]].tolist() == [0, 3, 0, 4]
    assert written[runner.BOUNCES_COLUMNS[1]].fillna("").tolist() == [
        "", "11/10/2015 21:00; 07/01/2016 22:00; 28/01/2016 22:00", "",
        "31/08/2006 21:00; 08/10/2006 21:00; 25/10/2006 21:00; 15/04/2007 21:00"]
    # the last clear break of each SR: GBP_AUD last closed above 1.87074 on
    # the day of the Brexit vote; EUR_AUD's 3 closes below 1.54123 in June
    # 2018 were a false break, so its last clear one is the 8 closes of
    # January 2018; CAD_JPY never closed above 105.967 between the start of
    # OANDA's history, in 2004, and the trade
    # EUR_AUD's break went on past one close back above its support
    assert written[runner.BREAK_COLUMNS[0]].tolist() == [841, 308, 17, 10000]
    assert pd.to_datetime(written[runner.BREAK_COLUMNS[1]]).dt.strftime(
        "%Y-%m-%d %H:%M").fillna("").tolist() == ["2016-06-22 21:00",
                                                  "2018-01-29 22:00",
                                                  "2008-10-20 21:00", ""]
    # the distance of the SMMA 200 from the price at each start, on the
    # trade's own timeframe: NZD_USD had crashed below it, which puts it far
    # on the short's SL side
    assert written[runner.SMMA_COLUMN].tolist() == [780.4, 107.5, -1355.8, 418.5]
    # the SMMA itself isn't written
    assert "smma_calc" not in written.columns
    # the trend into each SR, after its last break, up to its first test:
    # GBP_AUD rose to its resistance from 8 August 2018, 90 H12 candles, the
    # dip of 21 September a retrace; CAD_JPY from the low of the yen
    # carry-trade unwind in March 2007; NZD_USD's short rally after the 2008
    # crash took 3 days, and it broke its SR 17 days before
    # CAD_JPY rose from the April 2005 low to its SR in August 2006, tested
    # it until October and fell back to 97.505 in March 2007, a third of the
    # rise: a pullback between tests, not the trend's start
    assert written[runner.TREND_COLUMNS[0]].tolist() == [90, 38, 3, 460]
    assert pd.to_datetime(written[runner.TREND_COLUMNS[1]]).dt.strftime(
        "%Y-%m-%d %H:%M").tolist() == ["2018-08-08 21:00", "2018-10-10 21:00",
                                       "2008-10-26 21:00", "2005-04-28 21:00"]
    assert written[runner.TREND_COLUMNS[2]].tolist() == [1, 1, 1, 2]
    # GBP_AUD has a divergence, a long-held level and a long trend;
    # EUR_AUD's trend is 38 candles, short of 50, NZD_USD broke its SR 17
    # days before, and CAD_JPY has no divergence
    assert written[runner.COUNTERTREND_COLUMN].tolist() == ["Y", "N", "N", "N"]
    # the trend each trade goes with, up to its start: for the GBP_AUD short,
    # the fall from before the Brexit vote, 65% of which the rally to its SR
    # gave back, and whose line is long broken, falling below zero by 2018;
    # NZD_USD's short rally gave back 26% of the 2008 crash, without
    # breaking its trend line: the only pullback
    assert written[runner.PULLBACK_COLUMNS[0]].tolist() == [1234, 131, 100, 161]
    assert pd.to_datetime(written[runner.PULLBACK_COLUMNS[1]]).dt.strftime(
        "%Y-%m-%d %H:%M").tolist() == ["2016-05-25 21:00", "2018-06-03 21:00",
                                       "2008-07-14 21:00", "2006-10-25 21:00"]
    assert written[runner.PULLBACK_COLUMNS[2]].tolist() == [0.649, 0.874, 0.261,
                                                            0.991]
    assert written[runner.PULLBACK_COLUMNS[3]].tolist() == [
        "30/05/2016 21:00 2.03796; 14/09/2016 21:00 1.77177",
        "04/06/2018 21:00 1.52949; 19/08/2018 21:00 1.56330",
        "16/07/2008 21:00 0.77165; 28/09/2008 21:00 0.68480",
        "25/10/2006 21:00 105.995; 22/02/2007 22:00 104.595"]
    assert written[runner.PULLBACK_COLUMNS[4]].tolist() == [-0.08465, 1.61088,
                                                            0.63866, 103.888]
    assert written[runner.PULLBACK_COLUMNS[5]].tolist() == [993, 23, 0, 11]
    assert written[runner.PULLBACK_COLUMNS[6]].tolist() == ["N", "N", "N", "N"]
    assert written[runner.PULLBACK_COLUMN].tolist() == ["N", "N", "Y", "N"]
    # EUR_AUD's long: 3 bounces off a support broken 308 days before, a fall
    # of 38 candles into it, and 87% of the rise before given back, its line
    # broken 23 times. CAD_JPY's short has all that but a level never broken
    assert written[runner.RANGE_COLUMN].tolist() == ["N", "Y", "N", "N"]
    # sudden moves while each trade was open: GBP_AUD gapped 96 pips down,
    # towards the short's TP, when the market opened on 14 October 2018, to
    # half a pip from it; EUR_AUD jumped 105 pips up in 10 minutes, towards
    # the long's TP, when Australia's GDP came out below forecast on 5
    # December 2018. Both hit their TP later
    assert written[runner.SPIKE_COLUMNS[0]].tolist() == [1, 1, 0, 0]
    assert written[runner.SPIKE_COLUMNS[1]].fillna("").tolist() == [
        "14/10/2018 21:00 95.9 TP gap", "05/12/2018 00:30 105.2 TP", "", ""]
    assert written[runner.SPIKE_COLUMNS[2]].tolist() == ["N", "N", "N", "N"]
    # only the CAD_JPY short hit its SL, and the price didn't reverse to its TP
    reversed_ = written[runner.REVERSAL_COLUMNS[0]]
    # FALSE in Excel, False in a .csv file
    assert reversed_[:3].isna().all() and reversed_[3] in (False, "False")
    assert written[runner.REVERSAL_COLUMNS[1]].isna().all()


def test_unknown_strategy(sample_csv):
    with pytest.raises(ValueError, match="Unknown strategy"):
        run_journal(sample_csv, strategy="bogus")


# Command line

def test_cli(sample_csv, tmp_path, capsys):
    output = tmp_path / "out.csv"
    assert main([str(sample_csv), "-o", str(output), "--by", "strat"]) == 0
    printed = capsys.readouterr().out
    assert "counter" in printed and f"Results written to {output}" in printed
    assert len(pd.read_csv(output)) == 4


def test_cli_default_output_name(sample_csv):
    assert main([str(sample_csv)]) == 0
    assert (sample_csv.parent / "sample_results.csv").exists()


def test_cli_reports_bad_journal(tmp_path, capsys):
    path = write_csv(tmp_path, "AUD_USD,W,2019-04-17 22:00:00,short,0.7,0.72,,,c\n")
    assert main([str(path)]) == 1
    assert "timeframe must be D or H<hours>" in capsys.readouterr().err


# Download failures must not pass for "no candles"

def test_download_errors_are_raised(tmp_path, monkeypatch, capsys):
    from forex.api.oanda.connect import OandaAPIError

    def failing_query(self, start, end=None, count=None, raise_errors=False,
                      price="M"):
        assert raise_errors, "bulk downloads must ask for errors to be raised"
        raise OandaAPIError("OANDA returned HTTP 400")

    monkeypatch.setattr(runner.Connect, "query", failing_query)
    path = write_csv(tmp_path, LONG)
    with pytest.raises(OandaAPIError):
        run_journal(path)
    assert main([str(path)]) == 1
    assert "HTTP 400" in capsys.readouterr().err


def test_managed_strategy_needs_trade_management_candles(tmp_path):
    fetcher = offline_fetcher(
        candles([(0.7100, 0.7120, 0.7090, 0.7110), FLAT]),
        CandleList(instrument="AUD_USD", granularity="H8"))   # no H8 candles
    with pytest.raises(RuntimeError, match="No H8 candles for AUD_USD"):
        run_rows(tmp_path, LONG, fetcher, strategy="unaware")


# ids

def test_ids_kept_and_listed_first(tmp_path):
    fetcher = offline_fetcher(candles([(0.7100, 0.7120, 0.7090, 0.7110),
                                       (0.7200, 0.7310, 0.7190, 0.7300)]))
    path = write_csv(tmp_path, "c,AUD_USD,D,2019-04-15 21:00:00,long,0.7100,"
                               "0.6900,0.7300,,my trade 1\n"
                               "c,AUD_USD,D,2019-04-15 21:00:00,long,0.7100,"
                               "0.6900,0.7300,,\n",
                     header="strat,pair,timeframe,start,type,entry,SL,TP,RR,id\n")
    results = run_journal(path, fetcher=fetcher)
    assert list(results.columns[:3]) == ["id", "pair", "strat"]
    # a trade without an id gets "<pair> <YYYYMMDD>"
    assert results["id"].tolist() == ["my trade 1", "AUD_USD 20190415"]


def test_ids_made_when_there_is_no_id_column(tmp_path):
    fetcher = offline_fetcher(candles([(0.7100, 0.7120, 0.7090, 0.7110),
                                       (0.7200, 0.7310, 0.7190, 0.7300)]))
    results = run_rows(tmp_path, LONG, fetcher)
    assert results["id"].tolist() == ["AUD_USD 20190415"]


# Analysing one strategy from the journal

STRATS = ("strategy,pair,timeframe,start,type,entry,SL,TP\n"
          "breakout,AUD_USD,D,2019-04-15 21:00:00,long,0.7100,0.6900,0.7300\n"
          " Continuation ,AUD_USD,D,2019-04-16 21:00:00,long,0.7100,0.6900,0.7300\n"
          "BREAKOUT,AUD_USD,D,2019-04-17 21:00:00,long,0.7100,0.6900,0.7300\n")


def test_only_selects_one_strategy(tmp_path):
    path = write_csv(tmp_path, STRATS, header="")
    df = load_journal(path, only="breakout")
    # case is ignored; the index still gives the spreadsheet row (index + 2)
    assert df["strategy"].tolist() == ["breakout", "BREAKOUT"]
    assert df.index.tolist() == [0, 2]
    assert load_journal(path, only="continuation")["start"].tolist() == [
        dt.datetime(2019, 4, 16, 21)]
    assert len(load_journal(path, only=["breakout", "continuation"])) == 3


def test_only_checks_just_the_selected_trades(tmp_path):
    path = write_csv(tmp_path, STRATS + "breakout,AUDUSD,D,bad date,long,,,\n"
                                        "other,AUDUSD,W,bad date,long,,,\n",
                     header="")
    with pytest.raises(JournalError) as err:
        load_journal(path, only="breakout")
    message = str(err.value)
    # row 5 is a breakout trade: reported, with its spreadsheet row number
    assert "row 5: pair must look like AUD_USD" in message
    # row 6 belongs to another strategy: ignored
    assert "row 6" not in message
    assert len(load_journal(path, only="continuation")) == 1


def test_only_uses_strat_when_there_is_no_strategy_column(tmp_path):
    path = write_csv(tmp_path, LONG)   # HEADER's label column is 'strat'
    assert len(load_journal(path, only="c")) == 1


def test_only_with_a_named_column(tmp_path):
    path = write_csv(tmp_path, "AUD_USD,D,2019-04-15 21:00:00,long,0.71,0.69,0.73,x\n",
                     header="pair,timeframe,start,type,entry,SL,TP,setup\n")
    assert len(load_journal(path, only="x", strategy_column="setup")) == 1
    with pytest.raises(JournalError, match="no column named 'nope'"):
        load_journal(path, only="x", strategy_column="nope")
    with pytest.raises(JournalError, match="no strategy column"):
        load_journal(path, only="x")


def test_only_unknown_label_lists_the_labels(tmp_path):
    path = write_csv(tmp_path, STRATS, header="")
    with pytest.raises(JournalError,
                       match="no trades with strategy 'range'. The strategy "
                             "column has: BREAKOUT, Continuation, breakout"):
        load_journal(path, only="range")
    # among several labels, one with no trades is an error too: a typo
    with pytest.raises(JournalError,
                       match="no trades with strategy 'braekout' or 'range'"):
        load_journal(path, only=["continuation", "braekout", "range"])
    with pytest.raises(JournalError, match="no strategy labels"):
        load_journal(path, only=[])


def test_run_journal_only(sample_csv):
    results = run_journal(sample_csv, only="cont", fetcher=CandleFetcher())
    assert results["pair"].tolist() == ["NZD_USD"]
    assert results["exit_reason"].tolist() == ["TP"]


def test_cli_only(sample_csv, tmp_path, capsys):
    output = tmp_path / "out.csv"
    assert main([str(sample_csv), "-o", str(output), "--only", "counter"]) == 0
    assert pd.read_csv(output)["pair"].tolist() == ["GBP_AUD", "EUR_AUD", "CAD_JPY"]
    assert main([str(sample_csv), "--only", "range"]) == 1
    assert "no trades with strat 'range'" in capsys.readouterr().err


@pytest.mark.parametrize("only", [["--only", "counter", "cont"],
                                  ["--only", "counter", "--only", "cont"]])
def test_cli_only_several_labels(sample_csv, tmp_path, only):
    output = tmp_path / "out.csv"
    assert main([str(sample_csv), "-o", str(output), "--check"] + only) == 0
    assert len(pd.read_csv(output)) == 0
    assert main([str(sample_csv), "-o", str(output)] + only) == 0
    assert pd.read_csv(output)["pair"].tolist() == [
        "GBP_AUD", "EUR_AUD", "NZD_USD", "CAD_JPY"]


# Dates as they come out of spreadsheets

from forex.trading_journal.journal_runner import pair_from_id, parse_start


@pytest.mark.parametrize("value,expected", [
    ("2019-04-17 22:00:00", dt.datetime(2019, 4, 17, 22)),
    ("2019-04-17T22:00:00", dt.datetime(2019, 4, 17, 22)),
    ("17/04/2019 22:00:00", dt.datetime(2019, 4, 17, 22)),
    ("17/04/2019 22:00", dt.datetime(2019, 4, 17, 22)),
    ("15/04/25 19:11", dt.datetime(2025, 4, 15, 19, 11)),
    (" 15/04/25 19:11:05 ", dt.datetime(2025, 4, 15, 19, 11, 5)),
    # Excel date numbers: days since 30 Dec 1899, as text or as numbers
    (45658, dt.datetime(2025, 1, 1)),
    ("45945.53638", dt.datetime(2025, 10, 15, 12, 52, 23)),
    (46030.20833, dt.datetime(2026, 1, 8, 5, 0)),
    (dt.datetime(2019, 4, 17, 22), dt.datetime(2019, 4, 17, 22)),
    (pd.Timestamp("2019-04-17 22:00"), dt.datetime(2019, 4, 17, 22)),
])
def test_parse_start(value, expected):
    assert parse_start(value) == expected


@pytest.mark.parametrize("value", ["17 April 2019", "", "12345", "123456.7", None,
                                   True])
def test_parse_start_rejects(value):
    with pytest.raises(ValueError):
        parse_start(value)


def test_start_formats_and_year_check(tmp_path):
    path = write_csv(tmp_path,
                     "AUD_USD,D,15/04/25 19:11,long,0.71,0.69,0.73,,c\n"
                     "AUD_USD,D,45945.53638,long,0.71,0.69,0.73,,c\n"
                     "AUD_USD,D,26/08/0206 17:45:59,long,0.71,0.69,0.73,,c\n")
    with pytest.raises(JournalError) as err:
        load_journal(path)
    message = str(err.value)
    assert "row 4: start year 206 looks wrong" in message
    assert "row 2" not in message and "row 3" not in message


# Pairs taken from ids

@pytest.mark.parametrize("trade_id,pair", [
    ("AUDCAD 04SEP2025H8", "AUD_CAD"),
    ("audcad 04SEP2025H8", "AUD_CAD"),
    ("EUR_JPY 05SEP2025H8", "EUR_JPY"),
    ("GBPUSD  12SEP2025H8", "GBP_USD"),
    ("AUD_USD.bot", "AUD_USD"),
    ("UK 10Y Gilt 29AUG2025", "UK"),
    (None, None),
    ("  ", None),
])
def test_pair_from_id(trade_id, pair):
    assert pair_from_id(trade_id) == pair


def test_pair_taken_from_id_without_pair_column(tmp_path):
    path = write_csv(tmp_path,
                     "AUDCAD 04SEP2025H8,H8,04/09/25 07:34,short,0.9008,0.90383,0.8955\n"
                     "EUR_JPY 05SEP2025H8,H8,05/09/2025 14:12:00,short,172.679,173.375,171.416\n",
                     header="id,timeframe,start,type,entry,SL,TP\n")
    df = load_journal(path)
    assert df["pair"].tolist() == ["AUD_CAD", "EUR_JPY"]
    assert df["id"].tolist() == ["AUDCAD 04SEP2025H8", "EUR_JPY 05SEP2025H8"]


def test_empty_pair_cells_taken_from_id(tmp_path):
    path = write_csv(tmp_path,
                     "GBP_USD,AUDCAD 04SEP2025H8,H8,04/09/25 07:34,short,0.9008,0.90383,0.8955\n"
                     ",AUDCAD 04SEP2025H8,H8,04/09/25 07:34,short,0.9008,0.90383,0.8955\n",
                     header="pair,id,timeframe,start,type,entry,SL,TP\n")
    # a pair that's given is kept, even if the id says otherwise
    assert load_journal(path)["pair"].tolist() == ["GBP_USD", "AUD_CAD"]


def test_pair_from_id_problems_name_the_id(tmp_path):
    path = write_csv(tmp_path,
                     "UK 10Y Gilt 29AUG2025,D,29/08/25 10:00,long,90.1,89.5,91.0\n",
                     header="id,timeframe,start,type,entry,SL,TP\n")
    with pytest.raises(JournalError,
                       match=r"row 2: pair must look like AUD_USD, got 'UK' "
                             r"\(taken from id 'UK 10Y Gilt 29AUG2025'\)"):
        load_journal(path)


def test_no_pair_and_no_id(tmp_path):
    path = write_csv(tmp_path, "D,2019-04-17 22:00:00,short,0.7,0.72,0.69\n",
                     header="timeframe,start,type,entry,SL,TP\n")
    with pytest.raises(JournalError,
                       match=r"missing column\(s\): pair \(or an id that starts with it\)"):
        load_journal(path)


# Checking a journal without running it

from forex.trading_journal.journal_runner import (_date_in_id, check_journal,
                                                  format_problems)


@pytest.mark.parametrize("trade_id,expected", [
    ("AUD_USD 15APR2025H8", (dt.datetime(2025, 4, 15), "15APR2025")),
    ("EUR_AUD 4DEC2018D", (dt.datetime(2018, 12, 4), "4DEC2018")),
    ("GBP_USD 03SEPT2025H8", (dt.datetime(2025, 9, 3), "03SEPT2025")),
    ("EUR_JPY 03SSEP2025H8", (None, "03SSEP2025")),
    ("EUR_JPY 31FEB2025H8", (None, "31FEB2025")),
    ("AUD_USD.bot", (None, None)),
    (None, (None, None)),
])
def test_date_in_id(trade_id, expected):
    assert _date_in_id(trade_id) == expected


DATED = "id,pair,timeframe,start,end,type,entry,SL,TP\n"


def check_rows(tmp_path, body, **kwargs):
    return check_journal(write_csv(tmp_path, body, header=DATED), **kwargs)


def problems_of(problems):
    return [(r.row, r.column, r.level, r.problem) for r in problems.itertuples()]


def test_check_clean_journal(tmp_path):
    problems = check_rows(tmp_path,
        "AUD_USD 15APR2025H8,AUD_USD,H8,15/04/25 19:11,16/04/25 10:00,short,0.63441,0.6413,0.62455\n"
        # a daily candle opening the evening before belongs to the id's day
        "EUR_AUD 04DEC2018D,EUR_AUD,D,2018-12-03 22:00:00,,long,1.54334,1.53398,1.55752\n")
    assert problems.empty and problems.attrs["trades"] == 2
    assert format_problems(problems) == "No problems found in 2 trades."


def test_check_date_warnings(tmp_path):
    problems = check_rows(tmp_path,
        "EUR_AUD 06OCT2025H8,EUR_AUD,H8,07/10/25 13:49,08/10/25 14:01,short,1.77,1.78,1.75\n"
        "USDSGD 05JAN2026H8,USD_SGD,H8,46030.20833,,short,1.29,1.30,1.27\n"
        "EUR_JPY 03SSEP2025H8,EUR_JPY,H8,03/09/25 17:11,,short,172.6,173.0,171.7\n"
        "USD_CHF 10OCT2025H8,USD_CHF,H8,10/10/25 09:00,10/10//2025 13:00:00,short,0.80,0.81,0.79\n"
        "CADSGD 01APR2026H8,CAD_SGD,H8,01/04/2026 23:13,03/03/2026 13:29,short,0.92,0.93,0.91\n"
        "AUD_USD 12APR2025H8,AUD_USD,H8,12/04/25 10:00,,short,0.63,0.64,0.62\n"
        "AUD_USD 15APR2099H8,AUD_USD,H8,15/04/2026 10:00,01/01/1899 10:00,short,0.63,0.64,0.62\n")
    assert problems_of(problems) == [
        (2, "start", "warning", "start (07/10/2025) is 1 day after the date in the id (06OCT2025)"),
        (3, "start", "warning", "start (08/01/2026) is 3 days after the date in the id (05JAN2026)"),
        (4, "id", "warning", "the date in the id (03SSEP2025) isn't a valid date"),
        (5, "end", "warning", "end isn't a date and time, got '10/10//2025 13:00:00'"),
        (6, "end", "warning", "end (03/03/2026 13:29) is before start (01/04/2026 23:13)"),
        (7, "start", "warning", "start (Sat 12/04/2025 10:00) is when the market is closed"),
        (8, "start", "warning", "start (15/04/2026) is 26663 days before the date in the id (15APR2099)"),
        (8, "end", "warning", "end year 1899 looks wrong, got '01/01/1899 10:00'"),
    ]
    assert set(problems["level"]) == {"warning"}
    assert problems.loc[0, "value"] == "07/10/25 13:49"


def test_check_future_start(tmp_path):
    soon = (dt.datetime.now() + dt.timedelta(days=3)).replace(hour=12)
    soon += dt.timedelta(days=(0 - soon.weekday()) % 7)   # a Monday
    problems = check_rows(tmp_path,
        f"AUD_USD x,AUD_USD,H8,{soon:%d/%m/%Y %H:%M},,short,0.63,0.64,0.62\n")
    assert [p for p in problems["problem"]] == [
        f"start ({soon:%d/%m/%Y %H:%M}) is in the future"]


def test_check_lists_errors_and_warnings_together(tmp_path):
    problems = check_rows(tmp_path,
        "ZARJPY 26AUG2026H8,,H8,26/08/0206 17:45:59,,short,8.5,8.6,8.3\n"
        "UK 10Y Gilt 29AUG2025,,D,29/08/25 10:00,,long,90.1,89.5,91.0\n"
        "EUR_AUD 06OCT2025H8,EUR_AUD,H8,07/10/25 13:49,,short,1.77,1.78,1.75\n")
    assert problems_of(problems) == [
        (2, "start", "error", "start year 206 looks wrong, got '26/08/0206 17:45:59'"),
        (3, "pair", "error", "pair must look like AUD_USD, got 'UK' (taken from id 'UK 10Y Gilt 29AUG2025')"),
        (4, "start", "warning", "start (07/10/2025) is 1 day after the date in the id (06OCT2025)"),
    ]
    text = format_problems(problems)
    assert text.splitlines()[0] == "2 errors and 1 warning in 3 of 3 trades:"
    assert "    2  ZARJPY 26AUG2026H8     error    start year 206" in text


def test_warnings_do_not_stop_a_run(tmp_path):
    path = write_csv(tmp_path,
        "EUR_AUD 06OCT2025H8,EUR_AUD,H8,07/10/25 13:49,,short,1.77,1.78,1.75\n",
        header=DATED)
    assert len(load_journal(path)) == 1


def test_check_with_only(tmp_path):
    path = write_csv(tmp_path,
        "a,AUD_USD x,AUD_USD,H8,26/08/0206 17:45:59,short,0.63,0.64,0.62\n"
        "b,EUR_AUD 06OCT2025H8,EUR_AUD,H8,07/10/25 13:49,short,1.77,1.78,1.75\n",
        header="strategy,id,pair,timeframe,start,type,entry,SL,TP\n")
    problems = check_journal(path, only="b")
    assert problems["row"].tolist() == [3] and problems.attrs["trades"] == 1


# --check on the command line: no prices, no token

@pytest.fixture
def no_api(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("--check must not call the API")
    monkeypatch.setattr(runner.Connect, "query", fail)
    monkeypatch.delenv("TOKEN", raising=False)


def test_cli_check(tmp_path, capsys, no_api):
    path = write_csv(tmp_path,
        "ZARJPY 26AUG2026H8,ZAR_JPY,H8,26/08/0206 17:45:59,,short,8.5,8.6,8.3\n"
        "EUR_AUD 06OCT2025H8,EUR_AUD,H8,07/10/25 13:49,,short,1.77,1.78,1.75\n",
        header=DATED)
    output = tmp_path / "problems.csv"
    assert main([str(path), "--check", "-o", str(output)]) == 1   # an error
    printed = capsys.readouterr().out
    assert "1 error and 1 warning in 2 of 2 trades:" in printed
    assert "start year 206 looks wrong" in printed
    saved = pd.read_csv(output)
    assert list(saved.columns) == runner.PROBLEM_COLUMNS and len(saved) == 2


def test_cli_check_only_warnings(tmp_path, capsys, no_api):
    path = write_csv(tmp_path,
        "EUR_AUD 06OCT2025H8,EUR_AUD,H8,07/10/25 13:49,,short,1.77,1.78,1.75\n",
        header=DATED)
    assert main([str(path), "--check"]) == 0
    assert "0 errors and 1 warning" in capsys.readouterr().out


def test_cli_run_stops_on_errors_and_notes_warnings(tmp_path, capsys, no_api):
    path = write_csv(tmp_path,
        "ZARJPY 26AUG2026H8,ZAR_JPY,H8,26/08/0206 17:45:59,,short,8.5,8.6,8.3\n",
        header=DATED)
    assert main([str(path)]) == 1
    err = capsys.readouterr().err
    assert "some trades can't be run" in err and "start year 206" in err


def test_cli_run_notes_warnings(sample_csv, tmp_path, capsys):
    df = pd.read_csv(sample_csv)
    df.loc[0, "id"] = "GBP_AUD 15OCT2018H12"   # 4 days after its start
    df.to_csv(sample_csv, index=False)
    assert main([str(sample_csv), "-o", str(tmp_path / "out.csv")]) == 0
    assert ("note: 1 warning about dates in the journal; list them with --check"
            in capsys.readouterr().err)


# Time zones: journals in UK time by default, UTC as an option

from zoneinfo import ZoneInfo

from forex.trading_journal.journal_runner import from_utc, to_utc

UK = ZoneInfo("Europe/London")


def test_default_time_zone_is_uk():
    from forex.params import tjournal_params

    assert tjournal_params.__dataclass_fields__["timezone"].default == "Europe/London"


@pytest.mark.parametrize("local,utc", [
    (dt.datetime(2025, 8, 12, 13, 30), dt.datetime(2025, 8, 12, 12, 30)),   # BST
    (dt.datetime(2025, 1, 15, 10, 0), dt.datetime(2025, 1, 15, 10, 0)),     # GMT
    # clocks go back on 26/10/2025: 01:30 happens twice, read the first
    (dt.datetime(2025, 10, 26, 1, 30), dt.datetime(2025, 10, 26, 0, 30)),
])
def test_to_utc_and_back(local, utc):
    assert to_utc(local, UK) == utc
    assert from_utc(utc, UK) == local
    assert to_utc(local, ZoneInfo("UTC")) == local


def test_to_utc_rejects_skipped_time():
    # clocks go forward on 30/03/2025: 01:00-02:00 doesn't exist
    with pytest.raises(ValueError, match="doesn't exist in Europe/London"):
        to_utc(dt.datetime(2025, 3, 30, 1, 30), UK)


TZ_HEADER = "id,pair,timeframe,start,type,entry,SL,TP\n"


def test_load_keeps_start_and_adds_utc(tmp_path):
    path = write_csv(tmp_path, "t1,AUD_USD,H8,12/08/2025 13:30,long,0.71,0.69,0.73\n",
                     header=TZ_HEADER)
    df = load_journal(path, timezone="Europe/London")
    assert df.loc[0, "start"] == dt.datetime(2025, 8, 12, 13, 30)
    assert df.loc[0, "start_utc"] == dt.datetime(2025, 8, 12, 12, 30)
    assert df.attrs["timezone"] == "Europe/London"
    assert load_journal(path, timezone="UTC").loc[0, "start_utc"] == \
        dt.datetime(2025, 8, 12, 13, 30)


def test_check_time_zone_problems(tmp_path):
    path = write_csv(tmp_path,
        # skipped when the clocks went forward: an error
        "t1,AUD_USD,H8,30/03/2025 01:30,long,0.71,0.69,0.73\n"
        # 21:00 in August is an H8 open in UTC: copied from a UTC chart?
        "t2,AUD_USD,H8,12/08/2025 21:00,long,0.71,0.69,0.73\n"
        # in winter UK time is UTC: nothing to report
        "t3,AUD_USD,H8,10/12/2025 22:00,long,0.71,0.69,0.73\n"
        # minutes set: a clock time, not a chart time
        "t4,AUD_USD,H8,12/08/2025 21:07,long,0.71,0.69,0.73\n"
        # an H1 candle opens every hour: no signal
        "t5,AUD_USD,H1,12/08/2025 14:00,long,0.71,0.69,0.73\n",
        header=TZ_HEADER)
    problems = check_journal(path, timezone="Europe/London")
    assert problems_of(problems) == [
        (2, "start", "error", "start 30/03/2025 01:30 doesn't exist in Europe/London: "
                              "the clocks went forward then"),
        (3, "start", "warning", "start (12/08/2025 21:00) is exactly when a H8 candle "
                                "opens in UTC: if it was copied from a chart showing "
                                "UTC, write it in Europe/London time"),
    ]
    assert problems.attrs["timezone"] == "Europe/London"
    # with a UTC journal, neither applies; 01:30 on a Sunday is just closed
    assert problems_of(check_journal(path, timezone="UTC")) == [
        (2, "start", "warning", "start (Sun 30/03/2025 01:30) is when the market is closed"),
    ]


def test_unknown_time_zone(tmp_path):
    path = write_csv(tmp_path, "t1,AUD_USD,H8,12/08/2025 13:30,long,0.71,0.69,0.73\n",
                     header=TZ_HEADER)
    with pytest.raises(JournalError, match="unknown time zone 'Mars/Olympus'"):
        check_journal(path, timezone="Mars/Olympus")


H8_AUG = candles([
    (0.7100, 0.7120, 0.7090, 0.7110),   # 12 Aug 05:00 UTC: reaches the entry
    FLAT,                               # 12 Aug 13:00 UTC
    (0.7200, 0.7310, 0.7190, 0.7300),   # 12 Aug 21:00 UTC: TP, not the entry
    FLAT, FLAT, FLAT,
], start=dt.datetime(2025, 8, 12, 5), step=dt.timedelta(hours=8), granularity="H8")


@pytest.mark.parametrize("zone,expected", [
    # 13:30 UK (BST) is 12:30 UTC: inside the 05:00 UTC candle
    ("Europe/London", (True, "TP", dt.datetime(2025, 8, 12, 6, 0),
                       dt.datetime(2025, 8, 12, 22, 0))),
    # 13:30 UTC is inside the 13:00 UTC candle, after the entry was reached
    ("UTC", (False, "not_entered", None, None)),
])
def test_run_in_uk_time_or_utc(tmp_path, zone, expected):
    path = write_csv(tmp_path, "t1,AUD_USD,H8,12/08/2025 13:30,long,0.7100,0.6900,0.7300\n",
                     header=TZ_HEADER)
    r = run_journal(path, timezone=zone, fetcher=offline_fetcher(H8_AUG))
    row = r.iloc[0]
    times = [None if pd.isna(t) else t for t in (row["entry_time"], row["exit_time"])]
    # result times are in the journal's time zone
    assert (row["entered"], row["exit_reason"], *times) == expected
    assert row["start"] == dt.datetime(2025, 8, 12, 13, 30)
    assert "start_utc" not in r.columns and r.attrs["timezone"] == zone


def test_cli_time_zone(tmp_path, capsys, no_api):
    path = write_csv(tmp_path, "t1,AUD_USD,H8,30/03/2025 01:30,long,0.71,0.69,0.73\n",
                     header=TZ_HEADER)
    assert main([str(path), "--check", "--timezone", "UTC"]) == 0
    assert main([str(path), "--check", "--timezone", "Europe/London"]) == 1
    assert "doesn't exist in Europe/London" in capsys.readouterr().out
    assert main([str(path), "--timezone", "Mars/Olympus"]) == 1
    assert "unknown time zone 'Mars/Olympus'" in capsys.readouterr().err


def test_cli_says_which_time_zone(sample_csv, tmp_path, capsys):
    assert main([str(sample_csv), "-o", str(tmp_path / "out.csv"),
                 "--timezone", "UTC"]) == 0
    assert "Times are UTC time; prices are mid." in capsys.readouterr().out


# Judging the start and entry candles minute by minute

def minute_candles(*rows, pair="CAD_SGD"):
    """1-minute candles from (time, low, high)"""
    return CandleList(instrument=pair, granularity="M1", candles=[
        Candle(time=t.isoformat(), o=low, h=high, l=low, c=high)
        for t, low, high in rows])


def h8_candles(rows, pair="CAD_SGD"):
    """H8 candles from 26/11/2025 14:00 UTC, from (low, high)"""
    start = dt.datetime(2025, 11, 26, 14)
    return CandleList(instrument=pair, granularity="H8", candles=[
        Candle(time=(start + dt.timedelta(hours=8 * i)).isoformat(),
               o=low, h=high, l=low, c=high) for i, (low, high) in enumerate(rows)])


T = lambda day, hour, minute=0: dt.datetime(2025, 11, day, hour, minute)
# long CAD_SGD: entry 0.9240, SL 0.9216, TP 0.9288
CAD = "c,CAD_SGD,H8,{start},long,0.9240,0.9216,0.9288\n"
CAD_HEADER = "id,pair,timeframe,start,type,entry,SL,TP\n"
H8 = h8_candles([(0.9215, 0.9250),     # 26/11 14:00: dips to the SL
                 (0.9235, 0.9260),     # 26/11 22:00
                 (0.9255, 0.9290),     # 27/11 06:00: reaches the TP
                 (0.9255, 0.9270)])


def run_minutes(tmp_path, start, *clists):
    path = write_csv(tmp_path, CAD.format(start=start), header=CAD_HEADER)
    return run_journal(path, fetcher=offline_fetcher(*clists)).iloc[0]


def test_sl_before_the_fill_does_not_count_in_the_start_candle(tmp_path):
    """Row 288 of the D.5 journal: the start candle dips to the SL at 14:05,
    before the entry fills at 18:34"""
    minutes = minute_candles((T(26, 14, 5), 0.9215, 0.9230),   # SL, before the start
                             (T(26, 18, 34), 0.9238, 0.9242),  # entry
                             (T(26, 19), 0.9241, 0.9250))
    r = run_minutes(tmp_path, "2025-11-26 18:34:33", H8, minutes)
    assert (r["exit_reason"], r["pips"]) == ("TP", 48.0)
    assert r["entry_time"] == T(26, 18, 34)          # the minute it filled
    assert r["exit_time"] == T(27, 6)
    # judged on whole candles, the dip at 14:05 counts as the SL
    r = run_minutes(tmp_path, "2025-11-26 18:34:33", H8)
    assert r["exit_reason"] == "SL"


def test_entry_can_fill_before_the_start(tmp_path):
    """Journals often record a trade a few minutes after it filled: the fill
    is the first minute in the start candle that reaches the entry"""
    minutes = minute_candles((T(26, 14, 30), 0.9230, 0.9235),
                             (T(26, 18, 31), 0.9238, 0.9242),  # entry, before 18:34
                             (T(26, 18, 40), 0.9215, 0.9230),  # SL, after the fill
                             (T(26, 19), 0.9241, 0.9250))
    r = run_minutes(tmp_path, "2025-11-26 18:34:33", H8, minutes)
    assert r["entered"] and r["entry_time"] == T(26, 18, 31)
    assert (r["exit_reason"], r["exit_time"]) == ("SL", T(26, 18, 40))


def test_no_minute_reaches_the_entry(tmp_path):
    """The candle's range spans the entry, but its minutes jump over it (the
    price gapped from 0.9239 to 0.9245 between two minutes), so it didn't
    fill in this candle and the next one is tried"""
    h8 = h8_candles([(0.9238, 0.9250), (0.9235, 0.9260), (0.9255, 0.9290)])
    minutes = minute_candles((T(26, 14), 0.9238, 0.9239),      # below the entry
                             (T(26, 15), 0.9245, 0.9250),
                             (T(26, 23, 10), 0.9235, 0.9241),  # next candle: entry
                             (T(26, 23, 30), 0.9245, 0.9260))
    r = run_minutes(tmp_path, "2025-11-26 14:00:00", h8, minutes)
    assert r["entry_time"] == T(26, 23, 10) and r["exit_reason"] == "TP"


def test_sl_before_the_fill_does_not_count(tmp_path):
    minutes = minute_candles((T(26, 14, 30), 0.9215, 0.9230),  # SL, before the fill
                             (T(26, 16), 0.9238, 0.9242),      # entry
                             (T(26, 17), 0.9241, 0.9250))
    r = run_minutes(tmp_path, "2025-11-26 14:00:00", H8, minutes)
    assert r["entry_time"] == T(26, 16)
    assert r["exit_reason"] == "TP"


def test_sl_after_the_fill_counts_at_its_minute(tmp_path):
    minutes = minute_candles((T(26, 15), 0.9238, 0.9250),      # entry
                             (T(26, 16, 20), 0.9215, 0.9230))  # SL
    r = run_minutes(tmp_path, "2025-11-26 14:00:00", H8, minutes)
    assert (r["exit_reason"], r["pips"]) == ("SL", -24.0)
    assert r["exit_time"] == T(26, 16, 20)


def test_minute_touching_sl_and_tp_counts_as_sl(tmp_path):
    h8 = h8_candles([(0.9210, 0.9290), (0.9255, 0.9270)])
    minutes = minute_candles((T(26, 15), 0.9238, 0.9242),      # entry
                             (T(26, 16), 0.9210, 0.9290))      # SL and TP
    r = run_minutes(tmp_path, "2025-11-26 14:00:00", h8, minutes)
    assert r["exit_reason"] == "SL"


def test_minutes_with_gaps_are_not_used(tmp_path):
    """OANDA's oldest minute data misses hours: minutes that don't reach the
    candle's low and high aren't trusted, and the whole candle is judged"""
    minutes = minute_candles((T(26, 18, 34), 0.9238, 0.9242),  # the dip to
                             (T(26, 19), 0.9241, 0.9250))      # 0.9215 is missing
    r = run_minutes(tmp_path, "2025-11-26 18:34:33", H8, minutes)
    assert r["exit_reason"] == "SL"
    assert r["entry_time"] == T(26, 14)               # the candle's open


# Mid or bid/ask prices

from forex.trading_journal.trade_utils import candle_close, price_range


def ba_candles(rows, start=START, step=dt.timedelta(days=1), granularity="D"):
    """Daily candles from (mid (l, h), bid (l, h), ask (l, h)) rows"""
    return CandleList(instrument="AUD_USD", granularity=granularity, candles=[
        Candle(time=(start + step * i).isoformat(), o=m[0], h=m[1], l=m[0], c=m[1],
               bid_o=b[0], bid_h=b[1], bid_l=b[0], bid_c=b[1],
               ask_o=a[0], ask_h=a[1], ask_l=a[0], ask_c=a[1])
        for i, (m, b, a) in enumerate(rows)])


def test_price_range_and_close():
    c = ba_candles([((0.70, 0.71), (0.6995, 0.7095), (0.7005, 0.7105))]).candles[0]
    assert price_range(c) == (0.70, 0.71)
    assert price_range(c, "bid") == (0.6995, 0.7095)
    assert price_range(c, "ask") == (0.7005, 0.7105)
    assert candle_close(c, "ask") == 0.7105
    # a candle without bid/ask prices gives its mid prices
    plain = Candle(time="2019-04-15T21:00:00", o=0.70, h=0.71, c=0.705, l=0.69)
    assert price_range(plain, "bid") == (0.69, 0.71) and candle_close(plain, "ask") == 0.705


@pytest.mark.parametrize("type,prices,entry,exit", [
    ("long", "bidask", "ask", "bid"),
    ("short", "bidask", "bid", "ask"),
    ("long", "mid", "mid", "mid"),
])
def test_sides(type, prices, entry, exit):
    from forex.trading_journal.open_trade import FixedTrade

    t = FixedTrade(start="2019-04-15 21:00:00", pair="AUD_USD", timeframe="D",
                   type=type, entry=0.71, SL=0.69 if type == "long" else 0.73,
                   TP=0.73 if type == "long" else 0.69, init_clist=False)
    t.prices = prices
    assert (t._side("entry"), t._side("exit")) == (entry, exit)


# long AUD_USD: entry 0.7100, SL 0.6900, TP 0.7300
ENTRY_ON_ASK_ONLY = ((0.7101, 0.7120), (0.7096, 0.7115), (0.7100, 0.7125))
SL_ON_BID_ONLY = ((0.6901, 0.7000), (0.6898, 0.6995), (0.6904, 0.7005))
TP_ON_BID = ((0.7250, 0.7305), (0.7245, 0.7301), (0.7255, 0.7310))
QUIET = ((0.7140, 0.7160), (0.7135, 0.7155), (0.7145, 0.7165))


@pytest.mark.parametrize("prices,expected", [
    # mid never reaches the entry; the ask (where a long buys) does
    ("mid", ("not_entered", None)),
    ("bidask", ("SL", -200.0)),
])
def test_bidask_entry_and_sl(tmp_path, prices, expected):
    fetcher = offline_fetcher(ba_candles([ENTRY_ON_ASK_ONLY, QUIET, SL_ON_BID_ONLY, TP_ON_BID]))
    fetcher.price = "MBA"
    r = run_rows(tmp_path, LONG, fetcher, prices=prices).iloc[0]
    pips = None if pd.isna(r["pips"]) else r["pips"]
    assert (r["exit_reason"], pips) == expected


def test_bidask_sl_only_on_the_bid(tmp_path):
    # mid stays above the SL, the bid (where a long sells) goes below it
    entered = ((0.7095, 0.7110), (0.7090, 0.7105), (0.7100, 0.7115))
    fetcher = offline_fetcher(ba_candles([entered, SL_ON_BID_ONLY, TP_ON_BID]))
    fetcher.price = "MBA"
    assert run_rows(tmp_path, LONG, fetcher, prices="mid").iloc[0]["exit_reason"] == "TP"
    assert run_rows(tmp_path, LONG, fetcher, prices="bidask").iloc[0]["exit_reason"] == "SL"


def test_bidask_timeout_closes_on_the_bid(tmp_path):
    entered = ((0.7095, 0.7110), (0.7090, 0.7105), (0.7100, 0.7115))
    fetcher = offline_fetcher(ba_candles([entered] + [QUIET] * 6))
    fetcher.price = "MBA"
    r = run_rows(tmp_path, LONG, fetcher, prices="bidask", max_candles=3).iloc[0]
    # a long closes at the bid: the last candle's bid close is 0.7155
    assert (r["exit_reason"], r["exit_price"]) == ("timeout", 0.7155)


def test_prices_validation(tmp_path):
    path = write_csv(tmp_path, LONG)
    with pytest.raises(ValueError, match="Unknown prices 'ask'"):
        run_journal(path, prices="ask")
    with pytest.raises(ValueError, match="needs a CandleFetcher\\(price='MBA'\\)"):
        run_journal(path, prices="bidask", fetcher=CandleFetcher())


def test_sample_journal_bidask(sample_csv, tmp_path, capsys):
    output = tmp_path / "out.csv"
    # without divergence, the IC, congestion, bounces, breaks, the SMMA, the
    # trend, the pullback and the sudden moves, which use mid prices only
    assert main([str(sample_csv), "-o", str(output), "--prices", "bidask",
                 "--no-divergence", "--no-ic", "--no-cong", "--no-bounces",
                 "--no-breaks", "--no-smma", "--no-trend",
                 "--no-pullback", "--no-spikes"]) == 0
    assert "prices are bid/ask" in capsys.readouterr().out
    results = pd.read_csv(output)
    assert results["exit_reason"].tolist() == ["TP", "TP", "TP", "SL"]
    assert not set(runner.BREAK_COLUMNS) & set(results.columns)
    assert runner.SMMA_COLUMN not in results.columns
    assert not set(runner.TREND_COLUMNS) & set(results.columns)
    assert runner.COUNTERTREND_COLUMN not in results.columns
    assert not set(runner.PULLBACK_COLUMNS) & set(results.columns)
    assert runner.PULLBACK_COLUMN not in results.columns
    assert runner.RANGE_COLUMN not in results.columns
    assert not set(runner.SPIKE_COLUMNS) & set(results.columns)


# RSI divergence at the start

def moves_to_candles(moves, start, step, granularity, p0=0.7000):
    """AUD_USD candles whose closes move by 'moves', with 2-pip wicks"""
    out, o = [], p0
    for i, m in enumerate(moves):
        c = round(o + m, 5)
        out.append(Candle(time=(start + step * i).isoformat(), o=o,
                          h=round(max(o, c) + 0.0002, 5),
                          l=round(min(o, c) - 0.0002, 5), c=c))
        o = c
    return CandleList(instrument="AUD_USD", granularity=granularity,
                      candles=out)


QUIET_MOVES = [0.0005, -0.0005] * 100
# a strong rally (RSI 90), a pullback, then a choppy climb to a higher high
# with a lower RSI (70): a bearish divergence
BEARISH_MOVES = (QUIET_MOVES + [0.0020] * 10 + [-0.0015] * 10
                 + [0.0025, -0.0008] * 10)
H8_STEP = dt.timedelta(hours=8)
H8_FROM = dt.datetime(2019, 1, 1, 6)
# inside the bar after the divergence, which isn't used as it hasn't closed
DIV_START = H8_FROM + H8_STEP * len(BEARISH_MOVES) + dt.timedelta(minutes=30)


def divergence_journal(tmp_path, fetcher, **kwargs):
    early = H8_FROM + H8_STEP * 100       # 100 bars in: too few to tell
    body = (f"short,AUD_USD,H8,{DIV_START},short,0.8000,0.8100,0.7000\n"
            f"long,AUD_USD,H8,{DIV_START},long,0.6000,0.5900,0.7000\n"
            f"early,AUD_USD,H8,{early},short,0.8000,0.8100,0.7000\n")
    path = write_csv(tmp_path, body, header=TZ_HEADER)
    return run_journal(path, fetcher=fetcher, **kwargs)


def divergence_fetcher():
    h8 = moves_to_candles(BEARISH_MOVES + [0.0] * 5, H8_FROM, H8_STEP, "H8")
    # a quiet daily chart: no overbought or oversold swing
    daily = moves_to_candles(QUIET_MOVES * 2, DIV_START - dt.timedelta(days=400),
                             dt.timedelta(days=1), "D")
    return offline_fetcher(h8, daily)


def test_divergence_columns(tmp_path):
    fetcher = divergence_fetcher()
    results = divergence_journal(tmp_path, fetcher).set_index("id")
    # right after the trade's results
    cols = list(results.columns)
    after = cols.index(runner.RESULT_COLUMNS[-1]) + 1
    assert cols[after:after + 2] == runner.DIVERGENCE_COLUMNS
    got = {i: tuple(None if pd.isna(v) else v for v in row)
           for i, row in results[runner.DIVERGENCE_COLUMNS].iterrows()}
    assert got == {"short": ("Y", "N"),     # bearish divergence on H8 only
                   "long": ("N", "N"),      # no oversold swing to compare
                   "early": (None, "N")}    # too few H8 candles to tell
    # the RSI is calculated on copies: the fetcher's candles are left alone
    h8 = fetcher.candles("AUD_USD", "H8", H8_FROM, DIV_START)
    assert all(getattr(c, "rsi", None) is None for c in h8.candles)


def test_divergence_settings(tmp_path):
    from forex.divergence import DivergenceParams

    # 20 candles back, the rally's overbought high is out of reach; and 100
    # candles of history are now enough
    results = divergence_journal(tmp_path, divergence_fetcher(),
                                 divergence=DivergenceParams(lookback=20))
    assert results[runner.DIVERGENCE_COLUMNS[0]].tolist() == ["N", "N", "N"]


def test_no_divergence(tmp_path, monkeypatch):
    # no daily candles and no API: divergence=False mustn't need them
    fetcher = CandleFetcher()
    for clist in (moves_to_candles(BEARISH_MOVES + [0.0] * 5, H8_FROM, H8_STEP, "H8"),
                  CandleList(instrument="AUD_USD", granularity="M1")):
        fetcher.add(clist, start=dt.datetime(2000, 1, 1),
                    end=dt.datetime(2030, 1, 1))

    def fail(*args, **kwargs):
        raise AssertionError("no download expected")
    monkeypatch.setattr(runner.Connect, "query", fail)
    results = divergence_journal(tmp_path, fetcher, divergence=False)
    assert not set(runner.DIVERGENCE_COLUMNS) & set(results.columns)
    # and no countertrend_calc or pullback_calc, which need divergence;
    # range_calc doesn't with its default settings
    expected = (runner.RESULT_COLUMNS
                + [runner.IC_COLUMN, runner.CONG_COLUMN, runner.CONG_AFTER_START_COLUMN]
                + runner.BOUNCES_COLUMNS
                + runner.BREAK_COLUMNS
                + [runner.SMMA_COLUMN]
                + runner.TREND_COLUMNS
                + runner.PULLBACK_COLUMNS
                + [runner.RANGE_COLUMN]
                + runner.REVERSAL_COLUMNS
                + runner.SPIKE_COLUMNS)
    assert list(results.columns[-len(expected):]) == expected


def test_cli_no_divergence(sample_csv, tmp_path):
    output = tmp_path / "out.csv"
    assert main([str(sample_csv), "-o", str(output), "--no-divergence",
                 "--no-bounces"]) == 0
    written = pd.read_csv(output)
    assert not set(runner.DIVERGENCE_COLUMNS) & set(written.columns)


# The indecision candle at the start

# H8 AUD_USD candles: a big green candle makes the highest high (candle 4),
# and the doji after it (candle 5) stalls just below it, at the resistance
# candle 6 opens at 13:00 UTC on 15/04
IC_FROM = dt.datetime(2025, 4, 13, 13)
IC_ROWS = [(0.62604, 0.63009, 0.62227, 0.62902),
           (0.63017, 0.63144, 0.62783, 0.62967),
           (0.62966, 0.63428, 0.62948, 0.62960),   # 2: doji, far below
           (0.62963, 0.63412, 0.62752, 0.63264),
           (0.63224, 0.63777, 0.63161, 0.63696),   # 4: swing high, big body
           (0.63694, 0.63750, 0.63443, 0.63714),   # 5: doji at the level
           (0.63716, 0.63832, 0.63412, 0.63447)]   # 6: the start's
IC_HEADER = "id,pair,timeframe,start,type,entry,SL,TP,SR\n"


def ic_fetcher():
    # quiet candles after the start, for the trade's replay
    after = [(0.6345, 0.6350, 0.6340, 0.6345)] * 5
    return offline_fetcher(candles(IC_ROWS + after, start=IC_FROM,
                                   step=dt.timedelta(hours=8), granularity="H8"))


def test_ic_column(tmp_path):
    # 18:11 UK time (BST) on 15/04 is 17:11 UTC, inside candle 6
    body = ("at level,AUD_USD,H8,15/04/2025 18:11,short,0.6500,0.6550,0.6300,0.63755\n"
            "no level,AUD_USD,H8,15/04/2025 18:11,short,0.6500,0.6550,0.6300,\n"
            "far level,AUD_USD,H8,15/04/2025 18:11,short,0.6500,0.6550,0.6300,0.6450\n")
    path = write_csv(tmp_path, body, header=IC_HEADER)
    results = run_journal(path, fetcher=ic_fetcher(), divergence=False,
                          timezone="Europe/London").set_index("id")
    ics = results[runner.IC_COLUMN]
    # candle 5 opened at 05:00 UTC, 06:00 in UK time like the journal
    assert ics["at level"] == dt.datetime(2025, 4, 15, 6)
    # without an SR the doji is still the IC; no candle reaches a level
    # 70 pips above
    assert ics["no level"] == dt.datetime(2025, 4, 15, 6)
    assert pd.isna(ics["far level"])


def test_no_ic(tmp_path):
    body = "t,AUD_USD,H8,15/04/2025 18:11,short,0.6500,0.6550,0.6300,0.63755\n"
    path = write_csv(tmp_path, body, header=IC_HEADER)
    results = run_journal(path, fetcher=ic_fetcher(), divergence=False, ic=False)
    assert runner.IC_COLUMN not in results.columns
    from forex.indecision import ICParams
    # other settings: with 1 candle looked at, the forming one's neighbour
    results = run_journal(path, fetcher=ic_fetcher(), divergence=False,
                          ic=ICParams(bars=1), timezone="UTC")
    assert results[runner.IC_COLUMN].tolist() == [dt.datetime(2025, 4, 15, 5)]


# Congestion after the IC

# after the IC (candle 5), candle 6 is an outside candle: neither side is
# in control. INSIDE candles stay inside it; SELLERS makes a lower high and
# a lower low than INSIDE.
INSIDE = (0.6360, 0.6380, 0.6345, 0.6360)
SELLERS = (0.6350, 0.6370, 0.6330, 0.6335)


def cong_results(tmp_path, after, **kwargs):
    fetcher = offline_fetcher(candles(IC_ROWS + after, start=IC_FROM,
                                      step=dt.timedelta(hours=8), granularity="H8"))
    body = "t,AUD_USD,H8,15/04/2025 18:11,short,0.6500,0.6550,0.6300,0.63755\n"
    path = write_csv(tmp_path, body, header=IC_HEADER)
    return run_journal(path, fetcher=fetcher, divergence=False,
                       timezone="Europe/London", **kwargs)


@pytest.mark.parametrize("after,expected", [
    # candle 6 and 3 INSIDE candles: a window of 4
    ([INSIDE] * 3 + [SELLERS] + [INSIDE] * 2, 4),
    # a window of 3 counts too
    ([INSIDE] * 2 + [SELLERS] + [INSIDE] * 3, 3),
    # a window of 2 is too short
    ([INSIDE] + [SELLERS] + [INSIDE] * 4, 0),
    # still running at the last candle
    ([INSIDE] * 6, None),
])
def test_cong_column(tmp_path, after, expected):
    got = cong_results(tmp_path, after)[runner.CONG_COLUMN].iloc[0]
    assert (None if pd.isna(got) else got) == expected


@pytest.mark.parametrize("after,expected", [
    # after the start's candle 6, 3 INSIDE candles: SELLERS closes below the
    # bodies of candle 6 and the window, so a window of 3
    ([INSIDE] * 3 + [SELLERS] + [INSIDE] * 2, 3),
    # 2 INSIDE candles: too short, though the window after the IC counts 3
    ([INSIDE] * 2 + [SELLERS] + [INSIDE] * 3, 0),
    ([INSIDE] + [SELLERS] + [INSIDE] * 4, 0),
    # still running at the last candle
    ([INSIDE] * 6, None),
])
def test_cong_after_start_column(tmp_path, after, expected):
    got = cong_results(tmp_path, after)[runner.CONG_AFTER_START_COLUMN].iloc[0]
    assert (None if pd.isna(got) else got) == expected


# a short entered in candle 6 at 0.6370, with its SL at 0.6390. SL_HIT goes
# up through it (buyers in control: against the trade, so congestion);
# SL_INSIDE candles stay inside SL_HIT.
SL_HIT = (0.6370, 0.6395, 0.6355, 0.6390)
SL_INSIDE = (0.6385, 0.6393, 0.6380, 0.6385)


def test_cong_window_stops_when_the_trade_ends(tmp_path):
    fetcher = offline_fetcher(candles(IC_ROWS + [INSIDE] * 3 + [SL_HIT] + [SL_INSIDE] * 4,
                                      start=IC_FROM, step=dt.timedelta(hours=8),
                                      granularity="H8"))
    body = "t,AUD_USD,H8,15/04/2025 18:11,short,0.6370,0.6390,0.6200,0.63755\n"
    path = write_csv(tmp_path, body, header=IC_HEADER)
    r = run_journal(path, fetcher=fetcher, divergence=False,
                    timezone="Europe/London").iloc[0]
    assert r["exit_reason"] == "SL"
    # candle 6, 3 INSIDE and SL_HIT: the trade ended in the 5th candle, so
    # the window stops there instead of running on with SL_INSIDE
    assert r[runner.CONG_COLUMN] == 5
    # after the start's candle 6: 3 INSIDE and SL_HIT
    assert r[runner.CONG_AFTER_START_COLUMN] == 4


def test_cong_settings_and_no_cong(tmp_path):
    from forex.congestion import CongestionParams

    after = [INSIDE] * 2 + [SELLERS] + [INSIDE] * 3
    # a window of 3 is too short if 4 are needed
    results = cong_results(tmp_path, after, cong=CongestionParams(min_candles=4))
    assert results[runner.CONG_COLUMN].tolist() == [0]
    # and a window of 2 after the start counts if 2 are enough
    results = cong_results(tmp_path, after, cong=CongestionParams(min_candles=2))
    assert results[runner.CONG_AFTER_START_COLUMN].tolist() == [2]
    # the IC column can be left out, and congestion still counted from it
    results = cong_results(tmp_path, after, ic=False)
    assert runner.IC_COLUMN not in results.columns
    assert results[runner.CONG_COLUMN].tolist() == [3]
    results = cong_results(tmp_path, after, cong=False)
    assert runner.CONG_COLUMN not in results.columns
    assert runner.CONG_AFTER_START_COLUMN not in results.columns


def test_no_ic_no_cong(tmp_path):
    fetcher = offline_fetcher(candles(IC_ROWS + [INSIDE] * 6, start=IC_FROM,
                                      step=dt.timedelta(hours=8), granularity="H8"))
    # no candle reaches a level 70 pips above
    body = "t,AUD_USD,H8,15/04/2025 18:11,short,0.6500,0.6550,0.6300,0.6450\n"
    path = write_csv(tmp_path, body, header=IC_HEADER)
    results = run_journal(path, fetcher=fetcher, divergence=False)
    assert pd.isna(results[runner.IC_COLUMN].iloc[0])
    assert pd.isna(results[runner.CONG_COLUMN].iloc[0])


# Bounces off the S/R level before the start

# AUD_USD resistance at 0.7000 (area 0.6990-0.7010). Every candle is 10 pips
# high, so the ATR is 10 pips. One bounce: price comes up from well below,
# touches the area, turns at 0.7002 and closes 12 pips below the area.
BOUNCE_ROWS = ([(0.6950, 0.6955)] * 14 + [(0.6965, 0.6970), (0.6975, 0.6980)]
               + [(0.6985, 0.6988), (0.6992, 0.6995), (0.6978, 0.6982),
                  (0.6965, 0.6968)] + [(0.6955, 0.6960)] * 8)
BOUNCE_FROM = dt.datetime(2025, 6, 2, 5)    # summer: UK time is UTC + 1


def bounce_candles(step=dt.timedelta(hours=8), granularity="H8"):
    return candles([(c, round(l + 0.0010, 5), l, c) for l, c in BOUNCE_ROWS],
                   start=BOUNCE_FROM, step=step, granularity=granularity)


def bounce_journal(tmp_path, fetcher, sr="0.7000", **kwargs):
    # a start inside the last candle; an entry the price never reaches
    start = BOUNCE_FROM + dt.timedelta(hours=8) * (len(BOUNCE_ROWS) - 1) + dt.timedelta(hours=1)
    uk = from_utc(start, UK)
    body = f"t,AUD_USD,H8,{uk:%d/%m/%Y %H:%M},short,0.7100,0.7150,0.6900,{sr}\n"
    path = write_csv(tmp_path, body, header=IC_HEADER)
    return run_journal(path, fetcher=fetcher, divergence=False, ic=False,
                       cong=False, timezone="Europe/London", **kwargs).iloc[0]


def test_bounce_columns(tmp_path):
    r = bounce_journal(tmp_path, offline_fetcher(bounce_candles()))
    assert r[runner.BOUNCES_COLUMNS[0]] == 1
    # the turning point is the 18th candle: 05:00 UTC + 17 x 8 hours,
    # in UK time
    turn = from_utc(BOUNCE_FROM + dt.timedelta(hours=8 * 17), UK)
    assert r[runner.BOUNCES_COLUMNS[1]] == f"{turn:%d/%m/%Y %H:%M}"


def test_bounces_on_another_timeframe(tmp_path):
    # the same pattern on daily candles; the trade's own H8 candles have none
    flat = candles([(0.6950, 0.6960, 0.6950, 0.6955)] * len(BOUNCE_ROWS),
                   start=BOUNCE_FROM, step=dt.timedelta(hours=8), granularity="H8")
    daily = candles([(c, round(l + 0.0010, 5), l, c) for l, c in BOUNCE_ROWS],
                    start=BOUNCE_FROM - dt.timedelta(days=len(BOUNCE_ROWS)),
                    step=dt.timedelta(days=1), granularity="D")
    fetcher = offline_fetcher(flat, daily)
    assert bounce_journal(tmp_path, fetcher)[runner.BOUNCES_COLUMNS[0]] == 0
    r = bounce_journal(tmp_path, fetcher, bounces_timeframe="D")
    assert r[runner.BOUNCES_COLUMNS[0]] == 1
    with pytest.raises(ValueError, match="Unsupported timeframe"):
        bounce_journal(tmp_path, fetcher, bounces_timeframe="W")


def test_bounce_settings_and_no_bounces(tmp_path):
    from forex.bounces import BounceParams

    fetcher = offline_fetcher(bounce_candles())
    # getting away by 3 ATRs: none
    r = bounce_journal(tmp_path, fetcher, bounces=BounceParams(away_atr=3))
    assert r[runner.BOUNCES_COLUMNS[0]] == 0
    assert pd.isna(r[runner.BOUNCES_COLUMNS[1]]) or r[runner.BOUNCES_COLUMNS[1]] == ""
    # no SR: nothing to count
    r = bounce_journal(tmp_path, fetcher, sr="")
    assert pd.isna(r[runner.BOUNCES_COLUMNS[0]]) and pd.isna(r[runner.BOUNCES_COLUMNS[1]])
    r = bounce_journal(tmp_path, fetcher, bounces=False)
    assert not set(runner.BOUNCES_COLUMNS) & set(r.index)


# The last clear break of the S/R level before the start

# AUD_USD resistance at 0.7200: the area is 0.7190-0.7210. 30 daily candles
# before START close below it, except for 5 closes above it from 22 days
# before START, a clear break, and 4 from 10 days before, a false break.
BELOW_SR, ABOVE_SR = 0.7150, 0.7250
BREAK_CLOSES = ([BELOW_SR] * 8 + [ABOVE_SR] * 5 + [BELOW_SR] * 7
                + [ABOVE_SR] * 4 + [BELOW_SR] * 6)
# a short at the level, whose entry the price never reaches
BREAK_TRADE = "t,AUD_USD,D,{start},short,0.7300,0.7350,0.7000,{sr}\n"


def break_candles(closes=BREAK_CLOSES, granularity="D", step=dt.timedelta(days=1)):
    after = [BELOW_SR] * 10
    return candles([(c, c + 0.0005, c - 0.0005, c) for c in closes + after],
                   start=START - step * len(closes), step=step,
                   granularity=granularity)


def break_journal(tmp_path, fetcher, sr="0.7200", start=START, **kwargs):
    path = write_csv(tmp_path, BREAK_TRADE.format(start=start, sr=sr),
                     header=IC_HEADER)
    return run_journal(path, fetcher=fetcher, divergence=False, ic=False,
                       cong=False, bounces=False, **kwargs).iloc[0]


def test_break_columns(tmp_path):
    r = break_journal(tmp_path, offline_fetcher(break_candles()))
    # the break's last candle opened 18 days before the start; the false
    # break after it doesn't count
    assert r[runner.BREAK_COLUMNS[0]] == 18
    assert r[runner.BREAK_COLUMNS[1]] == START - dt.timedelta(days=18)
    # in the journal's time zone: the start in UK summer time; the break was
    # before the clocks went forward, so UK time was UTC
    r = break_journal(tmp_path, offline_fetcher(break_candles()),
                      start=START + dt.timedelta(hours=1), timezone="Europe/London")
    assert r[runner.BREAK_COLUMNS[0]] == 18
    assert r[runner.BREAK_COLUMNS[1]] == START - dt.timedelta(days=18)


def test_no_break(tmp_path):
    from forex.breaks import BreakParams

    fetcher = offline_fetcher(break_candles())
    # 6 closes in a row needed: there's no break, which gives 10000 days
    r = break_journal(tmp_path, fetcher, breaks=BreakParams(min_candles=6))
    assert r[runner.BREAK_COLUMNS[0]] == 10000
    assert pd.isna(r[runner.BREAK_COLUMNS[1]])
    # or another number of days
    r = break_journal(tmp_path, fetcher,
                      breaks=BreakParams(min_candles=6, never=99999))
    assert r[runner.BREAK_COLUMNS[0]] == 99999
    # 4 are enough for the false break
    r = break_journal(tmp_path, fetcher, breaks=BreakParams(min_candles=4))
    assert r[runner.BREAK_COLUMNS[0]] == 7
    # a break only 15 days back is out of reach
    r = break_journal(tmp_path, fetcher, breaks=BreakParams(lookback_days=15))
    assert r[runner.BREAK_COLUMNS[0]] == 10000


def test_break_columns_empty(tmp_path):
    # no SR
    r = break_journal(tmp_path, offline_fetcher(break_candles()), sr="")
    assert pd.isna(r[runner.BREAK_COLUMNS[0]]) and pd.isna(r[runner.BREAK_COLUMNS[1]])
    # no daily candles before the start: the trade's own H8 candles don't count
    r = break_journal(tmp_path, offline_fetcher(break_candles(
        granularity="H8", step=dt.timedelta(hours=8))))
    assert pd.isna(r[runner.BREAK_COLUMNS[0]]) and pd.isna(r[runner.BREAK_COLUMNS[1]])


def test_breaks_on_another_timeframe(tmp_path):
    # the same closes on H8 candles, and none on the daily chart
    h8 = break_candles(granularity="H8", step=dt.timedelta(hours=8))
    r = break_journal(tmp_path, offline_fetcher(h8, break_candles([])),
                      breaks_timeframe="H8")
    # 18 candles of 8 hours: 6 days
    assert r[runner.BREAK_COLUMNS[0]] == 6
    with pytest.raises(ValueError, match="Unsupported timeframe"):
        break_journal(tmp_path, offline_fetcher(h8), breaks_timeframe="W")


def test_break_days_written_as_whole_numbers(tmp_path):
    # with a trade that has no SR, and so no days
    body = (BREAK_TRADE.format(start=START, sr="0.7200")
            + BREAK_TRADE.format(start=START, sr=""))
    output = tmp_path / "out.csv"
    run_journal(write_csv(tmp_path, body, header=IC_HEADER), output=output,
                fetcher=offline_fetcher(break_candles()), divergence=False,
                ic=False, cong=False, bounces=False)
    written = pd.read_csv(output, dtype=str, keep_default_na=False)
    assert written[runner.BREAK_COLUMNS[0]].tolist() == ["18", ""]


def test_no_breaks(tmp_path):
    r = break_journal(tmp_path, offline_fetcher(break_candles()), breaks=False)
    assert not set(runner.BREAK_COLUMNS) & set(r.index)


# The SMMA at the start

# 200 daily AUD_USD closes at 0.7000, then 5 at 0.6900 up to START. The
# SMMA 200 is then 0.7000 - 0.0100 * (1 - (199 / 200) ** 5) = 0.69975:
# 97.5 pips above the last close.
SMMA_CLOSES = [0.7000] * 200 + [0.6900] * 5


def smma_candles(closes=SMMA_CLOSES, granularity="D", step=dt.timedelta(days=1)):
    after = [0.6900] * 10
    return candles([(c, c + 0.0005, c - 0.0005, c) for c in closes + after],
                   start=START - step * len(closes), step=step,
                   granularity=granularity)


def smma_journal(tmp_path, fetcher, body=LONG, **kwargs):
    return run_rows(tmp_path, body, fetcher, divergence=False, ic=False,
                    cong=False, bounces=False, breaks=False, reversal=False,
                    **kwargs).iloc[0]


def test_smma_columns(tmp_path):
    fetcher = offline_fetcher(smma_candles())
    r = smma_journal(tmp_path, fetcher)
    # the SMMA is at 0.69975, above the price: the TP side of a long
    assert r[runner.SMMA_COLUMN] == 97.5
    # and the SL side of a short
    short = LONG.replace("long,0.7100,0.6900,0.7300", "short,0.6800,0.7000,0.6600")
    assert smma_journal(tmp_path, fetcher, short)[runner.SMMA_COLUMN] == -97.5


def test_smma_with_too_few_candles(tmp_path):
    r = smma_journal(tmp_path, offline_fetcher(smma_candles(SMMA_CLOSES[6:])))
    assert pd.isna(r[runner.SMMA_COLUMN])


def test_smma_settings_and_no_smma(tmp_path):
    from forex.smma import SMMAParams

    fetcher = offline_fetcher(smma_candles())
    # over the last 3 closes: the price itself
    r = smma_journal(tmp_path, fetcher, smma=SMMAParams(length=3, candles=3))
    assert r[runner.SMMA_COLUMN] == 0.0
    r = smma_journal(tmp_path, fetcher, smma=False)
    assert runner.SMMA_COLUMN not in r.index


def test_smma_on_another_timeframe(tmp_path):
    # the same closes on H8 candles, and only 10 on the trade's daily chart
    h8 = smma_candles(granularity="H8", step=dt.timedelta(hours=8))
    fetcher = offline_fetcher(h8, smma_candles(SMMA_CLOSES[-10:]))
    assert pd.isna(smma_journal(tmp_path, fetcher)[runner.SMMA_COLUMN])
    r = smma_journal(tmp_path, fetcher, smma_timeframe="H8")
    assert r[runner.SMMA_COLUMN] == 97.5
    with pytest.raises(ValueError, match="Unsupported timeframe"):
        smma_journal(tmp_path, fetcher, smma_timeframe="W")


# The trend into the S/R level, and countertrend trades

# AUD_USD daily candles, each 10 pips high: down from 0.7000 to 0.6700 in 30
# candles, then up 50 to 0.7195, just below the resistance at 0.7200 (its
# area is a quarter of the 10-pip ATR, 0.71975-0.72025), until the day
# before START
def trend_walk(*points):
    closes = [points[0]]
    for target in points[1:]:
        while abs(closes[-1] - target) > 0.00005:
            step = 0.0010 if target > closes[-1] else -0.0010
            if abs(target - closes[-1]) < 0.0010:
                step = target - closes[-1]
            closes.append(round(closes[-1] + step, 5))
    return closes


TREND_CLOSES = trend_walk(0.7000, 0.6700, 0.7195)


def trend_candles(closes=TREND_CLOSES):
    after = [0.7150] * 10
    return candles([(c, c + 0.0005, c - 0.0005, c) for c in closes + after],
                   start=START - dt.timedelta(days=len(closes)))


TREND_SHORT = "t,AUD_USD,D,2019-04-15 21:00:00,short,0.7300,0.7350,0.7000,{sr}\n"


def trend_journal(tmp_path, closes=TREND_CLOSES, sr="0.7200", **kwargs):
    path = write_csv(tmp_path, TREND_SHORT.format(sr=sr), header=IC_HEADER)
    kwargs = {"divergence": False, "ic": False, "cong": False,
              "bounces": False, "smma": False, "reversal": False, **kwargs}
    return run_journal(path, fetcher=offline_fetcher(trend_candles(closes)),
                       **kwargs).iloc[0]


def test_trend_columns(tmp_path):
    r = trend_journal(tmp_path)
    # from the 0.6700 low to the 0.7195 close, the last candle, whose high
    # is the first to reach the area
    assert r[runner.TREND_COLUMNS[0]] == 51
    assert r[runner.TREND_COLUMNS[1]] == START - dt.timedelta(days=51)
    assert r[runner.TREND_COLUMNS[2]] == 1
    # no SR: nothing to look for
    r = trend_journal(tmp_path, sr="")
    assert all(pd.isna(r[c]) for c in runner.TREND_COLUMNS)


def test_the_trend_starts_after_the_last_break(tmp_path):
    # 3 closes above the area 20 candles before the start, then down to
    # 0.7100 and up again: the trend can't start before the break
    closes = TREND_CLOSES + trend_walk(0.7195, 0.7250)[1:] + [0.7250] * 2 \
        + trend_walk(0.7250, 0.7100, 0.7195)[1:]
    r = trend_journal(tmp_path, closes)
    assert r[runner.BREAK_COLUMNS[0]] < 30
    assert r[runner.TREND_COLUMNS[0]] < 30


def test_countertrend_column(tmp_path, caplog):
    from forex.countertrend import CountertrendParams

    # never broken, a trend of 51 candles: countertrend if no divergence is
    # needed, or with a trend of 52 needed, not
    r = trend_journal(tmp_path, countertrend=CountertrendParams(divergence=False))
    assert r[runner.COUNTERTREND_COLUMN] == "Y"
    r = trend_journal(tmp_path, countertrend=CountertrendParams(
        divergence=False, min_trend=52))
    assert r[runner.COUNTERTREND_COLUMN] == "N"
    # with the default settings it needs divergence, which is off here
    r = trend_journal(tmp_path)
    assert runner.COUNTERTREND_COLUMN not in r.index
    assert "countertrend_calc left out: it needs divergence" in caplog.text
    r = trend_journal(tmp_path, trend=False,
                      countertrend=CountertrendParams(divergence=False))
    assert not set(runner.TREND_COLUMNS) & set(r.index)
    assert runner.COUNTERTREND_COLUMN not in r.index
    assert "it needs trend" in caplog.text


def test_no_countertrend(tmp_path):
    r = trend_journal(tmp_path, divergence=True, countertrend=False)
    assert runner.COUNTERTREND_COLUMN not in r.index
    assert runner.TREND_COLUMNS[0] in r.index


# Pullback trades

# The staircase of tests/forex/test_pullback.py on daily candles: down from
# 0.7000 to 0.6700, then 60 pips up and 20 down, five times, up to 0.6960 and
# back to 0.6940, on the trend line through the dips. The long buys at
# 0.6945, where the line is at the start
PULLBACK_CLOSES = trend_walk(0.7000, 0.6700, 0.6760, 0.6740, 0.6800, 0.6780,
                             0.6840, 0.6820, 0.6880, 0.6860, 0.6920, 0.6900,
                             0.6960, 0.6940)
PULLBACK_LONG = "p,AUD_USD,D,2019-04-15 21:00:00,long,0.6945,0.6900,0.7100,{sr}\n"


def pullback_journal(tmp_path, sr="0.6945", **kwargs):
    path = write_csv(tmp_path, PULLBACK_LONG.format(sr=sr), header=IC_HEADER)
    kwargs = {"divergence": False, "ic": False, "cong": False,
              "bounces": False, "smma": False, "reversal": False, **kwargs}
    fetcher = offline_fetcher(trend_candles(PULLBACK_CLOSES))
    return run_journal(path, fetcher=fetcher, **kwargs).iloc[0]


def test_pullback_columns(tmp_path, caplog):
    from forex.pullback import PullbackParams

    r = pullback_journal(tmp_path)
    # from the 0.6700 low, 49 candles before the start
    assert r[runner.PULLBACK_COLUMNS[0]] == 49
    assert r[runner.PULLBACK_COLUMNS[1]] == START - dt.timedelta(days=49)
    # 20 of the 270 pips from the low to the top given back
    assert r[runner.PULLBACK_COLUMNS[2]] == 0.074
    # through the bodies of the low and of the last dip, 9 days before the
    # start, and at the SR on the start's day
    low, dip = (f"{START - dt.timedelta(days=d):%d/%m/%Y %H:%M}" for d in (49, 9))
    assert r[runner.PULLBACK_COLUMNS[3]] == f"{low} 0.67000; {dip} 0.69000"
    assert r[runner.PULLBACK_COLUMNS[4]] == 0.6945
    assert r[runner.PULLBACK_COLUMNS[5]] == 0
    assert r[runner.PULLBACK_COLUMNS[6]] == "Y"
    # with the default settings pullback_calc needs divergence, off here
    assert runner.PULLBACK_COLUMN not in r.index
    assert "pullback_calc left out: it needs divergence" in caplog.text
    r = pullback_journal(tmp_path, pullback=PullbackParams(no_divergence=False))
    assert r[runner.PULLBACK_COLUMN] == "Y"
    # bought 95 pips below the line: 43% of the trend given back
    r = pullback_journal(tmp_path, sr="0.6850",
                         pullback=PullbackParams(no_divergence=False))
    assert r[runner.PULLBACK_COLUMNS[2]] == 0.426
    assert r[runner.PULLBACK_COLUMNS[6]] == "N"
    assert r[runner.PULLBACK_COLUMN] == "N"
    # no SR: nothing to measure
    r = pullback_journal(tmp_path, sr="",
                         pullback=PullbackParams(no_divergence=False))
    assert all(pd.isna(r[c]) for c in runner.PULLBACK_COLUMNS + [runner.PULLBACK_COLUMN])


def test_pullback_without_the_trend_columns(tmp_path):
    from forex.pullback import PullbackParams

    r = pullback_journal(tmp_path, trend=False,
                         pullback=PullbackParams(no_divergence=False))
    assert not set(runner.TREND_COLUMNS) & set(r.index)
    assert r[runner.PULLBACK_COLUMN] == "Y"


def test_no_pullback(tmp_path):
    r = pullback_journal(tmp_path, pullback=False)
    assert not set(runner.PULLBACK_COLUMNS) & set(r.index)
    assert runner.PULLBACK_COLUMN not in r.index


# Range trades

# The short at 0.7200 of the trend tests, after a fall from 0.7300 to
# 0.6700: the fall, the trend a short goes with, has ended. The rise of 51
# candles into the level gave back 83% of it, closing above its line
RANGE_CLOSES = trend_walk(0.7300, 0.6700, 0.7195)


def test_range_column(tmp_path):
    from forex.range_setup import RangeParams

    r = trend_journal(tmp_path, RANGE_CLOSES, bounces=True)
    assert r[runner.TREND_COLUMNS[0]] == 51
    assert r[runner.PULLBACK_COLUMNS[2]] == 0.828
    assert r[runner.PULLBACK_COLUMNS[5]] > 10
    # the level broke when the fall went through it, 103 days before; but
    # there are no bounces and the rise into it is too long: no range
    assert r[runner.BREAK_COLUMNS[0]] == 103
    assert r[runner.BOUNCES_COLUMNS[0]] == 0
    assert r[runner.RANGE_COLUMN] == "N"
    # with no bounces needed and a rise of 52 candles allowed, a range
    r = trend_journal(tmp_path, RANGE_CLOSES, bounces=True,
                      range_setup=RangeParams(min_bounces=0, max_trend=52))
    assert r[runner.RANGE_COLUMN] == "Y"
    # but not if more of the fall has to be given back
    r = trend_journal(tmp_path, RANGE_CLOSES, bounces=True,
                      range_setup=RangeParams(min_bounces=0, max_trend=52,
                                              min_retrace=0.9))
    assert r[runner.RANGE_COLUMN] == "N"
    # no SR: nothing to tell
    r = trend_journal(tmp_path, RANGE_CLOSES, sr="", bounces=True)
    assert pd.isna(r[runner.RANGE_COLUMN])


def test_range_needs_its_columns(tmp_path, caplog):
    from forex.range_setup import RangeParams

    # bounces are off in trend_journal
    assert runner.RANGE_COLUMN not in trend_journal(tmp_path).index
    assert "range_calc left out: it needs bounces" in caplog.text
    r = trend_journal(tmp_path, bounces=True, pullback=False)
    assert runner.RANGE_COLUMN not in r.index
    assert "range_calc left out: it needs pullback" in caplog.text
    # and divergence, with no divergence allowed
    r = trend_journal(tmp_path, bounces=True,
                      range_setup=RangeParams(no_divergence=True))
    assert runner.RANGE_COLUMN not in r.index
    assert "range_calc left out: it needs divergence" in caplog.text


def test_no_range(tmp_path):
    r = trend_journal(tmp_path, bounces=True, range_setup=False)
    assert runner.RANGE_COLUMN not in r.index
    assert runner.PULLBACK_COLUMNS[0] in r.index


def test_cli_no_range(sample_csv, tmp_path, caplog):
    output = tmp_path / "out.csv"
    assert main([str(sample_csv), "-o", str(output), "--no-range"]) == 0
    written = pd.read_csv(output)
    assert runner.RANGE_COLUMN not in written.columns
    assert runner.PULLBACK_COLUMN in written.columns
    # left out without a warning when a column it needs is
    assert main([str(sample_csv), "-o", str(output), "--no-pullback"]) == 0
    assert runner.RANGE_COLUMN not in pd.read_csv(output).columns
    assert "range_calc left out" not in caplog.text


# Reversal after the SL

# The LONG trade (entry 0.7100, SL 0.6900, TP 0.7300) on daily candles. Its
# swing is the lowest low of the 5 candles before the start, 0.7050. It hits
# its SL the day after the start, turns at 0.6850, 200 pips past the swing,
# and hits the TP 3 days after the SL.
REVERSAL_ROWS = [
    (0.7150, 0.7160, 0.7100, 0.7120), (0.7120, 0.7130, 0.7080, 0.7100),
    (0.7100, 0.7110, 0.7050, 0.7090),       # the trade's swing
    (0.7090, 0.7120, 0.7070, 0.7110), (0.7110, 0.7140, 0.7090, 0.7130),
    (0.7100, 0.7120, 0.7090, 0.7110),       # the start: entry reached
    (0.7000, 0.7010, 0.6880, 0.6890),       # SL
    (0.6890, 0.6900, 0.6850, 0.6880),       # the turning point
    FLAT,
    (0.7200, 0.7310, 0.7190, 0.7300)]       # TP


def reversal_journal(tmp_path, body=LONG, **kwargs):
    fetcher = offline_fetcher(candles(REVERSAL_ROWS,
                                      start=START - dt.timedelta(days=5)))
    return run_rows(tmp_path, body, fetcher, divergence=False, ic=False,
                    cong=False, bounces=False, **kwargs).iloc[0]


def test_reversal_columns(tmp_path):
    r = reversal_journal(tmp_path)
    assert r["exit_reason"] == "SL"
    assert r[runner.REVERSAL_COLUMNS[0]] == 200.0
    assert r[runner.REVERSAL_COLUMNS[1]] == START + dt.timedelta(days=2)


def test_reversal_settings_and_no_reversal(tmp_path):
    from forex.reversal import ReversalParams

    # 200 pips past the swing: more than half the 200-pip SL distance
    r = reversal_journal(tmp_path, reversal=ReversalParams(max_beyond=0.5))
    # numpy's False, in a column of one trade
    assert r[runner.REVERSAL_COLUMNS[0]] == False  # noqa: E712
    assert pd.isna(r[runner.REVERSAL_COLUMNS[1]])
    # a TP from the RR: 1 x 200 pips, 0.7300 again
    r = reversal_journal(tmp_path, LONG.replace("0.7300,,", ",1,"))
    assert r[runner.REVERSAL_COLUMNS[0]] == 200.0
    # 1.5 x 200 pips: 0.7400, which the candles haven't reached yet
    r = reversal_journal(tmp_path, LONG.replace("0.7300,,", ",1.5,"))
    assert pd.isna(r[runner.REVERSAL_COLUMNS[0]])
    # only trades that hit their SL
    r = reversal_journal(tmp_path, LONG.replace("0.6900", "0.6800"))
    assert r["exit_reason"] == "TP"
    assert pd.isna(r[runner.REVERSAL_COLUMNS[0]])
    r = reversal_journal(tmp_path, reversal=False)
    assert not set(runner.REVERSAL_COLUMNS) & set(r.index)


def test_cli_no_reversal(sample_csv, tmp_path):
    output = tmp_path / "out.csv"
    assert main([str(sample_csv), "-o", str(output), "--no-reversal"]) == 0
    assert not set(runner.REVERSAL_COLUMNS) & set(pd.read_csv(output).columns)


# Sudden moves while a trade is open

# The LONG trade (entry 0.7100, SL 0.6900, TP 0.7300) on daily candles 100
# pips high, so 3/4 of an ATR is 75 pips. Its entry is reached on the
# start's day, and its TP on the next.
SPIKE_DAYS = [(0.7150, 0.7200, 0.7100, 0.7150)] * 20 + [
    (0.7110, 0.7200, 0.7090, 0.7190),       # the start: entry reached
    (0.7190, 0.7310, 0.7180, 0.7300)]       # TP
M5 = dt.timedelta(minutes=5)


def spike_rows(tp_spike=True, tp_rows=None):
    """5-minute candles: two quiet days before the start, 2 pips high each,
    then a jump of 86 pips 6 hours after it, and the TP reached 26 hours
    after it, in a jump of 121 pips, or 5 pips at a time, in candles 7 pips
    high: under 6 times a quiet one, or in 'tp_rows'"""
    rows = [(0.7110, 0.7111, 0.7109, 0.7110)] * (2 * 288 + 72)
    rows += [(0.7110, 0.7195, 0.7109, 0.7190)]
    rows += [(0.7190, 0.7191, 0.7189, 0.7190)] * 239
    if tp_rows is not None:
        rows += tp_rows
    elif tp_spike:
        rows += [(0.7190, 0.7310, 0.7189, 0.7300)]
    else:
        rows += [tuple(round(x + 0.0005 * k, 4)
                       for x in (0.7190, 0.7196, 0.7189, 0.7195))
                 for k in range(26)]
    return rows


def spike_journal(tmp_path, rows=None, body=LONG, **kwargs):
    clists = [candles(SPIKE_DAYS, start=START - dt.timedelta(days=20))]
    if rows is not None:
        clists.append(candles(rows, start=START - dt.timedelta(days=2),
                              step=M5, granularity="M5"))
    return run_rows(tmp_path, body, offline_fetcher(*clists), divergence=False,
                    ic=False, cong=False, bounces=False, **kwargs).iloc[0]


def test_spike_columns(tmp_path):
    r = spike_journal(tmp_path, spike_rows())
    assert r["exit_reason"] == "TP"
    # both towards the TP; the TP was hit in the second
    assert r[runner.SPIKE_COLUMNS[0]] == 2
    assert r[runner.SPIKE_COLUMNS[1]] == ("16/04/2019 03:00 86.0 TP; "
                                          "16/04/2019 23:00 121.0 TP")
    assert r[runner.SPIKE_COLUMNS[2]] == "Y"


def test_a_move_measured_past_the_tp(tmp_path):
    # the jump reaches the TP, 0.7300, at 0.7302, and the move goes on to
    # 0.7310 in the next candle, 5 times a quiet one; a drop of 80 pips 25
    # minutes after the TP, once the trade has ended, doesn't count
    rows = spike_rows(tp_rows=[(0.7190, 0.7302, 0.7189, 0.7300),
                               (0.7300, 0.7310, 0.7300, 0.7308)]
                      + [(0.7308, 0.7309, 0.7307, 0.7308)] * 4
                      + [(0.7308, 0.7308, 0.7228, 0.7230)])
    r = spike_journal(tmp_path, rows)
    assert r["exit_reason"] == "TP"
    assert r[runner.SPIKE_COLUMNS[0]] == 2
    assert r[runner.SPIKE_COLUMNS[1]] == ("16/04/2019 03:00 86.0 TP; "
                                          "16/04/2019 23:00 121.0 TP")
    assert r[runner.SPIKE_COLUMNS[2]] == "Y"


def test_the_tp_reached_step_by_step(tmp_path):
    r = spike_journal(tmp_path, spike_rows(tp_spike=False))
    assert r["exit_reason"] == "TP"
    assert r[runner.SPIKE_COLUMNS[0]] == 1
    assert r[runner.SPIKE_COLUMNS[1]] == "16/04/2019 03:00 86.0 TP"
    assert r[runner.SPIKE_COLUMNS[2]] == "N"


def test_spike_settings(tmp_path):
    from forex.spikes import SpikeParams

    # moves of 1.5 ATRs or more: none
    r = spike_journal(tmp_path, spike_rows(), spikes=SpikeParams(min_atr=1.5))
    assert r[runner.SPIKE_COLUMNS[0]] == 0
    assert pd.isna(r[runner.SPIKE_COLUMNS[1]])
    assert r[runner.SPIKE_COLUMNS[2]] == "N"


def test_spikes_of_a_trade_that_timed_out(tmp_path):
    # followed for 1 candle: the start's day, with the first jump in it
    r = spike_journal(tmp_path, spike_rows(), max_candles=1)
    assert r["exit_reason"] == "timeout"
    assert r[runner.SPIKE_COLUMNS[1]] == "16/04/2019 03:00 86.0 TP"
    assert pd.isna(r[runner.SPIKE_COLUMNS[2]])


def test_spikes_cant_be_told(tmp_path):
    # no 5-minute candles
    r = spike_journal(tmp_path)
    assert r["exit_reason"] == "TP"
    assert all(pd.isna(r[c]) for c in runner.SPIKE_COLUMNS)
    # an entry at 0.7500, never reached
    r = spike_journal(tmp_path, spike_rows(),
                      body=LONG.replace("0.7100,0.6900,0.7300", "0.7500,0.7400,0.7700"))
    assert r["exit_reason"] == "not_entered"
    assert all(pd.isna(r[c]) for c in runner.SPIKE_COLUMNS)


def test_no_spikes(tmp_path):
    r = spike_journal(tmp_path, spike_rows(), spikes=False)
    assert not set(runner.SPIKE_COLUMNS) & set(r.index)
