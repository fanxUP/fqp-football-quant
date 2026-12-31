"""Real SQL regressions for current/history isolation and server pagination."""

from contextlib import contextmanager
from datetime import datetime, timedelta
from os import environ
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse
from uuid import uuid4

import psycopg2
import pytest
from psycopg2 import sql

NOW = datetime(2026, 11, 13, 12)


@pytest.fixture
def catalog(client):
    dsn = environ.get("FQP_MATCH_CATALOG_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("set a dedicated loopback match-catalog test database URL")
    parsed = urlparse(dsn)
    assert parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    assert parsed.path.startswith("/fqp_match_catalog_test_")
    conn = psycopg2.connect(dsn)
    conn.autocommit = True
    schema = "catalog_" + uuid4().hex
    with conn.cursor() as cur:
        cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
        migrations = Path(__file__).resolve().parents[2] / "sql"
        for name in (
            "01_core_official_schema.sql",
            "08_season_team_database.sql",
            "09_players_squad_lineup_database.sql",
            "10_injury_stadium_weather_database.sql",
            "31_strict_official_event_catalog.sql",
        ):
            cur.execute((migrations / name).read_text(encoding="utf-8"))

    @contextmanager
    def database():
        yield conn

    try:
        with patch("apps.backend.src.routers.teams.get_db", database):
            yield client, conn
    finally:
        with conn.cursor() as cur:
            cur.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))
        conn.close()


def add(
    conn,
    ident,
    kickoff,
    status="scheduled",
    league="英超",
    business_date=None,
    *,
    home=None,
    away="客队",
    sale_status="selling",
):
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO official_matches
               (id,business_date,official_match_code,source_match_id,league_name,
                home_team_name,away_team_name,kickoff_time,match_status,sale_status)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                ident,
                business_date or kickoff.date(),
                f"周五{ident:03d}",
                str(ident),
                league,
                home or f"主队{ident}",
                away,
                kickoff,
                status,
                sale_status,
            ),
        )


