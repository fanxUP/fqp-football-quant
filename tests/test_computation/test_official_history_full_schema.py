"""Opt-in P06 rehearsal against a fresh fully migrated local test database."""

import os
from contextlib import closing
from datetime import UTC, date, datetime

import psycopg2
import pytest
from psycopg2.extensions import parse_dsn

from scripts.features.populate_teams_leagues import (
    _competition_code,
    official_season_key,
    populate_cursor,
)
from scripts.football_fixture_identity import IDENTITY_LOCK, _bind_fixture
from scripts.football_fixture_result_facts import EVIDENCE_CONTRACT, store_result_fact
from scripts.football_season_identity import import_season
from scripts.official_history_importer import parse_local_official_history_text
from scripts.official_history_p06 import LEAGUES, PROOF, process
from scripts.official_history_p06 import materials as frozen_materials
from scripts.official_history_rehearsal import IDS, MANIFEST, batch
from scripts.official_season_retention import retain_season_windows
from scripts.official_storage import store_matches, store_results


def materials():
    docs, values = frozen_materials()
    windows = [
        dict(
            league_name=n,
            season_name="2026/2027",
            start_date=values[k]["seasonStartDate"],
            end_date=values[k]["seasonEndDate"],
            boundary_source="sporttery",
            selection_reason="rehearsal",
            official_league_refs=[k],
            source_url=docs[k]["url"],
            as_of_date="2026-12-26",
        )
        for k, n in LEAGUES.items()
    ]
    return docs, values, windows


def exercise(conn, cur, rows, *, repeat=False, conflict=False):
    docs, values, windows = materials()
    retain_season_windows(conn, windows)
    path = MANIFEST.parent / "2026-12-19_p001.json"
    results = parse_local_official_history_text(path.read_text(), str(path))["results"]
    members = {71: [], 72: []}
    cur.execute("SELECT pg_advisory_xact_lock(%s)", (IDENTITY_LOCK,))
    for row in rows:
        mid = row["jc_match_id"]
        head = values[int(mid)]
        league = head["uniformLeagueId"]
        uid = str(head["uniformMatchId"])
        assert head["matchDateTime"] == row["kickoff"] and head["fullCourtGoal"] == row["score"]
        assert LEAGUES[league] == row["league"]
        assert str(head["sportteryHomeTeamId"]) == row["jc_home_id"]
        assert str(head["sportteryAwayTeamId"]) == row["jc_away_id"]
        assert head["matchNum"] == row["official_code"]
        (result,) = [r for r in results if r["_source_match_id"] == mid]
        raw = result["raw_json"]
        names = dict(
            league_name=row["league"], home_team_name=row["home"], away_team_name=row["away"]
        )
        match = dict(
            **names,
            business_date=row["business_date"],
            official_match_code=row["official_code"],
            source_match_id=mid,
            kickoff_time=row["kickoff"],
            raw_json=raw,
            match_status="Settled",
            sale_status="closed",
            source_url=docs[int(mid)]["url"],
        )
        report = store_matches(conn, [match], commit=False)
        assert not report["errors"] and report["inserted"] == int(not repeat)
        cur.execute("SELECT id FROM official_matches WHERE source_match_id=%s", (mid,))
        (oid,) = cur.fetchone()
        report = store_results(conn, [dict(result, match_id=oid)], commit=False)
        assert not report["errors"] and report["inserted"] == int(not repeat)
        evidence = dict(**names, head_sha256=docs[int(mid)]["sha256"])
        bound = _bind_fixture(
            cur,
            [("sporttery", "jc.matchId", mid), ("sporttery", "uniformMatchId", uid)],
            names,
            set(),
            evidence,
            oid,
        )
        assert bound["identity_status"] == "linked"
        fid = bound["fixture_id"]
        members[league].append(dict(fixture_id=fid, jc_match_id=mid))
        identity = dict(
            fixture_id=fid, source_name="sporttery", id_system="jc.matchId", source_match_id=mid
        )
        fact = dict(
            **identity,
            actual_match_date=row["match_date"],
            actual_kickoff_at=row["kickoff"] + ":00+08:00",
            kickoff_time_precision="minute",
            match_status="completed",
            score_basis="unknown",
            score_period="unknown",
            source_published_at=None,
            source_payload=raw,
            evidence=dict(contract=EVIDENCE_CONTRACT, identity=identity, source_reference=evidence),
            **{k: v for k, v in result.items() if k.endswith("_goals")},
        )
        stored = store_result_fact(conn, fact)
        assert stored["inserted"] is not repeat and not stored["model_eligible"]
    populate_cursor(cur)
    for k, items in members.items():
        v = values[k]
        n = LEAGUES[k]
        code, label = official_season_key(
            n, date.fromisoformat(v["seasonStartDate"]), date.fromisoformat(v["seasonEndDate"])
        )
        material = dict(
            competition_code=_competition_code(n),
            season_code=code,
            season_name=label,
            boundary_document=docs[k],
            member_documents=[docs[k]] + [docs[int(m["jc_match_id"])] for m in items],
            members=items,
        )
        if conflict and k == 72:
            items[0]["fixture_id"] = members[71][0]["fixture_id"]
        report = import_season(conn, material)
        assert report["new_memberships"] == (0 if repeat else len(items))
    return fact


