"""Complete real-ticket writes must survive failures without partial purchases."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from threading import Barrier
from unittest.mock import MagicMock
from urllib.parse import urlparse
from uuid import uuid4

import psycopg2
import pytest
from fastapi.testclient import TestClient
from psycopg2 import sql

from apps.backend.src.app import create_app
from apps.backend.src.routers import betting, ops, predictions, simulator, tickets, time_machine
from apps.backend.src.services.read_performance import ReadProbe, TimedConnection
from scripts import official_odds_capture
from scripts.business_time import business_now
from scripts.daily_decision_storage import upsert_agent_daily_decision
from scripts.jobs import generate_periodic_reviews, run_recommendation_candidate, settle_tickets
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
            cur.execute("CREATE TABLE model_versions (id BIGINT PRIMARY KEY, model_name TEXT)")
            cur.execute(
                "CREATE TABLE model_predictions (id BIGINT PRIMARY KEY, match_id BIGINT, model_version_id BIGINT)"
            )
            for migration in (
                "01_core_official_schema.sql",
                "04_recommendation_ticket_schema.sql",
                "05_pool_reports_ops_schema.sql",
                "13_multi_agent_codex_schema.sql",
                "21_simulator_schema.sql",
                "30_simulation_ticket_runtime_columns.sql",
                "34_official_odds_capture_batches.sql",
                "39_unified_ticket_numbers.sql",
                "68_time_machine_ticket_evidence.sql",
                "90_report_generation_runs.sql",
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

        for module in (
            betting,
            generate_periodic_reviews,
            official_odds_capture,
            ops,
            predictions,
            simulator,
            tickets,
            time_machine,
        ):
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


def test_live_recommendation_uses_only_current_sellable_markets(ticket_database, monkeypatch):
    conn, client = ticket_database
    window = get_sporttery_sales_window(business_now().replace(hour=16))
    monkeypatch.setattr(predictions, "get_sporttery_sales_window", lambda: window)
    with conn.cursor() as cur:
        cur.execute("""

            CREATE TABLE match_feature_snapshots (id BIGINT PRIMARY KEY, data_completeness_score NUMERIC);
            ALTER TABLE model_predictions
                ADD feature_snapshot_id BIGINT, ADD odds_snapshot_id BIGINT,
                ADD play_type TEXT, ADD predict_time TIMESTAMP,
                ADD validation_status TEXT, ADD uncertainty_reason JSONB;
            UPDATE official_matches SET
                kickoff_time = timezone('Asia/Shanghai', statement_timestamp()) + INTERVAL '2 hours',
                sale_stop_time = timezone('Asia/Shanghai', statement_timestamp()) + INTERVAL '1 hour',
                sale_status = 'selling',
                raw_json = '{"matchStatus":"Selling","sellStatus":1}',
                updated_at = timezone('UTC', statement_timestamp())
            WHERE id=1;
            INSERT INTO model_versions VALUES (1,'elo_rating');
            INSERT INTO match_feature_snapshots VALUES (1,90);
            INSERT INTO model_predictions VALUES (
                1,1,1,1,101,'rqspf','2020-01-01 00:01','valid',
                '{"model_independent":true,"handicap":-2}'
            );
            INSERT INTO official_markets (match_id,play_type,is_open) VALUES (1,'rqspf',true);
            INSERT INTO simulation_tickets (
                id,ticket_status,ticket_type,pass_type,strategy_pool,suggested_stake,created_at
            ) VALUES (1,'generated','training_observation','single','observation',2,
                      timezone('UTC', statement_timestamp()));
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
            UPDATE official_odds_snapshots
            SET snapshot_time = timezone('Asia/Shanghai', statement_timestamp()) - INTERVAL '36 minutes'
            WHERE match_id=1 AND play_type='rqspf' AND option_code='d'
            """)
    conn.commit()
    assert client.get(url).json()["total"] == 0
    rest_window = get_sporttery_sales_window(window.closes_at)
    with monkeypatch.context() as patcher:
        patcher.setattr(predictions, "get_sporttery_sales_window", lambda: rest_window)
        preview = client.get(url).json()
        assert preview["total"] == 1
        assert preview["sales_window"]["is_open"] is False

    with conn.cursor() as cur:
        cur.execute("""
            UPDATE official_odds_snapshots
            SET snapshot_time = timezone('Asia/Shanghai', statement_timestamp()) - INTERVAL '5 minutes'
            WHERE match_id=1 AND play_type='rqspf' AND option_code='d';
            UPDATE official_matches SET sale_stop_time=timezone('Asia/Shanghai', statement_timestamp())
            WHERE id=1;
            """)
    conn.commit()
    assert client.get(url).json()["total"] == 0
    with conn.cursor() as cur:
        cur.execute("""
            UPDATE official_matches SET sale_stop_time=
                timezone('Asia/Shanghai', statement_timestamp()) + INTERVAL '1 hour', sale_status='closed'
            WHERE id=1;
            """)
    conn.commit()
    assert client.get(url).json()["total"] == 0

    with conn.cursor() as cur:
        cur.execute("""
            UPDATE official_matches SET sale_status='selling' WHERE id=1;
            INSERT INTO official_odds_snapshots (
                match_id,snapshot_time,play_type,option_code,option_name,sp_value,handicap,is_open
            ) VALUES (1,timezone('Asia/Shanghai', statement_timestamp()),'rqspf','a','负',3,-1,true)
            """)
    conn.commit()
    assert client.get("/api/recommendations/live").json()["total"] == 0


@pytest.fixture
def simulator_sale(ticket_database, monkeypatch):
    conn, client = ticket_database
    window = get_sporttery_sales_window(datetime.fromisoformat("2026-07-18T16:00:00+08:00"))
    monkeypatch.setattr(simulator, "get_sporttery_sales_window", lambda: window)
    with conn.cursor() as cur:
        cur.execute("""
            UPDATE official_matches SET
                kickoff_time='2026-07-18 19:00', sale_stop_time='2026-07-18 18:55',
                sale_status='selling', updated_at='2026-07-18 07:58',
                raw_json='{"matchStatus":"Selling","sellStatus":1}'
            WHERE id=1;
            INSERT INTO official_odds_snapshots
                (match_id,snapshot_time,play_type,option_code,option_name,sp_value)
            VALUES (1,'2026-07-18 15:57','spf','h','主胜',2.2)
            """)
    conn.commit()
    payload = {
        "items": [
            {
                "match_id": 1,
                "play_type": "spf",
                "option_code": "3",
                "option_name": "主胜",
                "sp_value": 2.2,
            }
        ],
    }
    return conn, client, payload


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE official_matches SET sale_status='closed' WHERE id=1",
        "UPDATE official_matches SET sale_stop_time='2026-07-18 16:00' WHERE id=1",
        "UPDATE official_odds_snapshots SET snapshot_time='2026-07-18 15:24' WHERE match_id=1 AND play_type='spf'",
        """INSERT INTO official_odds_snapshots
               (match_id,snapshot_time,play_type,option_code,option_name,sp_value,is_open)
           VALUES (1,'2026-07-18 15:59','spf','h','主胜',2.2,false)""",
        "UPDATE official_odds_snapshots SET sp_value=1.9 WHERE match_id=1 AND play_type='spf'",
    ],
    ids=["sale-status", "cutoff", "stale-odds", "latest-closed", "price-changed"],
)
def test_simulator_rechecks_selected_quote_before_saving(simulator_sale, change):
    conn, client, payload = simulator_sale
    matches = client.get("/api/simulator/matches").json()["matches"]
    assert matches[0]["odds"]["spf"]["options"][0]["sp_value"] == 2.2
    with conn.cursor() as cur:
        cur.execute(change)
    conn.commit()

    response = client.post("/api/simulator/tickets", json=payload)
    assert response.status_code == 409, response.text
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM simulator_tickets")
        assert cur.fetchone() == (0,)
        cur.execute("SELECT count(*) FROM bankroll_transactions WHERE transaction_type='stake'")
        assert cur.fetchone() == (0,)


@pytest.mark.parametrize("writer", ["create_simulator_items_batch", "create_bankroll_transaction"])
def test_simulator_submit_rolls_back_and_can_retry(simulator_sale, monkeypatch, writer):
    conn, client, payload = simulator_sale
    write = getattr(simulator, writer)

    def interrupted(*args, **kwargs):
        write(*args, **kwargs)
        raise RuntimeError("interrupted simulator write")

    with monkeypatch.context() as patcher:
        patcher.setattr(simulator, writer, interrupted)
        assert client.post("/api/simulator/tickets", json=payload).status_code == 500

    with conn.cursor() as cur:
        cur.execute("""
            SELECT (SELECT count(*) FROM simulator_tickets),
                   (SELECT count(*) FROM simulator_ticket_items),
                   (SELECT count(*) FROM bankroll_transactions)
            """)
        assert cur.fetchone() == (0, 0, 0)
    conn.rollback()

    retry = client.post("/api/simulator/tickets", json=payload)
    assert retry.status_code == 200, retry.text
    assert len(retry.json()["ticket"]["items"]) == 1
    assert client.get("/api/simulator/bankroll").json()["current_balance"] == 99998


def test_simulator_refund_and_cancellation_are_atomic(simulator_sale, monkeypatch):
    conn, client, payload = simulator_sale
    ticket = client.post("/api/simulator/tickets", json=payload).json()["ticket"]
    url = f"/api/simulator/tickets/{ticket['id']}"
    write = simulator.create_bankroll_transaction

    def interrupted(*args, **kwargs):
        write(*args, **kwargs)
        raise RuntimeError("refund interrupted")

    with monkeypatch.context() as patcher:
        patcher.setattr(simulator, "create_bankroll_transaction", interrupted)
        assert client.delete(url).status_code == 500
    assert client.get("/api/simulator/bankroll").json()["current_balance"] == 99998
    assert client.delete(url).json()["refunded"] == 2
    assert client.delete(url).status_code == 404
    assert client.get("/api/simulator/bankroll").json()["current_balance"] == 100000
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM bankroll_transactions WHERE transaction_type='refund'")
        assert cur.fetchone() == (1,)


@pytest.mark.parametrize("existing_balance", [None, 2], ids=["new-account", "last-stake"])
def test_concurrent_simulator_submissions_share_one_balance(
    simulator_sale, monkeypatch, existing_balance
):
    conn, client, payload = simulator_sale
    with conn.cursor() as cur:
        cur.execute("SELECT current_schema()")
        schema = cur.fetchone()[0]
        if existing_balance is not None:
            cur.execute(
                "INSERT INTO bankroll_accounts (account_type, current_balance) VALUES ('simulator', %s)",
                (existing_balance,),
            )
    conn.commit()

    @contextmanager
    def database():
        with closing(psycopg2.connect(os.environ["FQP_AUDIT_TEST_DATABASE_URL"])) as request_conn:
            with request_conn.cursor() as cur:
                cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
                cur.execute("SET LOCAL lock_timeout = '5s'")
            yield request_conn

    monkeypatch.setattr(simulator, "get_db", database)
    start = Barrier(2, timeout=5)

    def submit():
        start.wait()
        return client.post("/api/simulator/tickets", json=payload).status_code

    with ThreadPoolExecutor(max_workers=2) as workers:
        first, second = workers.submit(submit), workers.submit(submit)
        results = sorted([first.result(timeout=10), second.result(timeout=10)])

    assert results == ([200, 200] if existing_balance is None else [200, 400])
    with conn.cursor() as cur:
        cur.execute("SELECT current_balance FROM bankroll_accounts WHERE account_type='simulator'")
        assert cur.fetchall() == ([(99996,)] if existing_balance is None else [(0,)])
        cur.execute("SELECT count(*) FROM simulator_tickets")
        assert cur.fetchone() == (results.count(200),)

        cur.execute("SELECT min(id) FROM simulator_tickets")
        ticket_id = cur.fetchone()[0]
    start = Barrier(2, timeout=5)

    def cancel():
        start.wait()
        return client.delete(f"/api/simulator/tickets/{ticket_id}").status_code

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(cancel) for _ in range(2)]
        assert sorted(f.result(timeout=10) for f in futures) == [200, 404]
    with conn.cursor() as cur:
        cur.execute("SELECT current_balance FROM bankroll_accounts WHERE account_type='simulator'")
        assert cur.fetchall() == ([(99998,)] if existing_balance is None else [(2,)])


def test_odds_capture_reports_rolled_back_batch_and_retries(ticket_database, monkeypatch):
    conn, _ = ticket_database
    now = business_now()
    local = now.replace(tzinfo=None)
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO official_matches (
                id,business_date,official_match_code,source_match_id,league_name,home_team_name,
                away_team_name,kickoff_time,sale_status
            ) VALUES (3,%s,'周六999','capture-fixture','联赛','主','客',%s,'selling') RETURNING id
            """,
            (local.date(), local + timedelta(hours=1)),
        )
        mid = cur.fetchone()[0]
        cur.execute("INSERT INTO official_markets (match_id,play_type) VALUES (%s,'spf')", (mid,))
    conn.commit()

    source = {
        "business_date": local.date().isoformat(),
        "official_match_code": "周六999",
        "kickoff_time": (local + timedelta(hours=1)).isoformat(),
        "raw_json": {"matchId": "capture-fixture"},
    }
    monkeypatch.setattr(official_odds_capture, "SportteryClient", MagicMock)
    monkeypatch.setattr(official_odds_capture, "reserve_prediction_quotes", lambda *_: [])
    monkeypatch.setattr(official_odds_capture, "parse_matches_from_response", lambda *_: [source])
    malformed = True

    def quotes(_raw, *, snapshot_time):
        return [
            {
                "play_type": "spf",
                "option_code": option,
                "option_name": name,
                "sp_value": 2.2,
                "snapshot_time": snapshot_time,
            }
            for option, name in zip(
                "hda", ("主胜", "x" * 129 if malformed else "平", "客胜"), strict=True
            )
        ]

    monkeypatch.setattr(official_odds_capture, "parse_odds_snapshots_from_match", quotes)

    def receipts():
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT status, captured_play_types, snapshot_count, failure_reason
                FROM official_odds_capture_batches WHERE match_id=%s ORDER BY id
                """,
                (mid,),
            )
            return cur.fetchall()

    failed = official_odds_capture.collect_due_official_odds(now)
    assert failed["matches_complete"] == failed["snapshots_inserted"] == 0
    status, plays, count, reason = receipts()[0]
    assert (status, plays, count) == ("failed", [], 0)
    assert "写入失败" in reason
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM official_odds_snapshots WHERE match_id=%s", (mid,))
        assert cur.fetchone() == (0,)
        cur.execute(
            "SELECT status, records_inserted FROM official_crawl_logs ORDER BY id DESC LIMIT 1"
        )
        assert cur.fetchone() == ("error", 0)
    conn.rollback()

    malformed = False
    retry = official_odds_capture.collect_due_official_odds(now + timedelta(minutes=6))
    assert retry["matches_complete"] == 1 and retry["snapshots_inserted"] == 3
    assert receipts()[1] == ("complete", ["spf"], 3, None)
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM official_odds_snapshots WHERE match_id=%s", (mid,))
        assert cur.fetchone() == (3,)


def test_periodic_roi_uses_settled_real_stake(ticket_database):
    conn, client = ticket_database
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO daily_reviews (review_date,actual_stake,real_prize,real_profit_loss)
            VALUES ('2020-01-01',100,15,5), ('2020-01-02',0,0,-2);
            INSERT INTO report_generation_runs (report_type,period_key,status,source_snapshot_json)
            VALUES ('daily','2020-01-01','completed','{"dailyReview":{"settledStake":10}}'),
                   ('daily','2020-01-02','completed','{"dailyReview":{"settledStake":2}}');
        """)
    conn.commit()
    assert generate_periodic_reviews.run_weekly("2020-01-01", "2020-01-07")["status"] == "ok"
    assert generate_periodic_reviews.run_monthly("2020-01")["status"] == "ok"
    for period in ("weekly", "monthly"):
        row = client.get(f"/api/reviews/{period}").json()["reviews"][0]
        assert row["total_stake"] == 100
        assert row["profit_loss"] == 3
        assert row["roi"] == 0.25
        with conn.cursor() as cur:
            cur.execute(
                "SELECT source_snapshot_json FROM report_generation_runs WHERE report_type=%s",
                (period,),
            )
            report = cur.fetchone()[0]
        assert report["aggregate"]["settled_stake"] == 12
        assert "upsetReport" not in report


