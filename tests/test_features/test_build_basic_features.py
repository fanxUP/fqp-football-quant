from datetime import datetime

from scripts.features.build_basic_features import compute_rest_days, compute_team_form


def test_team_form_uses_verified_sporttery_aliases_for_team_identity(mock_conn):
    conn, cur = mock_conn
    cur.fetchall.return_value = [
        (True, 2, 1, datetime(2025, 7, 1, 8, 0)),
    ]

    form = compute_team_form(
        "亚特兰大联",
        "2026-07-18T08:10:00",
        last_n=10,
        conn=conn,
        team_id=1360,
    )

    assert form["matches_played"] == 1
    assert form["wins"] == 1
    assert form["goals_for"] == 2
    assert form["goals_against"] == 1
    assert cur.execute.call_args.args[1]["team_id"] == 1360
    assert "team_aliases" in cur.execute.call_args.args[0]


def test_rest_days_uses_verified_sporttery_aliases_for_team_identity(mock_conn):
    conn, cur = mock_conn
    cur.fetchone.return_value = (datetime(2026, 7, 10, 8, 0),)

    rest_days = compute_rest_days(
        "亚特兰大联",
        "2026-07-18T08:10:00",
        conn,
        team_id=1360,
    )

    assert rest_days == 8
    assert cur.execute.call_args.args[1]["team_id"] == 1360
    assert "team_aliases" in cur.execute.call_args.args[0]


def test_team_form_requires_final_complete_nonnegative_official_scores(mock_conn):
    conn, cur = mock_conn
    cur.fetchall.return_value = []
    assert compute_team_form("home", "2026-10-17T20:00:00", 10, conn=conn)["matches_played"] == 0
    sql = cur.execute.call_args.args[0]
    assert "r.result_status IN ('final', 'confirmed')" in sql
    assert "r.full_home_goals >= 0" in sql
    assert "r.full_away_goals >= 0" in sql


def test_form_and_rest_share_snapshot_and_source_ids(mock_conn):
    conn, cur = mock_conn
    cur.fetchall.return_value = [
        (False, 0, 2, datetime(2026, 12, 12, 18), "titan007:501", 101),
        (True, 1, 1, datetime(2026, 12, 9, 19), "sporttery:77", 102),
    ]
    kickoff = "2026-12-20T12:00:00Z"
    snapshot = "2026-12-16T11:00:00+08:00"
    form = compute_team_form("", kickoff, 10, conn, team_id=9, as_of=snapshot)
    assert form["recent_form_5"] == "WD"
    assert [m["fixture_id"] for m in form["matches"]] == [101, 102]
    sql, params = cur.execute.call_args.args
    assert params["cutoff"] == datetime(2026, 12, 16, 11)
    assert "league_reference_fixtures" in sql and "NOT EXISTS" in sql
    cur.fetchone.return_value = (datetime(2026, 12, 12, 18),)
    assert compute_rest_days("", kickoff, conn, 9, as_of=snapshot) == 8
    assert cur.execute.call_args.args[1]["cutoff"] == params["cutoff"]


def test_snapshot_cannot_move_cutoff_past_kickoff(mock_conn):
    conn, cur = mock_conn
    cur.fetchall.return_value = []
    compute_team_form("", "2026-12-10T12:00:00Z", 5, conn, 1, as_of="2026-12-11")
    assert cur.execute.call_args.args[1]["cutoff"] == datetime(2026, 12, 10, 20)
