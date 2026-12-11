"""Complete real-ticket writes must survive failures without partial purchases."""

from __future__ import annotations

import os
from contextlib import contextmanager, nullcontext
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import psycopg2
import pytest
from fastapi.testclient import TestClient
from psycopg2 import sql

from apps.backend.src.app import create_app
from apps.backend.src.routers import betting, ops, predictions, tickets, time_machine
from apps.backend.src.services.read_performance import ReadProbe, TimedConnection
from scripts.daily_decision_storage import upsert_agent_daily_decision
from scripts.jobs import run_recommendation_candidate, settle_tickets
from scripts.jobs.settlement_repairs import repair_legacy_real_settlements
from scripts.sporttery_sales import get_sporttery_sales_window
from scripts.ticket_settlement import settle_ticket_atomically


@pytest.fixture
def ticket_database(monkeypatch):
    dsn = os.environ.get("FQP_AUDIT_TEST_DATABASE_URL", "")
    if not dsn:
        pytest.skip("set FQP_AUDIT_TEST_DATABASE_URL to a disposable local audit database")
    parsed = urlparse(dsn)
    assert parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    assert parsed.path.lstrip("/").startswith("fqp_audit_test_")
    conn = psycopg2.connect(dsn, options="-c statement_timeout=5000 -c lock_timeout=1000")
    schema = f"ticket_{uuid4().hex}"
    root = Path(__file__).resolve().parents[2]
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
            cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
            cur.execute("CREATE TABLE model_predictions (id BIGINT PRIMARY KEY)")
            for migration in (
                "01_core_official_schema.sql",
                "04_recommendation_ticket_schema.sql",
                "13_multi_agent_codex_schema.sql",
                "21_simulator_schema.sql",
                "30_simulation_ticket_runtime_columns.sql",
                "34_official_odds_capture_batches.sql",
                "39_unified_ticket_numbers.sql",
                "68_time_machine_ticket_evidence.sql",
                "104_ticket_settlement_identity.sql",
                "140_real_ticket_dan.sql",
            ):
                cur.execute((root / "sql" / migration).read_text())
            cur.execute("""
                INSERT INTO official_matches (
                    id, business_date, official_match_code, source_match_id,
                    league_name, home_team_name, away_team_name, kickoff_time
                ) VALUES
                    (1,'2020-01-01','周三001','match-1','联赛','主一','客一','2020-01-01 18:00'),
                    (2,'2020-01-02','周四001','match-2','联赛','主二','客二','2020-01-02 18:00');
                INSERT INTO official_odds_snapshots (
                    id,match_id,snapshot_time,play_type,option_code,option_name,sp_value,handicap
                ) VALUES
                    (101,1,'2020-01-01 00:00','rqspf','0','客胜',2.5,-2),
                    (102,2,'2020-01-02 00:00','spf','0','客胜',2.5,NULL);
                """)
            cur.execute(
                "INSERT INTO bankroll_accounts (account_type, current_balance) VALUES ('real', 100)"
            )
        conn.autocommit = False

        @contextmanager
        def database():
            try:
                yield conn
            finally:
                conn.rollback()

        for module in (betting, ops, predictions, tickets, time_machine):
            monkeypatch.setattr(module, "get_db", database)
        monkeypatch.setenv("FQP_AUTH_MODE", "none")
        with TestClient(create_app(), raise_server_exceptions=False) as client:
            yield conn, client
    finally:
        conn.rollback()
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SET search_path TO public")
            cur.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        conn.close()


def items():
    return [
        {
            "match_id": mid,
            "play_type": "spf",
            "option_code": "0",
            "option_name": "客胜",
            "sp_value": 2.5,
            "odds_snapshot_id": 100 + mid,
            "odds_source": "official_pre_close",
        }
        for mid in (1, 2)
    ]


