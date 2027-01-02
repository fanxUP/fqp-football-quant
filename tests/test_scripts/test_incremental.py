"""Small isolated fixtures only. No provider calls or production archives."""

import os
from contextlib import closing

import psycopg2
import pytest
from psycopg2.extensions import TRANSACTION_STATUS_IDLE, cursor

from scripts import fixture_cycle as cycle
from scripts import fixture_daily as daily
from scripts import player_registry, report_batch
from scripts.cross_details import games
from scripts.detail_evidence import add_player_links
from scripts.fixture_archive import read, signature
from scripts.incremental import enabled


def test_default_off(monkeypatch):
    monkeypatch.delenv("FQP_SANDBOX", raising=False)
    monkeypatch.setenv("FQP_INCREMENTAL", "1")
    assert not enabled()


def test_pinned_opt_in(tmp_path, monkeypatch):
    from scripts import incremental

    monkeypatch.delenv("FQP_SANDBOX", raising=False)
    monkeypatch.setattr(incremental, "__file__", str(tmp_path / "scripts/incremental.py"))
    monkeypatch.setenv("FQP_PINNED_HOST", "1")
    monkeypatch.setenv("FQP_RELEASE_ID", tmp_path.name)
    monkeypatch.setenv("FQP_INCREMENTAL", "1")
    assert not enabled()
    (tmp_path / "manifest.json").write_text("{}")
    assert enabled()
    assert incremental.state_dir() == tmp_path / ".runtime"
    monkeypatch.setenv("FQP_RELEASE_ID", "other")
    assert not enabled()


@pytest.fixture
def db():
    if os.getenv("FQP_SANDBOX") != "test":
        pytest.skip("requires the local synthetic sandbox")
    assert enabled()

    class Counting(cursor):
        def execute(self, sql, params=None):
            queries.append(sql)
            return super().execute(sql, params)

    queries = []
    with closing(psycopg2.connect(os.environ["DATABASE_URL"], cursor_factory=Counting)) as conn:
        conn.set_session(isolation_level="REPEATABLE READ")
        with conn, conn.cursor() as c:
            c.execute("select count(*) from football_fixtures where id between -32 and -1")
            assert c.fetchone() == (32,)
            c.execute("""
            create temp table football_fixture_forecasts (like public.football_fixture_forecasts including all);
            create temp table football_fixture_model_result_facts as select * from public.football_fixture_model_result_facts limit 0;
            create temp table football_fixture_result_facts(
                id bigint, evidence jsonb, fixture_id bigint, source_name text, id_system text,
                source_match_id text, full_home_goals int, full_away_goals int,
                model_eligible boolean, match_status text, score_basis text, score_period text
            );
            create temp table football_team_source_links as select 'titan007' source_name,
                'league_team' id_system,i::text source_team_id,-i team_id from generate_series(1,8)i;
            create temp table football_match_details(like public.football_match_details including all);
            create temp table football_player_sources(like public.football_player_sources including all);
            create temp table football_players(like public.football_players including all);
            create temp table football_player_games(like public.football_player_games including all);
            """)
        yield conn, queries


