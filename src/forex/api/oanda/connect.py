"""
@date: 22/11/2020
@author: Ernesto Lowy
@email: ernestolowy@gmail.com
"""
import datetime
import time
import logging
import requests
import re
import os
import json
import flatdict
import argparse
from datetime import timedelta

from forex.api.params import Params as apiparams
from typing import Dict, List
from forex.candle import CandleList

o_logger = logging.getLogger(__name__)
o_logger.setLevel(logging.INFO)


class OandaAuthError(Exception):
    """The OANDA API token is missing or was rejected."""


class OandaAPIError(Exception):
    """OANDA answered a request with an error (raised with raise_errors=True)."""


class OandaTemporaryError(requests.exceptions.ConnectionError):
    """OANDA answered with an error that may pass, such as HTTP 429 (too many
    requests) or 503. It's a ConnectionError, so the request is retried."""


# HTTP statuses worth retrying
TEMPORARY_STATUSES = (429, 500, 502, 503, 504)


class Connect(object):
    """Class representing a connection to the Oanda's REST API.

    Args:
        instrument: i.e. AUD_USD
        granularity: i.e. D, H12, ...
    """

    def __init__(self, instrument: str, granularity: str) -> None:
        self._instrument = instrument
        self._granularity = granularity

    @property
    def instrument(self) -> str:
        return self._instrument

    @property
    def granularity(self) -> str:
        return self._granularity

    def fetch_candle(self, d: datetime) -> "Candle":
        """The candle that opens at 'd', or within an hour of it, as daylight
        saving moves candle times by an hour. None if there's none.

        OANDA answers a request starting at 'd' with the candle that contains
        'd'. If that candle doesn't open within an hour of 'd', the request
        is repeated an hour later (odd hours) or earlier (even hours).
        """
        hour_delta = timedelta(hours=1)
        retry_at = d + hour_delta if d.hour % 2 else d - hour_delta
        for when in (d, retry_at):
            clO = self.query(start=when.isoformat(), count=1)
            if len(clO.candles) > 1:
                raise Exception("No valid number of candles in CandleList")
            if clO.candles and abs(clO.candles[0].time - d) <= hour_delta:
                return clO.candles[0]
        return None

    def retry(exc_types=(requests.exceptions.ConnectionError,
                         requests.exceptions.Timeout)):
        """Decorator that retries a request after a network error or timeout.

        It tries 'apiparams.max_tries' times in total, waiting
        'apiparams.retry_cooloff' seconds between tries, then re-raises the
        last error. Other exceptions are raised straight away.
        """
        def real_decorator(function):
            def wrapper(*args, **kwargs):
                for attempt in range(1, apiparams.max_tries + 1):
                    try:
                        return function(*args, **kwargs)
                    except exc_types as e:
                        if attempt == apiparams.max_tries:
                            raise
                        o_logger.warning(
                            f"Request failed ({e!r}), attempt {attempt} of "
                            f"{apiparams.max_tries}. Retrying in "
                            f"{apiparams.retry_cooloff}s")
                        time.sleep(apiparams.retry_cooloff)

            return wrapper

        return real_decorator

    def _process_data(self, data: List[flatdict.FlatDict], strip: bool = True):
        """Process candle data

        Args:
            data: data returned by API
            strip: If True then remove 'complete' and 'volume' fields
        """
        keys_to_remove = ["complete", "volume", "time"]
        cldict = list()
        for candle in data:
            atime = re.sub(r"\.\d+Z$", "", candle["time"])
            if strip:
                candle = {
                    key: value
                    for key, value in candle.items()
                    if key not in keys_to_remove
                }
            candle["time"] = atime
            # mid prices become o/h/l/c; bid and ask ones bid_o, ask_o, ...
            newc = {key.replace("mid.", "").replace("bid.", "bid_").replace("ask.", "ask_"): value
                    for key, value in candle.items()}
            cldict.append(newc)
        return cldict

    @retry()
    def query(
        self, start: datetime, end: datetime = None, count: int = None,
        raise_errors: bool = False, price: str = "M"
    ) -> List[Dict]:
        """Function to query Oanda's REST API

        Args:
            start: isoformat, in UTC
            end:   isoformat, in UTC
            count: If end is not defined, this controls the
                   number of candles from the start
                   that will be retrieved
            raise_errors: If False (the default), an HTTP error is logged and
                          an empty CandleList is returned, which looks the
                          same as a period with no trading. If True, it
                          raises OandaAPIError instead, after retrying
                          temporary errors (TEMPORARY_STATUSES).
            price: which prices to fetch: "M" for mid (the default), "MBA"
                   for mid, bid and ask (stored as the candles' bid_* and
                   ask_* attributes).
        Returns:
            CandleList"""
        startObj = self.validate_datetime(start)
        # The trailing Z marks the time as UTC. Without it, OANDA reads it in
        # its alignment time zone (New York), 4 or 5 hours off.
        start = startObj.isoformat() + "Z"
        params = {}
        if end is not None and count is None:
            endObj = self.validate_datetime(end)
            min = datetime.timedelta(minutes=1)
            endObj = endObj + min
            end = endObj.isoformat() + "Z"
            params["to"] = end
        elif count is not None:
            params["count"] = count
        elif end is None and count is None:
            raise Exception(
                "You need to set at least the 'end' or the " "'count' attribute"
            )

        params["granularity"] = self.granularity
        params["from"] = start
        if price != "M":
            params["price"] = price
        token = os.environ.get("TOKEN")
        if not token:
            raise OandaAuthError(
                "The TOKEN environment variable is not set. It must hold an "
                "OANDA API token.")
        try:
            resp = requests.get(
                url=f"{apiparams.url}/{self.instrument}/candles",
                params=params,
                headers={
                    "content-type": f"{apiparams.content_type}",
                    "Authorization": f"Bearer {token}",
                },
                timeout=apiparams.timeout,
            )
            if resp.status_code in (401, 403):
                raise OandaAuthError(
                    f"OANDA rejected the API token in TOKEN "
                    f"(HTTP {resp.status_code}).")
            if raise_errors and resp.status_code != 200:
                message = (f"OANDA returned HTTP {resp.status_code} for "
                           f"{self.instrument} {self.granularity} {params}: "
                           f"{resp.text[:200]}")
                if resp.status_code in TEMPORARY_STATUSES:
                    raise OandaTemporaryError(message)
                raise OandaAPIError(message)
            if resp.status_code != 200:
                raise ConnectionError(resp.status_code)
            else:
                data = json.loads(resp.content.decode("utf-8"))
                newdata = [flatdict.FlatDict(c, delimiter=".") for c in data["candles"]]
                newdata1 = self._process_data(data=newdata)
                return CandleList(
                    instrument=self.instrument,
                    granularity=self.granularity,
                    data=newdata1,
                )
        except ConnectionError as err:
            logging.exception(
                "Something went wrong. url used was:\n{0}".format(resp.url)
            )
            logging.exception("Error message was: {0}".format(err))
            return CandleList(
                instrument=self.instrument, granularity=self.granularity, data=[]
            )

    def validate_datetime(self, datestr: str) -> datetime:
        """Function to parse a string datetime to return
         a datetime object and to validate the datetime.

        Args:
            datestr : String representing a date
        """
        try:
            dateObj = datetime.datetime.strptime(datestr, "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            raise ValueError("Incorrect date format, should be %Y-%m-%dT%H:%M:%S")

        return dateObj

    def print_url(self) -> str:
        """Print url from requests module"""

        print("URL: %s" % self.resp.url)

    def __repr__(self) -> str:
        return "connect"

    def __str__(self) -> str:
        out_str = ""
        for attr, value in self.__dict__.items():
            out_str += "%s:%s " % (attr, value)
        return out_str


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Query Oanda REST API and generates a CandleList object and save it to a file"
    )

    parser.add_argument(
        "--start", required=True, help="Start datetime. i.e.:2018-05-21T21:00:00"
    )
    parser.add_argument(
        "--end", required=True, help="End datetime. i.e.: 2018-05-23T21:00:00"
    )
    parser.add_argument("--instrument", required=True, help="AUD_USD, GBP_USD, ...")
    parser.add_argument("--granularity", required=True, help="i.e. D,H12,H8, ...")
    parser.add_argument("--outfile", required=True, help="Output filename")

    args = parser.parse_args()

    conn = Connect(instrument=args.instrument, granularity=args.granularity)

    clO = conn.query(start=args.start, end=args.end)

    clO.pickle_dump(args.outfile)
