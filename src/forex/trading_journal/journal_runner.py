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
from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor
import copy
import logging
import numbers
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pandas as pd
import requests

from forex.api.oanda.connect import Connect, OandaAPIError, OandaAuthError
from forex.api.params import Params as apiparams
from forex.bounces import BounceParams, find_bounces
from forex.breaks import Break, BreakParams, find_last_break
from forex.candle import Candle, CandleList
from forex.congestion import CongestionParams, congestion_after
from forex.countertrend import CountertrendParams, is_countertrend
from forex.divergence import RSI_WARMUP, DivergenceParams, detect_divergence
from forex.indecision import ICParams, find_ic
from forex.params import clist_params, tjournal_params, trade_management_params
from forex.pullback import Pullback, PullbackParams, find_pullback, is_pullback
from forex.range_setup import RangeParams, is_range
from forex.reversal import ReversalParams, find_reversal
from forex.smma import SMMAParams, smma_distance
from forex.spikes import SpikeParams, find_spikes
from forex.trend import TrendParams, find_trend
from forex.trading_journal.open_trade import (AwareTrade, BreakEvenTrade,
                                              FixedTrade, TrackingAwareTrade,
                                              TrackingTrade, UnawareTrade)
from forex.trading_journal.trade_utils import check_candle_overlap
from forex.utils import pip_location, try_parsing_date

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

# Formats accepted for start, besides datetimes and Excel date numbers.
# Dates are day first, as in 17/03/2022.
START_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M",
                 "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
                 "%d/%m/%y %H:%M:%S", "%d/%m/%y %H:%M")

# Excel stores a date as the number of days since 30 December 1899; it ends up
# in a CSV that way when the column isn't formatted as a date
EXCEL_EPOCH = datetime(1899, 12, 30)

# Columns that can hold the journal's own strategy label (e.g. "breakout"),
# in order of preference, for selecting trades with 'only'
STRATEGY_COLUMNS = ("strategy", "strat")

# Price sources: OANDA's mid prices, or the bid and ask prices orders fill on
PRICES = {"mid": "M", "bidask": "MBA"}

# Columns added to the journal by run_journal
RESULT_COLUMNS = ["entered", "entry_time", "exit_reason", "exit_price",
                  "exit_time", "pips"]

# Columns added by run_journal with divergence=True: whether there was a
# regular RSI divergence at the trade's start, "Y" or "N" (see
# forex.divergence), on the trade's own timeframe and on the daily chart. The
# suffix keeps them apart from a journal's own divergence columns.
DIVERGENCE_SUFFIX = "_calc"
DIVERGENCE_COLUMNS = [f"divergence{DIVERGENCE_SUFFIX}",
                      f"divergence_D{DIVERGENCE_SUFFIX}"]

# Column added by run_journal with ic=True: the open time of the trade's
# indecision candle (see forex.indecision), in the journal's time zone
IC_COLUMN = f"ic{DIVERGENCE_SUFFIX}"

# Column added by run_journal with cong=True: the number of candles in the
# congestion window right after the IC, where the trade's side isn't in
# control (see forex.congestion)
CONG_COLUMN = f"cong_start{DIVERGENCE_SUFFIX}"
# and the same counted after the candle containing the trade's start, which
# takes the place of the IC
CONG_AFTER_START_COLUMN = f"cong_after_start{DIVERGENCE_SUFFIX}"

# Columns added by run_journal with bounces=True: the number of bounces off
# the trade's S/R level before its start (see forex.bounces), and their
# turning points in the journal's time zone, "; "-separated
BOUNCES_COLUMNS = [f"bounces{DIVERGENCE_SUFFIX}",
                   f"bounces_times{DIVERGENCE_SUFFIX}"]
BOUNCE_TIME_FORMAT = "%d/%m/%Y %H:%M"

# Columns added by run_journal with breaks=True: the days from the last clear
# break of the trade's S/R level (see forex.breaks) to its start, or
# BreakParams.never if there's none; and the open time of the break's last
# candle, in the journal's time zone
BREAK_COLUMNS = [f"days_since_break{DIVERGENCE_SUFFIX}",
                 f"break_time{DIVERGENCE_SUFFIX}"]

# Column added by run_journal with smma=True: how far the smoothed moving
# average of the closes is from the price at the trade's start (see
# forex.smma), in pips: positive on the TP side, negative on the SL side
SMMA_COLUMN = f"smma_distance{DIVERGENCE_SUFFIX}"

# Columns added by run_journal with trend=True: the trend that brought the
# price to the trade's S/R level (see forex.trend): its length in candles,
# when it started, in the journal's time zone, and the number of times the
# price reached the level since then
TREND_COLUMNS = [f"trend_length{DIVERGENCE_SUFFIX}",
                 f"trend_start{DIVERGENCE_SUFFIX}",
                 f"retests{DIVERGENCE_SUFFIX}"]

# Column added by run_journal with countertrend=True: "Y" or "N", whether the
# trade shows the signs of a countertrend one (see forex.countertrend)
COUNTERTREND_COLUMN = f"countertrend{DIVERGENCE_SUFFIX}"

# Columns added by run_journal with pullback=True: the trend the trade goes
# with and its trend line (see forex.pullback): the trend's length in
# candles, up to the trade's start; when it started, in the journal's time
# zone; the share of it the price gave back at the SR; the two candle bodies
# the trend line goes through, "<time> <price>; <time> <price>"; where the
# line is at the start; the closes beyond it since the trend's top; and
# whether the SR is on it, "Y" or "N"
PULLBACK_COLUMNS = [f"pullback_trend_length{DIVERGENCE_SUFFIX}",
                    f"pullback_trend_start{DIVERGENCE_SUFFIX}",
                    f"retracement{DIVERGENCE_SUFFIX}",
                    f"trend_line{DIVERGENCE_SUFFIX}",
                    f"trend_line_price{DIVERGENCE_SUFFIX}",
                    f"trend_line_breaks{DIVERGENCE_SUFFIX}",
                    f"on_trend_line{DIVERGENCE_SUFFIX}"]

# Column added by run_journal with pullback=True: "Y" or "N", whether the
# trade shows the signs of a pullback one (see forex.pullback)
PULLBACK_COLUMN = f"pullback{DIVERGENCE_SUFFIX}"

# Column added by run_journal with range_setup=True: "Y" or "N", whether the
# trade shows the signs of a range one (see forex.range_setup)
RANGE_COLUMN = f"range{DIVERGENCE_SUFFIX}"

# Columns added by run_journal with reversal=True, for trades that hit their
# SL: how far, in pips, the price went past the trade's swing before turning
# back to the TP, or False if it didn't reverse (see forex.reversal); and the
# open time of the candle where it turned, in the journal's time zone
REVERSAL_COLUMNS = [f"reversed{DIVERGENCE_SUFFIX}",
                    f"reversed_time{DIVERGENCE_SUFFIX}"]

# Columns added by run_journal with spikes=True, for trades that were
# entered: the sudden moves that started while the trade was open (see
# forex.spikes). How
# many there were; each one's start, in the journal's time zone, its size in
# pips and whether it went towards the trade's TP or its SL, as
# "<time> <pips> TP", with " gap" after one that came after a gap such as a
# weekend, separated by "; "; and whether the trade's SL or TP was hit in
# one, "Y" or "N"
SPIKE_COLUMNS = [f"spikes{DIVERGENCE_SUFFIX}", f"spike_times{DIVERGENCE_SUFFIX}",
                 f"spike_exit{DIVERGENCE_SUFFIX}"]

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

def parse_start(value) -> datetime:
    """Read a trade's start: a datetime, an Excel date number such as
    45945.53638, or text in one of START_FORMATS (e.g. 15/04/25 19:11).

    Raises:
        ValueError: if it's none of these
    """
    if isinstance(value, datetime):
        return pd.Timestamp(value).to_pydatetime()
    text = value.strip() if isinstance(value, str) else None
    if (isinstance(value, numbers.Real) and not isinstance(value, bool)) or \
            (text is not None and re.fullmatch(r"\d{5}(\.\d+)?", text)):
        days = float(value)
        # 20000-80000 days covers 1954 to 2119: anything else isn't a date
        if not 20000 <= days <= 80000:
            raise ValueError(f"not an Excel date number: {value!r}")
        return EXCEL_EPOCH + timedelta(seconds=round(days * 86400))
    if text is not None:
        for fmt in START_FORMATS:
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                pass
    raise ValueError(f"not a date and time: {value!r}")


def pair_from_id(trade_id) -> Optional[str]:
    """The pair at the start of a trade id, e.g. "EUR_CAD" from
    "EURCAD 03SEP2025H8" or "EUR_CAD 03SEP2025H8". None for an empty id."""
    if _missing(trade_id) or not str(trade_id).strip():
        return None
    code = re.split(r"[\s.]+", str(trade_id).strip())[0]
    if "_" not in code and re.fullmatch(r"[A-Za-z]{6}", code):
        return f"{code[:3].upper()}_{code[3:].upper()}"
    return code

# Time zones

UTC = timezone.utc
# OANDA aligns candles to 17:00 New York time
NEW_YORK = ZoneInfo("America/New_York")


def _zone(name: Optional[str]) -> ZoneInfo:
    """The time zone called 'name' (e.g. Europe/London or UTC); None gives
    tjournal_params.timezone."""
    name = name or tjournal_params.timezone
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise JournalError(f"unknown time zone {name!r}: use a name such as "
                           "Europe/London or UTC") from None


def to_utc(local: datetime, zone: ZoneInfo) -> datetime:
    """Convert a time written in 'zone' to UTC, without time zone
    information, like candle times. A time that happens twice when the
    clocks go back is read as its first occurrence.

    Raises:
        ValueError: for a time skipped when the clocks go forward
    """
    utc = local.replace(tzinfo=zone).astimezone(UTC)
    if utc.astimezone(zone).replace(tzinfo=None) != local:
        raise ValueError(f"{local:%d/%m/%Y %H:%M} doesn't exist in {zone.key}: "
                         "the clocks went forward then")
    return utc.replace(tzinfo=None)


def from_utc(utc: datetime, zone: ZoneInfo) -> datetime:
    """Convert a UTC time, such as a candle's, to 'zone' time."""
    return utc.replace(tzinfo=UTC).astimezone(zone).replace(tzinfo=None)


def _utc_candle_open(d: datetime, timeframe) -> bool:
    """True if 'd', read as UTC, is exactly when a candle of this timeframe
    opens (OANDA candles open at 17:00 New York time and every 'timeframe'
    hours from then). Timeframes under 4 hours open every hour or two, so
    they're never reported."""
    if not isinstance(timeframe, str) or not re.fullmatch(r"D|H\d+", timeframe):
        return False
    hours = 24 if timeframe == "D" else int(timeframe[1:])
    if hours < 4 or d.minute or d.second:
        return False
    ny = d.replace(tzinfo=UTC).astimezone(NEW_YORK)
    return ny.minute == 0 and (ny.hour - 17) % hours == 0