def test_monthly_report_archives_without_calibration_samples(ticket_database):
    conn, client = ticket_database
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO report_generation_runs (report_type,period_key,status,source_snapshot_json)
            VALUES ('daily','2020-01-01','completed','{}'), ('daily','2020-01-02','completed','{}')
            """)
    conn.commit()

    result = generate_periodic_reviews.run_monthly("2020-01")
    assert result["status"] == "ok"
    review = client.get("/api/reviews/monthly").json()["reviews"][0]
    assert review["roi"] is None
    assert review["model_calibration_score"] is None
    assert "模型校准分暂无" in review["summary_text"]
    with conn.cursor() as cur:
        cur.execute("""
            SELECT status, source_snapshot_json->'performanceMetrics'
            FROM report_generation_runs WHERE report_type='monthly' AND period_key='2020-01'
            """)
        status, metrics = cur.fetchone()
        assert status == "completed"
        assert metrics["calibrationError"] is None
    assert generate_periodic_reviews.run_monthly("2020-01")["reason"] == "already_completed"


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
    check = client.get(candidates_url + "?match_id=1").json()["match_check"]
    assert check["match_id"] == 1 and check["included"] == 0 and check["current"]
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


@pytest.mark.parametrize(
    ("sale_stop", "odds_source"),
    [("2020-01-01 17:55", "official_pre_close"), (None, "official_pre_kickoff")],
)
def test_historical_ticket_reads_the_locked_odds_in_detail_and_ledger(
    ticket_database, sale_stop, odds_source
):
    conn, client = ticket_database
    with conn.cursor() as cur:
        cur.execute("UPDATE official_matches SET sale_stop_time=%s WHERE id=1", (sale_stop,))
        cur.execute("UPDATE official_odds_snapshots SET is_single_allowed=TRUE WHERE id=101")
        cur.execute("""
            INSERT INTO official_odds_snapshots (
                id, match_id, snapshot_time, play_type, option_code, option_name,
                sp_value, is_single_allowed
            ) VALUES (103,1,'2020-01-01 18:05','rqspf','0','客胜',3.2,TRUE)
        """)
    conn.commit()

    response = client.post(
        "/api/betting/time-machine/tickets",
        json={
            "business_date": "2020-01-01",
            "pass_type": "single",
            "selections": [{"match_id": 1, "play_type": "rqspf", "option_code": "0"}],
        },
    )
    assert response.status_code == 200, response.text
    ticket_id = response.json()["legacyId"]
    manual = client.post(
        "/api/real-tickets",
        json={"items": [{"match_id": 2, "option_code": "0", "sp_value": 2.5}]},
    )
    assert manual.status_code == 200, manual.text
    manual_id = manual.json()["ticket_id"]

    historical_item = client.get(f"/api/real-tickets/{ticket_id}").json()["items"][0]
    fields = ("odds_snapshot_id", "odds_snapshot_time", "odds_source", "sp_value")
    assert tuple(historical_item[key] for key in fields) == (
        101,
        "2020-01-01T00:00:00",
        odds_source,
        2.5,
    )
    manual_item = client.get(f"/api/real-tickets/{manual_id}").json()["items"][0]
    assert tuple(manual_item[key] for key in fields) == (None, None, None, 2.5)

    ledger = client.get("/api/v1/betting/tickets?owner=me")
    assert ledger.status_code == 200, ledger.text
    ledger_items = {ticket["legacyId"]: ticket["items"][0] for ticket in ledger.json()["tickets"]}
    fields = ("oddsSnapshotId", "oddsSnapshotTime", "oddsSource", "spValue")
    assert tuple(ledger_items[ticket_id][key] for key in fields) == (
        101,
        "2020-01-01T00:00:00",
        odds_source,
        2.5,
    )
    assert tuple(ledger_items[manual_id][key] for key in fields) == (None, None, None, 2.5)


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
    conn, client = ticket_database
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
            ) VALUES (1,'test','virtual_recommendation','2x1',20,2,'activated');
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
    groups = betting._build_betting_results(betting._fetch_settled_betting_tickets(conn))[
        "settledByPlay"
    ]
    assert len(groups) == 3
    assert all(group["play"] == "mixed" and group["count"] == 1 for group in groups)
    assert sum(group["profit"] for group in groups) == pytest.approx(11.8)
    history = client.get("/api/v1/betting/tickets?kind=recommendation").json()
    assert history["summary"]["recorded"] == history["summary"]["profitable"] == 1
    assert history["summary"]["profitLoss"] == 5
    assert history["tickets"][0]["items"][-1]["actualResult"] == "void"
    groups = client.get("/api/v1/betting/recommendation-quality").json()["groups"]
    assert [(g["playType"], g["matches"], g["picks"], g["hits"]) for g in groups] == [
        ("rqspf", 1, 2, 1)
    ]
    for kind, owners in (("real", {"me"}), ("simulation", {"me", "agent"})):
        response = client.get(f"/api/v1/betting/tickets?kind={kind}&status=settled")
        assert response.status_code == 200, response.text
        page = response.json()
        assert page["summary"]["total"] == len(owners)
        assert set(page["byOwner"]) == owners
        for record in page["tickets"]:
            assert record["kind"] == kind
            assert record["items"][-1]["actualResult"] == "void"
            assert record["items"][-1]["hit"] is None
            assert record["items"][0]["hit"] is True
            assert record["refundedStake"] == 0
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


def test_play_type_win_rate_counts_resolved_real_selections(ticket_database, monkeypatch):
    conn, client = ticket_database
    monkeypatch.setattr(settle_tickets, "get_db", lambda: nullcontext(conn))
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO official_matches (
                id, business_date, official_match_code, source_match_id, league_name,
                home_team_name, away_team_name, kickoff_time
            ) VALUES (3,'2020-01-02','周四002','match-3','联赛','主三','客三','2020-01-02 18:10');
            INSERT INTO official_results (match_id, spf_result, rqspf_result, result_status, raw_json)
            VALUES (1,'3','1','confirmed',NULL), (2,'0',NULL,'confirmed',NULL),
                   (3,NULL,NULL,'confirmed','{"description":"退款"}');
            INSERT INTO real_tickets (id, pass_type, total_amount, confirm_status, settlement_status)
            VALUES (1,'single',2,'confirmed','pending'), (2,'3x1',2,'confirmed','pending'),
                   (3,'single',2,'confirmed','settled'), (4,'single',2,'confirmed','pending');
            INSERT INTO real_ticket_items (real_ticket_id, match_id, play_type, option_code, sp_value)
            VALUES (1,1,'spf','3',2.5), (2,1,'spf','3',2.5), (2,2,'spf','3',2.5),
                   (2,3,'spf','3',2.5), (3,1,'spf','3',2.5), (4,2,'bf','1:0',4.0);
            INSERT INTO ticket_settlements (ticket_source, ticket_id, is_won, settlement_detail_json)
            VALUES ('real',3,true,'{"items":{}}'),
                   ('real',99,true,'{"items":[{"play_type":"spf","is_won":true}]}'),
                   ('simulator',1,true,'{"items":[{"play_type":"spf","is_won":true}]}');
        """)
    conn.commit()
    assert settle_tickets.run()["real_settled"] == 2
    with conn.cursor() as cur:
        cur.execute("""
            UPDATE ticket_settlements
            SET settle_time = timezone('Asia/Shanghai', now())::date::timestamp - interval '30 minutes'
        """)
        cur.execute("SELECT timezone('Asia/Shanghai', now())::date::text")
        settle_date = cur.fetchone()[0]
    conn.commit()

    response = client.get("/api/reviews/play-type-winrate?days=0")
    assert response.status_code == 200, response.text
    assert response.json()["data"] == [
        {"settle_date": settle_date, "play_type": "spf", "total": 3, "wins": 2, "win_rate": 0.6667}
    ]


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


