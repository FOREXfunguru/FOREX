from dataclasses import dataclass


@dataclass
class Params:
    alignmentTimezone: int = 22
    dailyAlignment: str = "Europe/London"
    url: str = "https://api-fxtrade.oanda.com/v3/instruments/"
    roll: bool = (
        True  # If True, then extend the end date, which falls on close market,
              # to the next period for which
    )
    # the market is open. Default=False
    content_type: str = "application/json"
    # Seconds to wait for the API before giving up on a request
    timeout: int = 30
    # Times to try a request that fails with a network error or timeout
    max_tries: int = 5
    # Seconds to wait between tries
    retry_cooloff: int = 5
    # Ranges of candles CandleFetcher.prefetch downloads at the same time;
    # 1 downloads them one after the other
    max_workers: int = 4
