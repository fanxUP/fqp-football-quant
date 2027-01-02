from scripts.detail_evidence import squad
from scripts.espn_performance import regulation
from scripts.live_squads import starters
from scripts.pl_window import norm


def test_live_only_complete_independent_side():
    team = dict(homeAway="away", team={"id": "9"})
    event = dict(id="1", date="2026", competitions=[dict(competitors=[team])])
    c = dict(date="2026", status={"type": {"state": "pre"}})
    xi = [dict(starter=True, athlete=dict(id=str(i), displayName=str(i))) for i in range(11)]
    report = dict(header=dict(id="1", competitions=[c]), rosters=[dict(**team, roster=xi)])
    assert len(list(starters(report, event))) == 1
    xi.append(xi[0])
    assert not list(starters(report, event))
    xi.pop()
    c["status"]["type"]["state"] = "in"
    assert not list(starters(report, event))


def test_replacement_before_only():
    def game(ids, n):
        return (
            "home",
            1,
            dict(
                lineups=[
                    dict(
                        side="home",
                        player_id=f"p{x}",
                        player_name=f"P{x}",
                        position="MID",
                        starter=True,
                    )
                    for x in ids
                ],
                appearances={"players": [dict(side="home", player_id="p11", minutes=30)]},
                performance={
                    "home": [("p11", "P11", 30, n, 0, 0, 0), ("p0", "P0", 90, 1, 0, 0, 0)]
                },
            ),
        )

    missing = game(range(1, 12), 9)
    missing[2]["injuryLinks"] = {"home": {"p0"}}
    before = [game(range(11), 1) for _ in range(3)]
    assert "1.0 对 3.0" in squad([missing, *before], {})["replacements"][0]
    missing[2]["lineups"].pop()
    assert not squad([missing, *before], {})["replacements"]


def test_regulation_excludes_extra_time_and_duplicate():
    apps = {
        "players": [
            dict(player_id=s + str(i), side=s, player_name=str(i), minutes=90)
            for i in range(11)
            for s in ("home", "away")
        ]
    }
    teams = [dict(homeAway=s, team=dict(displayName=s)) for s in ("home", "away")]
    shots = [
        dict(
            play=dict(
                id=s,
                type=dict(text="Shot Blocked"),
                period=dict(number=1),
                team=dict(displayName=s),
                participants=[dict(athlete=dict(displayName="0"))],
            )
        )
        for s in ("home", "away")
    ]
    rows = [
        *shots,
        dict(play=dict(type=dict(text="Goal"), period=dict(number=3))),
        dict(play=dict(type=dict(text="End Regular Time"))),
    ]
    d = dict(header=dict(competitions=[dict(competitors=teams)]), commentary=rows)
    args = (
        d,
        dict(fixture_id=1, hg=0, ag=0),
        apps,
        {"射门": dict(home=1, away=1), "射正": dict(home=0, away=0)},
    )
    assert len(regulation(*args)) == 22
    goal = shots[0]["play"]
    goal.update(type=dict(text="Goal"), text="Goal! Assisted by 1.")
    args[1]["hg"] = 1
    args[3]["射正"]["home"] = 1
    assert sum(row[8] for row in regulation(*args)) == 1
    goal["text"] = "Goal! Assisted by 12."
    assert not regulation(*args)
    goal.update(type=dict(text="Shot Blocked"))
    args[1]["hg"] = 0
    args[3]["射正"]["home"] = 0
    from scripts.espn_performance import commentary_rows

    d["commentary"] = [
        dict(text="First Half begins."),
        dict(text="Second Half begins."),
        *[
            dict(
                text=f"Attempt blocked. 0 ({side}) right footed shot.",
                sequence=i,
                time={"value": 3000 + i},
            )
            for i, side in enumerate(("home", "away"))
        ],
        dict(text="Second Half ends, home 0, away 0."),
        dict(text="Attempt saved. 0 (away)"),
    ]
    assert len(commentary_rows(*args)) == 22
    del d["commentary"][-2]
    assert not commentary_rows(*args)
    d["commentary"] = rows
    rows.append(shots[0])
    assert not regulation(*args)


def test_transfer_full_name():
    assert norm("Odsonne Édouard") == norm("Odsonne Edouard") != norm("O. Édouard")


