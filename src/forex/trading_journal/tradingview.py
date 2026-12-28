"""Draw the trades in a trading journal on TradingView charts.

Writes a Pine Script (version 6) indicator from a journal. Pasted into
TradingView's Pine Editor and added to a chart, it draws each trade of the
chart's pair the way TradingView's Long/Short Position tools do:

- a green box from the entry to the TP, and a red one from the entry to the
  SL, from the trade's start to its end;
- a grey line at the entry;
- a dashed line at the trade's SR, starting a few candles before the trade
  so it shows outside the boxes, with a label giving its price;
- a label with the trade's id;
- for a pullback trade of forex-journal's results (pullback_calc "Y"), its
  trend line (trend_line_calc), from its first candle body, through the
  second, to where it is at the trade's candle (trend_line_price_calc).

The trades are written into the script itself, because Pine can't read
files: regenerate it and paste it again when the journal changes.

Example:
    from forex.trading_journal.tradingview import journal_to_pine

    journal_to_pine("trades.csv", output="trades.pine", only="breakout")

Or from the command line:
    forex-pine trades.csv -o trades.pine --only breakout
"""
import argparse
import logging
import re
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

from forex.params import tjournal_params
from forex.trading_journal.journal_runner import (BOUNCE_TIME_FORMAT,
                                                  NEW_YORK, PULLBACK_COLUMN,
                                                  PULLBACK_COLUMNS, UTC,
                                                  JournalError, _missing,
                                                  _zone, candle_period,
                                                  load_journal, parse_start,
                                                  to_utc)

logger = logging.getLogger(__name__)

# forex-journal's columns with a pullback trade's trend line: its two candle
# bodies, and where it is at the trade's candle
TREND_LINE_COLUMN = PULLBACK_COLUMNS[3]
TREND_PRICE_COLUMN = PULLBACK_COLUMNS[4]

# TradingView shows at most this many lines per script
MAX_LINES = 500


@dataclass
class PineParams:
    """Settings for the Pine Script written by pine_script."""
    # candles before the trade's start where the SR line begins, so it shows
    # outside the boxes
    sr_candles: int = 30
    # how long a trade's boxes run, in candles of its timeframe, when the
    # journal has no end for it
    default_candles: int = 20
    # the journal column with each trade's end, in the journal's time zone
    end_column: str = "end"
    # TradingView keeps at most 500 boxes, lines and labels per script, and
    # each trade uses 2 of each: a pair with more trades than this loses its
    # oldest ones on the chart
    max_trades_per_pair: int = 250
    # Pine rejects a block that's too long ("The if statement is too long"),
    # so each pair's trades are drawn by functions of at most this many
    trades_per_function: int = 20

    def __post_init__(self):
        if self.sr_candles < 0:
            raise ValueError(f"sr_candles must be 0 or more, got {self.sr_candles}")
        if self.default_candles < 1:
            raise ValueError("default_candles must be at least 1, got "
                             f"{self.default_candles}")
        if self.trades_per_function < 1:
            raise ValueError("trades_per_function must be at least 1, got "
                             f"{self.trades_per_function}")