def test_formal_history_excludes_training_and_uses_plan_or_beijing_date(ticket_database):
    conn, client = ticket_database
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO daily_budget_plans (id, plan_date) VALUES (1,'2026-11-25');
            INSERT INTO model_versions VALUES (1,'elo_rating');
            INSERT INTO model_predictions VALUES (1,1,1);
            INSERT INTO simulation_tickets
                (id, budget_plan_id, strategy_pool, ticket_type, pass_type, suggested_stake, created_at, ticket_status)
            VALUES (1,1,'agent','virtual_recommendation','single',2,'2026-11-26','generated'),
                   (2,NULL,'agent_virtual_recommendation','single','single',2,'2026-11-24 16:00','activated'),
                   (3,NULL,'agent_virtual_recommendation','training_observation','single',2,'2026-11-25','generated'),
                   (4,NULL,'test','test','single',2,'2026-11-25','generated');
            INSERT INTO simulation_ticket_items
                (ticket_id, match_id, odds_snapshot_id, play_type, option_code, option_name, sp_value)
                SELECT id,1,101,'rqspf','a','客胜',2.5 FROM simulation_tickets;
            UPDATE simulation_ticket_items SET model_prediction_id=1, model_probability=0.42;
        """)
    conn.commit()
    from scripts.betting_ledger import read_match_recommendation_counts

    assert read_match_recommendation_counts(conn, "2026-11-25", 1) == (2, 2)
    assert read_match_recommendation_counts(conn, "2026-11-25", 2) == (2, 0)
    url = "/api/v1/betting/tickets?kind=recommendation&date=2026-11-25&limit=1"
    page = client.get(url).json()
    assert page["summary"]["pending"] == page["total"] == 2
    assert page["summary"]["recorded"] == 0
    item = page["tickets"][0]["items"][0]
    assert (item["modelName"], item["modelProbability"], item["handicap"]) == (
        "elo_rating",
        0.42,
        -2,
    )
    assert page["tickets"][0]["date"] == "2026-11-25"
    second = client.get(
        url,
        params={
            "cursor": page["nextCursor"],
            "kind": "recommendation",
            "date": "2026-11-25",
            "limit": 1,
        },
    ).json()
    assert second["tickets"][0]["legacyId"] == 2
    assert second["tickets"][0]["date"] == "2026-11-25"

    quality = "/api/v1/betting/recommendation-quality"
    assert client.get(quality).json() == {"groups": []}
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO ticket_settlements (ticket_source, ticket_id, is_won, settlement_detail_json)
            SELECT 'simulation', id, true, jsonb_build_object('items', jsonb_build_array(
                jsonb_build_object('match_id',1,'play_type','rqspf','option_code','a',
                    'handicap',CASE WHEN id < 3 THEN -2 ELSE -1 END,
                    'actual_result','a','is_won',true))) FROM simulation_tickets;
        """)
    conn.commit()
    expected = {
        "groups": [
            dict(
                modelName="elo_rating",
                playType="rqspf",
                matches=1,
                picks=1,
                hits=1,
                firstDate="2026-11-25",
                lastDate="2026-11-25",
            )
        ]
    }
    assert client.get(quality).json() == expected
    assert client.get(quality + "?day=2026-11-25").json() == expected
    assert client.get(quality + "?day=2026-11-26").json() == {"groups": []}
    with conn.cursor() as cur:
        cur.execute("""UPDATE ticket_settlements SET settlement_detail_json =
            '{"items":[{"match_id":1,"play_type":"rqspf","option_code":"a","handicap":-1,
            "actual_result":"h","is_won":false}]}' WHERE ticket_id=2""")
    conn.commit()
    expected["groups"][0]["picks"] = 2
    assert client.get(quality).json() == expected