def test_live_fixture_scope():
    from datetime import UTC, datetime

    from scripts.detail_evidence import live_evidence

    at = datetime(2026, 12, 29, 10)
    target = dict(source_competition_id="36", source_season="2026-2027", home=1, away=2, kickoff=at)
    xi = [dict(source_key=f"espn:{i}", name=str(i)) for i in range(11)]
    payload = dict(side="home", opponent=2, competition="eng.1", starters=xi)

    news = "Suspended until 2 Jan"

    class Cursor:
        def execute(self, sql, args=None):
            if args:
                assert args[-2] == "2026-27"
                assert (
                    args[-1]
                    == {
                        "36": "eng.1",
                        "37": "eng.2",
                        "英足总杯": "eng.fa",
                        "欧冠杯": "uefa.champions",
                    }[target["source_competition_id"]]
                )
                assert args[1].astimezone(UTC).hour == 2

        def fetchone(self):
            return [True]

        def fetchall(self):
            return [
                (1, "espn", payload, at.replace(tzinfo=UTC)),
                (
                    1,
                    "fpl",
                    [dict(name="X", source_key="pl:1", status="s", news=news)],
                    at.replace(tzinfo=UTC),
                ),
            ]

    def run():
        return live_evidence(Cursor(), target, [], at, {"espn:0": "player:1", "pl:1": "player:1"})[
            "home"
        ]

    assert "首发" in run()[0] and "停赛" not in run()[1]
    payload["opponent"] = 3
    assert len(run()) == 1 and "适用性待核" in run()[0]
    from datetime import timedelta

    cup = dict(start=at - timedelta(hours=1), home=1, away=3, source_competition_id="英联杯")
    earlier = at - timedelta(hours=10)

    class BeforeCup(Cursor):
        def fetchall(self):
            return [
                (team, source, data, earlier.replace(tzinfo=UTC))
                for team, source, data, _ in super().fetchall()
            ]

    assert "已执行" in live_evidence(BeforeCup(), target, [cup], at, {})["home"][0]

    class Refreshed(Cursor):
        def fetchall(self):
            rows = super().fetchall()
            rows[1][2][0]["updated"] = "2026-12-27T00:00:00Z"
            return rows

    assert "已执行" in live_evidence(Refreshed(), target, [cup], at, {})["home"][0]

    class InvalidNotice(Refreshed):
        def fetchall(self):
            rows = super().fetchall()
            rows[1][2][0]["updated"] = "2027-01-01T00:00:00Z"
            return rows

    assert "公告时间待核" in live_evidence(InvalidNotice(), target, [], at, {})["home"][0]
    trophy = dict(cup, source_competition_id="英锦赛")
    assert "已执行" in live_evidence(Refreshed(), target, [trophy], at, {})["home"][0]
    europe = dict(cup, source_competition_id="欧冠杯")
    assert "已执行" not in live_evidence(Refreshed(), target, [europe], at, {})["home"][0]
    league = dict(cup, source_competition_id="36")
    assert (
        "公告后已有英超比赛，剩余停赛场次待核"
        in live_evidence(Refreshed(), target, [league], at, {})["home"][0]
    )
    payload["opponent"] = 2
    prior = [dict(side="away", starter=True, player_id=f"old:{i}") for i in range(11)]
    links = {f"old:{i}": str(i) for i in range(11)}
    links.update({f"espn:{i}": str(i + 2) for i in range(11)})
    sample = {1: [("away", {"lineups": prior})]}
    assert "更换 2 人" in live_evidence(Cursor(), target, [], at, links, {}, sample)["home"][0]
    del links["old:0"]
    assert "更换" not in live_evidence(Cursor(), target, [], at, links, {}, sample)["home"][0]
    payload["opponent"] = 3
    news = "Suspended until 2 Feb"
    assert "02月02日" in run()[0]
    news = "Suspended until 28 Dec"
    assert "停赛" not in run()[0]
    news = "Suspended until 2 Jan"
    target["source_competition_id"] = "37"
    assert "FPL 英超" in run()[0] and "本场适用性待核" in run()[0]
    target["source_competition_id"] = "英足总杯"
    assert "处罚类型" in run()[0] and "红牌停赛可跨入国内杯赛" in run()[0]
    target["source_competition_id"] = "欧冠杯"
    assert "UEFA 纪律记录" in run()[0] and "已执行" not in run()[0]


