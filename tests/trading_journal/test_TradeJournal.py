import os

from forex.trading_journal.trade_journal import TradeJournal


def test_fetch_trades(tjO):
    tlist = tjO.fetch_trades()

    assert len(tlist) == 4


def test_win_rate(tjO):
    (number_s, number_f, tot_pips) = tjO.win_rate(strats="counter")

    assert number_s == 2
    assert number_f == 1
    assert tot_pips == 275.0


def test_write_tradelist(t_object_list, tmp_path):
    td = TradeJournal(url=f"{tmp_path}/testCounter1.xlsx",
                      worksheet="trading_journal")

    td.write_tradelist(t_object_list, "outsheet")

    assert os.path.exists(f"{tmp_path}/testCounter1.xlsx") == 1


def _write_journal(path, rows):
    import pandas as pd

    pd.DataFrame(rows).to_excel(path, sheet_name="trading_journal",
                                index=False)


def test_empty_worksheet_raises(tmp_path):
    import pytest

    path = tmp_path / "empty.xlsx"
    _write_journal(path, {"id": [], "start": [], "end": [], "trend_i": []})
    with pytest.raises(Exception, match="No trades fetched"):
        TradeJournal(url=str(path), worksheet="trading_journal")


def test_fetch_trades_skips_rows_without_id(tmp_path):
    path = tmp_path / "journal.xlsx"
    _write_journal(path, {
        "id": ["AUD_USD 18APR2019D", None],
        "timeframe": ["D", "D"],
        "start": ["2019-04-17 22:00:00", "2019-04-18 22:00:00"],
        "type": ["short", "short"],
        "entry": [0.71433, 0.71433], "SL": [0.72187, 0.72187],
        "TP": [0.7030, 0.7030], "SR": [0.716, 0.716], "strat": ["c", "c"],
    })
    trades = TradeJournal(url=str(path),
                          worksheet="trading_journal").fetch_trades()
    assert len(trades) == 1
    assert trades[0].pair == "AUD_USD"


# ids are kept, and the pair is written in its own column

def test_write_tradelist_keeps_ids_and_writes_pairs(tmp_path):
    import shutil

    import pandas as pd
    from datadir import DATA_DIR

    path = tmp_path / "journal.xlsx"
    shutil.copy(DATA_DIR + "/testCounter.xlsx", path)
    tj = TradeJournal(url=str(path), worksheet="trading_journal")
    trades = tj.fetch_trades()
    assert [t.id for t in trades] == tj.df["id"].tolist()

    tj.write_tradelist(trades, "results")
    written = pd.read_excel(path, sheet_name="results")
    assert list(written.columns[:2]) == ["id", "pair"]
    assert written["id"].tolist() == ["GBP_AUD 11OCT2018H12", "EUR_AUD 04DEC2018D",
                                      "NZD_USD 07NOV2008D", "CAD_JPY 24APR2007D"]
    assert written["pair"].tolist() == ["GBP_AUD", "EUR_AUD", "NZD_USD", "CAD_JPY"]
    # no index column
    assert not any(str(c).startswith("Unnamed") for c in written.columns)


def test_write_tradelist_gives_an_id_to_trades_without_one(t_object, tmp_path):
    import pandas as pd

    path = tmp_path / "journal.xlsx"
    tj = TradeJournal(url=str(path), worksheet="trading_journal")
    tj.write_tradelist([t_object], "results")
    written = pd.read_excel(path, sheet_name="results")
    assert written["id"].tolist() == ["AUD_USD 20170410"]
    assert written["pair"].tolist() == ["AUD_USD"]


def test_pair_column_is_used_over_the_id(tmp_path):
    path = tmp_path / "journal.xlsx"
    _write_journal(path, {
        "id": ["trade 1"], "pair": ["AUD_USD"], "timeframe": ["D"],
        "start": ["2019-04-17 22:00:00"], "type": ["short"],
        "entry": [0.71433], "SL": [0.72187], "TP": [0.7030], "SR": [0.716],
    })
    trades = TradeJournal(url=str(path),
                          worksheet="trading_journal").fetch_trades()
    assert (trades[0].pair, trades[0].id) == ("AUD_USD", "trade 1")