def test_retired_error_analysis_routes(ticket_database):
    _, client = ticket_database
    for path in ("/api/error-analysis", "/api/error-analysis/summary"):
        assert client.get(path).status_code == 404


def test_screening_archive_is_transactional_and_keeps_attempts(ticket_database, monkeypatch):
    conn, client = ticket_database
    url = "/api/recommendations/checks?day=2026-12-10"
    assert not client.get(url).json()["available"]
    migration = Path(__file__).resolve().parents[2] / "sql/142_recommendation_checks.sql"
    with conn.cursor() as cur:
        cur.execute(migration.read_text())
        cur.execute("""
            INSERT INTO daily_budget_plans (id, plan_date) VALUES (1,'2026-12-10');
            INSERT INTO model_predictions VALUES (1,1,1);
            INSERT INTO official_markets(match_id, play_type, is_single_allowed)
            VALUES (1,'rqspf',true), (2,'spf',true);
        """)
    conn.commit()
    job = run_recommendation_candidate
    window = get_sporttery_sales_window(datetime.fromisoformat("2026-12-10T16:00:00+08:00"))
    monkeypatch.setattr(job, "get_sporttery_sales_window", lambda: window)
    rows = [
        (
            i,
            i,
            1,
            play,
            "0",
            0.5,
            0.4,
            0.25,
            None,
            None,
            100 + i,
            None,
            "主" + str(i),
            "客",
            "联赛",
            None,
            2.5,
            "elo_rating",
            -2,
        )
        for i, play in [(1, "rqspf"), (2, "spf")]
    ]
    monkeypatch.setattr(job, "load_actionable_predictions", lambda *_: rows)

    # This transaction fixture supplies both fixtures via the stubbed prediction loader.
    def no_additional_fixtures(_conn, _archive, included):
        assert included == {1, 2}

    monkeypatch.setattr(job, "archive_missing_predictions", no_additional_fixtures)
    assert not job._generate_daily_tickets(conn, 1, window)["tickets"]
    conn.rollback()
    assert client.get(url).json()["runs"] == []
    job._generate_daily_tickets(conn, 1, window)
    conn.commit()
    first = client.get(url).json()["check"]
    rows[0] = (*rows[0][:11], 5, *rows[0][12:])
    monkeypatch.setattr(job, "_load_prediction_feature_quality", lambda *_: {5: 85})
    assert job._generate_daily_tickets(conn, 1, window)["tickets"] > 0
    conn.commit()
    with conn.cursor() as cur:
        cur.execute(migration.read_text())
    latest = client.get(url).json()
    assert len(latest["runs"]) == 2 and latest["runs"][0]["time"] == "16:00:00"
    chosen, rejected = latest["check"]["matches"]
    assert chosen["selected"] and chosen["pick"]["feature_snapshot_id"] == 5
    assert not rejected["selected"] and "评分缺失" in rejected["reason"]
    assert client.get(url + f"&check_id={first['id']}").json()["check"] == first
    assert not any(m["selected"] for m in first["matches"])
    assert client.get(url.replace("12-10", "12-11")).json()["check"] is None