def _read_journal(path, sheet_name: str, only,
                  strategy_column: Optional[str]) -> Tuple[pd.DataFrame, set]:
    """Read a journal, select the trades to analyse, take missing pairs from
    the ids and check the columns are there.

    Returns:
        the table, and the index of the rows whose pair came from the id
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
    if only is not None:
        df = _select_strategy(df, only, strategy_column, path)

    # take missing pairs from the start of the id
    from_id = set()
    if "id" in df.columns:
        if "pair" not in df.columns:
            df["pair"] = None
        df["pair"] = df["pair"].astype(object)
        no_pair = df["pair"].map(lambda v: _missing(v) or not str(v).strip())
        df.loc[no_pair, "pair"] = df.loc[no_pair, "id"].map(pair_from_id)
        from_id = set(df.index[no_pair])

    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if "pair" in missing:
        missing[missing.index("pair")] = "pair (or an id that starts with it)"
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
    return df, from_id


# Columns of the table returned by check_journal
PROBLEM_COLUMNS = ["row", "id", "column", "value", "level", "problem"]


def _find_problems(df: pd.DataFrame, from_id=frozenset(),
                   zone: ZoneInfo = ZoneInfo("UTC")) -> pd.DataFrame:
    """Every problem in the journal's trades, one per line (PROBLEM_COLUMNS).

    level is "error" for problems that stop a trade being run, and "warning"
    for dates that look wrong but don't stop it (see _date_warnings).
    """
    records = []
    for ix, row in df.iterrows():
        found = [("error", col, msg) for col, msg in _row_problems(row, zone)]
        found += [("warning", col, msg) for col, msg in _date_warnings(row, zone)]
        for level, col, msg in found:
            if ix in from_id and col == "pair":
                msg = f"{msg} (taken from id {row['id']!r})"
            records.append({
                # +2: spreadsheet rows count from 1, the first is the header
                "row": ix + 2,
                "id": row["id"] if "id" in row.index else None,
                "column": col,
                "value": row[col] if col in row.index else None,
                "level": level,
                "problem": msg,
            })
    problems = pd.DataFrame(records, columns=PROBLEM_COLUMNS)
    problems.attrs["trades"] = len(df)
    problems.attrs["timezone"] = zone.key
    return problems


def load_journal(path, sheet_name: str = "trading_journal",
                 only=None, strategy_column: Optional[str] = None,
                 timezone: Optional[str] = None) -> pd.DataFrame:
    """Read a journal from a .csv or .xlsx file and check every trade.

    Required columns: pair, timeframe, start, type, entry, SL, and TP or RR
    (or both). Any other columns, such as id or strat, are kept. Empty cells
    and 'n.a.' count as missing.

    Without a pair column, or where a row's pair is empty, the pair is taken
    from the start of its id (see pair_from_id). start can be text such as
    15/04/25 19:11 or an Excel date number (see parse_start).

    Arguments:
        only: keep only the trades with this strategy label (or any of a
              list of labels), e.g. "breakout". Case and surrounding spaces
              are ignored, and a label with no trades is an error. Only the
              kept trades are checked.
        strategy_column: the column holding the labels. Defaults to the
                         first of STRATEGY_COLUMNS ("strategy", "strat")
                         the journal has.
        timezone: time zone of the journal's times, e.g. "Europe/London" or
                  "UTC". Defaults to tjournal_params.timezone.

    Returns:
        The journal, with start as written and a start_utc column with it
        converted to UTC, the time zone of OANDA's candles.
        attrs["timezone"] holds the journal's time zone.

    Raises:
        JournalError: listing every error, by spreadsheet row number.
            Warnings don't stop loading: see check_journal.
    """
    zone = _zone(timezone)
    df, from_id = _read_journal(path, sheet_name, only, strategy_column)
    problems = _find_problems(df, from_id, zone)
    errors = problems[problems["level"] == "error"]
    if not errors.empty:
        raise JournalError(f"{path}: invalid trades:\n  " + "\n  ".join(
            f"row {r.row}: {r.problem}" for r in errors.itertuples()))

    df["start"] = df["start"].map(parse_start)
    df["start_utc"] = df["start"].map(lambda d: to_utc(d, zone))
    for col in ("entry", "SL", "TP", "RR"):
        df[col] = pd.to_numeric(df[col])
    df.attrs["timezone"] = zone.key
    return df


def check_journal(path, sheet_name: str = "trading_journal", only=None,
                  strategy_column: Optional[str] = None,
                  timezone: Optional[str] = None) -> pd.DataFrame:
    """Check a journal without running it, and list every problem.

    No prices are downloaded. Takes the same arguments as load_journal.

    Returns:
        One line per problem, with PROBLEM_COLUMNS: the spreadsheet row, the
        trade's id, the column and its value, the level and the problem.
        Errors stop a trade being run (e.g. a start that isn't a date);
        warnings point at dates that look wrong but don't stop it (e.g. a
        start a few days after the date in the id). Empty if all is well.
        attrs["trades"] holds the number of trades checked.

    Raises:
        JournalError: if the journal can't be read at all, e.g. columns
            are missing
    """
    zone = _zone(timezone)
    df, from_id = _read_journal(path, sheet_name, only, strategy_column)
    return _find_problems(df, from_id, zone)


def _select_strategy(df: pd.DataFrame, only, column: Optional[str],
                     path) -> pd.DataFrame:
    """The rows whose strategy label is 'only' (a label or a list of them)."""
    if column is None:
        column = next((c for c in STRATEGY_COLUMNS if c in df.columns), None)
        if column is None:
            raise JournalError(
                f"{path}: no strategy column to select trades by: expected "
                f"one of {', '.join(STRATEGY_COLUMNS)}, or name the column "
                "with strategy_column (--strategy-column)")
    elif column not in df.columns:
        raise JournalError(f"{path}: no column named {column!r}")

    labels = [only] if isinstance(only, str) else list(only)
    wanted = {str(label).strip().lower() for label in labels}
    normalised = df[column].map(
        lambda v: None if _missing(v) else str(v).strip().lower())
    if not labels:
        raise JournalError(f"{path}: no {column} labels to select trades by")
    # every label must have trades, so a mistyped one isn't silently dropped
    present = set(normalised.dropna())
    unknown = [label for label in labels
               if str(label).strip().lower() not in present]
    if unknown:
        available = sorted({str(v).strip() for v in df[column] if not _missing(v)})
        raise JournalError(
            f"{path}: no trades with {column} "
            f"{' or '.join(repr(label) for label in unknown)}. "
            f"The {column} column has: {', '.join(available)}")
    return df[normalised.isin(wanted)]


def _row_problems(row, zone: ZoneInfo = ZoneInfo("UTC")) -> List[Tuple[str, str]]:
    """Errors in one trade, as (column, message). 'zone' is the time zone
    of the journal's times."""
    problems = []
    if not (isinstance(row["pair"], str)
            and re.fullmatch(r"[A-Z]{3}_[A-Z]{3}", row["pair"])):
        problems.append(("pair", f"pair must look like AUD_USD, got {row['pair']!r}"))
    if not (isinstance(row["timeframe"], str)
            and re.fullmatch(r"D|H\d+", row["timeframe"])):
        problems.append(("timeframe", "timeframe must be D or H<hours> (e.g. H4), "
                                      f"got {row['timeframe']!r}"))
    if row["type"] not in ("long", "short"):
        problems.append(("type", f"type must be long or short, got {row['type']!r}"))
    try:
        if _missing(row["start"]):
            raise ValueError
        start = parse_start(row["start"])
        if not _plausible_year(start):
            problems.append(("start", f"start year {start.year} looks wrong, "
                                      f"got {row['start']!r}"))
        else:
            try:
                to_utc(start, zone)
            except ValueError as err:
                problems.append(("start", f"start {err}"))
    except (ValueError, TypeError):
        problems.append(("start", "start must be a date and time such as "
                                  "2019-04-17 22:00:00 or 15/04/25 19:11, "
                                  f"got {row['start']!r}"))

    prices = {}
    for col in ("entry", "SL", "TP", "RR"):
        value = row[col]
        if _missing(value):
            prices[col] = None
            if col in ("entry", "SL"):
                problems.append((col, f"{col} is missing"))
            continue
        try:
            prices[col] = float(value)
        except (TypeError, ValueError):
            problems.append((col, f"{col} must be a number, got {value!r}"))
            prices[col] = None
    if _missing(row["TP"]) and _missing(row["RR"]):
        problems.append(("TP", "give a TP or an RR"))
    if prices["RR"] is not None and prices["RR"] <= 0:
        problems.append(("RR", "RR must be positive"))

    entry, sl, tp = prices["entry"], prices["SL"], prices["TP"]
    if entry is not None and sl is not None and row["type"] in ("long", "short"):
        long = row["type"] == "long"
        if (sl >= entry) if long else (sl <= entry):
            side = "below" if long else "above"
            problems.append(("SL", f"SL must be {side} the entry for a "
                                   f"{row['type']} trade"))
        if tp is not None and ((tp <= entry) if long else (tp >= entry)):
            side = "above" if long else "below"
            problems.append(("TP", f"TP must be {side} the entry for a "
                                   f"{row['type']} trade"))
    return problems


def _plausible_year(d: datetime) -> bool:
    return 1990 <= d.year <= datetime.now().year + 1


MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT",
     "NOV", "DEC"], start=1)}


def _date_in_id(trade_id) -> Tuple[Optional[datetime], Optional[str]]:
    """The date written in an id such as "AUD_USD 15APR2025H8".

    Returns:
        (date, the text it was read from); (None, text) if the text isn't a
        valid date, e.g. "03SSEP2025"; (None, None) if the id has no date
    """
    if _missing(trade_id):
        return None, None
    m = re.search(r"(\d{1,2})([A-Za-z]{3,5})(\d{4})", str(trade_id))
    if not m:
        return None, None
    month = m.group(2).upper()
    month = "SEP" if month == "SEPT" else month
    try:
        return datetime(int(m.group(3)), MONTHS[month], int(m.group(1))), m.group(0)
    except (KeyError, ValueError):
        return None, m.group(0)


def _market_closed(d: datetime) -> bool:
    """True when the forex market is certainly closed, in UTC or UK time:
    Friday from 23:00, Saturday, and Sunday until 20:00."""
    return (d.weekday() == 5 or (d.weekday() == 6 and d.hour < 20)
            or (d.weekday() == 4 and d.hour >= 23))