def test_partial_event_scope():
    from scripts.espn_performance import event_rows

    event = dict(
        id="1",
        team=dict(id="2"),
        type=dict(text="Goal"),
        participants=[dict(athlete=dict(id="3"))],
        period=dict(number=1),
    )
    data = dict(
        header=dict(competitions=[dict(competitors=[dict(team=dict(id="2"), homeAway="away")])]),
        keyEvents=[
            event,
            event,
            dict(event, id="2", shootout=True),
            dict(event, id="3", period=dict(number=3)),
        ],
    )
    apps = dict(players=[dict(side="away", player_id="espn:3")])
    assert len(list(event_rows(data, 1, apps, "sha"))) == 1
    apps["players"][0]["side"] = "home"
    assert not list(event_rows(data, 1, apps, "sha"))


def test_defense_rates_use_only_covered_minutes():
    def game(start, actions):
        return (
            "home",
            1,
            dict(
                lineups=[
                    dict(
                        side="home",
                        player_id=f"x{i}",
                        player_name=f"X{i}",
                        starter=True,
                        position="DEF",
                    )
                    for i in range(start, start + 11)
                ],
                performance={
                    "home": [
                        ("x0", "X0", 90, 0, 0, 0, 0, 2, 1, 0),
                        ("x11", "X11", 45, 0, 0, 0, 0, *actions),
                    ]
                },
            ),
        )

    current = game(1, (99, 99, 0))
    current[2]["injuryLinks"] = {"home": {"x0"}}
    prior = [game(0, (1, 1, 0)), game(0, (1, 1, 0)), game(0, (None, None, None))]
    assert "抢断加拦截 3.0 对 4.0" in squad([current, *prior], {})["replacements"][0]


def test_tm_injuries_isolate_invalid_club():
    from collections import Counter

    from scripts.live_squads import injury_sheet

    row = '<tr class="odd"><td><a href="/x/profil/spieler/7">X</a></td><td><a href="/x/verein/466"></a></td><td>Knee injury</td></tr>'
    html = (
        '<title>Championship - Injured players</title><table class="items"><tr><th>Injury</th></tr>'
        + row
        + row.replace("466", "999999")
        + "</table>"
    )
    counts = Counter()
    assert injury_sheet(html, "Championship", counts)["普雷斯顿"]["7"]["source_key"] == "tm:7"
    assert counts["unmapped"] == 1


def test_partial_shots_require_unique_shooter():
    from scripts.espn_performance import event_rows

    team = dict(id="1", displayName="A")
    play = dict(
        id="8",
        team=team,
        type=dict(text="Shot Blocked"),
        period=dict(number=1),
        participants=[dict(athlete=dict(displayName="X"))],
    )
    d = dict(
        header=dict(competitions=[dict(competitors=[dict(team=team, homeAway="home")])]),
        commentary=[dict(play=play)] * 2,
    )
    apps = dict(players=[dict(side="home", player_name="X", player_id="espn:1")])
    assert len(list(event_rows(d, 1, apps, "sha"))) == 1
    apps["players"].append(dict(side="home", player_name="X", player_id="espn:2"))
    assert not list(event_rows(d, 1, apps, "sha"))


def test_live_tm_conflict_and_cover():
    from datetime import UTC, datetime

    from scripts.detail_evidence import live_evidence

    at = datetime(2026, 12, 29, 10)
    target = dict(source_competition_id="英甲", home=1, away=2, kickoff=at)
    players = [dict(source_key=f"espn:{i}", name=str(i), position="MID") for i in range(11)]
    xi = dict(side="home", competition="eng.3", opponent=2, starters=players)
    injured = [dict(source_key=f"tm:{i}", name=f"X{i}", news="Knee") for i in (1, 11)]
    stamp = at.replace(tzinfo=UTC)

    class Cursor:
        def execute(self, *args):
            pass

        def fetchone(self):
            return [True]

        def fetchall(self):
            return [(1, "tm", injured, stamp), (1, "espn", xi, stamp)]

    links = {"tm:1": "player:1", "espn:1": "player:1"}
    core = {f"espn:{i}" for i in range(2, 11)} | {"player:1", "tm:11"}
    sample = {
        "lineups": [dict(side="home", starter=True, position="MID", player_id="tm:11")],
        "performance": {"home": [("tm:11", "A", 45, 2, 1), ("espn:0", "B", 45, 1, 0)]},
    }
    line = live_evidence(Cursor(), target, [], at, links, {1: core}, {1: [("home", sample)] * 3})[
        "home"
    ][-1]
    assert "X1（" not in line and "X11（" in line and "新增首发 0" in line and "2.0 对 0.0" in line


