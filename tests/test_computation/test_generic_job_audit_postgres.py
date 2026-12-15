"""Generic audit lifecycle against schema13 in an isolated local PostgreSQL."""

from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Barrier
from urllib.parse import urlparse
from uuid import uuid4

import psycopg2
import pytest
from psycopg2 import sql

from scripts import agent_storage as storage
from scripts import prediction_statistics as counts
from scripts.agents import task_queue
from scripts.jobs.run_scheduler import _audited_job


@pytest.fixture
def database(monkeypatch):
    dsn = os.environ.get("FQP_AUDIT_TEST_DATABASE_URL", "")
    if not dsn:
        pytest.skip("set FQP_AUDIT_TEST_DATABASE_URL to an isolated local audit database")
    parsed = urlparse(dsn)
    assert parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    assert parsed.path.lstrip("/").startswith("fqp_audit_test_")
    root = Path(__file__).resolve().parents[2]
    conn = psycopg2.connect(dsn)
    schema = f"generic_audit_{uuid4().hex}"
    created_role = False
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_roles WHERE rolname='fqp'")
            if cur.fetchone() is None:
                cur.execute("CREATE ROLE fqp NOLOGIN")
                created_role = True
            cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
            source = (root / "sql/13_multi_agent_codex_schema.sql").read_text()
            cur.execute(
                re.search(r"CREATE TABLE IF NOT EXISTS ai_job_runs \([\s\S]*?\n\);", source)[0]
            )
            cur.execute((root / "sql/116_job_retry_lineage.sql").read_text())
            cur.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO fqp").format(sql.Identifier(schema)))
            cur.execute("GRANT SELECT,INSERT,UPDATE ON ai_job_runs TO fqp")
            cur.execute("GRANT USAGE ON SEQUENCE ai_job_runs_id_seq TO fqp")
        conn.commit()

        def connect():
            runtime = psycopg2.connect(
                dsn, options="-c statement_timeout=5000 -c lock_timeout=2000"
            )
            with runtime.cursor() as cur:
                cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
                cur.execute("SET ROLE fqp")
                cur.execute("SET TIME ZONE 'Asia/Shanghai'")
            runtime.commit()
            return runtime

        @contextmanager
        def get_db():
            with closing(connect()) as runtime:
                yield runtime

        monkeypatch.setattr(task_queue, "get_db", get_db)
        monkeypatch.setattr(counts, "get_db", get_db)
        monkeypatch.setattr("apps.backend.src.db.get_db", get_db)
        yield conn, connect
    finally:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("SET search_path TO public")
            cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
            if created_role:
                cur.execute("DROP ROLE fqp")
        conn.commit()
        conn.close()


def state(conn, run_id):
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM ai_job_runs WHERE id=%s", (run_id,))
        return cur.fetchone()


def start(conn, code="official_odds_snapshot"):
    return storage.start_job_run(conn, {"job_code": code})


@pytest.mark.parametrize(
    "returned,terminal",
    [
        ({"status": "ok"}, "completed"),
        ({"status": "error", "error": "missing fixture dependency"}, "failed"),
        ({"status": "partial"}, "failed"),
        ({"status": "skipped", "reason": "no candidates"}, "skipped"),
        ({"status": "no_data"}, "skipped"),
    ],
)
def test_scheduler_returned_status_is_persisted_without_closing_another_owner(
    database, returned, terminal
):
    conn, _ = database
    original_id = start(conn, code="fixture")
    original = state(conn, original_id)
    _audited_job("fixture", "固定样本", "qa_agent", lambda: returned)()
    conn.rollback()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT status,error_message,finished_at,output_refs FROM ai_job_runs WHERE id<>%s",
            (original_id,),
        )
        status, error, finished, refs = cur.fetchone()
    assert status == terminal and finished is not None
    assert (error is not None) == (terminal == "failed")
    assert str(returned) in refs["result"]
    assert state(conn, original_id) == original


@pytest.mark.parametrize("entry", ["tracked", "scheduler_ok", "scheduler_failed"])
def test_new_execution_never_closes_an_existing_live_same_code_run(database, entry):
    conn, connect = database
    with closing(connect()) as active:
        run_id = start(active)
        before = state(conn, run_id)
        if entry == "tracked":
            second = task_queue.start_tracked_job("official_odds_snapshot", "data_agent", {})
            assert second != run_id
            assert state(conn, second)[8] == "running"
            task_queue.finish_tracked_job(second, "completed", {"new": 1})
        else:

            def execute():
                assert state(conn, run_id) == before
                if entry == "scheduler_failed":
                    raise ValueError("fixed business failure")
                return {"fixed": 1}

            _audited_job("official_odds_snapshot", "fixed", "data_agent", execute)()
            with conn.cursor() as cur:
                cur.execute("SELECT status,error_message FROM ai_job_runs WHERE id<>%s", (run_id,))
                assert cur.fetchone() == (
                    ("failed", "fixed business failure")
                    if entry == "scheduler_failed"
                    else ("completed", None)
                )
        assert state(conn, run_id) == before
        assert storage.finish_job_run(active, run_id, "completed", {"original": 7}) is True


