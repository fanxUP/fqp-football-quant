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
    cur.fetchall.side_effect = [[("42", proof)], [], [(1, "A"), (2, "B")], []]
    data = dict(roster_sheet(sheet()), competition="eng.1", side="home", opponent=3)

    def capture(_, target, cutoff):
        assert cutoff < start
        return [(1, "espn", data, cutoff)]

    monkeypatch.setattr(war_room, "snapshots", capture)
    monkeypatch.setattr(war_room, "post_sheets", lambda *args: {"home": data})
    result = war_room.board(cur, 3)
    assert not result["live"]


def test_catalog_uses_beijing_date_for_a_fixture_crossing_utc_midnight():
    cur = Mock()
    cur.fetchall.side_effect = [
        [(date(2026, 12, 31),)],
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
