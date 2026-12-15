"""Explicit isolated PG16 fixtures; no production, providers or cache services."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from threading import Barrier

import psycopg2
import pytest

from scripts.data_contracts import AcquisitionStatus
from scripts.observation_storage import record_acquisition_failure
from tests.test_computation import test_observation_postgres as obs

connect = obs.connect
pg = obs.pg
match_id = obs.match_id


def query(conn, sql, args=()):
    with conn.cursor() as cur:
        cur.execute(sql, args)
        return cur.fetchall() if cur.description else None


def seed(pg, mid):
    ref = obs.write(pg, mid)
    pg.commit()
    return ref


def head(pg, mid):
    rows = query(
        pg,
        "SELECT input_version,last_check_id FROM prediction_input_dirty_matches WHERE match_id=%s",
        (mid,),
    )
    return rows[0] if rows else None


def test_fact_and_notification_commit_and_rollback_together(pg, connect, match_id):
    first = obs.write(pg, match_id)
    assert head(pg, match_id) == (1, first["check_id"])
    with closing(connect()) as other:
        assert head(other, match_id) is None
        other.rollback()
    pg.rollback()
    assert head(pg, match_id) is None
    assert query(pg, "SELECT id FROM observation_streams WHERE match_id=%s", (match_id,)) == []
    pg.rollback()
    second = seed(pg, match_id)
    assert head(pg, match_id) == (1, second["check_id"])
    obs.write(pg, match_id, value=999)
    pg.rollback()
    assert head(pg, match_id) == (1, second["check_id"])


@pytest.mark.parametrize("kind", ["source_observation", "candidate", "research_reconstruction"])
def test_same_content_refresh_notifies_without_new_revision(pg, match_id, kind):
    first = obs.write(pg, match_id, evidence_kind=kind)
    pg.commit()
    second = obs.write(pg, match_id, evidence_kind=kind)
    pg.commit()
    assert first["revision_id"] == second["revision_id"]
    assert head(pg, match_id) == (2, second["check_id"])


@pytest.mark.parametrize("status", [s for s in AcquisitionStatus if s != AcquisitionStatus.SUCCESS])
def test_failure_quota_and_recovery_each_notify(pg, match_id, status):
    first = seed(pg, match_id)
    check = record_acquisition_failure(
        pg,
        match_id=match_id,
        source_id="open_meteo",
        domain="weather",
        subject_key="forecast",
        status=status,
        acquired_at=datetime.now(UTC),
    )
    pg.commit()
    assert head(pg, match_id) == (2, check)
    recovered = seed(pg, match_id)
    assert recovered["revision_id"] == first["revision_id"]
    assert head(pg, match_id) == (3, recovered["check_id"])


def test_notification_failure_rolls_back_fact_write(pg, match_id):
    seed(pg, match_id)
    before = head(pg, match_id)
    # Overflow the bounded counter in a rolled-back fault transaction.
    query(pg, "SAVEPOINT fixture_fault")
    query(
        pg,
        "UPDATE prediction_input_dirty_matches SET input_version=9223372036854775807 "
        "WHERE match_id=%s",
        (match_id,),
    )
    with pytest.raises(psycopg2.errors.NumericValueOutOfRange):
        obs.write(pg, match_id, value=999)
    query(pg, "ROLLBACK TO SAVEPOINT fixture_fault")
    assert head(pg, match_id) == before
    assert query(
        pg,
        "SELECT count(*) FROM observation_revisions r JOIN observation_streams s "
        "ON s.id=r.stream_id WHERE s.match_id=%s",
        (match_id,),
    ) == [(1,)]


def test_concurrent_source_receipts_have_no_lost_increment(pg, connect, match_id):
    barrier = Barrier(4)

    def append(_):
        with closing(connect()) as conn:
            barrier.wait(timeout=5)
            ref = obs.write(conn, match_id)
            conn.commit()
            return ref

    with ThreadPoolExecutor(max_workers=4) as pool:
        refs = list(pool.map(append, range(4)))
    assert head(pg, match_id)[0] == 4
    assert len({r["revision_id"] for r in refs}) == 1
    assert len({r["check_id"] for r in refs}) == 4


def test_writer_notifies_without_queue_update_permission_and_reader_cannot_write(pg, match_id):
    query(pg, "SET ROLE fqp_observation_writer")
    ref = obs.write(pg, match_id)
    pg.commit()
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        query(pg, "UPDATE prediction_input_dirty_matches SET input_version=input_version+1")
    pg.rollback()
    query(pg, "RESET ROLE")
    query(pg, "SET ROLE fqp_observation_reader")
    assert head(pg, match_id) == (1, ref["check_id"])
    with pytest.raises(psycopg2.errors.InsufficientPrivilege):
        query(pg, "UPDATE prediction_input_dirty_matches SET input_version=1 WHERE false")
    pg.rollback()
    query(pg, "RESET ROLE")


def test_trigger_security_and_queue_constraints_are_validated(pg):
    row = query(
        pg,
        "SELECT prosecdef,proconfig,has_function_privilege('fqp_observation_writer',"
        "'notify_prediction_input_update()','EXECUTE') FROM pg_proc "
        "WHERE oid='notify_prediction_input_update()'::regprocedure",
    )[0]
    assert row == (True, ["search_path=pg_catalog"], False)
    rows = query(
        pg,
        "SELECT convalidated FROM pg_constraint WHERE conrelid=ANY(ARRAY["
        "'prediction_input_dirty_matches'::regclass,'prediction_input_consumers'::regclass,"
        "'prediction_input_consumptions'::regclass])",
    )
    assert len(rows) >= 12 and all(r[0] for r in rows)


def test_trigger_security_boundary(pg):
    row = query(
        pg,
        "SELECT prosecdef,proconfig,has_function_privilege('fqp_observation_writer',oid,'EXECUTE') "
        "FROM pg_proc WHERE oid='notify_prediction_official_update()'::regprocedure",
    )[0]
    assert row == (True, ["search_path=pg_catalog"], False)