def _date_warnings(row, zone: ZoneInfo = ZoneInfo("UTC")) -> List[Tuple[str, str]]:
    """Dates in one trade that look wrong but don't stop it being run, as
    (column, message). A start that can't be read is an error instead.
    'zone' is the time zone of the journal's times."""
    warnings = []
    try:
        start = parse_start(row["start"])
        start_utc = to_utc(start, zone)
    except (ValueError, TypeError):
        return warnings
    if not _plausible_year(start):
        return warnings

    if start_utc > datetime.now(UTC).replace(tzinfo=None):
        warnings.append(("start", f"start ({start:%d/%m/%Y %H:%M}) is in the future"))
    # a UTC time where the journal isn't in UTC: probably copied from a chart
    # showing UTC. It only matters when the journal's zone differs from UTC.
    if start_utc != start and _utc_candle_open(start, row["timeframe"]):
        warnings.append(("start", f"start ({start:%d/%m/%Y %H:%M}) is exactly "
                                  f"when a {row['timeframe']} candle opens in "
                                  "UTC: if it was copied from a chart showing "
                                  f"UTC, write it in {zone.key} time"))
    if _market_closed(start):
        warnings.append(("start", f"start ({start:%a %d/%m/%Y %H:%M}) is when "
                                  "the market is closed"))

    id_date, id_text = _date_in_id(row["id"] if "id" in row.index else None)
    if id_date is None and id_text is not None:
        warnings.append(("id", f"the date in the id ({id_text}) isn't a valid date"))
    elif id_date is not None:
        days = (start.date() - id_date.date()).days
        # a candle opening in the evening belongs to the next day's session,
        # e.g. a daily trade starting at 22:00 on the 3rd is the 4th's
        evening_before = days == -1 and start.hour >= 20
        if days and not evening_before:
            when = "after" if days > 0 else "before"
            plural = "s" if abs(days) != 1 else ""
            warnings.append(("start", f"start ({start:%d/%m/%Y}) is {abs(days)} "
                                      f"day{plural} {when} the date in the id "
                                      f"({id_text})"))

    if "end" in row.index and not _missing(row["end"]) and str(row["end"]).strip():
        try:
            end = parse_start(row["end"])
        except (ValueError, TypeError):
            warnings.append(("end", f"end isn't a date and time, got {row['end']!r}"))
        else:
            if not _plausible_year(end):
                warnings.append(("end", f"end year {end.year} looks wrong, "
                                        f"got {row['end']!r}"))
            elif end < start:
                warnings.append(("end", f"end ({end:%d/%m/%Y %H:%M}) is before "
                                        f"start ({start:%d/%m/%Y %H:%M})"))
    return warnings


# Fetching candles in bulk

class CandleFetcher:
    """Downloads candles from OANDA in bulk and keeps them in memory.

    Each range is fetched in chunks of up to CHUNK_CANDLES candles, and a
    range already in memory is never fetched again. 'prefetch' downloads
    several ranges at the same time.
    """

    def __init__(self, price: str = "M"):
        """price: what to download, "M" (mid prices) or "MBA" (mid, bid and
        ask), as for Connect.query"""
        self.price = price
        self._candles: Dict[Tuple[str, str], Dict[datetime, Candle]] = {}
        # the open times of self._candles[key], sorted; missing when out of
        # date, and sorted again when next needed
        self._times: Dict[Tuple[str, str], List[datetime]] = {}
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
        if not self._has(key, start, end):
            self._store(pair, timeframe, start, end,
                        *self._query(pair, timeframe, start, end))
        store = self._candles.get(key, {})
        times = self._times.get(key)
        if times is None:
            times = self._times[key] = sorted(store)
        selected = times[bisect_left(times, start):bisect_right(times, end)]
        return CandleList(instrument=pair, granularity=timeframe,
                          candles=[store[t] for t in selected])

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
        self._times.pop(key, None)
        if clist.candles or (start and end):
            start = start or clist.candles[0].time
            end = end or clist.candles[-1].time
            self._fetched.setdefault(key, []).append((start, end))

    def prefetch(self, ranges: List[Tuple[str, str, datetime, datetime]]) -> None:
        """Download the ranges, given as (pair, timeframe, start, end), that
        aren't in memory yet, up to apiparams.max_workers of them at the same
        time. What's kept is the same as with candles() on each range."""
        if apiparams.max_workers < 1:
            raise ValueError(f"apiparams.max_workers must be at least 1, "
                             f"not {apiparams.max_workers}")
        todo = []
        for pair, timeframe, start, end in ranges:
            end = min(end, self.now)
            if not self._has((pair, timeframe), start, end):
                todo.append((pair, timeframe, start, end))
        if apiparams.max_workers == 1 or len(todo) <= 1:
            for job in todo:
                self._store(*job, *self._query(*job))
            return
        with ThreadPoolExecutor(max_workers=min(apiparams.max_workers,
                                                len(todo))) as pool:
            futures = [pool.submit(self._query, *job) for job in todo]
            try:
                # stored here, in this thread and in order, not by the workers
                for job, future in zip(todo, futures):
                    self._store(*job, *future.result())
            except BaseException:
                for future in futures:
                    future.cancel()
                raise

    def _has(self, key: Tuple[str, str], start: datetime, end: datetime) -> bool:
        """Whether the candles from start to end are already in memory"""
        return any(s <= start and end <= e for s, e in self._fetched.get(key, []))

    def _query(self, pair, timeframe, start, end) -> Tuple[List[Candle], int]:
        """Download the candles from start to end. Returns them and the
        number of requests it took. It changes nothing in the fetcher, so
        several can run at the same time."""
        period = candle_period(timeframe)
        conn = Connect(instrument=pair, granularity=timeframe)
        candles, requests = [], 0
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
                               raise_errors=True, price=self.price)
            requests += 1
            candles.extend(c for c in clist.candles if c.time <= end)
            if len(clist.candles) < count:
                break   # reached the latest price
            chunk_start = clist.candles[-1].time + period
        return candles, requests

    def _store(self, pair, timeframe, start, end, candles: List[Candle],
               requests: int) -> None:
        """Keep the candles downloaded for a range, and mark it as held"""
        key = (pair, timeframe)
        store = self._candles.setdefault(key, {})
        for c in candles:
            store[c.time] = c
        self._times.pop(key, None)
        self._fetched.setdefault(key, []).append((start, end))
        self.requests += requests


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
              expires: int, max_candles: int,
              divergence: Optional[DivergenceParams] = None,
              ic: Optional[ICParams] = None,
              bounces: Optional[BounceParams] = None,
              bounces_timeframe: Optional[str] = None,
              breaks: Optional[BreakParams] = None,
              breaks_timeframe: str = "D",
              smma: Optional[SMMAParams] = None,
              smma_timeframe: Optional[str] = None,
              trend: Optional[TrendParams] = None,
              pullback_trend: Optional[TrendParams] = None) -> None:
    """Download every pair and timeframe the journal needs, merging the
    ranges of trades that are close in time into one download. With
    'divergence', 'ic', 'bounces', 'breaks', 'smma', 'trend' or
    'pullback_trend', also the candles before each start that detecting
    them needs; bounces on 'bounces_timeframe', or the trade's own, breaks
    on 'breaks_timeframe', the SMMA on 'smma_timeframe', or the trade's own,
    the trend on the trade's own, with the last break before it, and the
    pullback's trend on the trade's own."""
    needed: Dict[Tuple[str, str], List[Tuple[datetime, datetime]]] = {}
    for _, row in df.iterrows():
        window = _window(_utc_start(row), row["timeframe"], expires, max_candles)
        timeframes = [row["timeframe"]]
        if strategy != "fixed":
            timeframes.append(trade_management_params.clisttm_tf)
        for tf in timeframes:
            needed.setdefault((row["pair"], tf), []).append(window)
        if divergence is not None:
            for tf in _divergence_timeframes(row["timeframe"]):
                needed.setdefault((row["pair"], tf), []).append(
                    _divergence_window(_utc_start(row), tf, divergence))
        if ic is not None:
            needed.setdefault((row["pair"], row["timeframe"]), []).append(
                _ic_window(_utc_start(row), row["timeframe"], ic))
        if bounces is not None and _row_sr(row) is not None:
            tf = bounces_timeframe or row["timeframe"]
            needed.setdefault((row["pair"], tf), []).append(
                _bounces_window(_utc_start(row), tf, bounces))
        if (breaks is not None or trend is not None) and _row_sr(row) is not None:
            needed.setdefault((row["pair"], breaks_timeframe), []).append(
                _breaks_window(_utc_start(row), breaks or BreakParams()))
        if trend is not None and _row_sr(row) is not None:
            needed.setdefault((row["pair"], row["timeframe"]), []).append(
                _trend_window(_utc_start(row), row["timeframe"], trend))
        if pullback_trend is not None and _row_sr(row) is not None:
            needed.setdefault((row["pair"], row["timeframe"]), []).append(
                _trend_window(_utc_start(row), row["timeframe"], pullback_trend))
        if smma is not None:
            tf = smma_timeframe or row["timeframe"]
            needed.setdefault((row["pair"], tf), []).append(
                _smma_window(_utc_start(row), tf, smma))
    _fetch_windows(needed, fetcher)


def _fetch_windows(needed: Dict[Tuple[str, str], List[Tuple[datetime, datetime]]],
                   fetcher: CandleFetcher) -> None:
    """Download the time ranges in 'needed', by pair and timeframe, merging
    those that are close in time into one download. Several are downloaded at
    the same time (see CandleFetcher.prefetch)."""
    fetcher.prefetch([(pair, tf, s, e)
                      for (pair, tf), windows in needed.items()
                      for s, e in _merge(windows, candle_period(tf) * 1000)])


def _both_hit_resolver(fetcher: CandleFetcher):
    """Decide which of SL and TP a candle touching both reached first, by
    looking at smaller candles. If a smaller candle also touches both, the
    SL is assumed first."""
    def resolve(trade, candle: Candle) -> Optional[str]:
        finer = FINER_TIMEFRAME.get(trade.timeframe)
        if finer is None:
            return None
        end = candle.time + candle_period(trade.timeframe) - timedelta(minutes=1)
        side = trade._side("exit")
        for c in fetcher.candles(trade.pair, finer, candle.time, end).candles:
            if check_candle_overlap(c, trade.SL.price, side):
                return "SL"
            if check_candle_overlap(c, trade.TP.price, side):
                return "TP"
        return None
    return resolve


def _minute_candles(fetcher: CandleFetcher):
    """The 1-minute candles inside a candle, for judging the candle where a
    trade's entry is reached minute by minute."""
    def get(trade, candle: Candle) -> Optional[List[Candle]]:
        end = candle.time + candle_period(trade.timeframe) - timedelta(minutes=1)
        return fetcher.candles(trade.pair, "M1", candle.time, end).candles or None
    return get


def _aligned_start(start: datetime, clist: CandleList, period: timedelta) -> datetime:
    """The open time of the candle that contains start, e.g. 21:00 for a
    daily trade started at 14:00."""
    for c in reversed(clist.candles):
        if c.time <= start:
            return c.time if start - c.time < period else start
    return start


def _utc_start(row) -> datetime:
    """A loaded row's start in UTC (rows without start_utc are UTC already)."""
    return row["start_utc"] if "start_utc" in row.index else row["start"]


# RSI divergence at the start

def _divergence_timeframes(timeframe: str) -> List[str]:
    """The timeframes of DIVERGENCE_COLUMNS for a trade on 'timeframe': its
    own, then daily (once for a daily trade)."""
    return [timeframe] if timeframe == "D" else [timeframe, "D"]