def test_agent_ticket_count_stays_exact_on_full_empty_and_count_only_pages(ticket_database):
    conn, client = ticket_database
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO simulation_tickets
                (id, strategy_pool, ticket_type, pass_type, suggested_stake, ticket_status, created_at)
            SELECT n, 'agent', 'single', 'single', 2,
                   CASE WHEN n <= 53 THEN 'generated' ELSE 'settled' END, '2026-11-25 10:00'
            FROM generate_series(1,54) n;
            INSERT INTO simulation_ticket_items
                (ticket_id, match_id, play_type, option_code, option_name, sp_value)
            VALUES (53,1,'spf','3','胜',2.5),(53,2,'spf','1','平',3.5);
        """)
    conn.commit()

    url = "/api/tickets?status=generated"
    first = client.get(f"{url}&limit=50").json()
    assert first["total"] == 53
    assert [ticket["id"] for ticket in first["tickets"]] == list(range(53, 3, -1))
    assert first["tickets"][0]["item_count"] == 2
    assert first["tickets"][1]["item_count"] == 0
    tail = client.get(f"{url}&limit=50&offset=50").json()
    assert tail["total"] == 53
    assert [ticket["id"] for ticket in tail["tickets"]] == [3, 2, 1]
    assert client.get(f"{url}&limit=5&offset=53").json() == {"tickets": [], "total": 53}
    assert client.get(f"{url}&limit=0").json() == {"tickets": [], "total": 53}
    assert client.get("/api/tickets?status=invalidated").json() == {"tickets": [], "total": 0}


def test_old_recommendation_detail_and_settled_invalidation(ticket_database):
    conn, client = ticket_database
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO simulation_tickets
                (id,ticket_status,ticket_type,pass_type,strategy_pool,suggested_stake,created_at)
            SELECT n, CASE WHEN n = 1 THEN 'settled' ELSE 'generated' END,
                   'single','single','single',2,'2026-11-25 10:00'
            FROM generate_series(1,202) n;
            INSERT INTO ticket_settlements(ticket_source, ticket_id, prize_amount)
            VALUES ('simulation', 1, 12), ('simulation', 2, 8);
            """)
    conn.commit()

    assert client.get("/api/recommendations/tickets/1").json()["id"] == 1
    assert client.get("/api/recommendations/tickets/999").status_code == 404
    assert client.post("/api/recommendations/1/invalidate").status_code == 409
    assert client.post("/api/recommendations/2/invalidate").status_code == 409
    assert client.post("/api/recommendations/3/invalidate").json()["status"] == "ok"
    assert client.get("/api/recommendations/tickets/3").json()["status"] == "invalidated"


def test_live_recommendation_disappears_if_the_latest_handicap_changes(ticket_database):
    conn, client = ticket_database
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE model_versions (id BIGINT PRIMARY KEY, model_name TEXT);
            CREATE TABLE match_feature_snapshots (id BIGINT PRIMARY KEY, data_completeness_score NUMERIC);
            ALTER TABLE model_predictions
                ADD match_id BIGINT, ADD model_version_id BIGINT,
                ADD feature_snapshot_id BIGINT, ADD odds_snapshot_id BIGINT,
                ADD play_type TEXT, ADD predict_time TIMESTAMP,
                ADD validation_status TEXT, ADD uncertainty_reason JSONB;
            UPDATE official_matches SET kickoff_time =
                timezone('Asia/Shanghai', statement_timestamp()) + INTERVAL '2 hours' WHERE id=1;
            INSERT INTO model_versions VALUES (1,'elo_rating');
            INSERT INTO match_feature_snapshots VALUES (1,90);
            INSERT INTO model_predictions VALUES (
                1,1,1,1,101,'rqspf','2020-01-01 00:01','valid',
                '{"model_independent":true,"handicap":-2}'
            );
            INSERT INTO official_markets (match_id,play_type,is_open) VALUES (1,'rqspf',true);
            INSERT INTO simulation_tickets (
                id,ticket_status,ticket_type,pass_type,strategy_pool,suggested_stake
            ) VALUES (1,'generated','training_observation','single','observation',2);
            INSERT INTO simulation_ticket_items (
                ticket_id,match_id,model_prediction_id,play_type,option_code,option_name,
                sp_value,model_probability,confidence_score
            ) VALUES (1,1,1,'rqspf','0','负',2.3,0.6,0.7);
            INSERT INTO official_odds_snapshots (
                match_id,snapshot_time,play_type,option_code,option_name,sp_value,handicap,is_open
            )
            SELECT 1, timezone('Asia/Shanghai', statement_timestamp())-INTERVAL '5 minutes',
                   'rqspf', code, code, sp, -2, true
            FROM (VALUES ('h',2.4),('d',3.2),('a',2.5)) odds(code,sp);
            """)
    conn.commit()

    url = "/api/recommendations/live"
    observed = client.get(url)
    assert observed.status_code == 200, observed.text
    assert observed.json()["total"] == 0
    with conn.cursor() as cur:
        cur.execute("""
            UPDATE simulation_tickets SET
                ticket_type='virtual_recommendation', strategy_pool='agent_virtual_recommendation';
            UPDATE simulation_ticket_items SET play_type='spf';
            UPDATE model_predictions SET play_type='spf';
            UPDATE official_markets SET play_type='spf';
            UPDATE official_odds_snapshots SET play_type='spf', handicap=NULL
            WHERE match_id=1 AND handicap=-2 AND option_code IN ('h','d','a');
            UPDATE official_odds_snapshots SET is_open=false
            WHERE match_id=1 AND play_type='spf' AND option_code='d';
            """)
    conn.commit()
    assert client.get(url).json()["total"] == 0

    with conn.cursor() as cur:
        cur.execute("""
            UPDATE simulation_ticket_items SET play_type='rqspf';
            UPDATE model_predictions SET play_type='rqspf';
            UPDATE official_markets SET play_type='rqspf';
            UPDATE official_odds_snapshots SET play_type='rqspf', handicap=-2, is_open=true
            WHERE match_id=1 AND play_type='spf';
            """)
    conn.commit()
    released = client.get("/api/recommendations/live")
    assert released.status_code == 200, released.text
    assert released.json()["total"] == 1
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO official_odds_snapshots (
                match_id,snapshot_time,play_type,option_code,option_name,sp_value,handicap,is_open
            ) VALUES (1,timezone('Asia/Shanghai', statement_timestamp()),'rqspf','a','负',3,-1,true)
            """)
    conn.commit()
    assert client.get("/api/recommendations/live").json()["total"] == 0


