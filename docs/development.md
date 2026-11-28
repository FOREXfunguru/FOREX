# Development

## Set up

The project uses [uv](https://docs.astral.sh/uv/) to manage Python and dependencies. Python 3.14 is the default, set in `.python-version`, and 3.12+ is supported.

```bash
git clone https://github.com/FOREXfunguru/FOREX.git
cd FOREX
uv sync --extra test
```

This creates `.venv/` with the package installed in editable mode and the exact dependency versions from `uv.lock`. Use `uv run` to run commands in it, for example `uv run python`.

To add or upgrade a dependency, use `uv add <package>`. Otherwise edit `pyproject.toml` and run `uv lock`. Commit the updated `uv.lock` either way: CI installs with `--locked` and fails if the lockfile is out of date.

## Layout

| Path | Contents |
|---|---|
| `src/forex/` | the package |
| `tests/` | pytest suite, mirroring the package layout |
| `tests/data/` | test data: pickled candle lists, a sample journal and recorded API responses |
| `docs/` | this documentation |

## Run the tests

```bash
uv run pytest tests/forex
uv run pytest tests/api
(cd tests && uv run pytest trade_bot/ trading_journal/ test_utils.py test_params.py)
```

CI runs each directory separately, the same way as above.

### Tests run offline

The tests don't need an OANDA token or network access. `tests/conftest.py` intercepts every OANDA API call and answers it from the responses saved in `tests/data/oanda_responses.json.gz`; the replay code is in `tests/oanda_replay.py`. If a test makes a request with no saved response, it fails with a message naming the request.

### Record responses for new tests

When a new or changed test needs API data, run it once against the real API with recording on:

```bash
OANDA_RECORD=1 TOKEN=<your token> uv run pytest tests/path/to/test_file.py
```

The missing responses are added to `tests/data/oanda_responses.json.gz`. Commit the updated file. Only the instrument, query parameters, HTTP status and response body are saved. Request headers, and so your token, are never written to disk.

To see what's recorded:

```bash
gzip -dc tests/data/oanda_responses.json.gz | less
```

### Live tests

A test whose result depends on the real API, or on today's date, can't be replayed. Mark it `live`:

```python
@pytest.mark.live
def test_query_in_future():
    ...
```

Live tests call the real API and are skipped when `TOKEN` isn't set. Run only these with `TOKEN=<your token> uv run pytest -m live`.

## Continuous integration

`.github/workflows/forex_tests.yaml` runs on every push. It has two jobs:

- **`build`:** the full suite on Python 3.12 and 3.14, with no token, which proves the tests are offline.
- **`live`:** the `live` tests against the real API, using the `OANDA_TOKEN` repository secret. It's skipped when the secret isn't available, as in forks.
