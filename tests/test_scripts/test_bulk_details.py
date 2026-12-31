from scripts.bulk_players import players
from scripts.bulk_stats import match_row
from scripts.detail_evidence import summarize


def test_match():
    row = dict(HomeTeam="Arsenal", AwayTeam="Liverpool", HS="10", AS="8", HST="3", AST="4")
    g = dict(home_name="阿森纳", away_name="利物浦", fixture_id=1)
    assert match_row(row, [g])[0] == 1
    assert not match_row(row, [g, g])
    assert not match_row(dict(row, HomeTeam="Chelsea"), [g])
    assert not match_row(dict(row, HST="12"), [g])


def test_players():
    rows = [
        dict(
            name=str(i),
            element=i,
            team=str(i < 11),
            was_home=str(i < 11),
            position="DEF",
            minutes="90",
            starts="1",
        )
        for i in range(22)
    ]
    a = players(rows, "2024-25")
    assert (
        len(a["lineups"]) == 22 and a["appearances"]["players"][0]["player_id"] == "fpl:2024-25:0"
    )
    assert not players(rows[:-1], "2024-25")
    assert not players(rows + [rows[0]], "2024-25")


def test_away_coverage():
    result = summarize(
        [
            (
                "away",
                5,
                "1",
                dict(
                    stats={"射门": dict(home="10", away="2"), "射正": dict(home="4", away="1")},
                    injuries=[dict(team_id=3, reason="x", player_name="y")],
                ),
            ),
            ("home", 5, "2", {}),
        ]
    )
    assert result["stats"] == 1 and result["averages"] == [2, 1, 10, 4]
    assert result["injuries"] == 0 and result["absences"] == []


def test_minutes_conflict_keeps_lineup():
    rows = [
        dict(
            name=str(i),
            element=i,
            team=str(i < 11),
            was_home=str(i < 11),
            position="DEF",
            minutes="90",
            starts="1",
        )
        for i in range(22)
    ]
    rows.append(dict(rows[0], element=23, minutes="1", starts="0"))
    assert set(players(rows, "2025-26")) == {"lineups"}


def test_squad_load_rotation_missing_games_and_prior_injury():
    from scripts.detail_evidence import squad

    def sample(age, first):
        players = [
            dict(player_id=f"espn:{i}", side="away", starter=1, player_name=str(i), minutes=90)
            for i in range(first, first + 11)
        ]
        return (
            "away",
            age,
            dict(
                lineups=players,
                appearances=dict(players=players, method="estimated_regulation_90"),
                injuryLinks={"away": {"pl:0"}} if first else {},
            ),
        )

    d = squad(
        [sample(1, 1), sample(7, 0), sample(14, 0), sample(30, 0), sample(31, 0)], {"espn:0": "0"}
    )
    assert d["changes"] == [1, 0, 0, 0] and d["retained"] == 10.8
    assert [w["covered"] for w in d["workload"]] == [2, 3, 4]
    assert d["impact"] == ["0 1场"] and len(d["heavy"]) == 10
    d = squad([sample(1, 1), ("away", 2, {}), sample(3, 0)], {})
    assert d["retained"] is None and not d["regulars"] and not d["impact"]
    assert d["workload"][0]["total"] == 3 and d["workload"][0]["covered"] == 2


def test_named_substitute_missing_from_bench_needs_matching_team():
    from scripts.scoreboard_details import estimate

    def roster():
        return {"1": dict(starter=1, side="away", teamId="9", out=True, player_name="out")}

    event = dict(
        type=dict(text="Substitution"),
        team=dict(id="8"),
        clock=dict(displayValue="85'"),
        participants=[dict(athlete=dict(id="2", displayName="in")), dict(athlete=dict(id="1"))],
    )
    assert estimate(dict(keyEvents=[event]), roster()) is None
    event["team"]["id"] = "9"
    assert [p["minutes"] for p in estimate(dict(keyEvents=[event]), roster())["players"]] == [85, 5]


def test_historical_absence_needs_same_team_and_zero_minutes(monkeypatch, tmp_path):
    from unittest.mock import MagicMock

    from scripts import link_absences as m

    monkeypatch.setattr(m, "DIR", tmp_path)
    root = tmp_path / "bulk"
    root.mkdir()
    fields = "fixture,kickoff_time,team_h_score,team_a_score,was_home,team,starts,minutes,position,element,name\n"
    games = {}
    rows = []
    for i in range(1, 4):
        t = f"2025-01-0{i}T22:00:00Z"
        games[i] = dict(
            timing_verified=True,
            source_competition_id="36",
            home=1,
            away=2,
            home_name="阿森纳",
            away_name="利物浦",
            hg=2,
            ag=0,
            fixture_id=i,
            kickoff=m.datetime(2025, 1, i + 1, 6),
        )
        rows.extend(
            [
                f"{i},{t},2,0,True,Arsenal,1,90,GK,1,A",
                f"{i},{t},2,0,False,Liverpool,1,90,GK,2,B",
                f"{i},{t},2,0,True,Arsenal,0,{20 if i == 1 else 0},MID,3,C",
            ]
        )
    (root / "2024-25").write_text(fields + "\n".join(rows))
    (root / "2025-26").write_text(fields)
    (root / "absence-candidates.csv").write_text(
        "season,candidate_pl_code,tm_id,from,until,reason,details\n2425,33,55,2025-01-01,2025-01-03,injury,test\n"
    )
    monkeypatch.setattr(m, "games", lambda _: games)
    monkeypatch.setattr(m, "identities", lambda: {"fpl:2024-25:3": "33"})
    db = MagicMock()
    db.cursor.return_value.__enter__.return_value.__iter__.return_value = [
        (i, dict(players=[dict(player_id="pl:33" if i == 2 else "pl:1")])) for i in games
    ]
    assert [k for k, v in next(m.audit(db))[1]] == ["played", "played", "linked"]
    games[3]["home"] = 3
    assert next(m.audit(db))[1][-1][0] == "tenure_pending"


def test_registry_return_only_after_positive_minutes():
    from scripts.detail_evidence import squad

    links = {"espn:1": "player:a", "titan:2": "player:a"}
    prior = (
        "home",
        5,
        {"lineups": [dict(player_id=2, player_name="A", side="home", starter=True)]},
    )
    injury = ("home", 3, {"injuryLinks": {"home": {"player:a"}}})
    sub = dict(player_id="espn:1", player_name="A", minutes=0, side="home")
    recent = ("home", 1, {"appearances": {"players": [sub], "method": "fpl_reported"}})
    history = [recent, injury, prior, prior, prior]
    result = squad(history, links)
    assert result["impact"] == ["A 1场"] and not result["returns"]
    sub["minutes"] = 5
    assert squad(history, links)["returns"] == ["A（替补）"]


def test_report_queue_keeps_blocked_games_and_clears_completed(monkeypatch):
    from unittest.mock import MagicMock

    from scripts import report_batch as batch

    conn = MagicMock()
    conn.cursor.return_value.__enter__.return_value.__iter__.return_value = [(1,)]

    def game(i):
        return dict(
            titan=str(i),
            fixture_id=i,
            kickoff=i,
            source_competition_id="37",
            timing_verified=i != 2,
            home_name="A",
            away_name="B",
        )

    monkeypatch.setattr(batch, "games", lambda _: {i: game(i) for i in range(1, 4)})
    state = {"issues": {"1": {"reason": "old"}}}
    batch.fetch(conn, 0, state)
    assert set(state["issues"]) == {"2", "3"}
    assert state["issues"]["2"]["reason"] == "比赛时间待核实"
    assert state["issues"]["3"]["reason"] == "球队尚未映射"
