import json
import os
from contextlib import closing, nullcontext
from datetime import datetime, timedelta
from unittest.mock import MagicMock

import psycopg2
import pytest

from scripts import fixture_publication as pub
from scripts.features import listed_identity as identity
from scripts.fixture_official import local_time, season_ids
from scripts.jobs.run_feature_snapshot_build import _resolve_competition_season_id
from scripts.official_storage import store_matches


def test_season_requires_one_matching_window():
    day = datetime(2027, 1, 2).date()
    candidate = dict(start_date="2026-08-01", end_date="2027-05-30", season_id=15467)
    record = dict(
        evidence=[
            dict(
                official_name="意甲",
                uniform_league_id=73,
                candidates=[
                    dict(
                        candidate, start_date="2027-08-01", end_date="2028-06-01", season_id=20000
                    ),
                    candidate,
                ],
            )
        ]
    )
    assert season_ids([record], "意甲", day) == (73, 15467)
    record["evidence"][0]["candidates"].append(dict(candidate, season_id=15468))
    assert season_ids([record], "意甲", day) is None


@pytest.mark.skipif(
    os.getenv("FQP_SANDBOX") != "test" or os.getenv("FQP_UNIT_ONLY") == "1",
    reason="private test sandbox",
)
def test_list_to_fixture_and_refresh(monkeypatch, tmp_path):
    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as db, db.cursor() as c:
        isolated_tables(db, c, monkeypatch)
        c.execute("""insert into teams(team_code,team_name_cn) values ('espn:2925','卡利亚里'),('espn:3263','热那亚'),('other','同名队');
        insert into official_event_season_retention(league_name,season_name,season_start_date,season_end_date,selection_reason,boundary_source,source_url,as_of_date)
        values ('其他','2020','2020-01-01','2020-12-31','test','test','test',current_date)""")
        kt = (local_time() + timedelta(days=2)).replace(microsecond=0)
        now = kt.replace(hour=11)
        raw = dict(
            matchId=987654,
            leagueId=40,
            leagueAbbName="意甲",
            homeTeamId=120,
            awayTeamId=26,
            homeTeamAbbName="卡利亚里",
            awayTeamAbbName="热那亚",
        )
        m = dict(
            raw_json=raw,
            business_date=kt.date(),
            official_match_code="周一001",
            league_name="意大利甲级联赛",
            home_team_name="卡利亚里",
            away_team_name="热那亚",
            kickoff_time=kt,
            sale_status="selling",
        )
        assert store_matches(db, [m])["inserted"] == 0
        assert store_matches(db, [m], current_list=True)["inserted"] == 1
        client = MagicMock()
        monkeypatch.setattr(identity, "SportteryClient", lambda **kw: client)
        client.get_uniform_league_list.return_value = dict(
            value=dict(
                hot=[
                    dict(
                        uniformLeagueId=73,
                        leagueAbbCnName="意甲",
                        seasonList=[dict(seasonId=15467, seasonName="test")],
                    )
                ]
            )
        )
        game = dict(
            gmMatchId=987654,
            matchDate=str(kt.date()),
            matchTime=str(kt.time()),
            homeAbbCnName="卡利亚里",
            awayAbbCnName="热那亚",
        )
        client.get_uniform_league_matches.return_value = dict(
            value=dict(
                seasonStartDate=str(kt.date()),
                seasonEndDate=str((kt + timedelta(days=200)).date()),
                matchList=[dict(subMatchList=[game])],
            )
        )
        game.update(
            uniformMatchId=11, uniformHomeTeamId=22, uniformAwayTeamId=33, wbsjMatchSc="Scheduled"
        )
        seeds = {}
        result = identity.supplement(["987654"], seeds=seeds)
        assert result["linked"] == result["seasons_added"] == 1, result
        assert result["teams_created"] == 0 and result["aliases_created"] == 4
        assert _resolve_competition_season_id(db, m["league_name"], kt)
        again = identity.supplement(["987654"])
        assert (
            again["linked"] == again["aliases_created"] == again["competition_seasons_created"] == 0
        )
        client.get_uniform_league_matches.assert_called_once()
        from scripts import live_squads
        from scripts.features import listed_context as context
        from scripts.fixture_official import ZONE, LeagueFeed

        monkeypatch.setattr(context, "get_db", lambda: nullcontext(db))
        monkeypatch.setattr(context, "CACHE", tmp_path)
        monkeypatch.setattr(live_squads, "ROOT", tmp_path)
        monkeypatch.setattr(context, "SportteryClient", lambda **kw: client)
        event = dict(
            id="123",
            status=dict(type=dict(state="pre")),
            date=kt.replace(tzinfo=ZONE).isoformat(),
            competitions=[
                dict(
                    competitors=[
                        dict(homeAway="home", team=dict(id="2925")),
                        dict(homeAway="away", team=dict(id="3263")),
                    ]
                )
            ],
        )
        response = MagicMock()
        response.json.return_value = dict(events=[event])
        response.content = json.dumps(response.json.return_value).encode()
        get = MagicMock(return_value=response)
        monkeypatch.setattr(context.httpx, "get", get)
        assert context.supplement(["987654"], seeds=seeds) == dict(
            ready=1, espn=1, requests=1, gaps={}
        )
        assert context.supplement(["987654"]) == dict(ready=1, espn=1, requests=0, gaps={})
        c.execute(
            "select source_match_id,evidence->'team_ids' from football_fixture_source_links where source_name='espn'"
        )
        links = c.fetchall()
        c.execute(
            "select evidence->'team_ids' from football_fixture_source_links where id_system='jc.matchId'"
        )
        assert links == [("123", c.fetchone()[0])]
        feed = LeagueFeed()
        feed.client.close()
        feed.client = client
        assert feed.games(73, 15467, kt.date(), kt.date()) == [game]
        assert client.get_uniform_league_matches.call_count == 1
        get.assert_called_once()
        c.execute("select id from official_matches")
        mid = c.fetchone()[0]
        c.execute("select fixture_id,evidence->'team_ids' from football_fixture_source_links")
        fid, (h, a) = c.fetchone()
        c.execute(
            """create temp table official_odds_snapshots as select %s::bigint match_id,'spf' play_type,true is_open;
        create temp table match_feature_snapshots(id bigint,match_id bigint,snapshot_time timestamp,home_team_id bigint,away_team_id bigint);
        create temp table football_fixture_forecasts(fixture_id bigint,kickoff timestamptz,saved_at timestamptz,version text,prediction jsonb);
        create temp table prediction_input_dirty_matches(match_id bigint,input_version bigint);
        create temp table model_predictions(id bigint,match_id bigint,model_version_id bigint,feature_snapshot_id bigint,uncertainty_reason jsonb);
        create temp table model_versions as select 1 id,'fixture_independent' model_name""",
            (mid,),
        )
        from scripts.features.season_prefix import published

        csid = _resolve_competition_season_id(db, m["league_name"], kt)
        c.execute(
            """create temp table league_reference_batches (like public.league_reference_batches including defaults);
        create temp table league_reference_fixtures (like public.league_reference_fixtures);
        insert into league_reference_batches(id,competition_season_id,source_name,source_competition_id,source_season,content_sha256,source_as_of,state,quality,raw_payload)
        values (1,%s,'titan007','1','test',repeat('a',64),now(),'published',%s,'{}');
        insert into league_reference_fixtures(batch_id,source_match_id,home_team_id,away_team_id,kickoff,status)
        values (1,'101',%s,%s,%s::timestamp at time zone 'Asia/Shanghai','scheduled')""",
            (
                csid,
                json.dumps(dict(fixture_coverage_complete=True, config=dict(expected_fixtures=1))),
                h,
                a,
                kt,
            ),
        )
        assert published(db, m["league_name"], kt.date(), kt.date())[0][4:7] == (kt, h, a)
        c.execute("update pg_temp.league_reference_batches set quality='{}'")
        assert not published(db, m["league_name"], kt.date(), kt.date())
        from scripts import fixture_archive

        monkeypatch.setattr("scripts.fixture_official.selling", lambda *args, **kw: True)
        c.execute(
            """alter table official_odds_snapshots add column id bigint,add column snapshot_time timestamp;
        create temp table football_fixture_model_result_facts(fixture_id bigint);
        insert into football_fixture_forecasts values(%s,%s::timestamp at time zone 'Asia/Shanghai',now(),'form5-poisson/v1',%s)""",
            (fid, kt, json.dumps(dict(official_id=mid))),
        )
        assert fixture_archive.daily_inputs(db, {fid})[fid][0] == mid
        c.execute("delete from pg_temp.football_fixture_forecasts")
        publish = pub.publish
        send = MagicMock(return_value="published")
        monkeypatch.setattr(pub, "publish", send)
        assert pub.refresh_sales(db, now) == {mid: "waiting_features"}
        c.execute(
            "insert into match_feature_snapshots values(1,%s,timezone('Asia/Shanghai',now()),%s,%s)",
            (mid, h, a),
        )
        assert pub.refresh_sales(db, now) == {mid: "waiting_forecast"}
        send.assert_not_called()
        assert publish(db, mid) == "no_forecast"
        c.execute(
            "insert into football_fixture_forecasts values(%s,%s::timestamp at time zone 'Asia/Shanghai',now(),%s)",
            (fid, kt, pub.VERSIONS[0]),
        )
        assert pub.refresh_sales(db, now) == {mid: "published"}
        reason = dict(
            fixture_id=fid,
            fixture_version=pub.VERSIONS[0],
            input_fence=dict(
                schema_version="prediction-input-fence/v1", match_id=mid, input_version=None
            ),
        )
        c.execute("insert into model_predictions values(1,%s,1,1,%s)", (mid, json.dumps(reason)))
        assert pub.refresh_sales(db, now) == {mid: "unchanged"}
        send.assert_called_once()
        p = dict(
            home=h,
            away=a,
            kickoff=kt.isoformat(),
            cutoff=(local_time() - timedelta(minutes=1)).isoformat(),
            version=pub.VERSIONS[0],
            probabilities={"3": 0.5, "1": 0.3, "0": 0.2},
        )
        c.execute("update football_fixture_forecasts set prediction=%s", (json.dumps(p),))
        assert publish(db, mid) == "unchanged"
        late = pub.VERSIONS[0].replace("/early/", "/lineup/")
        c.execute(
            "insert into football_fixture_forecasts values(%s,%s::timestamp at time zone 'Asia/Shanghai',now(),%s)",
            (fid, kt, late),
        )
        assert pub.refresh_sales(db, now) == {mid: "published"}
        reason["fixture_version"] = late
        c.execute("update model_predictions set uncertainty_reason=%s", (json.dumps(reason),))
        assert pub.refresh_sales(db, now) == {mid: "unchanged"}
        c.execute("insert into prediction_input_dirty_matches values(%s,1)", (mid,))
        assert pub.refresh_sales(db, now) == {mid: "published"}
        assert send.call_count == 3
        bad = dict(
            m,
            official_match_code="周一002",
            home_team_name="同名队",
            raw_json=dict(raw, matchId=987655, homeTeamId=123456),
        )
        store_matches(db, [bad], current_list=True)
        conflict = identity.supplement(["987655"])
        assert conflict["ambiguous_teams"] == 1 and conflict["identity_gaps"]
        c.execute("select count(*),count(distinct fixture_id) from football_fixture_source_links")
        assert c.fetchone() == (2, 1)
        c.execute(
            "update official_matches set raw_json=jsonb_set(raw_json,'{homeTeamId}','999') where id=%s",
            (mid,),
        )
        assert identity.supplement(["987654"])["identity_gaps"] == {mid: "identity_conflict"}
        assert pub.refresh_sales(db, now) == {mid: "identity_conflict"}
        other = dict(
            m,
            official_match_code="周一003",
            league_name="新样本联赛",
            sale_status="unknown",
            home_team_name="主队样本",
            away_team_name="客队样本",
            raw_json=dict(
                raw,
                matchId=987656,
                leagueId=9999,
                leagueAbbName="样本",
                homeTeamId=77777,
                awayTeamId=88888,
            ),
        )
        store_matches(db, [other], current_list=True)
        client.get_uniform_league_list.side_effect = TimeoutError()
        partial = identity.supplement(["987656"])
        assert partial["teams_created"] == 2 and partial["linked"] == 1
        assert partial["season_gaps"] and partial["season_errors"] == {"catalog": "TimeoutError"}
        assert _resolve_competition_season_id(db, other["league_name"], kt) is None