def counts(cur):
    cur.execute("""SELECT (SELECT count(*) FROM official_matches),(SELECT count(*) FROM official_results),
 (SELECT count(*) FROM football_fixtures),(SELECT count(*) FROM football_fixture_source_links),
 (SELECT count(*) FROM football_fixture_seasons),(SELECT count(*) FROM football_fixture_result_facts),
 (SELECT count(*) FROM official_event_season_retention),
 (SELECT count(*) FROM seasons WHERE season_code LIKE 'jc:%')""")
    return cur.fetchone()


def test_six_full_schema(monkeypatch):
    dsn = os.environ.get("FQP_HISTORY_TEST_DSN")
    if not dsn or not PROOF.exists():
        pytest.skip("requires local frozen P06 evidence and isolated database")
    params = parse_dsn(dsn)
    if not params.get("dbname", "").startswith("fqp_history_test_p06_"):
        pytest.skip("requires fresh P06 database")
    assert params["host"] == "127.0.0.1"
    monkeypatch.setenv("DATABASE_URL", dsn)
    rows = batch()
    with closing(psycopg2.connect(dsn)) as conn, conn.cursor() as cur:
        cur.execute("SELECT current_database(),host(inet_server_addr())")
        assert cur.fetchone() == (params["dbname"], "127.0.0.1")
        assert counts(cur) == (0,) * 8
        with pytest.raises(ValueError, match="Selected JC source"):
            exercise(conn, cur, rows, conflict=True)
        conn.rollback()
        assert counts(cur) == (0,) * 8
        exercise(conn, cur, rows)
        expected = (6, 6, 6, 12, 6, 6, 4, 2)
        assert counts(cur) == expected
        fact = exercise(conn, cur, rows, repeat=True)
        assert counts(cur) == expected
        cur.execute(
            "SELECT count(*) FROM official_matches m JOIN official_results r ON r.match_id=m.id WHERE m.match_status='Settled' AND r.result_status='confirmed' AND r.official_publish_time IS NULL"
        )
        assert cur.fetchone() == (6,)
        with pytest.raises(ValueError, match="historical results only"):
            store_results(conn, [], source_acquired_at=datetime.now(UTC), commit=False)
        cur.execute("SAVEPOINT correction")
        for i, k in enumerate((70, 78), 1):
            sample = dict(
                source_match_id=str(9000000 + i),
                league_name=LEAGUES[k],
                business_date="2026-12-26",
                official_match_code=f"周六{i:03d}",
                home_team_name="测试主",
                away_team_name="测试客",
                kickoff_time="2026-12-26 20:00",
                sale_status="selling",
            )
            assert store_matches(conn, [sample], commit=False)["inserted"] == 1
        assert counts(cur)[0] == 8
        cur.execute("ROLLBACK TO correction")
        changed = dict(
            fact,
            full_home_goals=9,
            source_payload=dict(
                fact["source_payload"], sectionsNo999=f"9:{fact['full_away_goals']}", synthetic=True
            ),
        )
        assert store_result_fact(conn, changed)["inserted"]
        assert counts(cur)[5] == 7
        cur.execute("ROLLBACK TO correction")
        with pytest.raises(psycopg2.errors.CheckViolation, match="outside retained"):
            cur.execute("UPDATE official_matches SET league_name='unconfigured'")
        cur.execute("ROLLBACK TO correction")
        with pytest.raises(psycopg2.errors.ForeignKeyViolation):
            cur.execute("INSERT INTO official_results(match_id) VALUES (-1)")
        conn.rollback()
        assert counts(cur) == (0,) * 8


