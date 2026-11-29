"""Run the trades in a trading journal against OANDA prices.

A journal is a .csv or .xlsx file with one trade per row. Each trade is
replayed on the candles that followed its start, to find whether its entry
was reached and then whether its stop-loss (SL) or take-profit (TP) was hit
first.

Candles are downloaded in bulk, a few requests per pair and timeframe, and
kept in memory, so a journal of hundreds of trades needs only a handful of
API calls.

Example:
    from forex.trading_journal.journal_runner import run_journal, summarise

    results = run_journal("trades.csv", output="results.csv")
    print(summarise(results))

Or from the command line:
    forex-journal trades.csv -o results.csv
"""
import argparse
import logging
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd
import requests

from forex.api.oanda.connect import Connect, OandaAPIError, OandaAuthError
from forex.candle import Candle, CandleList
from forex.params import trade_management_params
from forex.trading_journal.open_trade import (AwareTrade, BreakEvenTrade,
                                              FixedTrade, TrackingAwareTrade,
                                              TrackingTrade, UnawareTrade)
from forex.utils import try_parsing_date

j_logger = logging.getLogger(__name__)

# Trade-management strategies, by the name used in run_journal and the CLI
STRATEGIES = {
    "fixed": FixedTrade,
    "unaware": UnawareTrade,
    "aware": AwareTrade,
    "breakeven": BreakEvenTrade,
    "tracking": TrackingTrade,
    "trackingaware": TrackingAwareTrade,
}

REQUIRED_COLUMNS = ["pair", "timeframe", "start", "type", "entry", "SL"]

# Columns added to the journal by run_journal
RESULT_COLUMNS = ["entered", "entry_time", "exit_reason", "exit_price",
                  "exit_time", "pips", "both_hit"]

# Smaller candles used to decide whether the SL or the TP came first when a
# candle touches both
FINER_TIMEFRAME = {"D": "H1", "H12": "H1", "H8": "H1", "H6": "M30",
                   "H4": "M15", "H3": "M15", "H2": "M15", "H1": "M5"}

# Candles per request; OANDA's limit is 5000
CHUNK_CANDLES = 4500


class JournalError(ValueError):
    """The journal is missing columns or has invalid trades."""


def candle_period(timeframe: str) -> timedelta:
    """Length of one candle: 'D', 'H<n>' or 'M<n>'."""
    if timeframe == "D":
        return timedelta(days=1)
    m = re.fullmatch(r"([HM])(\d+)", timeframe)
    if not m:
        raise ValueError(f"Unsupported timeframe: {timeframe}")
    n = int(m.group(2))
    return timedelta(hours=n) if m.group(1) == "H" else timedelta(minutes=n)


def _now() -> datetime:
    """Current UTC time, as naive datetime like candle times, with a small
    margin: OANDA rejects requests that end in the future."""
    return (datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)
            - timedelta(minutes=2))


def _missing(value) -> bool:
    """True for None, NaN and pandas' missing values"""
    if value is None or isinstance(value, str):
        return value is None
    try:
        return bool(pd.isna(value))
    except (TypeError, ValueError):
        return False


# Loading and checking a journal