def _divergence_window(start: datetime, timeframe: str,
                       params: DivergenceParams) -> Tuple[datetime, datetime]:
    """Time range of candles needed to detect divergence at 'start': the
    lookback, and the RSI's warm-up before it, doubled to allow for weekends
    and holidays."""
    period = candle_period(timeframe)
    return start - period * (params.lookback + RSI_WARMUP) * 2, start


def divergence_at(row, fetcher: CandleFetcher, timeframe: str,
                  params: Optional[DivergenceParams] = None) -> Optional[str]:
    """Whether there was a regular RSI divergence at a loaded journal row's
    start on 'timeframe' (see forex.divergence): "Y" or "N", or None if
    there aren't enough candles before the start to tell."""
    params = params or DivergenceParams()
    pair, start = row["pair"], _utc_start(row)
    period = candle_period(timeframe)
    w_start, w_end = _divergence_window(start, timeframe, params)
    # copies: calc_rsi writes to the candles, which the fetcher shares
    candles = [copy.copy(c) for c in
               fetcher.candles(pair, timeframe, w_start, w_end).candles]
    completed = sum(1 for c in candles if c.time + period <= start)
    if completed < params.lookback + clist_params.rsi_period:
        return None
    clist = CandleList(instrument=pair, granularity=timeframe, candles=candles)
    clist.calc_rsi()
    result = detect_divergence(clist.candles, start, row["type"], pair,
                               timeframe, params)
    j_logger.debug(f"{pair} {start:%Y-%m-%d %H:%M} {timeframe} divergence: "
                   f"{result.reason}; previous {result.previous}, "
                   f"current {result.current}")
    return "Y" if result.divergence else "N"


# The indecision candle at the start

def _ic_window(start: datetime, timeframe: str,
               params: ICParams) -> Tuple[datetime, datetime]:
    """Time range of candles needed to find the IC at 'start': the candles
    it's looked for in, and the one before them for reversals, doubled to
    allow for weekends and holidays."""
    period = candle_period(timeframe)
    return start - period * (params.bars + 2) * 2, start


def _row_ic(row, fetcher: CandleFetcher,
            params: Optional[ICParams] = None) -> Optional[Candle]:
    """The indecision candle of a loaded journal row, on the trade's
    timeframe. The row's SR, if it has one, sets the HArea."""
    params = params or ICParams()
    pair, start, timeframe = row["pair"], _utc_start(row), row["timeframe"]
    w_start, w_end = _ic_window(start, timeframe, params)
    sr = pd.to_numeric(row.get("SR"), errors="coerce")
    return find_ic(fetcher.candles(pair, timeframe, w_start, w_end).candles,
                   start, row["type"], timeframe,
                   sr=None if pd.isna(sr) else float(sr), pair=pair,
                   params=params)


def ic_at(row, fetcher: CandleFetcher, params: Optional[ICParams] = None,
          zone: ZoneInfo = ZoneInfo("UTC")) -> Optional[datetime]:
    """The open time, in 'zone', of the indecision candle of a loaded
    journal row (see forex.indecision), on the trade's timeframe. The row's
    SR, if it has one, sets the HArea. None if there's no IC."""
    candle = _row_ic(row, fetcher, params)
    return None if candle is None else from_utc(candle.time, zone)


# Bounces off the S/R level before the start

def _row_sr(row) -> Optional[float]:
    """The row's SR as a number, or None if it has none"""
    sr = pd.to_numeric(row.get("SR"), errors="coerce")
    return None if pd.isna(sr) else float(sr)


def _bounces_window(start: datetime, timeframe: str,
                    params: BounceParams) -> Tuple[datetime, datetime]:
    """Time range of the candles bounces are counted in: the lookback, and
    the candles for the first ATR, doubled to allow for weekends and
    holidays."""
    period = candle_period(timeframe)
    return start - period * (params.lookback + params.atr_candles) * 2, start


def bounces_at(row, fetcher: CandleFetcher, timeframe: str,
               params: Optional[BounceParams] = None,
               zone: ZoneInfo = ZoneInfo("UTC")) -> Tuple[Optional[int], Optional[str]]:
    """The bounces off a loaded journal row's SR before its start, on
    'timeframe' (see forex.bounces): their number, and their turning points
    in 'zone' as text. (None, None) if the row has no SR or there are too
    few candles before the start."""
    params = params or BounceParams()
    sr = _row_sr(row)
    if sr is None:
        return None, None
    start, period = _utc_start(row), candle_period(timeframe)
    w_start, w_end = _bounces_window(start, timeframe, params)
    done = [c for c in fetcher.candles(row["pair"], timeframe, w_start, w_end).candles
            if c.time + period <= start]
    done = done[-(params.lookback + params.atr_candles):]
    if len(done) <= params.atr_candles:
        return None, None
    found = find_bounces(done, sr, row["type"], row["pair"], params)
    times = "; ".join(f"{from_utc(b.turning_point.time, zone):{BOUNCE_TIME_FORMAT}}"
                      for b in found)
    return len(found), times


# The last clear break of the S/R level before the start

def _breaks_window(start: datetime,
                   params: BreakParams) -> Tuple[datetime, datetime]:
    """Time range of the candles a break is looked for in"""
    return start - timedelta(days=params.lookback_days), start


def breaks_at(row, fetcher: CandleFetcher, timeframe: str = "D",
              params: Optional[BreakParams] = None,
              zone: ZoneInfo = ZoneInfo("UTC")) -> Tuple[Optional[int],
                                                         Optional[datetime]]:
    """The last clear break of a loaded journal row's SR before its start,
    on 'timeframe' (see forex.breaks): the days from the open time of its
    last candle to the start, and that open time in 'zone'.
    (params.never, None) if there's no break in the lookback; (None, None)
    if the row has no SR or there are no candles before the start."""
    params = params or BreakParams()
    if _row_sr(row) is None:
        return None, None
    done, found = _last_break(row, fetcher, timeframe, params)
    if not done:
        return None, None
    if found is None:
        return params.never, None
    return (_utc_start(row) - found.last.time).days, from_utc(found.last.time, zone)


def _last_break(row, fetcher: CandleFetcher, timeframe: str,
                params: BreakParams) -> Tuple[List[Candle], Optional[Break]]:
    """The candles on 'timeframe' completed before a loaded journal row's
    start, in the lookback, and the last clear break of its SR in them"""
    start, period = _utc_start(row), candle_period(timeframe)
    w_start, w_end = _breaks_window(start, params)
    done = [c for c in fetcher.candles(row["pair"], timeframe, w_start, w_end).candles
            if c.time + period <= start]
    if not done:
        return done, None
    return done, find_last_break(done, _row_sr(row), row["type"], row["pair"], params)


# The trend into the S/R level

def _trend_window(start: datetime, timeframe: str,
                  params: TrendParams) -> Tuple[datetime, datetime]:
    """Time range of the candles the trend's start is looked for in,
    doubled to allow for weekends and holidays"""
    period = candle_period(timeframe)
    return start - period * (params.lookback + 1) * 2, start


def trend_at(row, fetcher: CandleFetcher,
             params: Optional[TrendParams] = None,
             break_params: Optional[BreakParams] = None,
             breaks_timeframe: str = "D",
             zone: ZoneInfo = ZoneInfo("UTC")) -> Tuple[Optional[int],
                                                        Optional[datetime],
                                                        Optional[int]]:
    """The trend that brought the price to a loaded journal row's SR (see
    forex.trend), on the trade's timeframe, after the last clear break of the
    SR on 'breaks_timeframe': its length in candles, up to the first test of
    the level, the open time of its start in 'zone', and the number of tests
    of the level since then.
    (0, None, 0) if the price was beyond the level until the start; (None,
    None, None) if the row has no SR or there are no candles before the
    start."""
    params = params or TrendParams()
    if _row_sr(row) is None:
        return None, None, None
    timeframe = row["timeframe"]
    start, period = _utc_start(row), candle_period(timeframe)
    w_start, w_end = _trend_window(start, timeframe, params)
    done = [c for c in fetcher.candles(row["pair"], timeframe, w_start, w_end).candles
            if c.time + period <= start][-params.lookback:]
    if not done:
        return None, None, None
    _, found = _last_break(row, fetcher, breaks_timeframe,
                           break_params or BreakParams())
    since = 0
    if found is not None:
        # the trend starts after the break's last candle has closed
        end = found.last.time + candle_period(breaks_timeframe)
        since = next((i for i, c in enumerate(done) if c.time >= end), len(done))
    trend = find_trend(done, _row_sr(row), row["type"], params, since)
    if trend is None:
        return 0, None, 0
    return trend.length, from_utc(trend.start.time, zone), trend.retests


# The trend the trade goes with, for pullback trades

def pullback_at(row, fetcher: CandleFetcher,
                params: Optional[PullbackParams] = None,
                trend: Optional[TrendParams] = None) -> Optional[Pullback]:
    """The trend a loaded journal row's trade goes with and its trend line
    (see forex.pullback), on the trade's timeframe, from the last 'lookback'
    candles of 'trend' completed before the start. None if the row has no SR
    or there are no candles before the start."""
    trend = trend or TrendParams()
    if _row_sr(row) is None:
        return None
    timeframe = row["timeframe"]
    start, period = _utc_start(row), candle_period(timeframe)
    w_start, w_end = _trend_window(start, timeframe, trend)
    done = [c for c in fetcher.candles(row["pair"], timeframe, w_start, w_end).candles
            if c.time + period <= start][-trend.lookback:]
    return find_pullback(done, _row_sr(row), row["type"], params, trend)


def _pullback_values(found: Optional[Pullback], pair: str,
                     zone: ZoneInfo) -> tuple:
    """PULLBACK_COLUMNS for a Pullback: prices with one more decimal than a
    pip, times in 'zone'"""
    if found is None:
        return (None,) * len(PULLBACK_COLUMNS)
    decimals = 1 - pip_location(pair)
    retracement = (None if found.retracement is None
                   else round(found.retracement, 3))
    values = (found.length, from_utc(found.start.time, zone), retracement)
    line = found.line
    if line is None:
        return values + (None,) * 4
    points = "; ".join(f"{from_utc(c.time, zone):{BOUNCE_TIME_FORMAT}} {price:.{decimals}f}"
                       for c, price in ((line.first, line.first_price),
                                        (line.second, line.second_price)))
    return values + (points, round(line.price, decimals), line.breaks,
                     "Y" if line.on_line else "N")


# The smoothed moving average at the start

def _smma_window(start: datetime, timeframe: str,
                 params: SMMAParams) -> Tuple[datetime, datetime]:
    """Time range of the candles the SMMA is calculated from, doubled to
    allow for weekends and holidays"""
    period = candle_period(timeframe)
    return start - period * (params.candles + 1) * 2, start