def test_review_delta(db, tmp_path, monkeypatch):
    conn, queries = db
    with conn, conn.cursor() as c:
        c.execute(
            """insert into football_fixture_forecasts
            select fixture_id,kickoff,version,kickoff-interval '4 hours',
            jsonb_build_object('fixture_id',fixture_id,'version',version,'mode','prematch',
                'kickoff',kickoff,'cutoff',kickoff-interval '4 hours','tier','balanced',
                'league','demo','stage','early','home',home,'away',away,
                'probabilities',jsonb_build_object('3',0.5,'1',0.3,'0',0.2))
            from football_cross_results cross join unnest(%s) version""",
            (
                [cycle.PREFIX + "early/" + m for m in cycle.MODELS]
                + [cycle.SHADOW + "early/" + m for m in cycle.VERSIONS],
            ),
        )
    original = cycle.reviewed
    touched = []

    def track(fid, rows, facts):
        assert conn.get_transaction_status() == TRANSACTION_STATUS_IDLE
        touched.append(fid)
        return original(fid, rows, facts)

    monkeypatch.setattr(cycle, "reviewed", track)
    for index, expected in enumerate(["pending", "matched", "conflict"]):
        if index:
            with conn, conn.cursor() as c:
                c.execute(
                    """insert into football_fixture_model_result_facts
                    (id,fixture_id,source_name,actual_kickoff_at,full_home_goals,full_away_goals)
                    select %s,fixture_id,'espn',kickoff,%s,0 from football_cross_results where fixture_id=-1;
                    insert into football_fixture_result_facts (id,evidence) values (%s,'{}')""",
                    (index, index, index),
                )
        queries.clear()
        reference = cycle.review_all(conn)
        reference["challenger"] = cycle.review_all(conn, cycle.SHADOW, cycle.VERSIONS)
        assert len(queries) == 98
        touched.clear()
        queries.clear()
        revisions = {}
        assert cycle.incremental_reviews(conn, tmp_path, revisions=revisions) == reference
        assert len(revisions) == 24
        assert len(queries) == 3
        assert touched == (list(range(-24, 0)) if not index else [-1])
        pending = {r["fixture_id"]: r["status"] for r in reference["pending"]}
        assert pending.get(-1, ["matched"]) == [expected]
        queries.clear()
        touched.clear()
        warm = {}
        assert cycle.incremental_reviews(conn, tmp_path, revisions=warm) == reference
        assert warm == revisions
        assert len(queries) == 1 and not touched
        latest = tmp_path / "latest.json"
        cycle.publish_summary(tmp_path, reference, [], revisions)
        stamp = signature(latest)
        cycle.publish_summary(tmp_path, reference, [], warm)
        assert stamp and signature(latest) == stamp
        cycle.publish_summary(tmp_path, reference, ["error"], warm)
        assert read(latest)["errors"] == ["error"]
        cycle.publish_summary(tmp_path, reference, [], warm)
        assert not read(latest)["errors"]
        latest.write_text("{")
        cycle.publish_summary(tmp_path, reference, [], warm)
        assert read(latest)["pending"] == reference["pending"]
    with conn, conn.cursor() as c:
        c.execute("""insert into football_fixture_forecasts
            select fixture_id,kickoff,replace(version,'early','lineup'),saved_at+interval '1 hour',
                prediction||jsonb_build_object('stage','lineup','version',replace(version,'early','lineup'))
            from football_fixture_forecasts where fixture_id=-2""")
    updated = cycle.incremental_reviews(conn, tmp_path)
    assert touched == [-2]
    assert updated["pending"] == cycle.review_all(conn)["pending"]
    (tmp_path / "paired-inputs-v1.json").write_text("{")
    assert cycle.incremental_reviews(conn, tmp_path) == updated
    with conn, conn.cursor() as c:
        ids = [-1, -2, -31]
        forecasts, facts = daily.batch_inputs(c, ids)
        for fid in ids:
            assert daily.reviewed(fid, forecasts[fid], facts[fid]) == daily.lookup(c, fid)


def test_scoped_registry_and_retry(db, monkeypatch):
    conn, queries = db
    conn.autocommit = True
    targets = games(conn, focus={"demo-1"})
    assert list(targets) == ["demo-1"]
    assert games(conn, fixture_ids=[]) == {}
    state = dict(issues={"demo-1": {}, "demo-2": {}})
    saves = []

    def insert(conn, apply, *, targets, changed):
        assert saves[-1] == [-1]
        with conn.cursor() as c:
            c.execute("""insert into football_match_details
                select fixture_id,section,case when section='lineups' then
                jsonb_build_array(jsonb_build_object('player_id','demo:'||fixture_id,'side','home','starter',true))
                else '{"players":[]}'::jsonb end,'demo','demo' from football_cross_results
                cross join unnest(array['lineups','appearances']) section where fixture_id in (-1,-2)
                on conflict do nothing""")
            if c.rowcount:
                changed.add(-1)

    monkeypatch.setattr(report_batch, "run", insert)

    def save():
        saves.append(state["pending_players"].copy())

    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as other, other.cursor() as c:
        c.execute("select pg_advisory_xact_lock(1513549)")
        report_batch.apply_targets(conn, state, targets, save)
        assert state["pending_players"] == [-1]
    assert games(conn, focus={"demo-1"}, missing=True) == {}
    report_batch.apply_targets(conn, state, {}, save)
    assert state == dict(issues={"demo-2": {}}, pending_players=[])
    with conn.cursor() as c:
        c.execute("select fixture_id,source_key from football_player_games")
        assert c.fetchall() == [(-1, "demo:-1")]
        c.execute(
            "insert into football_player_sources select 'pl:123',player_id,'demo' from football_player_sources"
        )
        links = {}
        add_player_links(c, links, {"demo:-1"})
        assert list(links) == ["demo:-1"] and links["demo:-1"].startswith("player:")
    monkeypatch.setattr(player_registry, "sync", lambda *_: pytest.fail("unexpected full sync"))
    queries.clear()
    report_batch.apply_targets(conn, state, {}, save)
    assert not queries


