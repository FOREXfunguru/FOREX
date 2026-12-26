import re

import pandas as pd
import pytest

from datadir import DATA_DIR
from forex.trading_journal.journal_runner import JournalError
from forex.trading_journal.tradingview import (PineParams, journal_to_pine,
                                               main, pine_script, ticker,
                                               trade_tp)


@pytest.fixture
def sample_csv(tmp_path):
    """The sample journal: 4 trades in 2007-2018, times in UK time, labelled
    counter or cont in its strat column, with no end column."""
    df = pd.read_excel(DATA_DIR + "/testCounter.xlsx", sheet_name="trading_journal")
    path = tmp_path / "sample.csv"
    df.to_csv(path, index=False)
    return path


def calls(script):
    """The drawTrade calls in a script, as lists of their arguments."""
    found = re.findall(r"^    drawTrade\((.*)\)$", script, re.M)
    return [re.split(r", (?=(?:[^()]*\([^()]*\))*[^()]*$)", c) for c in found]


def test_ticker():
    assert ticker("AUD_USD") == "AUDUSD"
    assert ticker("xau_usd") == "XAUUSD"


@pytest.mark.parametrize("trade,expected", [
    ({"TP": 1.2, "entry": 1.1, "SL": 1.0, "RR": 3.0, "type": "long"}, 1.2),
    ({"TP": float("nan"), "entry": 1.1, "SL": 1.0, "RR": 2.0, "type": "long"}, 1.3),
    ({"TP": float("nan"), "entry": 105.293, "SL": 106.04, "RR": 1.5,
      "type": "short"}, 104.1725),
])
def test_trade_tp(trade, expected):
    assert trade_tp(pd.Series(trade)) == pytest.approx(expected)


def test_sample_journal(sample_csv):
    script = journal_to_pine(sample_csv)
    assert script.startswith("//@version=6\n")
    assert 'indicator("Trading journal", overlay = true' in script
    # one block per pair, in alphabetical order, calling its function
    blocks = re.findall(r'^if barstate.islastconfirmedhistory and '
                        r'syminfo.ticker == "(\w+)"\n    trades(\w+)1\(\)$',
                        script, re.M)
    assert blocks == [(t, t) for t in ["CADJPY", "EURAUD", "GBPAUD", "NZDUSD"]]
    drawn = calls(script)
    assert [c[0] for c in drawn] == [
        '"CAD_JPY 24APR2007D"', '"EUR_AUD 04DEC2018D"',
        '"GBP_AUD 11OCT2018H12"', '"NZD_USD 07NOV2008D"']


def test_times_and_prices(sample_csv):
    drawn = {c[0]: c[1:] for c in calls(journal_to_pine(sample_csv))}
    # 11/10/2018 21:00 UK time is 20:00 UTC; the SR line starts 30 H12
    # candles before it and, with no end, the boxes run 20 candles
    assert drawn['"GBP_AUD 11OCT2018H12"'] == [
        'timestamp("UTC", 2018, 9, 26, 20, 0)',
        'timestamp("UTC", 2018, 10, 11, 20, 0)',
        'timestamp("UTC", 2018, 10, 21, 20, 0)',
        "1.86016", "1.87384", "1.83942", "1.87074"]
    # in winter UK time is UTC
    assert drawn['"EUR_AUD 04DEC2018D"'][:3] == [
        'timestamp("UTC", 2018, 11, 3, 22, 0)',
        'timestamp("UTC", 2018, 12, 3, 22, 0)',
        'timestamp("UTC", 2018, 12, 23, 22, 0)']
    # no TP in the journal: it comes from the RR of 1.5
    assert float(drawn['"CAD_JPY 24APR2007D"'][5]) == pytest.approx(104.1725)


def test_only(sample_csv):
    script = journal_to_pine(sample_csv, only="counter")
    assert 'indicator("Trading journal: counter"' in script
    assert len(calls(script)) == 3
    assert "NZDUSD" not in script
    script = journal_to_pine(sample_csv, only=["counter", "cont"], title="Mine")
    assert 'indicator("Mine"' in script
    assert len(calls(script)) == 4


def test_only_unknown_label(sample_csv):
    with pytest.raises(JournalError, match="no trades with strat 'bogus'"):
        journal_to_pine(sample_csv, only="bogus")


def test_timezone(sample_csv):
    drawn = {c[0]: c[1:] for c in calls(journal_to_pine(sample_csv,
                                                        timezone="UTC"))}
    assert drawn['"GBP_AUD 11OCT2018H12"'][1] == 'timestamp("UTC", 2018, 10, 11, 21, 0)'


