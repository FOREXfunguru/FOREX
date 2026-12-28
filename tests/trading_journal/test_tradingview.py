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


def trend_lines(script):
    """The drawTrendLine calls in a script, as lists of their arguments."""
    found = re.findall(r"^    drawTrendLine\((.*)\)$", script, re.M)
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
    # a journal without forex-journal's pullback columns: no trend lines
    assert trend_lines(script) == []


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


@pytest.fixture
def results_csv(tmp_path):
    """Trades with forex-journal's pullback columns, times in UK time."""
    line = "01/10/2026 06:00 1.18250; 16/10/2026 14:00 1.17314"
    path = tmp_path / "results.csv"
    pd.DataFrame({
        "id": ["EUR_USD winter", "EUR_USD not a pullback", "EUR_USD no line",
               "EUR_GBP summer", "AUD_NZD daily", "AUD_NZD bad line"],
        "timeframe": ["H8", "H8", "H8", "H8", "D", "D"],
        "start": ["03/11/26 07:30", "04/11/26 10:00", "05/11/26 10:00",
                  "10/06/26 23:16", "15/01/25 10:00", "16/01/25 10:00"],
        "type": ["short", "short", "short", "long", "long", "long"],
        "entry": [1.163, 1.163, 1.163, 0.863, 1.10, 1.10],
        "SL": [1.171, 1.171, 1.171, 0.861, 1.09, 1.09],
        "TP": [1.145, 1.145, 1.145, 0.867, 1.12, 1.12],
        "pullback_calc": ["Y", "N", "Y", "Y", "Y", "Y"],
        "trend_line_calc": [line, line, None,
                            "01/06/2026 06:00 0.86000; 05/06/2026 14:00 0.86100",
                            "01/01/2025 22:00 1.08000; 08/01/2025 22:00 1.09000",
                            "soon"],
        "trend_line_price_calc": [1.16321, 1.16321, None, 0.8622, 1.095, 1.1],
    }).to_csv(path, index=False)
    return path


def test_pullback_trend_lines(results_csv, caplog):
    script = journal_to_pine(results_csv)
    # only for the pullback trades with a line: from its first point, in UTC,
    # to its price at the open of the trade's candle, also in UTC
    assert trend_lines(script) == [
        # a daily candle opens at 17:00 New York time, 22:00 UTC in winter
        ['timestamp("UTC", 2025, 1, 1, 22, 0)', "1.08",
         'timestamp("UTC", 2025, 1, 14, 22, 0)', "1.095"],
        # an H8 one at 21:00, 05:00 and 13:00 UTC in summer
        ['timestamp("UTC", 2026, 6, 1, 5, 0)', "0.86",
         'timestamp("UTC", 2026, 6, 10, 21, 0)', "0.8622"],
        # and at 22:00, 06:00 and 14:00 in winter
        ['timestamp("UTC", 2026, 10, 1, 5, 0)', "1.1825",
         'timestamp("UTC", 2026, 11, 3, 6, 0)', "1.16321"]]
    # each right after its trade, in the same function
    assert re.search(r'drawTrade\("EUR_USD winter".*\n    drawTrendLine\(', script)
    assert "AUD_NZD bad line: can't read its trend_line_calc" in caplog.text
    # every trade is still drawn
    assert len(calls(script)) == 6


def test_cli_trend_lines(results_csv, tmp_path, capsys):
    assert main([str(results_csv), "-o", str(tmp_path / "out.pine")]) == 0
    assert "wrote 6 trades, 3 with a trend line, to" in capsys.readouterr().out


def test_too_many_lines(tmp_path, caplog):
    # 200 pullback trades of one pair: 400 lines for the trades, 200 trend lines
    path = tmp_path / "results.csv"
    pd.DataFrame({
        "id": [f"AUD_USD {k}" for k in range(200)],
        "timeframe": ["H8"] * 200,
        "start": [f"{1 + k % 28:02d}/{1 + k // 28:02d}/25 10:00" for k in range(200)],
        "type": ["long"] * 200, "entry": [0.63] * 200, "SL": [0.62] * 200,
        "TP": [0.65] * 200, "pullback_calc": ["Y"] * 200,
        "trend_line_calc": ["01/01/2024 06:00 0.60000; 01/02/2024 06:00 0.61000"] * 200,
        "trend_line_price_calc": [0.62] * 200,
    }).to_csv(path, index=False)
    journal_to_pine(path)
    assert ("AUDUSD has 200 trades and 200 trend lines: TradingView shows only "
            "the last 500 lines") in caplog.text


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
