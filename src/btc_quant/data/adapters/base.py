"""Exchange adapter contract shared by concrete data providers."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from btc_quant.data.schema import DatasetType, make_dataset_id
from btc_quant.data.types import ensure_utc


@dataclass(frozen=True)
class FetchRequest:
    """A canonical request for one dataset partition and time window.

    ``start_time`` is inclusive and ``end_time`` is exclusive. Bar datasets are
    windowed on ``open_time``; funding is windowed on ``funding_time``.
    """

    dataset_type: DatasetType
    venue: str
    market_type: str
    symbol: str
    frequency: str
    start_time: datetime
    end_time: datetime

    def __post_init__(self) -> None:
        start = ensure_utc(self.start_time)
        end = ensure_utc(self.end_time)
        if end <= start:
            raise ValueError("end_time must be later than start_time")
        object.__setattr__(self, "start_time", start)
        object.__setattr__(self, "end_time", end)

    @property
    def dataset_id(self) -> str:
        return make_dataset_id(
            venue=self.venue,
            market_type=self.market_type,
            dataset_type=self.dataset_type,
            symbol=self.symbol,
            frequency=self.frequency,
        )


@dataclass(frozen=True)
class FetchPage:
    """One raw API page returned by an adapter."""

    records: list[Any]
    next_cursor: datetime | None
    done: bool
    endpoint: str
    request_params: dict[str, Any]
    fetched_at: datetime
    page_index: int


class MarketDataAdapter(ABC):
    """A source of raw market-data pages plus record normalization.

    New exchanges only need to implement pagination/raw fetching and translation
    of their own payloads into canonical records.
    """

    venue: str
    market_type: str
    source: str

    @abstractmethod
    def fetch_page(self, request: FetchRequest, *, cursor: datetime, page_index: int) -> FetchPage:
        """Fetch one page starting at ``cursor`` and return a pagination cursor."""

    @abstractmethod
    def normalize_record(
        self,
        record: Any,
        *,
        dataset_type: DatasetType,
        symbol: str,
        frequency: str,
        recorded_time: datetime,
    ) -> dict[str, Any] | None:
        """Convert an exchange payload record to canonical fields.

        Returning ``None`` means the record is not yet usable (for example an
        unfinished Kline) and must not enter the Processed layer.
        """

    @abstractmethod
    def close(self) -> None:
        """Release resources. Adapters without resources may still define a no-op."""
        raise NotImplementedError


@dataclass
class RateLimiter:
    """Enforces a minimum interval between consecutive requests."""

    min_interval_seconds: float
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic
    _last_request: float | None = field(default=None, init=False, repr=False)

    def wait(self) -> None:
        if self.min_interval_seconds <= 0:
            return
        now = self.monotonic()
        if self._last_request is not None:
            remaining = self.min_interval_seconds - (now - self._last_request)
            if remaining > 0:
                self.sleep(remaining)
        self._last_request = self.monotonic()
