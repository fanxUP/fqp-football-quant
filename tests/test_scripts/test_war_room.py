from datetime import UTC, date, datetime
from unittest.mock import Mock

from apps.backend.src.services import war_room
from scripts.live_squads import roster_sheet


def sheet():
    players = [
        dict(
            athlete=dict(id=str(i), displayName=f"Player {i}"),
            starter=i <= 11,
            jersey=str(i + 20),
            formationPlace=str(i),
        )
        for i in range(1, 14)
    ]
    return dict(team={"id": "1"}, formation="4-4-2", homeAway="home", roster=players)


def test_roster_fields_and_duplicates():
    raw = sheet()
    result = roster_sheet(raw)
    assert result["formation"] == "4-4-2"
    assert len(result["bench"]) == 2
    assert result["starters"][0]["slot"] == "1"
    assert result["starters"][0]["number"] == "21"
    raw["roster"][1] = raw["roster"][0]
    assert roster_sheet(raw) is None


def test_roster_keeps_only_athlete_supplied_espn_headshots():
    raw = sheet()
    raw["roster"][0]["athlete"]["headshot"] = {
        "href": "https://a.espncdn.com/i/headshots/soccer/players/full/85400.png"
    }
    raw["roster"][1]["athlete"]["headshot"] = {
        "href": "https://images.example.test/i/headshots/soccer/players/full/85401.png"
    }

    result = roster_sheet(raw)

    assert result["starters"][0]["provider_photo_url"] == (
        "https://a.espncdn.com/i/headshots/soccer/players/full/85400.png"
    )
    assert result["starters"][1]["provider_photo_url"] is None


def test_post_requires_exact_event_time_and_side(tmp_path, monkeypatch):
    import json

    monkeypatch.setattr(war_room, "ROOT", tmp_path)
    monkeypatch.setattr(war_room, "CLUBS", {"1": "A"})
    (tmp_path / "post").mkdir()
    start = datetime(2026, 1, 1, tzinfo=UTC)
    game = dict(date=start.isoformat(), status={"type": {"state": "post"}})
    report = dict(header=dict(id="42", competitions=[game]), rosters=[sheet()])
    (tmp_path / "post/r42.json").write_text(json.dumps(report))
    assert "home" in war_room.post_sheets("42", start, {"home": "A"})
    assert not war_room.post_sheets("42", start, {"home": "B"})
    assert not war_room.post_sheets("42", start.replace(day=2), {"home": "A"})


def test_mismatched_opponent_never_shown(monkeypatch):
    cur = Mock()
    start = datetime(2026, 1, 1, tzinfo=UTC)
    proof = dict(team_ids=[1, 2], reference_kickoff=start.isoformat(), league_name="eng.1")
    cur.fetchall.side_effect = [
        [("espn", "42", proof, None, None)],
        [(1, "A", None), (2, "B", None)],
        [],
        [],
        [],
        [],
    ]
    data = dict(roster_sheet(sheet()), competition="eng.1", side="home", opponent=3)

    def capture(_, target, cutoff):
        assert cutoff < start
        return [(1, "espn", data, cutoff)]

    monkeypatch.setattr(war_room, "snapshots", capture)
    monkeypatch.setattr(war_room, "post_sheets", lambda *args: {"home": data})
    result = war_room.board(cur, 3)
    assert not result["live"]


def test_board_uses_canonical_espn_team_codes_for_york_and_crawley_badges(monkeypatch):
    cur = Mock()
    start = datetime(2099, 1, 1, tzinfo=UTC)
    proof = dict(team_ids=[285, 121], reference_kickoff=start.isoformat(), league_name="eng.4")
    cur.fetchall.side_effect = [
        [("espn", "401880701", proof, None, None)],
        [(285, "约克城", "espn:315"), (121, "克劳利", "espn:2594")],
        [],
        [],
        [],
    ]
    monkeypatch.setattr(war_room, "CLUBS", {"unsupported": "不匹配名称"})
    monkeypatch.setattr(war_room, "snapshots", lambda *args: [])

    board = war_room.board(cur, 401880701)

    assert board["badges"] == {"home": "315", "away": "2594"}


def test_catalog_uses_beijing_date_for_a_fixture_crossing_utc_midnight():
    cur = Mock()
    cur.fetchall.side_effect = [
        [(date(2026, 12, 31),)],
        [],
        [],
        [],
    ]

    result = war_room.catalog(cur, None, None, fixture=6898)

    assert result == {"day": date(2026, 12, 31), "matches": []}
    assert cur.execute.call_args_list[1].args[1] == (
        date(2026, 12, 31),
        date(2027, 1, 1),
    )