def test_due_and_forecast_transaction(db, monkeypatch):
    from scripts import fixture_discovery

    conn, _ = db
    with conn, conn.cursor() as c:
        c.execute(
            """create temp table football_fixture_source_links as
            select i fixture_id,'espn' source_name,'event' id_system,(-i)::text source_match_id,
              jsonb_build_object('team_ids',array[-1,-2],'league_name','eng.1',
                'reference_kickoff',now()+interval '3 hours') evidence
            from generate_series(-32,-31) i;
            insert into football_fixture_forecasts
            select fixture_id,(evidence->>'reference_kickoff')::timestamptz,%s,now(),
                jsonb_build_object('fixture_id',fixture_id,'version',%s,'mode','prematch','home',-1,'away',-2)
                from football_fixture_source_links where fixture_id=-32""",
            (daily.VERSION, daily.VERSION),
        )
    monkeypatch.setattr(fixture_discovery, "discover", lambda *a, **kw: {})
    seen = []

    def due_only(db, day, sync, ids):
        seen.extend(ids)
        return 0

    monkeypatch.setattr(daily, "run", due_only)
    assert daily.due(conn) == 0 and seen == [-31]
    original = cycle.calculate
    calls = []

    def outside(*args):
        assert conn.get_transaction_status() == TRANSACTION_STATUS_IDLE
        calls.append(args[0]["fixture_id"])
        return original(*args)

    monkeypatch.setattr(cycle, "calculate", outside)
    assert cycle.collect(conn) == []
    assert cycle.collect(conn) == []
    assert calls == [-32]
    queries = db[1]
    queries.clear()
    prepare = cycle.fixture_shadow.prepare
    prepared = []

    def check_prepare(*args):
        prepared.append(conn.get_transaction_status())
        return prepare(*args)

    monkeypatch.setattr(cycle.fixture_shadow, "prepare", check_prepare)
    assert cycle.collect(conn, shadow=True) == []
    assert prepared == [TRANSACTION_STATUS_IDLE]
    assert (
        sum("select source_key,player_id from football_player_sources" in q for q in queries) == 1
    )
    assert sum("football_match_details" in q and "'stats'" in q for q in queries) == 1
    assert len(cycle.review_all(conn)["pending"]) == 1


