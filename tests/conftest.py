import os

import pytest
import requests

import forex.api.oanda.connect as connect_module
from forex.candle import CandleList
from datadir import DATA_DIR
from oanda_replay import ResponseStore, make_fake_get

RECORD = os.environ.get("OANDA_RECORD") == "1"


@pytest.fixture(scope="session")
def oanda_store():
    """Saved OANDA responses, written back at the end if any were recorded."""
    store = ResponseStore()
    yield store
    store.save()


@pytest.fixture(autouse=True)
def oanda_api(request, monkeypatch, oanda_store):
    """Answer OANDA API calls from saved responses (see tests/oanda_replay.py).

    Tests marked 'live' use the real API instead, and are skipped when no
    TOKEN is set.
    """
    if request.node.get_closest_marker("live"):
        if not os.environ.get("TOKEN"):
            pytest.skip("live test: needs an OANDA API token in TOKEN")
        yield
        return

    if RECORD and not os.environ.get("TOKEN"):
        pytest.fail("OANDA_RECORD=1 needs a real OANDA API token in TOKEN")
    if not RECORD:
        # Connect.query refuses to run without a token; any value will do,
        # as no request leaves the machine
        monkeypatch.setenv("TOKEN", "offline-replay")

    misses = []
    monkeypatch.setattr(connect_module.requests, "get",
                        make_fake_get(oanda_store, requests.get, RECORD, misses))
    yield
    if misses:
        # also catches requests whose error was swallowed by the code under test
        pytest.fail("No saved OANDA response for:\n  " + "\n  ".join(misses)
                    + "\nRecord with: OANDA_RECORD=1 TOKEN=<token> uv run pytest ...")


@pytest.fixture
def clO_pickled():
    clO = CandleList.pickle_load(DATA_DIR+"/clist_audusd_2010_2020.pckl")
    clO.calc_rsi()

    return clO


@pytest.fixture
def clOH8_2019_pickled():
    clO = CandleList.pickle_load(DATA_DIR+"/clist.AUDUSD.H8.2019.pckl")
    clO.calc_rsi()

    return clO