def test_catalog_refuses_ambiguous_fixture_source_dates():
    cur = Mock()
    cur.fetchall.return_value = [(date(2026, 12, 30),), (date(2026, 12, 31),)]

    result = war_room.catalog(cur, None, None, fixture=6898)

    assert result == {"day": None, "matches": [], "conflict": True}
    cur.execute.assert_called_once()


def test_catalog_includes_titan_only_fixtures_by_verified_source_identity():
    cur = Mock()
    proof = dict(
        team_ids=[47, 158],
        reference_kickoff="2025-07-14T03:00:00",
        league_name="世俱杯",
    )
    cur.fetchall.side_effect = [
        [(date(2025, 7, 14),)],
        [],
        [],
        [(6889, "2786434", proof, "切尔西", "巴黎圣日耳曼")],
    ]
    result = war_room.catalog(cur, None, None, fixture=6889)
    assert result["day"] == date(2025, 7, 14)
    assert result["matches"] == [
        dict(
            official=None,
            fixture=6889,
            teams=[47, 158],
            kickoff="2025-07-14T03:00:00",
            league="世俱杯",
            home="切尔西",
            away="巴黎圣日耳曼",
            code="2786434",
        )
    ]


def test_catalog_includes_completed_espn_fixture_without_titan_match_link():
    cur = Mock()
    start = datetime(2027, 1, 1, 15, tzinfo=UTC)
    proof = dict(
        team_ids=[136, 105],
        reference_kickoff=start.isoformat(),
        league_name="eng.3",
    )
    cur.fetchall.side_effect = [
        [],
        [(6980, proof, "莱顿东方", "牛津联")],
        [],
    ]

    result = war_room.catalog(cur, date(2027, 1, 1), None)

    assert result["matches"] == [
        dict(
            official=None,
            fixture=6980,
            teams=[136, 105],
            kickoff="2027-01-01T23:00:00",
            league="eng.3",
            home="莱顿东方",
            away="牛津联",
        )
    ]


def test_season_without_espn_checks_identity_and_cutoff(tmp_path, monkeypatch):
    import json
    import os

    monkeypatch.setattr(war_room, "BULK", tmp_path)
    start = datetime(2027, 1, 1, tzinfo=UTC)
    path = tmp_path / "listed/fixture-8.json"
    path.parent.mkdir()
    form = dict(
        home=dict(team_id=1, played=3, points=4, goals=5, against=6), away=dict(team_id=2, played=0)
    )
    path.write_text(json.dumps(dict(fixture_id=8, kickoff="2027-01-01T08:00:00", form=form)))
    os.utime(path, (1, 1))
    cur = Mock()
    forecast = dict(home=1, away=2, kickoff=start.isoformat(), fixture_id=8, mode="prematch")
    cur.fetchall.side_effect = [
        [(None, None, forecast, start, start)],
        [(1, "A", None), (2, "B", None)],
        [],
        [],
        [],
    ]
    board = war_room.board(cur, 8)
    assert board["season"] == {"home": dict(played=3, points=4, goals=5, against=6)}
    assert "form" not in board
    assert not war_room.season_form(8, start, [2, 1])
    assert not war_room.season_form(8, start.replace(hour=1), [1, 2])
    os.utime(path, (start.timestamp(), start.timestamp()))
    assert not war_room.season_form(8, start, [1, 2])


def test_rejected_sheet_does_not_trigger_photo_lookup(monkeypatch):
    cur = Mock()
    start = datetime(2020, 1, 1, tzinfo=UTC)
    proof = dict(team_ids=[1, 2], reference_kickoff=start.isoformat(), league_name="eng.1")
    cur.fetchall.side_effect = [
        [("espn", "42", proof, None, None)],
        [(1, "A", None), (2, "B", None)],
        [],
        [],
        [],
    ]
    monkeypatch.setattr(war_room, "snapshots", lambda *args: [])
    row = roster_sheet(sheet())
    monkeypatch.setattr(war_room, "post_sheets", lambda *args: dict(home=row, away=row))
    assert not war_room.board(cur, 3)["post"]
    assert not any("football_player_sources" in call.args[0] for call in cur.execute.call_args_list)


