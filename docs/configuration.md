# Configuration

The tunable values are dataclasses in `forex/params.py`, plus the API settings in `forex/api/params.py`. The library reads them as **class attributes**, so you change a setting by assigning to the class:

```python
from forex.params import pivots_params, tradebot_params

pivots_params.th_bounces = 0.05     # fewer, larger pivots
tradebot_params.RR = 2.0
```

Some consequences of working this way:

- **Changes are global.** They apply to everything in the current Python process until you change them back. Within a test or a notebook, set them at the start, or restore them afterwards.
- **Assigning skips validation.** The checks in `__post_init__` only run when an instance is created, as in `tradebot_params(adj_SL="pips")`. Setting `tradebot_params.adj_SL = "bogus"` raises no error, and `prepare_trades` then behaves as if it were `"nextSR"`.
- **Inheritance follows the parent.** `trade_management_params` inherits from `trade_params`. Changing `trade_params.numperiods` also changes `trade_management_params.numperiods`, unless that one has been set separately.

## `gparams`: general

| Name | Default | Used for |
|---|---|---|
| `outdir` | `"out/"` | where `TradeBot.scan` writes S/R plots and reports when `pivots_params.plot` is on (relative to the working directory) |
| `ic_perc` | `20` | a candle whose body is under this % of its range is an indecision candle |
| `size` | `(20, 10)` | figure size of plots |

## `clist_params`: candle lists and S/R search

| Name | Default | Used for |
|---|---|---|
| `rsi_period` | `14` | RSI period in `CandleList.calc_rsi` |
| `i_pips` | `25` | `calc_SR` tests price levels every `2 × i_pips` pips. Keep it at most `pivots_params.hr_pips`, so the areas of consecutive levels touch |
| `times` | `3` | `calc_SR` keeps only the best of levels closer than `times` steps |
| `min` | `5` | `CandleList.get_lasttime` ignores the most recent `min` candles |

## `pivots_params`: pivots

| Name | Default | Used for |
|---|---|---|
| `th_bounces` | `0.02` | zigzag threshold: the minimum relative move (2%) between pivots. Lower finds more pivots |
| `hr_pips` | `25` | half-width in pips of the area used by `inarea_pivots`, and of the areas returned by `calc_SR` |
| `n_candles` | `18` | segments shorter than this are merged with their neighbours |
| `diff_th` | `50` | % difference in pips above which segments are not merged |
| `runmerge_pre`, `runmerge_aft` | `True` | merge the segment before or after each pivot `inarea_pivots` returns, on a copy, and recalculate its score |
| `plot` | `False` | make `TradeBot.scan` save a plot and a text report of each S/R calculation to `gparams.outdir` |

## `tradebot_params`: trade bot

