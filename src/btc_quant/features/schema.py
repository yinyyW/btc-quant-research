"""Canonical Feature table schema."""

from __future__ import annotations

import pyarrow as pa

FEATURE_SCHEMA_VERSION = "1.0"

FEATURE_COLUMNS = [
    "symbol",
    "frequency",
    "feature_name",
    "feature_value",
    "parameters",
    "input_datasets",
    "feature_version",
    "event_time",
    "available_time",
    "recorded_time",
]

FEATURE_TIME_COLUMNS = ("event_time", "available_time", "recorded_time")


def feature_arrow_schema() -> pa.Schema:
    return pa.schema(
        [
            pa.field("symbol", pa.string(), nullable=False),
            pa.field("frequency", pa.string(), nullable=False),
            pa.field("feature_name", pa.string(), nullable=False),
            pa.field("feature_value", pa.float64(), nullable=True),
            pa.field("parameters", pa.string(), nullable=False),
            pa.field("input_datasets", pa.string(), nullable=False),
            pa.field("feature_version", pa.string(), nullable=False),
            pa.field("event_time", pa.timestamp("us", tz="UTC"), nullable=False),
            pa.field("available_time", pa.timestamp("us", tz="UTC"), nullable=False),
            pa.field("recorded_time", pa.timestamp("us", tz="UTC"), nullable=False),
        ]
    )
