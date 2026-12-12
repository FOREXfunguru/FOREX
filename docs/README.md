# FOREX documentation

`forex` is a Python library for analysing forex price data from the [OANDA v3 REST API](https://developer.oanda.com/rest-live-v20/introduction/). It can:

- fetch candles and compute indicators such as RSI
- find pivots (turning points) and support/resistance areas
- scan a period for candidate trades with a rule-based trading bot
- replay trades under different trade-management strategies and record the results in an Excel trading journal

## Guides

1. [Getting started](getting-started.md): install the library, set up your API token and fetch your first candles.
2. [Market data](market-data.md): `Connect`, `Candle` and `CandleList`.
3. [Pivots and support/resistance](pivots-and-sr.md): `PivotList`, `Segment`, `calc_SR` and `HArea`.
4. [Trade bot](trade-bot.md): scan a period for trades with `TradeBot`.
5. [Trades and the trading journal](trading-journal.md): run trades, compare strategies, import trades from an OANDA export and work with `TradeJournal`.
6. [TradingView](tradingview.md): draw the journal's trades on TradingView charts with `forex-pine`.
7. [Configuration](configuration.md): the parameters that tune each component.
8. [Development](development.md): running the tests, recording API responses and CI.

## How the pieces fit together

```
OANDA API ──> Connect.query() ──> CandleList ──> PivotList ──> calc_SR() ──> HAreaList
                                      │                                         │
                                      └──────────────> TradeBot.scan() <────────┘
                                                            │
                                                  TradeBot.prepare_trades()
                                                            │
             Excel journal ──> TradeJournal.fetch_trades() ─┴─> Trade objects
                                                                    │
                                                   initialise() ──> run() ──> outcome, pips
                                                                    │
                                                  TradeJournal.write_tradelist() ──> Excel
```
