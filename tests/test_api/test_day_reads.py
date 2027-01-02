import json
import os
from contextlib import closing, nullcontext
from unittest.mock import patch

import psycopg2
import pytest


def test_report_delta(client, tmp_path, monkeypatch):
    from scripts import fixture_archive

    monkeypatch.setattr(fixture_archive, "ROOT", tmp_path)
    path = tmp_path / "official-7.json"
    pages = [{"label": str(i), "markdown": str(i)} for i in range(2)]
    path.write_text(json.dumps({"official_id": 7, "pages": pages}))
    (tmp_path / "evaluation.json").write_text("{}")
    url = "/api/fixture-reports/official/7"
    with patch.object(fixture_archive, "read", wraps=fixture_archive.read) as read:
        first = client.get(url, params={"summary": 1}).json()
        assert first["pages"] == pages[:1] and "evaluation" not in first
        params = {"summary": 1, "revision": first["revision"]}
        assert client.get(url, params=params).json()["unchanged"]
        read.assert_called_once_with(path)
        full = client.get(url, params={"report_only": 1, "revision": first["revision"]}).json()
        assert full["pages"] == pages and "evaluation" not in full
        assert client.get(url, params={"report_only": 1, "revision": full["revision"]}).json()[
            "unchanged"
        ]
        assert read.call_count == 2
        path.write_text(json.dumps({"official_id": 7, "pages": pages[::-1]}))
        assert client.get(url, params=params).json()["pages"] == pages[1:]
        assert client.get(url).json()["evaluation"] == {}
        assert client.get("/api/fixture-reports/evaluation").json() == {}
        path.write_text(json.dumps({"official_id": 8, "pages": pages}))
        assert client.get(url, params=params).status_code == 409


def test_business_day(client):
    url = "/api/matches/active?scope=day"
    assert client.get(url).status_code == 422
    assert client.get(url + "&date_from=2026-01-01&date_to=2026-01-02").status_code == 422
    if os.getenv("FQP_SANDBOX") != "test" or os.getenv("FQP_UNIT_ONLY"):
        pytest.skip("requires isolated PostgreSQL")
    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as conn, conn.cursor() as cur:
        cur.execute("""
        create temp table official_matches as
        select i as id, '英超' as league_name, '甲' as home_team_name, '乙' as away_team_name,
          timestamp '2099-01-02' as kickoff_time, date '2099-01-01'+(i/3) as business_date,
          'scheduled' as match_status, 'selling' as sale_status, '{}'::jsonb as raw_json,
          '周一00'||i as official_match_code, 'football' as sport_type from generate_series(1,3) i;
        create temp table official_results as select i as match_id,
          case when i=1 then 'confirmed' else 'pending' end as result_status,
          1 as full_home_goals, 2 as full_away_goals from generate_series(1,2) i;
        """)
        with patch("apps.backend.src.routers.teams.get_db", return_value=nullcontext(conn)):
            url += "&date_from=2099-01-01&date_to=2099-01-01"
            data = client.get(url).json()
            first = client.get(url + "&revision=initial").json()
            assert first["matches"] == data["matches"]
            url += "&revision=" + first["revision"]
            same = client.get(url).json()
            assert same["unchanged"] and "matches" not in same
            cur.execute("update official_results set full_home_goals=3 where match_id=1")
            changed = client.get(url).json()
            assert changed["matches"][0]["ft_home"] == 3
        assert data["total"] == 2
        assert [r["ft_home"] for r in data["matches"]] == [1, None]


