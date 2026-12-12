import pandas as pd
import pytest

from forex.trading_journal.journal_runner import JournalError
from forex.trading_journal.oanda_import import (DEFAULT_COLUMNS,
                                                import_transactions, main,
                                                read_transactions, trade_id,
                                                trades_from_transactions)

HEADER = ["TICKET", "TRANSACTION DATE", "TRANSACTION TYPE", "DETAILS",
          "INSTRUMENT", "PRICE", "UNITS", "DIRECTION", "SPREAD COST",
          "STOP LOSS", "GUARANTEED STOP LOSS", "TAKE PROFIT", "TRAILING STOP",
          "FINANCING", "COMMISSION", "GSL FEE", "GSL PREMIUM",
          "CONVERSION RATE", "PL", "AMOUNT", "BALANCE"]


def tx(ticket, time, kind, details="", instrument="", price="", units="",
       direction="", sl="", tp="", pl=""):
    """One made-up transaction row."""
    return {"TICKET": ticket, "TRANSACTION DATE": f"{time} GMT",
            "TRANSACTION TYPE": kind, "DETAILS": details,
            "INSTRUMENT": instrument, "PRICE": price, "UNITS": units,
            "DIRECTION": direction, "STOP LOSS": sl, "TAKE PROFIT": tp,
            "PL": pl}


def market_open(ticket, time, instrument, price, direction, sl, tp):
    """A market order with an SL and TP, its fill, and the two orders it
    creates, as OANDA lists them."""
    return [tx(f"{ticket}-0", time, "MARKET_ORDER", "CLIENT_ORDER", instrument,
               units="1.00", direction=direction, sl=sl, tp=tp),
            tx(f"{ticket + 1}-0", time, "ORDER_FILL", "MARKET_ORDER", instrument,
               price, "1.00", direction, pl="0.00000"),
            tx(f"{ticket + 2}-0", time, "TAKE_PROFIT_ORDER", "ON_FILL", price=tp),
            tx(f"{ticket + 3}-0", time, "STOP_LOSS_ORDER", "ON_FILL", price=sl)]


def closed_by(ticket, time, order, instrument, price, direction, pl):
    """The fill of a trade's stop-loss or take-profit."""
    return [tx(f"{ticket}-0", time, "ORDER_FILL", order, instrument, price,
               "1.00", direction, pl=pl),
            tx(f"{ticket + 1}-0", time, "ORDER_CANCEL", "LINKED_TRADE_CLOSED")]


def write_export(path, rows):
    df = pd.DataFrame(rows).reindex(columns=HEADER, fill_value="")
    # OANDA's export starts with a byte order mark
    df.to_csv(path, index=False, encoding="utf-8-sig")
    return path


@pytest.fixture
def export(tmp_path):
    """Four trades: a long closed by its SL, a short closed by its TP in
    summer time, a short still open, and the close of a trade opened before
    the export."""
    rows = (
        [tx("100-0", "2026-12-03 22:00:00", "DAILY_FINANCING"),
         tx("", "2026-12-03 22:00:00", "DAILY_FINANCING", "Trade ID: 90",
            "NZD/USD")]
        + closed_by(101, "2026-12-04 10:00:00", "TAKE_PROFIT_ORDER", "NZD/USD",
                    "0.58000", "Buy", "0.00400")
        + market_open(110, "2026-07-01 07:30:00", "GBP/USD", "1.27000", "Sell",
                      "1.27500", "1.26000")
        + closed_by(120, "2026-07-03 15:00:00", "TAKE_PROFIT_ORDER", "GBP/USD",
                    "1.26000", "Buy", "0.01000")
        + market_open(130, "2026-12-07 09:15:00", "USD/JPY", "150.00000", "Buy",
                      "149.00000", "152.00000")
        + market_open(140, "2026-12-08 10:30:00", "EUR/CHF", "0.94000", "Sell",
                      "0.94500", "0.93000")
        + closed_by(150, "2026-12-08 13:45:00", "STOP_LOSS_ORDER", "USD/JPY",
                    "149.00000", "Sell", "-0.00670"))
    return write_export(tmp_path / "transactions.csv", rows)