def test_cached_report_end_to_end(db, tmp_path, monkeypatch):
    import json

    from scripts import scoreboard_details as board

    conn, queries = db
    conn.autocommit = True
    monkeypatch.setattr(board, "DIR", tmp_path)
    monkeypatch.setattr(report_batch, "DIR", tmp_path)
    monkeypatch.setitem(board.COMP, "样本联赛", "eng.1")

    def offline(*args, **kwargs):
        pytest.fail("unexpected provider request")

    monkeypatch.setattr(report_batch.httpx.Client, "get", offline)
    folder = tmp_path / "bulk"
    folder.mkdir()
    g = games(conn, focus={"demo-1"})["demo-1"]
    teams = []
    rosters = []
    for side in ("home", "away"):
        monkeypatch.setitem(board.CLUBS, side, g[side + "_name"])
        team = dict(id=side)
        teams.append(
            dict(
                homeAway=side,
                team=team,
                score=g[side[0] + "g"],
                statistics=[
                    dict(name="totalShots", displayValue="10"),
                    dict(name="shotsOnTarget", displayValue="4"),
                ],
            )
        )
        rosters.append(
            dict(
                homeAway=side,
                team=team,
                roster=[
                    dict(
                        athlete=dict(id=f"sample-{side}-{i}", displayName=f"sample {i}"),
                        starter=True,
                        subbedIn=False,
                        subbedOut=False,
                    )
                    for i in range(11)
                ],
            )
        )
    comp = dict(
        id="demo",
        date="2026-10-05T10:00:00Z",
        competitors=teams,
        status={"type": {"name": "STATUS_FULL_TIME"}},
    )
    event = dict(id="demo", competitions=[comp])
    (folder / "eng.1-20261005.json").write_text(
        json.dumps(dict(leagues=[dict(slug="eng.1")], events=[event]))
    )
    (folder / "summary-demo.json").write_text(
        json.dumps(dict(header=event, rosters=rosters, keyEvents=[]))
    )
    state = dict(issues={}, requests=0)
    for expected in (["demo-1"], []):
        if not expected:
            state["issues"]["demo-1"] = {"reason": "old"}
        targets = {}
        report_batch.fetch(conn, 1, state, focus={"demo-1"}, targets=targets)
        assert list(targets) == expected
        queries.clear()
        report_batch.apply_targets(conn, state, targets, lambda: None)
        assert not state["issues"] and not state["pending_players"] and not state["requests"]
        if not expected:
            assert not queries
        with conn.cursor() as c:
            c.execute("select count(*),sum(minutes) from football_player_games where fixture_id=-1")
            assert c.fetchone() == (22, 1980)

    # A stats-only gap can be repaired from the scoreboard without another summary.
    (folder / "summary-demo.json").unlink()
    with conn.cursor() as c:
        c.execute("delete from football_match_details where fixture_id=-1 and section='stats'")
    targets = {}
    report_batch.fetch(conn, 1, state, focus={"demo-1"}, targets=targets)
    assert targets["demo-1"]["stats_only"]
    report_batch.apply_targets(conn, state, targets, lambda: None)
    with conn.cursor() as c:
        c.execute(
            "select count(*) from football_match_details where fixture_id=-1 and section='stats'"
        )
        assert c.fetchone() == (1,)
    assert not state["issues"] and not state["requests"]


def test_report_event_link_requires_exact_titan_fixture_identity(db):
    from datetime import UTC, datetime
    from uuid import uuid4

    from psycopg2.extras import Json

    conn, _ = db
    conn.autocommit = True
    suffix = uuid4().hex
    fid = -int(suffix[:12], 16)
    titan_id = "demo-titan-" + suffix
    event_id = "demo-event-" + suffix
    kickoff = datetime(2026, 10, 5, 18, tzinfo=UTC)
    evidence = {
        "team_ids": [101, 202],
        "reference_kickoff": kickoff.isoformat(),
        "league_name": "eng.1",
    }
    with conn.cursor() as cur:
        cur.execute("insert into football_fixtures(id) values(%s)", (fid,))
        cur.execute(
            """insert into football_fixture_source_links
            (source_name,id_system,source_match_id,fixture_id,evidence)
            values('titan007','matchId',%s,%s,%s)""",
            (titan_id, fid, Json(evidence)),
        )
    g = dict(
        fixture_id=fid,
        titan=titan_id,
        home=101,
        away=202,
        kickoff=kickoff,
    )

    assert report_batch.bind_report_event(conn, g, event_id, "eng.1") == "linked"
    assert report_batch.bind_report_event(conn, g, event_id, "eng.1") == "existing"
    with conn.cursor() as cur:
        cur.execute(
            """select fixture_id,evidence->'team_ids' from football_fixture_source_links
            where source_name='espn' and id_system='event' and source_match_id=%s""",
            (event_id,),
        )
        assert cur.fetchone() == (fid, [101, 202])