def test_pipeline_snapshot_delta(client, monkeypatch):
    from apps.backend.src.routers import ops
    from apps.backend.src.services.read_performance import ReadSnapshotCache

    if os.getenv("FQP_SANDBOX") != "test" or os.getenv("FQP_UNIT_ONLY"):
        pytest.skip("requires isolated PostgreSQL")
    monkeypatch.setattr(ops, "_pipeline_cache", ReadSnapshotCache())
    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as conn, conn.cursor() as cur:
        cur.execute("""
        create temp table data_source_health as
        select 1 id, 'sporttery' source_name, 'results' source_type, 'ok' status,
            now() last_success_time, now() last_failure_time, 0 failure_count, 10 latency_ms;
        create temp table ai_job_runs (id int, job_code text, status text, finished_at timestamp,
            error_message text, output_refs jsonb, input_snapshot_refs jsonb);
        """)
        url = "/api/ops/pipeline"
        with (
            patch.object(ops, "get_db", return_value=nullcontext(conn)) as db,
            patch.object(ops, "get_sporttery_collection_issues", return_value=[]),
        ):
            first = client.get(url, params={"revision": "initial"})
            params = {"revision": first.json()["revision"]}
            same = client.get(url, params=params)
            assert same.json()["unchanged"] and len(same.content) < len(first.content)
            assert db.call_count == 1
            cur.execute("update data_source_health set status='error'")
            changed = client.get(url, params={**params, "fresh": 1}).json()
            assert changed["sources"][0]["status"] == "error"
            assert changed["revision"] != params["revision"]
            assert db.call_count == 2


def test_live_recommendation_scope(client):
    from apps.backend.src.routers import predictions

    if os.getenv("FQP_SANDBOX") != "test" or os.getenv("FQP_UNIT_ONLY"):
        pytest.skip("requires isolated PostgreSQL")
    with closing(psycopg2.connect(os.environ["DATABASE_URL"])) as conn, conn.cursor() as cur:
        cur.execute("""
        create temp table simulation_tickets as select 1 id, now() at time zone 'UTC' created_at,
            'generated' ticket_status, 'virtual_recommendation' ticket_type, 'agent' strategy_pool, 'low' risk_level;
        create temp table simulation_ticket_items as select i id, 1 ticket_id, i match_id,
            i model_prediction_id, 'spf' play_type, '3' option_code, i*0.4 model_probability,
            0.8 confidence_score from generate_series(1,2) i;
        create temp table model_predictions as select i id, i match_id, 1 model_version_id,
            1 feature_snapshot_id, 1 odds_snapshot_id, 'spf' play_type, 'valid' validation_status,
            '{"model_independent":true}'::jsonb uncertainty_reason, now() at time zone 'Asia/Shanghai' predict_time
            from generate_series(1,2) i;
        create temp table model_versions as select 1 id,'model' model_name;
        create temp table match_feature_snapshots as select 1 id, 99 data_completeness_score;
        create temp table official_matches as select i id, '甲' home_team_name,'乙' away_team_name,
            '英超' league_name, 'scheduled' match_status, 'selling' sale_status, '周一001' official_match_code,
            i::text source_match_id, now() at time zone 'UTC' updated_at,
            '{"matchStatus":"Selling","sellStatus":"1"}'::jsonb raw_json,
            timestamp '2099-01-01' kickoff_time, timestamp '2098-12-31' sale_stop_time
            from generate_series(1,2) i;
        create temp table official_markets as select id match_id, 'spf' play_type, true is_open from official_matches;
        create temp table official_odds_snapshots as select row_number() over() id, match_id, play_type,
            is_open, code option_code, 2.0 sp_value, 0 handicap, '{}'::jsonb raw_json,
            now() at time zone 'Asia/Shanghai' snapshot_time from official_markets cross join unnest(array['h','d','a']) code;
        """)
        with (
            patch.object(predictions, "get_db", return_value=nullcontext(conn)) as db,
            patch.object(predictions, "get_sporttery_sales_window") as window,
        ):
            window.return_value.is_open = True
            window.return_value.as_dict.return_value = {"is_open": True}
            url = "/api/recommendations/live?fallback=true&min_ev=0.01"
            focused = client.get(url + "&match_id=1").json()
            assert db.call_count == 1
            assert focused["baseline"] and [r["match_id"] for r in focused["recommendations"]] == [
                1
            ]
            all_rows = client.get(url).json()
            assert not all_rows["baseline"] and [
                r["match_id"] for r in all_rows["recommendations"]
            ] == [2]
            window.return_value.is_open = False
            assert not client.get(url + "&match_id=1").json()["recommendations"]
