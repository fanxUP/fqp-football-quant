"""Integration tests for teams and features endpoints."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest


@pytest.mark.parametrize("value", [0, None])
def test_match_detail_preserves_zero_and_unknown_numeric_evidence(client, value):
    conn, cur = MagicMock(), MagicMock()
    conn.__enter__.return_value = conn
    conn.cursor.return_value.__enter__.return_value = cur
    kickoff = datetime(2026, 10, 29, 20)
    match = (101, "联赛", "主队", "客队", kickoff, "scheduled", "selling")
    cur.fetchone.side_effect = [match + (None,) * 17, (value,) * 21]
    cur.fetchall.side_effect = [
        [("maher_poisson", "spf", "3", value, value, value, value, value, kickoff)],
        [],
        [],
        [],
    ]
    with patch("apps.backend.src.routers.teams.get_db", return_value=conn):
        response = client.get("/api/matches/101/detail")
    assert response.status_code == 200
    data = response.json()
    for name, actual in data["feature_snapshot"].items():
        assert actual == value, name
    prediction = data["predictions"]["models"][0]
    for name in ("model_probability", "market_probability", "fair_odds", "ev", "confidence"):
        assert prediction[name] == value, name
    assert data["predictions"]["best_ev_model"] == ("maher_poisson" if value == 0 else None)


class TestTeamsEndpoint:
    def test_war_room_rejects_two_match_identifier_namespaces(self, client):
        with patch("apps.backend.src.routers.teams.get_db") as get_db:
            response = client.get("/api/war-room?official=1&fixture=2")

        assert response.status_code == 422
        get_db.assert_not_called()

    def test_count_only_does_not_read_team_profiles_or_list_payload(self, client, mock_conn):
        conn, cur = mock_conn
        conn.__enter__.return_value = conn
        cur.fetchone.return_value = (812,)
        with patch("apps.backend.src.routers.teams.get_db", return_value=conn):
            response = client.get("/api/teams?count_only=true")
        assert response.status_code == 200
        assert response.json() == {"teams": [], "total": 812}
        cur.execute.assert_called_once_with("SELECT COUNT(*) FROM teams")
        cur.fetchall.assert_not_called()

    def test_returns_empty_list_when_no_teams(self, client):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = []

        with patch("apps.backend.src.routers.teams.get_db", return_value=mock_conn):
            resp = client.get("/api/teams")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["teams"] == []

    def test_returns_team_mappings(self, client):
        # Columns: id, team_code, team_name_cn, team_name_en, country, short_name, alias_count, profile_count
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = [
            (1, "MUFC", "曼联", "Manchester United", "英格兰", "曼联", 3, 1),
            (2, "RM", "皇家马德里", "Real Madrid", "西班牙", "皇马", 2, 1),
        ]

        with patch("apps.backend.src.routers.teams.get_db", return_value=mock_conn):
            resp = client.get("/api/teams")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2
        assert len(data["teams"]) == 2
        assert data["teams"][0]["team_name_cn"] == "曼联"
        assert data["teams"][0]["team_code"] == "MUFC"

    def test_today_matches_use_shanghai_business_date(self, client):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        from datetime import datetime

        kickoff = datetime(2026, 12, 12, 20)
        row = (1, "联赛", "甲", "乙", kickoff, "scheduled", "001", 70, 2, None, None, None)
        mock_cur.fetchall.return_value = [
            (*row, datetime(2026, 12, 12, 16), {"lineup": "partial"}),
            (2, *row[1:7], None, 0, None, None, None, None, None),
        ]

        with patch("apps.backend.src.routers.teams.get_db", return_value=mock_conn):
            response = client.get("/api/matches/today")

        first, second = response.json()["matches"]
        assert first["dimension_status"] == {"lineup": "partial"}
        assert first["snapshot_time"] == "2026-12-12T16:00:00"
        assert second["snapshot_time"] is None
        assert second["dimension_status"] is None

        assert response.status_code == 200
        query = mock_cur.execute.call_args.args[0]
        assert "timezone('Asia/Shanghai', NOW())::date" in query


class TestFeaturesSnapshotsEndpoint:
    def test_returns_empty_list_when_no_snapshots(self, client):
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.return_value = []

        with patch("apps.backend.src.routers.teams.get_db", return_value=mock_conn):
            resp = client.get("/api/features/snapshots?limit=10")
        assert resp.status_code == 200
        data = resp.json()
        assert data["snapshots"] == []
        assert data["observed_batches"] == []
        assert data["total"] == 0
        mock_cur.execute.assert_called_once()

    def test_returns_snapshots_with_fields(self, client):
        # Columns: id, match_id, snapshot_time, feature_version,
        #          home_team_id, away_team_id,
        #          data_completeness_score, uncertainty_score,
        #          home_rest_days, away_rest_days, rest_days_diff,
        #          home_team_name, away_team_name, league_name,
        #          official_match_code, kickoff_time, match_num_str, dimension_status
        now = datetime(2025, 1, 1, 10, 0, 0)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.side_effect = [
            [
                (
                    1,
                    101,
                    now,
                    "v2.1",
                    201,
                    301,
                    0.85,
                    0.12,
                    3,
                    4,
                    -1,
                    "曼联",
                    "利物浦",
                    "英超",
                    "001",
                    now,
                    "周三001",
                    {"injury": "missing"},
                ),
            ],
            [
                (
                    9,
                    101,
                    "cutoff-id-9",
                    now,
                    "observed_input_v2",
                    "observed-form/v3",
                    "complete",
                    55,
                    55,
                    30,
                    20,
                ),
            ],
        ]

        with patch("apps.backend.src.routers.teams.get_db", return_value=mock_conn):
            resp = client.get("/api/features/snapshots?limit=10")
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["snapshots"]) == 1
        s = data["snapshots"][0]
        assert s["dimension_status"] == {"injury": "missing"}
        assert s["match_id"] == 101
        assert s["home_team_name"] == "曼联"
        assert s["away_team_name"] == "利物浦"
        assert s["league_name"] == "英超"
        assert s["data_completeness_score"] == 0.85
        assert s["official_match_code"] == "001"
        assert s["match_num_str"] == "周三001"
        batch = data["observed_batches"][0]
        assert batch["match_id"] == 101
        assert batch["cutoff_as_of"] == now.isoformat()
        assert batch["required_fields_count"] == 55
        assert batch["value_fields_count"] == 30
        assert batch["unknown_fields_count"] == 20
        assert "DISTINCT ON (fb.match_id)" in mock_cur.execute.call_args.args[0]

    def test_handles_null_completeness(self, client):
        now = datetime(2025, 1, 1, 10, 0, 0)
        mock_conn = MagicMock()
        mock_cur = MagicMock()
        mock_conn.__enter__.return_value = mock_conn
        mock_conn.cursor.return_value.__enter__.return_value = mock_cur
        mock_cur.fetchall.side_effect = [
            [
                (
                    1,
                    101,
                    now,
                    "v2.1",
                    201,
                    301,
                    None,
                    None,
                    3,
                    4,
                    -1,
                    "曼联",
                    "利物浦",
                    "英超",
                    "001",
                    now,
                    "周三001",
                    None,
                ),
            ],
            [],
        ]

        with patch("apps.backend.src.routers.teams.get_db", return_value=mock_conn):
            resp = client.get("/api/features/snapshots?limit=10")
        assert resp.status_code == 200
        s = resp.json()["snapshots"][0]
        assert s["data_completeness_score"] is None
        assert s["uncertainty_score"] is None

    def test_snapshot_limit_is_bounded_without_database_access(self, client):
        with patch("apps.backend.src.routers.teams.get_db") as db:
            response = client.get("/api/features/snapshots?limit=101")
        assert response.status_code == 422
        db.assert_not_called()


def test_match_detail_uses_latest_prematch_features_and_all_option_predictions(client):
    now = datetime(2026, 7, 14, 12, 0, 0)
    match_row = (
        101,
        "英超",
        "曼联",
        "利物浦",
        now,
        "Settled",
        "closed",
        None,
        None,
        2,
        1,
        "3",
        "confirmed",
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
    )
    conn = MagicMock()
    cur = MagicMock()
    conn.__enter__.return_value = conn
    conn.cursor.return_value.__enter__.return_value = cur
    cur.fetchone.side_effect = [match_row, None, None, None, None]
    cur.fetchall.return_value = []

    with patch("apps.backend.src.routers.teams.get_db", return_value=conn):
        response = client.get("/api/matches/101/detail")

    assert response.status_code == 200
    queries = [" ".join(call.args[0].split()) for call in cur.execute.call_args_list]
    feature_query = next(q for q in queries if "FROM match_feature_snapshots" in q)
    prediction_query = next(q for q in queries if "FROM canonical_prediction_rows mp" in q)
    assert "snapshot_time <" in feature_query
    assert "mp.predict_time <" in prediction_query
    assert "mp.validation_status = 'valid'" in prediction_query
    assert "DISTINCT ON (mv.model_name, mp.play_type, mp.option_code)" in prediction_query


def _roster_detail_cursor():
    """Dispatch SQL mocks by query, avoiding unrelated detail-query ordering."""
    conn, cur = MagicMock(), MagicMock()
    conn.__enter__.return_value = conn
    conn.cursor.return_value.__enter__.return_value = cur
    state = {"query": "", "args": ()}

    def execute(query, args):
        state.update(query=query, args=args)

    def one():
        query = state["query"]
        if "FROM official_matches m" in query and "WHERE m.id = %(match_id)s" in query:
            return (
                101,
                "联赛",
                "主队",
                "客队",
                datetime(2026, 10, 9, 20),
                "Selling",
                "selling",
                None,
                None,
                None,
                None,
                None,
                None,
                1,
                "主队",
                None,
                None,
                None,
                2,
                "客队",
                None,
                None,
                None,
                None,
            )
        if "FROM match_lineup_snapshots" in query and state["args"][1] == 1:
            return (
                11,
                "4-3-3",
                0,
                0,
                0,
                "confirmed",
                "来源",
                datetime(2026, 10, 9, 19),
                datetime(2026, 10, 9, 19, 5),
                101,
                1,
            )
        return None

    def many():
        if "FROM match_lineup_players" in state["query"]:
            return [(7, True, False, "DF", "边路", "球员", None, "DF")]
        if "player_availability_snapshots" in state["query"] and state["args"][0] == 1:
            return [
                (
                    1,
                    "injured",
                    "旧伤",
                    None,
                    None,
                    0,
                    "球员",
                    None,
                    "DF",
                    7,
                    51,
                    "伤停来源",
                    datetime(2026, 10, 10, 10),
                    datetime(2026, 10, 10, 10, 5),
                )
            ]
        return []

    cur.execute.side_effect = execute
    cur.fetchone.side_effect = one
    cur.fetchall.side_effect = many
    return conn, cur


def test_match_roster_includes_source_time_identity_and_real_zero(client):
    conn, _ = _roster_detail_cursor()
    with patch("apps.backend.src.routers.teams.get_db", return_value=conn):
        response = client.get("/api/matches/101/detail")
    assert response.status_code == 200
    lineup = response.json()["lineups"]["home"]
    assert lineup["snapshot_id"] == 11
    assert lineup["match_id"] == 101 and lineup["team_id"] == 1
    assert lineup["source"] == "来源"
    assert lineup["snapshot_time"] == "2026-10-09T19:00:00"
    assert lineup["collected_at"] == "2026-10-09T19:05:00"
    assert lineup["strength_score"] == 0 and lineup["starting_11_value"] == 0
    assert "jersey_number" not in lineup["players"][0]


def test_latest_availability_is_selected_before_filtering_injured_status(client):
    conn, cur = _roster_detail_cursor()
    with patch("apps.backend.src.routers.teams.get_db", return_value=conn):
        data = client.get("/api/matches/101/detail").json()
    queries = [" ".join(call.args[0].split()) for call in cur.execute.call_args_list]
    query = next(q for q in queries if "player_availability_snapshots" in q)
    assert "DISTINCT ON (player_id)" in query
    assert "ORDER BY player_id, snapshot_time DESC, id DESC" in query
    assert query.index("availability_status IN") > query.index(") latest")
    assert "LIMIT 20" in query
    assert data["availability_scope"] == "latest_per_player_team"
    assert data["availability_limit_per_team"] == 20


def test_injuries_include_player_and_snapshot_provenance_with_zero_score(client):
    conn, _ = _roster_detail_cursor()
    with patch("apps.backend.src.routers.teams.get_db", return_value=conn):
        data = client.get("/api/matches/101/detail").json()
    injury = data["injuries"][0]
    assert injury["player_id"] == 7 and injury["snapshot_id"] == 51
    assert injury["source"] == "伤停来源"
    assert injury["snapshot_time"] == "2026-10-10T10:00:00"
    assert injury["collected_at"] == "2026-10-10T10:05:00"
    assert injury["impact_score"] == 0


def test_latest_lineup_uses_deterministic_snapshot_order(client):
    conn, cur = _roster_detail_cursor()
    with patch("apps.backend.src.routers.teams.get_db", return_value=conn):
        response = client.get("/api/matches/101/detail")
    assert response.status_code == 200
    query = next(
        call.args[0]
        for call in cur.execute.call_args_list
        if "FROM match_lineup_snapshots" in call.args[0]
    )
    assert "ORDER BY mls.snapshot_time DESC, mls.id DESC LIMIT 1" in query


@pytest.mark.parametrize(
    ("section", "fields", "query_count", "tables"),
    [
        (
            "core",
            {"feature_snapshot", "predictions"},
            3,
            {"match_feature_snapshots", "canonical_prediction_rows"},
        ),
        ("overview", {"h2h", "form"}, 4, set()),
        ("room", {"h2h", "form"}, 4, set()),
        (
            "data",
            {"lineups", "standings"},
            5,
            {"match_lineup_snapshots", "match_lineup_players", "season_standings_snapshots"},
        ),
        (
            "injuries",
            {"injuries", "availability_scope", "availability_limit_per_team"},
            3,
            {"player_availability_snapshots"},
        ),
        (
            "roster",
            {"lineups", "injuries", "availability_scope", "availability_limit_per_team"},
            6,
            {"match_lineup_snapshots", "match_lineup_players", "player_availability_snapshots"},
        ),
    ],
)
def test_detail_sections_only_read_requested_evidence(client, section, fields, query_count, tables):
    conn, cur = _roster_detail_cursor()
    with patch("apps.backend.src.routers.teams.get_db", return_value=conn):
        response = client.get(f"/api/matches/101/detail?section={section}")
    assert response.status_code == 200
    data = response.json()
    assert data["match"]["id"] == 101
    assert set(data) == {"match", "teams", "scores"} | fields
    assert cur.execute.call_count == query_count
    queries = " ".join(call.args[0] for call in cur.execute.call_args_list)
    optional_tables = {
        "match_feature_snapshots",
        "canonical_prediction_rows",
        "match_lineup_snapshots",
        "match_lineup_players",
        "season_standings_snapshots",
        "player_availability_snapshots",
    }
    for table in optional_tables:
        assert (table in queries) == (table in tables), table
    full_conn, _ = _roster_detail_cursor()
    with patch("apps.backend.src.routers.teams.get_db", return_value=full_conn):
        full = client.get("/api/matches/101/detail").json()
    assert data == {key: full[key] for key in data}


def test_detail_full_default_and_explicit_all_are_backward_compatible(client):
    results = []
    counts = []
    for query in ("", "?section=all"):
        conn, cur = _roster_detail_cursor()
        with patch("apps.backend.src.routers.teams.get_db", return_value=conn):
            response = client.get(f"/api/matches/101/detail{query}")
        assert response.status_code == 200
        results.append(response.json())
        counts.append(cur.execute.call_count)
    assert results[0] == results[1]
    assert set(results[0]) == {
        "match",
        "scores",
        "teams",
        "feature_snapshot",
        "predictions",
        "h2h",
        "form",
        "lineups",
        "standings",
        "injuries",
        "availability_scope",
        "availability_limit_per_team",
    }
    assert counts == [12, 12]


def test_invalid_detail_section_does_not_acquire_database(client):
    with patch("apps.backend.src.routers.teams.get_db") as db:
        response = client.get("/api/matches/101/detail?section=invalid")
    assert response.status_code == 422
    db.assert_not_called()


@pytest.mark.parametrize("section", ["core", "overview", "room", "data", "injuries", "roster"])
def test_detail_sections_keep_missing_match_as_404(client, section):
    conn, cur = _roster_detail_cursor()
    cur.fetchone.side_effect = None
    cur.fetchone.return_value = None
    with patch("apps.backend.src.routers.teams.get_db", return_value=conn):
        response = client.get(f"/api/matches/404/detail?section={section}")
    assert response.status_code == 404
    assert cur.execute.call_count == 1