def test_report_event_link_refuses_a_mismatched_titan_proof(db):
    from datetime import UTC, datetime
    from uuid import uuid4

    from psycopg2.extras import Json

    conn, _ = db
    conn.autocommit = True
    suffix = uuid4().hex
    fid = -int(suffix[:12], 16)
    titan_id = "demo-titan-conflict-" + suffix
    event_id = "demo-event-conflict-" + suffix
    kickoff = datetime(2026, 10, 5, 18, tzinfo=UTC)
    with conn.cursor() as cur:
        cur.execute("insert into football_fixtures(id) values(%s)", (fid,))
        cur.execute(
            """insert into football_fixture_source_links
            (source_name,id_system,source_match_id,fixture_id,evidence)
            values('titan007','matchId',%s,%s,%s)""",
            (
                titan_id,
                fid,
                Json({"team_ids": [101, 999], "reference_kickoff": kickoff.isoformat()}),
            ),
        )
    g = dict(fixture_id=fid, titan=titan_id, home=101, away=202, kickoff=kickoff)

    assert report_batch.bind_report_event(conn, g, event_id, "eng.1") == "unverified_titan_link"
    with conn.cursor() as cur:
        cur.execute(
            "select count(*) from football_fixture_source_links where source_name='espn' and source_match_id=%s",
            (event_id,),
        )
        assert cur.fetchone()[0] == 0


def test_selected_history(db):
    from scripts.detail_evidence import ALL_MOVES, SCOPED_MOVES

    # Use actual views and partial index, roll the synthetic rows back on close.
    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as conn, conn.cursor() as c:
        c.execute("""
            with players as (insert into football_players(id)
                select gen_random_uuid() from generate_series(1,100) returning id)
            insert into football_player_sources
            select 'sample:'||row_number() over(), id, 'test' from players;
            insert into football_player_sources
            select 'other:1',player_id,'test' from football_player_sources where source_key='sample:1';
            insert into football_player_games
            select -i,case when i=1 then -3 when i=4 then -4 else -1 end,
                case when i=1 then 'other:1' else 'sample:1' end,
                timestamp '2026-01-01'+i*interval '1 day','A',i<>4,0
            from generate_series(1,5)i;
            insert into football_player_games
            select -i,-5,'sample:'||j,timestamp '2026-01-01'+i*interval '1 day','B',true,90
            from generate_series(6,25)i,generate_series(2,100)j;
            analyze football_player_games;
            analyze football_player_sources;
        """)
        args = ([-1, -2], [-2, -3, -5])
        for sql, parameters in [(ALL_MOVES, args), (SCOPED_MOVES, args * 2)]:
            c.execute(sql, parameters)
            rows = c.fetchall()
            if sql == ALL_MOVES:
                expected = rows
                assert len(rows) == 1
            else:
                assert rows == expected
            c.execute("explain (analyze, buffers, format json) " + sql, parameters)
            plan = c.fetchone()[0][0]["Plan"]

            def scans(node):
                if node.get("Relation Name") == "football_player_games":
                    yield (
                        node["Node Type"],
                        node["Actual Rows"] * node["Actual Loops"],
                        node.get("Index Name"),
                    )
                for child in node.get("Plans", []):
                    yield from scans(child)

            print(list(scans(plan)), plan["Shared Hit Blocks"])


def test_yield_and_resume(db, monkeypatch, tmp_path):
    from scripts.incremental import claim, foreground_busy

    monkeypatch.setenv("HOME", str(tmp_path))
    conn, _ = db
    target = {"1": dict(fixture_id=-1, timing_verified=True, titan=1)}
    state = {"issues": {}}
    calls = []
    monkeypatch.setattr(report_batch, "run", lambda *a, **kw: kw["changed"].add(-1))
    monkeypatch.setattr(
        player_registry, "sync", lambda conn, batch: calls.append(list(batch)) or True
    )
    with claim("fixture_daily"):
        with claim("fixture_cycle"):
            assert foreground_busy() and claim("fixture_daily") is None
        assert foreground_busy()
        report_batch.apply_targets(conn, state, target, lambda: None)
        assert state["pending_players"] == [-1] and not calls
    assert not foreground_busy()
    monkeypatch.setattr(report_batch, "games", lambda *a, **kw: target)
    report_batch.apply_targets(conn, state, {}, lambda: None)
    assert calls == [[-1]] and not state["pending_players"]


