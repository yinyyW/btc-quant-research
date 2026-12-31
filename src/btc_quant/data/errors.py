"""Domain errors for the market-data layer."""

from __future__ import annotations


class DataError(Exception):
    """Base class for all data-layer errors."""


class InvalidRequestError(DataError, ValueError):
    """A download/query request is malformed or unsupported."""


class DatasetNotFoundError(DataError):
    """The requested dataset has not been stored yet."""


class StorageError(DataError):
    """A stored file is missing, corrupt or inconsistent with metadata."""


class DownloadError(DataError):
    """A download could not be completed."""


class ApiRequestError(DownloadError):
    """The remote API rejected a request with a non-retryable response."""

    def __init__(self, message: str, *, status_code: int | None = None, endpoint: str = ""):
        super().__init__(message)
        self.status_code = status_code
        self.endpoint = endpoint


class NormalizationError(DataError):
    """A raw record did not match the layout expected for its dataset."""


class ValidationError(DataError):
    """A dataset could not be validated (for example because it is missing)."""
