from datetime import datetime

from apps.backend.src.services.english_form import split_history
from scripts.detail_evidence import squad
from scripts.opta_links import comparable
from scripts.opta_season import sections
from scripts.scoreboard_details import board_day, estimate, provider_fixture, verified_report


def test_opta_missing_and_extra_time_do_not_block_starting_xi():
    rows = [
        (side, side, side + str(n), "Player", True, 90, "D", n)
        for side in ("home", "away")
        for n in range(11)
    ]
    assert set(dict(sections(rows))) == {"lineups", "appearances"}
    assert not dict(sections(rows[:-1]))
    assert not dict(sections(rows + [rows[0]]))
    for m in [None, 120, -1, 90.5]:
        assert set(dict(sections([(*rows[0][:5], m, "D", 0), *rows[1:]]))) == {"lineups"}


def test_alias_requires_name_agreement():
    assert comparable("J. García", "José García")
    assert not comparable("J. García", "David García")


def test_neutral_and_usa_calendar():
    assert (
        board_day(dict(source_competition_id="世俱杯", kickoff=datetime(2025, 7, 5, 9)))
        == "20250704"
    )
    g = dict(
        source_competition_id="英社盾",
        titan="2606864",
        home_name="曼彻斯特联",
        away_name="曼彻斯特城",
        hg=1,
        ag=1,
    )
    assert provider_fixture(g)["home_name"] == g["away_name"]
    assert provider_fixture(dict(g, titan="other"))["home_name"] == g["home_name"]


def test_extra_time_goals_must_reconcile():
    c = dict(
        date="2025-01-01T12:00Z",
        status={"type": {"name": "STATUS_FINAL_AET"}},
        competitors=[
            dict(team={"id": i}, homeAway=s, score=n)
            for i, s, n in [("360", "home", "1"), ("382", "away", "0")]
        ],
    )
    d = dict(
        header={"competitions": [c]},
        keyEvents=[
            dict(scoringPlay=True, period={"number": 3}, team={"id": "360"}, type={"text": "Goal"})
        ],
    )
    g = dict(
        home_name="曼彻斯特联", away_name="曼彻斯特城", hg=0, ag=0, kickoff=datetime(2025, 1, 1, 20)
    )
    assert verified_report(d, g)
    assert not verified_report(d, dict(g, hg=1))
    c["competitors"][0]["score"] = "2"
    assert not verified_report(d, g)


def test_extra_time_sub_does_not_add_minutes():
    r = {
        i: dict(starter=s, player_name=i, side="home", out=bool(s), **{"in": not s})
        for i, s in [("1", 1), ("2", 0)]
    }
    event = dict(
        period={"number": 3},
        type={"text": "Substitution"},
        clock={"displayValue": "98'"},
        participants=[{"athlete": {"id": i}} for i in r],
    )
    assert [p["minutes"] for p in estimate({"keyEvents": [event]}, r)["players"]] == [90, 0]


def test_suspension_scope_is_separate_from_injury():
    xi = [dict(player_id="tm:1", side="away", starter=1, player_name="A")]
    prior = [("away", n, {"lineups": xi}) for n in (4, 8, 12)]
    d = squad([("away", 1, {"banLinks": {"away": {"pl:7"}}}), *prior], {"tm:1": "7"})
    assert d["suspensions"] == ["A 1场"]
    assert not d["impact"] and not d["returns"]


def test_verified_replay_excludes_original_date():
    row = (datetime(2026, 2, 18, 3, 45), "查尔顿", "朴茨茅斯", 1, 3, "37", 44, 96, None, "2798225")
    assert split_history([row], 1, 44, 96, datetime(2026, 3, 1))[0]
    assert not split_history([(datetime(2025, 12, 6), *row[1:])], 1, 44, 96, datetime(2026, 3, 1))[
        0
    ]


def test_mixed_minutes_do_not_duplicate_starters():
    from scripts.player_registry import roster_by_id

    row = dict(player_id="opta:1", starter=1, minutes=90)
    d = roster_by_id([dict(player_id="tm:1", starter=1)], {"players": [row]})
    assert d["tm:1"]["starter"] and not d["opta:1"]["starter"]
    assert d["opta:1"]["minutes"] == 90 and row["starter"] == 1


def test_window_spelling_is_scoped_to_reviewed_full_name():
    from scripts.pl_window import window_name

    assert window_name("Christian Norgaard") == window_name("Christian Nørgaard")
    assert window_name("Other Norgaard") != window_name("Other Nørgaard")