@pytest.mark.parametrize("saved_key", ["pick", "valuePick"])
def test_screening_review_uses_only_archived_picks_and_final_results(ticket_database, saved_key):
    from scripts.recommendation_checks import save_check

    conn, client = ticket_database
    migration = Path(__file__).resolve().parents[2] / "sql/142_recommendation_checks.sql"
    rows = [
        {
            "matchId": 1,
            "selected": False,
            saved_key: {"play_type": "rqspf", "option_code": "A", "handicap": -2},
        },
        {"matchId": 2, "selected": True, "pick": {"play_type": "spf", "option_code": "3"}},
        {"matchId": 3, "selected": False, "pick": {"play_type": "spf", "option_code": "0"}},
        {"matchId": 4, "selected": False, "pick": {"play_type": "rqspf", "option_code": "3"}},
        {"matchId": 5, "selected": False},
    ]
    with conn.cursor() as cur:
        cur.execute(migration.read_text())
        cur.execute("""
            INSERT INTO official_matches (
                id, business_date, official_match_code, source_match_id,
                league_name, home_team_name, away_team_name, kickoff_time
            ) SELECT n, DATE '2026-12-10', '周四00'||n, 'review-'||n,
                '联赛', '主队', '客队', TIMESTAMP '2026-12-10 19:00'
                FROM generate_series(3, 5) n;
            INSERT INTO official_results
                (match_id, full_home_goals, full_away_goals, spf_result, rqspf_result, result_status)
            VALUES (1,1,0,'H','H','confirmed'), (2,0,0,'D',NULL,'pending'),
                   (3,0,1,'A',NULL,'void'), (4,1,0,'H','H','confirmed')
        """)
    save_check(
        conn,
        datetime.fromisoformat("2026-12-10T16:00:00+08:00"),
        {"tickets": 1, "note": "test"},
        rows,
    )
    conn.commit()
    url = "/api/recommendations/checks?day=2026-12-10"
    matches = client.get(url).json()["check"]["matches"]
    assert [m.get("review") for m in matches] == [
        {"status": "hit", "actual": "0"},
        {"status": "pending"},
        {"status": "void"},
        {"status": "incomplete"},
        None,
    ]
    with conn.cursor() as cur:
        cur.execute("UPDATE official_results SET result_status='final' WHERE match_id=2")
    conn.commit()
    assert client.get(url).json()["check"]["matches"][1]["review"] == {
        "status": "miss",
        "actual": "1",
    }
    with conn.cursor() as cur:
        cur.execute("SELECT matches FROM recommendation_checks")
        assert cur.fetchone()[0] == rows


