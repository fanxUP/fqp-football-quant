from apps.backend.src.services.english_form import split_history


def game(time, source, official=None, home=1, away=2, goals=1):
    return time, "A", "B", goals, 2, "league", home, away, official, source


def test_current_match_with_earlier_source_time_and_simultaneous_games_are_excluded():
    rows = [
        game(13, 101),
        game(12, 102),
        game(11, 103),
        game(10, 104, 40),
        game(10, 105),
        game(9, 106, goals=None),
        game(8, 107, goals=-1),
        game(7, 108, home=2, away=1),
    ]
    meetings, form = split_history(rows, 40, 1, 2, 12)
    assert meetings == [(*rows[-1][:6], False)]
    assert form[1] == meetings
    assert form[2] == [(*rows[-1][:6], True)]


def test_deduplicate_before_limiting_form_and_keep_all_meetings():
    rows = [game(10, 1, 3), game(9, 2, 3), game(8, 3), game(8, 3)]
    rows += [game(i, i + 10) for i in range(7, 0, -1)]
    meetings, form = split_history(rows, 50, 1, 2, 11)
    assert len(meetings) == 9
    for team in (1, 2):
        assert [r[0] for r in form[team]] == [10, 8, 7, 6, 5]


def test_teams_have_independent_histories_without_padding():
    meetings, form = split_history([game(2, 10, away=3), game(1, 11, home=4)], 90, 1, 2, 3)
    assert meetings == []
    assert [r[0] for r in form[1]] == [2]
    assert [r[0] for r in form[2]] == [1]


def test_earlier_target_cutoff_also_applies_to_finish_and_official_update():
    rows = [
        game(10, 1, 40) + (13, None),
        game(7, 2) + (11, None),
        game(6, 3) + (9, 11),
        game(5, 4) + (8, 10),
    ]
    meetings, _ = split_history(rows, 40, 1, 2, 12)
    assert [r[0] for r in meetings] == [5]


def test_unverified_replay_and_finish_at_cutoff_are_excluded():
    rows = [game(8, 2798225), game(7, 5) + (10,), game(5, 4) + (8,)]
    meetings, _ = split_history(rows, 99, 1, 2, 10)
    assert [r[0] for r in meetings] == [5]


def test_room_shared_history():
    import os
    from contextlib import closing
    from datetime import datetime

    import psycopg2
    import pytest
    from psycopg2.extensions import cursor

    from apps.backend.src.services.english_form import english_form
    from scripts.english_analysis import fixtures, overview
    from scripts.english_fixture_history import TEAM_FORM_FIXTURES

    if os.getenv("FQP_SANDBOX") != "test" or os.getenv("FQP_UNIT_ONLY"):
        pytest.skip("requires isolated PostgreSQL")
    queries = []

    class Counting(cursor):
        def execute(self, sql, params=None):
            queries.append(sql)
            return super().execute(sql, params)

    with (
        closing(psycopg2.connect(os.environ["DATABASE_URL"], cursor_factory=Counting)) as conn,
        conn.cursor() as cur,
    ):
        cur.execute("""
        create temp table league_reference_batches(id int, competition_season_id int, source_competition_id text,
          source_season text, raw_payload jsonb, state text, source_name text, source_as_of timestamp, imported_at timestamp);
        insert into league_reference_batches select i,i,'36',i::text,jsonb_build_object('history_batch',i),
          'published','titan007',now(),now() from generate_series(1,2) i;
        create temp table league_reference_fixtures(batch_id int,source_match_id text,home_team_id int,
          away_team_id int,kickoff timestamptz,status text,home_goals int,away_goals int,round_id text);
        insert into league_reference_fixtures values
          (1,'10',1,2,'2026-01-10 12:00+08','scheduled',null,null,'3'),
          (1,'11',1,2,'2026-01-05 12:00+08','finished',1,0,'1'),
          (1,'12',3,4,'2026-01-04 12:00+08','finished',4,0,'1'),
          (1,'13',2,1,'2026-01-10 10:00+08','finished',5,0,'2'),
          (2,'14',3,4,'2025-01-05 12:00+08','finished',2,0,'1');
        create temp table football_history_matches as select batch_id,source_match_id::bigint,
          'A'::text home_name,'B'::text away_name,36 source_competition_id,batch_id::text source_season,
          status match_status,'{}'::jsonb source_metadata from league_reference_fixtures;
        create temp table football_history_batches(id int);
        create temp table football_fixture_source_links as select source_match_id::int fixture_id,
          'titan007'::text source_name,'matchId'::text id_system,source_match_id,'{}'::jsonb evidence
          from league_reference_fixtures;
        insert into football_fixture_source_links values (10,'sporttery','jc.matchId','40','{}');
        create temp table official_matches as select 40 id,'40'::text source_match_id,'football'::text sport_type,
          timestamp '2026-01-10 12:00' kickoff_time;
        create temp table official_results(match_id int,result_status text,full_home_goals int,full_away_goals int,
          half_home_goals int,half_away_goals int);
        create temp table football_team_source_links(source_name text,id_system text,source_team_id text,team_id int);
        create temp table football_cross_schedule(titan text,kickoff timestamp,home_source text,away_source text);
        create temp table football_cross_results(fixture_id int,titan text,competition text,source_file text,
          home int,away int,home_name text,away_name text,kickoff timestamp,hg int,ag int,hh int,ah int,neutral bool);
        insert into football_cross_results values (15,'15','Cup','old',1,3,'A','C','2026-01-01',2,2,1,1,false);
        create temp table teams(id int,team_name_cn text);
        insert into teams values (5,'E'),(6,'F');
        create temp table football_fixture_model_result_facts(
          id int,fixture_id int,source_name text,id_system text,source_match_id text,
          recorded_at timestamptz,actual_kickoff_at timestamptz,full_home_goals int,full_away_goals int);
        insert into football_fixture_source_links values
          (16,'espn','event','espn-16',
           '{"league_name":"eng.4","season":"2025","team_ids":[5,6]}');
        insert into football_fixture_model_result_facts values
          (1,16,'espn','event','espn-16','2026-01-02 00:00+00','2026-01-02 00:00+00',2,1);
        """)
        args = (cur, 40, 1, 2, datetime(2026, 1, 10, 12))
        queries.clear()
        reference = english_form(*args)
        expected = overview(cur, 40, args[-1], form_only=True)
        assert len(queries) == 5
        queries.clear()
        result = {}
        assert english_form(*args, room_analysis=result) == reference
        assert len(queries) == 4
        assert result == expected
        assert result["home"]["standing"]["rank"] == 2
        assert result["home"]["recent"]["samples"] == ["11", "15"]
        assert len(fixtures(cur, include_odds=False, room={"match": 40, "teams": (1, 2)})) == 4
        cur.execute(
            f"select pg_typeof(start)::text from ({TEAM_FORM_FIXTURES}) history where titan='espn:espn-16'"
        )
        assert cur.fetchone() == ("timestamp without time zone",)
