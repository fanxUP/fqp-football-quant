"""Opt-in temporary table integration against a populated FQP test database."""

import os

import psycopg2
import pytest

from scripts.fixture_cycle import SHADOW, VERSIONS, collect, review_all


@pytest.mark.skipif(
    not os.getenv("FQP_CYCLE_TEST_DSN"), reason="needs populated fixture test database"
)
def test_cycle_temporary_tables():
    db = psycopg2.connect(
        os.environ["FQP_CYCLE_TEST_DSN"], options="-c lock_timeout=500 -c statement_timeout=15000"
    )
    db.set_session(isolation_level="REPEATABLE READ")
    with db, db.cursor() as c:
        c.execute("""create temp table football_fixture_forecasts (like public.football_fixture_forecasts including all);
     create temp table football_fixture_source_links as select * from public.football_fixture_source_links;
     create temp table football_live_squads as select * from public.football_live_squads limit 0;
     create temp table football_fixture_model_result_facts as select * from public.football_fixture_model_result_facts limit 0;
     create temp table football_fixture_result_facts as select * from public.football_fixture_result_facts limit 0;
     insert into pg_temp.football_fixture_forecasts(fixture_id,kickoff,version,prediction)
     select fixture_id,now()+interval '45 minutes',version,prediction from public.football_fixture_forecasts where version='form5-poisson/v1' limit 1;
     update pg_temp.football_fixture_source_links l set evidence=evidence||jsonb_build_object('reference_kickoff',p.kickoff)
     from pg_temp.football_fixture_forecasts p where l.fixture_id=p.fixture_id and source_name='espn';""")
    assert not collect(db)
    assert len(review_all(db)["pending"]) == 1
    with db, db.cursor() as c:
        c.execute("""insert into pg_temp.football_live_squads(provider,ref,team_id,kickoff,observed_at,payload)
     select 'espn',l.source_match_id,(p.prediction->>s)::int,p.kickoff,now(),
     jsonb_build_object('side',s,'competition',l.evidence->>'league_name','opponent',p.prediction->o,'starters',
     (select jsonb_agg(jsonb_build_object('source_key',s||x,'position','D')) from generate_series(1,11) x))
     from pg_temp.football_fixture_source_links l join pg_temp.football_fixture_forecasts p using(fixture_id)
     cross join (values('home','away'),('away','home')) v(s,o)
     where l.source_name='espn' and p.version='form5-poisson/v1'""")
    assert not collect(db)
    assert not collect(db)
    assert len(review_all(db)["pending"]) == 2
    assert not collect(db, shadow=True)
    assert not collect(db, shadow=True)
    assert len(review_all(db, SHADOW, VERSIONS)["pending"]) == 2
    with db, db.cursor() as c:
        c.execute("""select count(*) from pg_temp.football_fixture_forecasts""")
        assert c.fetchone()[0] == 17
        c.execute("""insert into pg_temp.football_fixture_model_result_facts(id,fixture_id,actual_kickoff_at,full_home_goals,full_away_goals,source_name)
     select 1,fixture_id,kickoff,2,1,'espn' from pg_temp.football_fixture_forecasts limit 1;
     insert into pg_temp.football_fixture_result_facts(id,evidence) select 1,jsonb_build_object('source_reference',prediction) from pg_temp.football_fixture_forecasts limit 1""")
    assert len(review_all(db)["rows"]) == 2
    report = review_all(db, SHADOW, VERSIONS)
    assert report["dyn2_vs"]["lineup"]["dyn1"]["n"] == 1
    assert set(report["paired"]["lineup/all"]) == set(VERSIONS)
    assert report["metrics"]["early/all"]["dyn2"]["n"] == 1
    with db, db.cursor() as c:
        c.execute("""insert into pg_temp.football_fixture_model_result_facts(id,fixture_id,actual_kickoff_at,full_home_goals,full_away_goals,source_name)
     select 2,fixture_id,kickoff,1,1,'espn' from pg_temp.football_fixture_forecasts limit 1;
     insert into pg_temp.football_fixture_result_facts(id,evidence) select 2,jsonb_build_object('source_reference',prediction) from pg_temp.football_fixture_forecasts limit 1""")
    assert not review_all(db)["rows"]
    assert not review_all(db, SHADOW, VERSIONS)["rows"]
    db.close()


@pytest.mark.skipif(
    not os.getenv("FQP_CYCLE_TEST_DSN")
    and (os.getenv("FQP_SANDBOX") != "test" or os.getenv("FQP_UNIT_ONLY") == "1"),
    reason="needs PostgreSQL",
)
def test_refresh_includes_tomorrow_on_sale_with_quote(monkeypatch):
    from datetime import datetime

    from scripts import fixture_publication as pub

    db = psycopg2.connect(os.getenv("FQP_CYCLE_TEST_DSN") or os.environ["DATABASE_URL"])
    try:
        with db, db.cursor() as c:
            c.execute("""create temp table official_matches as
                select id, '{}'::jsonb raw_json,'' home_team_name,'' away_team_name,'' league_name, 'test-missing-'||id source_match_id,'scheduled' match_status,date '2027-01-01' business_date, timezone('Asia/Shanghai',now())+interval '2 days' kickoff_time,
                case when id=2 then 'paused' else 'selling' end sale_status,
                case when id=4 then now()-interval '1 day' end sale_stop_time
                from generate_series(1,4) id;
                create temp table official_odds_snapshots as
                select id match_id, 'spf' play_type, id<>3 is_open from generate_series(1,4) id""")
        monkeypatch.setattr(pub, "publish", lambda conn, mid: "published")
        assert pub.refresh_sales(db, datetime(2026, 12, 31, 11)) == {1: "waiting_identity"}
    finally:
        db.close()
