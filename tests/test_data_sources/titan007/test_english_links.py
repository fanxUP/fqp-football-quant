"""英超、英冠的赛季目录、竞彩赛果和官方历史关联。"""

import json
from contextlib import closing

import pytest

from scripts.sources.titan007 import cli, lottery, store
from scripts.titan007_history import _official_match, load_matches


@pytest.fixture
def db():
    with closing(store.connect(":memory:")) as conn:
        conn.executemany(
            "INSERT INTO league_teams(league_id,team_id,name) VALUES(37,?,?)",
            [(64, "卡迪夫城"), (53, "沃特福德")],
        )
        conn.execute(
            """INSERT INTO league_results(match_id,league_id,season,match_time,home_id,away_id,
                   status,home_half,away_half,home_score,away_score)
               VALUES(2598138,37,'2024-2025','2025-01-15 03:45',64,53,-1,0,0,1,1)"""
        )
        conn.executemany(
            "INSERT INTO lottery_teams(lottery_team_id,name,league_name) VALUES(?,?,'英冠')",
            [(43, "加的夫城"), (61, "沃特福德")],
        )
        conn.execute(
            """INSERT INTO lottery_matches(lottery_match_id,league_id,league_name,match_date,
               home_team_id,away_team_id,home_team,away_team,match_num,half_score,home_score,
               away_score,pool_status)
               VALUES(1029437,20,'英冠','2025-01-15',43,61,'加的夫城','沃特福德',
                      '周二011','0:0',1,1,'Payout')"""
        )
        lottery.map_teams(conn)
        yield conn


def link(db):
    lottery.link_matches(db, "2025-01-14", "2025-01-15")
    return [r[0] for r in db.execute("SELECT titan_match_id FROM lottery_matches")]


def calendar(db):
    db.execute(
        """INSERT INTO matches(match_id,league_id,match_date,kickoff,home_name,away_name,
                     status_code,home_half,away_half,home_score,away_score,lottery_jc)
           VALUES(2598138,37,'2025-01-15','2025-01-15 03:45','卡迪夫城','沃特福德',
                  -1,0,0,1,1,'周二011')"""
    )


def test_season_only_then_calendar_without_ids_reuses_one_fixture(db):
    assert link(db) == [2598138]
    calendar(db)
    assert link(db) == link(db) == [2598138]
    assert tuple(db.execute("SELECT home_id,away_id FROM matches").fetchone()) == (None, None)
    matches, rejected, _ = load_matches(db)
    assert not rejected
    assert matches[2598138]["source_home_team_id"] == 64
    assert matches[2598138]["source_season"] == "2024-2025"
    assert (
        db.execute("SELECT titan_team_id FROM team_mapping WHERE lottery_team_id=43").fetchone()[0]
        == 64
    )


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE lottery_matches SET home_team_id=61,away_team_id=43",
        "UPDATE lottery_matches SET home_team='卡迪夫城女足'",
        "UPDATE lottery_matches SET league_id=25",
        "UPDATE lottery_matches SET match_num='周二002'",
        "UPDATE lottery_matches SET half_score='0:1'",
        "UPDATE lottery_matches SET home_score=0",
        "UPDATE lottery_matches SET pool_status='Refund'",
        "UPDATE lottery_matches SET pool_status='Close'",
        "UPDATE lottery_matches SET pool_status='Cancel'",
        "UPDATE lottery_matches SET status='取消'",
        "UPDATE lottery_matches SET status='Cancel'",
        "UPDATE league_results SET season='2023-2024'",
        "UPDATE matches SET home_id=53,away_id=64",
        "UPDATE matches SET home_name='沃特福德'",
        "UPDATE matches SET status_code=0",
        "UPDATE matches SET away_half=1",
        "UPDATE matches SET league_id=36",
        "UPDATE matches SET kickoff='2025-01-15 03:46'",
        "UPDATE team_mapping SET status='ambiguous' WHERE lottery_team_id=43",
    ],
)
def test_bad_evidence_clears_stale_link_even_with_ticket_code(db, change):
    calendar(db)
    db.execute("UPDATE lottery_matches SET titan_match_id=2598138,link_type='jc'")
    db.execute(change)
    before = tuple(db.execute("SELECT * FROM matches").fetchone())
    assert link(db) == [None]
    assert tuple(db.execute("SELECT * FROM matches").fetchone()) == before