def test_committed_batch(monkeypatch):
    from contextlib import nullcontext

    from scripts.jobs import reconcile_event_seasons as calibration

    dsn = os.environ.get("FQP_HISTORY_TEST_DSN")
    if not dsn or not PROOF.exists():
        pytest.skip("requires isolated local database")
    params = parse_dsn(dsn)
    assert params["dbname"].startswith("fqp_history_test_p06_") and params["host"] == "127.0.0.1"
    monkeypatch.setenv("DATABASE_URL", dsn)
    with closing(psycopg2.connect(dsn)) as conn, conn.cursor() as cur:
        assert counts(cur) == (0,) * 8
        assert set(process(conn, cur)["new"]) == IDS
        cur.execute("INSERT INTO football_fixtures DEFAULT VALUES RETURNING id")
        fid = cur.fetchone()[0]
        uid = str(materials()[1][2043539]["uniformMatchId"])
        cur.execute(
            """INSERT INTO football_fixture_source_links(source_name,id_system,source_match_id,fixture_id,evidence)
        VALUES ('sporttery','uniformMatchId',%s,%s,'{}')""",
            (uid, fid),
        )
        with pytest.raises(ValueError, match="conflict"):
            process(conn, cur, apply=True)
        conn.rollback()
        assert counts(cur) == (0,) * 8
        assert set(process(conn, cur, apply=True)["new"]) == IDS
        conn.commit()
        assert counts(cur) == (6, 6, 6, 12, 6, 6, 0, 2)

        def versions():
            tables = [
                "official_matches",
                "official_results",
                "football_fixture_source_links",
                "football_fixture_result_facts",
                "football_fixture_seasons",
                "teams",
                "team_aliases",
            ]
            out = []
            for table in tables:
                cur.execute(f"SELECT xmin::text FROM {table} ORDER BY 1")
                out.append(cur.fetchall())
            return out

        before = versions()
        assert set(process(conn, cur, apply=True)["skipped"]) == IDS
        conn.commit()
        assert versions() == before
        cur.execute("UPDATE official_results SET full_home_goals=full_home_goals+1")
        with pytest.raises(ValueError, match="conflict"):
            process(conn, cur, apply=True)
        conn.rollback()
        assert versions() == before
        sample = dict(
            source_match_id="9999001",
            league_name="未配置新联赛",
            business_date="2026-12-26",
            official_match_code="周六991",
            home_team_name="测试主",
            away_team_name="测试客",
            kickoff_time="2026-12-26 20:00",
            sale_status="selling",
        )
        assert store_matches(conn, [sample], commit=False)["inserted"] == 1
        conn.rollback()
        retain_season_windows(conn, materials()[2])
        assert store_matches(conn, [sample], commit=False)["inserted"] == 0
        conn.rollback()

        monkeypatch.setattr(calibration, "get_db", lambda: nullcontext(conn))
        targets = {w["league_name"]: w for w in materials()[2]}
        for window in targets.values():
            for field in ("start_date", "end_date"):
                window[field] = date.fromisoformat(window[field])
        report = calibration._persist_targets(
            targets=targets, today=date(2026, 12, 26), dry_run=False
        )
        assert report["matches_outside_retention"] == report["matches_deleted"] == 0
        assert report["retained_window_count"] == 4
        assert set(process(conn, cur, apply=True)["skipped"]) == IDS
        assert versions() == before
        conn.rollback()