def test_scheduler_preserves_pending_and_error(monkeypatch):
    from scripts.jobs import run_scheduler as scheduler

    monkeypatch.setattr(scheduler, "_business_now", lambda: datetime(2027, 1, 2, 11))
    monkeypatch.setattr("apps.backend.src.db.get_db", lambda: nullcontext(None))
    states = {1: "waiting_features"}
    monkeypatch.setattr(pub, "refresh_sales", lambda db, now: states)
    result = scheduler._refresh_fixture_sales()
    assert result["status"] == "skipped" and result["waiting"] == states
    states[2] = "published"
    assert scheduler._refresh_fixture_sales()["status"] == "ok"
    states[3] = "identity_conflict"
    result = scheduler._refresh_fixture_sales()
    assert result["status"] == "failed" and result["gaps"] == {3: "identity_conflict"}


def isolated_tables(db, c, monkeypatch):
    monkeypatch.setattr(identity, "get_db", lambda: nullcontext(db))
    for table in (
        "official_matches",
        "teams",
        "team_aliases",
        "leagues",
        "competitions",
        "seasons",
        "competition_seasons",
        "football_fixture_source_links",
        "football_fixtures",
        "official_event_season_retention",
    ):
        c.execute(f"create temp table {table} (like public.{table} including all)")


