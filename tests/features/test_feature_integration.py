"""Integration tests for the Phase 2 feature pipeline."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import numpy as np
import pandas as pd
from reference import EXPECTED_WARMUP, reference_features
from typer.testing import CliRunner

from btc_quant.cli import app
from btc_quant.data.catalog import Catalog
from btc_quant.data.query import DataQuery
from btc_quant.data.schema import DatasetType
from btc_quant.data.storage import DataStorage
from btc_quant.features import FeatureCalculator, FeaturePipeline, FeatureStorage
from btc_quant.features.registry import default_registry

SYMBOL = "BTCUSDT"
FREQUENCY = "1h"
FEATURE_RECORDED_TIME = datetime(2024, 2, 1, tzinfo=UTC)


def _frame_row(result, feature_name: str) -> pd.DataFrame:
    return result.frame[result.frame["feature_name"] == feature_name].sort_values("event_time")


def test_features_read_processed_input_and_match_reference(
    data_root,
    processed_bars: pd.DataFrame,
    feature_pipeline_result,
) -> None:
    result = feature_pipeline_result
    assert set(result.feature_names) == set(EXPECTED_WARMUP)

    storage = DataStorage(data_root)
    paths = storage.dataset_paths(
        dataset_type=DatasetType.BARS,
        symbol=SYMBOL,
        frequency=FREQUENCY,
    )
    input_metadata = Catalog(storage).load(paths.dataset_id)
    assert input_metadata is not None
    assert result.input_datasets == [
        {
            "dataset_id": paths.dataset_id,
            "data_version": input_metadata.data_version,
            "schema_version": input_metadata.schema_version,
        }
    ]
    queried_bars = DataQuery(storage).query(
        symbol=SYMBOL,
        dataset_type=DatasetType.BARS,
        frequency=FREQUENCY,
    )
    assert len(queried_bars) == len(processed_bars)

    reference = reference_features(processed_bars, FREQUENCY)
    for name in EXPECTED_WARMUP:
        actual = _frame_row(result, name)["feature_value"].to_numpy(dtype="float64")
        expected = reference[name].to_numpy(dtype="float64")
        np.testing.assert_allclose(actual, expected, rtol=1e-12, atol=1e-12, equal_nan=True)


def test_parameters_and_algorithm_versions_are_persisted(
    data_root,
    processed_bars: pd.DataFrame,
    feature_config,
    feature_pipeline_result,
) -> None:
    result = feature_pipeline_result
    plans = default_registry().build_plans(feature_config, FREQUENCY)
    storage = FeatureStorage(data_root)
    persisted = storage.read_features(SYMBOL, FREQUENCY, result.feature_set_version)
    metadata = storage.load_metadata(SYMBOL, FREQUENCY, result.feature_set_version)

    for plan in plans:
        rows = persisted[persisted["feature_name"] == plan.name]
        assert len(rows) == len(processed_bars)
        assert rows["parameters"].nunique() == 1
        assert json.loads(rows["parameters"].iloc[0]) == plan.parameters
        assert set(rows["feature_version"]) == {plan.version}
        assert plan.version

    assert metadata.feature_set_version == feature_config.feature_set_version
    assert metadata.feature_versions == {plan.name: plan.version for plan in plans}
    assert metadata.parameters == {plan.name: plan.parameters for plan in plans}
    assert metadata.feature_names == [plan.name for plan in plans]
    assert metadata.record_count == len(persisted)


def test_warmup_leading_nans_and_first_valid_bar(
    feature_pipeline_result,
) -> None:
    result = feature_pipeline_result
    for name, warmup in EXPECTED_WARMUP.items():
        values = _frame_row(result, name)["feature_value"].to_numpy(dtype="float64")
        is_nan = np.isnan(values)
        first_valid = int(np.argmax(~is_nan))
        assert first_valid == warmup, f"{name}: first valid index {first_valid} != {warmup}"
        assert not is_nan[warmup:].any(), f"{name}: unexpected NaN after warm-up"


def test_feature_available_time_is_not_earlier_than_input_and_as_of_is_enforced(
    data_root,
    processed_bars: pd.DataFrame,
    feature_pipeline_result,
) -> None:
    result = feature_pipeline_result
    storage = FeatureStorage(data_root)
    for name in EXPECTED_WARMUP:
        rows = _frame_row(result, name)
        np.testing.assert_array_equal(
            rows["event_time"].to_numpy(),
            processed_bars["event_time"].to_numpy(),
        )
        np.testing.assert_array_equal(
            rows["available_time"].to_numpy(),
            processed_bars["available_time"].to_numpy(),
        )

    cutoff = processed_bars.loc[100, "available_time"] - pd.Timedelta(seconds=1)
    queried = storage.query(
        symbol=SYMBOL,
        frequency=FREQUENCY,
        feature_set_version=result.feature_set_version,
        as_of=cutoff,
    )
    expected = result.frame[result.frame["available_time"] <= cutoff]
    assert len(queried) == len(expected)
    assert queried["available_time"].max() <= cutoff
    pd.testing.assert_frame_equal(
        queried.reset_index(drop=True),
        expected.reset_index(drop=True),
    )


def test_calculator_as_of_uses_only_available_inputs(
    data_root,
    processed_bars: pd.DataFrame,
    feature_config,
    feature_pipeline_result,
) -> None:
    result = feature_pipeline_result
    cutoff = processed_bars.loc[100, "available_time"]
    as_of_result = FeatureCalculator(data_root).calculate(
        feature_config,
        symbol=SYMBOL,
        frequency=FREQUENCY,
        as_of=cutoff,
        recorded_time=cutoff,
    )
    expected = (
        result.frame[result.frame["available_time"] <= cutoff]
        .drop(columns="recorded_time")
        .reset_index(drop=True)
    )
    actual = as_of_result.frame.drop(columns="recorded_time").reset_index(drop=True)
    assert len(actual) == 101 * len(EXPECTED_WARMUP)
    pd.testing.assert_frame_equal(actual, expected, check_exact=True)


def test_truncating_input_does_not_change_historical_feature_values(
    data_root,
    processed_bars: pd.DataFrame,
    feature_config,
    feature_pipeline_result,
    write_bars,
) -> None:
    result = feature_pipeline_result
    cutoff = processed_bars.loc[149, "event_time"]
    truncated_root = data_root.parent / "truncated-data"
    write_bars(truncated_root, processed_bars.iloc[:150].copy())
    truncated = FeatureCalculator(truncated_root).calculate(
        feature_config,
        symbol=SYMBOL,
        frequency=FREQUENCY,
        recorded_time=FEATURE_RECORDED_TIME,
    )

    columns = [
        "symbol",
        "frequency",
        "feature_name",
        "feature_value",
        "parameters",
        "feature_version",
        "event_time",
        "available_time",
        "recorded_time",
    ]
    original = (
        result.frame[result.frame["event_time"] <= cutoff][columns]
        .sort_values(["event_time", "feature_name"])
        .reset_index(drop=True)
    )
    after_truncation = (
        truncated.frame[columns].sort_values(["event_time", "feature_name"]).reset_index(drop=True)
    )
    assert len(original) == 150 * len(EXPECTED_WARMUP)
    pd.testing.assert_frame_equal(original, after_truncation, check_exact=True)


def test_parquet_roundtrip_matches_calculated_feature_frame(
    data_root,
    feature_pipeline_result,
) -> None:
    result = feature_pipeline_result
    storage = FeatureStorage(data_root)
    persisted = storage.read_features(SYMBOL, FREQUENCY, result.feature_set_version)
    pd.testing.assert_frame_equal(
        persisted.reset_index(drop=True),
        result.frame.reset_index(drop=True),
        check_exact=True,
    )
    assert result.metadata is not None
    assert storage.parquet_path(SYMBOL, FREQUENCY, result.feature_set_version).is_file()
    assert storage.metadata_path(SYMBOL, FREQUENCY, result.feature_set_version).is_file()


def test_duckdb_query_filters_persisted_features(
    data_root,
    processed_bars: pd.DataFrame,
    feature_pipeline_result,
) -> None:
    result = feature_pipeline_result
    storage = FeatureStorage(data_root)
    features = ["return_1", "sma_20"]
    start = processed_bars.loc[50, "event_time"]
    end = processed_bars.loc[80, "event_time"]
    queried = storage.query(
        symbol=SYMBOL,
        frequency=FREQUENCY,
        feature_set_version=result.feature_set_version,
        feature_names=features,
        start=start,
        end=end,
    )
    expected = result.frame[
        result.frame["feature_name"].isin(features)
        & (result.frame["event_time"] >= start)
        & (result.frame["event_time"] < end)
    ].reset_index(drop=True)
    assert len(queried) == (80 - 50) * len(features)
    pd.testing.assert_frame_equal(queried.reset_index(drop=True), expected, check_exact=True)


def test_same_inputs_and_config_reproduce_results(
    data_root,
    feature_config,
    feature_pipeline_result,
) -> None:
    first = feature_pipeline_result
    second = FeaturePipeline(data_root).run(
        feature_config,
        symbol=SYMBOL,
        frequency=FREQUENCY,
        recorded_time=datetime(2024, 2, 2, tzinfo=UTC),
    )
    assert first.metadata is not None
    assert second.metadata is not None
    assert first.metadata.checksum == second.metadata.checksum
    assert not first.frame["recorded_time"].equals(second.frame["recorded_time"])
    pd.testing.assert_frame_equal(
        first.frame.drop(columns="recorded_time").reset_index(drop=True),
        second.frame.drop(columns="recorded_time").reset_index(drop=True),
    )


def test_cli_calculate_inspect_and_query_flow(data_root, processed_bars) -> None:
    runner = CliRunner()
    base = ["--data-dir", str(data_root), "features"]

    listed = runner.invoke(app, [*base, "list"])
    assert listed.exit_code == 0, listed.output
    assert "sma" in listed.output
    assert "adx" in listed.output

    calculated = runner.invoke(
        app,
        [*base, "calculate", "--symbol", SYMBOL, "--frequency", FREQUENCY],
    )
    assert calculated.exit_code == 0, calculated.output
    assert "Feature set version: 1.0.0" in calculated.output
    assert "Features: 15" in calculated.output
    assert "Rows: 3000" in calculated.output

    storage = FeatureStorage(data_root)
    version = storage.latest_version(SYMBOL, FREQUENCY)
    assert version == "1.0.0"
    assert storage.parquet_path(SYMBOL, FREQUENCY, version).is_file()
    assert storage.metadata_path(SYMBOL, FREQUENCY, version).is_file()

    inspected = runner.invoke(
        app,
        [*base, "inspect", "--symbol", SYMBOL, "--frequency", FREQUENCY],
    )
    assert inspected.exit_code == 0, inspected.output
    assert "Feature set version: 1.0.0" in inspected.output
    assert "Features (15)" in inspected.output
    assert "Rows: 3000" in inspected.output

    queried = runner.invoke(
        app,
        [
            *base,
            "query",
            "--symbol",
            SYMBOL,
            "--frequency",
            FREQUENCY,
            "--feature",
            "return_1",
            "--limit",
            "5",
        ],
    )
    assert queried.exit_code == 0, queried.output
    assert "Rows: 5" in queried.output
    assert "return_1" in queried.output