# The script's fixed part: settings and the drawing function
HEADER = '''//@version=6
indicator({title}, overlay = true, max_boxes_count = 500, max_lines_count = 500, max_labels_count = 500)

showSR = input.bool(true, "Show the SR level")
showIds = input.bool(true, "Show trade ids")
showTrendLines = input.bool(true, "Show the trend line of pullback trades")
rewardColor = input.color(color.new(color.green, 80), "Reward (entry to TP)")
riskColor = input.color(color.new(color.red, 80), "Risk (entry to SL)")
srColor = input.color(color.blue, "SR level")
trendColor = input.color(color.orange, "Trend line")
idTextColor = input.color(color.black, "Trade id text")
idBgColor = input.color(color.yellow, "Trade id background")

// one trade: a green box from the entry to the TP, a red one from the
// entry to the SL, from the start (t1) to the end (t2); the SR line starts
// earlier (t0) so it shows outside the boxes. Times are UTC
drawTrade(string id, int t0, int t1, int t2, float entry, float sl, float tp, float sr) =>
    box.new(t1, math.max(entry, tp), t2, math.min(entry, tp), xloc = xloc.bar_time, bgcolor = rewardColor, border_color = color.green)
    box.new(t1, math.max(entry, sl), t2, math.min(entry, sl), xloc = xloc.bar_time, bgcolor = riskColor, border_color = color.red)
    line.new(t1, entry, t2, entry, xloc = xloc.bar_time, color = color.gray, width = 2)
    if showSR and not na(sr)
        line.new(t0, sr, t2, sr, xloc = xloc.bar_time, color = srColor, style = line.style_dashed, width = 2)
        label.new(t0, sr, "SR " + str.tostring(sr), xloc = xloc.bar_time, style = label.style_label_right, color = srColor, textcolor = color.white, size = size.small)
    if showIds
        label.new(t1, math.max(entry, tp, sl), id, xloc = xloc.bar_time, style = label.style_label_down, color = idBgColor, textcolor = idTextColor, size = size.normal)

// a pullback trade's trend line: from a candle body (t1, p1), through
// another, to where it is at the open of the trade's candle (t2, p2)
drawTrendLine(int t1, float p1, int t2, float p2) =>
    if showTrendLines
        line.new(t1, p1, t2, p2, xloc = xloc.bar_time, color = trendColor, width = 2)
'''

# Before the functions that draw each pair's trades
FUNCTIONS = '''
// each pair's trades, in functions short enough for Pine'''

# Before the blocks that call them once the chart's history has loaded, one
# block per pair, so none gets longer with the number of pairs
DRAW = '''
// once, on the last historical bar: only the trades of the chart's pair'''


def _pine_string(text: str) -> str:
    """A Pine string literal holding 'text'."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _pine_time(d: datetime) -> str:
    """A Pine timestamp for 'd', a UTC time."""
    return f'timestamp("UTC", {d.year}, {d.month}, {d.day}, {d.hour}, {d.minute})'


def _pine_price(value) -> str:
    """A Pine float for a price, or na if it's missing. Rounded to 8
    decimals, so a TP worked out from the RR prints as 104.1725, not
    104.17250000000001."""
    return "na" if _missing(value) else repr(round(float(value), 8))


def ticker(pair: str) -> str:
    """TradingView's ticker for an OANDA pair: AUDUSD for AUD_USD."""
    return pair.replace("_", "").upper()


def trade_tp(row) -> float:
    """A trade's TP, worked out from its RR when the journal gives no TP."""
    if not _missing(row["TP"]):
        return float(row["TP"])
    risk = abs(row["entry"] - row["SL"])
    sign = 1 if row["type"] == "long" else -1
    return row["entry"] + sign * row["RR"] * risk


def _candle_open(d: datetime, timeframe: str) -> datetime:
    """The open time of the candle of 'timeframe' that 'd' falls in, both
    UTC. OANDA's candles open at 17:00 New York time and every 'timeframe'
    from then."""
    period = candle_period(timeframe)
    ny = d.replace(tzinfo=UTC).astimezone(NEW_YORK)
    anchor = ny.replace(hour=17, minute=0, second=0, microsecond=0)
    if anchor > ny:
        anchor -= timedelta(days=1)
    opened = anchor + (ny - anchor) // period * period
    return opened.astimezone(UTC).replace(tzinfo=None)


def _trend_line(row, zone) -> Optional[str]:
    """The drawTrendLine call for a pullback trade of forex-journal's
    results: from the first point of its trend_line_calc to its
    trend_line_price_calc at the open of the trade's candle, so through the
    second point too. None for other trades, and for a journal without these
    columns."""
    if str(row.get(PULLBACK_COLUMN, "")).strip() != "Y":
        return None
    points, price = row.get(TREND_LINE_COLUMN), row.get(TREND_PRICE_COLUMN)
    if points is None or _missing(points) or price is None or _missing(price):
        return None
    found = re.findall(r"(\d{2}/\d{2}/\d{4} \d{2}:\d{2}) (-?\d+(?:\.\d+)?)",
                       str(points))
    if len(found) != 2:
        logger.warning("%s: can't read its %s (%r): no trend line",
                       row.get("id", "a trade"), TREND_LINE_COLUMN, points)
        return None
    when, first = found[0]
    t1 = to_utc(datetime.strptime(when, BOUNCE_TIME_FORMAT), zone)
    t2 = _candle_open(row["start_utc"], row["timeframe"])
    return (f"drawTrendLine({_pine_time(t1)}, {_pine_price(first)}, "
            f"{_pine_time(t2)}, {_pine_price(price)})")


