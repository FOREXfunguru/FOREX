# Trades and the trading journal

## Run a journal file

The quickest way to find out how a list of trades ended is to put them in a `.csv` (or `.xlsx`) file and run it. Each trade is replayed on the candles that followed its start: was the entry reached, and then was the SL or the TP hit first?

```csv
id,pair,timeframe,start,type,entry,SL,TP,RR,strat
GBP_AUD 11OCT2018H12,GBP_AUD,H12,2018-10-11 21:00:00,short,1.86016,1.87384,1.83942,,counter
EUR_AUD 04DEC2018D,EUR_AUD,D,2018-12-03 22:00:00,long,1.54334,1.53398,1.55752,,counter
NZD_USD 07NOV2008D,NZD_USD,D,2008-11-06 22:00:00,short,0.58175,0.61258,0.53732,,cont
CAD_JPY 24APR2007D,CAD_JPY,D,2007-04-23 22:00:00,short,105.293,106.04,,1.5,counter
```

From the command line, with your token in `TOKEN`:

```bash
uv run forex-journal trades.csv -o results.csv --by strat --timezone UTC
```
```
         trades  entered  TP  SL  timeout  open  not_entered  win_rate  profitable   pips
strat
cont          1        1   1   0        0     0            0    100.00           1  444.0
counter       3        3   2   1        0     0            0     66.67           2  275.0

Times are UTC time; prices are mid. Results written to results.csv
```

