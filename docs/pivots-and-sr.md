# Pivots and support/resistance

Support/resistance (S/R) areas are price levels where the market has turned several times. The library finds them in three steps:

1. **Pivots:** find the turning points in a `CandleList` with a zigzag indicator (`PivotList`).
2. **Score price levels:** for each price level across the range, count and score the pivots near it.
3. **Keep the best:** keep the strongest levels as horizontal areas (`HAreaList`).

The examples use the AUD/USD daily candles for 2019 from [Getting started](getting-started.md).

## `PivotList`: turning points

```python
from forex.pivot import PivotList

pl = PivotList(clist=clist)
len(pl)                                   # 12
[(p.type, p.candle.time.date()) for p in pl.pivots[:4]]
# [(1, 2019-01-01), (-1, 2019-01-30), (1, 2019-03-06), (-1, 2019-04-16)]
```

A pivot is marked when the close has moved at least `th_bounces` (default `0.02`, i.e. 2%) away from the last extreme. A lower value finds more pivots:

```python
len(PivotList(clist=clist, th_bounces=0.01))   # 22
```

### Pivot type

**`Pivot.type` is the direction of the move *after* the pivot**, not the kind of extreme:

| `type` | Price after the pivot | So the pivot is a |
|---|---|---|
| `1` | rises | valley (low) |
| `-1` | falls | peak (high) |

In the example, 2019-01-01 (close 0.6985) is a valley followed by a rise, so its type is `1`. 2019-01-30 (close 0.7274) is a peak, so its type is `-1`.

> This is the opposite of the low-level functions in `forex.zigzag`, where `peak_valley_pivots` marks peaks with `1` and valleys with `-1`.

### Pivot attributes and methods

Each `Pivot` has:
- its `candle`;
- the `Segment` before it (`pre`) and after it (`aft`);
- a `score`: by default, the pip size of the `pre` and `aft` segments added together.

```python
pl.pivots[1].score                 # 504.1
pl.get_score()                     # 4626.6: sum over all pivots
pl.get_avg_score()                 # average score per pivot

pl.fetch_by_type(type=-1)          # PivotList with the 5 peaks
pl.fetch_by_time(d)                # the Pivot at datetime d

near = pl.inarea_pivots(price=0.7054)
[p.candle.time.date() for p in near.pivots]
# [2019-01-01, 2019-03-06, 2019-07-17, 2019-12-23]
```

`inarea_pivots(price)` returns the pivots within `pivots_params.hr_pips` (25) pips of `price`, judged by the candle's close, or by its high for `type == 1` and its low for `type == -1`. The last pivot in the list is always included, as it is part of the current setup. Pivots are merged with neighbouring short segments as they're selected; see `pivots_params` in [Configuration](configuration.md).

### Segments

`pl.slist` is a `SegmentList` of the moves between consecutive pivots. Each `Segment` has:
- `type`: `1` for up, `-1` for down;
- `clist`: its candles;
- `diff`: its size in pips;
- `start()` and `end()` methods.

```python
s = pl.slist.slist[0]
s.type, len(s.clist), s.diff, s.start(), s.end()
# (1, 21, 262.9, datetime(2019, 1, 1, 22, 0), datetime(2019, 1, 29, 22, 0))
```

## `calc_SR`: find support/resistance areas

```python
from forex.candlelist_utils import calc_SR

srs = calc_SR(pl)                  # pass outfile="sr.png" to also plot them
print(srs.print())
```

`calc_SR` prints the two thresholds it selected, then `srs.print()` lists the areas:
```
Selected number of pivot threshold: 4.0
Selected tot score threshold: 1263.1
#pair timeframe upper-price-lower no_pivots tot_score
AUD_USD D 0.6779-0.6754-0.6729 4.0 1345.9
AUD_USD D 0.7079-0.7054-0.7029 4.0 1319.7
```

How it works:

1. It steps through prices from the lowest close to the highest close, plus a margin of `tradebot_params.add_pips` pips. The step is `2 × clist_params.i_pips` pips.
2. At each price it calls `inarea_pivots` and records the number of pivots and their total score.
3. It keeps the prices whose pivot count or total score is above the `tradebot_params.th` quantile (0.70 by default).
4. When two kept levels are less than `clist_params.times` steps apart, it keeps only the one with the higher total score.
5. It returns each remaining level as an `HArea` that is `pivots_params.hr_pips` pips wide on each side.

## `HArea` and `HAreaList`: horizontal areas

You can also build areas from your own levels:

```python
from forex.harea import HAreaList

areas = HAreaList.from_list([0.69, 0.70, 0.71], instrument="AUD_USD",
                            granularity="D", pips=30)
area, ix = areas.onArea(candle=clist[datetime(2019, 6, 3, 21)])
area.price, ix, area.upper, area.lower      # (0.7, 1, 0.703, 0.697)
```

The prices must be in ascending order. `HAreaList.from_csv(path, ...)` reads one price per line instead. `onArea(candle)` returns the area whose price lies within the candle's high–low range, along with its index from the lowest area. It returns `(None, None)` if no area overlaps.

`HArea.get_cross_time(candle, granularity="M30")` fetches lower-timeframe candles from the API to find when the price crossed the area within `candle`.

Next: [Trade bot](trade-bot.md).