def _trade_end(row, zone, params: PineParams) -> datetime:
    """A trade's end in UTC: its end column, or default_candles after its
    start when that's missing, unreadable or not after the start."""
    start = row["start_utc"]
    default = start + params.default_candles * candle_period(row["timeframe"])
    value = row.get(params.end_column)
    if value is None or _missing(value):
        return default
    try:
        end = to_utc(parse_start(value), zone)
    except ValueError as err:
        logger.warning("%s: can't read its %s (%s): drawing %d candles",
                       row.get("id", "a trade"), params.end_column, err,
                       params.default_candles)
        return default
    if end <= start:
        logger.warning("%s: its %s %s isn't after its start: drawing %d "
                       "candles", row.get("id", "a trade"), params.end_column,
                       value, params.default_candles)
        return default
    return end


def pine_script(df: pd.DataFrame, title: str = "Trading journal",
                params: Optional[PineParams] = None) -> str:
    """The Pine Script indicator that draws the trades in 'df'.

    Arguments:
        df: a journal as returned by load_journal, with start_utc and the
            time zone in df.attrs["timezone"]. An SR column is optional, and
            so are forex-journal's pullback_calc, trend_line_calc and
            trend_line_price_calc, which give the pullback trades' trend
            lines.
        title: the indicator's name in TradingView
        params: PineParams; defaults to PineParams()
    """
    params = params or PineParams()
    zone = _zone(df.attrs.get("timezone"))
    # each pair's trades, each a list of the calls that draw it
    by_ticker: Dict[str, List[List[str]]] = defaultdict(list)
    for _, row in df.sort_values("start_utc").iterrows():
        start = row["start_utc"]
        end = _trade_end(row, zone, params)
        sr_from = start - params.sr_candles * candle_period(row["timeframe"])
        trade_id = row.get("id")
        if trade_id is None or _missing(trade_id):
            trade_id = f"{row['pair']} {row['start']:%d/%m/%Y %H:%M}"
        trade = [f"drawTrade({_pine_string(str(trade_id).strip())}, "
                 f"{_pine_time(sr_from)}, {_pine_time(start)}, {_pine_time(end)}, "
                 f"{_pine_price(row['entry'])}, {_pine_price(row['SL'])}, "
                 f"{_pine_price(trade_tp(row))}, {_pine_price(row.get('SR'))})"]
        trend_line = _trend_line(row, zone)
        if trend_line is not None:
            trade.append(trend_line)
        by_ticker[ticker(row["pair"])].append(trade)

    lines = [HEADER.format(title=_pine_string(title)).rstrip("\n")]
    if not by_ticker:
        return "\n".join(lines) + "\n"
    lines.append(FUNCTIONS)
    functions: Dict[str, List[str]] = {}
    size = params.trades_per_function
    for symbol, trades in sorted(by_ticker.items()):
        trend_lines = sum(len(trade) - 1 for trade in trades)
        if len(trades) > params.max_trades_per_pair:
            logger.warning("%s has %d trades: TradingView shows only the last "
                           "%d", symbol, len(trades), params.max_trades_per_pair)
        elif 2 * len(trades) + trend_lines > MAX_LINES:
            logger.warning("%s has %d trades and %d trend lines: TradingView "
                           "shows only the last %d lines", symbol, len(trades),
                           trend_lines, MAX_LINES)
        name = "trades" + re.sub(r"\W", "_", symbol)
        functions[symbol] = []
        for k in range(0, len(trades), size):
            function = f"{name}{k // size + 1}"
            functions[symbol].append(function)
            lines.append(f"{function}() =>")
            lines += [f"    {call}" for trade in trades[k:k + size]
                      for call in trade]
    lines.append(DRAW)
    for symbol, names in functions.items():
        lines.append("if barstate.islastconfirmedhistory and "
                     f"syminfo.ticker == {_pine_string(symbol)}")
        lines += [f"    {function}()" for function in names]
    return "\n".join(lines) + "\n"