def test_daily_recommendations_use_plan_date_and_half_open_beijing_day_for_legacy_tickets(
    ticket_database, monkeypatch
):
    conn, client = ticket_database
    monkeypatch.setenv("FQP_TIMEZONE", "Asia/Shanghai")
    monkeypatch.setattr(predictions, "business_today", lambda: date(2026, 11, 25))
    with conn.cursor() as cur:
        # The plan date is authoritative when known. Legacy ticket timestamps
        # are naive UTC even when the SQL session uses a different timezone.
        cur.execute("""
            SET TIME ZONE 'America/Los_Angeles';
            INSERT INTO daily_budget_plans (id, plan_date) VALUES (1,'2026-11-24'), (2,'2026-11-25');
            INSERT INTO simulation_tickets
                (id, budget_plan_id, strategy_pool, ticket_type, pass_type, suggested_stake, created_at)
            VALUES (1,1,'agent','single','single',2,'2026-11-24 16:01'),
                   (2,2,'agent','single','single',2,'2026-11-25 16:01'),
                   (3,NULL,'legacy','single','single',2,'2026-11-24 15:59:59'),
                   (4,NULL,'legacy','single','single',2,'2026-11-24 16:00:00'),
                   (5,NULL,'legacy','single','single',2,'2026-11-25 15:59:59'),
                   (6,NULL,'legacy','single','single',2,'2026-11-25 16:00:00');
        """)
    conn.commit()

    url = "/api/recommendations/daily"
    historic = client.get(url, params={"date": "2026-11-24"}).json()
    assert historic["date"] == "2026-11-24"
    assert historic["total"] == 2
    assert [ticket["id"] for ticket in historic["tickets"]] == [1, 3]
    current = client.get(url, params={"date": "2026-11-25", "limit": 1, "offset": 1}).json()
    assert current["total"] == 3
    assert [ticket["id"] for ticket in current["tickets"]] == [5]
    assert client.get(url, params={"limit": 1, "offset": 1}).json() == current
    following = client.get(url, params={"date": "2026-11-26"}).json()
    assert [ticket["id"] for ticket in following["tickets"]] == [6]
    assert client.get(url, params={"date": "2026-11-27"}).json() == {
        "date": "2026-11-27",
        "tickets": [],
        "total": 0,
    }


