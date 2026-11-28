# Getting started

## Install

The library needs Python 3.12 or newer. Install it from GitHub:

```bash
pip install git+https://github.com/FOREXfunguru/FOREX.git
```

To work on the library itself, see [Development](development.md).

## Set up your OANDA API token

All market data comes from the OANDA v3 REST API, which needs an API token. You can create one in your OANDA account under *Manage API Access*. The library reads it from the `TOKEN` environment variable:

```bash
export TOKEN=<your OANDA API token>
```

If `TOKEN` is not set, or OANDA rejects it, API calls raise `forex.api.oanda.connect.OandaAuthError`. Treat the token like a password: don't commit it or paste it into notebooks you share.

## Fetch your first candles

```python
from forex.api.oanda.connect import Connect

conn = Connect(instrument="AUD_USD", granularity="D")
clist = conn.query(start="2019-01-01T22:00:00", end="2019-12-31T22:00:00")

print(len(clist))          # 259
first = clist.candles[0]
print(first.time, first.o, first.h, first.l, first.c)
# 2019-01-01 22:00:00 0.70504 0.70546 0.69819 0.69854
```

Some conventions used throughout the library:

- **Instruments** use OANDA notation: two currencies joined by `_`, e.g. `AUD_USD` or `CAD_JPY`.
- **Granularities (timeframes)** use OANDA codes: `D` (daily) and `H12`, `H8`, `H4`, `H2`, `H1` (hours). `M30` and other minute codes work with `Connect` too.
- **Datetimes** passed to `Connect.query` are strings in the format `YYYY-MM-DDTHH:MM:SS`. Other classes also accept `YYYY-MM-DD HH:MM:SS` or `datetime` objects.
- **Daily candles** open at 21:00 or 22:00 UTC, depending on daylight saving. That's why the dates above have those times.

## Save data to avoid repeated API calls

Fetching years of candles takes time, so save a `CandleList` once and load it later:

```python
clist.pickle_dump("audusd_2019.pckl")

from forex.candle import CandleList
clist = CandleList.pickle_load("audusd_2019.pckl")
```

Next: [Market data](market-data.md).
