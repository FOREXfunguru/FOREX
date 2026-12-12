"""Turn an OANDA transaction history export into trading journal rows.

OANDA's web platform exports an account's transactions as a .csv file
(columns TICKET, TRANSACTION DATE, TRANSACTION TYPE, DETAILS, INSTRUMENT,
PRICE, UNITS, DIRECTION, STOP LOSS, TAKE PROFIT, PL, ...). This module
pieces each trade together from it:

- the fill that opened it gives the pair, type (Buy: long, Sell: short),
  start and entry;
- the stop-loss and take-profit set with it give the SL and TP;
- the fill that closed it gives the end and exit, and the outcome: SL or TP
  when its stop-loss or take-profit closed it.

Times in the export are GMT; the journal's are written in its time zone
(tjournal_params.timezone, Europe/London by default).

Example:
    from forex.trading_journal.oanda_import import import_transactions

    trades = import_transactions("transactions.csv", output="new_trades.csv",
                                 like="journal.csv", strategy="breakout")

Or from the command line:
    forex-oanda-import transactions.csv -o new_trades.csv --like journal.csv
"""
import argparse
import logging
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

import pandas as pd

from forex.params import tjournal_params
from forex.trading_journal.journal_runner import (JournalError, _missing,
                                                  _zone, from_utc,
                                                  pair_from_id, parse_start,
                                                  to_utc)

logger = logging.getLogger(__name__)

# The columns written when no journal is given to copy the columns from
DEFAULT_COLUMNS = ["timeframe", "id", "strategy", "type", "start", "end",
                   "entry", "SL", "TP", "SR", "exit", "outcome"]

# How the journal writes times
TIME_FORMAT = "%d/%m/%Y %H:%M:%S"

# Fills of these orders close a trade, with this outcome
CLOSING_ORDERS = {"STOP_LOSS_ORDER": "SL", "GUARANTEED_STOP_LOSS_ORDER": "SL",
                  "TRAILING_STOP_LOSS_ORDER": "SL", "TAKE_PROFIT_ORDER": "TP"}

# An existing journal trade on the same pair starting within this time of
# an imported one is taken to be the same trade
SAME_TRADE = timedelta(minutes=5)

MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP",
          "OCT", "NOV", "DEC"]


@dataclass
class ImportedTrade:
    """A trade pieced together from the transactions. Times are UTC."""
    pair: str
    type: str
    start: datetime
    entry: str
    units: float
    SL: Optional[str] = None
    TP: Optional[str] = None
    end: Optional[datetime] = None
    exit: Optional[str] = None
    outcome: Optional[str] = None
    # units still open
    remaining: float = field(init=False)

    def __post_init__(self):
        self.remaining = self.units


def _text(value) -> str:
    """A cell as stripped text, '' when empty."""
    return "" if _missing(value) else str(value).strip()


def _time(value) -> datetime:
    """A TRANSACTION DATE such as '2026-12-09 07:29:34 GMT', as UTC."""
    text = _text(value)
    if text.endswith((" GMT", " UTC")):
        text = text[:-4]
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise JournalError(f"not a transaction date: {value!r}") from None


def _number(value) -> float:
    return float(_text(value) or 0)


def read_transactions(path) -> pd.DataFrame:
    """Read an OANDA transaction history export, oldest first."""
    try:
        df = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
    except FileNotFoundError:
        raise JournalError(f"{path}: no such file") from None
    df.columns = [str(c).strip().upper() for c in df.columns]
    needed = ["TRANSACTION DATE", "TRANSACTION TYPE", "DETAILS", "INSTRUMENT",
              "PRICE", "UNITS", "DIRECTION", "STOP LOSS", "TAKE PROFIT"]
    missing = [c for c in needed if c not in df.columns]
    if missing:
        raise JournalError(f"{path}: not an OANDA transaction export: missing "
                           f"column(s) {', '.join(missing)}")
    df = df.fillna("")
    df["time"] = df["TRANSACTION DATE"].map(_time)
    # keep the file's order within a second: OANDA lists an order's fill
    # before the stop-loss and take-profit it creates
    df["_order"] = range(len(df))
    return df.sort_values(["time", "_order"]).reset_index(drop=True)


def _order_row(df: pd.DataFrame, i: int, instrument: str):
    """The order row, at the same time as fill i, that the fill comes from."""
    same = df[(df["time"] == df.at[i, "time"]) & (df.index < i)
              & (df["INSTRUMENT"] == instrument)
              & df["TRANSACTION TYPE"].str.endswith("_ORDER")]
    return same.iloc[-1] if len(same) else None