def test_recommendation_zero_ticket_reason_and_sales_alerts_follow_real_collections(
    ticket_database, monkeypatch
):
    conn, client = ticket_database
    now = datetime(2026, 12, 10, 12, 35, tzinfo=UTC)
    monkeypatch.setenv("FQP_TIMEZONE", "Asia/Shanghai")
    monkeypatch.setenv("OFFICIAL_SOURCE_ENABLED", "true")
    for module in (ops, predictions):
        monkeypatch.setattr(
            module, "get_sporttery_sales_window", lambda: get_sporttery_sales_window(now)
        )
    monkeypatch.setattr(run_recommendation_candidate, "load_actionable_predictions", lambda *_: [])
    monkeypatch.setattr(
        run_recommendation_candidate, "has_sellable_recommendation_markets", lambda _: False
    )

    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO daily_budget_plans (id, plan_date)
            VALUES (1,'2026-12-09'), (2,'2026-12-10');
            INSERT INTO simulation_tickets
                (id,budget_plan_id,strategy_pool,ticket_type,pass_type,suggested_stake)
            VALUES (1,1,'agent','single','single',2),
                   (2,2,'observation','training_observation','single',2);
            INSERT INTO ai_job_runs
                (job_code,job_name,owner_agent,status,created_at,finished_at,output_refs)
            VALUES ('official_schedule','schedule','data_agent','completed',
                    '2026-12-10 12:28','2026-12-10 12:28','{"matches_found":0}'),
                   ('official_odds_snapshot','odds','data_agent','completed',
                    '2026-12-10 12:34','2026-12-10 12:34','{"matches_due":0}');
            """)
    conn.commit()

    candidates_url = "/api/recommendations/candidates"
    alerts_url = "/api/ops/pipeline"
    empty_market = client.get(candidates_url).json()
    assert empty_market["ticket_state"] == {
        "date": "2026-12-10",
        "total": 0,
        "status": "no_sellable_matches",
        "reason": "暂无符合销售条件的官方在售场次",
    }
    assert client.get(alerts_url).json()["collection_alerts"] == []

    with conn.cursor() as cur:
        cur.execute("""
            UPDATE ai_job_runs SET created_at='2026-12-10 12:10',finished_at='2026-12-10 12:10'
            WHERE job_code='official_schedule';
            INSERT INTO ai_job_runs
                (job_code,job_name,owner_agent,status,created_at,finished_at,output_refs)
            VALUES ('official_schedule','schedule','data_agent','failed',
                    '2026-12-10 12:29','2026-12-10 12:29',NULL),
                   ('official_odds_snapshot','odds','data_agent','failed',
                    '2026-12-10 12:11','2026-12-10 12:11','{"matches_due":2}'),
                   ('official_odds_snapshot','odds','data_agent','completed',
                    '2026-12-10 12:31','2026-12-10 12:31','{"matches_due":2,"matches_complete":1}');
            """)
    conn.commit()

    now = now.replace(minute=29)
    assert client.get(alerts_url).json()["collection_alerts"] == []
    assert client.get(candidates_url).json()["ticket_state"]["status"] == "collection_unavailable"

    now = now.replace(minute=35)
    outage = client.get(candidates_url).json()
    assert outage["ticket_state"]["status"] == "collection_unavailable"
    assert outage["ticket_state"]["total"] == 0
    assert "体彩赛程采集已连续 20 分钟未成功" in outage["ticket_state"]["reason"]
    assert {a["code"] for a in client.get(alerts_url).json()["collection_alerts"]} == {
        "schedule",
        "odds",
    }
    generated = run_recommendation_candidate._generate_daily_tickets(
        conn, 2, get_sporttery_sales_window(now)
    )
    assert generated["quality_status"] == "collection_unavailable"
    upsert_agent_daily_decision(
        conn, date(2026, 12, 10), generated["quality_status"], 0, generated["note"]
    )

    now = now.replace(hour=14)
    assert client.get(alerts_url).json()["collection_alerts"] == []
    closed = client.get(candidates_url).json()["ticket_state"]
    assert closed["status"] == "sales_closed"
    assert generated["note"] in closed["reason"]

    now = now.replace(hour=12)
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO ai_job_runs
                (job_code,job_name,owner_agent,status,created_at,finished_at,output_refs)
            VALUES ('official_schedule','schedule','data_agent','completed',
                    '2026-12-10 12:33','2026-12-10 12:33','{"matches_found":2}'),
                   ('official_odds_snapshot','odds','data_agent','completed',
                    '2026-12-10 12:33','2026-12-10 12:33','{"matches_due":2,"matches_complete":2}');
            """)
    conn.commit()
    monkeypatch.setattr(
        run_recommendation_candidate, "has_sellable_recommendation_markets", lambda _: True
    )
    assert client.get(alerts_url).json()["collection_alerts"] == []
    assert client.get(candidates_url).json()["ticket_state"]["status"] == "waiting_prediction"

    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO simulation_tickets
                (id,budget_plan_id,strategy_pool,ticket_type,pass_type,suggested_stake,created_at)
            VALUES (3,2,'agent','virtual_recommendation','single',2,'2026-12-10 12:34'),
                   (4,NULL,'agent','virtual_recommendation','single',2,'2026-12-09 16:00'),
                   (5,NULL,'agent','single','single',2,'2026-12-10 16:00'),
                   (6,2,'manual','single','single',2,'2026-12-10 12:35');
            """)
    conn.commit()
    ticket_state = client.get(candidates_url).json()["ticket_state"]
    assert ticket_state["status"] == "generated"
    assert ticket_state["total"] == 2


def test_single_match_odds_outage_survives_other_successes_until_that_match_recovers(
    ticket_database, monkeypatch
):
    conn, client = ticket_database
    now = datetime(2026, 12, 10, 12, 35, tzinfo=UTC)
    monkeypatch.setenv("OFFICIAL_SOURCE_ENABLED", "true")
    monkeypatch.setattr(ops, "get_sporttery_sales_window", lambda: get_sporttery_sales_window(now))
    with conn.cursor() as cur:
        cur.execute("""
            SET TIME ZONE 'America/Los_Angeles';
            UPDATE official_matches SET sale_status='selling', match_status='selling',
                kickoff_time='2026-12-10 22:00', sale_stop_time='2026-12-10 21:50';
            INSERT INTO official_odds_capture_batches
                (match_id,scheduled_for,capture_kind,attempted_at,completed_at,status)
            SELECT match_id, at, 'retry', at, at, status FROM (VALUES
                (1,'2026-12-10 12:10+00'::timestamptz,'partial'),
                (2,'2026-12-10 12:14+00','complete'),
                (1,'2026-12-10 12:20+00','failed'),
                (1,'2026-12-10 12:31+00','partial'),
                (2,'2026-12-10 12:33+00','complete'),
                (1,'2026-12-10 12:36+00','complete')
            ) batch(match_id,at,status);
            INSERT INTO ai_job_runs
                (job_code,job_name,owner_agent,status,created_at,finished_at,output_refs)
            VALUES ('official_schedule','schedule','data_agent','completed',
                    '2026-12-10 12:28','2026-12-10 12:28','{}'),
                   ('official_odds_snapshot','odds','data_agent','completed',
                    '2026-12-10 12:31','2026-12-10 12:31','{"matches_due":1,"matches_complete":0}'),
                   ('official_odds_snapshot','odds','data_agent','completed',
                    '2026-12-10 12:33','2026-12-10 12:33','{"matches_due":1,"matches_complete":1}');
            """)
    conn.commit()

    url = "/api/ops/pipeline"
    alerts = client.get(url).json()["collection_alerts"]
    assert len(alerts) == 1
    assert "周三001" in alerts[0]["message"]
    assert "周四001" not in alerts[0]["message"]

    with conn.cursor() as cur:
        cur.execute("UPDATE official_matches SET sale_stop_time='2026-12-10 20:34' WHERE id=1")
    conn.commit()
    assert client.get(url).json()["collection_alerts"] == []

    with conn.cursor() as cur:
        cur.execute("UPDATE official_matches SET sale_stop_time='2026-12-10 21:50' WHERE id=1")
    conn.commit()
    now = now.replace(minute=37)
    assert client.get(url).json()["collection_alerts"] == []


def purchase(client, entry, selections, monkeypatch):
    if entry == "manual":
        return client.post(
            "/api/real-tickets", json={"ticket": {"total_amount": 4}, "items": selections}
        )
    if entry == "betting":
        return client.post(
            "/api/betting/tickets",
            json={
                "source": "real-user",
                "ocr_status": "recognized",
                "ticket_image_url": "/uploads/test.jpg",
                "pass_type": "single",
                "items": selections,
            },
        )
    # Selection resolution already has its own contract tests. Here exercise the
    # real historical route and storage with a controlled server-resolved vector.
    monkeypatch.setattr(time_machine, "_resolve_selections", lambda *_args: selections)
    return client.post(
        "/api/betting/time-machine/tickets",
        json={
            "business_date": "2020-01-01",
            "pass_type": "single",
            "selections": [{"match_id": 1, "play_type": "spf", "option_code": "0"}],
        },
    )


@pytest.mark.parametrize("entry", ["manual", "betting", "historical"])
@pytest.mark.parametrize("failure", ["missing_match", "second_item", "commit"])
def test_all_ticket_entries_roll_back_the_parent_and_items(
    ticket_database, monkeypatch, entry, failure
):
    conn, client = ticket_database
    selections = items()
    if failure == "missing_match":
        selections[1]["match_id"] = 999
    else:
        with conn.cursor() as cur:
            cur.execute("""CREATE FUNCTION reject_item() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN IF NEW.match_id=2 THEN RAISE EXCEPTION 'injected item failure'; END IF;
                RETURN NEW; END $$""")
            if failure == "commit":
                cur.execute("""CREATE CONSTRAINT TRIGGER reject_item_at_commit
                    AFTER INSERT ON real_ticket_items DEFERRABLE INITIALLY DEFERRED
                    FOR EACH ROW EXECUTE FUNCTION reject_item()""")
            else:
                cur.execute("""CREATE TRIGGER reject_second_item BEFORE INSERT ON real_ticket_items
                    FOR EACH ROW EXECUTE FUNCTION reject_item()""")
        conn.commit()

    response = purchase(client, entry, selections, monkeypatch)
    # Check persisted state before status so RED demonstrates the original
    # committed parent rather than merely a difference in error presentation.
    with conn.cursor() as cur:
        cur.execute(
            "SELECT (SELECT count(*) FROM real_tickets), (SELECT count(*) FROM real_ticket_items)"
        )
        assert cur.fetchone() == (0, 0)
    assert response.status_code == (422 if failure == "missing_match" else 500)


@pytest.mark.parametrize(
    ("ticket", "item_update"),
    [
        ({"purchase_time": "invalid-date"}, {}),
        ({}, {"sp_value": 1000000}),  # outside NUMERIC(10,4), on the second item
        ({}, {"option_name": "x" * 129}),
        ({}, {"odds_snapshot_id": 999}),
    ],
)
def test_database_field_errors_are_422_and_leave_no_partial_ticket(
    ticket_database, ticket, item_update
):
    conn, client = ticket_database
    selections = items()
    selections[1].update(item_update)
    response = client.post("/api/real-tickets", json={"ticket": ticket, "items": selections})
    assert response.status_code == 422
    with conn.cursor() as cur:
        cur.execute(
            "SELECT (SELECT count(*) FROM real_tickets), (SELECT count(*) FROM real_ticket_items)"
        )
        assert cur.fetchone() == (0, 0)


def test_zero_values_are_saved_without_becoming_missing(ticket_database):
    conn, client = ticket_database
    response = client.post(
        "/api/real-tickets",
        json={
            "ticket": {"total_amount": 0, "theoretical_max_prize": 0},
            "items": [{"match_id": 1, "option_code": "0", "sp_value": 0}],
        },
    )
    assert response.status_code == 200
    with conn.cursor() as cur:
        cur.execute("""SELECT t.total_amount, t.theoretical_max_prize, i.option_code, i.sp_value
            FROM real_tickets t JOIN real_ticket_items i ON i.real_ticket_id=t.id""")
        assert cur.fetchone() == (0, 0, "0", 0)


@pytest.mark.parametrize("entry", ["manual", "betting", "historical"])
def test_saved_tickets_keep_evidence_and_settle_once_without_deduplicating_purchases(
    ticket_database, monkeypatch, entry
):
    conn, client = ticket_database
    first = purchase(client, entry, items(), monkeypatch)
    second = purchase(client, entry, items(), monkeypatch)
    assert first.status_code == second.status_code == 200
    body = first.json()
    ticket_id = body["ticket_id"] if entry == "manual" else body["legacyId"]
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM real_tickets")
        assert cur.fetchone()[0] == 2
        cur.execute("SELECT count(*) FROM real_ticket_items")
        assert cur.fetchone()[0] == 4
        cur.execute(
            "SELECT option_code, odds_snapshot_id, odds_source FROM real_ticket_items WHERE real_ticket_id=%s ORDER BY id",
            (ticket_id,),
        )
        rows = cur.fetchall()
        assert (
            rows == [("0", 101, "official_pre_close"), ("0", 102, "official_pre_close")]
            if entry != "betting"
            else rows == [("0", None, None), ("0", None, None)]
        )
    settlement = {
        "ticket_source": "real",
        "ticket_id": ticket_id,
        "is_won": True,
        "stake_amount": 4,
        "prize_amount": 10,
        "net_prize": 10,
        "profit_loss": 6,
    }
    assert settle_ticket_atomically(conn, settlement, remark="isolated regression") is True
    assert settle_ticket_atomically(conn, settlement, remark="retry") is False
    with conn.cursor() as cur:
        cur.execute("SELECT current_balance FROM bankroll_accounts WHERE account_type='real'")
        assert cur.fetchone()[0] == 110
        cur.execute("SELECT count(*) FROM ticket_settlements")
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT count(*) FROM bankroll_transactions")
        assert cur.fetchone()[0] == 1
        cur.execute("SELECT settlement_status FROM real_tickets WHERE id=%s", (ticket_id,))
        assert cur.fetchone()[0] == "settled"


def test_settlement_reads_do_not_scale_with_unrelated_official_results(
    ticket_database, monkeypatch
):
    conn, _ = ticket_database
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO real_tickets(id, confirm_status, settlement_status)
                VALUES (1, 'confirmed', 'pending');
            INSERT INTO real_ticket_items(real_ticket_id, match_id, play_type, option_code)
                VALUES (1, 1, 'spf', '3');
            INSERT INTO official_results(match_id, spf_result, result_status)
                VALUES (2, '3', 'confirmed');
            """)
    conn.commit()

    def run_counted():
        probe = ReadProbe("settlement-queue-test", deadline=None)
        monkeypatch.setattr(
            settle_tickets, "get_db", lambda: nullcontext(TimedConnection(conn, probe))
        )
        assert settle_tickets.run()["settled"] == 0
        return probe.statements

    initial_statements = run_counted()
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO official_matches (
                id, business_date, official_match_code, source_match_id,
                league_name, home_team_name, away_team_name, kickoff_time
            ) SELECT n, DATE '2018-01-01' + n, '周一001', 'archive-'||n,
                '联赛', '旧主队', '旧客队', TIMESTAMP '2018-01-01' + n * interval '1 day'
                FROM generate_series(1000, 1249) n;
            INSERT INTO official_results(match_id, spf_result, result_status)
                SELECT n, '3', 'confirmed' FROM generate_series(1000, 1249) n;
            """)
    conn.commit()

    assert run_counted() == initial_statements


def test_settlement_waits_for_every_leg_and_preserves_payouts(ticket_database, monkeypatch):
    conn, _ = ticket_database
    monkeypatch.setattr(settle_tickets, "get_db", lambda: nullcontext(conn))
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO official_results (
                match_id, full_home_goals, full_away_goals, spf_result, result_status
            ) VALUES (1, 1, 0, 'H', 'confirmed'), (2, NULL, NULL, NULL, 'pending');
            INSERT INTO official_odds_snapshots (
                id,match_id,snapshot_time,play_type,option_code,option_name,sp_value,handicap
            ) VALUES
                (103,1,'2020-01-01 00:10','rqspf','1','平',2.4,-1),
                (104,1,'2020-01-01 00:50','rqspf','1','平',2.4,1);
            INSERT INTO simulation_tickets (
                id, strategy_pool, ticket_type, pass_type, suggested_stake, bet_count, ticket_status
            ) VALUES (1,'test','test','2x1',20,2,'activated');
            INSERT INTO simulation_ticket_items (
                ticket_id, match_id, odds_snapshot_id, play_type, option_code, option_name, sp_value
            ) VALUES (1,1,101,'rqspf','a','客',2.5), (1,1,101,'rqspf','H','主',3.0),
                     (1,2,102,'spf','0','客',2.5);
            INSERT INTO simulator_tickets(id,pass_type,total_cost) VALUES (1,'2x1',2);
            INSERT INTO simulator_ticket_items (
                ticket_id,match_id,play_type,option_code,option_name,sp_value,handicap,is_dan
            ) VALUES (1,1,'rqspf','1','平',3,-1,true), (1,2,'spf','0','客',2.5,NULL,false);
            INSERT INTO real_tickets(id,pass_type,total_amount,confirm_status,settlement_status)
                VALUES (1,'2x1',2,'confirmed','settled'), (2,'single',2,'pending','pending');
            INSERT INTO real_ticket_items (
                real_ticket_id,match_id,play_type,option_code,sp_value,created_at
            ) VALUES (1,1,'rqspf','1',2.4,'2020-01-01 00:30'),
                     (1,2,'spf','0',2.5,'2020-01-01 00:30'),
                     (2,1,'spf','3',2,'2020-01-01 00:30');
            INSERT INTO bankroll_accounts(account_type,current_balance)
                VALUES ('simulation',100),('simulator',100);
            """)
    conn.commit()

    waiting = settle_tickets.run()
    assert waiting["settled"] == 0
    assert waiting["orphaned_real_reopened"] == 1
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM ticket_settlements")
        assert cur.fetchone()[0] == 0
        cur.execute("""UPDATE official_results
            SET result_status='confirmed', raw_json='{"description":"退款"}'
            WHERE match_id=2""")
    conn.commit()

    settled = settle_tickets.run()
    assert (
        settled["simulation_settled"],
        settled["simulator_settled"],
        settled["real_settled"],
    ) == (1, 1, 1)
    assert settled["total_prize"] == 35.8
    assert settle_tickets.run()["settled"] == 0
    with conn.cursor() as cur:
        cur.execute("""SELECT ticket_source, prize_amount, settlement_detail_json
            FROM ticket_settlements ORDER BY ticket_source""")
        paid = {source: (float(prize), detail) for source, prize, detail in cur.fetchall()}
        assert {source: prize for source, (prize, _) in paid.items()} == {
            "simulation": 25,
            "simulator": 6,
            "real": 4.8,
        }
        assert paid["real"][1]["items"][0]["handicap"] == -1
        assert paid["simulator"][1]["items"][0]["is_dan"] is True
        assert paid["simulation"][1]["items"][0]["original_option_code"] == "a"
        assert [item["is_won"] for item in paid["simulation"][1]["items"]] == [True, False, True]
        assert all(detail["items"][-1]["is_void"] for _, detail in paid.values())
        cur.execute("SELECT account_type, current_balance FROM bankroll_accounts")
        assert {key: float(value) for key, value in cur.fetchall()} == {
            "simulation": 125,
            "simulator": 106,
            "real": 104.8,
        }
        cur.execute("SELECT settlement_status FROM real_tickets WHERE id = 2")
        assert cur.fetchone()[0] == "pending"