def test_live_defense_replacement_requires_covered_minutes():
    from scripts.detail_evidence import live_cover

    xi = [dict(source_key="espn:2", name="B", position="GK")]
    sample = {
        "lineups": [dict(side="home", starter=True, position="GK", player_id="espn:1")],
        "performance": {
            "home": [
                ("espn:1", "A", 30, 0, 0, 0, 0, 0, 0, 2),
                ("espn:2", "B", 30, 0, 0, 0, 0, 0, 0, 1),
            ]
        },
    }
    games = [("home", sample)] * 3
    assert "扑救 6.0 对 3.0" in live_cover(xi, games, {}, {"espn:1"})["espn:1"]
    sample["performance"]["home"].pop()
    assert "不足" in live_cover(xi, games, {}, {"espn:1"})["espn:1"]


def test_roster_scope(tmp_path):
    import json

    from scripts.roster_identity import roster_index

    data = dict(
        team=dict(id="359"),
        season=dict(year=2026),
        athletes=[dict(id=str(i), displayName="A Test") for i in (1, 2)],
    )
    (tmp_path / "359.json").write_text(json.dumps(data))
    assert roster_index(tmp_path, {"阿森纳": 1})[1, "atest"] == {"espn:1", "espn:2"}
    assert not roster_index(tmp_path, {"阿森纳": 1}, 2025)


def test_roster_keeps_valid_cache(tmp_path):
    import json

    import pytest

    from scripts.roster_identity import cache_roster

    data = dict(
        timestamp="2026-12-20",
        season={"year": 2026},
        team={"id": "1"},
        athletes=[dict(id=str(i), displayName="A B") for i in range(11)],
    )
    raw = json.dumps(data).encode()
    assert cache_roster(tmp_path, "1", raw)
    assert not cache_roster(tmp_path, "1", raw)
    with pytest.raises(ValueError):
        cache_roster(tmp_path, "1", json.dumps(dict(data, athletes=[])).encode())
    assert (tmp_path / "1.json").read_bytes() == raw
    data["athletes"][0]["displayName"] = "C D"
    assert cache_roster(tmp_path, "1", json.dumps(data).encode())
    assert next((tmp_path / "history" / "1").glob("*.json")).read_bytes() == raw


def test_minutes_are_scoped_to_side_and_unique_player():
    from scripts.reported_minutes import correlate

    p = dict(
        player_id="espn:1", player_name="A Smith", minutes=76, side="home", number="2", starter=1
    )
    x = dict(p, player_id="tm:1", minutes=75, player_name="Alex Smith")

    def check(rows):
        return list(correlate([p], [p], rows, {"espn:1": "a"}))

    assert check([x]) == [("espn:1", "tm:1", "home", 75, "shirt_name")]
    assert not check([x, dict(x, player_id="tm:2")])
    assert not check([dict(x, side="away")])
    assert not check([dict(x, minutes=45)])
    assert not check([dict(x, starter=0)])


def test_woodwork_only_in_regulation(monkeypatch):
    from scripts import espn_performance as ep

    monkeypatch.setattr(ep, "regulation", lambda d, *args: d["commentary"])
    text = "Alex Smith (A) hits the left post with a header."
    d = {
        "header": {
            "competitions": [{"competitors": [{"homeAway": "home", "team": {"displayName": "A"}}]}]
        },
        "commentary": [
            dict(text=t, time={"value": i}, sequence=i)
            for i, t in enumerate(
                ["First Half begins", text, "Second Half begins", "Second Half ends, A 0 B 0", text]
            )
        ],
    }
    rows = ep.commentary_rows(d, {}, {}, {})
    assert len(rows) == 2 and rows[0]["play"]["type"]["text"] == "Shot Hit Woodwork"