def test_trade_id():
    from datetime import datetime
    assert trade_id("USD_JPY", datetime(2026, 12, 7, 9, 15), "H8") == "USDJPY 07DEC2026H8"
    assert trade_id("EUR_USD", datetime(2026, 3, 1), "D") == "EURUSD 01MAR2026D"


def test_trades(export, caplog):
    trades = trades_from_transactions(read_transactions(export))
    assert [(t.pair, t.type, t.entry, t.SL, t.TP, t.exit, t.outcome) for t in trades] == [
        ("GBP_USD", "short", "1.27000", "1.27500", "1.26000", "1.26000", "TP"),
        ("USD_JPY", "long", "150.00000", "149.00000", "152.00000", "149.00000", "SL"),
        ("EUR_CHF", "short", "0.94000", "0.94500", "0.93000", None, None)]
    assert "NZD/USD: closes a short trade opened before the export" in caplog.text


def test_journal_rows(export):
    rows = import_transactions(export).fillna("")
    assert list(rows.columns) == DEFAULT_COLUMNS
    assert rows[["id", "type", "start", "end", "outcome"]].values.tolist() == [
        # in July UK time is GMT+1
        ["GBPUSD 01JUL2026H8", "short", "01/07/2026 08:30:00",
         "03/07/2026 16:00:00", "TP"],
        ["USDJPY 07DEC2026H8", "long", "07/12/2026 09:15:00",
         "08/12/2026 13:45:00", "SL"],
        ["EURCHF 08DEC2026H8", "short", "08/12/2026 10:30:00", "", ""]]
    assert rows["timeframe"].unique().tolist() == ["H8"]
    assert rows["SR"].unique().tolist() == [""]


def test_options(export):
    rows = import_transactions(export, timeframe="D", strategy="breakout",
                               timezone="UTC")
    assert rows["id"].tolist()[0] == "GBPUSD 01JUL2026D"
    assert rows["start"].tolist()[0] == "01/07/2026 07:30:00"
    assert rows["strategy"].unique().tolist() == ["breakout"]


def test_like_copies_columns_and_skips_existing(export, tmp_path, caplog):
    journal = tmp_path / "journal.csv"
    pd.DataFrame({
        "timeframe": ["H8"], "id": ["USDJPY 07DEC2026H8"], "strat": ["x"],
        "type": ["long"], "start": ["07/12/2026 09:17:00"], "entry": [150.0],
        "SL": [149.0], "TP": [152.0], "notes": ["mine"]}).to_csv(journal, index=False)
    rows = import_transactions(export, like=journal, strategy="breakout")
    assert list(rows.columns) == ["timeframe", "id", "strat", "type", "start",
                                  "entry", "SL", "TP", "notes"]
    # the USD/JPY trade is already in the journal, 2 minutes apart
    assert rows["id"].tolist() == ["GBPUSD 01JUL2026H8", "EURCHF 08DEC2026H8"]
    assert rows["strat"].unique().tolist() == ["breakout"]
    assert rows["notes"].unique().tolist() == [""]
    assert "1 trade(s) already in journal.csv" in caplog.text
    rows = import_transactions(export, like=journal, skip_existing=False)
    assert len(rows) == 3