def test_end_column(tmp_path, caplog):
    path = tmp_path / "journal.csv"
    pd.DataFrame({
        "id": ["AUD_USD 15APR2025H8", 'EUR_GBP "odd" id', "NZD_USD bad end"],
        "timeframe": ["H8", "H8", "H8"],
        "start": ["15/04/25 19:11", "10/06/26 23:16", "02/01/26 10:00"],
        "end": ["21/04/25 04:37", "10/06/26 23:16", "soon"],
        "type": ["short", "long", "long"],
        "entry": [0.63441, 0.86329, 0.57],
        "SL": [0.6413, 0.86108, 0.565],
        "TP": [0.62455, 0.86766, 0.58],
        "SR": [0.63755, None, 0.566],
    }).to_csv(path, index=False)
    drawn = calls(journal_to_pine(path))
    # the end, in UK time, is converted to UTC like the start
    assert drawn[0][1:4] == ['timestamp("UTC", 2025, 4, 5, 18, 11)',
                             'timestamp("UTC", 2025, 4, 15, 18, 11)',
                             'timestamp("UTC", 2025, 4, 21, 3, 37)']
    # an end that isn't after the start, or can't be read, gives 20 candles
    assert drawn[1][3] == 'timestamp("UTC", 2026, 6, 17, 14, 16)'
    assert drawn[2][3] == 'timestamp("UTC", 2026, 1, 9, 2, 0)'
    assert "isn't after its start" in caplog.text
    assert "can't read its end" in caplog.text
    # quotes in an id are escaped; a missing SR is na
    assert drawn[1][0] == '"EUR_GBP \\"odd\\" id"'
    assert drawn[1][-1] == "na"


def test_params(sample_csv):
    params = PineParams(sr_candles=0, default_candles=2)
    drawn = {c[0]: c[1:] for c in calls(journal_to_pine(sample_csv,
                                                        params=params))}
    assert drawn['"EUR_AUD 04DEC2018D"'][:3] == [
        'timestamp("UTC", 2018, 12, 3, 22, 0)',
        'timestamp("UTC", 2018, 12, 3, 22, 0)',
        'timestamp("UTC", 2018, 12, 5, 22, 0)']
    with pytest.raises(ValueError):
        PineParams(default_candles=0)
    with pytest.raises(ValueError):
        PineParams(sr_candles=-1)


def test_trades_in_short_functions(tmp_path):
    # 5 trades of one pair, 2 to a function: 3 functions, called in one block
    path = tmp_path / "journal.csv"
    pd.DataFrame({
        "id": [f"AUD_USD {d:02d}APR2025H8" for d in range(1, 6)],
        "timeframe": ["H8"] * 5,
        "start": [f"{d:02d}/04/25 10:00" for d in range(1, 6)],
        "type": ["long"] * 5, "entry": [0.63] * 5, "SL": [0.62] * 5,
        "TP": [0.65] * 5,
    }).to_csv(path, index=False)
    script = journal_to_pine(path, params=PineParams(trades_per_function=2))
    functions = re.findall(r"^(trades\w+)\(\) =>\n((?:    drawTrade.*\n)+)",
                           script, re.M)
    assert [(name, body.count("drawTrade")) for name, body in functions] == [
        ("tradesAUDUSD1", 2), ("tradesAUDUSD2", 2), ("tradesAUDUSD3", 1)]
    assert script.endswith(
        'if barstate.islastconfirmedhistory and syminfo.ticker == "AUDUSD"\n'
        "    tradesAUDUSD1()\n    tradesAUDUSD2()\n    tradesAUDUSD3()\n")
    # the trades in time order
    assert [c[0] for c in calls(script)] == [
        f'"AUD_USD {d:02d}APR2025H8"' for d in range(1, 6)]
    with pytest.raises(ValueError):
        PineParams(trades_per_function=0)


def test_too_many_trades(sample_csv, caplog):
    journal_to_pine(sample_csv, params=PineParams(max_trades_per_pair=0))
    assert "TradingView shows only the last 0" in caplog.text


def test_pine_script_needs_no_file(sample_csv):
    from forex.trading_journal.journal_runner import load_journal
    df = load_journal(sample_csv)
    assert pine_script(df) == journal_to_pine(sample_csv)


def test_cli(sample_csv, tmp_path, capsys):
    output = tmp_path / "out.pine"
    assert main([str(sample_csv), "-o", str(output), "--only", "counter"]) == 0
    assert "wrote 3 trades" in capsys.readouterr().out
    assert output.read_text() == journal_to_pine(sample_csv, only=["counter"])


@pytest.mark.parametrize("only", [["--only", "counter", "cont"],
                                  ["--only", "counter", "--only", "cont"]])
def test_cli_several_labels(sample_csv, tmp_path, capsys, only):
    output = tmp_path / "out.pine"
    assert main([str(sample_csv), "-o", str(output)] + only) == 0
    assert "wrote 4 trades" in capsys.readouterr().out
    assert output.read_text() == journal_to_pine(sample_csv,
                                                 only=["counter", "cont"])


def test_cli_default_output_name(sample_csv, capsys):
    assert main([str(sample_csv)]) == 0
    assert sample_csv.with_suffix(".pine").exists()
    assert main([str(sample_csv), "--only", "cont"]) == 0
    assert sample_csv.with_name("sample_cont.pine").exists()


def test_cli_error(sample_csv, capsys):
    assert main([str(sample_csv), "--only", "bogus"]) == 1
    assert "forex-pine:" in capsys.readouterr().err