def load_journal(path, sheet_name: str = "trading_journal") -> pd.DataFrame:
    """Read a journal from a .csv or .xlsx file and check every trade.

    Required columns: pair, timeframe, start, type, entry, SL, and TP or RR
    (or both). Any other columns, such as id or strat, are kept. Empty cells
    and 'n.a.' count as missing.

    Raises:
        JournalError: listing every problem, by spreadsheet row number
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        df = pd.read_csv(path)
    elif suffix in (".xlsx", ".xlsm"):
        df = pd.read_excel(path, sheet_name=sheet_name)
    else:
        raise JournalError(f"{path}: expected a .csv or .xlsx file")

    df.columns = [str(c).strip() for c in df.columns]
    df = df.replace("n.a.", float("nan")).dropna(how="all")

    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if "TP" not in df.columns and "RR" not in df.columns:
        missing.append("TP or RR")
    if missing:
        raise JournalError(f"{path}: missing column(s): {', '.join(missing)}")
    if df.empty:
        raise JournalError(f"{path}: no trades found")
    for col in ("TP", "RR"):
        if col not in df.columns:
            df[col] = float("nan")

    for col in ("pair", "timeframe", "type", "start"):
        df[col] = df[col].map(lambda v: v.strip() if isinstance(v, str) else v)
    df["type"] = df["type"].map(lambda v: v.lower() if isinstance(v, str) else v)

    problems = []
    for ix, row in df.iterrows():
        # +2: spreadsheet rows count from 1 and the first holds the header
        problems += [f"row {ix + 2}: {p}" for p in _row_problems(row)]
    if problems:
        raise JournalError(f"{path}: invalid trades:\n  " + "\n  ".join(problems))

    df["start"] = df["start"].map(try_parsing_date)
    for col in ("entry", "SL", "TP", "RR"):
        df[col] = pd.to_numeric(df[col])
    return df


def _row_problems(row) -> List[str]:
    problems = []
    if not (isinstance(row["pair"], str)
            and re.fullmatch(r"[A-Z]{3}_[A-Z]{3}", row["pair"])):
        problems.append(f"pair must look like AUD_USD, got {row['pair']!r}")
    if not (isinstance(row["timeframe"], str)
            and re.fullmatch(r"D|H\d+", row["timeframe"])):
        problems.append("timeframe must be D or H<hours> (e.g. H4), "
                        f"got {row['timeframe']!r}")
    if row["type"] not in ("long", "short"):
        problems.append(f"type must be long or short, got {row['type']!r}")
    try:
        if _missing(row["start"]):
            raise ValueError
        try_parsing_date(row["start"])
    except (ValueError, TypeError):
        problems.append("start must be a date and time such as "
                        f"2019-04-17 22:00:00, got {row['start']!r}")

    prices = {}
    for col in ("entry", "SL", "TP", "RR"):
        value = row[col]
        if _missing(value):
            prices[col] = None
            if col in ("entry", "SL"):
                problems.append(f"{col} is missing")
            continue
        try:
            prices[col] = float(value)
        except (TypeError, ValueError):
            problems.append(f"{col} must be a number, got {value!r}")
            prices[col] = None
    if _missing(row["TP"]) and _missing(row["RR"]):
        problems.append("give a TP or an RR")
    if prices["RR"] is not None and prices["RR"] <= 0:
        problems.append("RR must be positive")

    entry, sl, tp = prices["entry"], prices["SL"], prices["TP"]
    if entry is not None and sl is not None and row["type"] in ("long", "short"):
        long = row["type"] == "long"
        if (sl >= entry) if long else (sl <= entry):
            side = "below" if long else "above"
            problems.append(f"SL must be {side} the entry for a {row['type']} trade")
        if tp is not None and ((tp <= entry) if long else (tp >= entry)):
            side = "above" if long else "below"
            problems.append(f"TP must be {side} the entry for a {row['type']} trade")
    return problems


# Fetching candles in bulk

class CandleFetcher:
    """Downloads candles from OANDA in bulk and keeps them in memory.

    Each range is fetched in chunks of up to CHUNK_CANDLES candles, and a
    range already in memory is never fetched again.
    """

    def __init__(self):
        self._candles: Dict[Tuple[str, str], Dict[datetime, Candle]] = {}
        self._fetched: Dict[Tuple[str, str], List[Tuple[datetime, datetime]]] = {}
        self.requests = 0
        # fixed for the fetcher's lifetime, so that ranges cut short at "now"
        # are recognised as already downloaded
        self.now = _now()

    def candles(self, pair: str, timeframe: str, start: datetime,
                end: datetime) -> CandleList:
        """The candles that open between start and end (inclusive)."""
        end = min(end, self.now)
        key = (pair, timeframe)
        if not any(s <= start and end <= e for s, e in self._fetched.get(key, [])):
            self._download(pair, timeframe, start, end)
        store = self._candles.get(key, {})
        selected = [store[t] for t in sorted(store) if start <= t <= end]
        return CandleList(instrument=pair, granularity=timeframe,
                          candles=selected)

    def add(self, clist: CandleList, start: Optional[datetime] = None,
            end: Optional[datetime] = None) -> None:
        """Add candles you already have, for example a pickled CandleList,
        so they aren't downloaded.

        start and end give the range these candles cover completely; they
        default to the first and last candle. Requests inside that range are
        answered from these candles only.
        """
        key = (clist.instrument, clist.granularity)
        store = self._candles.setdefault(key, {})
        for c in clist.candles:
            store[c.time] = c
        if clist.candles or (start and end):
            start = start or clist.candles[0].time
            end = end or clist.candles[-1].time
            self._fetched.setdefault(key, []).append((start, end))

    def _download(self, pair, timeframe, start, end) -> None:
        period = candle_period(timeframe)
        conn = Connect(instrument=pair, granularity=timeframe)
        store = self._candles.setdefault((pair, timeframe), {})
        chunk_start = start.replace(microsecond=0)
        while chunk_start <= end:
            # Ask for a number of candles, not an end time: OANDA rejects end
            # times after its latest price (e.g. at the weekend) as being in
            # the future. One candle per period is at least as many as the
            # range holds, as there are no candles at weekends.
            count = min(CHUNK_CANDLES, int((end - chunk_start) / period) + 1)
            # raise_errors: a failed request must not look like a period
            # with no trading
            clist = conn.query(chunk_start.isoformat(), count=count,
                               raise_errors=True)
            self.requests += 1
            for c in clist.candles:
                if c.time <= end:
                    store[c.time] = c
            if len(clist.candles) < count:
                break   # reached the latest price
            chunk_start = clist.candles[-1].time + period
        self._fetched.setdefault((pair, timeframe), []).append((start, end))


# Running trades

def _window(start: datetime, timeframe: str, expires: int,
            max_candles: int) -> Tuple[datetime, datetime]:
    """Time range of candles a trade can need: from the candle it starts in
    to its entry window plus max_candles candles, doubled to allow for
    weekends and holidays."""
    period = candle_period(timeframe)
    return start - period, start + period * (expires + max_candles + 5) * 2


def _merge(windows: List[Tuple[datetime, datetime]],
           gap: timedelta) -> List[Tuple[datetime, datetime]]:
    merged = []
    for s, e in sorted(windows):
        if merged and s <= merged[-1][1] + gap:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def _prefetch(df: pd.DataFrame, fetcher: CandleFetcher, strategy: str,
              expires: int, max_candles: int) -> None:
    """Download every pair and timeframe the journal needs, merging the
    ranges of trades that are close in time into one download."""
    needed: Dict[Tuple[str, str], List[Tuple[datetime, datetime]]] = {}
    for _, row in df.iterrows():
        window = _window(row["start"], row["timeframe"], expires, max_candles)
        timeframes = [row["timeframe"]]
        if strategy != "fixed":
            timeframes.append(trade_management_params.clisttm_tf)
        for tf in timeframes:
            needed.setdefault((row["pair"], tf), []).append(window)
    for (pair, tf), windows in needed.items():
        gap = candle_period(tf) * 1000
        for s, e in _merge(windows, gap):
            fetcher.candles(pair, tf, s, e)


def _both_hit_resolver(fetcher: CandleFetcher):
    """Decide which of SL and TP a candle touching both reached first, by
    looking at smaller candles. If a smaller candle also touches both, the
    SL is assumed first."""
    def resolve(trade, candle: Candle) -> Optional[str]:
        finer = FINER_TIMEFRAME.get(trade.timeframe)
        if finer is None:
            return None
        end = candle.time + candle_period(trade.timeframe) - timedelta(minutes=1)
        for c in fetcher.candles(trade.pair, finer, candle.time, end).candles:
            if c.l <= trade.SL.price <= c.h:
                return "SL"
            if c.l <= trade.TP.price <= c.h:
                return "TP"
        return None
    return resolve


def _aligned_start(start: datetime, clist: CandleList, period: timedelta) -> datetime:
    """The open time of the candle that contains start, e.g. 21:00 for a
    daily trade started at 14:00."""
    for c in reversed(clist.candles):
        if c.time <= start:
            return c.time if start - c.time < period else start
    return start


def run_trade(row, fetcher: CandleFetcher, strategy: str = "fixed",
              expires: int = 2,
              max_candles: Optional[int] = None) -> dict:
    """Replay one journal row and return its RESULT_COLUMNS."""
    max_candles = max_candles or trade_management_params.numperiods
    pair, timeframe = row["pair"], row["timeframe"]
    period = candle_period(timeframe)
    w_start, w_end = _window(row["start"], timeframe, expires, max_candles)
    window_capped = w_end > fetcher.now
    clist = fetcher.candles(pair, timeframe, w_start, w_end)
    tm_tf = trade_management_params.clisttm_tf
    clist_tm = (CandleList(instrument=pair, granularity=tm_tf)
                if strategy == "fixed"
                else fetcher.candles(pair, tm_tf, w_start, w_end))
    start = _aligned_start(row["start"], clist, period)
    if strategy != "fixed" and clist.candles and not clist_tm.candles:
        # a managed trade replayed without them would silently act as fixed
        raise RuntimeError(f"No {tm_tf} candles for {pair} around {start}: "
                           f"needed by strategy {strategy!r}")

    trade = STRATEGIES[strategy](
        start=start, pair=pair, timeframe=timeframe, type=row["type"],
        entry=row["entry"], SL=row["SL"],
        TP=None if _missing(row["TP"]) else row["TP"],
        RR=None if _missing(row["RR"]) else row["RR"],
        SR=row.get("SR") if not _missing(row.get("SR")) else row["entry"],
        clist=clist, clist_tm=clist_tm, connect=False)
    trade.resolve_both_hit = _both_hit_resolver(fetcher)

    result = {"entered": False, "entry_time": None, "exit_reason": None,
              "exit_price": None, "exit_time": None, "pips": None,
              "both_hit": False}

    trade.initialise(expires=expires, connect=False)
    if not trade.entered:
        candles_since_start = sum(1 for c in clist.candles if c.time >= start)
        pending = window_capped and candles_since_start < expires
        result["exit_reason"] = "pending" if pending else "not_entered"
        return result

    result["entered"] = True
    result["entry_time"] = try_parsing_date(trade.entry_time)
    try:
        trade.run()
    except ValueError as err:
        # the trade is still running: the latest candle came before it ended
        if "No candle is available" in str(err) and window_capped:
            result["exit_reason"] = "open"
            return result
        raise
    result["both_hit"] = trade.both_hit
    result["exit_reason"] = {"success": "TP", "failure": "SL",
                             "n.a.": "timeout", "future": "open"}[trade.outcome]
    if result["exit_reason"] != "open":
        result["exit_price"] = trade.exit
        result["exit_time"] = trade.end if isinstance(trade.end, datetime) else None
        result["pips"] = trade.pips
    return result


def run_journal(path, output=None, strategy: str = "fixed", expires: int = 2,
                max_candles: Optional[int] = None,
                sheet_name: str = "trading_journal",
                fetcher: Optional[CandleFetcher] = None) -> pd.DataFrame:
    """Replay every trade in a journal against OANDA prices.

    Arguments:
        path: the journal, a .csv or .xlsx file (see load_journal)
        output: if given, write the results there (.csv or .xlsx)
        strategy: how the SL is managed while a trade is open, one of
                  STRATEGIES. "fixed" never moves it.
        expires: candles after start in which the entry must be reached
        max_candles: candles after entry to wait for the SL or TP before
                     giving up with exit_reason "timeout". Defaults to
                     trade_management_params.numperiods (30).
        sheet_name: worksheet to read from an .xlsx journal
        fetcher: a CandleFetcher to reuse, for example across journals

    Returns:
        The journal, starting with its id and pair columns (a trade without
        an id gets "<pair> <YYYYMMDD>"), with RESULT_COLUMNS added:
            entered      whether the entry price was reached in time
            entry_time   open time of the candle where it was reached
            exit_reason  "TP", "SL", "timeout" (neither hit in time),
                         "open" (still running), "not_entered" or
                         "pending" (start too recent to tell)
            exit_price   the TP or SL price, or the last close on timeout
            exit_time    open time of the candle where the trade ended
            pips         profit, or loss if negative
            both_hit     whether one candle touched both the SL and the TP
    """
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown strategy {strategy!r}: use one of "
                         f"{', '.join(STRATEGIES)}")
    df = load_journal(path, sheet_name=sheet_name)
    fetcher = fetcher or CandleFetcher()
    max_candles = max_candles or trade_management_params.numperiods

    # the strategies read numperiods from the shared parameters
    saved = trade_management_params.numperiods
    trade_management_params.numperiods = max_candles
    try:
        _prefetch(df, fetcher, strategy, expires, max_candles)
        rows = [run_trade(row, fetcher, strategy, expires, max_candles)
                for _, row in df.iterrows()]
    finally:
        trade_management_params.numperiods = saved

    results = df.copy()
    # every trade gets an id: the journal's own, or "<pair> <YYYYMMDD>"
    if "id" not in results.columns:
        results["id"] = None
    # an empty id column is read as numbers: make room for text ids
    results["id"] = results["id"].astype(object)
    no_id = results["id"].map(_missing)
    results.loc[no_id, "id"] = [f"{r.pair} {r.start:%Y%m%d}"
                                for r in results[no_id].itertuples()]
    # id and pair first, then the journal's other columns as they were
    results = results[["id", "pair"] + [c for c in results.columns
                                        if c not in ("id", "pair")]]
    computed = pd.DataFrame(rows, index=df.index, columns=RESULT_COLUMNS)
    for col in RESULT_COLUMNS:
        results[col] = computed[col]
    results["pips"] = pd.to_numeric(results["pips"])
    results["exit_price"] = pd.to_numeric(results["exit_price"])
    j_logger.info(f"Ran {len(results)} trades with {fetcher.requests} API requests")
    if output is not None:
        write_results(results, output)
    return results


def write_results(results: pd.DataFrame, path) -> None:
    """Write results to a .csv or .xlsx file."""
    path = Path(path)
    if path.suffix.lower() == ".csv":
        results.to_csv(path, index=False)
    elif path.suffix.lower() in (".xlsx", ".xlsm"):
        results.to_excel(path, index=False, sheet_name="results")
    else:
        raise ValueError(f"{path}: expected a .csv or .xlsx file")


def summarise(results: pd.DataFrame, by: Optional[str] = None) -> pd.DataFrame:
    """Count the results, overall or per value of the column 'by' (e.g.
    "strat").

    win_rate is the % of trades that hit their TP out of those that hit the
    TP or the SL. profitable counts trades with positive pips, which can
    include SL exits once trade management has moved the SL into profit.
    """
    def stats(group: pd.DataFrame) -> dict:
        reasons = group["exit_reason"]
        tp, sl = int((reasons == "TP").sum()), int((reasons == "SL").sum())
        return {
            "trades": len(group),
            "entered": int(group["entered"].sum()),
            "TP": tp,
            "SL": sl,
            "timeout": int((reasons == "timeout").sum()),
            "open": int(reasons.isin(["open", "pending"]).sum()),
            "not_entered": int((reasons == "not_entered").sum()),
            "win_rate": round(100 * tp / (tp + sl), 2) if tp + sl else float("nan"),
            "profitable": int((group["pips"] > 0).sum()),
            "pips": round(float(group["pips"].sum()), 1),
        }

    if by is None:
        return pd.DataFrame([stats(results)], index=["all"])
    groups = list(results.groupby(by))
    return pd.DataFrame([stats(group) for _, group in groups],
                        index=pd.Index([key for key, _ in groups], name=by))


def main(argv=None) -> int:
    """Command-line entry point: forex-journal JOURNAL [-o OUTPUT] ..."""
    parser = argparse.ArgumentParser(
        prog="forex-journal",
        description="Replay the trades in a journal (.csv or .xlsx) against "
                    "OANDA prices and report whether each hit its SL or TP. "
                    "Needs an OANDA API token in the TOKEN environment "
                    "variable.")
    parser.add_argument("journal", help="the journal, a .csv or .xlsx file")
    parser.add_argument("-o", "--output",
                        help="where to write the results (.csv or .xlsx); "
                             "default: <journal>_results.csv")
    parser.add_argument("--strategy", choices=list(STRATEGIES), default="fixed",
                        help="how the SL is managed (default: fixed, never moved)")
    parser.add_argument("--expires", type=int, default=2,
                        help="candles after start in which the entry must be "
                             "reached (default: 2)")
    parser.add_argument("--max-candles", type=int,
                        default=trade_management_params.numperiods,
                        help="candles after entry to wait for the SL or TP "
                             "(default: %(default)s)")
    parser.add_argument("--sheet", default="trading_journal",
                        help="worksheet to read from an .xlsx journal")
    parser.add_argument("--by", help="column to summarise by, e.g. strat")
    parser.add_argument("-v", "--verbose", action="store_true",
                        help="show progress messages")
    args = parser.parse_args(argv)

    # the library logs every step at INFO level: hide that unless --verbose
    handlers = logging.getLogger().handlers
    levels = [h.level for h in handlers]
    if not args.verbose:
        for handler in handlers:
            handler.setLevel(logging.WARNING)

    journal = Path(args.journal)
    output = args.output or journal.with_name(f"{journal.stem}_results.csv")
    try:
        results = run_journal(journal, output=output, strategy=args.strategy,
                              expires=args.expires,
                              max_candles=args.max_candles,
                              sheet_name=args.sheet)
    except (JournalError, OandaAuthError, OandaAPIError, FileNotFoundError,
            requests.exceptions.ConnectionError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    finally:
        for handler, level in zip(handlers, levels):
            handler.setLevel(level)
    with pd.option_context("display.width", 120):
        print(summarise(results, by=args.by).to_string())
    print(f"\nResults written to {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