def _on_fill_price(df: pd.DataFrame, i: int, order_type: str) -> Optional[str]:
    """The price of the stop-loss or take-profit created with fill i."""
    after = df[(df["time"] == df.at[i, "time"]) & (df.index > i)
               & (df["TRANSACTION TYPE"] == order_type)
               & (df["DETAILS"] == "ON_FILL")]
    if after.empty:
        return None
    return _text(after.iloc[0]["PRICE"]) or None


def _is_close(df: pd.DataFrame, i: int, open_trades: List[ImportedTrade],
              pair: str, side: str) -> bool:
    """Whether fill i closes a trade rather than opening one."""
    row = df.loc[i]
    if row["DETAILS"] in CLOSING_ORDERS:
        return True
    order = _order_row(df, i, row["INSTRUMENT"])
    if order is not None and "CLOSE" in order["DETAILS"].upper():
        return True
    # a fill against an open trade that makes a profit or loss closes it
    opposite = [t for t in open_trades if t.pair == pair and t.type != side]
    return bool(opposite) and _number(row.get("PL", "")) != 0


def _pick_trade(candidates: List[ImportedTrade], outcome: Optional[str],
                price: float) -> ImportedTrade:
    """The open trade a closing fill belongs to: for a stop-loss or
    take-profit fill, the one whose SL or TP is nearest its price; else the
    oldest."""
    if outcome is not None:
        level = "SL" if outcome == "SL" else "TP"
        with_level = [t for t in candidates if getattr(t, level)]
        if with_level:
            return min(with_level,
                       key=lambda t: abs(float(getattr(t, level)) - price))
    return candidates[0]


def trades_from_transactions(df: pd.DataFrame) -> List[ImportedTrade]:
    """Piece the trades together from read_transactions' table, oldest
    first. A trade still open has no end, exit or outcome. Fills that close
    a trade opened before the export are skipped, with a warning."""
    trades: List[ImportedTrade] = []
    open_trades: List[ImportedTrade] = []
    fills = df[df["TRANSACTION TYPE"] == "ORDER_FILL"]
    for i, row in fills.iterrows():
        instrument = row["INSTRUMENT"]
        if not instrument:
            continue
        pair = instrument.replace("/", "_").upper()
        side = "long" if row["DIRECTION"].lower() == "buy" else "short"
        units = abs(_number(row["UNITS"]))
        if _is_close(df, i, open_trades, pair, side):
            candidates = [t for t in open_trades
                          if t.pair == pair and t.type != side]
            if not candidates:
                logger.warning("%s %s: closes a %s trade opened before the "
                               "export: skipped", row["TRANSACTION DATE"],
                               instrument, "long" if side == "short" else "short")
                continue
            outcome = CLOSING_ORDERS.get(row["DETAILS"])
            trade = _pick_trade(candidates, outcome, _number(row["PRICE"]))
            trade.remaining -= units
            trade.end, trade.exit = row["time"], _text(row["PRICE"])
            trade.outcome = outcome
            if trade.remaining > 1e-9:
                logger.warning("%s %s: closes %g of the %g units of the trade "
                               "opened %s", row["TRANSACTION DATE"], instrument,
                               units, trade.units, trade.start)
            else:
                open_trades.remove(trade)
            continue
        order = _order_row(df, i, instrument)
        trade = ImportedTrade(
            pair=pair, type=side, start=row["time"], entry=_text(row["PRICE"]),
            units=units,
            SL=_on_fill_price(df, i, "STOP_LOSS_ORDER")
            or (_text(order["STOP LOSS"]) if order is not None else None) or None,
            TP=_on_fill_price(df, i, "TAKE_PROFIT_ORDER")
            or (_text(order["TAKE PROFIT"]) if order is not None else None) or None)
        trades.append(trade)
        open_trades.append(trade)
    return trades


def trade_id(pair: str, start: datetime, timeframe: str) -> str:
    """A journal id such as 'CHFJPY 09DEC2026H8': the pair, the start's date
    and the timeframe."""
    return (f"{pair.replace('_', '')} {start.day:02d}{MONTHS[start.month - 1]}"
            f"{start.year}{timeframe}")


def journal_rows(trades: List[ImportedTrade], columns: List[str],
                 timeframe: str = "H8", strategy: str = "",
                 timezone: Optional[str] = None) -> pd.DataFrame:
    """The trades as journal rows with these columns, times in 'timezone'.
    Columns the export has nothing for are left empty."""
    zone = _zone(timezone)
    rows = []
    for t in trades:
        start = from_utc(t.start, zone)
        end = from_utc(t.end, zone) if t.end else None
        values = {"timeframe": timeframe,
                  "id": trade_id(t.pair, start, timeframe),
                  "pair": t.pair, "strategy": strategy, "strat": strategy,
                  "type": t.type, "start": f"{start:{TIME_FORMAT}}",
                  "end": f"{end:{TIME_FORMAT}}" if end else "",
                  "entry": t.entry, "SL": t.SL or "", "TP": t.TP or "",
                  "exit": t.exit or "", "outcome": t.outcome or ""}
        rows.append({c: values.get(c, "") for c in columns})
    return pd.DataFrame(rows, columns=columns)