@pytest.mark.parametrize("status", ["completed", "failed", "cancelled", "ok", "dry_run", "skipped"])
def test_late_failure_or_success_does_not_overwrite_terminal_facts(database, status):
    conn, connect = database
    with closing(connect()) as writer:
        run_id = start(writer)
        assert storage.finish_job_run(writer, run_id, status, {"saved": 7}, "original") is True
        before = state(conn, run_id)
        for late_status in ("failed", "completed"):
            assert storage.finish_job_run(writer, run_id, late_status, {"lost": 9}, "late") is False
            assert state(conn, run_id) == before
        assert storage.finish_job_run(writer, run_id + 1000, "failed") is False


@pytest.mark.parametrize("started", ["now()-interval '30 days'", "now()+interval '1 hour'", "NULL"])
def test_unrepresentable_duration_does_not_block_terminal_write(database, started):
    conn, connect = database
    with closing(connect()) as writer:
        run_id = start(writer)
        with writer.cursor() as cur:
            cur.execute(
                sql.SQL("UPDATE ai_job_runs SET started_at={} WHERE id=%s").format(
                    sql.SQL(started)
                ),
                (run_id,),
            )
        writer.commit()
        assert storage.finish_job_run(writer, run_id, "failed", error="fixed") is True
        with conn.cursor() as cur:
            cur.execute(
                "SELECT status,duration_ms,finished_at IS NOT NULL FROM ai_job_runs WHERE id=%s",
                (run_id,),
            )
            assert cur.fetchone() == ("failed", None, True)


def test_finish_clock_includes_time_spent_in_an_existing_transaction(database):
    conn, connect = database
    with closing(connect()) as writer:
        run_id = start(writer)
        with writer.cursor() as cur:
            cur.execute("SELECT now()::timestamp,pg_sleep(0.03)")
            transaction_start = cur.fetchone()[0]
        assert storage.finish_job_run(writer, run_id, "completed") is True
        with conn.cursor() as cur:
            cur.execute("SELECT finished_at,duration_ms FROM ai_job_runs WHERE id=%s", (run_id,))
            finished, duration = cur.fetchone()
            assert (finished - transaction_start).total_seconds() >= 0.025
            assert duration >= 25


def test_concurrent_finish_has_one_winner_without_mixing_status_and_output(database):
    conn, connect = database
    run_id = start(conn)
    barrier = Barrier(2)

    def finish(status):
        with closing(connect()) as writer:
            barrier.wait(timeout=5)
            return status, storage.finish_job_run(
                writer, run_id, status, {"winner": status}, status
            )

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(finish, ["completed", "failed"]))
    assert sum(won for _, won in results) == 1
    winner = next(status for status, won in results if won)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT status,output_refs,error_message FROM ai_job_runs WHERE id=%s", (run_id,)
        )
        assert cur.fetchone() == (winner, {"winner": winner}, winner)


def test_successful_commit_acknowledgement_loss_cannot_relabel_saved_result(database):
    conn, connect = database
    with closing(connect()) as writer:
        run_id = start(writer)

        class LostAcknowledgement:
            def cursor(self):
                return writer.cursor()

            def commit(self):
                writer.commit()
                raise psycopg2.OperationalError("fixed lost commit acknowledgement")

        with pytest.raises(psycopg2.OperationalError, match="lost commit acknowledgement"):
            storage.finish_job_run(LostAcknowledgement(), run_id, "completed", {"saved": 7})
        before = state(conn, run_id)
        assert storage.finish_job_run(writer, run_id, "failed", error="late cleanup") is False
        assert state(conn, run_id) == before


def test_failed_commit_leaves_running_audit_until_explicit_failure_finish(database):
    conn, connect = database
    run_id = start(conn)
    with conn.cursor() as cur:
        cur.execute("""CREATE FUNCTION reject_finish() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN IF NEW.status='completed' THEN RAISE EXCEPTION 'fixed commit failure'; END IF;
            RETURN NEW; END $$""")
        cur.execute("""CREATE CONSTRAINT TRIGGER reject_finish AFTER UPDATE ON ai_job_runs
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION reject_finish()""")
    conn.commit()
    before = state(conn, run_id)
    with closing(connect()) as writer:
        with pytest.raises(psycopg2.errors.RaiseException, match="fixed commit failure"):
            storage.finish_job_run(writer, run_id, "completed", {"must_not_persist": 9})
        writer.rollback()
        assert state(conn, run_id) == before
        assert (
            storage.finish_job_run(writer, run_id, "failed", error="fixed commit failure") is True
        )
    with conn.cursor() as cur:
        cur.execute(
            "SELECT status,output_refs,error_message FROM ai_job_runs WHERE id=%s", (run_id,)
        )
        assert cur.fetchone() == ("failed", None, "fixed commit failure")