def test_unlinked_legacy_selection_does_not_block_other_tickets(ticket_database, monkeypatch):
    conn, _ = ticket_database
    monkeypatch.setattr(settle_tickets, "get_db", lambda: nullcontext(conn))
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO official_results(match_id, spf_result, result_status)
                VALUES (1,'3','confirmed');
            INSERT INTO real_tickets(id,pass_type,total_amount,confirm_status)
                VALUES (1,'2x1',2,'confirmed'), (2,'single',2,'confirmed'), (3,'single',2,'confirmed');
            INSERT INTO real_ticket_items(real_ticket_id,match_id,play_type,option_code,sp_value)
                VALUES (1,1,'spf','3',2), (1,NULL,'spf','3',2), (2,1,'spf','3',2), (3,1,'spf','3',2);
            INSERT INTO ticket_settlements(ticket_source,ticket_id,prize_amount)
                VALUES ('real',3,4);
            """)
    conn.commit()

    assert settle_tickets.run()["real_settled"] == 1
    with conn.cursor() as cur:
        cur.execute("SELECT id, settlement_status FROM real_tickets ORDER BY id")
        assert cur.fetchall() == [(1, "pending"), (2, "settled"), (3, "pending")]
        cur.execute("SELECT related_ticket_id, amount FROM bankroll_transactions")
        assert cur.fetchall() == [(2, 4)]


def test_final_results_bucket_scores_and_keep_real_ticket_bankers(ticket_database, monkeypatch):
    conn, client = ticket_database
    monkeypatch.setattr(settle_tickets, "get_db", lambda: nullcontext(conn))
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO official_matches (
                id,business_date,official_match_code,source_match_id,league_name,home_team_name,away_team_name,
                kickoff_time
            ) VALUES (3,'2020-01-03','周五001','match-3','联赛','主三','客三','2020-01-03 18:00');
            INSERT INTO official_results (
                match_id,full_home_goals,full_away_goals,rqspf_result,total_goals_result,
                score_result,result_status
            ) VALUES (1,6,2,'0','8','6:2','final'),
                     (2,2,6,NULL,'8','2:6','Payout'),
                     (3,4,4,NULL,'8','4:4','confirmed');
            """)
    conn.commit()
    result = client.post(
        "/api/betting/tickets",
        json={
            "source": "real-user",
            "ocr_status": "recognized",
            "pass_type": "2x1",
            "items": [
                {
                    "match_id": 1,
                    "play_type": "rqspf",
                    "option_code": "1",
                    "option_name": "让平",
                    "sp_value": 3,
                    "handicap": -3,
                    "is_dan": True,
                },
                {
                    "match_id": 2,
                    "play_type": "zjq",
                    "option_code": "7+",
                    "option_name": "7+",
                    "sp_value": 2,
                },
                {
                    "match_id": 3,
                    "play_type": "bf",
                    "option_code": "other_d",
                    "option_name": "平其他",
                    "sp_value": 2,
                },
            ],
        },
    )
    assert result.status_code == 200, result.text
    ticket_id = result.json()["legacyId"]
    saved = client.get(f"/api/real-tickets/{ticket_id}").json()["items"]
    assert saved[0]["is_dan"] is True and saved[0]["handicap"] == -3
    assert (
        client.put(f"/api/real-tickets/{ticket_id}", json={"total_amount": 6000.01}).status_code
        == 422
    )
    assert settle_tickets.run()["real_settled"] == 1
    with conn.cursor() as cur:
        cur.execute("SELECT prize_amount, settlement_detail_json FROM ticket_settlements")
        prize, detail = cur.fetchone()
        assert prize == 0
        assert [item["actual_result"] for item in detail["items"]] == ["3", "7", "other_d"]
        assert [item["is_won"] for item in detail["items"]] == [False, True, True]


