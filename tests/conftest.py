"""Shared test fixtures.

All network access is served by an in-memory ``httpx.MockTransport``; tests
never contact the real Binance API and write only to pytest temporary dirs.
"""

from __future__ import annotations

import math
import shutil
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from loguru import logger

from btc_quant.data.adapters.binance import BinanceAdapter, BinanceSettings
from btc_quant.data.downloader import MarketDataDownloader
from btc_quant.data.storage import DataStorage
from btc_quant.data.types import frequency_seconds

BASE_TIME = datetime(2024, 1, 1, tzinfo=UTC)
FIXED_CLOCK = datetime(2024, 2, 1, tzinfo=UTC)
_FUNDING_HOURS = (0, 8, 16, 24, 28, 32, 36, 40, 44, 48, 52, 56, 60, 64, 68, 72)
_PROJECT_ROOT = Path(__file__).resolve().parents[1]


class FakeBinanceAPI:
    """Deterministic stand-in for the Binance USDⓈ-M market-data endpoints."""

    def __init__(
        self,
        *,
        base_time: datetime = BASE_TIME,
        base_price: float = 40_000.0,
        funding_hours: tuple[int, ...] = _FUNDING_HOURS,
    ):
        self.base_ms = int(base_time.timestamp() * 1000)
        self.base_price = base_price
        self.version = 0
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.request_count = 0
        self.fail_on_request_numbers: set[int] = set()
        self.status_overrides: dict[int, httpx.Response] = {}
        self.funding_times_ms = [self.base_ms + hours * 3_600_000 for hours in funding_hours]

    # ------------------------------------------------------------------ payloads
    def _make_kline(self, path: str, open_ms: int, interval_ms: int) -> list[object]:
        index = (open_ms - self.base_ms) // interval_ms
        price_offset = {
            "/fapi/v1/klines": 0.0,
            "/fapi/v1/markPriceKlines": 500.0,
            "/fapi/v1/indexPriceKlines": 400.0,
        }[path]
        open_price = self.base_price + price_offset + index * 10.0 + self.version * 3.0
        close_price = open_price + 5.0 + self.version * 2.0
        high = max(open_price, close_price) + 20.0
        low = min(open_price, close_price) - 20.0
        volume = 100.0 + abs(index) + self.version
        quote_volume = volume * close_price
        trade_count = 10 + index
        taker_base = volume * 0.4
        taker_quote = taker_base * close_price
        close_ms = open_ms + interval_ms - 1
        kline: list[object] = [
            open_ms,
            f"{open_price:.2f}",
            f"{high:.2f}",
            f"{low:.2f}",
            f"{close_price:.2f}",
            f"{volume:.2f}",
            close_ms,
            f"{quote_volume:.2f}",
            trade_count,
            f"{taker_base:.2f}",
            f"{taker_quote:.2f}",
            "0",
        ]
        if path != "/fapi/v1/klines":
            kline[5] = "0"
            kline[7] = "0"
            kline[8] = 60
            kline[9] = "0"
            kline[10] = "0"
        return kline

    def _kline_payload(self, path: str, params: dict[str, str]) -> list[list[object]]:
        interval = params["interval"]
        interval_ms = frequency_seconds(interval) * 1000
        start_ms = int(params["startTime"])
        end_ms = int(params["endTime"])
        limit = int(params.get("limit", "500"))
        first_index = max(0, math.ceil((start_ms - self.base_ms) / interval_ms))
        open_ms = self.base_ms + first_index * interval_ms
        rows: list[list[object]] = []
        while open_ms <= end_ms and len(rows) < limit:
            rows.append(self._make_kline(path, open_ms, interval_ms))
            open_ms += interval_ms
        return rows

    def _funding_payload(self, params: dict[str, str]) -> list[dict[str, object]]:
        start_ms = int(params["startTime"])
        end_ms = int(params["endTime"])
        limit = int(params.get("limit", "100"))
        rows: list[dict[str, object]] = []
        for index, funding_ms in enumerate(self.funding_times_ms):
            if funding_ms < start_ms or funding_ms > end_ms:
                continue
            if len(rows) >= limit:
                break
            rows.append(
                {
                    "symbol": params.get("symbol", "BTCUSDT"),
                    "fundingTime": funding_ms,
                    "fundingRate": f"{0.0001 * ((index % 5) - 2):.8f}",
                    "markPrice": f"{self.base_price + index * 10.0:.2f}",
                }
            )
        return rows

    # ------------------------------------------------------------------ transport
    def handle(self, request: httpx.Request) -> httpx.Response:
        self.request_count += 1
        path = request.url.path
        params = dict(request.url.params)
        self.requests.append((path, params))
        if self.request_count in self.fail_on_request_numbers:
            raise httpx.ConnectError("simulated network failure", request=request)
        override = self.status_overrides.get(self.request_count)
        if override is not None:
            return override
        if path == "/fapi/v1/fundingRate":
            return httpx.Response(200, json=self._funding_payload(params))
        if path in {
            "/fapi/v1/klines",
            "/fapi/v1/markPriceKlines",
            "/fapi/v1/indexPriceKlines",
        }:
            return httpx.Response(200, json=self._kline_payload(path, params))
        return httpx.Response(404, json={"code": -1, "msg": f"unknown endpoint {path}"})