def test_opta_numeric_shirt_and_duplicate_surname():
    from scripts.reported_minutes import correlate

    p = dict(
        player_id="espn:3",
        player_name="John Evans",
        minutes=60,
        side="away",
        number="14",
        starter=1,
    )
    other = dict(p, player_id="opta:1", player_name="J. Evans", number=14.0, minutes=61)
    assert list(correlate([p], [p], [other], {"espn:3": "p"}))[0][3] == 61
    assert not list(correlate([p], [p], [dict(other, number=15.0)], {"espn:3": "p"}))


def test_unknown_suspension_and_confirmed_starter():
    from datetime import UTC, datetime

    from scripts.detail_evidence import live_evidence

    at = datetime(2026, 12, 29, 10)
    target = dict(source_competition_id="36", home=1, away=2, kickoff=at)
    payload = dict(
        side="home",
        competition="eng.1",
        opponent=2,
        starters=[dict(name=str(i), source_key=f"espn:{i}") for i in range(11)],
    )

    class Cursor:
        def execute(self, *args):
            pass

        def fetchone(self):
            return [True]

        def fetchall(self):
            return [
                (
                    1,
                    "fpl",
                    [
                        dict(source_key="pl:1", name="One", status="s", news=""),
                        dict(source_key="pl:2", name="Two", status="s", news=""),
                    ],
                    at.replace(tzinfo=UTC),
                ),
                (1, "espn", payload, at.replace(tzinfo=UTC)),
            ]

    result = live_evidence(Cursor(), target, [], at, {"pl:1": "player:1", "espn:1": "player:1"})[
        "home"
    ]
    assert "忽略旧伤停提示 One" in result[0]
    assert "One" not in result[1] and "处罚记录待复核" in result[1] and "Two" in result[1]


def test_whole_side_minute_evidence():
    from scripts.reported_minutes import correlate

    a = [
        dict(player_id=i, number=str(i), player_name="球员", minutes=90, starter=1, side="away")
        for i in range(1, 12)
    ]
    b = [dict(p, player_id=f"opta:{p['number']}", player_name="A") for p in a]
    keys = {f"titan:{i}": str(i) for i in range(1, 12)}
    assert len(list(correlate(a, a, b, keys))) == 11
    for change in (dict(number=2), dict(side="home"), dict(starter=0), dict(minutes=80)):
        assert not list(correlate(a, a, [dict(b[0], **change), *b[1:]], keys))
    sub = dict(a[0], player_id="espn:12", number="12", starter=False, minutes=0)
    other = dict(sub, player_id="opta:12", minutes=1)
    keys["espn:12"] = "12"
    assert len(list(correlate(a + [sub], a + [sub], b + [other], keys))) == 12
    assert not list(correlate(a + [sub], a + [sub], b + [dict(other, number="13")], keys))


def test_reviewed_half_time_is_version_specific_and_non_destructive():
    from scripts.reviewed_appearances import reviewed_appearances

    digest = "6a1fbc673f846b1b814e805565f828d8d7b5b3399b4a20b6f3d727969b2483c9"
    apps = dict(
        players=[
            dict(side="away", player_id="espn:175323", player_name="George Saville", minutes=90)
        ]
    )
    result = reviewed_appearances(6144, digest, apps)
    assert [p["minutes"] for p in result["players"]] == [45, 45]
    assert apps["players"][0]["minutes"] == 90
    assert reviewed_appearances(6144, digest, result) is result
    assert reviewed_appearances(6144, "", apps) is apps
    assert reviewed_appearances(6145, digest, apps) is apps


def test_reviewed_minutes_require_exact_fixture_provider_side_and_duration():
    from scripts.reported_minutes import correlate

    old = dict(player_id=146790, side="home", minutes=44, starter=False)
    feed = dict(old, player_id="tm:410425", minutes=45)

    def match(row, scope=(3232, "4362876")):
        return list(correlate([old], [old], [row], {"titan:146790": "a"}, scope))

    assert match(feed) == [("titan:146790", "tm:410425", "home", 45, "reviewed_match_sheet")]
    assert not match(feed, (3233, "4362876"))
    assert not match(feed, (3232, "4362877"))
    assert not match(dict(feed, minutes=46))
    assert not match(dict(feed, side="away"))
    assert not match(dict(feed, starter=True))