def smma_at(row, fetcher: CandleFetcher, timeframe: str,
            params: Optional[SMMAParams] = None) -> Optional[float]:
    """How far the SMMA of the closes on 'timeframe' is from the last close
    before a loaded journal row's start, in pips, positive on the TP side.
    The SMMA comes from the last 'candles' candles completed before the
    start (see forex.smma). None if there are fewer than 'length'
    candles."""
    params = params or SMMAParams()
    start, period = _utc_start(row), candle_period(timeframe)
    w_start, w_end = _smma_window(start, timeframe, params)
    done = [c for c in fetcher.candles(row["pair"], timeframe, w_start, w_end).candles
            if c.time + period <= start]
    found = smma_distance(done[-params.candles:], row["type"], row["pair"], params)
    return None if found is None else found.pips


def cong_at(row, fetcher: CandleFetcher, end: datetime,
            ic_params: Optional[ICParams] = None,
            params: Optional[CongestionParams] = None,
            exit_utc: Optional[datetime] = None) -> Optional[int]:
    """The number of candles in the congestion window right after the
    indecision candle of a loaded journal row (see forex.congestion): the
    candles where the trade's side isn't in control, using the candles up to
    'end'. The window stops with the candle where the trade ended, at
    'exit_utc', if it did. 0 if the window is too short to count; None if
    the trade has no IC, or the window runs past 'end' or the latest
    candle."""
    ic = _row_ic(row, fetcher, ic_params)
    if ic is None:
        return None
    candles = fetcher.candles(row["pair"], row["timeframe"], ic.time, end).candles
    return congestion_after(candles, ic, row["pair"], row["type"], params,
                            end=exit_utc)


def cong_after_start_at(row, fetcher: CandleFetcher, end: datetime,
                        params: Optional[CongestionParams] = None,
                        exit_utc: Optional[datetime] = None) -> Optional[int]:
    """The number of candles in the congestion window right after the
    candle containing a loaded journal row's start (see forex.congestion):
    as cong_at, with the start's candle in the place of the IC, so the window
    begins with the candle after it. 0 if the window is too short to count;
    None if it runs past 'end' or the latest candle."""
    start, period = _utc_start(row), candle_period(row["timeframe"])
    candles = fetcher.candles(row["pair"], row["timeframe"], start - period, end).candles
    first = next((c for c in candles if c.time <= start < c.time + period), None)
    if first is None:
        return None
    return congestion_after(candles, first, row["pair"], row["type"], params,
                            end=exit_utc)


# Reversal after the SL

def _reversal_window(start: datetime, timeframe: str, params: ReversalParams,
                     sl_hit: datetime) -> Tuple[datetime, datetime]:
    """Time range of the candles needed to tell whether a trade that hit its
    SL at 'sl_hit' reversed: the swing candles before the start, and
    max_candles candles after the SL hit, doubled to allow for weekends and
    holidays."""
    period = candle_period(timeframe)
    return (start - period * (params.swing_candles + 1) * 2,
            sl_hit + period * (params.max_candles + 1) * 2)


def _prefetch_reversals(df: pd.DataFrame, rows: List[dict],
                        fetcher: CandleFetcher, params: ReversalParams) -> None:
    """Download the candles that finding reversals needs, for the trades
    whose replay ('rows') ended at the SL."""
    needed: Dict[Tuple[str, str], List[Tuple[datetime, datetime]]] = {}
    for result, (_, row) in zip(rows, df.iterrows()):
        if result["exit_reason"] == "SL" and result["_exit_utc"] is not None:
            needed.setdefault((row["pair"], row["timeframe"]), []).append(
                _reversal_window(_utc_start(row), row["timeframe"], params,
                                 result["_exit_utc"]))
    _fetch_windows(needed, fetcher)


def reversal_at(row, fetcher: CandleFetcher, sl_hit: datetime,
                params: Optional[ReversalParams] = None,
                zone: ZoneInfo = ZoneInfo("UTC"),
                prices: str = "mid") -> Tuple[Union[float, bool, None],
                                              Optional[datetime]]:
    """Whether a loaded journal row that hit its SL at 'sl_hit' (UTC) then
    reversed and hit its TP (see forex.reversal): how far the price went
    past the trade's swing before turning, in pips, and the open time of
    the candle where it turned, in 'zone'. (False, None) if it didn't
    reverse; (None, None) if it can't be told yet, or the row has neither a
    TP nor an RR. 'prices' is as for run_journal: the TP is checked on the
    prices it would fill on."""
    params = params or ReversalParams()
    entry, sl = float(row["entry"]), float(row["SL"])
    if not _missing(row.get("TP")):
        tp = float(row["TP"])
    elif not _missing(row.get("RR")):
        tp = entry + float(row["RR"]) * (entry - sl)
    else:
        return None, None
    pair, timeframe, start = row["pair"], row["timeframe"], _utc_start(row)
    w_start, w_end = _reversal_window(start, timeframe, params, sl_hit)
    side = ("mid" if prices != "bidask"
            else "bid" if row["type"] == "long" else "ask")
    found = find_reversal(fetcher.candles(pair, timeframe, w_start, w_end).candles,
                          start, row["type"], entry, sl, tp, sl_hit, pair,
                          timeframe, params, side)
    if not found:
        return found, None
    return found.pips, from_utc(found.turning_point.time, zone)


# Sudden moves while a trade is open

def _spike_end(result: dict, timeframe: str,
               params: SpikeParams) -> Optional[datetime]:
    """Open time of the last short candle a replayed trade's sudden moves
    can start at: the last inside the candle it ended in, or the last one
    replayed if it timed out. None if it's still open."""
    short = candle_period(params.timeframe)
    if result.get("_exit_utc") is not None:
        return result["_exit_utc"] + candle_period(timeframe) - short
    if result.get("_timeout_utc") is not None:
        return result["_timeout_utc"] - short
    return None


def _spike_window(result: dict, timeframe: str, params: SpikeParams,
                  now: datetime) -> Optional[Tuple[datetime, datetime]]:
    """Time range of short candles that finding a replayed trade's sudden
    moves needs: 'normal_candles' of them before the entry, doubled twice to
    allow for weekends and quiet hours, to 'max_length' of them after the
    last a move can start at (see _spike_end), to finish one, or now if it's
    still open. None if it wasn't entered."""
    entry = result.get("_entry_utc")
    if entry is None:
        return None
    short = candle_period(params.timeframe)
    last = _spike_end(result, timeframe, params)
    end = now if last is None else last + short * params.max_length
    return entry - short * params.normal_candles * 4, min(end, now)


def _atr_window(start: datetime, timeframe: str,
                params: SpikeParams) -> Tuple[datetime, datetime]:
    """Time range of the trade's candles its ATR needs: 'atr_candles'
    before the start, doubled to allow for weekends and holidays."""
    return start - candle_period(timeframe) * (params.atr_candles + 1) * 2, start


def _prefetch_spikes(df: pd.DataFrame, rows: List[dict],
                     fetcher: CandleFetcher, params: SpikeParams) -> None:
    """Download the candles that finding sudden moves needs, for the
    trades whose replay ('rows') entered."""
    needed: Dict[Tuple[str, str], List[Tuple[datetime, datetime]]] = {}
    for result, (_, row) in zip(rows, df.iterrows()):
        window = _spike_window(result, row["timeframe"], params, fetcher.now)
        if window is None:
            continue
        needed.setdefault((row["pair"], params.timeframe), []).append(window)
        needed.setdefault((row["pair"], row["timeframe"]), []).append(
            _atr_window(_utc_start(row), row["timeframe"], params))
    _fetch_windows(needed, fetcher)


def spikes_at(row, result: dict, fetcher: CandleFetcher,
              params: Optional[SpikeParams] = None,
              zone: ZoneInfo = ZoneInfo("UTC"),
              prices: str = "mid") -> Tuple[Optional[int], Optional[str],
                                            Optional[str]]:
    """The sudden moves while a journal row's trade was open (see
    forex.spikes), given its replay 'result' (see run_trade): SPIKE_COLUMNS,
    with times in 'zone'. (None, None, None) if it wasn't entered, or there
    are no short candles, or none of its own before its start for the ATR.
    The trade's SL or TP is
    found on the short candles, on the prices it would fill on ('prices' is
    as for run_journal); spike_exit is None for other exits."""
    params = params or SpikeParams()
    window = _spike_window(result, row["timeframe"], params, fetcher.now)
    if window is None:
        return None, None, None
    pair, timeframe, start = row["pair"], row["timeframe"], _utc_start(row)
    period = candle_period(timeframe)
    done = [c for c in fetcher.candles(pair, timeframe,
                                       *_atr_window(start, timeframe, params)).candles
            if c.time + period <= start][-params.atr_candles:]
    if not done:
        return None, None, None
    atr = sum(c.h - c.l for c in done) / len(done)
    short = fetcher.candles(pair, params.timeframe, *window).candles
    if not short:
        return None, None, None
    entry = result["_entry_utc"]
    # the candle the entry was reached in
    first = next((c.time for c in reversed(short) if c.time <= entry), entry)
    # the candle the SL or TP was hit in: the first after the entry to reach it
    exit_candle = None
    if result["exit_reason"] in ("SL", "TP"):
        side = ("mid" if prices != "bidask"
                else "bid" if row["type"] == "long" else "ask")
        exit_candle = next((c for c in short if c.time >= first and
                            check_candle_overlap(c, float(result["exit_price"]),
                                                 side)), None)
    # moves start while the trade is open, and are measured to their end
    end = (exit_candle.time if exit_candle is not None
           else _spike_end(result, timeframe, params))
    found = find_spikes(short, first, atr, pair, params, end=end)
    long = row["type"] == "long"
    times = "; ".join(
        f"{from_utc(s.start.time, zone):{BOUNCE_TIME_FORMAT}} {s.pips:.1f} "
        f"{'TP' if s.up == long else 'SL'}{' gap' if s.gap else ''}"
        for s in found)
    hit = (None if exit_candle is None
           else "Y" if any(s.start.time <= exit_candle.time <= s.end.time
                           for s in found) else "N")
    return len(found), times or None, hit


