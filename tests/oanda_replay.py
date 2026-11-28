"""Record and replay OANDA API responses so the tests can run offline.

By default every call to ``requests.get`` made by ``forex.api.oanda.connect``
is answered from the responses saved in ``tests/data/oanda_responses.json``.
A request with no saved response makes the test fail. Nothing is sent over
the network.

To record responses for new or changed tests, run them against the real API
with a valid token:

    OANDA_RECORD=1 TOKEN=<your token> uv run pytest ...

Only the instrument, the query parameters, the HTTP status and the response
body are saved. Request headers, and so the token, are never written to disk.
Each candle's 'complete' and 'volume' fields are dropped, as Connect discards
them, and the file is gzipped to keep the repository small.
"""
import gzip
import json
import os
from urllib.parse import urlsplit

from datadir import DATA_DIR

RESPONSES_FILE = os.path.join(DATA_DIR, "oanda_responses.json.gz")
# Candle fields that Connect._process_data throws away
UNUSED_CANDLE_FIELDS = ("complete", "volume")


class MissingRecording(Exception):
    """No saved response exists for a request made while replaying."""


class FakeResponse:
    """The parts of 'requests.Response' that 'Connect.query' uses."""

    def __init__(self, url: str, status_code: int, body) -> None:
        self.url = url
        self.status_code = status_code
        self.content = json.dumps(body).encode("utf-8")
        self.text = self.content.decode("utf-8")

    def json(self):
        return json.loads(self.content)


def request_key(url: str, params: dict) -> str:
    """Build a readable key, e.g. 'AUD_USD D from=2018-11-16T22:00:00 to=...'"""
    # url looks like https://api-fxtrade.oanda.com/v3/instruments//AUD_USD/candles
    instrument = [p for p in urlsplit(url).path.split("/") if p][-2]
    rest = " ".join(f"{k}={params[k]}" for k in sorted(params)
                    if k != "granularity")
    return f"{instrument} {params['granularity']} {rest}"


class ResponseStore:
    """The saved responses, loaded once and written back if changed."""

    def __init__(self, path: str = RESPONSES_FILE) -> None:
        self.path = path
        self.changed = False
        try:
            with gzip.open(path, "rt") as fh:
                self.responses = json.load(fh)
        except FileNotFoundError:
            self.responses = {}

    def get(self, key: str):
        return self.responses.get(key)

    def put(self, key: str, status: int, body) -> None:
        if isinstance(body, dict):
            for candle in body.get("candles", []):
                for field in UNUSED_CANDLE_FIELDS:
                    candle.pop(field, None)
        self.responses[key] = {"status": status, "body": body}
        self.changed = True

    def save(self) -> None:
        if not self.changed:
            return
        # one response per line, sorted, so 'zcat' output diffs cleanly
        lines = [f"{json.dumps(k)}: {json.dumps(self.responses[k], separators=(',', ':'))}"
                 for k in sorted(self.responses)]
        text = "{\n" + ",\n".join(lines) + "\n}\n"
        # mtime=0 makes the file byte-identical when the content is unchanged
        with gzip.GzipFile(self.path, "wb", mtime=0) as fh:
            fh.write(text.encode("utf-8"))
        self.changed = False


def make_fake_get(store: ResponseStore, real_get, record: bool, misses: list):
    """Return a replacement for 'requests.get' backed by 'store'."""

    def fake_get(url, params=None, headers=None, timeout=None, **kwargs):
        key = request_key(url, params or {})
        saved = store.get(key)
        if saved is not None:
            return FakeResponse(url, saved["status"], saved["body"])
        if not record:
            misses.append(key)
            raise MissingRecording(
                f"No saved OANDA response for: {key}\n"
                "Record it with: OANDA_RECORD=1 TOKEN=<token> uv run pytest ...")
        resp = real_get(url, params=params, headers=headers, timeout=timeout,
                        **kwargs)
        # never save auth failures: they depend on the token, not the request
        if resp.status_code not in (401, 403):
            try:
                body = resp.json()
            except ValueError:
                body = resp.text
            store.put(key, resp.status_code, body)
        return resp

    return fake_get
