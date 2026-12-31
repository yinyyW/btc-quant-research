from datetime import UTC, datetime, timedelta

import httpx
import pytest

from btc_quant.data.adapters.base import FetchRequest, RateLimiter
from btc_quant.data.errors import ApiRequestError, DownloadError
from btc_quant.data.schema import DatasetType

BASE = datetime(2024, 1, 1, tzinfo=UTC)


def _request(
    dataset_type: DatasetType = DatasetType.BARS,
    *,
    frequency: str = "1h",
    start: datetime = BASE,
    end: datetime | None = None,
) -> FetchRequest:
    return FetchRequest(
        dataset_type=dataset_type,
        venue="binance",
        market_type="usdm_perpetual",
        symbol="BTCUSDT",
        frequency=frequency,
        start_time=start,
        end_time=end or start + timedelta(hours=4),
    )


def test_kline_page_and_canonical_normalization(adapter_factory, fixed_clock):
    adapter = adapter_factory(klines_page_size=2)
    request = _request(end=BASE + timedelta(hours=4))
    page = adapter.fetch_page(request, cursor=BASE, page_index=0)

    assert page.endpoint == "/fapi/v1/klines"
    assert page.request_params["symbol"] == "BTCUSDT"
    assert page.request_params["interval"] == "1h"
    assert page.request_params["limit"] == 2
    assert page.request_params["startTime"] == int(BASE.timestamp() * 1000)
    assert page.request_params["endTime"] == int((BASE + timedelta(hours=4)).timestamp() * 1000) - 1
    assert len(page.records) == 2
    assert page.done is False
    assert page.next_cursor == BASE + timedelta(hours=2)

    row = adapter.normalize_record(
        page.records[0],
        dataset_type=DatasetType.BARS,
        symbol="BTCUSDT",
        frequency="1h",
        recorded_time=fixed_clock,
    )
    assert row is not None
    assert row["venue"] == "binance"
    assert row["market_type"] == "usdm_perpetual"
    assert row["symbol"] == "BTCUSDT"
    assert row["frequency"] == "1h"
    assert row["open_time"] == BASE
    assert row["close_time"] == BASE + timedelta(hours=1)
    assert row["event_time"] == row["open_time"]
    assert row["available_time"] == row["close_time"]
    assert row["event_time"] != row["available_time"]
    assert row["recorded_time"] == fixed_clock
    assert row["open"] > 0
    assert row["trade_count"] >= 0


def test_mark_and_index_use_their_endpoints_and_parameters(adapter_factory, fixed_clock):
    adapter = adapter_factory(klines_page_size=2)

    mark_page = adapter.fetch_page(_request(DatasetType.MARK_PRICE), cursor=BASE, page_index=0)
    assert mark_page.endpoint == "/fapi/v1/markPriceKlines"
    assert mark_page.request_params["symbol"] == "BTCUSDT"

    index_page = adapter.fetch_page(_request(DatasetType.INDEX_PRICE), cursor=BASE, page_index=0)
    assert index_page.endpoint == "/fapi/v1/indexPriceKlines"
    assert index_page.request_params["pair"] == "BTCUSDT"
    assert "symbol" not in index_page.request_params

    mark_row = adapter.normalize_record(
        mark_page.records[0],
        dataset_type=DatasetType.MARK_PRICE,
        symbol="BTCUSDT",
        frequency="1h",
        recorded_time=fixed_clock,
    )
    assert mark_row is not None
    assert mark_row["close_time"] == BASE + timedelta(hours=1)
    assert mark_row["event_time"] == BASE
    assert mark_row["available_time"] == BASE + timedelta(hours=1)
    assert "volume" not in mark_row

    index_row = adapter.normalize_record(
        index_page.records[0],
        dataset_type=DatasetType.INDEX_PRICE,
        symbol="BTCUSDT",
        frequency="1h",
        recorded_time=fixed_clock,
    )
    assert index_row is not None
    assert index_row["open"] < index_row["high"]
    assert index_row["close_time"] == BASE + timedelta(hours=1)
    assert index_row["event_time"] == BASE
    assert index_row["available_time"] == BASE + timedelta(hours=1)


