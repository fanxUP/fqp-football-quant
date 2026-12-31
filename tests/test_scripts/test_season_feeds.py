from scripts.detail_evidence import squad
from scripts.opta_performance import regulation, validated
from scripts.scoreboard_details import provider_fixture, text_shots


def test_regulation_own_goal_blocked_shot_and_duplicate():
    rows = [(1, "away", 16, {"28": None}), (2, "home", 15, {"82": None}), (3, "away", 15, {})]
    g = dict(hg=1, ag=0)
    assert regulation(rows, g) == {
        "射门": {"home": "1", "away": "1"},
        "射正": {"home": "0", "away": "1"},
    }
    assert regulation(rows + rows, g) is None


def test_shooter_before_keeper_and_regulation_boundary():
    d = {
        "header": {
            "competitions": [
                {
                    "competitors": [
                        {"team": {"displayName": t}, "homeAway": s}
                        for s, t in [("home", "A"), ("away", "B")]
                    ]
                }
            ]
        },
        "commentary": [
            {"text": t}
            for t in [
                "Attempt saved. X (A) shot is saved by Y (B).",
                "Attempt missed. Y (B)",
                "Second Half ends",
                "Goal! Y (B)",
            ]
        ],
    }
    assert text_shots(d, dict(hg=0, ag=0))["射正"] == {"home": "1", "away": "0"}
    assert not text_shots(d, dict(hg=0, ag=1))


def test_administrative_score_remains_intact():
    g = dict(
        titan="2914202",
        source_competition_id="英锦赛",
        home_name="卢顿",
        away_name="斯文登",
        hg=3,
        ag=0,
    )
    assert provider_fixture(g)["hg"] == 1 and g["hg"] == 3


def test_no_unknown_or_extra_time_players():
    rows = [
        (s + str(i), s, "A", 90, 1, 1, 0, 0, 1, 1, 0, 0, 0)
        for i in range(11)
        for s in ["home", "away"]
    ]
    roster = [("", r[1], r[0]) for r in rows]
    assert len(validated(roster, rows)) == 22
    assert not validated(roster[:-1], rows)
    assert not validated(roster, rows + rows)
    assert not validated(roster, [(*r[:3], 120, *r[4:]) for r in rows])


def test_absence_contribution_only_before_absence():
    def game(n):
        return (
            "home",
            1,
            dict(
                lineups=[dict(side="home", starter=True, player_id="opta:1", player_name="A")],
                performance={"home": [("opta:1", "A", 90, n, n, n, 0)]},
            ),
        )

    d = squad(
        [game(6), ("home", 2, {"injuryLinks": {"home": {"pl:1"}}}), game(1), game(1), game(1)],
        {"opta:1": "1"},
    )
    assert "3球" in d["missingProduction"][0] and "9球" in d["production"][0]


def test_incomplete_cardiff_stats_preserve_events(monkeypatch):
    from datetime import datetime

    from scripts import cross_details

    g = dict(
        titan="2893638", kickoff=datetime(2025, 11, 1), home_name="P", away_name="C", hg=1, ag=0
    )
    page = dict(
        header=dict(state=-1, kickoff=g["kickoff"].isoformat(), home_name="P", away_name="C"),
        home_score=1,
        away_score=0,
        stats={"射门": {"home": "1", "away": "0"}},
        events=[{"minute": "20"}],
        lineups=[],
    )
    monkeypatch.setattr(cross_details, "parse_detail_page", lambda *_: page)
    result = dict(cross_details.sections(g, "d", "var scheduleID = 2893638;"))
    assert result == {"events": [{"minute": "20"}]}


def test_daily_imports_continue_after_provider_failure(tmp_path, monkeypatch):
    import json
    import sys
    from unittest.mock import Mock

    import pytest

    from scripts import season_feeds as feeds

    monkeypatch.setattr(feeds, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["season_feeds", "--apply"])
    monkeypatch.setattr(feeds, "refresh", Mock(return_value=0))
    monkeypatch.setattr(feeds.psycopg2, "connect", Mock())
    for module, name in [
        (feeds.opta_season, "run"),
        (feeds.opta_performance, "run"),
        (feeds.opta_performance, "events"),
        (feeds.tm_season, "run"),
        (feeds.tm_history, "run"),
        (feeds.espn_performance, "run"),
        (feeds.reported_minutes, "run"),
        (feeds.reported_minutes, "opta_minutes"),
        (feeds.roster_identity, "daily"),
    ]:
        stub = Mock(return_value={})
        stub.__module__ = module.__name__
        stub.__name__ = name
        monkeypatch.setattr(module, name, stub)
    feeds.opta_performance.run.side_effect = ValueError()
    with pytest.raises(SystemExit) as exc:
        feeds.main()
    assert exc.value.code == 1
    state = json.loads((tmp_path / "feeds.json").read_text())
    assert not state["scripts.opta_performance.run"]["ok"]
    for key in (
        "scripts.opta_performance.events",
        "scripts.tm_history.run",
        "scripts.espn_performance.run",
        "reported_minutes",
        "opta_minutes",
        "rosters",
    ):
        assert state[key]["ok"]
    feeds.roster_identity.daily.assert_called_once_with(tmp_path / "rosters14", True)