def journal_to_pine(path, output=None, sheet_name: str = "trading_journal",
                    only=None, strategy_column: Optional[str] = None,
                    timezone: Optional[str] = None, title: Optional[str] = None,
                    params: Optional[PineParams] = None) -> str:
    """Read a journal and write the Pine Script that draws its trades.

    Arguments:
        path: the journal, a .csv or .xlsx file (see load_journal)
        output: where to write the script; None writes nothing
        only: draw only the trades with this strategy label (or any of a
              list of labels), as in load_journal
        strategy_column: the column holding the labels
        timezone: time zone of the journal's times; defaults to
                  tjournal_params.timezone
        title: the indicator's name; defaults to "Trading journal", followed
               by the labels given with 'only'
        params: PineParams

    Returns:
        the script

    Raises:
        JournalError: if the journal can't be read or has invalid trades
    """
    df = load_journal(path, sheet_name=sheet_name, only=only,
                      strategy_column=strategy_column, timezone=timezone)
    if title is None:
        title = "Trading journal"
        if only is not None:
            labels = [only] if isinstance(only, str) else list(only)
            title += ": " + ", ".join(str(label) for label in labels)
    script = pine_script(df, title=title, params=params)
    if output is not None:
        Path(output).write_text(script)
    return script


def main(argv=None) -> int:
    """Command-line entry point: forex-pine JOURNAL [-o OUTPUT] ..."""
    parser = argparse.ArgumentParser(
        prog="forex-pine",
        description="Write a TradingView Pine Script indicator that draws the "
                    "trades in a journal (.csv or .xlsx): entry, SL, TP and "
                    "SR. Paste it into TradingView's Pine Editor. Needs no "
                    "OANDA token.")
    parser.add_argument("journal", help="the journal, a .csv or .xlsx file")
    parser.add_argument("-o", "--output",
                        help="where to write the script (default: "
                             "<journal>.pine, or <journal>_<label>.pine with "
                             "--only)")
    parser.add_argument("--only", metavar="LABEL", nargs="+", action="extend",
                        help="draw only the trades with these labels in the "
                             "journal's strategy column, e.g. --only breakout "
                             "counter")
    parser.add_argument("--strategy-column", metavar="NAME",
                        help="column with the labels for --only (default: "
                             "strategy, or strat)")
    parser.add_argument("--timezone", default=tjournal_params.timezone,
                        metavar="ZONE",
                        help="time zone of the journal's times, e.g. "
                             "Europe/London or UTC (default: %(default)s)")
    parser.add_argument("--sheet", default="trading_journal",
                        help="worksheet to read from an .xlsx journal")
    parser.add_argument("--title", help="the indicator's name in TradingView")
    parser.add_argument("--sr-candles", type=int,
                        default=PineParams.sr_candles,
                        help="candles before each trade where its SR line "
                             "starts (default: %(default)s)")
    parser.add_argument("--default-candles", type=int,
                        default=PineParams.default_candles,
                        help="candles to draw a trade over when the journal "
                             "has no end for it (default: %(default)s)")
    args = parser.parse_args(argv)

    journal = Path(args.journal)
    output = args.output
    if output is None:
        suffix = "_" + "_".join(args.only) if args.only else ""
        output = journal.with_name(f"{journal.stem}{suffix}.pine")
    try:
        params = PineParams(sr_candles=args.sr_candles,
                            default_candles=args.default_candles)
        script = journal_to_pine(journal, output=output, sheet_name=args.sheet,
                                 only=args.only,
                                 strategy_column=args.strategy_column,
                                 timezone=args.timezone, title=args.title,
                                 params=params)
    except (JournalError, ValueError) as err:
        print(f"forex-pine: {err}", file=sys.stderr)
        return 1
    trades = sum(line.startswith("    drawTrade(")
                 for line in script.splitlines())
    trend_lines = sum(line.startswith("    drawTrendLine(")
                      for line in script.splitlines())
    with_lines = f", {trend_lines} with a trend line," if trend_lines else ""
    print(f"wrote {trades} trades{with_lines} to {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