def run_trade(row, fetcher: CandleFetcher, strategy: str = "fixed",
              expires: int = 4,
              max_candles: Optional[int] = None,
              zone: ZoneInfo = ZoneInfo("UTC"),
              prices: str = "mid") -> dict:
    """Replay one journal row and return its RESULT_COLUMNS, with times in
    'zone', the journal's time zone, plus "_entry_utc" and "_exit_utc":
    when its entry was reached and when it ended, in UTC, or None if it
    didn't; and "_timeout_utc": for a trade that timed out, the close of the
    last candle replayed."""
    max_candles = max_candles or trade_management_params.numperiods
    pair, timeframe = row["pair"], row["timeframe"]
    period = candle_period(timeframe)
    w_start, w_end = _window(_utc_start(row), timeframe, expires, max_candles)
    window_capped = w_end > fetcher.now
    clist = fetcher.candles(pair, timeframe, w_start, w_end)
    tm_tf = trade_management_params.clisttm_tf
    clist_tm = (CandleList(instrument=pair, granularity=tm_tf)
                if strategy == "fixed"
                else fetcher.candles(pair, tm_tf, w_start, w_end))
    start = _aligned_start(_utc_start(row), clist, period)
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
    trade.prices = prices
    trade.resolve_both_hit = _both_hit_resolver(fetcher)
    # judge the entry candle minute by minute, from the fill
    trade.minute_candles = _minute_candles(fetcher)

    result = {"entered": False, "entry_time": None, "exit_reason": None,
              "exit_price": None, "exit_time": None, "pips": None,
              "_entry_utc": None, "_exit_utc": None, "_timeout_utc": None}

    trade.initialise(expires=expires, connect=False)
    if not trade.entered:
        candles_since_start = sum(1 for c in clist.candles if c.time >= start)
        pending = window_capped and candles_since_start < expires
        result["exit_reason"] = "pending" if pending else "not_entered"
        return result

    result["entered"] = True
    result["_entry_utc"] = try_parsing_date(trade.entry_time)
    result["entry_time"] = from_utc(result["_entry_utc"], zone)
    try:
        trade.run()
    except ValueError as err:
        # the trade is still running: the latest candle came before it ended
        if "No candle is available" in str(err) and window_capped:
            result["exit_reason"] = "open"
            return result
        raise
    result["exit_reason"] = {"success": "TP", "failure": "SL",
                             "n.a.": "timeout", "future": "open"}[trade.outcome]
    if result["exit_reason"] != "open":
        result["exit_price"] = trade.exit
        end = trade.exit_minute or trade.end
        result["exit_time"] = (from_utc(end, zone)
                               if isinstance(end, datetime) else None)
        result["_exit_utc"] = end if isinstance(end, datetime) else None
        result["pips"] = trade.pips
        if trade.last_candle_time is not None:
            result["_timeout_utc"] = trade.last_candle_time + period
    return result