def _existing_trades(journal: pd.DataFrame, zone):
    """(pair, start in UTC) of the trades already in a journal. Rows
    without a readable pair or start are ignored."""
    found = []
    for _, row in journal.iterrows():
        pair = _text(row.get("pair")) or pair_from_id(row.get("id"))
        try:
            start = to_utc(parse_start(row.get("start")), zone)
        except (ValueError, AttributeError):
            continue
        if pair:
            found.append((pair.upper(), start))
    return found


def import_transactions(path, output=None, like=None, timeframe: str = "H8",
                        strategy: str = "", timezone: Optional[str] = None,
                        sheet_name: str = "trading_journal",
                        skip_existing: bool = True) -> pd.DataFrame:
    """Read an OANDA transaction export and return its trades as journal rows.

    Arguments:
        path: the export, a .csv file
        output: where to write the rows (.csv); None writes nothing
        like: a journal (.csv or .xlsx) to copy the columns from, in its
              order. Defaults to DEFAULT_COLUMNS
        timeframe: the timeframe column, and the end of each id
        strategy: the strategy (or strat) column
        timezone: time zone to write the times in; defaults to
                  tjournal_params.timezone
        skip_existing: with 'like', leave out trades the journal already
                       has: the same pair, starting within 5 minutes

    Returns:
        the rows
    """
    zone = _zone(timezone)
    trades = trades_from_transactions(read_transactions(path))
    columns = DEFAULT_COLUMNS
    if like is not None:
        like = Path(like)
        journal = (pd.read_excel(like, sheet_name=sheet_name, dtype=str)
                   if like.suffix.lower() in (".xlsx", ".xlsm")
                   else pd.read_csv(like, dtype=str))
        columns = [str(c).strip() for c in journal.columns]
        if skip_existing:
            existing = _existing_trades(journal, zone)
            kept = []
            for t in trades:
                if any(p == t.pair and abs(s - t.start) <= SAME_TRADE
                       for p, s in existing):
                    logger.info("%s %s: already in %s", t.pair, t.start, like)
                else:
                    kept.append(t)
            if len(kept) < len(trades):
                logger.warning("%d trade(s) already in %s: left out",
                               len(trades) - len(kept), like.name)
            trades = kept
    rows = journal_rows(trades, columns, timeframe=timeframe,
                        strategy=strategy, timezone=zone.key)
    if output is not None:
        rows.to_csv(output, index=False)
    return rows


def main(argv=None) -> int:
    """Command-line entry point: forex-oanda-import EXPORT [-o OUTPUT] ..."""
    parser = argparse.ArgumentParser(
        prog="forex-oanda-import",
        description="Turn an OANDA transaction history export (.csv) into "
                    "trading journal rows: pair, type, start, end, entry, SL, "
                    "TP, exit and outcome. Needs no OANDA token.")
    parser.add_argument("export", help="the OANDA transaction export, a .csv file")
    parser.add_argument("-o", "--output",
                        help="where to write the rows (default: "
                             "<export>_journal.csv)")
    parser.add_argument("--like", metavar="JOURNAL",
                        help="a journal (.csv or .xlsx) to copy the columns "
                             "from; trades it already has are left out")
    parser.add_argument("--keep-existing", action="store_true",
                        help="with --like, keep trades the journal already has")
    parser.add_argument("--timeframe", default="H8",
                        help="timeframe to write for every trade (default: "
                             "%(default)s)")
    parser.add_argument("--strategy", default="",
                        help="strategy label to write for every trade")
    parser.add_argument("--timezone", default=tjournal_params.timezone,
                        metavar="ZONE",
                        help="time zone to write the times in (default: "
                             "%(default)s); the export's are GMT")
    parser.add_argument("--sheet", default="trading_journal",
                        help="worksheet to read from an .xlsx journal")
    args = parser.parse_args(argv)

    export = Path(args.export)
    output = args.output or export.with_name(f"{export.stem}_journal.csv")
    try:
        rows = import_transactions(export, output=output, like=args.like,
                                   timeframe=args.timeframe,
                                   strategy=args.strategy,
                                   timezone=args.timezone,
                                   sheet_name=args.sheet,
                                   skip_existing=not args.keep_existing)
    except (JournalError, ValueError) as err:
        print(f"forex-oanda-import: {err}", file=sys.stderr)
        return 1
    still_open = int((rows["end"] == "").sum()) if "end" in rows else 0
    print(f"wrote {len(rows)} trades to {output}"
          + (f" ({still_open} still open)" if still_open else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