@pytest.mark.skipif(
    os.getenv("FQP_SANDBOX") != "test" or os.getenv("FQP_UNIT_ONLY") == "1",
    reason="private sandbox",
)
def test_three_leagues_reuse_clubs(monkeypatch):
    from scripts.features.official_clubs import CLUBS
    from scripts.features.populate_teams_leagues import LEAGUES

    pairs = {
        "意大利甲级联赛": [
            ("蒙扎", "AC米兰"),
            ("罗马", "弗洛西诺内"),
            ("都灵", "威尼斯"),
            ("卡利亚里", "热那亚"),
            ("佛罗伦萨", "拉齐奥"),
        ],
        "法国甲级联赛": [
            ("摩纳哥", "尼斯"),
            ("布雷斯特", "马赛"),
            ("图卢兹", "昂热"),
            ("洛里昂", "欧塞尔"),
            ("特鲁瓦", "雷恩"),
        ],
        "西班牙甲级联赛": [
            ("西班牙人", "巴塞罗那"),
            ("皇家社会", "奥萨苏纳"),
            ("巴列卡诺", "马德里竞技"),
            ("莱万特", "巴伦西亚"),
        ],
    }
    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as db, db.cursor() as c:
        isolated_tables(db, c, monkeypatch)
        monkeypatch.setattr(
            identity, "SportteryClient", lambda **kw: pytest.fail("unexpected download")
        )
        keys = {"弗洛西诺内": "1303", "巴伦西亚": "678"}
        for name, key in keys.items():
            c.execute(
                "insert into teams(team_code,team_name_cn) values(%s,%s) returning id",
                ("demo-" + key, name),
            )
            c.execute(
                "insert into team_aliases(team_id,source_name,alias_name) values(%s,'sporttery_id',%s)",
                (c.fetchone()[0], key),
            )
        for (_, name, key), code in CLUBS.items():
            keys[name] = key
            c.execute("insert into teams(team_code,team_name_cn) values(%s,%s)", (code, name))
        kt = (local_time() + timedelta(days=2)).replace(microsecond=0)
        matches = []
        ids = []
        for league, games in pairs.items():
            c.execute(
                """insert into official_event_season_retention(league_name,season_name,season_start_date,season_end_date,selection_reason,boundary_source,source_url,as_of_date)
                values (%s,'test',%s::date-10,%s::date+10,'test','test','test',current_date)""",
                (league, kt, kt),
            )
            for home, away in games:
                ids.append(str(910000 + len(ids)))
                matches.append(
                    dict(
                        business_date=kt.date(),
                        kickoff_time=kt,
                        official_match_code=f"周一{len(ids):03d}",
                        league_name=league,
                        home_team_name=home,
                        away_team_name=away,
                        raw_json=dict(
                            matchId=ids[-1],
                            leagueId=LEAGUES[league][0],
                            homeTeamId=keys[home],
                            awayTeamId=keys[away],
                        ),
                    )
                )
        assert store_matches(db, matches, current_list=True)["inserted"] == 14
        result = identity.supplement(ids)
        assert result["linked"] == 14 and result["teams_created"] == 0, result
        assert not result["identity_gaps"] and not result["season_gaps"]
        assert result["competition_seasons_created"] == 3
        assert identity.supplement(ids)["linked"] == 0
        c.execute(
            "select count(distinct team_id) from team_aliases where source_name='sporttery_id'"
        )
        assert c.fetchone() == (28,)