def run_journal(path, output=None, strategy: str = "fixed", expires: int = 4,
                max_candles: Optional[int] = None,
                sheet_name: str = "trading_journal",
                fetcher: Optional[CandleFetcher] = None,
                only=None,
                strategy_column: Optional[str] = None,
                timezone: Optional[str] = None,
                prices: str = "mid",
                divergence: Union[bool, DivergenceParams] = True,
                ic: Union[bool, ICParams] = True,
                cong: Union[bool, CongestionParams] = True,
                bounces: Union[bool, BounceParams] = True,
                bounces_timeframe: Optional[str] = None,
                breaks: Union[bool, BreakParams] = True,
                breaks_timeframe: str = "D",
                smma: Union[bool, SMMAParams] = True,
                smma_timeframe: Optional[str] = None,
                trend: Union[bool, TrendParams] = True,
                countertrend: Union[bool, CountertrendParams] = True,
                pullback: Union[bool, PullbackParams] = True,
                range_setup: Union[bool, RangeParams] = True,
                reversal: Union[bool, ReversalParams] = True,
                spikes: Union[bool, SpikeParams] = True) -> pd.DataFrame:
    """Replay every trade in a journal against OANDA prices.

    Arguments:
        path: the journal, a .csv or .xlsx file (see load_journal)
        output: if given, write the results there (.csv or .xlsx)
        strategy: how the SL is managed while a trade is open, one of
                  STRATEGIES. "fixed" never moves it.
        expires: candles, from the one containing start, in which the
                 entry must be reached (default 4)
        max_candles: candles after entry to wait for the SL or TP before
                     giving up with exit_reason "timeout". Defaults to
                     trade_management_params.numperiods (50).
        sheet_name: worksheet to read from an .xlsx journal
        fetcher: a CandleFetcher to reuse, for example across journals
        only: run only the trades with this strategy label in the journal
              (or any of a list of labels), e.g. "breakout". Not to be
              confused with 'strategy', which is how the SL is managed.
        strategy_column: the column holding those labels (see load_journal)
        timezone: time zone of the journal's times, e.g. "Europe/London" or
                  "UTC". Defaults to tjournal_params.timezone. Times are
                  converted to UTC to match OANDA's candles, and the result
                  times are given back in this time zone.
        prices: "mid" (OANDA's mid prices) or "bidask": the entry, SL and
                TP are checked on the prices orders fill on, the ask for a
                long's entry and a short's SL and TP, the bid for a short's
                entry and a long's SL and TP. Trade management (moving the
                SL) uses mid prices either way.
        divergence: add DIVERGENCE_COLUMNS, whether there was a regular RSI
                    divergence at each trade's start (see forex.divergence),
                    with the default settings, or with those of a
                    DivergenceParams given here. False skips them and the
                    downloads they need.
        ic: add IC_COLUMN, the trade's indecision candle (see
            forex.indecision), with the default settings or those of an
            ICParams given here. The journal's SR column, if it has one,
            sets the HArea. False leaves it out.
        cong: add CONG_COLUMN, the number of candles in the congestion
              window after the IC, where the trade's side isn't in control
              (see forex.congestion), and CONG_AFTER_START_COLUMN, the same
              after the candle containing the start, with the default
              settings or those of a CongestionParams given here. The IC is
              found with the settings of 'ic' (the defaults if it's False).
              False leaves them out.
        bounces: add BOUNCES_COLUMNS, the bounces off each trade's SR before
                 its start (see forex.bounces), with the default settings or
                 those of a BounceParams given here. False leaves them out.
        bounces_timeframe: the timeframe bounces are counted on, e.g. "D";
                           by default each trade's own
        breaks: add BREAK_COLUMNS, the last clear break of each trade's SR
                before its start (see forex.breaks), with the default
                settings or those of a BreakParams given here. False leaves
                them out.
        breaks_timeframe: the timeframe breaks are looked for on (default
                          "D")
        smma: add SMMA_COLUMN, the distance of the smoothed moving average
              of the closes from the price at each trade's start (see
              forex.smma), with the default settings or those of an
              SMMAParams given here. False leaves it out.
        smma_timeframe: the timeframe of the SMMA, e.g. "D"; by default each
                        trade's own
        trend: add TREND_COLUMNS, the trend that brought the price to each
               trade's SR (see forex.trend), with the default settings or
               those of a TrendParams given here. The trend starts after the
               last clear break of the SR, found with the settings of
               'breaks' (the defaults if it's False). False leaves them out.
        countertrend: add COUNTERTREND_COLUMN, whether each trade shows the
                      signs of a countertrend one (see forex.countertrend),
                      with the default settings or those of a
                      CountertrendParams given here. It needs 'breaks',
                      'trend' and, if the settings ask for a divergence,
                      'divergence'; without them it's left out. False leaves
                      it out.
        pullback: add PULLBACK_COLUMNS, the trend each trade goes with and
                  its trend line, and PULLBACK_COLUMN, whether the trade
                  shows the signs of a pullback one (see forex.pullback),
                  with the default settings or those of a PullbackParams
                  given here. The trend's start uses the settings of 'trend'
                  (the defaults if it's False). PULLBACK_COLUMN needs
                  'divergence' if the settings ask for none; without it,
                  it's left out. False leaves them out.
        range_setup: add RANGE_COLUMN, whether each trade shows the signs of
                     a range one (see forex.range_setup), with the default
                     settings or those of a RangeParams given here. It needs
                     'bounces', 'breaks', 'trend', 'pullback' and, if the
                     settings allow no divergence, 'divergence'; without
                     them it's left out. False leaves it out.
        reversal: add REVERSAL_COLUMNS: for each trade that hit its SL,
                  whether the price then reversed and hit the TP (see
                  forex.reversal), with the default settings or those of a
                  ReversalParams given here. False leaves them out.
        spikes: add SPIKE_COLUMNS: for each trade that was entered, the
                sudden moves while it was open, such as those after news
                (see forex.spikes), with the default settings or those of a
                SpikeParams given here. False leaves them out.

    Returns:
        The journal, starting with its id and pair columns (a trade without
        an id gets "<pair> <YYYYMMDD>"), with RESULT_COLUMNS added, all times
        in the journal's time zone (attrs["timezone"]):
            entered      whether the entry price was reached in time
            entry_time   open time of the candle where it was reached
            exit_reason  "TP", "SL", "timeout" (neither hit in time),
                         "open" (still running), "not_entered" or
                         "pending" (start too recent to tell)
            exit_price   the TP or SL price, or the last close on timeout
            exit_time    open time of the candle where the trade ended
            pips         profit, or loss if negative
        and, with 'divergence', DIVERGENCE_COLUMNS:
            divergence_calc    "Y" or "N": divergence on the trade's timeframe
            divergence_D_calc  "Y" or "N": divergence on the daily chart
        Each is empty when there aren't enough candles before the start.
        and, with 'ic', IC_COLUMN:
            ic_calc            open time of the trade's indecision candle;
                               empty when no candle qualifies
        and, with 'cong', CONG_COLUMN and CONG_AFTER_START_COLUMN:
            cong_start_calc    candles right after the IC moving sideways
                               or against the trade, until the trade's side
                               closes more than 5 pips past the range of
                               their bodies, or the trade ends;
                               0 if fewer than 3; empty without an
                               IC, or if the window is still running at the
                               last candle available
            cong_after_start_calc
                               the same, counted from the candle after the
                               one containing the start; empty only if the
                               window is still running
        and, with 'bounces', BOUNCES_COLUMNS:
            bounces_calc       number of bounces off the SR in the 1000
                               candles before the start: resistance for a
                               short, support for a long
            bounces_times_calc their turning points, "; "-separated
        Both are empty without an SR, or with too few candles.
        and, with 'breaks', BREAK_COLUMNS:
            days_since_break_calc  days from the last clear break of the SR
                                   to the start: 5 of 6 daily closes
                                   beyond SR +- 10 pips, above it for a
                                   short, below it for a long; 10000 if
                                   there's none in OANDA's history
            break_time_calc        open time of the break's last candle
        Both are empty without an SR, or with no candles before the start.
        and, with 'smma', SMMA_COLUMN:
            smma_distance_calc     the distance of the SMMA 200 of the closes
                                   from the close of the last candle
                                   completed before the start, in pips:
                                   positive on the TP side (above the price
                                   for a long, below it for a short),
                                   negative on the SL side. Empty with fewer
                                   than 200 candles before the start.
        and, with 'trend', TREND_COLUMNS:
            trend_length_calc      candles from the start of the trend that
                                   brought the price to the SR, a rise for a
                                   short and a fall for a long, to the first
                                   candle that reached the SR; 0 if the price
                                   was beyond the SR until the start
            trend_start_calc       open time of the candle it started at
            retests_calc           times the price reached the SR since then
        All are empty without an SR.
        and, with 'countertrend', COUNTERTREND_COLUMN:
            countertrend_calc      "Y" or "N": whether the SR last broke 150
                                   days or more before the start, the trend
                                   into it is 50 candles or more, and there
                                   was a divergence on the trade's timeframe
                                   or the daily chart; empty without an SR
        and, with 'pullback', PULLBACK_COLUMNS and PULLBACK_COLUMN:
            pullback_trend_length_calc candles from the start of the trend
                                   the trade goes with, a rise for a long
                                   and a fall for a short, to the trade's
                                   start
            pullback_trend_start_calc open time of the candle it started at
            retracement_calc       share of the trend, from its start to its
                                   top, the price gave back at the SR
            trend_line_calc        the trend line: open times and prices of
                                   the two candle bodies it goes through,
                                   "<time> <price>; <time> <price>"
            trend_line_price_calc  where the line is at the trade's start
            trend_line_breaks_calc closes more than a quarter of an ATR
                                   beyond the line since the trend's top
            on_trend_line_calc     "Y" or "N": whether the SR is within 0.75
                                   ATRs of the line at the start
            pullback_calc          "Y" or "N": whether the price gave back
                                   35% of the trend or less, broke its line
                                   with 5 closes or fewer, and showed no
                                   divergence on the trade's timeframe or the
                                   daily chart
        All are empty without an SR, and the trend line's without a rising
        line through the bodies.
        and, with 'range_setup', RANGE_COLUMN:
            range_calc             "Y" or "N": whether there were 3 bounces
                                   or more off the SR, the price gave back
                                   more than 35% of the trend the trade goes
                                   with and broke its line with more than 10
                                   closes, the trend into the SR is shorter
                                   than 50 candles, and the SR last broke
                                   less than 365 days before the start;
                                   empty without an SR
        and, with 'reversal', REVERSAL_COLUMNS, for trades that hit their SL:
            reversed_calc      pips the price went past the trade's swing
                               (the highest high, for a short, of the 5
                               candles before the start) before turning and
                               hitting the TP within 60 candles of the SL;
                               False if it didn't, or went more than twice
                               the SL distance past the swing first
            reversed_time_calc open time of the candle where it turned
        Both are empty for other trades, and while it can't be told yet.
        and, with 'spikes', SPIKE_COLUMNS, for trades that were entered:
            spikes_calc        sudden moves that started while the trade
                               was open: a 5-minute candle 6 times as big as
                               usual or more, and those of 4 times or more
                               after it, for up to an hour, the move
                               covering 3/4 of the ATR of the trade's
                               timeframe or more
            spike_times_calc   each one's start, its size in pips and the
                               way it went, "<time> <pips> TP" (towards the
                               TP) or "... SL", " gap" added after a gap
                               such as a weekend, separated by "; "
            spike_exit_calc    "Y" or "N": whether the SL or TP was hit in
                               one; empty for other exits
        All are empty for other trades.
    """
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown strategy {strategy!r}: use one of "
                         f"{', '.join(STRATEGIES)}")
    if prices not in PRICES:
        raise ValueError(f"Unknown prices {prices!r}: use one of "
                         f"{', '.join(PRICES)}")
    if fetcher is not None and PRICES[prices] not in fetcher.price:
        raise ValueError(f"prices={prices!r} needs a CandleFetcher("
                         f"price={PRICES[prices]!r})")
    df = load_journal(path, sheet_name=sheet_name, only=only,
                      strategy_column=strategy_column, timezone=timezone)
    zone = ZoneInfo(df.attrs["timezone"])
    fetcher = fetcher or CandleFetcher(price=PRICES[prices])
    max_candles = max_candles or trade_management_params.numperiods

    # the strategies read numperiods from the shared parameters
    saved = trade_management_params.numperiods
    trade_management_params.numperiods = max_candles
    if isinstance(divergence, DivergenceParams):
        div_params = divergence
    else:
        div_params = DivergenceParams() if divergence else None
    if isinstance(ic, ICParams):
        ic_params = ic
    else:
        ic_params = ICParams() if ic else None
    if isinstance(cong, CongestionParams):
        cong_params = cong
    else:
        cong_params = CongestionParams() if cong else None
    if isinstance(bounces, BounceParams):
        bounce_params = bounces
    else:
        bounce_params = BounceParams() if bounces else None
    if isinstance(breaks, BreakParams):
        break_params = breaks
    else:
        break_params = BreakParams() if breaks else None
    if isinstance(smma, SMMAParams):
        smma_params = smma
    else:
        smma_params = SMMAParams() if smma else None
    if isinstance(trend, TrendParams):
        trend_params = trend
    else:
        trend_params = TrendParams() if trend else None
    if isinstance(countertrend, CountertrendParams):
        ct_params = countertrend
    else:
        ct_params = CountertrendParams() if countertrend else None
    if ct_params is not None:
        missing = [name for name, on in (("breaks", break_params),
                                         ("trend", trend_params))
                   if on is None]
        if ct_params.divergence and div_params is None:
            missing.append("divergence")
        if missing:
            j_logger.warning(f"countertrend_calc left out: it needs "
                             f"{', '.join(missing)}")
            ct_params = None
    if isinstance(pullback, PullbackParams):
        pb_params = pullback
    else:
        pb_params = PullbackParams() if pullback else None
    pb_flag = pb_params is not None
    if pb_flag and pb_params.no_divergence and div_params is None:
        j_logger.warning("pullback_calc left out: it needs divergence")
        pb_flag = False
    # the pullback's trend starts as the trend into the level does
    pb_trend = (trend_params or TrendParams()) if pb_params is not None else None
    if isinstance(range_setup, RangeParams):
        range_params = range_setup
    else:
        range_params = RangeParams() if range_setup else None
    if range_params is not None:
        missing = [name for name, on in (("bounces", bounce_params),
                                         ("breaks", break_params),
                                         ("trend", trend_params),
                                         ("pullback", pb_params))
                   if on is None]
        if range_params.no_divergence and div_params is None:
            missing.append("divergence")
        if missing:
            j_logger.warning(f"range_calc left out: it needs "
                             f"{', '.join(missing)}")
            range_params = None
    if isinstance(reversal, ReversalParams):
        reversal_params = reversal
    else:
        reversal_params = ReversalParams() if reversal else None
    if isinstance(spikes, SpikeParams):
        spike_params = spikes
    else:
        spike_params = SpikeParams() if spikes else None
    if bounces_timeframe is not None:
        candle_period(bounces_timeframe)        # rejects unknown timeframes
    candle_period(breaks_timeframe)             # rejects unknown timeframes
    if smma_timeframe is not None:
        candle_period(smma_timeframe)
    # the congestion window starts at the IC, which needs its candles
    find_ic_with = ic_params or ICParams()
    try:
        _prefetch(df, fetcher, strategy, expires, max_candles, div_params,
                  find_ic_with if (ic_params or cong_params) else None,
                  bounce_params, bounces_timeframe, break_params,
                  breaks_timeframe, smma_params, smma_timeframe,
                  trend_params, pb_trend)
        rows = [run_trade(row, fetcher, strategy, expires, max_candles, zone,
                          prices)
                for _, row in df.iterrows()]
        if div_params is not None:
            for row, (_, journal_row) in zip(rows, df.iterrows()):
                values = {tf: divergence_at(journal_row, fetcher, tf, div_params)
                          for tf in _divergence_timeframes(journal_row["timeframe"])}
                row[DIVERGENCE_COLUMNS[0]] = values[journal_row["timeframe"]]
                row[DIVERGENCE_COLUMNS[1]] = values["D"]
        if ic_params is not None:
            for row, (_, journal_row) in zip(rows, df.iterrows()):
                row[IC_COLUMN] = ic_at(journal_row, fetcher, ic_params, zone)
        if cong_params is not None:
            for row, (_, journal_row) in zip(rows, df.iterrows()):
                # the candles of the trade's replay, already downloaded
                _, end = _window(_utc_start(journal_row),
                                 journal_row["timeframe"], expires, max_candles)
                row[CONG_COLUMN] = cong_at(journal_row, fetcher, end,
                                           find_ic_with, cong_params,
                                           exit_utc=row["_exit_utc"])
                row[CONG_AFTER_START_COLUMN] = cong_after_start_at(
                    journal_row, fetcher, end, cong_params, exit_utc=row["_exit_utc"])
        if bounce_params is not None:
            for row, (_, journal_row) in zip(rows, df.iterrows()):
                tf = bounces_timeframe or journal_row["timeframe"]
                (row[BOUNCES_COLUMNS[0]],
                 row[BOUNCES_COLUMNS[1]]) = bounces_at(journal_row, fetcher, tf,
                                                       bounce_params, zone)
        if break_params is not None:
            for row, (_, journal_row) in zip(rows, df.iterrows()):
                (row[BREAK_COLUMNS[0]],
                 row[BREAK_COLUMNS[1]]) = breaks_at(journal_row, fetcher,
                                                    breaks_timeframe,
                                                    break_params, zone)
        if smma_params is not None:
            for row, (_, journal_row) in zip(rows, df.iterrows()):
                tf = smma_timeframe or journal_row["timeframe"]
                row[SMMA_COLUMN] = smma_at(journal_row, fetcher, tf,
                                           smma_params)
        if trend_params is not None:
            for row, (_, journal_row) in zip(rows, df.iterrows()):
                (row[TREND_COLUMNS[0]], row[TREND_COLUMNS[1]],
                 row[TREND_COLUMNS[2]]) = trend_at(journal_row, fetcher,
                                                   trend_params, break_params,
                                                   breaks_timeframe, zone)
        if ct_params is not None:
            for row in rows:
                found = is_countertrend(
                    row[BREAK_COLUMNS[0]], row[TREND_COLUMNS[0]],
                    row.get(DIVERGENCE_COLUMNS[0]),
                    row.get(DIVERGENCE_COLUMNS[1]), ct_params)
                row[COUNTERTREND_COLUMN] = (None if found is None
                                            else "Y" if found else "N")
        pullbacks = []
        if pb_params is not None:
            for row, (_, journal_row) in zip(rows, df.iterrows()):
                found = pullback_at(journal_row, fetcher, pb_params, pb_trend)
                pullbacks.append(found)
                row.update(zip(PULLBACK_COLUMNS,
                               _pullback_values(found, journal_row["pair"], zone)))
                if pb_flag:
                    flag = None if found is None else is_pullback(
                        found.retracement,
                        None if found.line is None else found.line.breaks,
                        row.get(DIVERGENCE_COLUMNS[0]),
                        row.get(DIVERGENCE_COLUMNS[1]), pb_params)
                    row[PULLBACK_COLUMN] = (None if flag is None
                                            else "Y" if flag else "N")
        if range_params is not None:
            for row, found in zip(rows, pullbacks):
                flag = None if found is None else is_range(
                    row[BOUNCES_COLUMNS[0]], row[BREAK_COLUMNS[0]],
                    row[TREND_COLUMNS[0]], found.retracement,
                    None if found.line is None else found.line.breaks,
                    row.get(DIVERGENCE_COLUMNS[0]),
                    row.get(DIVERGENCE_COLUMNS[1]), range_params)
                row[RANGE_COLUMN] = (None if flag is None
                                     else "Y" if flag else "N")
        if reversal_params is not None:
            # the SL hits are known now: download what comes after them
            _prefetch_reversals(df, rows, fetcher, reversal_params)
            for row, (_, journal_row) in zip(rows, df.iterrows()):
                if row["exit_reason"] == "SL" and row["_exit_utc"] is not None:
                    (row[REVERSAL_COLUMNS[0]],
                     row[REVERSAL_COLUMNS[1]]) = reversal_at(
                        journal_row, fetcher, row["_exit_utc"],
                        reversal_params, zone, prices)
        if spike_params is not None:
            # the entries and exits are known now: download the short
            # candles in between
            _prefetch_spikes(df, rows, fetcher, spike_params)
            for row, (_, journal_row) in zip(rows, df.iterrows()):
                (row[SPIKE_COLUMNS[0]], row[SPIKE_COLUMNS[1]],
                 row[SPIKE_COLUMNS[2]]) = spikes_at(journal_row, row, fetcher,
                                                    spike_params, zone, prices)
    finally:
        trade_management_params.numperiods = saved

    results = df.drop(columns="start_utc")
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
    added = (RESULT_COLUMNS
             + (DIVERGENCE_COLUMNS if div_params is not None else [])
             + ([IC_COLUMN] if ic_params is not None else [])
             + ([CONG_COLUMN, CONG_AFTER_START_COLUMN] if cong_params is not None else [])
             + (BOUNCES_COLUMNS if bounce_params is not None else [])
             + (BREAK_COLUMNS if break_params is not None else [])
             + ([SMMA_COLUMN] if smma_params is not None else [])
             + (TREND_COLUMNS if trend_params is not None else [])
             + ([COUNTERTREND_COLUMN] if ct_params is not None else [])
             + (PULLBACK_COLUMNS if pb_params is not None else [])
             + ([PULLBACK_COLUMN] if pb_flag else [])
             + ([RANGE_COLUMN] if range_params is not None else [])
             + (REVERSAL_COLUMNS if reversal_params is not None else [])
             + (SPIKE_COLUMNS if spike_params is not None else []))
    computed = pd.DataFrame(rows, index=df.index, columns=added)
    for col in added:
        results[col] = computed[col]
    results["pips"] = pd.to_numeric(results["pips"])
    results["exit_price"] = pd.to_numeric(results["exit_price"])
    if break_params is not None:
        # whole days, written as such even when some trades have none
        results[BREAK_COLUMNS[0]] = results[BREAK_COLUMNS[0]].astype("Int64")
    if trend_params is not None:
        for col in (TREND_COLUMNS[0], TREND_COLUMNS[2]):
            results[col] = results[col].astype("Int64")
    if pb_params is not None:
        for col in (PULLBACK_COLUMNS[0], PULLBACK_COLUMNS[5]):
            results[col] = results[col].astype("Int64")
    if spike_params is not None:
        results[SPIKE_COLUMNS[0]] = results[SPIKE_COLUMNS[0]].astype("Int64")
    results.attrs["timezone"] = zone.key
    results.attrs["prices"] = prices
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