def test_daily_short_transaction(db, monkeypatch):
    from datetime import UTC, datetime, timedelta

    conn, _ = db
    t = dict(fixture_id=-1, kickoff=datetime.now(UTC) + timedelta(hours=1))
    states = []

    def predict(*args):
        states.append(conn.get_transaction_status())
        return {"fixture_id": t["fixture_id"]}

    monkeypatch.setattr(daily, "forecast", predict)
    for _ in range(2):
        daily.save_due(conn, t, {})
    assert states == [TRANSACTION_STATUS_IDLE]
    with conn, conn.cursor() as c:
        c.execute("select count(*) from football_fixture_forecasts")
        assert c.fetchone() == (1,)


def test_shared_stats_equal_legacy(db):
    conn, _ = db
    with conn, conn.cursor() as c:
        c.execute("""insert into football_match_details(fixture_id,section,payload,source_url,source_sha256)
            values(-1,'stats','{"射门":{"home":13,"away":7},"射正":{"home":3,"away":2}}','demo','demo'),
                  (-2,'stats','{"射门":{"home":2,"away":4}}','demo','demo')""")
        legacy = cycle.load(c)
        stats = {}
        shared = cycle.load(c, links=cycle.player_links(c), stats=stats)
        assert legacy == shared
        assert shared[6][-1, "home"] == 6
        assert shared[1][-1, "home"] == 1
        expected = cycle.fixture_shadow.inputs(c, {}, legacy)
        raw = cycle.fixture_shadow.read_inputs(c)
    assert (
        cycle.fixture_shadow.prepare({}, shared, raw, stats.items())[1]
        == expected[1]
        == {-1: [(13, 3), (7, 2)]}
    )


def test_completed_collection_skips_and_resumes(db, tmp_path, monkeypatch):
    import json

    from scripts import cross_details as cross
    from scripts import season_update as season

    conn, _ = db
    with conn, conn.cursor() as c:
        c.execute("""insert into football_match_details(fixture_id,section,payload,source_url,source_sha256)
            select fixture_id,s,'{}','demo','demo' from football_cross_results
            cross join unnest(array['stats','lineups','appearances','events','injuries']) s""")
    monkeypatch.setattr(cross, "DIR", tmp_path)
    monkeypatch.setattr(cross, "TitanClient", lambda: pytest.fail("unexpected request"))
    monkeypatch.setattr(
        report_batch.httpx, "Client", lambda **kw: pytest.fail("no pending reports")
    )
    (tmp_path / "queue.json").write_text(json.dumps(["demo-1", "demo-2"]))
    cross.batch(conn, 2)
    report_batch.fetch(conn, 2, {"issues": {}}, targets={})
    monkeypatch.undo()
    monkeypatch.setattr(season, "ROOT", tmp_path)
    (tmp_path / "bootstrap-static.json").write_text(
        json.dumps(
            dict(
                events=[dict(id=1, deadline_time="2026-08", finished=True, data_checked=True)],
                elements=[],
            )
        )
    )
    (tmp_path / "fixtures.json").write_text("[]")
    for mod in (season.bulk_stats, season.bulk_players, season.scoreboard_details):
        monkeypatch.setattr(mod, "run", lambda *a, **k: pytest.fail("completed import"))
    assert season.update(conn, True, False) == []
    with conn, conn.cursor() as c:
        c.execute("delete from football_match_details where fixture_id=-1 and section='lineups'")
    assert set(games(conn, required=("stats", "lineups", "appearances"))) == {"demo-1"}
    assert set(games(conn, missing=True)) == {"demo-1"}
    monkeypatch.setattr(cross, "DIR", tmp_path)
    monkeypatch.setattr(cross, "TitanClient", object)
    saved = []
    monkeypatch.setattr(
        cross, "write_page", lambda conn, g, kind, html: saved.append((g["fixture_id"], kind))
    )
    (tmp_path / "ddemo-1").write_text("cached")
    cross.batch(conn, 0)
    cross.batch(conn, 0)
    assert saved == [(-1, "d")]