def test_screening_reasons_count_each_match_once_in_window(ticket_database):
    from scripts.recommendation_checks import save_check

    conn, client = ticket_database
    url = "/api/recommendations/screening-summary?day=2026-12-10&days=7"
    assert not client.get(url).json()["available"]
    with conn.cursor() as cur:
        cur.execute(
            (Path(__file__).resolve().parents[2] / "sql/142_recommendation_checks.sql").read_text()
        )
        cur.execute("""INSERT INTO official_results (match_id, spf_result, result_status)
                       VALUES (1,'H','confirmed'),(2,'A','confirmed')""")
    row = {
        "matchId": 1,
        "selected": False,
        "reasonCode": "quota",
        "pick": {"play_type": "spf", "option_code": "3"},
    }
    for day, items in [
        (3, [dict(row, selected=True)]),
        (4, [dict(row, reasonCode="partner"), dict(row, matchId=2, selected=True)]),
        (
            9,
            [row, dict(row, matchId=2), {"matchId": 3, "selected": False, "reasonCode": "quality"}],
        ),
        (10, [row]),
        (11, [dict(row, selected=True)]),
    ]:
        save_check(
            conn,
            datetime.fromisoformat(f"2026-12-{day:02}T16:00:00+08:00"),
            {"tickets": 0, "note": "test"},
            items,
        )
    conn.commit()
    data = client.get(url).json()
    assert data["daysRecorded"] == 3 and data["selected"] == 1
    assert data["start"] == "2026-12-04"
    assert [(g["reason"], g["hit"], g["miss"], g["noPick"]) for g in data["groups"]] == [
        ("排名超出名额", 1, 0, 0),
        ("资料评分缺失或太低", 0, 0, 1),
    ]
    assert client.get(url.replace("days=7", "days=91")).status_code == 422