@pytest.mark.skipif(
    os.getenv("FQP_SANDBOX") != "test" or os.getenv("FQP_UNIT_ONLY") == "1",
    reason="private sandbox",
)
def test_lineup_reuse_and_conflict(monkeypatch, tmp_path):
    from datetime import UTC

    from scripts import live_squads as live

    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as db, db.cursor() as c:
        isolated_tables(db, c, monkeypatch)
        c.execute(
            "create temp table football_live_squads (like public.football_live_squads including all)"
        )
        c.execute(
            "insert into teams(team_code,team_name_cn) values ('espn:991001','同名'),('espn:991002','同名') returning id"
        )
        h, a = [x[0] for x in c.fetchall()]
        start = datetime.now(UTC) + timedelta(minutes=50)
        event = dict(
            id="888",
            date=start.isoformat(),
            status={"type": {"state": "pre"}},
            competitions=[
                dict(
                    competitors=[
                        dict(homeAway="home", team=dict(id="991001")),
                        dict(homeAway="away", team=dict(id="991002")),
                    ]
                )
            ],
        )
        monkeypatch.setattr(live, "ROOT", tmp_path)
        monkeypatch.setattr(live, "COMP", {"36": "eng.1"})
        monkeypatch.setattr(
            live,
            "scoreboard",
            lambda comp, *args, **kw: dict(events=[event, event] if comp == "eng.1" else []),
        )
        client = MagicMock()
        client.get.return_value.raise_for_status.return_value = client.get.return_value
        client.get.return_value.json.return_value = dict(
            header=dict(id="888", competitions=[dict(date=event["date"], status=event["status"])]),
            rosters=[
                dict(
                    **club,
                    roster=[
                        dict(starter=True, athlete=dict(id=str(i + offset), displayName="player"))
                        for i in range(11)
                    ],
                )
                for club, offset in zip(
                    event["competitions"][0]["competitors"], (1, 21), strict=True
                )
            ],
        )

        def run():
            return live.collect(c, client, "lineup")

        assert run()["added"] == 2
        assert run()["added"] == 0
        assert client.get.call_count == 1
        c.execute("delete from football_live_squads where team_id=%s", (a,))
        assert run()["added"] == 1
        assert client.get.call_count == 2
        c.execute("insert into football_fixtures default values returning id")
        fid = c.fetchone()[0]
        c.execute(
            "insert into football_fixture_source_links values('espn','event','888',%s,%s)",
            (
                fid,
                json.dumps(
                    dict(league_name="eng.1", team_ids=[a, h], reference_kickoff=start.isoformat())
                ),
            ),
        )
        assert run()["errors"] > 0
        assert client.get.call_count == 2
        c.execute("delete from football_fixture_source_links")
        c.execute("update football_live_squads set observed_at=now()-interval '10 minutes'")
        assert run()["added"] == 0
        assert client.get.call_count == 3
        client.get.return_value.json.return_value["rosters"][0]["formation"] = "4-4-2"
        assert run()["added"] == 1
        c.execute("select team_id,count(*) from football_live_squads group by 1")
        assert dict(c.fetchall()) == {h: 2, a: 1}
        near = datetime.now(UTC) + timedelta(minutes=10)
        c.execute(
            "update football_live_squads set kickoff=%s,observed_at=statement_timestamp() where observed_at>statement_timestamp()-interval '8 minutes' or team_id=%s",
            (near, a),
        )
        event["date"] = near.isoformat()
        client.get.return_value.json.return_value["header"]["competitions"][0]["date"] = (
            near.isoformat()
        )
        before = client.get.call_count
        run()
        assert client.get.call_count == before + 1


