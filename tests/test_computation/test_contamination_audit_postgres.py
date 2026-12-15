"""Audit failures must remain unknown and preserve prior evidence in PostgreSQL."""

import os
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import psycopg2
import pytest
from psycopg2 import sql

from scripts.jobs import audit_data_contamination as auditor
from scripts.ops_storage import (
    CONTAMINATION_CHECK_TYPES,
    get_contamination_stats,
    store_contamination_audit,
)


@pytest.fixture
def audit_database(monkeypatch):
    dsn = os.environ.get("FQP_AUDIT_TEST_DATABASE_URL", "")
    if not dsn:
        pytest.skip("set FQP_AUDIT_TEST_DATABASE_URL to a disposable local audit database")
    parsed = urlparse(dsn)
    assert parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    assert parsed.path.lstrip("/").startswith("fqp_audit_test_")
    conn = psycopg2.connect(dsn, options="-c statement_timeout=5000 -c lock_timeout=1000")
    schema = f"audit_{uuid4().hex}"
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
            cur.execute(
                (
                    Path(__file__).resolve().parents[2] / "sql/17_operational_health_schema.sql"
                ).read_text()
            )
        conn.autocommit = False
        monkeypatch.setattr(auditor, "get_db", lambda: nullcontext(conn))
        for name in (
            "_check_lineup_temporal_integrity",
            "_check_odds_temporal_integrity",
            "_check_result_leak",
            "_check_feature_snapshot_staleness",
            "_check_prediction_temporal_integrity",
            "_check_error_analysis_scope",
        ):
            monkeypatch.setattr(auditor, name, lambda conn: [])
        yield conn
    finally:
        conn.rollback()
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SET search_path TO public")
            cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        conn.close()


def record_previous_success(conn, *, age=timedelta(hours=1)):
    at = datetime.now(UTC).replace(tzinfo=None) - age
    for check_type in CONTAMINATION_CHECK_TYPES:
        store_contamination_audit(
            conn,
            {
                "audit_time": at,
                "check_type": check_type,
                "evidence": {"check_status": "passed", "finding_count": 0},
            },
        )
    return at


@pytest.mark.parametrize("failure", ["division_by_zero", "statement_timeout"])
def test_sql_failure_preserves_findings_and_later_checks_recover(
    audit_database, monkeypatch, failure
):
    conn = audit_database
    previous_time = record_previous_success(conn)
    prior_id = store_contamination_audit(
        conn,
        {
            "audit_time": previous_time,
            "check_type": "pre_match_lineup",
            "match_id": 42,
            "contamination_detected": True,
            "severity": "critical",
            "detail": "previous finding",
        },
    )

    def failing_check(connection):
        with connection.cursor() as cur:
            if failure == "statement_timeout":
                cur.execute("SET LOCAL statement_timeout = 25")
                cur.execute("SELECT pg_sleep(0.1)")
            else:
                cur.execute("SELECT 1 / 0")
        return []

    def later_check(connection):
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
            assert cur.fetchone() == (1,)
        return []

    monkeypatch.setattr(auditor, "_check_lineup_temporal_integrity", failing_check)
    monkeypatch.setattr(auditor, "_check_odds_temporal_integrity", later_check)

    result = auditor._run_impl()
    stats = get_contamination_stats(conn)

    assert result["status"] == "failed"
    assert result["failed_checks"] == 1
    assert stats["checks_complete"] is False
    assert stats["incomplete_checks"] == 1
    assert stats["failed_checks"] == 1
    assert stats["contamination_found"] == 1
    assert stats["last_successful_audit_time"] == previous_time.isoformat()
    with conn.cursor() as cur:
        cur.execute("SELECT resolved FROM data_contamination_audit_logs WHERE id=%s", (prior_id,))
        assert cur.fetchone() == (False,)

    monkeypatch.setattr(auditor, "_check_lineup_temporal_integrity", later_check)
    recovered = auditor._run_impl()
    stats = get_contamination_stats(conn)
    assert recovered["checks_complete"] is True
    assert stats["checks_complete"] is True
    assert stats["contamination_found"] == 0
    assert stats["last_successful_audit_time"] == stats["latest_audit_time"]


def test_old_or_legacy_clean_records_are_not_a_current_complete_audit(audit_database):
    record_previous_success(audit_database, age=timedelta(hours=31))
    stats = get_contamination_stats(audit_database)
    assert stats["checks_complete"] is False
    assert stats["incomplete_checks"] == 6

    store_contamination_audit(
        audit_database, {"check_type": "pre_match_lineup", "detail": "no issues found"}
    )
    stats = get_contamination_stats(audit_database)
    assert stats["checks_complete"] is False
    assert stats["incomplete_checks"] == 6


def test_partially_persisted_run_does_not_borrow_previous_successes(audit_database):
    record_previous_success(audit_database)
    store_contamination_audit(
        audit_database,
        {
            "check_type": "pre_match_lineup",
            "evidence": {"check_status": "passed"},
        },
    )
    stats = get_contamination_stats(audit_database)
    assert stats["checks_complete"] is False
    assert stats["incomplete_checks"] == 5


