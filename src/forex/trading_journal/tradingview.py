"""Draw the trades in a trading journal on TradingView charts.

Writes a Pine Script (version 6) indicator from a journal. Pasted into
TradingView's Pine Editor and added to a chart, it draws each trade of the
chart's pair the way TradingView's Long/Short Position tools do:

- a green box from the entry to the TP, and a red one from the entry to the
  SL, from the trade's start to its end;
- a grey line at the entry;
- a dashed line at the trade's SR, starting a few candles before the trade
  so it shows outside the boxes, with a label giving its price;
- a label with the trade's id.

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
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

import pandas as pd

from forex.params import tjournal_params
from forex.trading_journal.journal_runner import (JournalError, _missing,
                                                  _zone, candle_period,
                                                  load_journal, parse_start,
                                                  to_utc)

logger = logging.getLogger(__name__)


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
rewardColor = input.color(color.new(color.green, 80), "Reward (entry to TP)")
riskColor = input.color(color.new(color.red, 80), "Risk (entry to SL)")
srColor = input.color(color.blue, "SR level")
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
            time zone in df.attrs["timezone"]. An SR column is optional.
        title: the indicator's name in TradingView
        params: PineParams; defaults to PineParams()
    """
    params = params or PineParams()
    zone = _zone(df.attrs.get("timezone"))
    by_ticker: Dict[str, List[str]] = defaultdict(list)
    for _, row in df.sort_values("start_utc").iterrows():
        start = row["start_utc"]
        end = _trade_end(row, zone, params)
        sr_from = start - params.sr_candles * candle_period(row["timeframe"])
        trade_id = row.get("id")
        if trade_id is None or _missing(trade_id):
            trade_id = f"{row['pair']} {row['start']:%d/%m/%Y %H:%M}"
        by_ticker[ticker(row["pair"])].append(
            f"drawTrade({_pine_string(str(trade_id).strip())}, "
            f"{_pine_time(sr_from)}, {_pine_time(start)}, {_pine_time(end)}, "
            f"{_pine_price(row['entry'])}, {_pine_price(row['SL'])}, "
            f"{_pine_price(trade_tp(row))}, {_pine_price(row.get('SR'))})")

    lines = [HEADER.format(title=_pine_string(title)).rstrip("\n")]
    if not by_ticker:
        return "\n".join(lines) + "\n"
    lines.append(FUNCTIONS)
    functions: Dict[str, List[str]] = {}
    size = params.trades_per_function
    for symbol, calls in sorted(by_ticker.items()):
        if len(calls) > params.max_trades_per_pair:
            logger.warning("%s has %d trades: TradingView shows only the last "
                           "%d", symbol, len(calls), params.max_trades_per_pair)
        name = "trades" + re.sub(r"\W", "_", symbol)
        functions[symbol] = []
        for k in range(0, len(calls), size):
            function = f"{name}{k // size + 1}"
            functions[symbol].append(function)
            lines.append(f"{function}() =>")
            lines += [f"    {call}" for call in calls[k:k + size]]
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
    print(f"wrote {trades} trades to {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
