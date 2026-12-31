"""Local frozen six-match import. Caller owns the transaction."""

import hashlib
import json
import os
from contextlib import closing
from datetime import date
from pathlib import Path

import psycopg2
from psycopg2.extensions import parse_dsn
from psycopg2.extras import Json

from scripts.features.populate_teams_leagues import (
    _competition_code,
    official_season_key,
    populate_cursor,
)
from scripts.football_fixture_identity import IDENTITY_LOCK, _bind_fixture
from scripts.football_fixture_result_facts import EVIDENCE_CONTRACT, store_result_fact
from scripts.football_season_identity import _document, import_season
from scripts.official_history_importer import parse_local_official_history_text
from scripts.official_history_rehearsal import IDS, MANIFEST, batch
from scripts.official_season_retention import allows_business_date, load_retained_season_windows
from scripts.official_storage import store_matches, store_results

PROOF = Path("data/official_history/p06-proof")
LEAGUES = {71: "英格兰冠军联赛", 72: "英格兰超级联赛", 70: "澳大利亚超级联赛", 78: "葡萄牙超级联赛"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def materials():
    docs = {
        k: json.loads((PROOF / f"{k}.json").read_text())
        for k in sorted(set(LEAGUES) | set(map(int, IDS)))
    }
    require(
        (
            hashlib.sha256("".join(d["sha256"] for d in docs.values()).encode()).hexdigest()
            == "17efa9c0dc52658f49f76e102147aee8dad8f9bfa2f5a2cd149fa4c8b209c626"
        ),
        "Unexpected frozen proofs",
    )
    values = {k: _document(d, member=k not in LEAGUES)[0] for k, d in docs.items()}
    return docs, values


def existing(cur, row, uid, raw, result, evidence):
    mid = row["jc_match_id"]
    cur.execute(
        """SELECT m.source_match_id=%s AND m.business_date=%s AND m.official_match_code=%s
        AND m.league_name=%s AND m.home_team_name=%s AND m.away_team_name=%s
        AND m.kickoff_time=%s AND m.match_status='Settled' AND m.sale_status='closed'
        AND m.raw_json=%s AND r.raw_json=%s AND r.result_status='confirmed'
        AND r.official_publish_time IS NULL AND r.full_home_goals=%s AND r.full_away_goals=%s
        AND r.half_home_goals=%s AND r.half_away_goals=%s
        FROM official_matches m LEFT JOIN official_results r ON r.match_id=m.id
        WHERE m.source_match_id=%s OR (m.business_date,m.official_match_code)=(%s,%s)""",
        (
            mid,
            row["business_date"],
            row["official_code"],
            row["league"],
            row["home"],
            row["away"],
            row["kickoff"],
            Json(raw),
            Json(raw),
            result["full_home_goals"],
            result["full_away_goals"],
            result["half_home_goals"],
            result["half_away_goals"],
            mid,
            row["business_date"],
            row["official_code"],
        ),
    )
    matches = cur.fetchall()
    cur.execute(
        """SELECT fixture_id,evidence FROM football_fixture_source_links WHERE source_name='sporttery'
        AND ((id_system='jc.matchId' AND source_match_id=%s) OR (id_system='uniformMatchId' AND source_match_id=%s))""",
        (mid, uid),
    )
    links = cur.fetchall()
    if not matches and not links:
        return None
    require(
        matches == [(True,)]
        and len(links) == 2
        and links[0] == links[1]
        and links[0][1] == evidence,
        f"{mid} identity or result conflict",
    )
    fid = links[0][0]
    cur.execute(
        """SELECT source_payload=%s AND NOT model_eligible AND source_match_id=%s
        AND full_home_goals=%s AND full_away_goals=%s AND half_home_goals=%s AND half_away_goals=%s
        FROM football_fixture_result_facts WHERE fixture_id=%s""",
        (
            Json(raw),
            mid,
            result["full_home_goals"],
            result["full_away_goals"],
            result["half_home_goals"],
            result["half_away_goals"],
            fid,
        ),
    )
    require(cur.fetchall() == [(True,)], f"{mid} fact conflict")
    cur.execute(
        """SELECT source_match_id FROM football_fixture_seasons WHERE fixture_id=%s AND source_name='sporttery' AND match_id_system='jc.matchId'""",
        (fid,),
    )
    require(cur.fetchall() == [(mid,)], f"{mid} membership conflict")
    return fid


def process(conn, cur, *, apply=False):
    rows = batch(frozen=True)
    docs, values = materials()
    if apply:
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SELECT pg_advisory_xact_lock(%s)", (IDENTITY_LOCK,))
        cur.execute("""LOCK TABLE official_matches,official_results,football_fixture_source_links,
        football_fixture_result_facts,football_fixture_seasons IN SHARE ROW EXCLUSIVE MODE""")
    windows = load_retained_season_windows(conn)
    pending = []
    skipped = []
    path = MANIFEST.parent / "2026-12-19_p001.json"
    data = path.read_bytes()
    require(
        hashlib.sha256(data).hexdigest()
        == json.loads(MANIFEST.read_bytes())["source_files"][path.name]["sha256_file"],
        "Results digest mismatch",
    )
    results = parse_local_official_history_text(data.decode(), str(path))["results"]
    members = {71: [], 72: []}
    for row in rows:
        mid = row["jc_match_id"]
        head = values[int(mid)]
        league = head["uniformLeagueId"]
        uid = str(head["uniformMatchId"])
        day = date.fromisoformat(row["business_date"])
        v = values[league]
        require(
            league in members
            and LEAGUES[league] == row["league"]
            and str(head["sportteryMatchId"]) == mid
            and head["matchDateTime"] == row["kickoff"]
            and head["fullCourtGoal"] == row["score"]
            and head["matchNum"] == row["official_code"]
            and str(head["sportteryHomeTeamId"]) == row["jc_home_id"]
            and str(head["sportteryAwayTeamId"]) == row["jc_away_id"]
            and v["seasonStartDate"] <= day.isoformat() <= v["seasonEndDate"]
            and allows_business_date(windows, row["league"], day),
            f"{mid} proof or retention conflict",
        )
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
        evidence = dict(**names, head_sha256=docs[int(mid)]["sha256"])
        fid = existing(cur, row, uid, raw, result, evidence)
        if fid is not None:
            skipped.append(mid)
            members[league].append(dict(fixture_id=fid, jc_match_id=mid))
            continue
        pending.append(mid)
        if not apply:
            continue
        report = store_matches(conn, [match], commit=False)
        require(not report["errors"] and report["inserted"] == 1, f"{mid} insert failed")
        cur.execute("SELECT id FROM official_matches WHERE source_match_id=%s", (mid,))
        (oid,) = cur.fetchone()
        report = store_results(conn, [dict(result, match_id=oid)], commit=False)
        require(not report["errors"] and report["inserted"] == 1, f"{mid} insert failed")
        bound = _bind_fixture(
            cur,
            [("sporttery", "jc.matchId", mid), ("sporttery", "uniformMatchId", uid)],
            names,
            set(),
            evidence,
            oid,
        )
        require(bound["identity_status"] == "linked", f"{mid} binding failed")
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
        require(stored["inserted"] and not stored["model_eligible"], f"{mid} fact failed")
    summary = dict(new=pending, skipped=skipped)
    if not apply:
        return summary
    if pending:
        registry = populate_cursor(cur, source_ids=pending)
        require(not registry["invalid_sides"] and not registry["ambiguous_teams"], "Team conflict")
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
        report = import_season(conn, material)
        require(
            report["new_memberships"] == sum(m["jc_match_id"] in pending for m in items),
            "Membership conflict",
        )
    return summary


def main():
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    dsn = os.environ["DATABASE_URL"]
    params = parse_dsn(dsn)
    require(
        params.get("host") in ("localhost", "127.0.0.1") and params.get("dbname") == "fqp",
        "Local fqp only",
    )
    with closing(psycopg2.connect(dsn)) as conn:
        conn.set_session(readonly=not args.apply, isolation_level="SERIALIZABLE")
        with conn, conn.cursor() as cur:
            cur.execute("SELECT current_database(), host(inet_server_addr())")
            require(cur.fetchone() in (("fqp", "127.0.0.1"), ("fqp", "::1")), "Local fqp only")
            report = process(conn, cur, apply=args.apply)
        print(json.dumps(dict(report, applied=args.apply)))


if __name__ == "__main__":
    main()