def test_titan_link_exposes_saved_stats_and_validated_lineups(monkeypatch):
    cur = Mock()
    start = datetime(2026, 1, 1, tzinfo=UTC)
    proof = dict(team_ids=[1, 2], reference_kickoff=start.isoformat(), league_name="cup")
    lineups = [
        dict(
            side=side,
            player_id=f"espn:{100 + i + (0 if side == 'home' else 20)}",
            player_name=f"Player {side} {i}",
            number=str(i),
            position=position,
            starter=1,
        )
        for side in ("home", "away")
        for i, position in enumerate(
            ["G", "LB", "CD-L", "CD-R", "RB", "LM", "CM", "RM", "AM", "F", "CF"]
        )
    ]
    stats = {
        "射门": {"home": "10", "away": "8"},
        "射正": {"home": "5", "away": "6"},
        "角球": {"home": "3", "away": "5"},
    }
    cur.fetchall.side_effect = [
        [("titan007", "2786434", proof, None, None)],
        [(1, "切尔西", None), (2, "巴黎圣日耳曼", None)],
        [(1, 24), (2, 271)],
        [
            ("stats", stats, "https://site.api.espn.com/scoreboard?dates=20260101"),
            ("lineups", lineups, "https://site.api.espn.com/summary?event=735958"),
        ],
        [],
        [],
    ]
    monkeypatch.setattr(war_room, "snapshots", lambda *args: [])

    board = war_room.board(cur, 8)

    assert board["teams"] == [1, 2]
    assert board["titan_teams"] == {"home": 24, "away": 271}
    assert board["stats"] == {
        "home": {"shots": 10.0, "on_target": 5.0, "corners": 3.0},
        "away": {"shots": 8.0, "on_target": 6.0, "corners": 5.0},
    }
    assert board["stats_source"] == "ESPN"
    assert [len(board["post"][side]["starters"]) for side in ("home", "away")] == [11, 11]
    assert board["post"]["home"]["source"] == "ESPN"


def test_espn_linked_fixture_reads_titan_details_without_titan_match_link(monkeypatch):
    cur = Mock()
    start = datetime(2026, 1, 1, 15, tzinfo=UTC)
    proof = dict(team_ids=[136, 105], reference_kickoff=start.isoformat(), league_name="eng.3")
    stats = {
        "射门": {"home": "12", "away": "7"},
        "射正": {"home": "5", "away": "3"},
        "角球": {"home": "8", "away": "2"},
    }
    lineups = [
        dict(
            side=side,
            player_id=str(player_id),
            player_name=f"Player {side} {index}",
            number=str(index),
            position="MF",
            starter=True,
        )
        for side, offset in (("home", 0), ("away", 20))
        for index, player_id in enumerate(range(offset + 1, offset + 12), 1)
    ]
    cur.fetchall.side_effect = [
        [("espn", "401880020", proof, None, None)],
        [(136, "莱顿东方", "espn:309"), (105, "牛津联", "espn:311")],
        [],
        [
            ("stats", stats, "https://live.titan007.com/detail/3007300cn.htm"),
            ("lineups", lineups, "https://live.titan007.com/detail/3007300cn.htm"),
        ],
        [],
        [],
    ]
    monkeypatch.setattr(war_room, "snapshots", lambda *args: [])
    monkeypatch.setattr(war_room, "post_sheets", lambda *args: {})
    monkeypatch.setattr(war_room, "player_asset_paths", lambda _: {})

    board = war_room.board(cur, 6980)

    assert board["teams"] == [136, 105]
    assert board["titan_teams"] == {}
    assert board["stats_source"] == "Titan007"
    assert board["stats"]["home"] == {"shots": 12.0, "on_target": 5.0, "corners": 8.0}
    assert [len(board["post"][side]["starters"]) for side in ("home", "away")] == [11, 11]
    assert board["post"]["home"]["source"] == "Titan007"


def test_recent_statistics_uses_only_prior_verified_games():
    cur = Mock()
    cur.fetchall.return_value = [
        (
            7,
            {"team_ids": [1, 3]},
            {
                "射门": {"home": "14", "away": "9"},
                "射正": {"home": "6", "away": "2"},
                "角球": {"home": "4", "away": "3"},
            },
        ),
        (
            6,
            {"team_ids": [2, 1]},
            {"射门": {"home": "8", "away": "12"}, "角球": {"home": "1", "away": "5"}},
        ),
    ]
    cutoff = datetime(2026, 1, 10, tzinfo=UTC)
    assert war_room._recent_statistics(cur, [1, 2], cutoff) == {
        "home": {"samples": 2, "shots": 13.0, "on_target": 6.0, "corners": 4.5},
        "away": {"samples": 1, "shots": 8.0, "corners": 1.0},
    }
    sql = cur.execute.call_args.args[0]
    assert "reference_kickoff" in sql and "< %s" in sql
    assert "football_fixture_source_links" in sql