def test_ambiguity_in_either_direction_is_not_resolved_by_scores_or_order(db):
    db.execute("""INSERT INTO league_results(match_id,league_id,season,match_time,home_id,away_id,
                  status,home_half,away_half,home_score,away_score)
                  VALUES (2,37,'2024-2025','2025-01-15 03:45',64,53,-1,1,1,3,3)""")
    assert link(db) == [None]
    db.execute("DELETE FROM league_results WHERE match_id=2")
    db.execute("""INSERT INTO lottery_matches(lottery_match_id,league_id,match_date,
                  home_team_id,away_team_id,home_team,away_team,half_score,home_score,away_score)
                  VALUES(2,20,'2025-01-15',43,61,'加的夫城','沃特福德','0:0',1,1)""")
    assert link(db) == [None, None]
    db.execute("UPDATE lottery_matches SET pool_status='Refund' WHERE lottery_match_id=2")
    assert sorted(mid for mid in link(db) if mid) == [2598138]


def test_history_rechecks_titan_sides_and_league_independently_of_ticket(db):
    calendar(db)
    assert link(db) == [2598138]
    match = load_matches(db)[0][2598138]
    target = dict(
        id=7,
        home_team_name="加的夫城",
        away_team_name="沃特福德",
        league_name="英格兰冠军联赛",
        kickoff_time="2025-01-15 03:45",
        official_match_code="周二011",
    )
    official = {"1029437": target}
    assert _official_match(match, official) == 7
    for change in (
        dict(home_name="沃特福德"),
        dict(source_home_team_id=53),
        dict(source_competition_id=36),
        dict(away_name="阿森纳"),
    ):
        assert _official_match({**match, **change}, official) is None
    for change in (
        dict(league_name="英超"),
        dict(kickoff_time="2025-01-15 03:46"),
        dict(official_match_code="周二002"),
    ):
        assert _official_match(match, {"1029437": {**target, **change}}) is None
    db.execute("UPDATE lottery_matches SET pool_status='Refund'")
    assert not json.loads(load_matches(db)[0][2598138]["source_metadata"])["lottery_links"]


def test_championship_sync_keeps_both_legs_and_final_out_of_regular_rounds(db):
    def fixture(mid, home, away):
        return [mid, 37, -1, "2025-05-09 03:00", home, away, "0-1", "0-0", 0, 0, 0, 0, 0, 0]

    class Replay:
        def get(self, url, referer):
            if not url.endswith(".js"):
                return "var SubSclassID = 87;"
            groups = {
                "87": [fixture(1, 379, 51)],
                "88": [[379, 51, 0, 2, fixture(2772910, 379, 51), fixture(2772912, 51, 379)]],
                "90": [fixture(2776523, 51, 65)],
            }
            group = url.split("_")[-1].split(".")[0]
            return (
                'var arrSubLeague=[[87,"联赛"],[88,"升级附加赛"],[90,"附加赛决赛"]];'
                'jh["R_1"]=' + json.dumps(groups[group]) + ";"
            )

    for _ in range(2):
        cli._sync_league(Replay(), db, 37, "2024-2025", include_scorers=False)
    assert [
        tuple(r)
        for r in db.execute(
            "SELECT match_id,round FROM league_results WHERE match_id<>2598138 ORDER BY match_id"
        )
    ] == [(1, 1), (2772910, None), (2772912, None), (2776523, None)]


def test_clock_difference_requires_complete_confirmed_result(db):
    assert link(db) == [2598138]
    match = load_matches(db)[0][2598138]
    target = dict(
        id=7,
        home_team_name="加的夫城",
        away_team_name="沃特福德",
        league_name="英格兰冠军联赛",
        official_match_code="周二011",
        kickoff_time="2025-01-15 02:10",
        result_status="confirmed",
        half_home_goals=0,
        half_away_goals=0,
        full_home_goals=1,
        full_away_goals=1,
    )
    assert _official_match(match, {"1029437": target}) == 7
    for change in (
        dict(kickoff_time="2025-01-15 02:09"),
        dict(result_status="pending"),
        dict(half_home_goals=None),
        dict(full_away_goals=2),
        dict(half_away_goals=1),
        dict(result_status="void"),
        dict(official_match_code="周二012"),
    ):
        assert _official_match(match, {"1029437": {**target, **change}}) is None


def test_old_close_does_not_erase_scores_but_refund_removes_link(db):
    class Feed:
        status = "Close"

        def get(self, url, referer):
            return json.dumps(
                {
                    "value": {
                        "pages": 1,
                        "matchResult": [
                            dict(
                                matchId=1029437,
                                leagueId=20,
                                leagueName="英冠",
                                matchDate="2025-01-15",
                                matchNumStr="周二011",
                                homeTeamId=43,
                                awayTeamId=61,
                                homeTeam="加的夫城",
                                awayTeam="沃特福德",
                                poolStatus=self.status,
                            )
                        ],
                    }
                }
            )

    feed = Feed()
    for status, expected in (("Close", 2598138), ("Refund", None)):
        feed.status = status
        lottery.sync_lottery(db, feed, "2025-01-15", "2025-01-15")
        assert link(db) == [expected]
