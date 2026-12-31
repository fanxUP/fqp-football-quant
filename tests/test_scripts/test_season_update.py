import pytest

from scripts.cross_details import minutes
from scripts.detail_evidence import identities, identity, summarize
from scripts.scoreboard_details import regulation_shots, stats
from scripts.season_update import refresh_csv, round_rows


def test_identity_across_three_sources():
    links = identities()
    assert identity(141168, links) == "pl:172649"
    assert identity("espn:115271", links) == "pl:50175"
    ids = [k for k, v in links.items() if v == "172649" and k.startswith("fpl:")]
    assert len(ids) >= 2
    samples = [
        (
            "home",
            1,
            "1",
            dict(
                appearances=dict(
                    method="fpl_reported",
                    players=[dict(side="home", player_name="H", player_id=i, minutes=90)],
                )
            ),
        )
        for i in [141168, *ids[:2]]
    ]
    assert summarize(samples)["loads"] == ["H 270分钟"]
    assert identity(999999, links) != identity("espn:999999", links)


def test_csv_rejects_regression(tmp_path):
    path = tmp_path / "2026-27"
    raw = b"fixture,element\n1,2\n2,3\n"
    refresh_csv(path, raw, {"fixture", "element"})
    with pytest.raises(ValueError):
        refresh_csv(path, raw[:-4], {"fixture", "element"})
    assert path.read_bytes() == raw


def test_double_round_is_not_split():
    live = {"elements": [dict(stats=dict(minutes=160, starts=2), explain=[{}, {}])]}
    assert not round_rows(2, live, [], dict(teams=[], elements=[]))


def test_extra_time_and_stoppage_dismissal():
    players = [
        dict(side=side, player_id=i + j, starter=i < 11)
        for side, j in [("home", 1), ("away", 21)]
        for i in range(12)
    ]
    events = [
        dict(
            event_type="换人", side="home", minute="70'", raw="/player/1/1.html /player/1/12.html"
        ),
        dict(event_type="紅牌", side="away", minute="90+2'"),
        dict(event_type="换人", side="home", minute="105'"),
    ]
    result = minutes(players, events, {})
    assert sum(p["minutes"] for p in result) == 1980
    events[1]["minute"] = "80'"
    assert not minutes(players, events, {})


def test_shot_reconstruction():
    def row(i, typ, period):
        return dict(
            play=dict(
                id=i, type=dict(text=typ), period=dict(number=period), team=dict(displayName="a")
            )
        )

    d = dict(
        header=dict(
            competitions=[dict(competitors=[dict(team=dict(displayName="a"), homeAway="away")])]
        ),
        commentary=[
            row(1, "Goal", 1),
            row(2, "Shot Blocked", 2),
            row(3, "End Regular Time", 2),
            row(4, "Goal", 3),
        ],
    )
    assert regulation_shots(d, dict(hg=0, ag=1)) == {
        "射门": dict(home="0", away="2"),
        "射正": dict(home="0", away="1"),
    }
    assert not regulation_shots(d, dict(hg=0, ag=2))
    assert not stats(
        dict(
            competitors=[
                dict(
                    homeAway=s,
                    statistics=[
                        dict(name=k, displayValue="0") for k in ("totalShots", "shotsOnTarget")
                    ],
                )
                for s in ("home", "away")
            ]
        )
    )


def test_intervals_do_not_turn_transfers_into_injuries():
    from scripts.absence_candidates import intervals

    row = {
        "url": "/name/profil/spieler/12",
        "reason": "injury",
        "from": "2026-05-01",
        "until": "2026-05-15",
        "player": "A B",
        "details": "leg",
    }
    assert (
        len(
            list(
                intervals(
                    [
                        row,
                        row,
                        dict(row, until=""),
                        dict(row, reason="Transfer"),
                        dict(row, reason="absence"),
                    ]
                )
            )
        )
        == 1
    )