def test_legacy_unbucketed_results_are_repaired_and_credited_once(ticket_database):
    conn, _ = ticket_database
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO real_tickets (id,user_id,total_amount,pass_type,confirm_status,settlement_status)
            VALUES (1,1,2,'single','confirmed','settled'),(2,1,2,'single','confirmed','settled');
            INSERT INTO real_ticket_items(real_ticket_id,match_id,play_type,option_code)
            VALUES (1,1,'zjq','7'),(2,1,'bf','other_h');
            INSERT INTO ticket_settlements (ticket_source,ticket_id,stake_amount,net_prize,
                settlement_detail_json)
            SELECT 'real', id, 2, 0, jsonb_build_object('items', jsonb_build_array(jsonb_build_object(
                'match_id', 1, 'play_type', play, 'option_code', selection, 'actual_result', result,
                'sp_value', 6.0, 'is_won', false)))
            FROM (VALUES (1,'zjq','7','8'),(2,'bf','other_h','6:2')) data(id,play,selection,result);
            """)
    conn.commit()

    first = repair_legacy_real_settlements(conn)
    assert first == {"repaired": 2, "financial_adjusted": 2, "net_delta": 24}
    assert repair_legacy_real_settlements(conn)["repaired"] == 0
    with conn.cursor() as cur:
        cur.execute("SELECT is_won, prize_amount FROM ticket_settlements ORDER BY ticket_id")
        assert cur.fetchall() == [(True, 12), (True, 12)]
        cur.execute("SELECT current_balance FROM bankroll_accounts WHERE account_type='real'")
        assert cur.fetchone() == (124,)
        cur.execute(
            "SELECT count(*) FROM bankroll_transactions WHERE transaction_type='settlement_adjustment'"
        )
        assert cur.fetchone() == (2,)


def test_real_tax_reconciles_the_entire_issue_once_when_it_crosses_threshold(ticket_database):
    conn, _ = ticket_database
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO real_tickets (id,user_id,total_amount,pass_type,confirm_status)
            VALUES (1,NULL,2,'2x1','confirmed'),(2,1,2,'single','confirmed'),
                   (3,1,2,'single','confirmed'),(4,1,2,'single','confirmed'),
                   (5,2,2,'single','confirmed');
            INSERT INTO real_ticket_items(real_ticket_id,match_id,play_type,option_code)
            VALUES (1,1,'spf','3'),(1,2,'spf','3'),(2,2,'spf','3'),(3,2,'spf','3'),
                   (4,1,'spf','3'),(5,2,'spf','3');
            """)
    conn.commit()

    def settle(ticket_id, prize):
        return settle_ticket_atomically(
            conn,
            {
                "ticket_id": ticket_id,
                "ticket_source": "real",
                "is_won": True,
                "stake_amount": 2,
                "prize_amount": prize,
                "tax_amount": 0,
                "net_prize": prize,
                "profit_loss": prize - 2,
            },
            remark="test",
        )

    assert settle(1, 6000)
    assert settle(2, 4000)
    assert settle(4, 9000)
    assert settle(5, 9000)
    with conn.cursor() as cur:
        cur.execute("SELECT SUM(tax_amount) FROM ticket_settlements")
        assert cur.fetchone()[0] == 0

    assert settle(3, 2000)
    assert not settle(3, 2000)
    with conn.cursor() as cur:
        cur.execute("SELECT ticket_id, tax_amount, net_prize FROM ticket_settlements ORDER BY 1")
        assert cur.fetchall() == [
            (1, 1200, 4800),
            (2, 800, 3200),
            (3, 400, 1600),
            (4, 0, 9000),
            (5, 0, 9000),
        ]
        cur.execute("SELECT current_balance FROM bankroll_accounts WHERE account_type='real'")
        assert cur.fetchone()[0] == 27700
        cur.execute(
            "SELECT COUNT(*) FROM bankroll_transactions WHERE transaction_type='settlement_adjustment'"
        )
        assert cur.fetchone()[0] == 2