def format_problems(problems: pd.DataFrame) -> str:
    """The table from check_journal as text, one problem per line."""
    trades = problems.attrs.get("trades")
    of_trades = f" of {trades}" if trades is not None else ""
    if problems.empty:
        return f"No problems found in {trades} trades." if trades else "No problems found."
    errors = int((problems["level"] == "error").sum())
    warnings = len(problems) - errors
    rows = problems["row"].nunique()
    lines = [f"{errors} error{'s' if errors != 1 else ''} and {warnings} "
             f"warning{'s' if warnings != 1 else ''} in {rows}{of_trades} "
             f"trades:", ""]
    ids = [("" if _missing(i) else str(i)) for i in problems["id"]]
    id_width = max([len("id")] + [len(i) for i in ids])
    lines.append(f"{'row':>5}  {'id':<{id_width}}  {'level':<7}  problem")
    for r, i in zip(problems.itertuples(), ids):
        lines.append(f"{r.row:>5}  {i:<{id_width}}  {r.level:<7}  {r.problem}")
    return "\n".join(lines)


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
                             "default: <journal>_results.csv. With --check, "
                             "where to write the list of problems")
    parser.add_argument("--check", action="store_true",
                        help="only check the journal and list the rows with "
                             "problems: errors stop a trade being run, "
                             "warnings flag dates that look wrong. Downloads "
                             "no prices and needs no token")
    parser.add_argument("--only", metavar="LABEL", nargs="+", action="extend",
                        help="analyse only the trades with these labels in "
                             "the journal's strategy column, e.g. --only "
                             "counter breakout")
    parser.add_argument("--strategy-column", metavar="NAME",
                        help="column with the labels for --only (default: "
                             "strategy, or strat)")
    parser.add_argument("--strategy", choices=list(STRATEGIES), default="fixed",
                        help="how the SL is managed while a trade is open "
                             "(default: fixed, never moved). Not the "
                             "journal's strategy column: see --only")
    parser.add_argument("--expires", type=int, default=4,
                        help="candles after start in which the entry must be "
                             "reached (default: %(default)s)")
    parser.add_argument("--max-candles", type=int,
                        default=trade_management_params.numperiods,
                        help="candles after entry to wait for the SL or TP "
                             "(default: %(default)s)")
    parser.add_argument("--prices", choices=list(PRICES), default="mid",
                        help="prices to check the entry, SL and TP on: mid "
                             "(default) or bidask, the bid or ask each order "
                             "fills on")
    parser.add_argument("--no-divergence", action="store_true",
                        help="don't add the divergence_calc and "
                             "divergence_D_calc columns (RSI divergence at "
                             "each trade's start), saving the downloads they "
                             "need")
    parser.add_argument("--no-ic", action="store_true",
                        help="don't add the ic_calc column (the open time of "
                             "each trade's indecision candle)")
    parser.add_argument("--no-cong", action="store_true",
                        help="don't add the cong_start_calc and "
                             "cong_after_start_calc columns (the number of "
                             "candles after each trade's indecision candle, "
                             "and after its start's candle, where the "
                             "trade's side isn't in control)")
    parser.add_argument("--no-bounces", action="store_true",
                        help="don't add the bounces_calc and "
                             "bounces_times_calc columns (bounces off each "
                             "trade's SR before its start)")
    parser.add_argument("--bounces-timeframe", metavar="TF",
                        help="timeframe to count bounces on, e.g. D "
                             "(default: each trade's own)")
    parser.add_argument("--no-breaks", action="store_true",
                        help="don't add the days_since_break_calc and "
                             "break_time_calc columns (the last clear break "
                             "of each trade's SR before its start)")
    parser.add_argument("--breaks-timeframe", metavar="TF", default="D",
                        help="timeframe to look for breaks on (default: "
                             "%(default)s)")
    parser.add_argument("--no-smma", action="store_true",
                        help="don't add the smma_distance_calc column (the "
                             "distance of the SMMA 200 of the closes from the "
                             "price at each trade's start, in pips)")
    parser.add_argument("--smma-timeframe", metavar="TF",
                        help="timeframe of the SMMA, e.g. D (default: each "
                             "trade's own)")
    parser.add_argument("--no-trend", action="store_true",
                        help="don't add the trend_length_calc, "
                             "trend_start_calc and retests_calc columns (the "
                             "trend that brought the price to each trade's "
                             "SR), nor countertrend_calc")
    parser.add_argument("--no-countertrend", action="store_true",
                        help="don't add the countertrend_calc column (whether "
                             "each trade shows the signs of a countertrend "
                             "one)")
    parser.add_argument("--no-pullback", action="store_true",
                        help="don't add the pullback_calc column (whether "
                             "each trade shows the signs of a pullback one) "
                             "nor the columns of the trend it goes with and "
                             "its trend line")
    parser.add_argument("--no-range", action="store_true",
                        help="don't add the range_calc column (whether each "
                             "trade shows the signs of a range one); also "
                             "left out with --no-bounces, --no-breaks, "
                             "--no-trend or --no-pullback, as it needs them")
    parser.add_argument("--no-reversal", action="store_true",
                        help="don't add the reversed_calc and "
                             "reversed_time_calc columns (whether each trade "
                             "that hit its SL then reversed and hit its TP)")
    parser.add_argument("--no-spikes", action="store_true",
                        help="don't add the spikes_calc, spike_times_calc "
                             "and spike_exit_calc columns (sudden moves "
                             "while each trade was open)")
    parser.add_argument("--timezone", default=tjournal_params.timezone,
                        metavar="ZONE",
                        help="time zone of the journal's times, e.g. "
                             "Europe/London or UTC (default: %(default)s, set "
                             "in tjournal_params.timezone). Results use it too")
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
    try:
        return _main(args)
    finally:
        for handler, level in zip(handlers, levels):
            handler.setLevel(level)


def _main(args) -> int:
    journal = Path(args.journal)
    try:
        problems = check_journal(journal, sheet_name=args.sheet, only=args.only,
                                 strategy_column=args.strategy_column,
                                 timezone=args.timezone)
    except (JournalError, FileNotFoundError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    errors = problems[problems["level"] == "error"]

    if args.check:
        print(format_problems(problems))
        if args.output:
            write_results(problems, args.output)
            print(f"\nProblems written to {args.output}")
        return 1 if not errors.empty else 0

    if not errors.empty:
        errors.attrs = problems.attrs
        print(f"error: {journal}: some trades can't be run\n\n"
              f"{format_problems(errors)}", file=sys.stderr)
        return 1
    warnings = len(problems) - len(errors)
    if warnings:
        print(f"note: {warnings} warning{'s' if warnings != 1 else ''} about "
              f"dates in the journal; list them with --check", file=sys.stderr)

    output = args.output or journal.with_name(f"{journal.stem}_results.csv")
    try:
        results = run_journal(journal, output=output, strategy=args.strategy,
                              expires=args.expires,
                              max_candles=args.max_candles,
                              sheet_name=args.sheet, only=args.only,
                              strategy_column=args.strategy_column,
                              timezone=args.timezone, prices=args.prices,
                              divergence=not args.no_divergence,
                              ic=not args.no_ic, cong=not args.no_cong,
                              bounces=not args.no_bounces,
                              bounces_timeframe=args.bounces_timeframe,
                              breaks=not args.no_breaks,
                              breaks_timeframe=args.breaks_timeframe,
                              smma=not args.no_smma,
                              smma_timeframe=args.smma_timeframe,
                              trend=not args.no_trend,
                              countertrend=not (args.no_countertrend
                                                or args.no_trend),
                              pullback=not args.no_pullback,
                              range_setup=not (args.no_range or args.no_bounces
                                               or args.no_breaks
                                               or args.no_trend
                                               or args.no_pullback),
                              reversal=not args.no_reversal,
                              spikes=not args.no_spikes)
    except (JournalError, OandaAuthError, OandaAPIError, FileNotFoundError,
            requests.exceptions.ConnectionError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    with pd.option_context("display.width", 120):
        print(summarise(results, by=args.by).to_string())
    print(f"\nTimes are {results.attrs['timezone']} time; prices are "
          f"{'bid/ask' if results.attrs['prices'] == 'bidask' else 'mid'}. "
          f"Results written to {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
