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
