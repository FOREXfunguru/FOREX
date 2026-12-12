# FOREX

A Python library for analysing forex price data from the OANDA v3 REST API. It can:

- fetch candles and compute indicators such as RSI
- find pivots and support/resistance areas
- scan a period for candidate trades with a rule-based trading bot
- replay trades under different trade-management strategies
- run a journal of trades from a CSV file and report whether each hit its SL or TP: `uv run forex-journal trades.csv`
- turn an OANDA transaction history export into journal rows: `uv run forex-oanda-import transactions.csv`

It can also read trades from an Excel trading journal and calculate features for each one. Those features can be used to train a binary classifier that predicts the outcome of new trades.

## Installation

Install directly from GitHub. It needs Python 3.12 or newer:

```bash
pip install git+https://github.com/FOREXfunguru/FOREX.git
```

Fetching data from OANDA needs an API token in the `TOKEN` environment variable.

## Quick example

```python
from forex.api.oanda.connect import Connect
from forex.pivot import PivotList
from forex.candlelist_utils import calc_SR

clist = Connect("AUD_USD", "D").query("2019-01-01T22:00:00", "2019-12-31T22:00:00")
srs = calc_SR(PivotList(clist=clist))
print(srs.print())
```
```
Selected number of pivot threshold: 4.0
Selected tot score threshold: 1263.1
#pair timeframe upper-price-lower no_pivots tot_score
AUD_USD D 0.6779-0.6754-0.6729 4.0 1345.9
AUD_USD D 0.7079-0.7054-0.7029 4.0 1319.7
```

## Documentation

- [Getting started](docs/getting-started.md)
- [Market data](docs/market-data.md): candles, candle lists and the API client
- [Pivots and support/resistance](docs/pivots-and-sr.md)
- [Trade bot](docs/trade-bot.md)
- [Trades and the trading journal](docs/trading-journal.md)
- [TradingView](docs/tradingview.md): draw the journal's trades on TradingView charts
- [Configuration](docs/configuration.md)
- [Development](docs/development.md): set up, tests and CI

## Development

```bash
git clone https://github.com/FOREXfunguru/FOREX.git
cd FOREX
uv sync --extra test
uv run pytest tests/forex
```

The tests run offline, using recorded API responses. See [Development](docs/development.md).