def add_result(conn, ident, status, goals=(None, None)):
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO official_results
               (match_id,result_status,full_home_goals,full_away_goals)
               VALUES (%s,%s,%s,%s)""",
            (ident, status, *goals),
        )


def read(client, **params):
    # Freeze the query's business clock without a public time-override parameter.
    with patch("apps.backend.src.services.match_catalog.business_now", return_value=NOW):
        response = client.get("/api/matches/active", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def detail(client, ident, section):
    with patch("apps.backend.src.services.match_catalog.business_now", return_value=NOW):
        response = client.get(f"/api/matches/{ident}/detail", params={"section": section})
    assert response.status_code == 200, response.text
    return response.json()


def test_history_backfill_does_not_change_current_rows_or_counts(catalog):
    client, conn = catalog
    add(conn, 1, NOW + timedelta(hours=2))
    add(conn, 2, NOW - timedelta(hours=14), "Playing")
    add(conn, 3, NOW + timedelta(days=4), business_date=NOW.date())
    before = read(client)
    with conn.cursor() as cur:
        cur.execute("""INSERT INTO official_matches
            (id,business_date,official_match_code,source_match_id,league_name,home_team_name,
             away_team_name,kickoff_time,match_status)
            SELECT n,'2026-10-31','周六'||lpad(n::text,3,'0'),n::text,'英超','历史主队','历史客队',
                   '2026-10-31 20:00'::timestamp,'scheduled'
            FROM generate_series(100,700) n""")
    after = read(client)
    assert after == before
    assert after["total"] == 3
    history = read(client, scope="history", date_from="2026-10-31", date_to="2026-10-31", limit=50)
    assert history["total"] == 601
    assert len(history["matches"]) == 50
    assert history["matches"][0]["result_status"] == "missing"
    assert history["matches"][0]["match_status"] == "scheduled"


def test_actual_status_is_preserved_and_missing_result_is_separate(catalog):
    client, conn = catalog
    add(conn, 1, NOW - timedelta(hours=1), "Playing")
    add(conn, 2, NOW - timedelta(hours=2))
    add(conn, 3, NOW - timedelta(hours=3), "Settled")
    add_result(conn, 3, "confirmed")
    result = read(client)
    by_id = {row["match_id"]: row for row in result["matches"]}
    assert by_id[1]["match_status"] == "Playing"
    assert by_id[2]["match_status"] == "scheduled"
    assert by_id[2]["status_note"] == "开球时间已过，实际状态待核实"
    assert by_id[2]["result_status"] == "missing"
    assert 3 not in by_id


def test_boundary_and_business_day_are_not_confused(catalog):
    client, conn = catalog
    add(conn, 1, NOW - timedelta(hours=48))
    add(conn, 2, NOW - timedelta(hours=48, seconds=1))
    add(conn, 3, NOW + timedelta(hours=15), business_date=NOW.date())
    assert {r["match_id"] for r in read(client)["matches"]} == {1, 3}
    assert read(client, scope="history", date_from="2026-11-11", date_to="2026-11-11")["total"] == 1


def test_filters_sort_counts_and_selection_apply_before_pagination(catalog):
    client, conn = catalog
    for ident in range(1, 64):
        add(conn, ident, NOW + timedelta(minutes=ident), league="中超" if ident == 63 else "英超")
    page = read(client, limit=10, offset=50, sort="desc")
    assert page["total"] == 63
    assert [r["match_id"] for r in page["matches"]] == list(range(13, 3, -1))
    target = read(client, limit=10, selected_id=63)
    assert target["offset"] == 60
    assert target["selected_in_scope"] is True
    filtered = read(client, limit=10, q="主队63", league="中超")
    assert filtered["total"] == 1
    assert filtered["matches"][0]["match_id"] == 63
    hidden = read(client, league="英超", selected_id=63)
    assert hidden["selected_in_scope"] is True
    assert hidden["selected_in_filter"] is False
    assert read(client, limit=10, offset=1000)["offset"] == 60


def test_history_requires_explicit_valid_business_date_range(client):
    with patch(
        "apps.backend.src.routers.teams.get_db",
        side_effect=AssertionError("invalid query must not access DB"),
    ):
        assert client.get("/api/matches/active?scope=history").status_code == 422
        assert (
            client.get(
                "/api/matches/active?scope=history&date_from=2026-10-31&date_to=2026-10-01"
            ).status_code
            == 422
        )


def test_search_is_literal_and_upcoming_summary_does_not_include_started(catalog):
    client, conn = catalog
    add(conn, 1, NOW - timedelta(hours=1))
    add(conn, 2, NOW + timedelta(hours=1))
    assert read(client, q="%")["total"] == 0
    page = read(client, upcoming_only=True, limit=5)
    assert [r["match_id"] for r in page["matches"]] == [2]
    assert page["started_total"] == 1


def test_cancelled_and_confirmed_results_are_archived_without_rewriting_status(catalog):
    client, conn = catalog
    add(conn, 1, NOW + timedelta(hours=1), "Cancelled")
    add(conn, 2, NOW - timedelta(hours=1), "scheduled")
    add(conn, 3, NOW + timedelta(hours=2), None)
    add_result(conn, 2, "confirmed")
    current = read(client)
    assert [r["match_id"] for r in current["matches"]] == [3]
    assert current["matches"][0]["match_status"] == "unknown"
    history = read(client, scope="history", date_from="2026-11-13", date_to="2026-11-13")
    assert {r["match_id"] for r in history["matches"]} == {1, 2}
    assert next(r for r in history["matches"] if r["match_id"] == 2)["result_status"] == "confirmed"
    assert (
        next(r for r in history["matches"] if r["match_id"] == 2)["status_note"]
        == "已收录确认赛果，来源比赛状态待同步"
    )


def test_catalog_and_detail_report_match_sale_and_result_independently(catalog):
    client, conn = catalog
    add(conn, 1, NOW + timedelta(hours=1), sale_status="paused")
    add(conn, 2, NOW - timedelta(hours=1), sale_status="stopped")
    add(conn, 3, NOW + timedelta(hours=1), sale_status="closed")
    add(conn, 4, NOW - timedelta(hours=1), status=None, sale_status=None)
    add(conn, 5, NOW - timedelta(hours=1), sale_status="finished")
    add(conn, 6, NOW + timedelta(hours=1))
    add_result(conn, 3, "void")
    add_result(conn, 5, "final", (0, 0))
    with conn.cursor() as cur:
        cur.execute("""UPDATE official_matches SET raw_json='{"source":"500.com"}' WHERE id=6""")

    current = {row["match_id"]: row for row in read(client)["matches"]}
    expected_scope = {"scope": "history", "date_from": NOW.date(), "date_to": NOW.date()}
    history = {row["match_id"]: row for row in read(client, **expected_scope)["matches"]}
    assert set(current) == {1, 2, 4}
    assert set(history) == {3, 5}
    with patch("apps.backend.src.services.match_catalog.business_now", return_value=NOW):
        events_response = client.get("/api/events/catalog")
    assert events_response.status_code == 200
    events = {row["source_row_id"]: row for row in events_response.json()["matches"]}
    assert set(events) == set(current) | set(history)

    fields = ("match_status", "sale_status", "result_status", "status_note")
    expected = {
        1: ("scheduled", "paused", "missing", None),
        2: ("scheduled", "stopped", "missing", "开球时间已过，实际状态待核实"),
        3: ("scheduled", "closed", "void", "已收录取消或退款结果，来源比赛状态待同步"),
        4: ("unknown", "unknown", "missing", "开球时间已过，实际状态待核实"),
        5: ("scheduled", "finished", "final", "已收录确认赛果，来源比赛状态待同步"),
    }
    for ident, row in (current | history).items():
        response = detail(client, ident, "injuries")
        assert tuple(row[key] for key in fields) == expected[ident]
        assert tuple(events[ident][key] for key in fields) == expected[ident]
        assert tuple(response["match"][key] for key in fields) == expected[ident]
        if ident == 3:
            assert response["scores"] is None
        if ident == 5:
            assert response["scores"]["ft_home"] == response["scores"]["ft_away"] == 0


def test_detail_roster_uses_only_registered_sporttery_team_identity(catalog):
    client, conn = catalog
    add(conn, 1, NOW)
    with conn.cursor() as cur:
        cur.execute("""INSERT INTO teams(id,team_name_cn,team_name_en) VALUES
            (1,'主队1',NULL), (2,'规范主队',NULL), (3,'另一支主队','主队1'), (4,'客队',NULL)""")
        cur.execute("""INSERT INTO team_aliases (team_id,source_name,alias_name) VALUES
            (1,'titan007','主队1'), (2,'sporttery','主队1'), (4,'apifootball','客队')""")
        cur.execute("""INSERT INTO match_lineup_snapshots
            (match_id,team_id,snapshot_time,lineup_type,formation) VALUES
            (1,1,'2026-11-13 11:00','confirmed','4-4-2'),
            (1,2,'2026-11-13 11:00','confirmed','4-3-3'),
            (1,4,'2026-11-13 11:00','confirmed','5-4-1')""")
        cur.execute("""INSERT INTO seasons(id,season_code,season_name) VALUES (1,'2026/27','2026/27');
            INSERT INTO competitions(id,competition_code,competition_type) VALUES (1,'league','league');
            INSERT INTO competition_seasons(id,competition_id,season_id) VALUES (1,1,1);
            INSERT INTO players(id,player_name_cn) VALUES (1,'同名队球员'),(2,'本场主队球员');
            INSERT INTO player_availability_snapshots
                (player_id,team_id,competition_season_id,snapshot_time,availability_status) VALUES
                (1,1,1,'2026-11-13 11:00','injured'),
                (2,2,1,'2026-11-13 11:00','injured')""")
    response = detail(client, 1, "roster")
    assert response["match"]["home_team_name"] == "主队1"
    assert response["teams"]["home"]["id"] == response["lineups"]["home"]["team_id"] == 2
    assert response["teams"]["home"]["identity_status"] == "resolved"
    assert response["lineups"]["home"]["formation"] == "4-3-3"
    assert response["teams"]["away"]["id"] is None
    assert response["teams"]["away"]["name_cn"] == "客队"
    assert response["teams"]["away"]["identity_status"] == "unresolved"
    assert response["lineups"]["away"] is None
    assert [(row["team_id"], row["player_name_cn"]) for row in response["injuries"]] == [
        (2, "本场主队球员")
    ]
    event = client.get("/api/events/catalog").json()["matches"][0]
    assert (event["source_row_id"], event["home_team_id"], event["away_team_id"]) == (1, 2, None)


def test_detail_withholds_team_evidence_when_both_aliases_point_to_one_team(catalog):
    client, conn = catalog
    add(conn, 1, NOW)
    with conn.cursor() as cur:
        cur.execute("INSERT INTO teams(id,team_name_cn) VALUES (1,'主队1')")
        cur.execute("""INSERT INTO team_aliases (team_id,source_name,alias_name) VALUES
            (1,'sporttery','主队1'), (1,'sporttery','客队')""")
    response = detail(client, 1, "roster")
    for side in ("home", "away"):
        assert response["teams"][side]["id"] is None
        assert response["teams"][side]["identity_status"] == "ambiguous"
        assert response["lineups"][side] is None
    assert response["injuries"] == []
    event = client.get("/api/events/catalog").json()["matches"][0]
    assert event["home_team_id"] is None and event["away_team_id"] is None


def test_detail_overview_uses_registered_names_and_prior_confirmed_scores(catalog):
    client, conn = catalog
    add(conn, 1, NOW, "Settled")
    add_result(conn, 1, "confirmed", (2, 0))
    with conn.cursor() as cur:
        cur.execute("INSERT INTO teams(id,team_name_cn) VALUES (1,'主队1'), (2,'客队')")
        cur.execute("""INSERT INTO team_aliases (team_id,source_name,alias_name) VALUES
            (1,'sporttery','主队1'), (1,'sporttery','主队旧称'),
            (2,'sporttery','客队'), (2,'sporttery','客队旧称'),
            (1,'titan007','外部同名')""")
    fixtures = (
        (2, -1, "主队旧称", "客队旧称", "scheduled", "confirmed", (0, 2)),
        (3, -2, "客队", "主队1", "Finished", "final", (0, 1)),
        (4, -3, "主队1", "客队", "Settled", "confirmed", (0, 0)),
        (5, -4, "主队1", "客队", "Settled", "pending", (4, 2)),
        (6, 1, "主队1", "客队", "Settled", "confirmed", (4, 2)),
        (7, -5, "主队1", "客队", "Settled", "confirmed", (4, 2)),
        (8, -6, "主队1", "客队", "Settled", "void", (1, 0)),
        (9, -7, "主队1", "主队旧称", "Settled", "confirmed", (1, 0)),
        (10, -8, "外部同名", "另一队", "Settled", "confirmed", (1, 0)),
    )
    for ident, hours, home, away, match_status, result_status, goals in fixtures:
        add(conn, ident, NOW + timedelta(hours=hours), match_status, home=home, away=away)
        add_result(conn, ident, result_status, goals)
    with conn.cursor() as cur:
        cur.execute("""UPDATE official_matches SET raw_json='{"source":"500.com"}' WHERE id=7""")

    response = detail(client, 1, "overview")
    h2h = response["h2h"]
    assert (h2h["total_matches"], h2h["home_wins"], h2h["draws"], h2h["away_wins"]) == (
        3,
        1,
        1,
        1,
    )
    assert h2h["recent_matches"][0]["away"] == "客队旧称"
    assert [row["status"] for row in response["form"]["home"]] == ["L", "W", "D"]
    assert [row["status"] for row in response["form"]["away"]] == ["W", "L", "D"]


def test_detail_standings_are_from_the_match_competition_and_time(catalog):
    client, conn = catalog
    add(conn, 1, NOW)
    with conn.cursor() as cur:
        cur.execute("INSERT INTO teams(id,team_name_cn) VALUES (1,'主队1'), (2,'客队')")
        cur.execute("""INSERT INTO team_aliases (team_id,source_name,alias_name) VALUES
            (1,'sporttery','主队1'), (2,'sporttery','客队')""")
        cur.execute("""INSERT INTO competitions
            (id,competition_code,competition_name_cn,competition_type) VALUES
            (1,'league','英超','league'), (2,'cup','联赛杯','cup')""")
        cur.execute("""INSERT INTO seasons(id,season_code,season_name,start_date,end_date) VALUES
            (1,'2026/27','2026/27','2026-08-01','2027-05-31'),
            (2,'2025/26','2025/26','2025-08-01','2026-05-31')""")
        cur.execute("""INSERT INTO competition_seasons(id,competition_id,season_id) VALUES
            (1,1,1),(2,2,1),(3,1,2)""")
        cur.execute("""INSERT INTO season_standings_snapshots
            (competition_season_id,team_id,snapshot_time,rank,points) VALUES
            (1,1,'2026-11-12 11:00',1,21),(1,2,'2026-11-12 11:00',2,19),
            (1,1,'2026-11-14 11:00',3,33),(2,1,'2026-11-13 11:00',5,10),
            (3,1,'2026-11-13 10:00',7,55)""")

    response = detail(client, 1, "data")
    assert [(row["rank"], row["points"]) for row in response["standings"]] == [(1, 21), (2, 19)]


def test_history_verified_alias_does_not_duplicate_rows_or_expose_pending_scores(catalog):
    client, conn = catalog
    for i in (1, 2):
        add(conn, i, NOW - timedelta(days=i), status="finished", home="伍尔弗汉普顿")
        add_result(conn, i, "confirmed" if i == 1 else "pending", (0, 1))
    with conn.cursor() as cur:
        cur.execute("""INSERT INTO teams(team_code,team_name_cn,short_name,country)
                      VALUES ('wolves','伍尔弗汉普顿','狼队','England') RETURNING id""")
        tid = cur.fetchone()[0]
        for source, name in (
            ("sporttery", "伍尔弗汉普顿"),
            ("titan007", "狼队"),
            ("titan007", "狼队全称"),
        ):
            cur.execute(
                """INSERT INTO team_aliases(team_id,source_name,alias_name,is_verified)
                        VALUES (%s,%s,%s,true)""",
                (tid, source, name),
            )
    data = read(client, scope="history", date_from="2026-11-11", date_to="2026-11-12", q="狼队")
    assert data["total"] == 2
    assert [(r["ft_home"], r["ft_away"]) for r in data["matches"]] == [(None, None), (0, 1)]