def test_daily_review_separates_purchases_real_and_agent_settlements(ticket_database, monkeypatch):
    from scripts.jobs import generate_daily_review as daily

    conn, client = ticket_database
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE match_feature_snapshots(match_id bigint, snapshot_time timestamp);
            INSERT INTO real_tickets (purchase_time, total_amount)
            VALUES ('2019-12-31 15:59:59', 12), ('2019-12-31 16:00:00', 100);
            INSERT INTO ticket_settlements
                (ticket_source,ticket_id,settle_time,stake_amount,prize_amount,profit_loss)
            VALUES ('real',1,'2020-01-01 15:59:59',12,15,3),
                   ('real',2,'2020-01-01 16:00:00',100,0,-100),
                   ('simulation',3,'2020-01-01 12:00:00',8,0,-8);
        """)
    conn.commit()
    monkeypatch.setattr(daily, "get_db", generate_periodic_reviews.get_db)
    monkeypatch.setattr(daily, "DAILY_RECOMMENDED_MATCH_COUNT_SQL", "SELECT 0")
    monkeypatch.setattr(daily, "assess_daily_report_readiness", lambda *_: {"canGenerate": True})
    monkeypatch.setattr(daily, "build_match_review_cards", lambda *_: [])
    assert daily._run_impl("2020-01-01")["status"] == "ok"
    row = client.get("/api/reviews/daily").json()["reviews"][0]
    assert row["actual_stake"] == 100 and row["real_ticket_count"] == 1
    assert row["real_roi"] == 0.25 and row["real_profit_loss"] == 3
    assert row["simulation_profit_loss"] == -8 and row["max_single_ticket_loss"] == 0
    assert "budget_usage_rate" not in row and "suggested_stake" not in row
    with conn.cursor() as cur:
        cur.execute(
            "SELECT source_snapshot_json FROM report_generation_runs WHERE report_type='daily'"
        )
        assert cur.fetchone()[0]["dailyReview"]["settledStake"] == 12


def test_focus_prefers_actual_decision_even_if_latest_run_is_empty(ticket_database):
    conn, client = ticket_database
    migration = Path(__file__).resolve().parents[2] / "sql/142_recommendation_checks.sql"
    with conn.cursor() as cur:
        cur.execute(migration.read_text())
        cur.execute("""
            INSERT INTO recommendation_checks(decision_date,checked_at,note,tickets,matches)
            VALUES ('2019-12-31','2019-12-31 16:00+08','early',0,'[{"matchId":1}]'),
                   ('2019-12-31','2019-12-31 17:00+08','later',0,'[]'),
                   ('2020-01-01','2020-01-01 10:00+08','other',0,'[{"matchId":10}]')
        """)
    conn.commit()
    check = client.get("/api/recommendations/candidates?match_id=1").json()["match_check"]
    assert check["historical"] and check["date"] == "2019-12-31"
    assert check["archives"] == [
        {"day": "2019-12-31", "run": 1},
        {"day": "2020-01-01", "run": None},
    ]
    history = client.get("/api/recommendations/checks?day=2019-12-31&check_id=1").json()
    assert len(history["runs"]) == 2 and history["check"]["matches"] == [{"matchId": 1}]
