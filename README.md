# FOREX

Python library to handle different kind of operations with the OANDA API.  
It can be used for analyzing the trades recorded in a trading journal and 
will calculate different features for each of the recorded trades that can
be used in order to train a binary classifier that can be used in order to
predict the outcome of new trades



## Installation

Install directly from GitHub:

```bash
pip install git+https://github.com/FOREXfunguru/FOREX.git
```

It needs Python 3.12 or newer.

For development, clone the repo and use [uv](https://docs.astral.sh/uv/) to create an environment with the locked dependencies:

```bash
git clone https://github.com/FOREXfunguru/FOREX.git
cd FOREX
uv sync --extra test
uv run pytest tests/forex
```

Then import from the `forex` package, for example:

```python
from forex.candle import CandleList
from forex.trade_bot.trade_bot import TradeBot
from forex.trading_journal.trade_journal import TradeJournal
```

Fetching data from OANDA needs an API token in the `TOKEN` environment variable.
