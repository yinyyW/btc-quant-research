"""Feature-layer errors."""

from __future__ import annotations


class FeatureError(Exception):
    """Base class for feature-layer errors."""


class FeatureConfigError(FeatureError):
    """A feature configuration is invalid or cannot be resolved."""


class FeatureInputError(FeatureError):
    """Required Processed input data is missing or invalid."""


class FeatureStorageError(FeatureError):
    """A persisted feature file or its metadata is missing or invalid."""
