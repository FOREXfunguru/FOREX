# Trade bot

`TradeBot` walks through a period candle by candle, looking for candles that touch a support/resistance area with a setup worth trading. It works in two steps:

1. **`scan()`** finds the candidate candles and saves them to a file.
2. **`prepare_trades()`** turns each candidate into a `Trade` with an entry, stop-loss (SL) and take-profit (TP).

## Create a bot

```python
from forex.trade_bot.trade_bot import TradeBot

bot = TradeBot(pair="AUD_USD", timeframe="D",
               start="2016-01-05 22:00:00", end="2016-02-11 22:00:00")
len(bot.clist)    # 1195
```

The bot fetches candles from the API, starting `tradebot_params.period_range` candles (1,500 by default) before `start`. That history is used to find pivots and S/R areas. To skip the download, pass `clist=` with a `CandleList` covering that history and the whole period, for example one loaded from a pickle. If the `CandleList` ends before `end`, the bot fetches fresh data anyway.

## Scan for candidates

```python
pretrades_file = bot.scan(prefix="audusd_pretrades")
```

For each candle from `start` to `end`:

1. **S/R areas.** Every `tradebot_params.period` candles (60 by default), the bot recalculates the S/R areas from the preceding history, using `PivotList` and `calc_SR` (see [Pivots and support/resistance](pivots-and-sr.md)).
2. **Trade direction.** If the candle overlaps an S/R area, the bot decides between `long` and `short` from the direction of the move into the last pivot: a fall into it means `long`, a rise means `short`.
3. **Setup.** The candle becomes a candidate if there are at least 3 S/R areas, the candle is shorter than `tradebot_params.max_height` pips, and either:
   - it's an indecision candle (body under `gparams.ic_perc`% of its range), or
   - its colour matches the direction: green for `long`, red for `short`.
4. **Saturdays.** Candles on a Saturday are skipped, unless you pass `discard_sat=False`.

`scan()` pickles the candidates to `<prefix>.pckl` and returns that path. If nothing qualifies, it returns `None`.

### Use your own S/R levels

Calculating S/R areas is the slow part. If you already know the levels, pass them in ascending order and the bot uses them for the whole period:

```python
pretrades_file = bot.scan(prefix="audusd_pretrades",
                          srlist=[0.69185, 0.71600, 0.75278])
```

Levels can be kept in a YAML file, one list per instrument, and loaded with `forex.utils.load_config_yaml_file`:

```yaml
AUD_USD:
  - 0.69185
  - 0.71600
  - 0.75278
```

```python
from forex.utils import load_config_yaml_file
levels = load_config_yaml_file("levels.yaml")["AUD_USD"]
```

## Turn candidates into trades

```python
trades = bot.prepare_trades(pretrades_file)
for t in trades:
    print(t.start, t.type, t.entry.price, t.SL.price, t.TP.price, t.RR)
```
```
2016-01-14 22:00:00 long 0.7007 0.69 0.7167 1.5
2016-01-18 22:00:00 long 0.6938 0.6817 0.7119 1.5
2016-01-19 22:00:00 long 0.6967 0.6817 0.7192 1.5
2016-01-20 22:00:00 long 0.6935 0.6817 0.7112 1.5
2016-01-21 22:00:00 long 0.7027 0.6817 0.7342 1.5
```

Each trade starts on the candle after the candidate. Its prices are set as follows:

- **Entry:** just beyond the candidate candle, at its high for `long` or its low for `short`, plus `tradebot_params.add_pips` pips.
- **Stop-loss:** set by `tradebot_params.adj_SL`, then moved `add_pips` further away:
  - `"candles"` (default): the lowest low (`long`) or highest high (`short`) of the last 7 candles;
  - `"pips"`: `tradebot_params.adj_SL_pips` pips from the candle;
  - `"nextSR"`: the next S/R area beyond the entry. It falls back to `"pips"` when there is no such area, and also sets the TP to the next area on the other side.
- **Take-profit:** otherwise calculated from the risk/reward ratio `tradebot_params.RR` (1.5 by default).

Each trade also records `tot_SR`, the number of S/R areas, and `rank_selSR`, the index of the area it touched.

## Find out how the trades ended

`prepare_trades` returns plain `Trade` objects. To replay one, rebuild it as one of the strategy classes described in [Trades and the trading journal](trading-journal.md):

```python
from forex.api.oanda.connect import Connect
from forex.trading_journal.open_trade import UnawareTrade

h8 = Connect("AUD_USD", "H8").query("2016-01-01T22:00:00", "2016-04-30T22:00:00")

for t in trades:
    ot = UnawareTrade(start=t.start, pair=t.pair, timeframe=t.timeframe,
                      type=t.type, SR=t.SR, entry=t.entry.price,
                      SL=t.SL.price, TP=t.TP.price,
                      clist=bot.clist, clist_tm=h8)
    ot.initialise()
    if ot.entered:
        ot.run()
        print(ot.start.date(), ot.outcome, ot.pips)
```
```
2016-01-18 failure 2.0
2016-01-19 failure -27.0
2016-01-20 failure 5.0
2016-01-21 failure -87.0
```

The first candidate never reached its entry price, so it wasn't entered. The failures with +2 and +5 pips aren't typos: `outcome` records whether the trade ended at the SL or the TP. Here trade management had moved the SL into profit before it was hit. In the 18 January trade, for example, the candles of Monday 25 January fell against it, which raised the SL from 0.6817 to 0.6940, just above the entry, and the next day's dip to 0.6919 hit it. See [Trades and the trading journal](trading-journal.md#outcome-and-pips).

Next: [Trades and the trading journal](trading-journal.md).
