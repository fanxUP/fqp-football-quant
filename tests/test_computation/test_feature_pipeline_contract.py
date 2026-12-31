"""Fixed responses for the existing feature write/read and model input boundary."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest

from scripts import feature_importance, feature_storage
from scripts.jobs import run_feature_snapshot_build, run_model_prediction

LEGACY_ORDER_SHA256 = "7fa4a2410defee9ff98349b361770b0c7eeaeeb5ea69d0b1395f332a9fa7e333"
AS_OF = "2026-10-16T18:00:00"


def _connection():
    conn = MagicMock()
    return conn, conn.cursor.return_value.__enter__.return_value


def _snapshot():
    values = {column: float(i + 1) for i, column in enumerate(feature_importance.FEATURE_COLUMNS)}
    values.update(
        match_id=101,
        snapshot_time="2026-10-16T17:00:00",
        feature_version="v3_upset_risk",
        home_team_id=7,
        away_team_id=8,
        competition_season_id=9,
        stadium_id=10,
        team_market_value_diff=0,
        raw_feature_refs={"dimension_coverage": {"lineup": 0.5}, "synthetic": True},
        home_lineup_confirmed=False,
        away_lineup_confirmed=True,
        home_must_win=False,
        away_must_win=True,
        home_draw_enough=None,
        away_draw_enough=False,
        home_key_absence_count=0,
        precipitation=0,
        wind_speed_10m=None,
        unregistered_input="must never become a SQL identifier",
    )
    return values


def _read_fixture(snapshot):
    from scripts.feature_schema import SNAPSHOT_READ_COLUMNS

    conn, cursor = _connection()
    record = {**snapshot, "id": 88}
    cursor.fetchone.return_value = tuple(record.get(column) for column in SNAPSHOT_READ_COLUMNS)
    result = feature_storage.load_latest_match_feature_snapshot(conn, 101, as_of=AS_OF)
    return result, conn, cursor


def test_write_includes_every_declared_feature_and_existing_metadata():
    conn, cursor = _connection()
    cursor.fetchone.return_value = (88,)
    snapshot = _snapshot()

    assert feature_storage.store_match_feature_snapshot(conn, snapshot) == 88
    sql, parameters = cursor.execute.call_args.args
    columns = re.search(r"INSERT INTO match_feature_snapshots\s*\((.*?)\)\s*VALUES", sql, re.S)[1]
    # Strip SQL comments so a comment mentioning a field cannot satisfy this assertion.
    columns = re.sub(r"--[^\n]*", "", columns)
    identifiers = {column.strip() for column in columns.split(",")}
    for column in (*feature_importance.FEATURE_COLUMNS, "stadium_id", "team_market_value_diff"):
        assert column in identifiers, column
        assert parameters[column] == snapshot[column], column
    assert "unregistered_input" not in identifiers
    assert "unregistered_input" not in parameters
    assert json.loads(parameters["raw_feature_refs"]) == snapshot["raw_feature_refs"]
    assert "ON CONFLICT" not in sql
    conn.commit.assert_called_once()


@pytest.mark.parametrize("value", [None, 0, False])
def test_write_does_not_replace_missing_zero_or_false(value):
    conn, cursor = _connection()
    snapshot = _snapshot()
    snapshot.update(home_lineup_confirmed=value, precipitation=value, lineup_strength_diff=value)
    feature_storage.store_match_feature_snapshot(conn, snapshot)
    parameters = cursor.execute.call_args.args[1]
    for column in ("home_lineup_confirmed", "precipitation", "lineup_strength_diff"):
        assert parameters[column] is value


def test_legacy_order_is_frozen_and_common_to_training_consumers():
    from scripts.feature_schema import FEATURE_COLUMNS

    assert isinstance(FEATURE_COLUMNS, tuple)
    assert len(FEATURE_COLUMNS) == len(set(FEATURE_COLUMNS)) == 55
    assert hashlib.sha256("\n".join(FEATURE_COLUMNS).encode()).hexdigest() == LEGACY_ORDER_SHA256
    assert feature_importance.FEATURE_COLUMNS is FEATURE_COLUMNS


def test_write_and_read_keep_all_declared_values_and_metadata():
    snapshot = _snapshot()
    write_conn, write_cursor = _connection()
    feature_storage.store_match_feature_snapshot(write_conn, snapshot)
    persisted = dict(write_cursor.execute.call_args.args[1])
    persisted["raw_feature_refs"] = json.loads(persisted["raw_feature_refs"])

    loaded, conn, _ = _read_fixture(persisted)
    for column in (*feature_importance.FEATURE_COLUMNS, "stadium_id", "team_market_value_diff"):
        assert loaded[column] == snapshot[column], column
    for column in ("match_id", "snapshot_time", "feature_version", "raw_feature_refs"):
        assert loaded[column] == snapshot[column]
    assert loaded["home_lineup_confirmed"] is False
    assert loaded["wind_speed_10m"] is None
    conn.commit.assert_not_called()


def test_reader_uses_prediction_and_kickoff_boundaries_and_deterministic_tie_break():
    _, _, cursor = _read_fixture(_snapshot())
    sql, parameters = cursor.execute.call_args.args
    assert "fs.snapshot_time < m.kickoff_time" in sql
    assert "fs.snapshot_time <= %(as_of)s" in sql
    assert "ORDER BY fs.snapshot_time DESC, fs.id DESC" in sql
    assert "LIMIT 1" in sql
    assert parameters == {"match_id": 101, "as_of": datetime.fromisoformat(AS_OF)}
    assert "SELECT *" not in sql


def test_reader_returns_none_for_no_eligible_snapshot():
    conn, cursor = _connection()
    cursor.fetchone.return_value = None
    assert feature_storage.load_latest_match_feature_snapshot(conn, 101, as_of=AS_OF) is None
    conn.commit.assert_not_called()


@pytest.mark.parametrize("as_of", ["2026-10-16T18:00:00+08:00", "2026-10-16T10:00:00Z"])
def test_reader_does_not_silently_reinterpret_aware_cutoff_as_legacy_naive_time(as_of):
    conn, _ = _connection()
    with pytest.raises(ValueError, match="business-local naive"):
        feature_storage.load_latest_match_feature_snapshot(conn, 101, as_of=as_of)
    conn.cursor.assert_not_called()


def test_reader_accepts_explicit_legacy_business_datetime():
    conn, cursor = _connection()
    cursor.fetchone.return_value = None
    cutoff = datetime.fromisoformat(AS_OF)
    feature_storage.load_latest_match_feature_snapshot(conn, 101, as_of=cutoff)
    assert cursor.execute.call_args.args[1]["as_of"] == cutoff


def test_reader_fails_on_incomplete_database_row_instead_of_silently_truncating():
    conn, cursor = _connection()
    cursor.fetchone.return_value = (88,)
    with pytest.raises(ValueError):
        feature_storage.load_latest_match_feature_snapshot(conn, 101, as_of=AS_OF)


def test_prediction_wrapper_reuses_the_common_snapshot_reader():
    with patch.object(run_model_prediction, "load_latest_match_feature_snapshot") as reader:
        conn = MagicMock()
        reader.return_value = {"id": 88}
        assert run_model_prediction._latest_feature_snapshot(conn, 101, as_of=AS_OF) == {"id": 88}
        reader.assert_called_once_with(conn, 101, as_of=AS_OF)


def test_prediction_job_passes_its_prediction_time_to_snapshot_reader():
    conn, cursor = _connection()
    cursor.fetchall.return_value = []
    with (
        patch.object(run_model_prediction, "capture_prediction_input_fence"),
        patch.object(run_model_prediction, "_latest_feature_snapshot", return_value=None) as reader,
    ):
        assert (
            run_model_prediction._predict_match_play_type(
                conn,
                101,
                "主队",
                "客队",
                "spf",
                {},
                -0.08,
                None,
                AS_OF,
                prediction_run_id="test-run",
            )
            == 0
        )
    reader.assert_called_once_with(conn, 101, as_of=AS_OF)


def test_actual_build_task_passes_enrichment_fields_through_storage_and_reader():
    """Mock source builders, then run real assembly, INSERT and common readback."""
    conn, cursor = _connection()
    cursor.fetchall.return_value = [
        (101, "主队", "客队", "瑞典超级联赛", datetime(2026, 10, 16, 20), 7, 8, "1", "2")
    ]
    cursor.fetchone.return_value = (88,)
    columns = feature_importance.FEATURE_COLUMNS
    with ExitStack() as stack:
        stack.enter_context(
            patch("scripts.jobs.run_feature_snapshot_build.populate_all", return_value={})
        )
        stack.enter_context(
            patch.object(
                run_feature_snapshot_build,
                "get_lineup_for_match",
                side_effect=[{"lineup_type": "predicted"}, {"lineup_type": "confirmed"}],
            )
        )
        stack.enter_context(
            patch.object(
                run_feature_snapshot_build,
                "get_injury_observation_for_match",
                return_value={
                    "injured_players_count": 0,
                    "suspended_players_count": 0,
                    "doubtful_players_count": 0,
                },
            )
        )
        stack.enter_context(
            patch.object(run_feature_snapshot_build, "get_db")
        ).return_value.__enter__.return_value = conn
        stack.enter_context(
            patch.object(
                run_feature_snapshot_build,
                "_business_now_naive",
                return_value=datetime(2026, 10, 16, 17),
            )
        )
        stack.enter_context(
            patch.object(
                run_feature_snapshot_build, "_resolve_competition_season_id", return_value=9
            )
        )
        stack.enter_context(
            patch.object(
                run_feature_snapshot_build, "compute_team_form", return_value={"matches_played": 0}
            )
        )
        stack.enter_context(
            patch.object(run_feature_snapshot_build, "compute_rest_days", return_value=3)
        )
        stack.enter_context(
            patch.object(
                run_feature_snapshot_build,
                "current_official_quote",
                return_value=[(1,), (2,), (3,)],
            )
        )
        result = run_feature_snapshot_build._run_impl(match_id=101)

    assert result["snapshots_built"] == 1
    assert result["failed_count"] == 0
    assert len(result["dimension_rates"]) == 5
    sql, parameters = cursor.execute.call_args.args
    assert "INSERT INTO match_feature_snapshots" in sql
    assert all(parameters[c] is None for c in columns[9:23] + columns[26:52])
    assert parameters["home_lineup_confirmed"] is False
    assert parameters["wind_speed_10m"] is None
    parameters = {**parameters, "raw_feature_refs": json.loads(parameters["raw_feature_refs"])}
    loaded, _, _ = _read_fixture(parameters)
    assert loaded["data_completeness_score"] == 80
    assert loaded["raw_feature_refs"]["dimension_coverage"]["lineup"] == 1
    assert loaded["home_lineup_confirmed"] is False
    assert loaded["precipitation"] is None


@pytest.mark.parametrize(
    "hour, expected_id", [(16, None), (17, 5), (18, 5), (19, 2), (20, 2), (21, 2)]
)
def test_reader_selection_on_fixed_in_memory_sql_rows(hour, expected_id):
    """Exercise SQL filtering/order; SQLite is not PostgreSQL persistence evidence."""
    from scripts.feature_schema import SNAPSHOT_READ_COLUMNS

    with closing(sqlite3.connect(":memory:")) as database:
        database.execute("CREATE TABLE official_matches (id INTEGER, kickoff_time TEXT)")
        database.execute("INSERT INTO official_matches VALUES (101, '2026-10-16T20:00:00')")
        # Only SELECT semantics are exercised. No PostgreSQL type/precision claim.
        fields = ", ".join(f"{column} TEXT" for column in SNAPSHOT_READ_COLUMNS)
        database.execute(f"CREATE TABLE match_feature_snapshots ({fields})")
        for identifier, match, stamp in [
            (1, 101, "17:00:00"),
            (2, 101, "19:00:00"),
            (3, 101, "20:00:00"),
            (4, 101, "21:00:00"),
            (5, 101, "17:00:00"),
            (6, 102, "17:00:00"),
        ]:
            database.execute(
                "INSERT INTO match_feature_snapshots (id, match_id, snapshot_time) VALUES (?, ?, ?)",
                (identifier, match, f"2026-10-16T{stamp}"),
            )

        class ReaderCursor:
            def execute(self, sql, parameters):
                statement = re.sub(r"%\((\w+)\)s", r":\1", sql)
                parameters = {**parameters, "as_of": parameters["as_of"].isoformat()}
                self.result = database.execute(statement, parameters)

            def fetchone(self):
                return self.result.fetchone()

        @contextmanager
        def cursor():
            yield ReaderCursor()

        conn = MagicMock()
        conn.cursor.side_effect = cursor
        result = feature_storage.load_latest_match_feature_snapshot(
            conn, 101, as_of=f"2026-10-16T{hour:02d}:00:00"
        )
        assert (int(result["id"]) if result else None) == expected_id
