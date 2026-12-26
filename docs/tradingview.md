# Draw the journal's trades on TradingView

`forex-pine` writes a [Pine Script](https://www.tradingview.com/pine-script-docs/) indicator from a trading journal. Paste it into TradingView and it draws your trades on the chart, the way TradingView's Long Position and Short Position tools do:

- a **green box** from the entry to the TP, and a **red box** from the entry to the SL, running from the trade's start to its end;
- a grey line at the **entry**;
- a dashed blue line at the trade's **SR**. It starts 30 candles before the trade, so it shows outside the boxes, and a label at its left end gives its price;
- a yellow label with the trade's **id**.

On each chart it draws only the trades of the chart's pair.

It reads the same journal as `forex-journal` (see [Columns](trading-journal.md#columns)), checks it the same way, and needs no OANDA token. These columns are also used when present:

| Column | Used for |
|---|---|
| `SR` | the SR line; without it, no line is drawn |
| `end` | where the boxes end, in the journal's time zone like `start`. When it's missing, can't be read or isn't after the start, the boxes run 20 candles of the trade's timeframe, and a warning names the trade |
| `id` | the label |

A trade with an RR but no TP gets its TP from the RR: the entry plus RR times the distance to the SL.

## Write the script

```bash
uv run forex-pine trades.csv -o trades.pine
```

**Some strategies only:** `--only` takes the trades with these labels in the journal's strategy column (`strategy` or `strat`, or the one named with `--strategy-column`), as in `forex-journal`:

```bash
uv run forex-pine trades.csv --only breakout
uv run forex-pine trades.csv --only breakout counter -o mine.pine
```

Giving `--only` more than once, as in `--only breakout --only counter`, also works.

Without `-o`, the script goes next to the journal, as `trades.pine`, or `trades_breakout.pine` with `--only breakout`. The indicator is called "Trading journal", followed by the labels given with `--only`; `--title` sets another name.

**Other options:**

| Option | Default | Meaning |
|---|---|---|
| `--timezone` | `Europe/London` (`tjournal_params.timezone`) | time zone of the journal's times. Pine needs UTC, so they're converted |
| `--sheet` | `trading_journal` | worksheet to read from an .xlsx journal |
| `--sr-candles` | `30` | candles before each trade where its SR line starts |
| `--default-candles` | `20` | candles to draw a trade over when it has no end |

The sample journal's "counter" trades, `forex-pine sample.csv --only counter`, give this script. Only its last two parts depend on the journal:

```
// each pair's trades, in functions short enough for Pine
tradesCADJPY1() =>
    drawTrade("CAD_JPY 24APR2007D", timestamp("UTC", 2007, 3, 24, 21, 0), timestamp("UTC", 2007, 4, 23, 21, 0), timestamp("UTC", 2007, 5, 13, 21, 0), 105.293, 106.04, 104.1725, 105.967)
tradesEURAUD1() =>
    drawTrade("EUR_AUD 04DEC2018D", timestamp("UTC", 2018, 11, 3, 22, 0), timestamp("UTC", 2018, 12, 3, 22, 0), timestamp("UTC", 2018, 12, 23, 22, 0), 1.54334, 1.53398, 1.55752, 1.54123)
tradesGBPAUD1() =>
    drawTrade("GBP_AUD 11OCT2018H12", timestamp("UTC", 2018, 9, 26, 20, 0), timestamp("UTC", 2018, 10, 11, 20, 0), timestamp("UTC", 2018, 10, 21, 20, 0), 1.86016, 1.87384, 1.83942, 1.87074)

// once, on the last historical bar: only the trades of the chart's pair
if barstate.islastconfirmedhistory and syminfo.ticker == "CADJPY"
    tradesCADJPY1()
if barstate.islastconfirmedhistory and syminfo.ticker == "EURAUD"
    tradesEURAUD1()
if barstate.islastconfirmedhistory and syminfo.ticker == "GBPAUD"
    tradesGBPAUD1()
```

Each pair's trades are drawn by functions of at most 20 trades, `tradesCADJPY1`, `tradesCADJPY2` and so on, each called from a block of the pair's own: TradingView rejects a block that's too long, with "The if statement is too long". Each `drawTrade` gives the trade's id, then three UTC times: where the SR line starts, the start and the end. Then come the entry, SL, TP and SR. The journal's start of 11/10/2018 21:00, UK summer time, is 20:00 UTC. The CAD/JPY trade has no TP, so it's worked out from its RR of 1.5.

## Add it to TradingView

1. Open the **Pine Editor** at the bottom of a chart, create a new indicator, and replace its contents with the script.
2. Click **Add to chart**, and save it so it's in your indicators from then on.
3. Open a chart of one of the journal's pairs and scroll back to a trade.

The indicator's settings can hide the SR lines or the ids, and change the colours.

**Updating:** Pine can't read files, so the trades are written into the script itself. When the journal changes, write the script again and paste it over the old one.

**Things to know:**
- **Matching the chart:** a trade is drawn on charts whose ticker is its pair without the underscore, e.g. `AUDUSD` for `AUD_USD`, whatever the data feed (OANDA, FX, FXCM and so on).
- **History:** TradingView loads a limited number of candles, so a trade older than the chart's history isn't drawn. Scroll back, or use a higher timeframe.
- **Limits:** a script can show at most 500 boxes, lines and labels, and each trade uses 2 of each. So up to **250 trades per pair** are shown; with more, TradingView drops the oldest, and `forex-pine` warns about the pair.

## From Python

```python
from forex.trading_journal.tradingview import PineParams, journal_to_pine

script = journal_to_pine("trades.csv", output="trades.pine", only="breakout",
                         params=PineParams(sr_candles=50))
```

`pine_script(df)` writes the script for a journal already loaded with `load_journal`. `PineParams` holds the settings: `sr_candles` (30), `default_candles` (20), `end_column` (`"end"`), `max_trades_per_pair` (250, above which it warns) and `trades_per_function` (20, the most trades drawn by one function).
