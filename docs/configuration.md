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
| `i_pips` | `30` | `calc_SR` tests price levels every `2 × i_pips` pips |
| `times` | `3` | `calc_SR` keeps only the best of levels closer than `times` steps |
| `min` | `5` | `CandleList.get_lasttime` ignores the most recent `min` candles |

## `pivots_params`: pivots

| Name | Default | Used for |
|---|---|---|
| `th_bounces` | `0.02` | zigzag threshold: the minimum relative move (2%) between pivots. Lower finds more pivots |
| `hr_pips` | `25` | half-width in pips of the area used by `inarea_pivots`, and of the areas returned by `calc_SR` |
| `n_candles` | `18` | segments shorter than this are merged with their neighbours |
| `diff_th` | `50` | % difference in pips above which segments are not merged |
| `runmerge_pre`, `runmerge_aft` | `True` | merge the segment before or after a pivot in `inarea_pivots` |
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
| `numperiods` | `30` | candles to wait for the SL or TP before giving up with outcome `"n.a."` |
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

The default URL is OANDA's live (fxTrade) API. For a practice account, set `apiparams.url = "https://api-fxpractice.oanda.com/v3/instruments/"` and use a practice-account token.

Next: [Development](development.md).