def test_manual_close_and_order_levels(tmp_path):
    rows = [
        # no stop-loss or take-profit orders listed after the fill: the
        # levels come from the order
        tx("1-0", "2026-12-01 10:00:00", "MARKET_ORDER", "CLIENT_ORDER",
           "EUR/USD", units="1.00", direction="Buy", sl="1.05000", tp="1.07000"),
        tx("2-0", "2026-12-01 10:00:00", "ORDER_FILL", "MARKET_ORDER", "EUR/USD",
           "1.06000", "1.00", "Buy", pl="0.00000"),
        # closed by hand
        tx("3-0", "2026-12-02 11:00:00", "MARKET_ORDER", "TRADE_CLOSE",
           "EUR/USD", units="1.00", direction="Sell"),
        tx("4-0", "2026-12-02 11:00:00", "ORDER_FILL", "MARKET_ORDER", "EUR/USD",
           "1.06200", "1.00", "Sell", pl="0.00200")]
    trades = trades_from_transactions(read_transactions(
        write_export(tmp_path / "t.csv", rows)))
    assert len(trades) == 1
    t = trades[0]
    assert (t.SL, t.TP, t.exit, t.outcome) == ("1.05000", "1.07000", "1.06200", None)
    assert t.end is not None


def test_two_open_trades_on_a_pair(tmp_path):
    rows = (market_open(10, "2026-12-01 10:00:00", "EUR/USD", "1.06000", "Buy",
                        "1.05000", "1.08000")
            + market_open(20, "2026-12-01 18:00:00", "EUR/USD", "1.06500", "Buy",
                          "1.06000", "1.07000")
            # the second trade's TP: the trade whose TP is at the price
            + closed_by(30, "2026-12-02 11:00:00", "TAKE_PROFIT_ORDER",
                        "EUR/USD", "1.07000", "Sell", "0.00500"))
    trades = trades_from_transactions(read_transactions(
        write_export(tmp_path / "t.csv", rows)))
    assert [(t.entry, t.outcome) for t in trades] == [("1.06000", None),
                                                      ("1.06500", "TP")]


def test_partial_close(tmp_path, caplog):
    rows = [
        tx("1-0", "2026-12-01 10:00:00", "MARKET_ORDER", "CLIENT_ORDER",
           "EUR/USD", units="2.00", direction="Sell", sl="1.07000", tp="1.05000"),
        tx("2-0", "2026-12-01 10:00:00", "ORDER_FILL", "MARKET_ORDER", "EUR/USD",
           "1.06000", "2.00", "Sell", pl="0.00000"),
        tx("3-0", "2026-12-01 10:00:00", "TAKE_PROFIT_ORDER", "ON_FILL", price="1.05000"),
        tx("4-0", "2026-12-01 10:00:00", "STOP_LOSS_ORDER", "ON_FILL", price="1.07000"),
        tx("5-0", "2026-12-02 11:00:00", "MARKET_ORDER", "TRADE_CLOSE",
           "EUR/USD", units="1.00", direction="Buy"),
        tx("6-0", "2026-12-02 11:00:00", "ORDER_FILL", "MARKET_ORDER", "EUR/USD",
           "1.05500", "1.00", "Buy", pl="0.00500"),
        tx("7-0", "2026-12-03 12:00:00", "ORDER_FILL", "TAKE_PROFIT_ORDER",
           "EUR/USD", "1.05000", "1.00", "Buy", pl="0.01000")]
    trades = trades_from_transactions(read_transactions(
        write_export(tmp_path / "t.csv", rows)))
    assert [(t.type, t.exit, t.outcome, t.remaining) for t in trades] == [
        ("short", "1.05000", "TP", 0)]
    assert "closes 1 of the 2 units" in caplog.text


def test_not_an_export(tmp_path):
    path = tmp_path / "other.csv"
    pd.DataFrame({"a": [1]}).to_csv(path, index=False)
    with pytest.raises(JournalError, match="not an OANDA transaction export"):
        read_transactions(path)


def test_cli(export, tmp_path, capsys):
    output = tmp_path / "out.csv"
    assert main([str(export), "-o", str(output), "--strategy", "breakout"]) == 0
    assert "wrote 3 trades" in capsys.readouterr().out
    assert len(pd.read_csv(output)) == 3
    assert main([str(export)]) == 0
    assert "(1 still open)" in capsys.readouterr().out
    assert (tmp_path / "transactions_journal.csv").exists()


def test_cli_error(tmp_path, capsys):
    assert main([str(tmp_path / "missing.csv")]) == 1
    assert "forex-oanda-import:" in capsys.readouterr().err