@pytest.fixture
def api() -> FakeBinanceAPI:
    return FakeBinanceAPI()


@pytest.fixture
def fixed_clock() -> datetime:
    return FIXED_CLOCK


@pytest.fixture
def data_root() -> Path:
    """Per-test data root inside the project (never touches existing data/)."""
    sandbox = _PROJECT_ROOT / f".tmp-test-{uuid.uuid4().hex}"
    sandbox.mkdir()
    try:
        yield sandbox / "data"
    finally:
        # CLI tests configure a file sink inside data_root; close all sinks
        # before deleting the directory on Windows.
        logger.remove()
        logger.add(sys.stderr, level="DEBUG")
        shutil.rmtree(sandbox, ignore_errors=True)


@pytest.fixture
def storage(data_root: Path) -> DataStorage:
    return DataStorage(data_root)


@pytest.fixture
def adapter_factory(api: FakeBinanceAPI, fixed_clock: datetime):
    adapters: list[BinanceAdapter] = []
    clients: list[httpx.Client] = []

    def _make(
        *,
        max_retries: int = 0,
        klines_page_size: int = 2,
        funding_page_size: int = 2,
        min_request_interval_seconds: float = 0.0,
        retry_backoff_seconds: float = 0.0,
        max_retry_backoff_seconds: float = 0.0,
        transport_clock: datetime | None = None,
        **adapter_kwargs: object,
    ) -> BinanceAdapter:
        settings = BinanceSettings(
            max_retries=max_retries,
            klines_page_size=klines_page_size,
            funding_page_size=funding_page_size,
            min_request_interval_seconds=min_request_interval_seconds,
            retry_backoff_seconds=retry_backoff_seconds,
            max_retry_backoff_seconds=max_retry_backoff_seconds,
        )
        client = httpx.Client(
            base_url="https://fake.local",
            transport=httpx.MockTransport(api.handle),
        )
        clients.append(client)
        adapter = BinanceAdapter(
            settings=settings,
            client=client,
            clock=(lambda: transport_clock)
            if transport_clock is not None
            else (lambda: fixed_clock),
            **adapter_kwargs,
        )
        adapters.append(adapter)
        return adapter

    yield _make
    for adapter in adapters:
        adapter.close()
    for client in clients:
        client.close()


@pytest.fixture
def make_downloader(adapter_factory, storage: DataStorage, fixed_clock: datetime):
    def _make(
        *,
        pages_per_chunk: int = 1,
        adapter: BinanceAdapter | None = None,
        clock: datetime | None = None,
        **adapter_settings: object,
    ) -> MarketDataDownloader:
        actual_adapter = adapter or adapter_factory(**adapter_settings)
        return MarketDataDownloader(
            adapter=actual_adapter,
            storage=storage,
            pages_per_chunk=pages_per_chunk,
            clock=lambda: clock or fixed_clock,
        )

    return _make


@pytest.fixture(autouse=True)
def _restore_loguru():
    yield
    logger.remove()
    logger.add(sys.stderr, level="DEBUG")
