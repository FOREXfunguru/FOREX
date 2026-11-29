"""Tests for running a trading journal from a .csv or .xlsx file."""
import datetime as dt

import pandas as pd
import pytest

import forex.trading_journal.journal_runner as runner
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

    def fake_query(self, start, end=None, count=None, raise_errors=False):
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
    """A fetcher that already holds 'clists' and won't call the API"""
    fetcher = CandleFetcher()
    for clist in clists:
        fetcher.add(clist, start=dt.datetime(2000, 1, 1),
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
    assert (r["exit_reason"], r["pips"], r["both_hit"]) == (reason, pips, True)


def test_both_hit_unresolved_counts_as_sl(tmp_path):
    # the hourly candles can't tell either: the SL is assumed first
    fetcher = offline_fetcher(
        candles([(0.7100, 0.7120, 0.7090, 0.7110), BOTH]),
        hourly([FLAT, BOTH]))
    r = run_rows(tmp_path, LONG, fetcher).iloc[0]
    assert (r["exit_reason"], r["both_hit"]) == ("SL", True)


# Recent trades

def test_open_and_pending_trades(tmp_path):
    fetcher = CandleFetcher()
    today = fetcher.now.replace(hour=0, minute=0, second=0) - dt.timedelta(days=1)
    recent = candles([(0.7100, 0.7120, 0.7090, 0.7110), FLAT], start=today
                     - dt.timedelta(days=1))
    fetcher.add(recent, start=dt.datetime(2000, 1, 1), end=fetcher.now)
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
    # 4 trades on 4 pairs: 1 request per pair and timeframe
    assert fetcher.requests == (4 if strategy == "fixed" else 8)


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
    written = read(output)
    assert list(written.columns[-7:]) == runner.RESULT_COLUMNS
    assert written["exit_reason"].tolist() == ["TP", "TP", "TP", "SL"]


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

    def failing_query(self, start, end=None, count=None, raise_errors=False):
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
    assert "Times are UTC time." in capsys.readouterr().out