The times in this example were copied from a chart showing UTC, hence `--timezone UTC`. Journals are read in UK time by default: see [Time zones](#time-zones).

Or from Python:

```python
from forex.trading_journal.journal_runner import run_journal, summarise

results = run_journal("trades.csv", output="results.csv", timezone="UTC")
summarise(results, by="strat")
```

### Columns

| Column | Required | Notes |
|---|---|---|
| `id` | no | your name for the trade, kept as is. A trade without one gets `<pair> <YYYYMMDD>` |
| `pair` | yes, or an `id` | OANDA notation, e.g. `AUD_USD`. Without a `pair` column, or where a cell is empty, it's taken from the start of the `id`, adding the underscore if it's missing: `EURCAD 04SEP2025H8` gives `EUR_CAD` |
| `timeframe` | yes | `D` or `H<hours>`, e.g. `H4` |
| `start` | yes | in your journal's time zone: UK time unless you say otherwise (see [Time zones](#time-zones)). Any of `2019-04-17 22:00:00`, `17/04/2019 22:00:00`, `17/04/2019 22:00`, `15/04/25 19:11` (day first), or an Excel date number such as `45945.53638`. A time inside a candle is moved to that candle's open |
| `type` | yes | `long` or `short` |
| `entry`, `SL` | yes | prices |
| `TP`, `RR` | at least one | the other is calculated |
| anything else | no | kept as is, e.g. `strat`, `SR`, notes |

Empty cells and `n.a.` count as missing. Every row is checked before anything is downloaded, and all problems are reported together, by spreadsheet row, for example `row 3: SL must be below the entry for a long trade`.

Excel date numbers end up in a CSV when the date column isn't formatted as a date before exporting. They're read correctly, but formatting the column as `dd/mm/yyyy hh:mm:ss` keeps the CSV readable.

### Check a journal first

`--check` checks the journal without running it: it lists every row with a problem, downloads no prices and needs no token.

```bash
uv run forex-journal trades.csv --check
```
```
1 error and 2 warnings in 3 of 4 trades:

  row  id                   level    problem
    3  EUR_AUD 06OCT2025H8  warning  start (07/10/2025) is 1 day after the date in the id (06OCT2025)
    4  USD_CHF 10OCT2025H8  warning  end isn't a date and time, got '10/10//2025 13:00:00'
    5  AUD_USD 26AUG2025H8  error    start year 205 looks wrong, got '26/08/0205 17:45:59'
```

`row` is the row number in your spreadsheet.

- **Errors** stop a trade being run: a missing or invalid pair, timeframe, type or price; a `start` that isn't a date, has an implausible year, or doesn't exist in the journal's time zone (the hour skipped when the clocks go forward).
- **Warnings** point at dates that look wrong but don't stop a run:
  - `start` doesn't match the date written in the `id` (a daily trade starting the evening before, such as 22:00 on the 3rd for an id dated the 4th, is fine);
  - the date in the `id` isn't a valid date;
  - `start` is in the future, or when the market is closed (Friday from 23:00, Saturday, Sunday until 20:00);
  - `end`, if the journal has one, isn't a date, has an implausible year, or is before `start`. The runner doesn't use `end`;
  - in a journal that isn't in UTC, a summer `start` that's exactly when a candle opens in UTC: it was probably copied from a chart showing UTC (see [Time zones](#time-zones)).

`--check` exits with code 1 if there are errors, so it can be used in scripts. Add `-o problems.csv` to save the list (row, id, column, value, level, problem) next to your journal, and `--only` to check only some of your strategies.

A normal run checks the journal the same way first. It stops if there are errors, and prints a one-line note if there are warnings.

In Python, `check_journal("trades.csv")` returns the list as a DataFrame, and `format_problems()` prints it as above.

### Import trades from an OANDA export

OANDA's web platform can export an account's transaction history as a .csv file. `forex-oanda-import` turns it into journal rows, with no token needed:

```bash
uv run forex-oanda-import transactions.csv -o new_trades.csv --like trades.csv --strategy breakout
```

It pieces each trade together from its transactions:

| Journal column | From |
|---|---|
| `type` | the direction of the fill that opened it: Buy is long, Sell is short |
| `start`, `entry` | that fill's time and price |
| `SL`, `TP` | the stop-loss and take-profit set when it opened. A later change to them isn't used |
| `end`, `exit` | the time and price of the fill that closed it; empty while it's still open |
| `outcome` | `SL` or `TP` when its stop-loss (or trailing or guaranteed stop) or take-profit closed it; empty when you closed it yourself |
| `id` | the pair, the start's date and the timeframe, such as `USDJPY 07DEC2026H8` |
| `timeframe`, `strategy` | `--timeframe` (default `H8`) and `--strategy` (default empty), the same for every trade |

The export's times are GMT. They're written in the journal's time zone, `Europe/London` by default, or `--timezone`. Every other column, such as `SR`, is left empty for you to fill in.

**Options:**
- **`--like trades.csv`:** writes your journal's columns, in its order, and leaves out trades it already has: the same pair, starting within 5 minutes. `--keep-existing` keeps them.
- **Output:** without `-o`, the rows go next to the export, as `transactions_journal.csv`. The command never changes your journal, so you can check the new rows and then paste them into it.

**Warnings:**
- A fill that closes a trade opened before the export's first date is skipped.
- A fill that closes only part of a trade is noted. The trade's `end`, `exit` and `outcome` come from the fill that closes the rest.

For an export with a USD/JPY long that hit its stop-loss, and an EUR/CHF short still open, the command prints `wrote 2 trades to new_trades.csv (1 still open)` and writes:

```
timeframe,id,strategy,type,start,end,entry,SL,TP,SR,exit,outcome
H8,USDJPY 07DEC2026H8,,long,07/12/2026 09:15:00,08/12/2026 13:45:00,150.00000,149.00000,152.00000,,149.00000,SL
H8,EURCHF 08DEC2026H8,,short,08/12/2026 10:30:00,,0.94000,0.94500,0.93000,,,
```

In Python, `import_transactions("transactions.csv", like="trades.csv")` returns the rows as a DataFrame.

### Results

The results file is your journal, with `id` and `pair` as its first two columns, followed by your other columns and these added ones (existing columns with the same names are replaced):

| Column | Meaning |
|---|---|
| `entered` | whether the entry price was reached within `--expires` candles (4), counting from the one containing `start` |
| `entry_time` | the minute the entry was reached, in the journal's time zone (the candle's open time if OANDA has no complete minute data for it) |
| `exit_reason` | `TP`, `SL`, `timeout` (neither hit within `--max-candles`, 50), `open` (still running), `not_entered`, or `pending` (started too recently to tell) |
| `exit_price` | the TP or SL price, or the last close on `timeout` |
| `exit_time` | open time of the candle where the trade ended (the minute, if it ended in its entry candle), in the journal's time zone |
| `pips` | profit, or loss if negative |
| `divergence_calc` | `Y` or `N`: whether there was an RSI divergence at `start` on the trade's timeframe (see [RSI divergence](#rsi-divergence)) |
| `divergence_D_calc` | the same on the daily chart |
| `ic_calc` | open time of the trade's [indecision candle](#indecision-candle-ic), in the journal's time zone; empty when no candle qualifies |
| `bounces_calc` | number of [bounces off the trade's `SR`](#bounces-off-the-sr-level) in the 1000 candles before `start`: resistance bounces for a short, support bounces for a long |
| `bounces_times_calc` | their turning points, in the journal's time zone, separated by `; ` |
| `cong_start_calc` | number of candles in the [congestion window](#congestion-after-the-ic) right after the IC, where the trade's side isn't in control; 0 if fewer than 3 |
| `cong_after_start_calc` | the same, counted from the candle after the one containing `start` instead of the IC |
| `days_since_break_calc` | days since the [last clear break of the trade's `SR`](#days-since-the-level-broke): 5 daily closes in a row beyond it, above it for a short, below it for a long; 10000 if there's none in OANDA's history |
| `break_time_calc` | open time of the break's last daily candle, in the journal's time zone |
| `smma_distance_calc` | how far the [SMMA 200](#smma-at-the-start) of the closes is from the close of the last candle completed before `start`, on the trade's timeframe, in pips: positive on the TP side (above the price for a long, below it for a short), negative on the SL side |
| `trend_length_calc` | candles, on the trade's timeframe, in the [trend that brought the price to the `SR`](#the-trend-into-the-level), from its start to the first candle that reached the `SR`: a rise for a short, a fall for a long; 0 if the price was beyond the `SR` until `start` |
| `trend_start_calc` | open time of the candle it started at, its lowest low for a short or highest high for a long, in the journal's time zone |
| `retests_calc` | times the price reached the `SR` since then, each in a separate leg |
| `countertrend_calc` | `Y` or `N`: whether the trade shows the [signs of a countertrend one](#countertrend-trades): the `SR` held 150 days or more, a trend into it of 50 candles or more, and a divergence on the trade's timeframe or the daily chart |
| `pullback_trend_length_calc` | length, in candles of the trade's timeframe, of the [trend the trade goes with](#pullback-trades), a rise for a long and a fall for a short, up to the trade's start |
| `pullback_trend_start_calc` | open time of the candle it started at, its lowest low for a long or highest high for a short, in the journal's time zone |
| `retracement_calc` | the share of that trend, from its start to its top, the price gave back at the `SR`: 0.25 is a quarter |
| `trend_line_calc` | the trend's line, through two candle bodies: their open times and prices, `<time> <price>; <time> <price>` |
| `trend_line_price_calc` | where the line is at the trade's start |
| `trend_line_breaks_calc` | closes more than a quarter of an ATR beyond the line since the trend's top |
| `on_trend_line_calc` | `Y` or `N`: whether the `SR` is within 0.75 ATRs of the line at the start |
| `pullback_calc` | `Y` or `N`: whether the trade shows the [signs of a pullback one](#pullback-trades): it gave back 35% of the trend or less, broke its line with 5 closes or fewer, and there was no divergence on the trade's timeframe or the daily chart |
| `range_calc` | `Y` or `N`: whether the trade shows the [signs of a range one](#range-trades): 3 bounces or more off the `SR`, more than 35% of the trend the trade goes with given back and its line broken more than 10 times, a trend into the `SR` shorter than 50 candles, and its last break less than 365 days before |
| `reversed_calc` | for a trade that hit its SL, whether the price then [reversed and hit the TP](#reversal-after-the-sl): how far it went past the trade's swing before turning, in pips, or `False`; empty for other trades |
| `reversed_time_calc` | open time of the candle where it turned, in the journal's time zone |
| `spikes_calc` | number of [sudden moves](#sudden-moves) that started while the trade was open, on 5-minute candles: a candle at least 6 times the size of a typical one, in a move of at least 3/4 of an ATR of the trade's timeframe |
| `spike_times_calc` | each move's start, in the journal's time zone, its size in pips, and the side it went, `TP` or `SL`, with `gap` after a gap such as a weekend: `<time> <pips> <TP\|SL>[ gap]`, separated by `; ` |
| `spike_exit_calc` | `Y` or `N`: whether the SL or TP was hit during one of them; empty for other exits |

Apart from the entry minute, times are candle open times, not the exact moment the price crossed.

### Indecision candle (IC)

The **indecision candle (IC)** is the candle where the move into a trade's level stalled or turned before the trade, at the trade's support/resistance level. `find_ic` looks at the last 8 completed candles before `start`. The candidates are those that touch the HArea, the area 15 pips either side of the trade's S/R level (`sr`), if you give one. Touching the area is enough: a candle needn't reach the S/R price itself. They must also be either:

- **a doji:** a body of at most 25% of the candle's range, with long wicks; or
- **a reversal candle:** one that turns in the trade's direction, red after a green candle for a short, green after a red one for a long.

Of the candidates, the IC is the one reaching furthest towards the swing: the highest high for a short, the lowest low for a long. The candle containing `start` hasn't closed yet, so it can't be the IC. If no candle qualifies, there's no IC and `find_ic` returns `None`.

```python
from datetime import datetime

from forex.api.oanda.connect import Connect
from forex.indecision import ICParams, find_ic

clist = Connect(instrument="GBP_AUD", granularity="H12").query(
    "2018-09-20T21:00:00", "2018-10-11T21:00:00")
start = datetime(2018, 10, 11, 21)
ic = find_ic(clist.candles, start, "short", "H12", sr=1.87074, pair="GBP_AUD")
print(ic.time, ic.h, ic.colour, ic.perc_body)
print(find_ic(clist.candles, start, "short", "H12", sr=1.87074, pair="GBP_AUD",
              params=ICParams(reversals=False)))
```
```
2018-10-10 21:00:00 1.87331 red 76.13
None
```

The IC of this short is a reversal candle: a red candle reaching above the level, 1.87074, after a green one. Counting dojis only, the short has no IC: none of its candles at the level has a small body.

- **Times** are UTC, and `start` must be in UTC too.
- **`pair`** is needed with `sr`, for the pip size.
- **`ICParams`** changes the settings: `bars` (8), `max_body` (25), `sr_pips` (15) and `reversals` (`True`). The defaults pick the ICs marked by hand on eight H8 trades.
- **`Candle.indecision_c`** is a different, stricter test of shape alone: a body of at most `gparams.ic_perc` (20%) of the range.

`forex-journal` adds the IC to the results as `ic_calc`: its open time, in the journal's time zone. Your `SR` column, if the journal has one, sets the HArea; without it, only the doji and reversal checks apply. It needs no extra downloads when divergence is on. `--no-ic` (`ic=False` in Python) leaves the column out, and `run_journal(..., ic=ICParams(...))` uses other settings.

### Congestion after the IC

A **congestion window** is a stretch of candles where the trade's side isn't in control. Each candle is compared with the one before it:

- **buyers are in control** when it makes a higher high, by more than 3 pips, without a lower low, and closes up (a green candle);
- **sellers are in control** when it makes a lower low, by more than 3 pips, without a higher high, and closes down (a red candle);
- **otherwise neither is:** the candle is inside or outside the one before, only a few pips past it, or it closes against its step, like a green candle with a lower low.

`cong_start_calc` counts the candles that move sideways or against the trade, starting with the candle right after the trade's [IC](#indecision-candle-ic). The window ends when the trade's side **breaks out**: a candle where sellers (for a short) or buyers (for a long) are in control, and that closes more than 5 pips outside the range of the **bodies** of the IC and the window so far: below their lowest open or close for a short, above their highest for a long. Wicks don't count, so the range doesn't creep up (or down) along with a slow trend. A candle of the trade's side that closes inside the range, or less than 5 pips outside it, is a dip within the congestion, and counts as part of it. If the trade hits its SL or TP first, the window stops with the candle where it did: the trade is over. Windows of fewer than 3 candles don't count, and give 0. The cell is empty when the trade has no IC, or when the window is still running at the latest candle. It needs no extra downloads: the candles after the IC are those the trade is replayed on.

`cong_after_start_calc` counts the same way, but with the candle containing `start` in place of the IC: its window begins with the candle after it, and the range starts from that candle's body. So it doesn't depend on which candle is the IC, and it's only empty while the window is still running. The two can differ a lot:

- **`cong_start_calc` is 0 and `cong_after_start_calc` isn't** when the trade's side broke out soon after the IC, and the price came back to the level and went sideways before the trade;
- **`cong_start_calc` is the larger** when the congestion began at the IC and the trade's side broke out soon after the start.

Both windows can run on past `start`, so they partly describe what happened after the entry.

In Python, `in_control` and `congestion_after` in `forex.congestion` do the same on any candles:

```python
from forex.api.oanda.connect import Connect
from forex.congestion import congestion_after, in_control

clist = Connect(instrument="EUR_GBP", granularity="H8").query(
    "2026-11-11T14:00:00", "2026-11-13T14:00:00")
candles = clist.candles
print([in_control(c, p, "EUR_GBP") for p, c in zip(candles, candles[1:])])
print(congestion_after(candles, candles[0], "EUR_GBP", "short"))
```
```
[None, 'buyers', None, None, None, 'sellers']
5
```

For a short, counting from the candle of 11 November 2026 at 14:00 UTC, the next 5 candles stay within 15 pips of each other without sellers in control (in the 2nd, buyers are, against the short), until sellers break out on the 13th at 14:00.

- **The step and the breakout** are in pips, so they mean more on a quiet pair than on a volatile one: 3 pips is a quarter of an average H8 candle on EUR/GBP, but a small fraction of one on GBP/JPY.
- **`--no-cong`** (`cong=False` in Python) leaves both columns out, and `run_journal(..., cong=CongestionParams(...))` uses other settings for both. The IC is found with the same settings as `ic_calc`.

### Bounces off the S/R level

`bounces_calc` counts how many times the price was pushed back from the trade's level (`SR`) in the 1000 candles before `start`: about 1¼ years of H8, or 4 years of daily. Only bounces from the trade's side count:

- **a short counts resistance bounces:** price came up to the level from below and was pushed back down;
- **a long counts support bounces:** price came down to the level from above and bounced back up.

The level's area is `SR` ± 10 pips, and a visit to it counts as a bounce when:

1. **price comes from away:** it enters the area from the bounce side (from below, for a short), having closed more than 1 ATR beyond the area on that side, before the candle that enters it, since it was last on the other side. Price falling through the level and turning straight back isn't a bounce, nor is a candle that falls through it and closes far below;
2. **it gets away again:** a close more than **1 ATR** beyond the area, on the bounce side, within **15 candles** of its last touch of the area. The visit lasts while the price keeps coming back into the area, so a level tested for days counts once;
3. **the level holds:** a close more than **¾ ATR** beyond the far side of the area breaks the level and ends the visit. A smaller poke through it is part of the visit;
4. **it stays away:** for the next **5 candles**, no close is back inside the area. Wicks may poke in.

The ATR is the average range (high − low) of the 14 candles before the visit, in the same timeframe, so the rules mean the same on every pair. `bounces_times_calc` gives each bounce's turning point: the visit's highest candle for resistance, or lowest for support.

Bounces are counted on each trade's own timeframe; `--bounces-timeframe D` (`bounces_timeframe="D"` in Python) counts them on another one. The cells are empty when the trade has no `SR`. `--no-bounces` (`bounces=False`) leaves the columns out, and `run_journal(..., bounces=BounceParams(...))` uses other settings. The candles come in the same bulk downloads as the rest.

In Python, `find_bounces` in `forex.bounces` counts the bounces in any candles you give it:

```python
from forex.api.oanda.connect import Connect
from forex.bounces import find_bounces

clist = Connect(instrument="EUR_AUD", granularity="D").query(
    "2015-01-01T22:00:00", "2018-12-02T22:00:00")
for b in find_bounces(clist.candles, 1.54123, "long", "EUR_AUD"):
    print(b.turning_point.time, b.turning_point.l, b.away.time, b.away.c)
```
```
2015-10-11 21:00:00 1.53984 2015-10-12 21:00:00 1.57058
2016-01-07 22:00:00 1.5366 2016-01-07 22:00:00 1.57149
2016-01-28 22:00:00 1.52508 2016-02-04 22:00:00 1.57878
```

Three support bounces off 1.54123 before the long of December 2018. Each `Bounce` also has its `first_touch` candle, and the `atr` it was judged with.

### Days since the level broke

`days_since_break_calc` tells how long the trade's level (`SR`) has held: the days since the price last broke it clearly. A short sells at resistance, which breaks when the price closes above it; a long buys at support, which breaks when the price closes below it.

The level's area is `SR` ± 10 pips, and a break is clear when **5 of 6 daily closes in a row** are beyond the far side of the area (above it, for a short). One close back on the trade's side doesn't end a break, but two in a row do. The price closing beyond it for up to 4 days and coming back to test the level again, a false break, or wicks through it, don't count. The days run from the open of the break's last candle, the last close beyond the area, to `start`, and `break_time_calc` gives that open time. If the price is still beyond the level when the trade starts, that's the last completed candle.

The break is looked for on daily closes (mid prices), back to the start of OANDA's history: May 2002 for the major pairs, mid-2004 for most others. If there's none, the price hasn't closed clearly beyond the level since then, and `days_since_break_calc` is **10000**, with `break_time_calc` empty.

The defaults agree with 109 of 149 trades whose "days since price broke" was measured by hand, to within 5 days or 10% (counting 10000 and more as no break), against 108 if the 5 closes had to be in a row. Allowing one close back catches breaks such as the April 2025 tariff crash, when the price bounced back above a support for one day between closes far below it. Of the other 40, 13 were marked as never broken, though the price had closed clearly beyond the level before, 11 to 18 years before for half of them. In the rest, one count took in a break that the other passed over, or the two differ by a little more than 10%. 3 or 4 closes in a row agree with about as many, but count false breaks that the trades' retests show weren't breaks.

The cells are empty when the trade has no `SR`. `--breaks-timeframe H8` (`breaks_timeframe="H8"` in Python) looks for breaks on another timeframe, still counting the days. `--no-breaks` (`breaks=False`) leaves the columns out, and `run_journal(..., breaks=BreakParams(...))` uses other settings. The daily candles come in the same bulk downloads as the rest, one or two more requests per pair.

In Python, `find_last_break` in `forex.breaks` finds the break in any candles you give it:

```python
from forex.api.oanda.connect import Connect
from forex.breaks import find_last_break

clist = Connect(instrument="GBP_AUD", granularity="D").query(
    "2010-01-01T22:00:00", "2018-10-10T21:00:00")
b = find_last_break(clist.candles, 1.87074, "short", "GBP_AUD")
print(b.first.time, b.first.c)
print(b.last.time, b.last.c)
```
```
2016-04-24 21:00:00 1.87721
2016-06-22 21:00:00 1.95307
```

Before the short of October 2018, GBP/AUD last closed above 1.87074 from April 2016 to the day of the Brexit vote, the daily candle that opened on 22 June 2016 at 21:00 UTC. It returns `None` when there's no break in the candles. Times are UTC.

### SMMA at the start

`smma_distance_calc` measures the smoothed moving average (SMMA) of the closes with length 200, as TradingView's Smoothed Moving Average (`ta.rma`) gives it: the plain average of the first 200 closes, then for each candle after them

```
SMMA = (previous SMMA × 199 + close) / 200
```

It's taken at the last candle completed before `start`, on the trade's own timeframe, and `smma_distance_calc` is how far it is from that candle's close, in pips:

- **positive:** the SMMA is on the TP side, above the price for a long or below it for a short: the price moves towards it if the trade works;
- **negative:** it's on the SL side, behind the trade.

The SMMA depends a little on the candle it starts from, less and less as candles go by, so it's calculated from the **2000 candles** before `start`: by then it has forgotten more than 99.98% of its starting point, and matches the one on a chart with more history. When OANDA has fewer, as in its first years, it uses those it has; with fewer than 200, the cell is empty. The closes are mid prices.

On the two journals with SMA comments, trades tagged `support_sma` had the SMMA a median 25 pips away, 90% of them on the SL side, and `sma_hit_the_candle` a median 13 pips; the trades with no SMA tag, 164 pips.

`--smma-timeframe D` (`smma_timeframe="D"` in Python) takes the SMMA on another timeframe. `--no-smma` (`smma=False`) leaves the column out, and `run_journal(..., smma=SMMAParams(...))` uses other settings. The candles come in the same bulk downloads as the rest.

The SMMA itself isn't in the results. In Python, `smma` in `forex.smma` calculates the SMMA of any list of numbers, and `smma_distance` both the SMMA and its distance from a trade:

```python
from forex.api.oanda.connect import Connect
from forex.smma import smma_distance

clist = Connect(instrument="GBP_AUD", granularity="H12").query(
    "2015-06-01T21:00:00", "2018-10-11T09:00:00")
d = smma_distance(clist.candles, "short", "GBP_AUD")
print(round(d.smma, 5), d.price, d.pips)
```
```
1.77991 1.85793 780.2
```

For the short of 11 October 2018, after GBP/AUD's rally, the SMMA was 780 pips below the price: on the short's TP side. These 1744 candles give 0.2 pips more than the 2000 that `forex-journal` uses.

### The trend into the level

`trend_length_calc` is the length, in candles of the trade's timeframe, of the trend that brought the price to the trade's level: the rise to the resistance for a short, the fall to the support for a long. `trend_start_calc` is when it started, and `retests_calc` how many times the price reached the level since then. For a short (a long is the mirror image):

1. **swings:** a swing low is a low the price then rose at least **4 ATRs** from, and a swing high one it then fell 4 ATRs from. Smaller moves are part of the leg they're in. The ATR is the average range (high − low) of the last 100 candles, so this means the same on quiet and volatile pairs;
2. **walking back** from `start` through the swing lows, a low isn't where the trend started if:
   - the price went lower after it;
   - the price had reached the level before falling to it: that low is a pullback between tests of the level, and the trend began before the first test. That's so if the price reached the level since the swing low before it, or if it had come up to the level from a lower low and the low gave back no more than **38.2%** of that rise;
   - it's a **retrace**: it gave back no more than **61.8%** of the rise from the swing low before it, and the trend went on after it;
3. the trend's start is the first low that is none of these: the lowest point before the price rose to the level;
4. **a range at the start:** if the price then went sideways under a high it touched at least **twice** before rising through it, the trend starts where it left the range: at the lowest low between the last touch and the first close more than **a quarter of an ATR** above that high. The touches are swing highs of **2 ATRs** within **1 ATR** of the first one, and the range has to last at least **45 candles** from the start. If the price makes a high further above the first one before the range, the trend had already made progress: there's no range at its start. Nor is there one if the range was a pullback in a **rising channel**: the range's top and at least 2 later swing highs, one of them after the close that left the range, lie within **a quarter of an ATR** of a line that rose more than 1 ATR from the top to that close, and the price stayed between that line and a parallel one through the trend's start, closing no more than a quarter of an ATR outside them. If the price fell out of the channel, the trend started again where it left the range;
5. the trend's length runs from its start to the **first candle that reached the level**, both counted. The time the price then spent testing the level, its pullbacks and retests, isn't part of the trend. If it never reached the level, the length runs to the last candle before `start`.

The level is reached when the price gets within **a quarter of an ATR** of `SR`. On the H8 trades of two journals, that's a median of 9 pips, from 1.6 for ZAR/JPY and 4 for USD/THB to over 20 for GBP/JPY and CHF/JPY: a width in pips would be too wide on some pairs and too narrow on others. The walk never goes back past the [last clear break of the level](#days-since-the-level-broke): the price can't have started rising to a resistance while it was above it. When the price was beyond the level until the trade, `trend_length_calc` is 0. Without a break, it goes back up to 3000 candles.

Hand-picked trend starts vary a lot, so the length doesn't often match one measured by hand: on 150 countertrend trades, 46 agree to within 5 candles or 10%, against 35 if every pullback of 4 ATRs started the trend again. Swings of 5 ATRs would make 48 agree, but would make `countertrend_calc` less accurate. Without the channel check, the range rule would make 44 agree, against 45 without the rule, and with the check the start is where it was picked by hand on the trades where the price ranged first. The length does separate the setups: the median is 71 candles for countertrend trades, 10 for pullbacks and 25 for ranges. `retests_calc` matches 70 of 150 hand counts.

The 38.2% for a pullback after a rise from a lower low was chosen on both journals. Without that check, 47 lengths agree, but on the 27 trades whose length it changes and that have a hand length, it moves 20 closer to the hand length and 7 further away. It also finds 7 more countertrend trades at the same accuracy. With no limit on the give-back, it moves as many away as closer, some by over a thousand candles, when the price fell back far below the level for months after an old test.

`--no-trend` (`trend=False` in Python) leaves the columns out, and `run_journal(..., trend=TrendParams(...))` uses other settings. The candles come in the same bulk downloads as the rest, one or two more requests per pair and timeframe.

In Python, `find_trend` in `forex.trend` finds the trend in any candles you give it:

```python
from forex.api.oanda.connect import Connect
from forex.trend import find_trend

clist = Connect(instrument="GBP_AUD", granularity="H12").query(
    "2018-06-01T21:00:00", "2018-10-11T09:00:00")
t = find_trend(clist.candles, 1.87074, "short")
print(t.start.time, t.start.l, t.length, t.retests)
```
```
2018-08-08 21:00:00 1.72834 90 1
```

Before the short of 11 October 2018, GBP/AUD rose from 1.72834 to the resistance in 90 H12 candles, first reaching it in the candle that opened on 10 October at 09:00 UTC. On the way it dipped from 1.84003 to 1.79362 in September, giving back 42% of the rise: a retrace, not a new start. `since=` gives the index of the first candle the trend can start at, such as the first after a break. Times are UTC.

### Countertrend trades

`countertrend_calc` is `Y` when the trade shows three signs that the trend into its level is ending:

1. **the level has held a long time:** `days_since_break_calc` is **150 days** or more;
2. **the trend into it is long:** `trend_length_calc` is **50 candles** or more;
3. **a divergence:** `divergence_calc` or `divergence_D_calc` is `Y`.

The defaults favour being right over finding every countertrend trade. They were chosen on one journal whose setups were labelled by hand, and checked on another:

| Journal | Countertrend trades found | `Y` that are countertrend |
|---|---|---|
| chosen on (212 trades) | 54 of 82 | 89% |
| checked on (176 trades) | 40 of 68 | 91% |

Without the trend length, the rule finds 61 and 47, right 79% and 84% of the time: the length mostly weeds out ranges. All the trades it marks `Y` wrongly were labelled ranges, none pullbacks.

The cell is empty when the trade has no `SR`, or when neither divergence was `Y` and one couldn't be told. It needs the breaks, trend and divergence columns: without one of them it's left out, with a warning. `--no-countertrend` (`countertrend=False` in Python) leaves it out, and `run_journal(..., countertrend=CountertrendParams(...))` uses other settings, such as `min_days=300` to be right more often and find fewer, or `divergence=False`.

### Pullback trades

A pullback trade goes with the trend: a long buys at support after a rise pulled back to it, a short sells at resistance after a fall bounced up to it. The pullback columns measure that trend and its line, for a long (a short is the mirror image):

1. **the trend:** its start is found as for [the trend into the level](#the-trend-into-the-level), walking back through the swing lows of 4 ATRs, retraces skipped, and moved to where the price left a range at its start, if there was one. The rule on tests of the level doesn't apply, and the walk can go back past the level's last break. `pullback_trend_length_calc` runs from that start to the trade's start;
2. **its top:** the highest high after the start's candle. The start's own high doesn't count: a candle's prices don't tell whether its high came before or after its low. When the price spiked down to the start in one candle, as after news, its high came first, and the rise hadn't begun;
3. **the retracement:** `retracement_calc` is the share of the rise, from the start's low to the top's high, that the price gives back down to the `SR`;
4. **the trend line:** it goes through the bottoms of the candle bodies, the lower of their open and close. Stretched under the bodies from the start to the top like a rubber band, a line rests on a few of them and runs straight in between: no body is below any of its pieces. The trend line is the longest rising piece, the line the price kept to the longest. `trend_line_calc` gives the two bodies it goes through, and `trend_line_price_calc` where it is at the trade's start. `forex-pine` draws it on TradingView for the trades `pullback_calc` marks `Y` (see [Pullback trend lines](tradingview.md#pullback-trend-lines));
5. **its breaks:** `trend_line_breaks_calc` counts the closes more than **a quarter of an ATR** below the line after the top. They're candles, not breaks: a break that lasts 6 candles counts 6;
6. **on the line:** `on_trend_line_calc` is `Y` when the `SR` is within **0.75 ATRs** of the line at the trade's start.

`pullback_calc` is `Y` when the trade shows three signs of a pullback:

1. **a shallow pullback:** `retracement_calc` is **0.35** or less. On two journals whose setups were labelled by hand, pullbacks gave back a median of 32% of their trend, against 68% for ranges and 83% for countertrend trades;
2. **the trend line held:** `trend_line_breaks_calc` is **5** or less;
3. **no divergence:** neither `divergence_calc` nor `divergence_D_calc` is `Y`, a sign that the trend is ending.

The defaults favour being right over finding every pullback:

| Journal | Pullbacks found | `Y` that are pullbacks |
|---|---|---|
| 212 trades | 23 of 56 | 92% |
| 176 trades | 22 of 45 | 96% |

Without the line rule, it finds 32 and 26, right 89% and 76% of the time; without the divergence rule, 27 and 24, right 84% and 96%. The trades it marks `Y` wrongly were labelled ranges, and one a countertrend trade. On the hand-labelled pullbacks, `on_trend_line_calc` agrees with a hand note of whether the trade was entered on the trend line for 69% of them: 19 of the 22 it marks `Y` were, but it finds only 19 of the 45. Its line isn't always the one drawn by hand: when the price breaks a steep line and goes on, a trader may draw a flatter one from the same start through the new low. `pullback_trend_length_calc` agrees with the trend length measured by hand, to within 5 candles or 10%, on 32 of 94 pullbacks.

The cells are empty when the trade has no `SR`, and the line's when the bodies from the start to the top have no rising line. `pullback_calc` is also empty when neither divergence was `Y` and one couldn't be told, and it needs the divergence columns: without them it's left out, with a warning. `--no-pullback` (`pullback=False` in Python) leaves the columns out, and `run_journal(..., pullback=PullbackParams(...))` uses other settings, such as `max_breaks=0` or `no_divergence=False`; the trend's start uses the settings of `trend`. The candles are the ones the trend into the level uses, so with its columns on there are no more requests.

### Range trades

`range_calc` is `Y` when the trade's level has turned the price back several times, and the trade shows the signs of neither a pullback nor a countertrend one. For a long (a short is the mirror image):

1. **bounces:** `bounces_calc` is **3** or more;
2. **the rise before it has ended:** the price gave back more than **35%** of the trend the trade goes with (`retracement_calc`), and either closed below its trend line more than **10** times since its top (`trend_line_breaks_calc`), or gave back at least **95%** of it. A [pullback](#pullback-trades) gives back less and holds its line. When the price falls straight back to the level, there's no time for many closes below the line, but giving back nearly the whole rise ends it as well;
3. **a short fall into the level:** `trend_length_calc` is less than **50** candles. A [countertrend](#countertrend-trades) trade's trend is longer;
4. **the level is fairly new:** `days_since_break_calc` is less than **365**. Countertrend trades' levels have mostly held for longer.

The defaults favour being right over finding every range trade. They were chosen on one journal whose setups were labelled by hand, and checked on another:

| Journal | Range trades found | `Y` that are ranges |
|---|---|---|
| chosen on (212 trades) | 31 of 63 | 76% |
| checked on (176 trades) | 22 of 55 | 73% |

The 95% give-back was chosen on both journals. With the line breaks alone, it finds 28 and 21, right 74% and 75% of the time.

Most of the trades it marks `Y` wrongly, 11 of 18, were labelled countertrend trades with a short trend into the level. It never marks `Y` a trade that `pullback_calc` or `countertrend_calc` marks `Y`. With fewer signs it's right less often: without the line breaks, it finds 39 and 28, right 64% and 62% of the time; without the trend into the level, 32 and 30, right 60% and 57%.

A divergence isn't one of the signs: one was found at the start of 46 of the 118 range trades. Requiring none finds 17 and 18, right 77% and 69% of the time.

The cell is empty when the trade has no `SR`, and `N` when the trend the trade goes with has no line, unless the price gave back 95% of it. It needs the bounces, breaks, trend and pullback columns: without one of them it's left out, with a warning, and `--no-bounces`, `--no-breaks`, `--no-trend` and `--no-pullback` leave it out too. `--no-range` (`range_setup=False` in Python) leaves it out, and `run_journal(..., range_setup=RangeParams(...))` uses other settings, such as `min_bounces=4`, or `no_divergence=True`, which needs the divergence columns.

### Reversal after the SL

`reversed_calc` tells, for a trade that hit its SL, whether the price then turned back and hit the TP: the losing trade was right about the move, but its SL was too tight. For a short (a long is the mirror image):

1. **the trade's swing** is the highest high of the **5 candles** that closed before `start`: the swing the trade was placed against;
2. **the reversal swing** is the highest high from the candle where the SL was hit to the one before the TP was hit;
3. the trade **reversed** if the TP was hit within **60 candles** of the SL (4 weeks of H8), and the reversal swing is at most **2 SL distances** (entry to SL) above the trade's swing. Further than that, the price went on to a different move.

`reversed_calc` is then how far the reversal swing went past the trade's swing, in pips, and `reversed_time_calc` when. Otherwise `reversed_calc` is `False`. The swings are wicks, on mid prices; with `--prices bidask`, the TP is checked on the price it fills on. A swing that turned before reaching the trade's swing gives negative pips.

Only trades whose replay ended at the SL get a value. One that hits its SL after `--max-candles` (50) is a `timeout`; a larger `--max-candles` includes it. With a strategy that moves the SL, the SL hit is where the moved SL was hit. The cells are empty while it can't be told yet: the SL was hit less than 60 candles ago, and the TP hasn't been hit. A trade with an `RR` and no `TP` gets its TP from the RR.

`--no-reversal` (`reversal=False` in Python) leaves the columns out, and `run_journal(..., reversal=ReversalParams(...))` uses other settings. The defaults agree with 113 of 137 losing trades marked by hand as reversed or not, measured when `--max-candles` was 30. The candles after the SL come in one more download per pair, for the trades that hit their SL.

In Python, `find_reversal` in `forex.reversal` takes the candles and the time of the SL hit:

```python
from datetime import datetime

from forex.api.oanda.connect import Connect
from forex.reversal import find_reversal

clist = Connect(instrument="EUR_USD", granularity="H8").query(
    "2024-01-15T22:00:00", "2024-03-15T21:00:00")
r = find_reversal(clist.candles, datetime(2024, 1, 18, 23), "short",
                  1.08746, 1.09118, 1.08188, datetime(2024, 1, 23, 6),
                  "EUR_USD", "H8")
print(r.swing.time, r.swing.h)
print(r.turning_point.time, r.turning_point.h, r.pips)
print(r.tp_hit.time)
```
```
2024-01-18 06:00:00 1.09068
2024-01-24 14:00:00 1.09324 25.6
2024-01-26 06:00:00
```

A short at 1.08746 with its SL at 1.09118, hit on 23 January: the price turned on the 24th, 25.6 pips above the trade's swing, and hit the TP at 1.08188 two days later. It returns `False` when the trade didn't reverse, and `None` when it can't be told yet. Times are UTC.

### Sudden moves

`spikes_calc` counts the sudden price moves while a trade was open, such as those right after a news release, and `spike_times_calc` lists them. They're looked for on 5-minute candles, from the one the entry was reached in to the one the SL or TP was hit in:

1. **a sudden candle** has a range at least **6 times** the typical one: the median of the **288** candles before it, a day of 5-minute candles. The range runs from the previous close when the price jumped, so a gap counts;
2. **a move** starts at a sudden candle and goes on through the candles of at least **4 times** the typical one that follow, fewer than **3** candles apart, for an hour at most (**12** candles). It runs from the close before its first candle to its highest high and lowest low, and is measured to its end even when the trade ended during it;
3. the move counts if it covers at least **3/4 of an ATR** of the trade's timeframe: the mean range of the **14** candles before `start`. A jump on a quiet night that is sudden on 5-minute candles but small next to the trade's candles doesn't count.

Each move in `spike_times_calc` gives the open time of its first candle, its size in pips and the side it went furthest from the close before it: towards the trade's `TP` or its `SL`. `gap` marks a move whose first candle opened more than **60 minutes** after the one before, as at the weekly open. Only moves that start while the trade is open count. `spike_exit_calc` is `Y` when the SL or TP was hit during a move: from its first candle to its last.

A trade that timed out is followed to the end of the last candle replayed, and one still open up to now: its last move may not be over yet. The cells are empty when the trade wasn't entered, or OANDA has no 5-minute candles for it. With `--prices bidask` the moves are measured on mid prices, and the SL or TP hit on the price it fills on.

On 384 trades of two journals, the defaults find 345 moves, in 187 trades. 64% of those that aren't gaps start on the hour or half hour, when most news is released, against 17% of all 5-minute candles. Of the 145 that a calendar of high-impact releases covers, 59 started within 5 minutes of a release for one of the pair's currencies, against 15 at the same time a week later. Letting moves go on through candles of 3 times the typical one finds more moves, but fewer at a release: 37%, against 41%. 19 of 216 SL hits and 16 of 141 TP hits came during a move. The columns don't tell what caused a move.

`--no-spikes` (`spikes=False` in Python) leaves the columns out, and `run_journal(..., spikes=SpikeParams(...))` uses other settings, such as `continue_ratio=6`, for moves of sudden candles only. The 5-minute candles come in one more download per trade.

In Python, `find_spikes` in `forex.spikes` takes the short candles, the time to look from, the ATR and the pair, and `end=`, the open time of the last candle a move can start at:

```python
from datetime import datetime

from forex.api.oanda.connect import Connect
from forex.spikes import find_spikes

# the ATR: the mean range of the 14 daily candles before the start
daily = Connect(instrument="EUR_AUD", granularity="D").query(
    "2018-11-13T22:00:00", "2018-12-02T22:00:00")
atr = sum(c.h - c.l for c in daily.candles[-14:]) / 14
# 5-minute candles: a day before the start, for the normal size of a candle
m5 = Connect(instrument="EUR_AUD", granularity="M5").query(
    "2018-12-02T22:00:00", "2018-12-05T06:00:00")
for s in find_spikes(m5.candles, datetime(2018, 12, 3, 22), atr, "EUR_AUD"):
    print(s.start.time, s.end.time, s.pips, "up" if s.up else "down")
```
```
2018-12-05 00:30:00 2018-12-05 00:35:00 105.2 up
```

A daily long on EUR/AUD from 3 December 2018, with an ATR of 101 pips: at 00:30 UTC on the 5th, Australia's GDP came out below forecast, and the pair rose 105 pips in 10 minutes. Each move is a `Spike`, with its first and last sudden candles (`start`, `end`), `pips`, `up` and `gap`. Times are UTC.

### RSI divergence

`divergence_calc` and `divergence_D_calc` say whether there was a regular RSI divergence when the trade started: on the trade's own timeframe, and on the daily chart. The `_calc` suffix keeps them apart from divergence columns you fill in by hand. A cell is empty when OANDA has too few candles before `start` to tell.

- **Bearish, for a short:** price makes a higher high while the RSI (14 periods, on closes) makes a lower high. **Bullish, for a long:** price makes a lower low while the RSI makes a higher low.
- **The current swing** is the highest high (short) or lowest low (long) of the last 8 completed candles before `start`. The candle containing `start` hasn't closed, so it isn't used: nothing from after the entry is.
- **The previous swing** is a swing high (low) in the 150 candles before `start`, at least 5 candles before the current one, with the RSI overbought, 70 or more, for a short (oversold, 30 or less, for a long). A swing high is a candle higher than the 2 candles on each side. If several qualify, it's the one with the most extreme RSI.
- **Near double tops and bottoms count:** the current swing may fall short of the previous one by up to 20 pips on H8 (and timeframes other than D) and 40 pips on D.
- **A swing's RSI** is the most extreme within one candle either side, since the RSI can peak a candle before or after the price.

These settings agreed best with hand-made labels on 88 H8 trades: 77 of 88 on H8 and 78 of 87 on daily. `DivergenceParams` changes them (see [Configuration](configuration.md#divergenceparams-rsi-divergence)).

To see the two swings, for example to check a trade on a chart, call `detect_divergence` on candles with their RSI. They need to start at least 400 candles before the trade: the lookback, plus 250 for the RSI to settle.

```python
from datetime import datetime

from forex.api.oanda.connect import Connect
from forex.divergence import detect_divergence

clist = Connect(instrument="GBP_AUD", granularity="H12").query(
    "2017-11-01T00:00:00", "2018-10-11T21:00:00")
clist.calc_rsi()
result = detect_divergence(clist.candles, datetime(2018, 10, 11, 21), "short",
                           "GBP_AUD", "H12")
print(result.divergence, result.reason)
print(result.previous)
print(result.current)
```
```
True divergence
Swing(time=datetime.datetime(2018, 9, 11, 9, 0), price=1.83772, rsi=77.27)
Swing(time=datetime.datetime(2018, 10, 10, 21, 0), price=1.87331, rsi=72.3)
```

The high of 10 October (1.87331) is above that of 11 September (1.83772), while the RSI is lower (72.3 against 77.27). Times are UTC, and `start` must be in UTC too.

Divergence needs about 800 candles before each start, on the trade's timeframe and on D. They're downloaded in bulk with the rest, which adds one request per pair for trades that aren't daily. `--no-divergence` (`divergence=False` in Python) leaves the columns out and skips those downloads.

### Time zones

OANDA's candles are in UTC. Journal times are read in **UK time** (`Europe/London`) by default, and converted to UTC before they're matched with candles:

- **BST and GMT are handled automatically.** In summer, 13:30 in the journal is 12:30 UTC; in winter it's 13:30 UTC.
- **Result times are given back in the journal's time zone:** `entry_time` and `exit_time` are in UK time, like your `start`. The command line prints which time zone it used.
- **For a journal written in UTC,** run it with `--timezone UTC` (`timezone="UTC"` in Python). Any other IANA name works too, such as `Europe/Madrid`.
- **To change the default** for all journals, set `tjournal_params.timezone` (see [Configuration](configuration.md)).

**Clock changes.** A time in the hour skipped when the clocks go forward (late March) doesn't exist, so `--check` reports it as an error. A time in the hour repeated when they go back (late October) is read as its first occurrence. Both fall early on a Sunday, when the market is closed.

**Times copied from a chart.** If your journal is in UK time but a `start` was copied from a chart showing UTC, it's an hour out in summer. `--check` warns when a summer `start` is exactly when a candle opens in UTC (for example 21:00 or 05:00 for H8 in August), since that's what a time copied from the chart looks like. For timeframes under 4 hours this isn't reported, because candles open every hour or two.

When the candles open: OANDA aligns candles to 17:00 New York time. In UTC, H8 candles therefore open at 21:00, 05:00 and 13:00 from mid-March to early November, and at 22:00, 06:00 and 14:00 the rest of the year.

How trades are replayed:

- **Only candles from the entry onwards count.** A TP or SL touched before the entry was reached is ignored.
- **The entry candle is checked minute by minute.** The entry fills at the first 1-minute candle that reaches it. That can be a few minutes before `start`, since journals often record a trade just after it filled. An SL or TP touched earlier in that candle, before the fill, doesn't count. For example, an H8 trade started at 18:34 in the 14:00 candle isn't stopped out by a dip at 14:05. This costs one extra API request per trade. OANDA's oldest minute data has gaps (in 2008, for example, each day's minutes start at 03:00 UTC). When a candle's minutes don't reach its own low and high, they aren't trusted, and the whole candle is used instead.
- **When one candle touches both the SL and the TP**, smaller candles are checked to see which came first (`H1` for daily and H8 trades, `M15` for `H4`). If a smaller candle touches both too, the SL is assumed to have come first.
- **`--strategy`** chooses how the SL is managed while the trade is open: `fixed` (the default) never moves it; `unaware`, `aware`, `breakeven`, `tracking` and `trackingaware` are the [trade-management strategies](#trade-management-strategies) below. It isn't your journal's own strategy column: to pick trades by that, use `--only`.

### Mid or bid/ask prices

By default, trades are replayed on OANDA's **mid** prices, halfway between bid and ask. With `--prices bidask` (`prices="bidask"` in Python), each level is checked on the price an order actually fills on:

| | Entry fills when | SL and TP are hit when |
|---|---|---|
| long | the **ask** reaches it | the **bid** reaches them |
| short | the **bid** reaches it | the **ask** reaches them |

Bid/ask matters most for pairs with wide spreads, such as ZAR/JPY or USD/THB, and around the daily rollover (about 21:00–22:00 UTC), when spreads widen. With mid prices, an entry or SL that only the bid or ask reached is missed, and a TP that only the mid reached is counted.

Some details:

- **Timeouts** close on the same side: a long at the bid, a short at the ask.
- **Trade management** (the strategies that move the SL) still uses mid prices.
- **Downloads** include mid, bid and ask; the number of requests stays the same.
- **The command line** reports which prices it used, as in "prices are bid/ask".

### Analyse some strategies

To run only the trades of some of your strategies, give their labels with `--only`:

```bash
uv run forex-journal trades.csv --only counter
uv run forex-journal trades.csv --only counter breakout
```

```python
results = run_journal("trades.csv", only="counter")
results = run_journal("trades.csv", only=["counter", "breakout"])
```

- **The labels** are looked up in the `strategy` column, or `strat` if there's no `strategy` column. Use `--strategy-column NAME` (`strategy_column=` in Python) for another column.
- **Put them after the journal's file name,** or end them with another option: in `forex-journal --only counter trades.csv`, `trades.csv` would be taken as a label. Giving `--only` more than once, as in `--only counter --only breakout`, also works.
- **Matching ignores case and surrounding spaces,** so `--only breakout` also selects `Breakout` and ` BREAKOUT `.
- **Only the selected trades are checked.** Problems in other strategies' rows don't stop the run, and any reported problem still gives its row number in your file.
- **A label with no trades** is an error, so a mistyped one isn't silently left out. It's reported together with the labels the column does have.

The results file and the summary then contain just those trades.

### Fewer API calls

Candles are downloaded in bulk and kept in memory: trades on the same pair and timeframe that are close in time share one download. The 4-trade journal above takes 16 requests with `--strategy fixed`: one per pair and timeframe, including the daily candles for the H12 trade's divergence and for each trade's breaks, and one more for each of two that need two downloads; one per trade for the minute candles of its entry candle, and one for its 5-minute candles, to find sudden moves; and one for the candles after the SL of the trade that hit it, to tell whether it reversed. It takes 21 with a strategy that also needs H8 candles, where two trades hit their SL, and 12 and 17 with `--no-spikes`. Replaying the same trades with `TradeJournal` takes 49 requests.

Before the trades are run, the bulk downloads are made up to `apiparams.max_workers` (4) at a time (see [API settings](configuration.md#api-settings)). Set it to 1 to make them one after the other; the results are the same either way.

To avoid downloads altogether, give `run_journal` a `CandleFetcher` that already holds your candles:

```python
from forex.candle import CandleList
from forex.trading_journal.journal_runner import CandleFetcher, run_journal

fetcher = CandleFetcher()
fetcher.add(CandleList.pickle_load("audusd_daily.pckl"))
results = run_journal("trades.csv", fetcher=fetcher)
```

## Define a trade

A trade needs its start, pair, timeframe, direction and prices. You also need the candles to replay it on:
- `clist`: candles in the trade's own timeframe;
- `clist_tm`: candles in the trade-management timeframe (`H8` by default).

```python
from forex.api.oanda.connect import Connect
from forex.trading_journal.open_trade import UnawareTrade

daily = Connect("AUD_USD", "D").query("2018-01-01T22:00:00", "2019-12-31T22:00:00")
h8 = Connect("AUD_USD", "H8").query("2019-01-01T22:00:00", "2019-12-31T22:00:00")

trade = UnawareTrade(start="2019-07-17 22:00:00", pair="AUD_USD", timeframe="D",
                     type="long", SR=0.69976, entry=0.70524, SL=0.69114, RR=1.5,
                     clist=daily, clist_tm=h8, connect=False)
trade.TP.price     # 0.7264: calculated from RR
```

The arguments:

- **`type`:** `"long"` or `"short"`.
- **`SR`:** the support/resistance price the trade is based on.
- **`TP` or `RR`:** give one or both. If you give only one, the other is calculated; with neither, construction raises `ValueError`.
- **`entry`, `SL` and `TP`:** stored as `HArea` objects, so read the prices as `trade.entry.price`, `trade.SL.price` and `trade.TP.price`.
- **`init_clist=True`:** fetches `clist` and `clist_tm` from the API for you, in place of passing them.
- **`connect`:** `True` by default. While `run()` replays the trade, it then uses the API for candles missing from `clist`, and to find a more exact exit time on smaller candles (`trade_params.granularity`, `H2` by default). With `False`, `run()` uses only the candles you passed. `initialise()` has its own `connect` argument, also `True` by default, which looks up the exact entry time. Pass `initialise(connect=False)` to stay fully offline.

## Run a trade

```python
trade.initialise()     # was the entry price reached?
trade.entered          # True
trade.entry_time       # '2019-07-18T17:00:00'

trade.run()            # replay until the SL or TP is hit
trade.outcome          # 'failure'
trade.pips             # -24.0
trade.end              # datetime(2019, 7, 22, 21, 0)
```

What each step does:

- **`initialise(expires=2)`** checks whether the price reaches the entry within `expires` candles of `start`. If it doesn't, `entered` is `False` and the trade stops there.
- **`run()`** steps through the candles after entry. On each one it applies the trade-management strategy and checks whether the SL or TP was hit.
- **When nothing is hit** within `trade_management_params.numperiods` candles (50), `outcome` is `"n.a."`.
- **When the trade reaches today's date** before finishing, `outcome` is `"future"`.

### Outcome and pips

`outcome` says which level ended the trade: `"success"` for the TP and `"failure"` for the SL. **It doesn't say whether the trade made money.** Trade management can move the SL into profit, so a `"failure"` can have positive `pips`. Use `pips` for the result: the profit, or the loss if negative, from entry to exit.

## Trade-management strategies

Each strategy is a subclass of `OpenTrade`. They differ only in how they move the SL while the trade is open.

The shared mechanism works on candles in `trade_management_params.clisttm_tf` (H8 by default):

1. The strategy collects the most recent `candle_number` candles (3 by default).
2. When it has three, it proposes a new SL just beyond them: 10 pips below the lowest low for a `long` trade, or 10 pips above the highest high for a `short` one.
3. It moves the SL to the proposed level if that tightens it. The SL never moves away from the price.
4. The collected candles are cleared (`preceding_clist_strat="wipe"`), or the oldest one is dropped (`"queue"`).

| Class | When the SL is moved |
|---|---|
| `FixedTrade` | never: the first of the SL and TP to be hit decides |
| `UnawareTrade` | when the 3 candles are moving against the trade, whether the trade is in profit or not |
| `AwareTrade` | as `UnawareTrade`, but candles are only collected while the trade is in profit |
| `BreakEvenTrade` | first, once the price is `number_of_pips` (20) in profit, the SL moves to `number_of_pips − 10` pips past the entry; then as `UnawareTrade` |
| `TrackingTrade` | every time 3 candles are collected, whichever way they move |
| `TrackingAwareTrade` | as `TrackingTrade`, but only while the trade is in profit |

The same trade replayed with three strategies (the setup above, with `connect=False`):

| Strategy | Outcome | Pips | Ended |
|---|---|---|---|
| `UnawareTrade` | failure | −24 | 2019-07-22 |
| `AwareTrade` | failure | −141 | 2019-07-25 |
| `BreakEvenTrade` | failure | +10 | 2019-07-18 |

## `TradeJournal`: trades in an Excel spreadsheet

`TradeJournal` is the older way to work with a journal. It fetches candles one at a time, so for working out outcomes [running a journal file](#run-a-journal-file) is much faster.

A trading journal is an `.xlsx` file with one row per trade. These columns are read:

| Column | Example | Notes |
|---|---|---|
| `pair` | `GBP_AUD` | optional: if missing, the pair is taken from the start of `id` |
| `id` | `GBP_AUD 11OCT2018H12` | starts with the pair, followed by a space |
| `timeframe` | `H12` | |
| `start` | `2018-10-11 21:00:00` | |
| `type` | `short` | |
| `entry`, `SL`, `SR` | `1.86016` | |
| `TP` and/or `RR` | `1.83942` | `n.a.` or empty if not set |
| `strat` | `counter` | your own label, used by `win_rate` |
| `outcome`, `pips`, ... | | optional; filled in by earlier runs |

```python
from forex.trading_journal.trade_journal import TradeJournal

journal = TradeJournal(url="journal.xlsx", worksheet="trading_journal")
journal.df                  # the worksheet as a pandas DataFrame
```

If the file doesn't exist, it's created with an empty worksheet.

### Fetch and run the trades

```python
trades = journal.fetch_trades(init_clist=True)   # a list of UnawareTrade
for t in trades:
    t.initialise()
    if t.entered:
        t.run()
```

Pass `init_clist=True` so each trade fetches its candles. Without it the trades have no candles, and `initialise()` fails.

### Win rate

```python
wins, losses, pips = journal.win_rate(strats="counter")
```
```
Tot number of trades: 3
-------------
Win trades: 2; Loss trades: 1
% win trades: 66.67; % loss trades: 33.33
Pips balance: 275.0
```

`strats` is a comma-separated list of `strat` labels to include, for example `"counter,counter_b1"`. `win_rate` fetches each trade's candles from the API, and runs any trade without a recorded `outcome` first.

### Write the results back

```python
journal.write_tradelist(trades, sheet_name="results")
```

This writes one row per trade to the `results` worksheet, replacing it if it exists, and leaves the other worksheets untouched. The columns are listed in `tjournal_params.colnames` (see [Configuration](configuration.md)). Values a trade doesn't have are written as `n.a.`. Each trade keeps its `id`, and its pair is written in the `pair` column next to it; a trade without an id gets `<pair> <YYYYMMDD>`.

Next: [Configuration](configuration.md).