| Name | Default | Used for |
|---|---|---|
| `period` | `60` | recalculate S/R areas every `period` candles |
| `period_range` | `1500` | candles of history used for pivots and S/R (capped at 4899) |
| `th` | `0.70` | quantile of pivot count and score that an S/R level must beat in `calc_SR` |
| `add_pips` | `10` | pips added beyond the entry and SL, and as a margin around the price range in `calc_SR` |
| `RR` | `1.5` | risk/reward ratio used to set the TP |
| `adj_SL` | `"candles"` | how the SL is set: `"candles"`, `"pips"` or `"nextSR"` (see [Trade bot](trade-bot.md#turn-candidates-into-trades)) |
| `adj_SL_pips` | `100` | SL distance in pips when `adj_SL="pips"` |
| `max_height` | `150` | candles taller than this many pips are not traded |

## `trade_params` and `trade_management_params`: running trades

`trade_management_params` inherits all of `trade_params` and adds the trade-management settings.

| Name | Default | Used for |
|---|---|---|
| `hr_pips` | `1` | half-width in pips of the entry, SL and TP areas |
| `numperiods` | `50` | candles to wait for the SL or TP before giving up with outcome `"n.a."`; the default of `forex-journal --max-candles` |
| `interval` | `1500` | maximum number of candles a trade is checked over |
| `granularity` | `"H2"` | candle size used to find more exact entry and exit times |
| `trade_period` | `5000` | candles of history fetched when a trade is created with `init_clist=True` |
| `th_bounces` | `0.02` | zigzag threshold used by the trade bot to decide `long` or `short` |
| `clisttm_tf` | `"H8"` | timeframe of the trade-management candles (`clist_tm`) |
| `preceding_clist_strat` | `"wipe"` | after the SL is reviewed, clear the collected candles (`"wipe"`) or drop only the oldest (`"queue"`) |
| `strat` | `"area_unaware"` | not used: the strategy is chosen by the trade class (see [Trade-management strategies](trading-journal.md#trade-management-strategies)) |

`BreakEvenTrade` takes its threshold as a constructor argument, `BreakEvenTrade(number_of_pips=20, ...)`. The `breakeven_params.number_of_pips` and `counter_params` settings in `params.py` aren't used.

## `tjournal_params`: trading journal

| Name | Used for |
|---|---|
| `colnames` | comma-separated list of columns that `TradeJournal.write_tradelist` writes |
| `timezone` | time zone of the times in journals run with `forex-journal` / `run_journal`; `Europe/London` by default. Use `UTC` for journals written in UTC; `--timezone` overrides it per run (see [Time zones](trading-journal.md#time-zones)) |

## `DivergenceParams`: RSI divergence

The settings of `detect_divergence` (see [RSI divergence](trading-journal.md#rsi-divergence)) are in `forex/divergence.py`. Unlike the classes above, you create an instance and pass it, so a change applies only where you pass it:

```python
from forex.divergence import DivergenceParams
from forex.trading_journal.journal_runner import run_journal

results = run_journal("trades.csv", divergence=DivergenceParams(lookback=200))
```

| Name | Default | Used for |
|---|---|---|
| `lookback` | `150` | candles before the start searched for the previous swing (about 10 weeks of H8, 7 months of D) |
| `pivot_width` | `2` | a swing high (low) is higher (lower) than this many candles on each side |
| `current_bars` | `8` | the current swing is the extreme of this many completed candles before the start |
| `min_gap` | `5` | minimum number of candles between the previous and the current swing |
| `previous` | `"strongest"` | which qualifying swing is the previous one: `"strongest"` (the most extreme RSI), `"prominent"` (the highest high or lowest low) or `"recent"` |
| `rsi_window` | `1` | a swing's RSI is the most extreme within this many candles either side |
| `rsi_margin` | `0` | how much lower (short) or higher (long) than the previous one the current RSI must be, besides strictly |
| `tolerance_by_timeframe` | `{"H8": 20, "D": 40}` | pips the current swing may fall short of the previous one and still count; 20 for timeframes not listed |
| `price_tolerance_pips` | `None` | one tolerance for every timeframe, replacing `tolerance_by_timeframe`. `0` counts canonical divergences only |
| `include_start_bar` | `False` | also use the candle containing the start, which hasn't closed |

The overbought and oversold levels, 70 and 30, are fixed: `OVERBOUGHT` and `OVERSOLD` in the same module.

## `CongestionParams`: congestion after the IC

The settings of `congestion_after` (see [Congestion after the IC](trading-journal.md#congestion-after-the-ic)), in `forex/congestion.py`, for both `cong_start_calc` and `cong_after_start_calc`. Like `DivergenceParams`, you pass an instance: `run_journal("trades.csv", cong=CongestionParams(step_pips=5))`.

| Name | Default | Used for |
|---|---|---|
| `step_pips` | `3` | for buyers (sellers) to be in control, a candle's high (low) must be more than this many pips past the previous candle's |
| `min_candles` | `3` | shorter congestion windows give 0 |
| `breakout_pips` | `5` | the trade's side breaks out of the congestion when a candle it controls closes more than this many pips past the range of the bodies (opens and closes) so far; a smaller move is a dip within it |

## `BounceParams`: bounces off the S/R level

The settings of `find_bounces` (see [Bounces off the S/R level](trading-journal.md#bounces-off-the-sr-level)), in `forex/bounces.py`. You pass an instance: `run_journal("trades.csv", bounces=BounceParams(lookback=500))`.

| Name | Default | Used for |
|---|---|---|
| `sr_pips` | `10` | half-width of the level's area, in pips |
| `away_atr` | `1` | a bounce closes more than this many ATRs beyond the area; price must also have been this far away on the bounce side before the visit |
| `max_candles` | `15` | ... within this many candles of the visit's last touch of the area |
| `min_away` | `5` | after getting away, no close back inside the area for this many candles |
| `break_atr` | `0.75` | a close more than this many ATRs beyond the far side of the area breaks the level |
| `atr_candles` | `14` | candles the ATR is averaged over |
| `lookback` | `1000` | candles before a trade's start that `forex-journal` counts bounces in; `find_bounces` itself uses all the candles it's given |

## `BreakParams`: days since the level broke

The settings of `find_last_break` (see [Days since the level broke](trading-journal.md#days-since-the-level-broke)), in `forex/breaks.py`. You pass an instance: `run_journal("trades.csv", breaks=BreakParams(min_candles=4))`.

| Name | Default | Used for |
|---|---|---|
| `sr_pips` | `10` | half-width of the level's area, in pips |
| `min_candles` | `5` | a clear break is at least this many closes beyond the far side of the area, out of `min_candles` + `max_back` in a row; fewer, and the price often comes back to test the level again |
| `max_back` | `1` | closes back on the trade's side that don't end a break: `1` makes it 5 of 6 closes, `0` needs them all in a row |
| `lookback_days` | `10000` | days before a trade's start that `forex-journal` looks for a break in: more than OANDA's history; `find_last_break` itself uses all the candles it's given |
| `never` | `10000` | the days `forex-journal` gives when there's no break in that time |

## `SMMAParams`: SMMA at the start

The settings of `smma_distance` (see [SMMA at the start](trading-journal.md#smma-at-the-start)), in `forex/smma.py`. You pass an instance: `run_journal("trades.csv", smma=SMMAParams(length=50))`.

| Name | Default | Used for |
|---|---|---|
| `length` | `200` | closes the SMMA is averaged over |
| `candles` | `2000` | completed candles before a trade's start that `forex-journal` calculates the SMMA from, enough for its starting point not to matter; `smma_distance` itself uses all the candles it's given |

## `TrendParams`: the trend into the level

The settings of `find_trend` (see [The trend into the level](trading-journal.md#the-trend-into-the-level)), in `forex/trend.py`. You pass an instance: `run_journal("trades.csv", trend=TrendParams(swing_atr=6))`.

| Name | Default | Used for |
|---|---|---|
| `swing_atr` | `4.0` | a swing low (high) is confirmed when the price then rises (falls) this many ATRs from it; smaller moves are part of the leg they're in |
| `atr_candles` | `100` | the ATR is the average range of this many candles, the last before the start |
| `sr_atr` | `0.25` | half-width of the level's area, in ATRs: the price reaches the level when it gets this close to `SR`. In ATRs rather than pips, so the area is as narrow on a pair with small pips, like USD/THB, as on the others |
| `max_retrace` | `0.618` | a pullback low that gave back at most this share of the rise (the fall, for a long) from the swing low before it is a retrace in the trend, not its start; `0` makes every pullback of `swing_atr` ATRs a new start |
| `tested_retrace` | `0.382` | a swing low (high) after the price came up (down) to the level from a lower (higher) low is a pullback between tests of the level, not the trend's start, if it gave back at most this share of that move; `0` turns the check off |
| `lookback` | `3000` | completed candles before a trade's start that `forex-journal` looks for the trend's start in; `find_trend` itself uses all the candles it's given |
| `range_touches` | `2` | a range at the trend's start: the price touched a high (a low, for a long) at least this many times before leaving the range through it, and the trend starts where it left; `0` turns the rule off |
| `range_swing_atr` | `2.0` | the touches are swing highs (lows) of this many ATRs ... |
| `range_atr` | `1.0` | ... within this many ATRs of the first one |
| `range_break_atr` | `0.25` | the price leaves the range with a close more than this many ATRs beyond the touched high (low) |
| `range_candles` | `45` | a range lasts at least this many candles, from the trend's start to the close that leaves it |
| `channel_touches` | `3` | no range if it was a pullback in a rising channel: the range's top and later swing highs (lows), this many in all, on a rising line, and the price inside that line and a parallel one through the trend's start; `0` turns the check off |
| `channel_atr` | `0.25` | the highs (lows) are within this many ATRs of the line, and no close is further than this outside the channel |

## `CountertrendParams`: countertrend trades

The settings of `is_countertrend` (see [Countertrend trades](trading-journal.md#countertrend-trades)), in `forex/countertrend.py`. You pass an instance: `run_journal("trades.csv", countertrend=CountertrendParams(min_days=300))`.

| Name | Default | Used for |
|---|---|---|
| `min_days` | `150` | the level last broke clearly at least this many days before the start |
| `min_trend` | `50` | the trend into the level, up to its first test, is at least this many candles long, on the trade's timeframe |
| `divergence` | `True` | a divergence at the start is needed, on the trade's timeframe or the daily chart |

## `PullbackParams`: pullback trades

The settings of `find_pullback` and `is_pullback` (see [Pullback trades](trading-journal.md#pullback-trades)), in `forex/pullback.py`. You pass an instance: `run_journal("trades.csv", pullback=PullbackParams(max_breaks=0))`. The trend's start uses the [`TrendParams`](#trendparams-the-trend-into-the-level) given as `trend`.

| Name | Default | Used for |
|---|---|---|
| `line_atr` | `0.25` | a close more than this many ATRs beyond the trend line breaks it |
| `on_line_atr` | `0.75` | the `SR` is on the trend line when it's within this many ATRs of it at the trade's start |
| `max_retrace` | `0.35` | a pullback gives back at most this share of the trend, down to the `SR` for a long (up to it for a short) ... |
| `max_breaks` | `5` | ... and closes beyond the trend line at most this many times after the trend's top |
| `no_divergence` | `True` | no divergence is allowed at the start, on the trade's timeframe or the daily chart |

## `RangeParams`: range trades

The settings of `is_range` (see [Range trades](trading-journal.md#range-trades)), in `forex/range_setup.py`. You pass an instance: `run_journal("trades.csv", range_setup=RangeParams(min_bounces=4))`.

| Name | Default | Used for |
|---|---|---|
| `min_bounces` | `3` | at least this many bounces off the level before the start, as `bounces_calc` counts them |
| `min_retrace` | `0.35` | the price gave back more than this share of the trend the trade goes with, as `retracement_calc` measures it ... |
| `line_breaks` | `10` | ... and closed beyond that trend's line more than this many times since its top ... |
| `ended_retrace` | `0.95` | ... or gave back at least this share of it, however fast: a quick return to the level leaves no time to close beyond the line |
| `max_trend` | `50` | the trend into the level, up to its first test, is shorter than this many candles |
| `max_days` | `365` | the level last broke clearly less than this many days before the start |
| `no_divergence` | `False` | no divergence is allowed at the start, on the trade's timeframe or the daily chart |

## `ReversalParams`: reversal after the SL

The settings of `find_reversal` (see [Reversal after the SL](trading-journal.md#reversal-after-the-sl)), in `forex/reversal.py`. You pass an instance: `run_journal("trades.csv", reversal=ReversalParams(max_candles=30))`.

| Name | Default | Used for |
|---|---|---|
| `swing_candles` | `5` | the trade's swing is the highest high (short) or lowest low (long) of this many candles that closed before the start |
| `max_candles` | `60` | the TP must be hit within this many candles of the SL hit |
| `max_beyond` | `2` | the reversal swing is at most this many SL distances (entry to SL) past the trade's swing |

## `SpikeParams`: sudden moves

The settings of `find_spikes` (see [Sudden moves](trading-journal.md#sudden-moves)), in `forex/spikes.py`. You pass an instance: `run_journal("trades.csv", spikes=SpikeParams(min_atr=0.5))`.

| Name | Default | Used for |
|---|---|---|
| `timeframe` | `"M5"` | the short candles the moves are looked for on |
| `min_ratio` | `6.0` | a candle is sudden when its range, from the previous close when the price jumped, is at least this many times the typical one ... |
| `normal_candles` | `288` | ... the median of this many candles before it, a day of 5-minute candles; with fewer than half of them it isn't judged |
| `continue_ratio` | `4.0` | a move goes on through the candles of at least this many times the typical one that follow its first sudden candle ... |
| `window` | `3` | ... fewer than this many candles apart ... |
| `max_length` | `12` | ... for at most this many candles, an hour of 5-minute candles |
| `min_atr` | `0.75` | a move counts when it covers at least this many ATRs of the trade's timeframe ... |
| `atr_candles` | `14` | ... the mean range (high − low) of this many of its candles before the start |
| `gap_minutes` | `60` | a candle that opens more than this many minutes after the one before comes after a gap, such as a weekend |

## API settings

`forex/api/params.py` defines the OANDA API settings, read the same way as above:

```python
from forex.api.params import Params as apiparams
apiparams.timeout = 60
```

| Name | Default | Used for |
|---|---|---|
| `url` | `https://api-fxtrade.oanda.com/v3/instruments/` | base URL of the OANDA API |
| `timeout` | `30` | seconds to wait for a response |
| `max_tries` | `5` | attempts for a request that fails with a network error or timeout |
| `retry_cooloff` | `5` | seconds between attempts |
| `max_workers` | `4` | bulk downloads `forex-journal` makes at the same time, before running the trades (`CandleFetcher.prefetch`); `1` makes them one after the other |

The default URL is OANDA's live (fxTrade) API. For a practice account, set `apiparams.url = "https://api-fxpractice.oanda.com/v3/instruments/"` and use a practice-account token.

Next: [Development](development.md).
