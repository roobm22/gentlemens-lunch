"""Read-only adapters for the providers in data_sources.json (docs/data-sources.md).

Each adapter has fetch(series, identifier, since, today) -> Quote and raises on failure.
Which provider may serve which instrument, and as what, is decided by the registry, not here.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import urllib.request
from html.parser import HTMLParser
from typing import Any, NamedTuple

try:
    import yfinance as yf
except ImportError:  # tests exercise the logic without the network client
    yf = None

HTTP_TIMEOUT = 15  # seconds, for every request this project makes itself
USER_AGENT = "gentlemens-lunch-data-check/1.0"  # a generic client name, no contact details


class FetchError(Exception):
    """The provider gave nothing usable."""


class Quote(NamedTuple):
    value: float
    observed_at: dt.datetime | None = None  # when the provider says it was true; never guessed
    currency: str | None = None
    symbol: str | None = None  # as the provider names it
    name: str | None = None
    splits: tuple = ()  # (date, ratio) on or after `since`
    effective_date: dt.date | None = None  # policy rate only
    range_lower: float | None = None  # policy rate only


def http_text(url: str, timeout: int = HTTP_TIMEOUT, headers: dict | None = None) -> str:
    """`headers` may carry a key; they are not forwarded if the server redirects."""
    if not url.startswith("https://"):
        raise FetchError("only https addresses are read")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for name, value in (headers or {}).items():
        request.add_unredirected_header(name, value)
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 (https only)
        return response.read(5_000_000).decode("utf-8", errors="replace")


def positive(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)


def _instant(value: Any) -> dt.datetime | None:
    """A UTC time from a timezone-aware datetime or epoch seconds; None when it is neither."""
    if isinstance(value, dt.datetime) and value.tzinfo is not None:
        return dt.datetime.fromtimestamp(value.timestamp(), dt.timezone.utc)
    if positive(value):
        return dt.datetime.fromtimestamp(value, dt.timezone.utc)
    return None


class YahooFinance:
    """Yahoo Finance through yfinance. One history request per symbol and run."""

    def __init__(self, client: Any = None):
        self.client = client if client is not None else yf
        self._seen: dict[str, tuple[Any, Quote]] = {}

    def _quote(self, symbol: str, since: dt.date, today: dt.date) -> tuple[Any, Quote]:
        if symbol in self._seen:
            return self._seen[symbol]
        if self.client is None:
            raise FetchError("yfinance is not installed")
        ticker = self.client.Ticker(symbol)
        start = min(since, today - dt.timedelta(days=14))  # always enough bars for a last close
        history = ticker.history(start=start.isoformat(), interval="1d", auto_adjust=False,
                                 timeout=HTTP_TIMEOUT)
        closes = ([(when, float(v)) for when, v in history["Close"].items() if positive(float(v))]
                  if history is not None and "Close" in history else [])
        if not closes:
            raise FetchError("no price history returned; the symbol may be delisted")
        meta = ticker.history_metadata or {}
        price, observed = meta.get("regularMarketPrice"), _instant(meta.get("regularMarketTime"))
        if not positive(price):
            # The last daily bar. Its timestamp is the start of that day, so the age is never understated.
            when, price = closes[-1]
            observed = _instant(when)
        splits = tuple((when.date(), float(ratio))
                       for when, ratio in (history["Stock Splits"].items() if "Stock Splits" in history else ())
                       if positive(float(ratio)) and when.date() >= since)
        quote = Quote(float(price), observed, meta.get("currency"), meta.get("symbol"),
                      meta.get("longName") or meta.get("shortName"), splits)
        self._seen[symbol] = ticker, quote
        return ticker, quote

    def fetch(self, series: str, identifier: str, since: dt.date, today: dt.date) -> Quote:
        ticker, quote = self._quote(identifier, since, today)
        if series != "market_caps":
            return quote
        # Share count times the quoted price: observed_at is that price's time.
        cap = ticker.fast_info["marketCap"]
        if not positive(float(cap)):
            raise FetchError("no usable market cap")
        return quote._replace(value=float(cap), splits=())


# ---------------------------------------------------------------- fed funds target range

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
ROW_DATE = re.compile(r"^(%s)\s+(\d{1,2})\b" % "|".join(MONTHS))
RANGE = re.compile(r"^(\d{1,2}(?:\.\d+)?)\s*[-–]\s*(\d{1,2}(?:\.\d+)?)$")


class _RateTable(HTMLParser):
    """Rows of the "FOMC's target federal funds rate" tables, grouped under year headings."""

    def __init__(self):
        super().__init__()
        self.year: int | None = None
        self.changes: list[tuple[dt.date, float, float]] = []
        self._heading: list[str] | None = None
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag in ("h2", "h3", "h4", "h5"):
            self._heading = []
        elif tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []

    def handle_data(self, data):
        for buffer in (self._heading, self._cell):
            if buffer is not None:
                buffer.append(data)

    def handle_endtag(self, tag):
        if tag in ("h2", "h3", "h4", "h5") and self._heading is not None:
            text = "".join(self._heading).strip()
            self.year = int(text) if re.fullmatch(r"(19|20)\d\d", text) else None
            self._heading = None
        elif tag in ("td", "th") and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self._add(self._row)
            self._row = None

    def _add(self, row):
        if self.year is None or len(row) < 4:
            return
        day, level = ROW_DATE.match(row[0]), RANGE.match(row[-1])
        if not (day and level):
            return
        lower, upper = float(level[1]), float(level[2])
        if not 0 <= lower < upper <= 25:
            return
        self.changes.append((dt.date(self.year, MONTHS.index(day[1]) + 1, int(day[2])), lower, upper))


def parse_target_range(page: str, today: dt.date) -> tuple[float, float, dt.date]:
    """(upper, lower, effective date) in effect on `today`, or FetchError when the page changed."""
    table = _RateTable()
    table.feed(page)
    in_effect = [change for change in table.changes if change[0] <= today]
    if not in_effect:
        raise FetchError("no target range found; the page layout may have changed")
    effective, lower, upper = max(in_effect)
    if effective.year < today.year - 3:
        raise FetchError("the newest target range found is implausibly old")
    return upper, lower, effective


class FederalReserve:
    """The Board's open market operations page: public domain, cite the Board."""

    URL = "https://www.federalreserve.gov/monetarypolicy/openmarket.htm"

    def __init__(self, read=http_text):
        self.read = read

    def fetch(self, series: str, identifier: str, since: dt.date, today: dt.date) -> Quote:
        upper, lower, effective = parse_target_range(self.read(self.URL), today)
        # The page gives no observation time, so none is recorded.
        return Quote(upper, effective_date=effective, range_lower=lower)


def default_adapters() -> dict[str, Any]:
    return {"yahoo_yfinance": YahooFinance(), "federal_reserve": FederalReserve()}