def test_result_write_failure_does_not_commit_resolved_old_findings(audit_database, monkeypatch):
    conn = audit_database
    old_id = store_contamination_audit(
        conn,
        {
            "check_type": "pre_match_lineup",
            "match_id": 42,
            "contamination_detected": True,
            "severity": "critical",
        },
    )

    def fail_to_store(*args, **kwargs):
        raise RuntimeError("fixture storage failure")

    monkeypatch.setattr(auditor, "store_contamination_audit", fail_to_store)
    with pytest.raises(RuntimeError, match="fixture storage failure"):
        auditor._run_impl()
    conn.rollback()

    with conn.cursor() as cur:
        cur.execute("SELECT resolved FROM data_contamination_audit_logs WHERE id=%s", (old_id,))
        assert cur.fetchone() == (False,)


def test_ticket_evidence_uses_exact_references(audit_database, monkeypatch):
    from scripts.business_time import business_now
    from scripts.jobs import validate_evidence_chain as audit

    conn = audit_database
    monkeypatch.setattr(audit, "get_db", lambda: nullcontext(conn))
    monkeypatch.setattr(
        audit, "business_now", lambda: business_now(datetime(2026, 7, 22, 10, 30, tzinfo=UTC))
    )
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE simulation_tickets AS SELECT 1 id, 2 budget_plan_id, now() created_at;
            CREATE TABLE simulation_ticket_items AS SELECT 1 ticket_id, 2 id, 3 odds_snapshot_id,
                4 model_prediction_id, 5 match_id, 'spf' play_type,'3' option_code,
                2.1 sp_value, 6 feature_snapshot_id;
            CREATE TABLE official_odds_snapshots AS SELECT 3 id,5 match_id,'spf' play_type,
                'h' option_code,2.1 sp_value,1 handicap,timestamp '2026-07-22 17:45' snapshot_time;
            CREATE TABLE model_predictions AS SELECT 4 id, 5 match_id, 7 model_version_id, '{}'::jsonb uncertainty_reason,
                6 feature_snapshot_id,'spf' play_type,'3' option_code, 99 odds_snapshot_id,
                timestamp '2026-07-22 17:30' predict_time;
            CREATE TABLE model_versions AS SELECT 7 id, false is_active;
            CREATE TABLE match_feature_snapshots AS SELECT 6 id,5 match_id,
                timestamp '2026-07-22 17:00' snapshot_time;
            INSERT INTO match_feature_snapshots VALUES (8,5,'2026-07-22 17:29');
        """)
        assert audit._run_impl()["complete_chains"] == 1
        cur.execute("""SELECT feature_snapshot_id,feature_snapshot_age_seconds,odds_snapshot_age_seconds,
                      model_version_is_current,chain_details->'model_version_is_active'
                      FROM evidence_chain_audit_logs""")
        assert cur.fetchall() == [(6, 1800, 2700, True, False)]
        for change, reason in [
            (
                "UPDATE match_feature_snapshots SET snapshot_time='2026-07-22 17:31' WHERE id=6",
                "feature_snapshot_invalid",
            ),
            ("DELETE FROM match_feature_snapshots WHERE id=6", "feature_snapshot_invalid"),
            (
                "UPDATE simulation_ticket_items SET feature_snapshot_id=8",
                "feature_snapshot_invalid",
            ),
            ("DELETE FROM model_versions", "model_version_invalid"),
            ("UPDATE model_predictions SET match_id=999", "model_prediction_invalid"),
            ("UPDATE official_odds_snapshots SET option_code='a'", "odds_snapshot_invalid"),
            ("UPDATE official_odds_snapshots SET sp_value=2.2", "odds_snapshot_invalid"),
        ]:
            cur.execute(change)
            assert audit._run_impl(dry_run=True)["broken_details"] == [
                {"ticket_id": 1, "broken_link": reason}
            ]
            conn.rollback()
        cur.execute("SELECT count(*) FROM evidence_chain_audit_logs")
        assert cur.fetchone() == (1,)

        from scripts.ops_storage import get_evidence_chain_stats

        audit._run_impl()
        stats = get_evidence_chain_stats(conn)
        assert stats["complete_chains"] == stats["total_audited"] == 1
        cur.execute("""
            UPDATE simulation_ticket_items SET play_type='rqspf';
            UPDATE model_predictions SET play_type='rqspf';
            UPDATE official_odds_snapshots SET play_type='rqspf';
            INSERT INTO official_odds_snapshots VALUES(99,5,'rqspf','h',2,1,'2026-07-22 17:20');
        """)
        assert audit._run_impl(dry_run=True)["complete_chains"] == 1
        cur.execute("UPDATE official_odds_snapshots SET handicap=-1 WHERE id=3")
        assert audit._run_impl()["broken_details"] == [
            {"ticket_id": 1, "broken_link": "handicap_invalid"}
        ]
        assert get_evidence_chain_stats(conn)["completeness_rate"] == 0
