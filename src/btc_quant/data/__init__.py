"""Market data infrastructure: acquisition, storage, validation and query."""

from btc_quant.data.adapters.base import (
    FetchPage,
    FetchRequest,
    MarketDataAdapter,
)
from btc_quant.data.adapters.binance import (
    BinanceAdapter,
    BinanceSettings,
)
from btc_quant.data.catalog import Catalog, DatasetMetadata
from btc_quant.data.downloader import (
    DownloadProgress,
    DownloadResult,
    MarketDataDownloader,
)
from btc_quant.data.query import DataQuery
from btc_quant.data.schema import DatasetType
from btc_quant.data.storage import DatasetPaths, DataStorage
from btc_quant.data.validator import (
    DataValidator,
    ValidationIssue,
    ValidationReport,
    ValidationThresholds,
    check_alignment,
    evaluate_frame,
)

__all__ = [
    "BinanceAdapter",
    "BinanceSettings",
    "Catalog",
    "DataQuery",
    "DataStorage",
    "DataValidator",
    "DatasetMetadata",
    "DatasetPaths",
    "DatasetType",
    "DownloadProgress",
    "DownloadResult",
    "FetchPage",
    "FetchRequest",
    "MarketDataAdapter",
    "MarketDataDownloader",
    "ValidationIssue",
    "ValidationReport",
    "ValidationThresholds",
    "check_alignment",
    "evaluate_frame",
]
