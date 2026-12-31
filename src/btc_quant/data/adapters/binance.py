"""Binance USDⓈ-M perpetual futures adapter."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
from loguru import logger

from btc_quant.data.adapters.base import (
    FetchPage,
    FetchRequest,
    MarketDataAdapter,
    RateLimiter,
)
from btc_quant.data.errors import (
    ApiRequestError,
    DownloadError,
    NormalizationError,
)
from btc_quant.data.normalizer import (
    build_funding_record,
    build_ohlcv_record,
    build_price_bar_record,
)
from btc_quant.data.schema import (
    MARKET_TYPE_USDM_PERPETUAL,
    VENUE_BINANCE,
    DatasetType,
)
from btc_quant.data.types import (
    ensure_utc,
    ms_to_utc,
    now_utc,
    step_datetime,
    utc_to_ms,
)

_KLINE_ENDPOINTS = {
    DatasetType.BARS: "/fapi/v1/klines",
    DatasetType.MARK_PRICE: "/fapi/v1/markPriceKlines",
    DatasetType.INDEX_PRICE: "/fapi/v1/indexPriceKlines",
}
_FUNDING_ENDPOINT = "/fapi/v1/fundingRate"
_RETRYABLE_STATUS_CODES = {408, 418, 429, 500, 502, 503, 504}


@dataclass
class BinanceSettings:
    """Transport, retry and pagination settings for the Binance adapter."""

    base_url: str = "https://fapi.binance.com"
    timeout_seconds: float = 10.0
    max_retries: int = 5
    retry_backoff_seconds: float = 0.5
    max_retry_backoff_seconds: float = 30.0
    min_request_interval_seconds: float = 0.1
    klines_page_size: int = 1500
    funding_page_size: int = 1000


class BinanceAdapter(MarketDataAdapter):
    """Fetch raw Binance USDⓈ-M futures data and normalize it.

    Raw payloads are returned untouched by :meth:`fetch_page`; only
    :meth:`normalize_record` interprets Binance-specific fields.
    """

    venue = VENUE_BINANCE
    market_type = MARKET_TYPE_USDM_PERPETUAL
    source = "binance_usdm_futures_rest"

    def __init__(
        self,
        settings: BinanceSettings | None = None,
        *,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        clock: Callable[[], datetime] = now_utc,
    ):
        self.settings = settings or BinanceSettings()
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=self.settings.base_url,
            timeout=self.settings.timeout_seconds,
        )
        self._sleep = sleep
        self._clock = clock
        self._limiter = RateLimiter(
            self.settings.min_request_interval_seconds,
            sleep=sleep,
            monotonic=monotonic,
        )

    # ------------------------------------------------------------------ transport
    def _backoff_delay(self, attempt: int) -> float:
        delay = self.settings.retry_backoff_seconds * (2**attempt)
        return min(delay, self.settings.max_retry_backoff_seconds)

    @staticmethod
    def _retry_after_seconds(response: httpx.Response) -> float | None:
        header = response.headers.get("Retry-After")
        if not header:
            return None
        try:
            return max(0.0, float(header))
        except ValueError:
            return None

    @staticmethod
    def _error_text(response: httpx.Response) -> str:
        try:
            payload = response.json()
        except ValueError:
            return response.text[:300]
        if isinstance(payload, dict):
            code = payload.get("code")
            message = payload.get("msg") or payload.get("message")
            if code is not None or message is not None:
                return f"code={code} msg={message}"
        return str(payload)[:300]

    def _get_json(self, endpoint: str, params: dict[str, Any]) -> Any:
        attempts = self.settings.max_retries + 1
        for attempt in range(attempts):
            self._limiter.wait()
            try:
                response = self._client.get(endpoint, params=params)
            except httpx.HTTPError as exc:
                if attempt == attempts - 1:
                    raise DownloadError(
                        f"request to {endpoint} failed after {attempts} attempts: {exc}"
                    ) from exc
                delay = self._backoff_delay(attempt)
                logger.warning(
                    "Binance request {} failed ({}); retrying in {:.2f}s",
                    endpoint,
                    exc,
                    delay,
                )
                self._sleep(delay)
                continue

            if response.status_code == 200:
                try:
                    return response.json()
                except ValueError as exc:
                    if attempt == attempts - 1:
                        raise DownloadError(
                            f"Binance returned invalid JSON for {endpoint}"
                        ) from exc
                    delay = self._backoff_delay(attempt)
                    logger.warning(
                        "Binance returned invalid JSON for {}; retrying in {:.2f}s",
                        endpoint,
                        delay,
                    )
                    self._sleep(delay)
                    continue

            if response.status_code in _RETRYABLE_STATUS_CODES:
                if attempt == attempts - 1:
                    raise DownloadError(
                        f"Binance request to {endpoint} failed with status "
                        f"{response.status_code}: {self._error_text(response)}"
                    )
                delay = self._retry_after_seconds(response)
                if delay is None:
                    delay = self._backoff_delay(attempt)
                logger.warning(
                    "Binance request {} returned {}; retrying in {:.2f}s",
                    endpoint,
                    response.status_code,
                    delay,
                )
                self._sleep(delay)
                continue

            raise ApiRequestError(
                f"Binance request to {endpoint} failed with status "
                f"{response.status_code}: {self._error_text(response)}",
                status_code=response.status_code,
                endpoint=endpoint,
            )

        raise DownloadError(f"Binance request to {endpoint} exceeded its retry budget")

    # ------------------------------------------------------------------ fetching
    def fetch_page(self, request: FetchRequest, *, cursor: datetime, page_index: int) -> FetchPage:
        cursor = ensure_utc(cursor)
        fetched_at = ensure_utc(self._clock())

        if cursor >= request.end_time:
            return FetchPage(
                records=[],
                next_cursor=None,
                done=True,
                endpoint="",
                request_params={},
                fetched_at=fetched_at,
                page_index=page_index,
            )

        if request.dataset_type == DatasetType.FUNDING:
            endpoint = _FUNDING_ENDPOINT
            limit = self.settings.funding_page_size
            params: dict[str, Any] = {
                "symbol": request.symbol,
                "startTime": utc_to_ms(cursor),
                "endTime": utc_to_ms(request.end_time) - 1,
                "limit": limit,
            }
        else:
            endpoint = _KLINE_ENDPOINTS[request.dataset_type]
            limit = self.settings.klines_page_size
            symbol_param = "pair" if request.dataset_type == DatasetType.INDEX_PRICE else "symbol"
            params = {
                symbol_param: request.symbol,
                "interval": request.frequency,
                "startTime": utc_to_ms(cursor),
                "endTime": utc_to_ms(request.end_time) - 1,
                "limit": limit,
            }

        payload = self._get_json(endpoint, params)
        if not isinstance(payload, list):
            raise DownloadError(
                f"Binance {endpoint} returned an unexpected payload type: {type(payload).__name__}"
            )

        records: list[Any] = payload
        if not records:
            return FetchPage(
                records=[],
                next_cursor=None,
                done=True,
                endpoint=endpoint,
                request_params=params,
                fetched_at=fetched_at,
                page_index=page_index,
            )

        if request.dataset_type == DatasetType.FUNDING:
            try:
                last_time_ms = int(records[-1]["fundingTime"])
            except (TypeError, KeyError, ValueError) as exc:
                raise DownloadError(
                    f"unexpected fundingRate record from Binance: {records[-1]!r}"
                ) from exc
            next_cursor = ms_to_utc(last_time_ms + 1)
        else:
            try:
                last_open_ms = int(records[-1][0])
            except (TypeError, IndexError, ValueError) as exc:
                raise DownloadError(
                    f"unexpected kline record from Binance: {records[-1]!r}"
                ) from exc
            next_cursor = step_datetime(ms_to_utc(last_open_ms), request.frequency)

        done = len(records) < limit or next_cursor >= request.end_time
        return FetchPage(
            records=records,
            next_cursor=None if done else next_cursor,
            done=done,
            endpoint=endpoint,
            request_params=params,
            fetched_at=fetched_at,
            page_index=page_index,
        )

    # ------------------------------------------------------------------ normalize
    def normalize_record(
        self,
        record: Any,
        *,
        dataset_type: DatasetType,
        symbol: str,
        frequency: str,
        recorded_time: datetime,
    ) -> dict[str, Any] | None:
        recorded = ensure_utc(recorded_time)

        if dataset_type == DatasetType.FUNDING:
            if not isinstance(record, dict):
                raise NormalizationError(f"funding record must be an object, got {type(record)}")
            try:
                funding_time = ms_to_utc(int(record["fundingTime"]))
                funding_rate = record["fundingRate"]
                mark_price = record["markPrice"]
            except (KeyError, TypeError, ValueError) as exc:
                raise NormalizationError(f"malformed funding record: {record!r}") from exc
            if funding_time > recorded:
                return None
            return build_funding_record(
                venue=self.venue,
                market_type=self.market_type,
                symbol=str(record.get("symbol", symbol)),
                funding_time=funding_time,
                funding_rate=funding_rate,
                mark_price=mark_price,
                recorded_time=recorded,
            )

        if not isinstance(record, (list, tuple)):
            raise NormalizationError(f"kline record must be an array, got {type(record)}")
        if dataset_type == DatasetType.BARS:
            if len(record) < 11:
                raise NormalizationError(f"kline record has fewer than 11 fields: {record!r}")
        elif len(record) < 6:
            raise NormalizationError(f"price kline record has fewer than 6 fields: {record!r}")

        try:
            open_time = ms_to_utc(int(record[0]))
            # Regular klines put closeTime at index 6. The mark/index endpoints
            # document the same layout; tolerate a 6-field legacy payload where
            # the close time is at index 5.
            close_index = 6 if len(record) > 6 else 5
            close_time = ms_to_utc(int(record[close_index]) + 1)
        except (TypeError, IndexError, ValueError) as exc:
            raise NormalizationError(f"malformed kline timestamps: {record!r}") from exc
        if close_time <= open_time:
            raise NormalizationError(f"kline close time is not after open time: {record!r}")
        if close_time > recorded:
            # The exchange is still forming this bar; it must not enter Processed.
            return None

        if dataset_type == DatasetType.BARS:
            return build_ohlcv_record(
                venue=self.venue,
                market_type=self.market_type,
                symbol=symbol,
                frequency=frequency,
                open_time=open_time,
                close_time=close_time,
                open_price=record[1],
                high=record[2],
                low=record[3],
                close=record[4],
                volume=record[5],
                quote_volume=record[7],
                trade_count=record[8],
                taker_buy_base_volume=record[9],
                taker_buy_quote_volume=record[10],
                recorded_time=recorded,
            )

        return build_price_bar_record(
            venue=self.venue,
            market_type=self.market_type,
            symbol=symbol,
            frequency=frequency,
            open_time=open_time,
            close_time=close_time,
            open_price=record[1],
            high=record[2],
            low=record[3],
            close=record[4],
            recorded_time=recorded,
        )

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
