# CLAUDE.md

Guidance for Claude Code (and other AI assistants) working in this repository.

## Project overview

A Python library for working with forex price data from the OANDA v3 REST API. It is used to:

- fetch and model candlestick data (`Candle`, `CandleList`)
- detect pivots, segments, and support/resistance areas (`Pivot`, `Segment`, `HArea`)
- simulate an automated trading strategy (`TradeBot`)
- analyse trades recorded in an Excel trading journal and compute features for training a binary classifier that predicts trade outcomes (`TradeJournal`, `Trade`, `OpenTrade`)

## Repository layout

| Path | Purpose |
|------|---------|
| `src/forex/api/oanda/connect.py` | `Connect` class: a REST client for OANDA (`query`, `fetch_candle`, ...) |
| `src/forex/api/params.py` | API settings (base URL, alignment timezone, and similar) |
| `src/forex/candle.py` | `Candle` and `CandleList` (RSI, plotting, pickling) |
| `src/forex/candlelist_utils.py` | `calc_SR`, `calc_atr`, `calc_diff` |
| `src/forex/indecision.py` | `find_ic`, `ICParams`: the indecision candle (IC) at a trade's start, a doji or reversal candle at its S/R level |
| `src/forex/congestion.py` | `in_control`, `congestion_after`, `CongestionParams`: the congestion window after the IC, or after the candle containing a trade's start |
| `src/forex/bounces.py` | `find_bounces`, `BounceParams`: bounces off a trade's S/R level before its start |
| `src/forex/breaks.py` | `find_last_break`, `BreakParams`: the last clear break of a trade's S/R level before its start, used by `journal_runner` for the days since it broke |
| `src/forex/smma.py` | `smma`, `smma_distance`, `SMMAParams`: the smoothed moving average (TradingView's SMMA) of the closes, and its distance from a trade's start in pips, used by `journal_runner` |
| `src/forex/trend.py` | `find_trend`, `swings`, `TrendParams`: the trend that brought the price to a trade's S/R level, its start, length and the tests of the level since then, used by `journal_runner` |
| `src/forex/countertrend.py` | `is_countertrend`, `CountertrendParams`: whether a trade shows the signs of a countertrend one (a long-held level, a long trend into it, a divergence), used by `journal_runner` |
| `src/forex/pullback.py` | `find_pullback`, `is_pullback`, `PullbackParams`: the trend a trade goes with, its trend line through the candle bodies, and whether the trade shows the signs of a pullback one (a shallow pullback, a line that held, no divergence), used by `journal_runner` |
| `src/forex/range_setup.py` | `is_range`, `RangeParams`: whether a trade shows the signs of a range one (bounces off its level, the trend it goes with over, a short trend into the level), used by `journal_runner` |
| `src/forex/reversal.py` | `find_reversal`, `ReversalParams`: whether a trade that hit its SL then reversed and hit its TP, used by `journal_runner` |
| `src/forex/spikes.py` | `find_spikes`, `SpikeParams`: sudden price moves on 5-minute candles while a trade is open, such as those after news, used by `journal_runner` |
| `src/forex/divergence.py` | `detect_divergence`, `DivergenceParams`: regular RSI divergence at a trade's start, used by `journal_runner` |
| `src/forex/pivot.py` | `Pivot`, `PivotList` (pivot detection, merging) |
| `src/forex/zigzag.py` | `peak_valley_pivots`, `pivots_to_modes`: plain-Python replacement for the ZigZag package, used by `pivot.py` |
| `src/forex/segment.py` | `Segment`, `SegmentList` |
| `src/forex/harea.py` | `HArea`, `HAreaList` (horizontal support/resistance areas) |
| `src/forex/trade_bot/` | `TradeBot` and helpers for stop-loss adjustment and trade prep |
| `src/forex/trading_journal/` | `TradeJournal`, `Trade`, and the `OpenTrade` strategy subclasses (`FixedTrade`, `UnawareTrade`, `AwareTrade`, `BreakEvenTrade`, `TrackingTrade`, `TrackingAwareTrade`). `journal_runner.py` runs a CSV/xlsx journal with bulk candle downloads and is the `forex-journal` command. `tradingview.py` writes a Pine Script indicator that draws a journal's trades on TradingView and is the `forex-pine` command. `oanda_import.py` turns an OANDA transaction history export into journal rows and is the `forex-oanda-import` command |
| `src/forex/params.py` | Dataclasses holding the tunable parameters for each component |
| `utils.py` | Shared helpers: pip math, date parsing, timeframe conversion, YAML config loading |
| `docs/` | user documentation: guides per component, configuration reference, development |
| `tests/` | pytest suite that mirrors the package layout; `tests/data/` holds the fixtures and `tests/datadir.py` defines `DATA_DIR` |

Everything lives in one installable package, `forex`, under `src/` and configured in `pyproject.toml`. Always import through it: `from forex.candle import CandleList`, `from forex.utils import ...`, `from forex.params import ...`, `from forex.trade_bot.trade_bot import TradeBot`. Never use bare `utils` or `params` imports.

## Setup

The package needs Python 3.12 or newer. CI tests 3.12 and 3.14, and `.python-version` makes uv default to 3.14. Dependencies are declared in `pyproject.toml` and locked in `uv.lock`.

```bash
uv sync --extra test
```

After changing dependencies in `pyproject.toml`, run `uv lock` and commit `uv.lock`, because CI installs with `--locked`. `PYTHONPATH` is not needed. pytest adds `src/` and `tests/` to the path itself (see `[tool.pytest.ini_options]` in `pyproject.toml`).

## Running tests

Run tests from the directories that CI uses. Some conftest fixtures are scoped per directory.

```bash
(cd tests/forex && uv run pytest -v)
(cd tests/api && uv run pytest -v)
(cd tests && uv run pytest -v trade_bot/)
(cd tests && uv run pytest -v trading_journal/)
(cd tests && uv run pytest -v test_utils.py)
```

Run a single test with `uv run pytest tests/forex/candle/test_CandleList.py::test_name -v`.

### OANDA API calls in tests

The test suite runs offline. `tests/conftest.py` replaces `requests.get` for every test and answers OANDA calls from responses saved in `tests/data/oanda_responses.json.gz`. The helper behind it is `tests/oanda_replay.py`. No token is needed and nothing goes over the network. A test that makes a request with no saved response fails with a message naming the request.

- **Recording:** a new or changed test that needs API data has to be run once against the real API, with `OANDA_RECORD=1 TOKEN=<token> uv run pytest <tests>`. This adds the missing responses to the file, and you commit the updated file. Only the instrument, query parameters, status and body are saved, never headers or the token.
- **Live tests:** tests whose result depends on the real API or on today's date get `@pytest.mark.live`. They call the real API and are skipped when `TOKEN` is unset. CI runs them in a separate `live` job; the main job gets no token.
- **Auth errors:** `Connect.query` raises `OandaAuthError` when `TOKEN` is unset or rejected (HTTP 401/403). Don't swallow it with broad `except` blocks.
- **Never hard-code, log, print, or commit an API token.** This repository is public.

## Test fixtures

- Pickled `CandleList`, `Segment`, and `SegmentList` objects live in `tests/data/*.pckl` and load through fixtures in `tests/conftest.py` and `tests/forex/conftest.py`.
- `tests/data/create_pickled_data.py` regenerates them. It needs API access.
- If you change the attributes or `__slots__` of a pickled class, the existing `.pckl` files may stop loading. Regenerate them, or keep the change backward compatible.
- Build fixture paths from `DATA_DIR` (`from datadir import DATA_DIR`), never from hard-coded absolute paths.

## Conventions

- Configuration lives in the dataclasses in `forex/params.py` and `forex/api/params.py`. Add new tunables there with a comment and a default. Don't scatter magic numbers through the code. Some dataclasses check their values in `__post_init__`, so keep that pattern.
- Many classes define `__slots__`. Adding an attribute means updating `__slots__` too.
- Each module creates its own logger (`logging.getLogger(__name__)`). Use it instead of `print`.
- Candles hold mid prices in `o`/`h`/`l`/`c`, plus `bid_*`/`ask_*` when fetched with `price="MBA"`. Check a level with `trade_utils.check_candle_overlap(candle, price, side)`, not by comparing `l`/`h` directly, so `--prices bidask` keeps working.
- Times sent to OANDA must be UTC with a trailing `Z` (`Connect.query` adds it). OANDA reads a time without one in its alignment time zone, New York, 4 or 5 hours off. Candle times OANDA returns are UTC.
- Instruments use OANDA notation (`AUD_USD`). Timeframes use OANDA granularities (`D`, `H12`, `H8`, `H4`, `H2`, `H1`, ...).
- Pip size depends on the instrument: 0.01 for JPY pairs (except HKD_JPY) and for USD_THB, USD_HUF and EUR_HUF; 0.0001 for most others; metals differ again. Use `forex.utils.pip_location` / `pip_size`, `calculate_pips`, `add_pips2price` and `substract_pips2price` instead of doing the arithmetic inline or checking for "JPY". The exceptions are in `PIP_LOCATION_EXCEPTIONS`, taken from OANDA's instrument list (`pipLocation`).
- Use type hints and docstrings on public functions and classes, matching the existing style.
- Add or update tests under the matching `tests/` subdirectory whenever behaviour changes.
- Update the matching page in `docs/` when public behaviour, parameters or defaults change. Examples in the docs show real output: rerun them if you change what they print.

## Public repo hygiene

- Don't commit credentials, account IDs, `.env` files, or personal trading journals and data. Keep test data small and anonymised.
- Generated output, such as plots and files under the `outdir` set in `gparams`, should not be committed.