def test_funding_pagination_and_normalization(adapter_factory, fixed_clock):
    adapter = adapter_factory(funding_page_size=2)
    request = _request(
        DatasetType.FUNDING,
        frequency="event",
        end=BASE + timedelta(hours=20),
    )
    page = adapter.fetch_page(request, cursor=BASE, page_index=0)
    assert page.endpoint == "/fapi/v1/fundingRate"
    assert page.request_params["symbol"] == "BTCUSDT"
    assert len(page.records) == 2
    assert page.records[0]["fundingTime"] == int(BASE.timestamp() * 1000)
    assert page.records[1]["fundingTime"] == int((BASE + timedelta(hours=8)).timestamp() * 1000)
    assert page.done is False
    assert page.next_cursor == BASE + timedelta(hours=8, milliseconds=1)

    row = adapter.normalize_record(
        page.records[1],
        dataset_type=DatasetType.FUNDING,
        symbol="BTCUSDT",
        frequency="event",
        recorded_time=fixed_clock,
    )
    assert row is not None
    assert row["funding_time"] == BASE + timedelta(hours=8)
    assert row["event_time"] == row["funding_time"]
    assert row["available_time"] == row["funding_time"]
    assert row["recorded_time"] == fixed_clock
    assert row["recorded_time"] > row["available_time"]
    assert isinstance(row["funding_rate"], float)
    assert row["mark_price"] > 0

    second_page = adapter.fetch_page(request, cursor=page.next_cursor, page_index=1)
    assert len(second_page.records) == 1
    assert second_page.done is True


def test_retry_on_429_and_500_honors_retry_after(api, adapter_factory):
    api.status_overrides[1] = httpx.Response(
        429, headers={"Retry-After": "1"}, json={"code": -1003, "msg": "rate limited"}
    )
    api.status_overrides[2] = httpx.Response(500, json={"code": -1, "msg": "server error"})
    sleeps: list[float] = []
    adapter = adapter_factory(
        max_retries=2,
        retry_backoff_seconds=0.5,
        max_retry_backoff_seconds=10.0,
        sleep=lambda seconds: sleeps.append(seconds),
    )
    page = adapter.fetch_page(_request(), cursor=BASE, page_index=0)
    assert len(page.records) == 2
    assert api.request_count == 3
    assert sleeps == [1.0, 1.0]


def test_retry_budget_exhausted_raises_download_error(api, adapter_factory):
    api.status_overrides[1] = httpx.Response(500, json={"code": -1, "msg": "server error"})
    api.status_overrides[2] = httpx.Response(500, json={"code": -1, "msg": "server error"})
    sleeps: list[float] = []
    adapter = adapter_factory(
        max_retries=1,
        retry_backoff_seconds=0.5,
        max_retry_backoff_seconds=5.0,
        sleep=lambda seconds: sleeps.append(seconds),
    )
    with pytest.raises(DownloadError, match="failed with status 500"):
        adapter.fetch_page(_request(), cursor=BASE, page_index=0)
    assert api.request_count == 2
    assert sleeps == [0.5]


def test_non_retryable_api_error_is_not_retried(api, adapter_factory):
    api.status_overrides[1] = httpx.Response(400, json={"code": -1121, "msg": "Invalid symbol."})
    sleeps: list[float] = []
    adapter = adapter_factory(
        max_retries=3,
        sleep=lambda seconds: sleeps.append(seconds),
    )
    with pytest.raises(ApiRequestError, match="Invalid symbol"):
        adapter.fetch_page(_request(), cursor=BASE, page_index=0)
    assert api.request_count == 1
    assert sleeps == []


def test_rate_limiter_enforces_minimum_interval():
    now = [0.0]
    sleeps: list[float] = []

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        now[0] += seconds

    limiter = RateLimiter(
        min_interval_seconds=1.0,
        sleep=fake_sleep,
        monotonic=lambda: now[0],
    )
    limiter.wait()
    limiter.wait()
    limiter.wait()
    assert sleeps == [1.0, 1.0]


def test_unfinished_kline_is_not_normalized(adapter_factory):
    adapter = adapter_factory(
        klines_page_size=2,
        transport_clock=BASE + timedelta(hours=1, minutes=30),
    )
    request = _request(end=BASE + timedelta(hours=2))
    page = adapter.fetch_page(request, cursor=BASE, page_index=0)
    assert len(page.records) == 2
    first = adapter.normalize_record(
        page.records[0],
        dataset_type=DatasetType.BARS,
        symbol="BTCUSDT",
        frequency="1h",
        recorded_time=BASE + timedelta(hours=1, minutes=30),
    )
    second = adapter.normalize_record(
        page.records[1],
        dataset_type=DatasetType.BARS,
        symbol="BTCUSDT",
        frequency="1h",
        recorded_time=BASE + timedelta(hours=1, minutes=30),
    )
    assert first is not None
    assert second is None
