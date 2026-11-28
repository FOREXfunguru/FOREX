# Trades and the trading journal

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
- **When nothing is hit** within `trade_management_params.numperiods` candles (30), `outcome` is `"n.a."`.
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

A trading journal is an `.xlsx` file with one row per trade. These columns are read:

| Column | Example | Notes |
|---|---|---|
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

This writes one row per trade to the `results` worksheet, replacing it if it exists, and leaves the other worksheets untouched. The columns are listed in `tjournal_params.colnames` (see [Configuration](configuration.md)). Values a trade doesn't have are written as `n.a.`. Each trade's `id` is rewritten as `<pair> <YYYYMMDD>`.

Next: [Configuration](configuration.md).