@pytest.mark.skipif(
    os.getenv("FQP_SANDBOX") != "test" or os.getenv("FQP_UNIT_ONLY") == "1",
    reason="private sandbox",
)
def test_unlisted_discovery_reuses_event(monkeypatch, tmp_path):
    from datetime import UTC

    from scripts import fixture_discovery as discovery

    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as db, db.cursor() as c:
        isolated_tables(db, c, monkeypatch)
        monkeypatch.setattr(discovery, "ROOT", tmp_path)
        c.execute(
            "insert into teams(team_code,team_name_cn) values ('espn:991001','甲'),('espn:991002','乙')"
        )
        now = datetime.now(UTC)
        start = now + timedelta(hours=3)
        status = {"type": {"state": "pre", "name": "STATUS_SCHEDULED"}}
        event = dict(
            id="889",
            date=start.isoformat(),
            status=status,
            competitions=[
                dict(
                    date=start.isoformat(),
                    status=status,
                    competitors=[
                        dict(homeAway="home", team=dict(id="991001")),
                        dict(homeAway="away", team=dict(id="991002")),
                    ],
                )
            ],
        )
        (tmp_path / f"live-eng.3-{start.date()}.json").write_text(
            json.dumps(dict(leagues=[dict(slug="eng.3")], events=[event]))
        )
        assert discovery.discover(db, now, apply=True) == {"linked": 1}
        assert discovery.discover(db, now, apply=True) == {}
        c.execute("select source_name,source_match_id from football_fixture_source_links")
        assert c.fetchall() == [("espn", "889")]