def test_count_lock_keeps_concurrency_control_without_relabeling_unowned_history(
    database, monkeypatch
):
    conn, connect = database
    old_id = start(conn, counts.JOB_CODE)
    before = state(conn, old_id)
    fixed = {
        "total": 7,
        "scope": counts.COUNT_SCOPE,
        "data_as_of": "2026-10-26T00:00:00+00:00",
        "computed_at": "2026-10-26T00:00:00+00:00",
    }
    calls = []

    def compute(_conn):
        calls.append(True)
        return {
            "prediction_count": fixed,
            "prediction_summary": {
                "scope": counts.PREDICTION_SUMMARY_SCOPE,
                "total": 7,
                "positive_ev_count": 0,
                "avg_confidence": None,
                "model_count": 1,
                "latest_predict_time": None,
                "data_as_of": fixed["data_as_of"],
                "computed_at": fixed["computed_at"],
            },
        }

    monkeypatch.setattr(counts, "compute_prediction_snapshots", compute)
    with closing(connect()) as owner:
        with owner.cursor() as cur:
            cur.execute("SELECT pg_advisory_xact_lock(%s,%s)", (913201, 114))
        assert counts.refresh_prediction_count()["status"] == "skipped"
        assert calls == []
        assert state(conn, old_id) == before
        owner.rollback()
    assert counts.refresh_prediction_count() == {"status": "ok", **fixed}
    assert len(calls) == 1
    assert state(conn, old_id) == before


def test_database_enforces_unique_parent_and_foreign_key_even_for_direct_writers(database):
    conn, connect = database
    parent = start(conn)
    storage.finish_job_run(conn, parent, "failed")
    child = start(conn)
    with conn.cursor() as cur:
        cur.execute("UPDATE ai_job_runs SET retry_of_run_id=%s WHERE id=%s", (parent, child))
    conn.commit()
    with closing(connect()) as writer:
        for query, params, error in [
            (
                "UPDATE ai_job_runs SET retry_of_run_id=%s WHERE id=%s",
                (parent, parent),
                psycopg2.errors.CheckViolation,
            ),
            (
                "UPDATE ai_job_runs SET retry_of_run_id=%s WHERE id=%s",
                (9999999, child),
                psycopg2.errors.ForeignKeyViolation,
            ),
            (
                """INSERT INTO ai_job_runs (job_code,job_name,owner_agent,status,retry_of_run_id)
                VALUES ('fixed','fixed','qa','running',%s)""",
                (parent,),
                psycopg2.errors.UniqueViolation,
            ),
        ]:
            with pytest.raises(error), writer.cursor() as cur:
                cur.execute(query, params)
            writer.rollback()


def test_migration_preserves_existing_unlinked_audit_history(database):
    conn, connect = database
    root = Path(__file__).resolve().parents[2]
    schema = f"legacy_retry_{uuid4().hex}"
    conn.rollback()
    try:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            cur.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
            source = (root / "sql/13_multi_agent_codex_schema.sql").read_text()
            cur.execute(
                re.search(r"CREATE TABLE IF NOT EXISTS ai_job_runs \([\s\S]*?\n\);", source)[0]
            )
            cur.execute("""INSERT INTO ai_job_runs (job_code,job_name,owner_agent,status,
                retry_count,output_refs,error_message,started_at,finished_at)
                SELECT 'fixed','fixed','qa', CASE WHEN n%2=0 THEN 'running' ELSE 'failed' END,
                    n%3,'{"saved":7}'::jsonb,'legacy',now()-interval '30 days',now()
                FROM generate_series(1,3000) n""")
            cur.execute("SELECT row_to_json(j) FROM ai_job_runs j ORDER BY id")
            before = [row[0] for row in cur.fetchall()]
            cur.execute((root / "sql/116_job_retry_lineage.sql").read_text())
            cur.execute("SELECT row_to_json(j) FROM ai_job_runs j ORDER BY id")
            after = [row[0] for row in cur.fetchall()]
            assert len(after) == 3000
            assert all(row.pop("retry_of_run_id") is None for row in after)
            assert after == before
            cur.execute(
                "SELECT indisunique,indisvalid,indisready FROM pg_index WHERE indexrelid='idx_ai_job_runs_retry_parent'::regclass"
            )
            assert cur.fetchone() == (True, True, True)
            cur.execute(
                "SELECT convalidated FROM pg_constraint WHERE conrelid='ai_job_runs'::regclass"
            )
            assert all(row[0] for row in cur.fetchall())
        conn.commit()
    finally:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        conn.commit()