def test_scoreboard_failures_are_independent_and_redacted(monkeypatch, tmp_path):
    import httpx

    from scripts import live_squads as live

    class Cursor:
        def execute(self, sql, params=None):
            pass

        def fetchall(self):
            return []

    def reply(request):
        if "eng.1/" in request.url.path:
            raise httpx.ReadTimeout("private detail")
        return httpx.Response(200, json={"events": []})

    monkeypatch.setattr(live, "ROOT", tmp_path)
    monkeypatch.setattr(live, "COMP", {1: "eng.1"})
    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        result = live.collect(Cursor(), client, "lineup")
    assert result["errors"] >= 1
    assert (
        sum(
            n
            for key, n in result.items()
            if key.startswith("scoreboard/eng.1/") and key.endswith("/ReadTimeout")
        )
        == result["errors"]
    )
    assert "private" not in str(result)


def test_audit_waits_for_actual_xi_and_distinguishes_cover_from_comparison():
    from scripts.audit_live_squads import displayed_checks

    assert displayed_checks(["FPL 伤病"]) == {"status": "待首发核验"}
    line = "ESPN 首发 · 最多更换 2 人 · 已首发，忽略旧伤停提示 X · 近5场主力变化 Y（同位置新增首发 Z，可比出场数据不足）"
    result = displayed_checks([line])
    assert result["conflict"] and result["rotation"] and result["regular_change"]
    assert result["replacement"] and not result["comparison"]
    assert displayed_checks([line + "近5场每90分钟射正"])["comparison"]


def test_retry_failed_or_broken_receipt(tmp_path, monkeypatch):
    from scripts import live_squads as live

    monkeypatch.setattr(live, "ROOT", tmp_path)
    attempts = []

    def offline(*args, **kwargs):
        attempts.append(True)
        raise OSError()

    monkeypatch.setattr(live.psycopg2, "connect", offline)
    path = tmp_path / "live-lineup.json"
    for raw in ('{"status":"partial","domain":"lineup"}', '{"status":"error"}', "{"):
        path.write_text(raw)
        assert live.run("lineup")["error"] == "OSError"
    path.write_text('{"status":"completed","domain":"lineup"}')
    assert live.run("lineup")["status"] == "completed"
    assert len(attempts) == 3


def test_scoreboard_shared_across_restart_and_revalidated(tmp_path, monkeypatch):
    import os
    from datetime import date

    import httpx

    from scripts import fixture_daily as daily
    from scripts import live_squads as live

    monkeypatch.setattr(live, "ROOT", tmp_path)
    calls = []

    def get(url):
        calls.append(url)
        return httpx.Response(
            200,
            request=httpx.Request("GET", url),
            json={"events": [{"id": "1"}], "leagues": [{"slug": "eng.1"}]},
        )

    day = date(2026, 12, 1)
    first = live.scoreboard("eng.1", day, get, ttl=1800)
    assert daily.scoreboard("eng.1", day, get, ttl=120) == first
    assert len(calls) == 1
    path = tmp_path / "live-eng.1-2026-12-01.json"
    os.utime(path, (1, 1))
    for _ in range(2):
        assert daily.scoreboard("eng.1", day, get, ttl=120) == first
    assert len(calls) == 2
    path.write_text("{")
    assert live.scoreboard("eng.1", day, get, ttl=1800) == first
    assert len(calls) == 3


def test_scoreboard_throttle_shared_between_consumers(monkeypatch, tmp_path):
    from datetime import date
    from unittest.mock import Mock

    import httpx
    import pytest

    from scripts import live_squads as live

    monkeypatch.setattr(live, "ROOT", tmp_path)
    day = date(2027, 1, 1)
    req = httpx.Request("GET", "https://example.test")
    get = Mock(
        side_effect=[
            httpx.Response(429, request=req),
            httpx.Response(200, request=req, json={"events": []}),
        ]
    )
    with pytest.raises(httpx.HTTPStatusError):
        live.scoreboard("eng.1", day, get, ttl=120)
    with pytest.raises(live.Deferred):
        live.scoreboard("eng.1", day, get, ttl=1800)
    get.assert_called_once()
    retry = next(tmp_path.glob("*.retry"))
    retry.write_text("0")
    assert live.scoreboard("eng.1", day, get, ttl=120) == {"events": []}
    assert not retry.exists()
