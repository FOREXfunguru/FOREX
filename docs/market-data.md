# Market data

The examples on this page use the AUD/USD daily candles for 2019 from [Getting started](getting-started.md).

## `Connect`: query the OANDA API

```python
from forex.api.oanda.connect import Connect

conn = Connect(instrument="AUD_USD", granularity="D")
```

| Method | Returns |
|---|---|
| `query(start, end)` | A `CandleList` with every candle from `start` to `end`, inclusive. |
| `query(start, count=n)` | A `CandleList` with `n` candles starting at `start`. |
| `fetch_candle(d)` | The single `Candle` at datetime `d`, or `None` if there isn't one. |

`start` and `end` are strings in the format `YYYY-MM-DDTHH:MM:SS`:

```python
conn.query("2019-01-01T22:00:00", count=10)          # 10 candles
conn.fetch_candle(datetime(2019, 6, 3, 21)).c         # 0.6991
conn.query("2018-04-27T21:00:00", "2018-04-28T21:00:00")  # 0 candles: market closed
```

Error handling:

- **A period with no trading**, such as a weekend, gives an empty `CandleList`, not an error.
- **A missing or rejected token** raises `OandaAuthError`.
- **Network errors and timeouts** are retried a few times before they are raised. Other HTTP errors are logged and give an empty `CandleList`. The timeout and retry settings are in [Configuration](configuration.md#api-settings).

## `Candle`

Each candle has:
- `time`: a `datetime`;
- the mid prices `o`, `h`, `l` and `c` (open, high, low, close);
- `rsi`, once `CandleList.calc_rsi()` has run.

```python
c = clist.candles[0]
c.colour                      # 'red': it closed below its open
c.perc_body                   # 89.41: the body is 89% of the candle's range
c.indecision_c(ic_perc=20)    # False: True if the body is under 20% of the range
c.height(pair="AUD_USD")      # 72.7: candle range in pips
c.middle_point()              # 0.70182: halfway between high and low
```

## `CandleList`

A `CandleList` holds `candles` (a list of `Candle`), their `times`, and the `instrument` and `granularity`. It supports `len()` and iteration, and indexing by `datetime`:

```python
from datetime import datetime

clist[datetime(2019, 6, 3, 21)].c      # 0.6991
clist[datetime(2019, 6, 3, 22)].time   # 2019-06-03 21:00:00
```

Indexing tolerates a one-hour difference, as in the second line, so daylight-saving shifts don't cause misses. It returns `None` when there's no candle near the datetime.

### Useful methods

```python
q2 = clist.slice(start=datetime(2019, 4, 1, 21), end=datetime(2019, 6, 28, 21))
len(q2)                    # 65
q2.get_highest()           # 0.71789: highest close
q2.get_lowest()            # 0.6853: lowest close
q2.get_length_pips()       # 106: pips between the first and last close

clist.type                 # 'long': the last close is above the first ('short' otherwise)

clist.calc_rsi()           # adds .rsi to every candle (14-period RSI by default)
clist.candles[-1].rsi      # 73.64
clist.calc_rsi_bounces()   # {'number': 2, 'lengths': [2, 5]}

clist.get_lasttime(price=0.72, type="long")   # datetime(2019, 12, 22, 22, 0)
```

What these do:

- **`slice(start, end)`** returns a new `CandleList`, or modifies the list in place with `inplace=True`.
- **`calc_rsi_bounces()`** counts how many times the RSI entered the oversold region (below 30) for a `long` list, or the overbought region (above 70) for a `short` one. `lengths` is the number of candles each visit lasted, oldest first. Run `calc_rsi()` first.
- **`get_lasttime(price, type)`** returns the last time the price was below `price` for a `long` trade (above it for a `short` one). It ignores the most recent `clist_params.min` candles.

### Saving and loading

```python
clist.pickle_dump("audusd_2019.pckl")
clist = CandleList.pickle_load("audusd_2019.pckl")
```

`Segment` and `SegmentList` have the same two methods. A pickle can stop loading if the class's attributes change in a later version of the library. In that case, fetch the data again.

Next: [Pivots and support/resistance](pivots-and-sr.md).
